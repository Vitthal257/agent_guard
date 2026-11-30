import copy
import os
import threading
import time
import uuid
from pathlib import Path

from fastapi import Depends, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field, ValidationError

from agentguard.agent import run_agent
from agentguard.models import PlanRequest, TaskRequest, TemplateName, ToolCall
from agentguard.planner import DEFAULT_MODEL, PlanningError, choose_template, gemini_client
from agentguard.runtime import provider_error, request_timeout


class RunRequest(PlanRequest):
    template: TemplateName | None = None
    max_turns: int = Field(default=6, ge=1, le=10)
    max_tool_calls: int = Field(default=20, ge=1, le=30)


class RunManager:
    def __init__(self, guard, get_planner, client_factory=gemini_client):
        self.guard = guard
        self.get_planner = get_planner
        self.client_factory = client_factory
        self.lock = threading.RLock()
        self.runs = {}

    def snapshot(self, run_id):
        with self.lock:
            if run_id not in self.runs:
                raise HTTPException(404, "Run not found; run history resets when the server restarts")
            return copy.deepcopy(self.runs[run_id])

    def create(self, request):
        with self.lock:
            if any(run["status"] in ("queued", "planning", "running", "cancelling") for run in self.runs.values()):
                raise HTTPException(409, "A run is active. Wait for it to finish or stop it first.")
            while len(self.runs) >= 50:
                del self.runs[next(iter(self.runs))]
            run_id = str(uuid.uuid4())
            self.runs[run_id] = {
                "id": run_id, "objective": request.objective, "status": "queued",
                "created_at": time.time(), "finished_at": None, "task_id": None,
                "manifest": None, "events": [], "answer": "", "error": None,
                "model": os.environ.get("AGENTGUARD_AGENT_MODEL", DEFAULT_MODEL),
            }
        threading.Thread(target=self.work, args=(run_id, request), daemon=True).start()
        return self.snapshot(run_id)

    def cancel(self, run_id):
        with self.lock:
            run = self.runs.get(run_id)
            if run is None:
                raise HTTPException(404, "Run not found")
            if run["status"] in ("queued", "planning", "running", "cancelling"):
                run["status"] = "cancelling"
                if run["task_id"]:
                    self.guard.store.revoke(run["task_id"])
            return self.snapshot(run_id)

    def shutdown(self):
        with self.lock:
            for run_id in self.runs:
                self.cancel(run_id)

    def work(self, run_id, request):
        run = self.runs[run_id]

        def cancelled():
            with self.lock:
                return run["status"] == "cancelling"

        def emit(event):
            with self.lock:
                run["events"].append({**event, "at": time.time()})

        def execute(call):
            with self.lock:
                if cancelled():
                    return {"executed": False, "decision": "deny", "reason": "Run cancelled"}
                try:
                    validated = ToolCall.model_validate(call)
                except ValidationError:
                    return {"executed": False, "error": "Invalid tool arguments"}
                return self.guard.execute(run["task_id"], validated).model_dump(mode="json")

        try:
            with self.lock:
                if cancelled():
                    return
                run["status"] = "planning"
            started = time.monotonic()
            emit({"event": "planning", "mode": "manual" if request.template else "automatic"})
            template = request.template
            plan_meta = None
            if template is None:
                plan = choose_template(request.objective, self.get_planner())
                if plan.template == "none":
                    raise PlanningError("No permission template fits this task. Choose a template or revise the objective.")
                template = plan.template
                plan_meta = {"type": "llm", "template": template, "reason": plan.reason}
            with self.lock:
                if cancelled():
                    return
                task = self.guard.create_task(TaskRequest(
                    objective=request.objective, template=template,
                    ttl_seconds=request.ttl_seconds, max_read_bytes=request.max_read_bytes,
                ), plan=plan_meta)
                run["task_id"] = task["task_id"]
                run["manifest"] = task["manifest"]
                run["status"] = "running"
            emit({"event": "planned", "duration_ms": round((time.monotonic() - started) * 1000), "template": template})
            with self.client_factory() as client:
                result = run_agent(client, request.objective, execute,
                                   model=run["model"], max_turns=request.max_turns,
                                   max_tool_calls=request.max_tool_calls, on_event=emit, cancelled=cancelled)
            with self.lock:
                run["answer"] = result.answer
                if not cancelled():
                    run["status"] = result.status
        except Exception as error:
            with self.lock:
                if not cancelled():
                    run["status"] = "failed"
                    run["error"] = (str(error) if isinstance(error, PlanningError)
                                    else str(error.detail) if isinstance(error, HTTPException)
                                    else provider_error(error))
            emit({"event": "error", "message": run["error"] or "Run cancelled"})
        finally:
            with self.lock:
                if run["task_id"]:
                    self.guard.store.revoke(run["task_id"])
                if cancelled():
                    run["status"] = "cancelled"
                run["finished_at"] = time.time()


def install_console(app, admin, get_planner):
    manager = RunManager(app.state.guard, get_planner)
    app.state.runs = manager
    static = Path(__file__).parent / "static"
    app.mount("/assets", StaticFiles(directory=static), name="assets")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(static / "index.html", headers={
            "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        })

    @app.get("/console/config", dependencies=[Depends(admin)])
    def config():
        return {"agent_model": os.environ.get("AGENTGUARD_AGENT_MODEL", DEFAULT_MODEL),
                "planner_model": os.environ.get("AGENTGUARD_PLANNER_MODEL", DEFAULT_MODEL),
                "request_timeout": request_timeout(),
                "key_configured": bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))}

    @app.get("/runs", dependencies=[Depends(admin)])
    def runs():
        with manager.lock:
            return [{key: run[key] for key in ("id", "objective", "status", "created_at")}
                    for run in reversed(list(manager.runs.values()))]

    @app.post("/runs", status_code=202, dependencies=[Depends(admin)])
    def start_run(request: RunRequest):
        return manager.create(request)

    @app.get("/runs/{run_id}", dependencies=[Depends(admin)])
    def get_run(run_id: str):
        return manager.snapshot(run_id)

    @app.delete("/runs/{run_id}", dependencies=[Depends(admin)])
    def stop_run(run_id: str):
        return manager.cancel(run_id)
