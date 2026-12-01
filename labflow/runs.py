"""Orchestration for exec / submit / status / logs / stop / pull."""

from __future__ import annotations

import secrets
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import __version__, scripts
from .config import Config, ServerConfig, mask_secrets
from .db import (ACTIVE, COMPLETED, FAILED, LOST, QUEUED, RUNNING, STOPPED, SUBMITTED, Database, Run, utcnow)
from .errors import LabflowError, RemoteCommandError
from .remote import Remote, make_remote
from .shell import env_exports, quote
from .sync import pull_files, resolve_remote_path, resolve_workspace, snapshot_script, sync_code

RUNS_SUBDIR = ".labflow/runs"
PULL_WEIGHT_EXCLUDES = ["*.ckpt", "*.pt", "*.pth", "*.safetensors"]
RUN_DIR_EXCLUDES = ["code/", "env.sh"]


def new_run_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"{stamp}-{secrets.token_hex(2)}"


class Project:
    """Config + state database + remote factory, shared by all commands."""

    def __init__(self, cfg: Config, db: Database | None = None, remote_factory=make_remote):
        self.cfg = cfg
        self.db = db or Database(cfg.db_path)
        self._remote_factory = remote_factory
        self._remotes: dict[str, Remote] = {}

    def remote(self, server: ServerConfig) -> Remote:
        if server.name not in self._remotes:
            self._remotes[server.name] = self._remote_factory(server.host)
        return self._remotes[server.name]

    def workspace(self, server: ServerConfig, refresh: bool = False) -> str:
        return resolve_workspace(self.remote(server), server, self.db, refresh=refresh)

    # ---- sync / exec ---------------------------------------------------
    def sync(self, server_name: str, delete: bool = False, dry_run: bool = False, verbose: bool = False) -> tuple[str, list[str]]:
        server = self.cfg.server(server_name)
        ws = self.workspace(server)
        synced = sync_code(self.cfg, server, self.remote(server), ws, delete=delete, dry_run=dry_run, verbose=verbose)
        return ws, synced

    def exec(self, server_name: str, command: str, sync: bool = True, cwd: str | None = None, verbose: bool = False) -> int:
        server = self.cfg.server(server_name)
        remote = self.remote(server)
        ws = self.workspace(server)
        if sync:
            sync_code(self.cfg, server, remote, ws, verbose=verbose)
        workdir = ws if not cwd else (cwd if cwd.startswith("/") else f"{ws}/{cwd}")
        script = "\n".join(
            [
                f"export LABFLOW_WORKSPACE={quote(ws)}",
                f"export LABFLOW_SERVER={quote(server.name)}",
                env_exports(server.env),
                f'cd -- {quote(workdir)} || {{ echo "labflow: cannot cd to {quote(workdir)}" >&2; exit 97; }}',
                command,
            ]
        )
        return remote.stream(script)

    # ---- submit --------------------------------------------------------
    def submit(
        self,
        server_name: str,
        command: str,
        name: str | None = None,
        output: str | None = None,
        sync: bool = True,
        snapshot: bool = True,
        sbatch_extra: list[str] | None = None,
        verbose: bool = False,
    ) -> Run:
        from .gitinfo import collect_git_info

        server = self.cfg.server(server_name)
        remote = self.remote(server)
        ws = self.workspace(server)
        if sync:
            sync_code(self.cfg, server, remote, ws, verbose=verbose)

        run_id = new_run_id()
        run_dir = f"{ws}/{RUNS_SUBDIR}/{run_id}"
        workdir = f"{run_dir}/code" if snapshot else ws
        sbatch_lines: list[str] | None = None
        if server.scheduler == "slurm":
            sbatch_lines = server.sbatch_lines() + [f"#SBATCH {a}" for a in (sbatch_extra or [])]
        elif sbatch_extra:
            raise LabflowError(f"--sbatch options given but server {server.name!r} does not use slurm")

        run = Run(
            run_id=run_id,
            name=name,
            server=server.name,
            host=server.host,
            scheduler=server.scheduler,
            command=command,
            remote_workspace=ws,
            remote_run_dir=run_dir,
            remote_workdir=workdir,
            snapshot=snapshot,
            status=SUBMITTED,
            stdout_path=f"{run_dir}/stdout.log",
            stderr_path=f"{run_dir}/stderr.log",
            output_path=_abs_output(output, ws),
            git=collect_git_info(self.cfg.root, self.cfg.sync.include),
            env=mask_secrets(server.env),
            sbatch=sbatch_lines or [],
            labflow_version=__version__,
        )

        wrapper = scripts.run_wrapper(
            run_id=run_id,
            run_dir=run_dir,
            workdir=workdir,
            workspace=ws,
            server=server.name,
            command=command,
            env=server.env,
            sbatch_lines=sbatch_lines,
        )
        snap = None
        if snapshot:
            snap = snapshot_script(self.cfg.sync.include, self.cfg.sync.all_excludes, ws, workdir)
        meta = scripts.meta_json(run)
        env_sh = scripts.env_file(server.env)
        launch = scripts.launch_slurm if server.scheduler == "slurm" else scripts.launch_direct
        script = launch(run_dir, wrapper, env_sh, meta, snap, output=output, workspace=ws)

        res = remote.check(script, "submitting run")
        job = res.marked("JOB") if server.scheduler == "slurm" else res.marked("PID")
        if not job:
            raise RemoteCommandError(f"submit did not return a job/process id; output was: {res.stdout[-500:]}")
        run.job_id = job
        if output:
            run.output_path = res.marked("OUT") or run.output_path
        if server.scheduler == "slurm":
            run.status = QUEUED
        self.db.insert_run(run)
        return run

    # ---- status --------------------------------------------------------
    def refresh(self, runs: list[Run]) -> dict[str, str | None]:
        """Update the status of the given runs from their servers. Returns {server: error or None}."""
        by_server: dict[str, list[Run]] = {}
        for r in runs:
            by_server.setdefault(r.server, []).append(r)
        results: dict[str, str | None] = {}

        def work(server_name: str, group: list[Run]) -> tuple[str, str | None]:
            try:
                server = self.cfg.server(server_name)
            except LabflowError as exc:
                return server_name, str(exc)
            remote = self.remote(server)
            entries = [
                {"run_id": r.run_id, "scheduler": r.scheduler, "run_dir": r.remote_run_dir, "job_id": r.job_id or ""}
                for r in group
            ]
            try:
                res = remote.run(scripts.status_check(entries), timeout=120)
            except LabflowError as exc:
                return server_name, str(exc)
            if res.marked("PING") != "ok":
                return server_name, f"status script failed on {server.host}: {(res.stderr or res.stdout).strip()[-300:]}"
            seen = {}
            for fields in res.marked_lines():
                if fields[0] in ("PING",):
                    continue
                seen[fields[0]] = fields
            for r in group:
                if r.run_id in seen:
                    _apply(r, seen[r.run_id])
                    r.check_error = None
                else:
                    r.check_error = "no status reported"
                r.last_checked_at = utcnow()
            return server_name, None

        with ThreadPoolExecutor(max_workers=8) as pool:
            for server_name, err in pool.map(lambda kv: work(*kv), by_server.items()):
                results[server_name] = err
                if err:
                    for r in by_server[server_name]:
                        r.check_error = err
                        r.last_checked_at = utcnow()
        for r in runs:
            self.db.save_run(r)
        return results

    def check_servers(self, names: list[str] | None = None) -> dict[str, dict[str, Any]]:
        servers = [self.cfg.server(n) for n in names] if names else list(self.cfg.servers.values())

        def work(server: ServerConfig) -> tuple[str, dict[str, Any]]:
            info: dict[str, Any] = {"host": server.host, "scheduler": server.scheduler, "workspace": server.workspace}
            try:
                res = self.remote(server).run(scripts.ping(), timeout=60)
                ok = res.marked("PING") == "ok"
                info["reachable"] = ok
                info["error"] = None if ok else (res.stderr.strip()[-300:] or f"exit {res.returncode}")
            except LabflowError as exc:
                info["reachable"] = False
                info["error"] = str(exc)
            return server.name, info

        with ThreadPoolExecutor(max_workers=8) as pool:
            return dict(pool.map(work, servers))

    # ---- logs / stop / pull --------------------------------------------
    def logs(self, run: Run, lines: int = 50, follow: bool = False, stream: str = "both") -> int:
        server = self.cfg.server(run.server)
        files = {"stdout": [run.stdout_path], "stderr": [run.stderr_path], "both": [run.stdout_path, run.stderr_path]}[stream]
        script = scripts.tail_logs(files, lines, follow)
        return self.remote(server).stream(script, tty=False)

    def stop(self, run: Run, grace: int = 10, force: bool = False) -> str:
        server = self.cfg.server(run.server)
        if run.scheduler == "slurm":
            if not run.job_id:
                raise LabflowError(f"run {run.run_id} has no slurm job id recorded")
            script = scripts.stop_slurm(run.remote_run_dir, run.run_id, run.job_id)
        else:
            script = scripts.stop_direct(run.remote_run_dir, grace, force)
        res = self.remote(server).check(script, "stopping run", timeout=grace + 60)
        outcome = res.marked("STOP") or "unknown"
        if outcome == "mismatch":
            raise LabflowError(
                f"refusing to cancel slurm job {run.job_id}: it is not labflow-{run.run_id} any more"
            )
        if outcome in ("terminated", "killed", "cancelled"):
            run.stop_requested = True
        self.db.save_run(run)
        self.refresh([run])
        return outcome

    def pull(self, run: Run, src: str | None = None, dest: Path | None = None, include_weights: bool = False,
             verbose: bool = False, dry_run: bool = False) -> tuple[str, Path]:
        server = self.cfg.server(run.server)
        remote = self.remote(server)
        remote_src = resolve_remote_path(remote, src or run.output_path or run.remote_run_dir, run.remote_workspace, server.env)
        local = dest or (self.cfg.root / "results" / run.run_id)
        excludes = [] if include_weights else list(PULL_WEIGHT_EXCLUDES)
        if remote_src.rstrip("/") == run.remote_run_dir.rstrip("/"):
            excludes += RUN_DIR_EXCLUDES
        pull_files(remote, remote_src, local, excludes, verbose=verbose, dry_run=dry_run)
        return remote_src, local


