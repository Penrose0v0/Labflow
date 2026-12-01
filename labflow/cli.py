"""Command-line interface."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Callable, Optional

import typer

from . import __version__
from .config import load_config
from .db import ACTIVE, Run
from .errors import LabflowError
from .runs import Project
from .workspace import init_workspace

app = typer.Typer(
    name="labflow",
    help="Local-first research workspace with remote execution over SSH.",
    add_completion=False,
    no_args_is_help=True,
    pretty_exceptions_enable=False,
    context_settings={"help_option_names": ["-h", "--help"]},
)


def _fail(exc: Exception, code: int = 1) -> None:
    typer.echo(f"error: {exc}", err=True)
    raise typer.Exit(code)


def _guard(fn: Callable[[], None]) -> None:
    try:
        fn()
    except LabflowError as exc:
        _fail(exc, exc.exit_code)
    except KeyboardInterrupt:
        raise typer.Exit(130)


def _project() -> Project:
    return Project(load_config())


def _emit_json(data) -> None:
    typer.echo(json.dumps(data, indent=2, ensure_ascii=False, default=str))


def _version(value: bool) -> None:
    if value:
        typer.echo(f"labflow {__version__}")
        raise typer.Exit()


@app.callback()
def _root(
    version: bool = typer.Option(False, "--version", callback=_version, is_eager=True, help="Show version and exit."),
) -> None:
    """Labflow: manage a research workspace and run code on remote servers."""


# --------------------------------------------------------------------------- init
@app.command()
def init(
    path: Path = typer.Argument(Path("."), help="Directory to initialise (created if missing)."),
    name: Optional[str] = typer.Option(None, "--name", help="Project name (default: directory name)."),
    force: bool = typer.Option(False, "--force", help="Overwrite the generated template files if they exist."),
) -> None:
    """Initialise a research workspace (labflow.yaml, AGENTS.md, directory skeleton)."""

    def go() -> None:
        created = init_workspace(path, name=name, force=force)
        root = path.resolve()
        if created:
            typer.echo(f"initialised workspace at {root}")
            for c in created:
                typer.echo(f"  + {c}")
        else:
            typer.echo(f"workspace at {root} already initialised; nothing to do")
        typer.echo("next: add your servers to labflow.yaml, then run `labflow status`")

    _guard(go)


# --------------------------------------------------------------------------- sync
@app.command()
def sync(
    server: str = typer.Argument(..., help="Server name from labflow.yaml."),
    delete: bool = typer.Option(False, "--delete", help="Also delete remote files that no longer exist locally (inside synced dirs only)."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show what would be transferred."),
    verbose: bool = typer.Option(False, "-v", "--verbose", help="Show transferred files."),
) -> None:
    """Incrementally upload the code in sync.include to the server's workspace."""

    def go() -> None:
        proj = _project()
        if delete and not dry_run:
            typer.echo(f"warning: --delete removes remote files under {proj.cfg.sync.include} that are absent locally", err=True)
        ws, paths = proj.sync(server, delete=delete, dry_run=dry_run, verbose=verbose)
        host = proj.cfg.server(server).host
        verb = "would sync" if dry_run else "synced"
        typer.echo(f"{verb} {', '.join(paths)} -> {host}:{ws}")

    _guard(go)


# --------------------------------------------------------------------------- exec
@app.command()
def exec(  # noqa: A001 - mirrors the CLI verb
    server: str = typer.Argument(..., help="Server name from labflow.yaml."),
    command: str = typer.Argument(..., help="Shell command, run inside the remote workspace."),
    no_sync: bool = typer.Option(False, "--no-sync", help="Skip the code sync step."),
    cwd: Optional[str] = typer.Option(None, "--cwd", help="Run in this directory (relative to the workspace)."),
    verbose: bool = typer.Option(False, "-v", "--verbose", help="Show synced files."),
) -> None:
    """Sync code, then run a command in the foreground on the server (exit code is passed through)."""

    def go() -> None:
        proj = _project()
        rc = proj.exec(server, command, sync=not no_sync, cwd=cwd, verbose=verbose)
        raise typer.Exit(rc)

    _guard(go)


