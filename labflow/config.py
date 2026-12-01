"""Load and validate `labflow.yaml`."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .errors import ConfigError
from .shell import ENV_NAME_RE

CONFIG_NAME = "labflow.yaml"
STATE_DIR = ".labflow"

DEFAULT_INCLUDE = ["repos", "experiments"]
# Always excluded from code sync and snapshots (cannot be disabled).
BUILTIN_EXCLUDE = [".labflow/", ".git/", "__pycache__/", "*.pyc", ".DS_Store"]
# Added when the project does not define `sync.exclude` itself.
DEFAULT_EXCLUDE = [
    ".venv/",
    "venv/",
    "datasets/",
    "weights/",
    "checkpoints/",
    "results/",
    "wandb/",
]
SCHEDULERS = ("direct", "slurm")


@dataclass
class ServerConfig:
    name: str
    workspace: str
    host: str
    scheduler: str = "direct"
    env: dict[str, str] = field(default_factory=dict)
    sbatch: dict[str, Any] = field(default_factory=dict)

    def sbatch_lines(self) -> list[str]:
        lines = []
        for key, value in self.sbatch.items():
            opt = str(key).strip().lstrip("-")
            if value is None or value is True:
                lines.append(f"#SBATCH --{opt}")
            elif value is False:
                continue
            else:
                lines.append(f"#SBATCH --{opt}={value}")
        return lines


@dataclass
class SyncConfig:
    include: list[str] = field(default_factory=lambda: list(DEFAULT_INCLUDE))
    exclude: list[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDE))

    @property
    def all_excludes(self) -> list[str]:
        seen: list[str] = []
        for pat in BUILTIN_EXCLUDE + list(self.exclude):
            if pat not in seen:
                seen.append(pat)
        return seen


@dataclass
class Config:
    root: Path
    name: str
    servers: dict[str, ServerConfig]
    sync: SyncConfig

    @property
    def state_dir(self) -> Path:
        return self.root / STATE_DIR

    @property
    def db_path(self) -> Path:
        return self.state_dir / "state.db"

    def server(self, name: str) -> ServerConfig:
        try:
            return self.servers[name]
        except KeyError:
            known = ", ".join(sorted(self.servers)) or "(none)"
            raise ConfigError(f"unknown server {name!r}; configured servers: {known}") from None


def find_project_root(start: Path | None = None) -> Path | None:
    """Walk up from `start` (default cwd) to the first directory containing labflow.yaml."""
    cur = (start or Path.cwd()).resolve()
    for candidate in [cur, *cur.parents]:
        if (candidate / CONFIG_NAME).is_file():
            return candidate
    return None


def _expect_mapping(value: Any, where: str) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"{where} must be a mapping")
    return value


def _expect_list(value: Any, where: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        raise ConfigError(f"{where} must be a list of strings")
    return value


def _check_keys(mapping: dict, allowed: set[str], where: str) -> None:
    unknown = sorted(set(mapping) - allowed)
    if unknown:
        raise ConfigError(
            f"unknown key(s) in {where}: {', '.join(unknown)}; allowed: {', '.join(sorted(allowed))}"
        )


def parse_config(data: Any, root: Path) -> Config:
    data = _expect_mapping(data, CONFIG_NAME)
    _check_keys(data, {"name", "servers", "sync"}, CONFIG_NAME)
    name = str(data.get("name") or root.name)

    servers: dict[str, ServerConfig] = {}
    for sname, raw in _expect_mapping(data.get("servers"), "servers").items():
        where = f"servers.{sname}"
        raw = _expect_mapping(raw, where)
        _check_keys(raw, {"host", "workspace", "scheduler", "env", "sbatch"}, where)
        workspace = raw.get("workspace")
        if not workspace or not isinstance(workspace, str):
            raise ConfigError(f"{where}.workspace is required (remote code directory)")
        scheduler = str(raw.get("scheduler") or "direct")
        if scheduler not in SCHEDULERS:
            raise ConfigError(f"{where}.scheduler must be one of {', '.join(SCHEDULERS)}")
        env_raw = _expect_mapping(raw.get("env"), f"{where}.env")
        env: dict[str, str] = {}
        for key, value in env_raw.items():
            if not ENV_NAME_RE.match(str(key)):
                raise ConfigError(f"{where}.env: invalid variable name {key!r}")
            if isinstance(value, (dict, list)):
                raise ConfigError(f"{where}.env.{key} must be a scalar")
            env[str(key)] = "" if value is None else str(value)
        sbatch = _expect_mapping(raw.get("sbatch"), f"{where}.sbatch")
        if sbatch and scheduler != "slurm":
            raise ConfigError(f"{where}.sbatch is only valid with scheduler: slurm")
        servers[str(sname)] = ServerConfig(
            name=str(sname),
            workspace=workspace,
            host=str(raw.get("host") or sname),
            scheduler=scheduler,
            env=env,
            sbatch=dict(sbatch),
        )

    sync_raw = _expect_mapping(data.get("sync"), "sync")
    _check_keys(sync_raw, {"include", "exclude"}, "sync")
    sync = SyncConfig()
    if "include" in sync_raw:
        include = [p.strip().rstrip("/") for p in _expect_list(sync_raw["include"], "sync.include")]
        include = [p[2:] if p.startswith("./") else p for p in include]
        for p in include:
            if not p or p.startswith("/") or p.startswith("..") or p.split("/")[0] == STATE_DIR:
                raise ConfigError(f"sync.include entries must be relative paths inside the workspace: {p!r}")
        sync.include = include
    if "exclude" in sync_raw:
        sync.exclude = _expect_list(sync_raw["exclude"], "sync.exclude")

    return Config(root=root, name=name, servers=servers, sync=sync)


def load_config(start: Path | None = None) -> Config:
    root = find_project_root(start)
    if root is None:
        raise ConfigError(
            f"no {CONFIG_NAME} found in {Path.cwd()} or any parent; run `labflow init` first"
        )
    path = root / CONFIG_NAME
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
    except yaml.YAMLError as exc:
        raise ConfigError(f"cannot parse {path}: {exc}") from exc
    except OSError as exc:
        raise ConfigError(f"cannot read {path}: {exc}") from exc
    return parse_config(data, root)


def mask_secrets(env: dict[str, str]) -> dict[str, str]:
    """Return a copy of env with likely secrets replaced by '***' for record keeping."""
    pattern = re.compile(r"(PASS|PASSWD|PASSWORD|SECRET|TOKEN|API_?KEY|CREDENTIAL|PRIVATE)", re.I)
    return {k: ("***" if pattern.search(k) else v) for k, v in env.items()}

