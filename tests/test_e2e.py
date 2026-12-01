"""End-to-end tests through the CLI with `host: local` (scripts run on this machine)."""

import os
import signal
import time
from pathlib import Path



def test_init_creates_skeleton(tmp_path):
    from tests.conftest import CLI

    cli = CLI(tmp_path)
    out = cli.run("init", "proj", "--name", "myres").stdout
    root = tmp_path / "proj"
    assert "initialised" in out
    for p in ["labflow.yaml", "AGENTS.md", "CLAUDE.md", "README.md", ".gitignore", "repos", "experiments",
              "research/papers", "research/memos", "results/metrics", "results/figures", "results/samples", ".labflow"]:
        assert (root / p).exists(), p
    assert "name: myres" in (root / "labflow.yaml").read_text()
    assert "@AGENTS.md" in (root / "CLAUDE.md").read_text()
    (root / "AGENTS.md").write_text("custom")
    assert "nothing to do" in cli.run("init", "proj").stdout
    assert (root / "AGENTS.md").read_text() == "custom"


def test_sync_respects_excludes_and_never_deletes(workspace, cli):
    root, remote = workspace
    ws = remote / "ws dir"
    out = cli.run("sync", "box").stdout
    assert "synced repos, experiments" in out
    assert (ws / "repos/modelA/m.py").exists()
    assert (ws / "experiments/train.py").exists()
    assert not (ws / "datasets").exists()
    assert not (ws / "experiments/__pycache__").exists()
    assert not (ws / ".labflow").exists()
    # remote-only files survive a plain sync, and are removed only with --delete
    (ws / "experiments" / "remote_only.txt").write_text("keep")
    (root / "repos/modelA/m.py").unlink()
    cli.run("sync", "box")
    assert (ws / "experiments/remote_only.txt").exists() and (ws / "repos/modelA/m.py").exists()
    dry = cli.run("sync", "box", "--delete", "--dry-run").stdout
    assert "would sync" in dry
    assert (ws / "repos/modelA/m.py").exists()
    cli.run("sync", "box", "--delete")
    assert not (ws / "repos/modelA/m.py").exists()


def test_exec_runs_in_workspace_with_env_and_exit_code(workspace, cli):
    root, remote = workspace
    proc = cli.run("exec", "box", 'echo "D=$DATA_ROOT O=$OUTPUT_ROOT"; pwd; test -f experiments/train.py && exit 7', check=False)
    assert proc.returncode == 7
    assert "D=/data/sets" in proc.stdout and "out put" in proc.stdout
    assert str(remote / "ws dir") in proc.stdout
    proc = cli.run("exec", "box", "--no-sync", "--cwd", "experiments", "pwd", check=False)
    assert proc.stdout.strip().endswith("ws dir/experiments")
    proc = cli.run("exec", "nope", "true", check=False)
    assert proc.returncode == 2 and "unknown server" in proc.stderr


