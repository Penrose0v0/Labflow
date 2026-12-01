"""`labflow init`: scaffold a research workspace."""

from __future__ import annotations

from pathlib import Path

DIRS = [
    "repos",
    "experiments",
    "research/papers",
    "research/memos",
    "results/metrics",
    "results/figures",
    "results/samples",
    ".labflow",
]

LABFLOW_YAML = """\
name: {name}

# Each key under `servers` is an SSH host alias from ~/.ssh/config
# (override with `host:`). Only `workspace` is required.
servers:
  # lab:
  #   workspace: ~/research/{name}
  #   env:
  #     DATA_ROOT: /data/datasets
  #     WEIGHT_ROOT: /data/weights
  #     OUTPUT_ROOT: /data/outputs
  #
  # hpc:
  #   workspace: /scratch/$USER/{name}
  #   scheduler: slurm
  #   sbatch:            # becomes #SBATCH --key=value in every job script
  #     partition: gpu
  #     gres: gpu:1
  #     time: "24:00:00"
  #   env:
  #     DATA_ROOT: /shared/datasets
  #     WEIGHT_ROOT: /shared/models
  #     OUTPUT_ROOT: /scratch/$USER/outputs

sync:
  # Paths (relative to this directory) that `labflow sync/exec/submit` upload.
  include:
    - repos
    - experiments
  # rsync exclude patterns, in addition to the built-ins
  # (.labflow/ .git/ __pycache__/ *.pyc .DS_Store).
  exclude:
    - .venv/
    - venv/
    - datasets/
    - weights/
    - checkpoints/
    - results/
    - wandb/
"""

AGENTS_MD = """\
# {name}

## Project

Describe the research question, the baselines in `repos/`, and the current hypotheses here.

## Workspace layout

- `repos/`: third-party and in-house model repositories (independent git repos).
- `experiments/`: experiment scripts, configs, launchers and evaluation code.
- `research/papers/`, `research/memos/`: references and research notes (not synced to servers).
- `results/metrics|figures|samples/`: results pulled back from servers.
- `labflow.yaml`: servers, per-server env vars (`$DATA_ROOT`, ...), sync rules.
- `.labflow/`: Labflow state (SQLite). Never edit by hand, never commit.

## Running code on remote servers (Labflow)

Code lives here and runs on the servers listed in `labflow.yaml`.
Reference data/weights/output locations only through the server env vars
(e.g. `"$DATA_ROOT"`), never with hard-coded absolute paths.

```bash
labflow status                      # server reachability + runs (add --json for machines)
labflow sync <server>               # incremental code upload (never deletes remote files)
labflow exec <server> "<cmd>"       # sync, then run in the foreground (debugging, short jobs)
labflow submit <server> "<cmd>"     # sync, snapshot code, launch a background run; prints run id
labflow logs <run-id> [-f]          # tail stdout/stderr
labflow stop <run-id>               # stop exactly that run
labflow pull <run-id> [--src DIR]   # copy results back into results/<run-id>/
```

Conventions:

- Use `exec` for quick checks and `submit` for anything that trains or runs long.
- Each `submit` runs in a frozen snapshot of the code; later edits do not affect it.
- Inside a run, `$LABFLOW_RUN_ID` and `$LABFLOW_RUN_DIR` are set; write outputs
  under `$OUTPUT_ROOT/<run-id>` (or similar) and pass that path to `labflow pull --src`.
- Large checkpoints stay on the server; pull metrics, logs, figures and samples.
- Record findings, failures and decisions in `research/memos/`.
"""

README_MD = """\
# {name}

Research workspace managed with Labflow.

- Edit code in `repos/` and `experiments/`.
- Configure servers in `labflow.yaml`.
- Run `labflow status`, `labflow exec`, `labflow submit`, `labflow logs`, `labflow pull`.

See `AGENTS.md` for conventions shared with coding agents.
"""

CLAUDE_MD = """\
@AGENTS.md
"""

GITIGNORE = """\
.labflow/
.venv/
venv/
__pycache__/
*.pyc
.DS_Store
results/samples/
"""


def init_workspace(path: Path, name: str | None = None, force: bool = False) -> list[str]:
    """Create the workspace skeleton. Existing files are left alone unless force=True."""
    path.mkdir(parents=True, exist_ok=True)
    name = name or path.resolve().name
    created: list[str] = []
    for d in DIRS:
        p = path / d
        if not p.exists():
            p.mkdir(parents=True)
            created.append(d + "/")
        if d != ".labflow" and not any(p.iterdir()):
            (p / ".gitkeep").touch()
    files = {
        "labflow.yaml": LABFLOW_YAML.format(name=name),
        "AGENTS.md": AGENTS_MD.format(name=name),
        "README.md": README_MD.format(name=name),
        "CLAUDE.md": CLAUDE_MD,
        ".gitignore": GITIGNORE,
    }
    for fname, content in files.items():
        p = path / fname
        if p.exists() and not force:
            continue
        p.write_text(content, encoding="utf-8")
        created.append(fname)
    return created