def _abs_output(output: str | None, ws: str) -> str | None:
    """Keep `~`/`$VAR` paths as written (expanded on the server at pull time); anchor relative ones."""
    if not output:
        return None
    if output.startswith("/") or output.startswith("~") or output.startswith("$"):
        return output
    return f"{ws}/{output}"


def _apply(run: Run, fields: list[str]) -> None:
    """Map a status line (id, kind, exit, stopflag, slurm_state, started, finished) onto the run."""
    fields = fields + [""] * (7 - len(fields))
    _, kind, exit_s, stop_s, slurm_state, started, finished = fields[:7]
    stop_requested = stop_s == "1" or run.stop_requested
    exit_code = int(exit_s) if exit_s.lstrip("-").isdigit() else None
    if started:
        run.started_at = started
    if finished:
        run.finished_at = finished

    if kind == "running":
        run.status = RUNNING
    elif kind == "exited":
        run.exit_code = exit_code
        run.status = _from_exit(exit_code, stop_requested)
    elif kind == "lost":
        run.status = STOPPED if stop_requested else LOST
    elif kind == "missing":
        run.status = LOST
        run.check_error = "run directory not found on server"
    elif kind == "slurm":
        st = slurm_state.upper()
        if st in ("RUNNING", "COMPLETING"):
            run.status = RUNNING
        elif st in ("PENDING", "CONFIGURING", "SUSPENDED", "REQUEUED", "RESIZING"):
            run.status = QUEUED
        else:
            run.status = QUEUED
    elif kind == "slurm_done":
        st = slurm_state.upper()
        if exit_code is not None:
            run.exit_code = exit_code
            run.status = _from_exit(exit_code, stop_requested or st.startswith("CANCELLED"))
        elif st.startswith("CANCELLED") or stop_requested:
            run.status = STOPPED
        elif st in ("COMPLETED",):
            run.status = COMPLETED
            run.exit_code = 0
        elif st in ("FAILED", "TIMEOUT", "NODE_FAIL", "OUT_OF_MEMORY", "BOOT_FAIL", "DEADLINE", "PREEMPTED"):
            run.status = FAILED
        elif st in ("PENDING", "RUNNING"):
            run.status = RUNNING if st == "RUNNING" else QUEUED
        else:
            run.status = LOST
    if run.status not in ACTIVE and not run.finished_at:
        run.finished_at = utcnow()
    run.stop_requested = stop_requested


def _from_exit(exit_code: int | None, stop_requested: bool) -> str:
    if stop_requested:
        return STOPPED
    if exit_code == 0:
        return COMPLETED
    return FAILED
