import os
import subprocess

from labflow import scripts
from labflow.remote import LocalRemote


def test_heredoc_delimiter_avoids_content():
    content = "line\n__LABFLOW_EOF_deadbeef__\n"
    script = scripts.heredoc("out", content)
    delim = script.split("<<'")[1].split("'")[0]
    assert delim not in content
    assert script.endswith(delim)


def test_run_wrapper_direct_has_no_sbatch_and_sources_env():
    w = scripts.run_wrapper(run_id="r1", run_dir="/w/.labflow/runs/r1", workdir="/w/.labflow/runs/r1/code",
                            workspace="/w", server="lab", command="python t.py", env={"A": "1"})
    assert "#SBATCH" not in w
    assert "env.sh" in w and "export A=" not in w
    assert "bash -c 'python t.py' &" in w


def test_run_wrapper_slurm_header():
    w = scripts.run_wrapper(run_id="r1", run_dir="/w/.labflow/runs/r1", workdir="/w", workspace="/w", server="hpc",
                            command="echo hi", env={}, sbatch_lines=["#SBATCH --partition=gpu"])
    head = w.splitlines()[:7]
    assert head[0] == "#!/bin/bash"
    assert "#SBATCH --job-name=labflow-r1" in head
    assert "#SBATCH --output=/w/.labflow/runs/r1/stdout.log" in head
    assert "#SBATCH --chdir=/w" in head
    assert "#SBATCH --partition=gpu" in head


def test_env_file_quotes_values():
    e = scripts.env_file({"K": "a b", "T": "~/x"})
    assert "export K='a b'" in e and 'export T="$HOME"/x' in e


def test_status_check_reports_exited_lost_missing(tmp_path):
    exited = tmp_path / "exited"
    exited.mkdir()
    (exited / "exit_code").write_text("3\n")
    (exited / "stop_requested").touch()
    (exited / "started_at").write_text("2026-01-01T00:00:00Z\n")
    lost = tmp_path / "lost"
    lost.mkdir()
    (lost / "launched").touch()
    (lost / "pid").write_text("999999\n")
    entries = [
        {"run_id": "a", "scheduler": "direct", "run_dir": str(exited), "job_id": ""},
        {"run_id": "b", "scheduler": "direct", "run_dir": str(lost), "job_id": ""},
        {"run_id": "c", "scheduler": "direct", "run_dir": str(tmp_path / "nope"), "job_id": ""},
    ]
    res = LocalRemote().run(scripts.status_check(entries))
    rows = {f[0]: f for f in res.marked_lines() if f[0] != "PING"}
    assert rows["a"][1:5] == ["exited", "3", "1", ""] and rows["a"][5] == "2026-01-01T00:00:00Z"
    assert rows["b"][1] == "lost"
    assert rows["c"][1] == "missing"
    assert res.marked("PING") == "ok"


def test_status_check_detects_running_wrapper(tmp_path):
    d = tmp_path / "run"
    d.mkdir()
    (d / "run.sh").write_text("#!/bin/bash\nsleep 30\n")
    proc = subprocess.Popen(["bash", str(d / "run.sh")])
    try:
        (d / "pid").write_text(str(proc.pid))
        (d / "launched").touch()
        res = LocalRemote().run(scripts.status_check([{"run_id": "r", "scheduler": "direct", "run_dir": str(d), "job_id": ""}]))
        assert res.marked("r") == "running"
        # A different process with the same pid file content must not count as ours.
        (d / "pid").write_text(str(os.getpid()))
        res = LocalRemote().run(scripts.status_check([{"run_id": "r", "scheduler": "direct", "run_dir": str(d), "job_id": ""}]))
        assert res.marked("r") == "lost"
    finally:
        proc.kill()
        proc.wait()


def test_stop_direct_refuses_foreign_pid(tmp_path):
    d = tmp_path / "run"
    d.mkdir()
    (d / "pid").write_text(str(os.getpid()))  # the test process is not a labflow wrapper
    (d / "pgid").write_text(str(os.getpid()))
    res = LocalRemote().run(scripts.stop_direct(str(d), grace=1, force=True))
    assert res.marked("STOP") == "not_running"
    assert not (d / "stop_requested").exists()


def test_tail_logs_missing_files():
    res = LocalRemote().run(scripts.tail_logs(["/nonexistent/a.log"], 5, follow=False))
    assert res.returncode == 2 and "does not exist" in res.stderr
