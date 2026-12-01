"""SQLite state in `.labflow/state.db`."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .errors import LabflowError

# Run status values (terminal ones listed in TERMINAL).
SUBMITTED = "submitted"   # launched, not yet observed running
QUEUED = "queued"         # waiting in the scheduler queue (slurm)
RUNNING = "running"
COMPLETED = "completed"   # exit code 0
FAILED = "failed"         # non-zero exit code or scheduler failure
STOPPED = "stopped"       # stopped by `labflow stop` or cancelled
LOST = "lost"             # not running and no exit status (node reboot, kill -9, ...)
TERMINAL = {COMPLETED, FAILED, STOPPED, LOST}
ACTIVE = {SUBMITTED, QUEUED, RUNNING}


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class Run:
    run_id: str
    server: str
    host: str
    scheduler: str
    command: str
    name: str | None = None
    remote_workspace: str = ""
    remote_run_dir: str = ""
    remote_workdir: str = ""          # directory the command runs in (snapshot or workspace)
    snapshot: bool = True
    status: str = SUBMITTED
    exit_code: int | None = None
    job_id: str | None = None         # PID (direct) or Slurm job id
    pgid: str | None = None
    stdout_path: str = ""
    stderr_path: str = ""
    output_path: str | None = None    # user-declared remote output directory
    created_at: str = field(default_factory=utcnow)
    started_at: str | None = None
    finished_at: str | None = None
    last_checked_at: str | None = None
    check_error: str | None = None    # last refresh failure (status may be stale)
    stop_requested: bool = False
    git: list[dict[str, Any]] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    sbatch: list[str] = field(default_factory=list)
    labflow_version: str = ""

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["status_fresh"] = self.check_error is None
        return d

    @property
    def is_active(self) -> bool:
        return self.status in ACTIVE


_JSON_FIELDS = {"git", "env", "sbatch"}
_BOOL_FIELDS = {"snapshot", "stop_requested"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    server TEXT NOT NULL,
    host TEXT NOT NULL,
    scheduler TEXT NOT NULL,
    command TEXT NOT NULL,
    name TEXT,
    remote_workspace TEXT,
    remote_run_dir TEXT,
    remote_workdir TEXT,
    snapshot INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL,
    exit_code INTEGER,
    job_id TEXT,
    pgid TEXT,
    stdout_path TEXT,
    stderr_path TEXT,
    output_path TEXT,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    last_checked_at TEXT,
    check_error TEXT,
    stop_requested INTEGER NOT NULL DEFAULT 0,
    git TEXT NOT NULL DEFAULT '[]',
    env TEXT NOT NULL DEFAULT '{}',
    sbatch TEXT NOT NULL DEFAULT '[]',
    labflow_version TEXT
);
CREATE INDEX IF NOT EXISTS idx_runs_created ON runs(created_at);
CREATE TABLE IF NOT EXISTS server_cache (
    server TEXT PRIMARY KEY,
    host TEXT NOT NULL,
    workspace_cfg TEXT NOT NULL,
    workspace_abs TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


# Bump when the schema changes, adding the migration for older databases below.
# Version 0 (unstamped) databases from labflow 0.1.0 already have the v1 layout.
# A database stamped with a newer version is refused rather than modified, so a
# downgraded labflow binary never rewrites run records it does not understand.
SCHEMA_VERSION = 1


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path), timeout=30)
        self.conn.row_factory = sqlite3.Row
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            self.conn.close()
            raise LabflowError(
                f"{self.path} was written by a newer labflow (schema {version}, this build supports "
                f"{SCHEMA_VERSION}); upgrade labflow to use this workspace"
            )
        self.conn.executescript(SCHEMA)
        if version < SCHEMA_VERSION:
            with self.conn:
                self.conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def close(self) -> None:
        self.conn.close()

    # ---- runs ----------------------------------------------------------
    @staticmethod
    def _encode(run: Run) -> dict[str, Any]:
        d = asdict(run)
        for k in _JSON_FIELDS:
            d[k] = json.dumps(d[k], ensure_ascii=False)
        for k in _BOOL_FIELDS:
            d[k] = 1 if d[k] else 0
        return d

    @staticmethod
    def _decode(row: sqlite3.Row) -> Run:
        d = dict(row)
        for k in _JSON_FIELDS:
            d[k] = json.loads(d[k] or ("{}" if k == "env" else "[]"))
        for k in _BOOL_FIELDS:
            d[k] = bool(d[k])
        names = {f.name for f in fields(Run)}
        return Run(**{k: v for k, v in d.items() if k in names})

    def insert_run(self, run: Run) -> None:
        d = self._encode(run)
        cols = ", ".join(d)
        marks = ", ".join("?" for _ in d)
        with self.conn:
            self.conn.execute(f"INSERT INTO runs ({cols}) VALUES ({marks})", list(d.values()))

    def save_run(self, run: Run) -> None:
        d = self._encode(run)
        sets = ", ".join(f"{k} = ?" for k in d if k != "run_id")
        values = [v for k, v in d.items() if k != "run_id"] + [run.run_id]
        with self.conn:
            self.conn.execute(f"UPDATE runs SET {sets} WHERE run_id = ?", values)

    def get_run(self, ref: str) -> Run:
        """Find a run by exact id or unique prefix."""
        rows = self.conn.execute("SELECT * FROM runs WHERE run_id = ?", (ref,)).fetchall()
        if not rows:
            rows = self.conn.execute(
                "SELECT * FROM runs WHERE run_id LIKE ? ORDER BY created_at DESC", (ref + "%",)
            ).fetchall()
        if not rows:
            raise LabflowError(f"no run matches {ref!r}")
        if len(rows) > 1:
            ids = ", ".join(r["run_id"] for r in rows[:5])
            raise LabflowError(f"run id {ref!r} is ambiguous: {ids}")
        return self._decode(rows[0])

    def list_runs(self, server: str | None = None, active_only: bool = False, limit: int | None = None) -> list[Run]:
        sql = "SELECT * FROM runs"
        clauses, params = [], []
        if server:
            clauses.append("server = ?")
            params.append(server)
        if active_only:
            clauses.append("status IN (%s)" % ",".join("?" for _ in ACTIVE))
            params.extend(sorted(ACTIVE))
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at DESC, run_id DESC"
        if limit:
            sql += f" LIMIT {int(limit)}"
        return [self._decode(r) for r in self.conn.execute(sql, params).fetchall()]

    # ---- server cache --------------------------------------------------
    def cached_workspace(self, server: str, host: str, workspace_cfg: str) -> str | None:
        row = self.conn.execute("SELECT * FROM server_cache WHERE server = ?", (server,)).fetchone()
        if row and row["host"] == host and row["workspace_cfg"] == workspace_cfg:
            return row["workspace_abs"]
        return None

    def cache_workspace(self, server: str, host: str, workspace_cfg: str, workspace_abs: str) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO server_cache (server, host, workspace_cfg, workspace_abs, updated_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (server, host, workspace_cfg, workspace_abs, utcnow()),
            )
