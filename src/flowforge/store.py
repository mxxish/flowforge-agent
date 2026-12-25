"""SQLite-backed checkpoint and execution trace store."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any


class RunStore:
    def __init__(self, db_path: Path = Path("data/flowforge.db")) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    workflow_name TEXT NOT NULL,
                    status TEXT NOT NULL,
                    workflow_json TEXT NOT NULL,
                    context_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS step_traces (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    step_id TEXT NOT NULL,
                    tool TEXT NOT NULL,
                    status TEXT NOT NULL,
                    attempts INTEGER NOT NULL,
                    duration_ms REAL NOT NULL,
                    output_json TEXT,
                    error TEXT,
                    timestamp REAL NOT NULL,
                    FOREIGN KEY (run_id) REFERENCES runs (run_id)
                )
                """
            )

    def create_run(self, run_id: str, workflow_name: str, workflow_json: str, status: str = "running") -> None:
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO runs (run_id, workflow_name, status, workflow_json, context_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (run_id, workflow_name, status, workflow_json, json.dumps({}), now, now),
            )

    def update_run(self, run_id: str, status: str, context: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE runs SET status = ?, context_json = ?, updated_at = ? WHERE run_id = ?",
                (status, json.dumps(context), time.time(), run_id),
            )

    def record_step(
        self,
        run_id: str,
        step_id: str,
        tool: str,
        status: str,
        attempts: int,
        duration_ms: float,
        output: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO step_traces (run_id, step_id, tool, status, attempts, duration_ms, output_json, error, timestamp)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    step_id,
                    tool,
                    status,
                    attempts,
                    round(duration_ms, 3),
                    json.dumps(output) if output is not None else None,
                    error,
                    time.time(),
                ),
            )

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if row is None:
                return None
            traces = conn.execute(
                "SELECT step_id, tool, status, attempts, duration_ms, output_json, error, timestamp FROM step_traces WHERE run_id = ? ORDER BY id ASC",
                (run_id,),
            ).fetchall()
        return {
            "run_id": row["run_id"],
            "workflow_name": row["workflow_name"],
            "status": row["status"],
            "workflow": json.loads(row["workflow_json"]),
            "context": json.loads(row["context_json"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "traces": [
                {
                    "step_id": t["step_id"],
                    "tool": t["tool"],
                    "status": t["status"],
                    "attempts": t["attempts"],
                    "duration_ms": t["duration_ms"],
                    "output": json.loads(t["output_json"]) if t["output_json"] else None,
                    "error": t["error"],
                    "timestamp": t["timestamp"],
                }
                for t in traces
            ],
        }

    def list_runs(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT run_id, workflow_name, status, created_at, updated_at FROM runs ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]
