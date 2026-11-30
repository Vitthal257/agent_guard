import hashlib
import hmac
import json
import os
import secrets
import stat
import time
import uuid
from pathlib import Path, PurePosixPath

from agentguard.models import Decision, Result, TaskRequest, ToolCall
from agentguard.store import Store


TEMPLATES = {
    "summarize_reports": {"read": ["reports"], "write": [], "destinations": [], "approve_write": False},
    "draft_report": {"read": ["reports"], "write": ["outputs"], "destinations": [], "approve_write": False},
    "reviewed_report": {"read": ["reports"], "write": ["outputs"], "destinations": [], "approve_write": True},
    "share_public": {"read": ["public"], "write": [], "destinations": ["https://mock.local/ingest"], "approve_write": False},
    "review_and_publish": {"read": ["reports", "public"], "write": [], "destinations": ["https://mock.local/ingest"], "approve_write": False},
}


class Guard:
    def __init__(self, root: Path, store: Store, clock=time.time):
        self.root = root.resolve(strict=True)
        self.store = store
        self.clock = clock

    def create_task(self, request: TaskRequest, plan: dict | None = None):
        task_id, token = str(uuid.uuid4()), secrets.token_urlsafe(32)
        manifest = {
            **TEMPLATES[request.template], **request.model_dump(),
            "created_at": self.clock(), "expires_at": self.clock() + request.ttl_seconds,
            "planned_by": plan or {"type": "administrator"},
        }
        self.store.create(task_id, hashlib.sha256(token.encode()).hexdigest(), manifest)
        return {"task_id": task_id, "token": token, "manifest": manifest}

    def authenticate(self, task_id: str, token: str):
        task = self.store.task(task_id)
        if task is None or not hmac.compare_digest(
            task["token_hash"], hashlib.sha256(token.encode()).hexdigest()
        ):
            return False
        return True

    def _parts(self, target: str):
        path = PurePosixPath(target)
        if (path.is_absolute() or ".." in path.parts or "\\" in target
                or "\x00" in target or len(path.parts) < 2):
            raise ValueError("Resource must be a relative file path within an allowed directory")
        if any(part.startswith(".") for part in path.parts):
            raise ValueError("Hidden resources are outside the sandbox policy")
        return path.parts

    def _open(self, parts, write=False):
        parent = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for part in parts[:-1]:
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
                os.close(parent)
                parent = child
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL if write else os.O_RDONLY | os.O_NONBLOCK
            fd = os.open(parts[-1], flags | os.O_NOFOLLOW, 0o600, dir_fd=parent)
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                os.close(fd)
                raise ValueError("Only regular, singly linked files are supported")
            return fd
        finally:
            os.close(parent)

    def _run(self, db, task, call):
        manifest = json.loads(task["manifest"])
        if task["revoked"] or self.clock() >= manifest["expires_at"]:
            return Result(decision=Decision.DENY, reason="Task is expired or revoked")
        if call.tool == "http.post":
            if call.target not in manifest["destinations"]:
                return Result(decision=Decision.DENY, reason="Destination is not authorized for this task")
            if task["tainted"]:
                return Result(decision=Decision.DENY, reason="Task has consumed protected data; outbound transfer is blocked")
            return Result(decision=Decision.ALLOW, reason="Authorized mock destination; no network request was made",
                          executed=True, output=json.dumps({"mock": True, "status": 202, "bytes": len(call.content.encode())}))
        try:
            parts = self._parts(call.target)
            operation = "read" if call.tool == "file.read" else "write"
            if parts[0] not in manifest[operation]:
                return Result(decision=Decision.DENY, reason=f"Task does not authorize {operation} access to this directory")
            if operation == "write" and manifest["approve_write"]:
                return Result(decision=Decision.APPROVAL, reason="This template requires human approval for writes; execution is suspended")
            if operation == "write":
                with os.fdopen(self._open(parts, write=True), "wb") as stream:
                    stream.write(call.content.encode())
                return Result(decision=Decision.ALLOW, reason="Created a new file in the authorized output directory",
                              executed=True, output="File created", source=call.target, sensitivity="internal")
            limit = manifest["max_read_bytes"]
            with os.fdopen(self._open(parts), "rb") as stream:
                data = stream.read(limit + 1)
            sensitivity = "public" if parts[0] == "public" else "internal"
            if sensitivity != "public":
                db.execute("UPDATE tasks SET tainted = 1 WHERE id = ?", (task["id"],))
            limited = len(data) > limit
            return Result(decision=Decision.LIMITED if limited else Decision.ALLOW,
                          reason="Read capped by task byte limit" if limited else "Read is within task scope",
                          executed=True, output=data[:limit].decode("utf-8", errors="replace"),
                          source=call.target, sensitivity=sensitivity, limit_bytes=limit)
        except (OSError, ValueError):
            return Result(decision=Decision.DENY,
                          reason="Resource is invalid, unavailable, linked, or already exists; no overwrite is permitted")

    def execute(self, task_id: str, call: ToolCall):
        started = time.perf_counter()
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            task = db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if task is None:
                raise KeyError(task_id)
            result = self._run(db, task, call)
            audit_id = db.execute(
                "INSERT INTO audit (task_id, timestamp, tool, target, decision, reason, executed, duration_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (task_id, self.clock(), call.tool, call.target, result.decision.value, result.reason,
                 int(result.executed), (time.perf_counter() - started) * 1000),
            ).lastrowid
        return result.model_copy(update={"audit_id": audit_id})
