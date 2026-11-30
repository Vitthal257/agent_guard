import hmac
import os
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from agentguard.engine import Guard, TEMPLATES
from agentguard.models import PlanRequest, Result, TaskRequest, ToolCall
from agentguard.planner import PlannerFn, PlanningError, choose_template, gemini_planner
from agentguard.store import Store


def create_app(root: Path | None = None, db_path: Path | None = None, admin_token: str | None = None,
               planner: PlannerFn | None = None):
    load_dotenv(Path.cwd() / ".env")
    admin_token = admin_token or os.environ.get("AGENTGUARD_ADMIN_TOKEN", "")
    if len(admin_token) < 24:
        raise RuntimeError("Set AGENTGUARD_ADMIN_TOKEN to a random secret of at least 24 characters")
    guard = Guard(root or Path(os.environ.get("AGENTGUARD_SANDBOX", "sandbox")),
                  Store(db_path or Path(os.environ.get("AGENTGUARD_DB", ".agentguard/state.db"))))
    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            app.state.runs.shutdown()

    app = FastAPI(title="AgentGuard", version="0.1.0", description="Task-scoped permission firewall. HTTP execution is mocked.", lifespan=lifespan)
    app.state.guard = guard
    bearer = HTTPBearer()

    def admin(credentials: HTTPAuthorizationCredentials = Depends(bearer)):
        if not hmac.compare_digest(credentials.credentials.encode(), admin_token.encode()):
            raise HTTPException(403, "Administrator token required")

    def task_auth(task_id: str, credentials: HTTPAuthorizationCredentials = Depends(bearer)):
        if not guard.authenticate(task_id, credentials.credentials):
            raise HTTPException(403, "Invalid task credentials")

    @app.get("/health")
    def health():
        return {"status": "ok", "mode": "sandbox", "http": "mock"}

    @app.get("/templates", dependencies=[Depends(admin)])
    def templates():
        return TEMPLATES

    @app.post("/tasks", status_code=201, dependencies=[Depends(admin)])
    def create_task(request: TaskRequest):
        return guard.create_task(request)

    def get_planner():
        nonlocal planner
        if planner is None:
            try:
                planner = gemini_planner()
            except Exception as error:  # SDK missing or no credentials configured
                raise HTTPException(503, f"Planner unavailable: {type(error).__name__}") from error
        return planner

    @app.post("/tasks/plan", status_code=201, dependencies=[Depends(admin)])
    def plan_task(request: PlanRequest):
        try:
            plan = choose_template(request.objective, get_planner())
        except PlanningError as error:
            raise HTTPException(502, str(error)) from error
        if plan.template == "none":
            raise HTTPException(422, {"message": "No template fits; choose one manually with POST /tasks",
                                      "reason": plan.reason})
        task = TaskRequest(template=plan.template, **request.model_dump())
        return guard.create_task(task, plan={"type": "llm", "template": plan.template, "reason": plan.reason})

    @app.post("/tasks/{task_id}/execute", response_model=Result, dependencies=[Depends(task_auth)])
    def execute(task_id: str, call: ToolCall):
        return guard.execute(task_id, call)

    @app.get("/tasks/{task_id}/audit", dependencies=[Depends(admin)])
    def audit(task_id: str):
        if guard.store.task(task_id) is None:
            raise HTTPException(404, "Task not found")
        return guard.store.audit(task_id)

    @app.delete("/tasks/{task_id}", dependencies=[Depends(admin)])
    def revoke(task_id: str):
        if guard.store.task(task_id) is None:
            raise HTTPException(404, "Task not found")
        guard.store.revoke(task_id)
        return {"revoked": True}

    from agentguard.console import install_console

    install_console(app, admin, get_planner)
    return app