def test_submit_status_logs_pull(workspace, cli):
    root, remote = workspace
    rec = cli.json("submit", "box", "--name", "short", "-o", "$OUTPUT_ROOT/short",
                   'RUN_OUT="$OUTPUT_ROOT/short" python3 experiments/train.py 1')
    run_id = rec["run_id"]
    assert rec["status"] == "submitted" and rec["job_id"]
    assert rec["env"]["WANDB_API_KEY"] == "***" and rec["env"]["DATA_ROOT"] == "/data/sets"
    assert rec["remote_workdir"].endswith(f"/.labflow/runs/{run_id}/code")
    assert rec["output_path"] == str(remote / "out put" / "short")  # resolved on the server at submit time

    info = cli.wait_terminal(run_id)
    assert info["status"] == "completed" and info["exit_code"] == 0
    assert info["started_at"] and info["finished_at"] and info["status_fresh"]

    run_dir = remote / "ws dir" / ".labflow" / "runs" / run_id
    assert oct((run_dir / "env.sh").stat().st_mode & 0o777) == "0o600"
    assert "supersecret" not in (run_dir / "run.sh").read_text()
    assert "supersecret" not in (run_dir / "meta.json").read_text()
    assert f"start /data/sets {run_id}" in (run_dir / "stdout.log").read_text()

    logs = cli.run("logs", run_id, "-n", "2", "--stream", "stdout").stdout
    assert "cwd" in logs and "err" not in logs
    both = cli.run("logs", run_id).stdout
    assert "stdout.log" in both and "stderr.log" in both and "err 0" in both

    # pull: default source is the declared output dir; weights excluded unless --all
    out = cli.run("pull", run_id).stdout
    dest = root / "results" / run_id
    assert str(dest) in out
    assert (dest / "metrics.json").exists() and not (dest / "model.pt").exists()
    cli.run("pull", run_id, "--all")
    assert (dest / "model.pt").exists()
    # pull the run directory itself: logs yes, code/env.sh no
    cli.run("pull", run_id, "--src", f".labflow/runs/{run_id}", "--dest", str(root / "results" / "logs"))
    names = {p.name for p in (root / "results" / "logs").iterdir()}
    assert {"stdout.log", "stderr.log", "meta.json", "run.sh"} <= names
    assert "env.sh" not in names and "code" not in names

    # status table + prefix lookup
    table = cli.run("status", "--no-refresh").stdout
    assert run_id in table and "completed (0)" in table and "box" in table
    assert cli.json("status", run_id[:-2])["run_id"] == run_id


def test_snapshot_isolated_from_later_sync(workspace, cli):
    root, remote = workspace
    run_id = cli.json("submit", "box", "python3 experiments/train.py 4")["run_id"]
    cli.wait_running(run_id)
    (root / "experiments" / "train.py").write_text("print('replaced')\n")
    cli.run("sync", "box")
    snap = remote / "ws dir" / ".labflow" / "runs" / run_id / "code" / "experiments" / "train.py"
    assert "replaced" not in snap.read_text()
    assert "replaced" in (remote / "ws dir" / "experiments" / "train.py").read_text()
    cli.run("stop", run_id)


def test_no_snapshot_runs_in_workspace(workspace, cli):
    root, remote = workspace
    rec = cli.json("submit", "box", "--no-snapshot", "pwd")
    assert rec["remote_workdir"] == str(remote / "ws dir")
    info = cli.wait_terminal(rec["run_id"])
    assert info["status"] == "completed"
    assert not (remote / "ws dir" / ".labflow" / "runs" / rec["run_id"] / "code").exists()


def test_failed_run(workspace, cli):
    run_id = cli.json("submit", "box", "EXIT_CODE=3 python3 experiments/train.py")["run_id"]
    info = cli.wait_terminal(run_id)
    assert info["status"] == "failed" and info["exit_code"] == 3
    assert "failed (3)" in cli.run("status").stdout


def test_stop_kills_children_and_is_idempotent(workspace, cli):
    run_id = cli.json("submit", "box", "--name", "long", "python3 experiments/train.py 60")["run_id"]
    cli.wait_running(run_id)
    out = cli.run("stop", run_id).stdout
    assert "terminated" in out and "stopped" in out
    info = cli.json("status", run_id)
    assert info["status"] == "stopped" and info["stop_requested"] is True
    out = cli.run("stop", run_id).stdout
    assert "was not running" in out
    # the python child must be gone too
    time.sleep(0.5)
    import subprocess

    ps = subprocess.run(["pgrep", "-f", "train.py 60"], capture_output=True, text=True)
    assert ps.stdout.strip() == "", ps.stdout


