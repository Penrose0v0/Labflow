"""One-way incremental code sync (local -> remote) built on rsync."""

from __future__ import annotations

import sys
from pathlib import Path

from .config import Config, ServerConfig
from .db import Database
from .errors import SyncError
from .remote import Remote
from .shell import env_exports, quote, remote_expr


def resolve_workspace(remote: Remote, server: ServerConfig, db: Database | None = None, refresh: bool = False) -> str:
    """Create the remote workspace if needed and return its absolute path.

    The configured value may contain `~` or `$VAR`; it is expanded on the
    remote side. The result is cached in the state db per (server, host, value).
    """
    if db is not None and not refresh:
        cached = db.cached_workspace(server.name, server.host, server.workspace)
        if cached:
            return cached
    expr = remote_expr(server.workspace)
    script = (
        f'mkdir -p -- {expr} && cd -- {expr} && printf "LF\\tWS\\t%s\\n" "$(pwd -P)"'
    )
    res = remote.check(script, f"resolving workspace {server.workspace!r}")
    ws = res.marked("WS")
    if not ws or not ws.startswith("/"):
        raise SyncError(f"could not resolve remote workspace {server.workspace!r} on {server.host}")
    if db is not None:
        db.cache_workspace(server.name, server.host, server.workspace, ws)
    return ws


def resolve_remote_path(remote: Remote, path: str, workspace_abs: str, env: dict[str, str] | None = None) -> str:
    """Resolve a user-supplied remote path (absolute, `~`, `$VAR` or workspace-relative) to an absolute one.

    The server's env vars are exported first, so `$OUTPUT_ROOT/run1` works.
    """
    if path.startswith("/") and "$" not in path:
        return path
    expr = remote_expr(path)
    script = "\n".join([
        env_exports(env or {}),
        f'cd -- {quote(workspace_abs)} && cd -- {expr} && printf "LF\\tPATH\\t%s\\n" "$(pwd -P)"',
    ])
    res = remote.check(script, f"resolving remote path {path!r}")
    out = res.marked("PATH")
    if not out or not out.startswith("/"):
        raise SyncError(f"could not resolve remote path {path!r}")
    return out


def local_sources(cfg: Config) -> tuple[list[str], list[str]]:
    """Split configured include paths into (existing, missing)."""
    existing, missing = [], []
    for inc in cfg.sync.include:
        if (cfg.root / inc).exists():
            existing.append(inc)
        else:
            missing.append(inc)
    return existing, missing


def sync_code(
    cfg: Config,
    server: ServerConfig,
    remote: Remote,
    workspace_abs: str,
    delete: bool = False,
    dry_run: bool = False,
    verbose: bool = False,
) -> list[str]:
    """rsync the include set into the remote workspace. Returns the paths synced."""
    sources, missing = local_sources(cfg)
    for m in missing:
        print(f"warning: sync.include path {m!r} does not exist locally, skipping", file=sys.stderr)
    if not sources:
        raise SyncError("nothing to sync: none of sync.include exists locally")

    args = ["-az", "--relative"]
    if verbose:
        args.append("-v")
    if dry_run:
        args += ["-n", "-v"]
    if delete:
        args.append("--delete")
    for pat in cfg.sync.all_excludes:
        args.append(f"--exclude={pat}")
    args += sources
    args.append(remote.rsync_path(workspace_abs.rstrip("/") + "/"))
    remote.rsync(args, cwd=str(cfg.root), show_output=verbose or dry_run)
    return sources


def snapshot_script(include: list[str], excludes: list[str], workspace_abs: str, dest_abs: str) -> str:
    """Bash that copies the include set from the workspace into a snapshot dir (remote-side rsync)."""
    srcs = " ".join(quote(p) for p in include)
    exc = " ".join(f"--exclude={quote(p)}" for p in excludes)
    return "\n".join(
        [
            f"mkdir -p -- {quote(dest_abs)}",
            f"cd -- {quote(workspace_abs)} || exit 97",
            "lf_srcs=()",
            f"for p in {srcs}; do [ -e \"$p\" ] && lf_srcs+=(\"$p\"); done",
            'if [ "${#lf_srcs[@]}" -eq 0 ]; then echo "labflow: nothing to snapshot in workspace" >&2; exit 98; fi',
            f"rsync -a --relative {exc} \"${{lf_srcs[@]}}\" {quote(dest_abs + '/')} || exit 99",
        ]
    )


def pull_files(
    remote: Remote,
    remote_src_abs: str,
    local_dest: Path,
    excludes: list[str],
    verbose: bool = False,
    dry_run: bool = False,
) -> None:
    local_dest.mkdir(parents=True, exist_ok=True)
    args = ["-az"]
    if verbose or dry_run:
        args.append("-v")
    if dry_run:
        args.append("-n")
    for pat in excludes:
        args.append(f"--exclude={pat}")
    args.append(remote.rsync_path(remote_src_abs.rstrip("/") + "/"))
    args.append(str(local_dest) + "/")
    remote.rsync(args, show_output=verbose or dry_run)