# --------------------------------------------------------------------------- submit
@app.command()
def submit(
    server: str = typer.Argument(..., help="Server name from labflow.yaml."),
    command: str = typer.Argument(..., help="Shell command to run in the background."),
    name: Optional[str] = typer.Option(None, "--name", "-n", help="Human-readable experiment name."),
    output: Optional[str] = typer.Option(None, "--output", "-o", help="Remote directory where the run writes its results (default source for `pull`)."),
    no_sync: bool = typer.Option(False, "--no-sync", help="Skip the code sync step."),
    no_snapshot: bool = typer.Option(False, "--no-snapshot", help="Run directly in the workspace instead of a frozen code snapshot."),
    sbatch: list[str] = typer.Option([], "--sbatch", help="Extra #SBATCH option for slurm servers, e.g. --sbatch=--gres=gpu:2 (repeatable)."),
    json_out: bool = typer.Option(False, "--json", help="Print the run record as JSON."),
    verbose: bool = typer.Option(False, "-v", "--verbose", help="Show synced files."),
) -> None:
    """Launch a background run (nohup or sbatch) in a frozen code snapshot and record it."""

    def go() -> None:
        proj = _project()
        run = proj.submit(
            server, command, name=name, output=output, sync=not no_sync, snapshot=not no_snapshot,
            sbatch_extra=list(sbatch), verbose=verbose,
        )
        if json_out:
            _emit_json(run.to_dict())
            return
        kind = "slurm job" if run.scheduler == "slurm" else "pid"
        typer.echo(f"submitted {run.run_id} on {run.server} ({kind} {run.job_id})")
        typer.echo(f"  command: {run.command}")
        typer.echo(f"  workdir: {run.remote_workdir}")
        typer.echo(f"  logs:    labflow logs {run.run_id} -f")

    _guard(go)


# --------------------------------------------------------------------------- status
def _fmt_table(rows: list[list[str]], headers: list[str]) -> str:
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))
    fmt = "  ".join("{:<%d}" % w for w in widths)
    lines = [fmt.format(*headers).rstrip()]
    for row in rows:
        lines.append(fmt.format(*row).rstrip())
    return "\n".join(lines)


def _status_cell(run: Run) -> str:
    s = run.status
    if run.check_error:
        s += "?"
    if run.exit_code is not None and run.status not in ACTIVE:
        s += f" ({run.exit_code})"
    return s


def _short(text: str, n: int) -> str:
    text = text.replace("\n", " ")
    return text if len(text) <= n else text[: n - 1] + "…"


@app.command()
def status(
    run_id: Optional[str] = typer.Argument(None, help="Show full details for one run (id or unique prefix)."),
    json_out: bool = typer.Option(False, "--json", help="Machine-readable output."),
    no_refresh: bool = typer.Option(False, "--no-refresh", help="Do not contact servers; show cached state."),
    all_runs: bool = typer.Option(False, "--all", "-a", help="List every run, not just active ones and the most recent."),
    limit: int = typer.Option(10, "--limit", help="How many finished runs to list (ignored with --all)."),
    server: Optional[str] = typer.Option(None, "--server", "-s", help="Only this server."),
) -> None:
    """Show server reachability and the state of runs (refreshed from the servers)."""

    def go() -> None:
        proj = _project()
        if run_id:
            run = proj.db.get_run(run_id)
            if not no_refresh:
                proj.refresh([run])
            if json_out:
                _emit_json(run.to_dict())
                return
            d = run.to_dict()
            for key in ("run_id", "name", "status", "exit_code", "server", "host", "scheduler", "job_id", "command",
                        "remote_workspace", "remote_workdir", "remote_run_dir", "snapshot", "output_path", "stdout_path",
                        "stderr_path", "created_at", "started_at", "finished_at", "last_checked_at", "check_error",
                        "stop_requested", "labflow_version"):
                typer.echo(f"{key:<17} {d[key] if d[key] is not None else '-'}")
            if run.git:
                typer.echo("git:")
                for g in run.git:
                    dirty = f" (+{g['dirty_files']} uncommitted)" if g.get("dirty") else ""
                    typer.echo(f"  {g['path']:<24} {g.get('branch') or '-'} {(g.get('commit') or '-')[:12]}{dirty}")
            if run.env:
                typer.echo("env:")
                for k, v in run.env.items():
                    typer.echo(f"  {k}={v}")
            if run.sbatch:
                typer.echo("sbatch:")
                for line in run.sbatch:
                    typer.echo(f"  {line}")
            return

        servers = proj.check_servers([server] if server else None) if not no_refresh else {}
        runs = proj.db.list_runs(server=server)
        active = [r for r in runs if r.is_active]
        if not no_refresh and active:
            # Skip servers that just failed the ping; mark their runs stale instead of waiting again.
            reachable = [r for r in active if servers.get(r.server, {}).get("reachable", True)]
            proj.refresh(reachable)
            for r in active:
                if r not in reachable:
                    r.check_error = servers[r.server].get("error") or "server unreachable"
                    proj.db.save_run(r)
        if not all_runs:
            active_now = [r for r in runs if r.is_active]
            finished = [r for r in runs if not r.is_active][:limit]
            runs = active_now + finished
        if json_out:
            _emit_json({"servers": servers, "runs": [r.to_dict() for r in runs]})
            return
        if servers:
            typer.echo("servers:")
            for sname, info in servers.items():
                state = "ok" if info["reachable"] else f"unreachable ({info['error']})"
                typer.echo(f"  {sname:<12} {info['host']:<20} {info['scheduler']:<7} {state}")
            typer.echo("")
        if not runs:
            typer.echo("no runs yet; use `labflow submit <server> \"<command>\"`")
            return
        rows = [
            [r.run_id, _short(r.name or "-", 20), r.server, _status_cell(r), r.job_id or "-", r.created_at, _short(r.command, 48)]
            for r in runs
        ]
        typer.echo(_fmt_table(rows, ["RUN", "NAME", "SERVER", "STATUS", "JOB", "CREATED", "COMMAND"]))
        stale = [r for r in runs if r.check_error]
        if stale:
            typer.echo("")
            typer.echo("? = status could not be refreshed (last known state shown):")
            for r in stale:
                typer.echo(f"  {r.run_id}: {r.check_error}")

    _guard(go)


