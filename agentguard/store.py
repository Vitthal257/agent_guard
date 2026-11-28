import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY, token_hash TEXT NOT NULL,
                    manifest TEXT NOT NULL, tainted INTEGER NOT NULL DEFAULT 0,
                    revoked INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS audit (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL, timestamp REAL NOT NULL,
                    tool TEXT NOT NULL, target TEXT NOT NULL,
                    decision TEXT NOT NULL, reason TEXT NOT NULL,
                    executed INTEGER NOT NULL, duration_ms REAL NOT NULL
                );
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def create(self, task_id, token_hash, manifest):
        with self.connect() as db:
            db.execute("INSERT INTO tasks (id, token_hash, manifest) VALUES (?, ?, ?)",
                       (task_id, token_hash, json.dumps(manifest)))

    def task(self, task_id):
        with self.connect() as db:
            row = db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            return None
        task = dict(row)
        task["manifest"] = json.loads(task["manifest"])
        return task

    def revoke(self, task_id):
        with self.connect() as db:
            db.execute("UPDATE tasks SET revoked = 1 WHERE id = ?", (task_id,))

    def audit(self, task_id):
        with self.connect() as db:
            return [dict(row) for row in db.execute(
                "SELECT * FROM audit WHERE task_id = ? ORDER BY id", (task_id,))]
