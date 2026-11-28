import hmac
import os
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from agentguard.engine import Guard, TEMPLATES
from agentguard.models import Result, TaskRequest, ToolCall
from agentguard.store import Store


def create_app(root: Path | None = None, db_path: Path | None = None, admin_token: str | None = None):
    admin_token = admin_token or os.environ.get("AGENTGUARD_ADMIN_TOKEN", "")
    if len(admin_token) < 24:
        raise RuntimeError("Set AGENTGUARD_ADMIN_TOKEN to a random secret of at least 24 characters")
    guard = Guard(root or Path(os.environ.get("AGENTGUARD_SANDBOX", "sandbox")),
                  Store(db_path or Path(os.environ.get("AGENTGUARD_DB", ".agentguard/state.db"))))
    app = FastAPI(title="AgentGuard", version="0.1.0", description="Task-scoped permission firewall. HTTP execution is mocked.")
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

    return app