def test_lost_run_detected(workspace, cli):
    root, remote = workspace
    run_id = cli.json("submit", "box", "python3 experiments/train.py 60")["run_id"]
    info = cli.wait_running(run_id)
    pid = int(info["job_id"])
    run_dir = remote / "ws dir" / ".labflow" / "runs" / run_id
    # Simulate a crash: SIGKILL the wrapper and its child so no exit_code is ever written.
    os.kill(pid, signal.SIGKILL)
    import subprocess

    subprocess.run(["pkill", "-KILL", "-f", "train.py 60"])
    info = cli.wait_terminal(run_id)
    assert info["status"] == "lost" and info["exit_code"] is None
    assert not (run_dir / "exit_code").exists()


def test_status_marks_unreachable_server(workspace, cli):
    root, remote = workspace
    run_id = cli.json("submit", "box", "python3 experiments/train.py 60")["run_id"]
    cli.wait_running(run_id)
    cfg = (root / "labflow.yaml").read_text().replace("host: local", "host: definitely-not-a-host.invalid")
    (root / "labflow.yaml").write_text(cfg)
    data = cli.json("status")
    assert data["servers"]["box"]["reachable"] is False
    run = next(r for r in data["runs"] if r["run_id"] == run_id)
    assert run["status"] == "running" and run["status_fresh"] is False and run["check_error"]
    table = cli.run("status").stdout
    assert "running?" in table and "could not be refreshed" in table
    (root / "labflow.yaml").write_text(cfg.replace("host: definitely-not-a-host.invalid", "host: local"))
    cli.run("stop", run_id)


def test_errors_outside_workspace(tmp_path):
    from tests.conftest import CLI

    proc = CLI(tmp_path).run("status", check=False)
    assert proc.returncode == 2 and "no labflow.yaml" in proc.stderr


# ---- slurm (fake sbatch/squeue/sacct/scancel on PATH) ----------------------
def test_slurm_submit_status_stop(slurm_workspace):
    root, remote, cli = slurm_workspace
    rec = cli.json("submit", "box", "--sbatch=--gres=gpu:1", "python3 experiments/train.py 1")
    run_id = rec["run_id"]
    assert rec["status"] == "queued" and rec["scheduler"] == "slurm" and rec["job_id"].isdigit()
    assert "#SBATCH --gres=gpu:1" in rec["sbatch"]
    run_dir = remote / "ws dir" / ".labflow" / "runs" / run_id
    script = (run_dir / "job.sbatch").read_text()
    assert f"#SBATCH --job-name=labflow-{run_id}" in script and "#SBATCH --gres=gpu:1" in script
    assert f"#SBATCH --output={run_dir}/stdout.log" in script
    info = cli.wait_terminal(run_id)
    assert info["status"] == "completed" and info["exit_code"] == 0
    assert "start /data/sets" in (run_dir / "stdout.log").read_text()

    long_id = cli.json("submit", "box", "python3 experiments/train.py 60")["run_id"]
    cli.wait_running(long_id)
    out = cli.run("stop", long_id).stdout
    assert "cancelled" in out
    info = cli.wait_terminal(long_id)
    assert info["status"] == "stopped"


def test_slurm_stop_refuses_job_with_other_name(slurm_workspace):
    root, remote, cli = slurm_workspace
    run_id = cli.json("submit", "box", "python3 experiments/train.py 60")["run_id"]
    info = cli.wait_running(run_id)
    reg = Path(os.environ.get("FAKE_SLURM_DIR") or cli.env["FAKE_SLURM_DIR"])
    (reg / info["job_id"] / "name").write_text("someone-elses-job\n")
    proc = cli.run("stop", run_id, check=False)
    assert proc.returncode == 1 and "refusing to cancel" in proc.stderr
    (reg / info["job_id"] / "name").write_text(f"labflow-{run_id}\n")
    cli.run("stop", run_id)


def test_sbatch_option_rejected_for_direct_server(workspace, cli):
    proc = cli.run("submit", "box", "--sbatch=--gres=gpu:1", "true", check=False)
    assert proc.returncode == 1 and "does not use slurm" in proc.stderr
