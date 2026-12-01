"""Collect git versions of the workspace and every repository under repos/."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any


def _git(repo: Path, *args: str) -> str | None:
    try:
        proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip()


def describe_repo(repo: Path, root: Path) -> dict[str, Any] | None:
    commit = _git(repo, "rev-parse", "HEAD")
    if commit is None:
        # Repo without commits, or not a repo at all.
        if not (repo / ".git").exists():
            return None
        commit = None
    status = _git(repo, "status", "--porcelain", "--untracked-files=normal") or ""
    dirty_files = [line for line in status.splitlines() if line.strip()]
    try:
        rel = str(repo.resolve().relative_to(root.resolve())) or "."
    except ValueError:
        rel = str(repo)
    return {
        "path": rel,
        "commit": commit,
        "branch": _git(repo, "rev-parse", "--abbrev-ref", "HEAD"),
        "dirty": bool(dirty_files),
        "dirty_files": len(dirty_files),
    }


def collect_git_info(root: Path, include: list[str]) -> list[dict[str, Any]]:
    """Describe the workspace repo (if any) and each repo under repos/ and include dirs."""
    candidates: list[Path] = [root]
    repos_dir = root / "repos"
    if repos_dir.is_dir():
        candidates += sorted(p for p in repos_dir.iterdir() if p.is_dir())
    for inc in include:
        p = root / inc
        if p.is_dir() and p not in candidates:
            candidates.append(p)
    seen: set[Path] = set()
    out = []
    for repo in candidates:
        if not (repo / ".git").exists():
            continue
        key = repo.resolve()
        if key in seen:
            continue
        seen.add(key)
        info = describe_repo(repo, root)
        if info:
            out.append(info)
    return out
