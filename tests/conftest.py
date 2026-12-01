import os
import stat
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

# Set LABFLOW_BIN to a built executable (e.g. the PyInstaller bundle) to run the
# CLI tests against it instead of the source tree.
LABFLOW_CMD = [os.environ["LABFLOW_BIN"]] if os.environ.get("LABFLOW_BIN") else [sys.executable, "-m", "labflow.cli"]

TRAIN_PY = textwrap.dedent(
    """
    import os, sys, time
    print("start", os.environ.get("DATA_ROOT"), os.environ.get("LABFLOW_RUN_ID"), flush=True)
    print("cwd", os.getcwd(), flush=True)
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    for i in range(n):
        print("step", i, flush=True)
        print("err", i, file=sys.stderr, flush=True)
        time.sleep(0.5)
    out = os.environ.get("RUN_OUT")
    if out:
        os.makedirs(out, exist_ok=True)
        open(os.path.join(out, "metrics.json"), "w").write('{"acc": 0.9}')
        open(os.path.join(out, "model.pt"), "w").write("weights")
    sys.exit(int(os.environ.get("EXIT_CODE", "0")))
    """
)


def write_workspace(root: Path, remote_dir: Path, scheduler: str = "direct", extra_server: str = "") -> None:
    (root / "repos" / "modelA").mkdir(parents=True)
    (root / "experiments").mkdir()
    (root / "datasets").mkdir()
    (root / "repos" / "modelA" / "m.py").write_text("print('A')\n")
    (root / "repos" / "modelA" / "big.ckpt").write_text("x")
    (root / "experiments" / "train.py").write_text(TRAIN_PY)
    (root / "experiments" / "__pycache__").mkdir()
    (root / "experiments" / "__pycache__" / "x.pyc").write_text("x")
    (root / "datasets" / "d.bin").write_text("data")
    (root / "labflow.yaml").write_text(
        textwrap.dedent(
            f"""
            name: demo
            servers:
              box:
                host: local
                workspace: {remote_dir}/ws dir
                scheduler: {scheduler}
                env:
                  DATA_ROOT: /data/sets
                  OUTPUT_ROOT: {remote_dir}/out put
                  WANDB_API_KEY: supersecret
            {extra_server}
            sync:
              include: [repos, experiments]
              exclude: [datasets/]
            """
        )
    )


class CLI:
    def __init__(self, cwd: Path, env: dict | None = None):
        self.cwd = cwd
        self.env = {**os.environ, **(env or {})}

    def run(self, *args: str, check: bool = True, timeout: float = 60) -> subprocess.CompletedProcess:
        proc = subprocess.run(
            [*LABFLOW_CMD, *args],
            cwd=self.cwd, env=self.env, capture_output=True, text=True, timeout=timeout,
        )
        if check and proc.returncode != 0:
            raise AssertionError(f"labflow {' '.join(args)} failed ({proc.returncode}):\n{proc.stdout}\n{proc.stderr}")
        return proc

    def json(self, *args: str):
        import json

        return json.loads(self.run(*args, "--json").stdout)

    def wait_terminal(self, run_id: str, timeout: float = 30) -> dict:
        deadline = time.time() + timeout
        while time.time() < deadline:
            info = self.json("status", run_id)
            if info["status"] not in ("submitted", "queued", "running"):
                return info
            time.sleep(0.4)
        raise AssertionError(f"run {run_id} did not finish: {info}")

    def wait_running(self, run_id: str, timeout: float = 15) -> dict:
        deadline = time.time() + timeout
        while time.time() < deadline:
            info = self.json("status", run_id)
            if info["status"] == "running":
                return info
            if info["status"] not in ("submitted", "queued"):
                raise AssertionError(f"run {run_id} ended early: {info}")
            time.sleep(0.3)
        raise AssertionError(f"run {run_id} never started: {info}")


@pytest.fixture
def workspace(tmp_path: Path):
    root = tmp_path / "proj"
    remote = tmp_path / "remote"
    root.mkdir()
    remote.mkdir()
    write_workspace(root, remote)
    yield root, remote


@pytest.fixture
def cli(workspace):
    root, _ = workspace
    return CLI(root)


# ---- fake slurm -------------------------------------------------------------
FAKE_SBATCH = r"""#!/bin/bash
# Minimal sbatch stand-in: runs the job script with nohup, prints a job id (its pid).
reg="$FAKE_SLURM_DIR"
script="${@: -1}"
out=$(grep -m1 '^#SBATCH --output=' "$script" | cut -d= -f2-)
err=$(grep -m1 '^#SBATCH --error=' "$script" | cut -d= -f2-)
cdir=$(grep -m1 '^#SBATCH --chdir=' "$script" | cut -d= -f2-)
name=$(grep -m1 '^#SBATCH --job-name=' "$script" | cut -d= -f2-)
cd "$cdir" || exit 1
nohup env SLURM_JOB_ID=pending bash "$script" >"$out" 2>"$err" </dev/null &
pid=$!
mkdir -p "$reg/$pid"; echo "$name" > "$reg/$pid/name"
echo "$pid"
"""
FAKE_SQUEUE = r"""#!/bin/bash
reg="$FAKE_SLURM_DIR"; job=""; fmt=""
while [ $# -gt 0 ]; do case "$1" in -j) job="$2"; shift;; -o) fmt="$2"; shift;; esac; shift; done
[ -d "$reg/$job" ] || { echo "slurm_load_jobs error: Invalid job id specified" >&2; exit 1; }
kill -0 "$job" 2>/dev/null || exit 0
case "$fmt" in %T) echo RUNNING;; %j) cat "$reg/$job/name";; esac
"""
FAKE_SACCT = r"""#!/bin/bash
reg="$FAKE_SLURM_DIR"; job=""
while [ $# -gt 0 ]; do case "$1" in -j) job="$2"; shift;; esac; shift; done
[ -d "$reg/$job" ] || exit 0
if [ -f "$reg/$job/cancelled" ]; then echo "CANCELLED by 1000"; else echo COMPLETED; fi
"""
FAKE_SCANCEL = r"""#!/bin/bash
reg="$FAKE_SLURM_DIR"; job="$1"
touch "$reg/$job/cancelled"
pkill -TERM -P "$job" 2>/dev/null; kill -TERM "$job" 2>/dev/null
"""


@pytest.fixture
def slurm_workspace(tmp_path: Path):
    root = tmp_path / "proj"
    remote = tmp_path / "remote"
    bindir = tmp_path / "bin"
    reg = tmp_path / "slurm-registry"
    for d in (root, remote, bindir, reg):
        d.mkdir()
    for name, body in {"sbatch": FAKE_SBATCH, "squeue": FAKE_SQUEUE, "sacct": FAKE_SACCT, "scancel": FAKE_SCANCEL}.items():
        p = bindir / name
        p.write_text(body)
        p.chmod(p.stat().st_mode | stat.S_IEXEC)
    write_workspace(root, remote, scheduler="slurm")
    env = {"PATH": f"{bindir}:{os.environ['PATH']}", "FAKE_SLURM_DIR": str(reg)}
    yield root, remote, CLI(root, env)