# --------------------------------------------------------------------------- logs
@app.command()
def logs(
    run_id: str = typer.Argument(..., help="Run id or unique prefix."),
    lines: int = typer.Option(50, "-n", "--lines", help="Number of trailing lines per file."),
    follow: bool = typer.Option(False, "-f", "--follow", help="Keep streaming new output (Ctrl-C to stop)."),
    stream: str = typer.Option("both", "--stream", help="stdout | stderr | both"),
) -> None:
    """Show the tail of a run's stdout/stderr from the server."""

    def go() -> None:
        if stream not in ("stdout", "stderr", "both"):
            raise LabflowError("--stream must be stdout, stderr or both")
        proj = _project()
        run = proj.db.get_run(run_id)
        rc = proj.logs(run, lines=lines, follow=follow, stream=stream)
        raise typer.Exit(0 if rc in (0, 130) else rc)

    _guard(go)


# --------------------------------------------------------------------------- stop
@app.command()
def stop(
    run_id: str = typer.Argument(..., help="Run id or unique prefix."),
    force: bool = typer.Option(False, "--force", help="SIGKILL if the run ignores SIGTERM after the grace period."),
    grace: int = typer.Option(10, "--grace", help="Seconds to wait for a clean exit after SIGTERM."),
    json_out: bool = typer.Option(False, "--json", help="Machine-readable output."),
) -> None:
    """Stop one run: SIGTERM to its process group, or scancel for slurm. Never touches other processes."""

    def go() -> None:
        proj = _project()
        run = proj.db.get_run(run_id)
        outcome = proj.stop(run, grace=grace, force=force)
        if json_out:
            _emit_json({"outcome": outcome, "run": run.to_dict()})
        else:
            msg = {
                "not_running": "was not running",
                "terminated": "terminated",
                "killed": "killed (SIGKILL)",
                "cancelled": "cancelled (scancel)",
                "still_running": "still running after grace period (retry with --force)",
            }.get(outcome, outcome)
            typer.echo(f"{run.run_id}: {msg}; status now {run.status}")
        if outcome == "still_running":
            raise typer.Exit(1)

    _guard(go)


# --------------------------------------------------------------------------- pull
@app.command()
def pull(
    run_id: str = typer.Argument(..., help="Run id or unique prefix."),
    src: Optional[str] = typer.Option(None, "--src", help="Remote directory to fetch (default: the run's --output dir, else its logs)."),
    dest: Optional[Path] = typer.Option(None, "--dest", help="Local directory (default: results/<run-id>/)."),
    all_files: bool = typer.Option(False, "--all", help="Also fetch checkpoints/weights (*.ckpt *.pt *.pth *.safetensors)."),
    dry_run: bool = typer.Option(False, "--dry-run", help="List what would be fetched."),
    verbose: bool = typer.Option(False, "-v", "--verbose", help="Show transferred files."),
    json_out: bool = typer.Option(False, "--json", help="Machine-readable output."),
) -> None:
    """Copy a run's results (or any remote directory) back into results/."""

    def go() -> None:
        proj = _project()
        run = proj.db.get_run(run_id)
        remote_src, local = proj.pull(run, src=src, dest=dest, include_weights=all_files, verbose=verbose, dry_run=dry_run)
        if json_out:
            _emit_json({"run_id": run.run_id, "src": f"{run.host}:{remote_src}", "dest": str(local), "dry_run": dry_run})
        else:
            verb = "would pull" if dry_run else "pulled"
            typer.echo(f"{verb} {run.host}:{remote_src} -> {local}")

    _guard(go)


def _restore_frozen_env() -> None:
    """Undo the loader-path changes a PyInstaller bundle makes, so that ssh, rsync,
    git and bash run against the system libraries rather than the bundled ones.
    The bundle itself is unaffected: the dynamic loader read the variable at startup."""
    if not getattr(sys, "frozen", False):
        return
    bundle = getattr(sys, "_MEIPASS", "")
    for var in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH"):
        orig = os.environ.pop(f"{var}_ORIG", None)
        if orig is not None:
            os.environ[var] = orig
        elif var in os.environ and bundle:
            kept = [p for p in os.environ[var].split(os.pathsep) if p and not p.startswith(bundle)]
            if kept:
                os.environ[var] = os.pathsep.join(kept)
            else:
                del os.environ[var]


def main() -> None:
    _restore_frozen_env()
    app()


if __name__ == "__main__":
    main()
