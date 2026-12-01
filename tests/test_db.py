import pytest

from labflow.db import COMPLETED, RUNNING, Database, Run
from labflow.errors import LabflowError


def make(run_id, **kw):
    return Run(run_id=run_id, server="lab", host="lab", scheduler="direct", command="echo", **kw)


def test_roundtrip_and_prefix_lookup(tmp_path):
    db = Database(tmp_path / ".labflow" / "state.db")
    r = make("20260101-000000-aaaa", git=[{"path": ".", "commit": "abc", "dirty": True}], env={"A": "1"}, sbatch=["#SBATCH x"])
    db.insert_run(r)
    db.insert_run(make("20260101-000001-bbbb", status=COMPLETED, exit_code=0))
    got = db.get_run("20260101-000000")
    assert got.git == r.git and got.env == {"A": "1"} and got.sbatch == ["#SBATCH x"] and got.snapshot is True
    got.status = RUNNING
    got.stop_requested = True
    db.save_run(got)
    assert db.get_run("20260101-000000-aaaa").status == RUNNING
    assert db.get_run("20260101-000000-aaaa").stop_requested is True
    with pytest.raises(LabflowError, match="ambiguous"):
        db.get_run("20260101")
    with pytest.raises(LabflowError, match="no run matches"):
        db.get_run("zzz")
    assert [x.run_id for x in db.list_runs()] == ["20260101-000001-bbbb", "20260101-000000-aaaa"]
    assert [x.run_id for x in db.list_runs(active_only=True)] == ["20260101-000000-aaaa"]
    assert db.get_run("bbbb"[:0] + "20260101-000001").to_dict()["status_fresh"] is True


def test_workspace_cache(tmp_path):
    db = Database(tmp_path / "state.db")
    assert db.cached_workspace("lab", "lab", "~/x") is None
    db.cache_workspace("lab", "lab", "~/x", "/home/u/x")
    assert db.cached_workspace("lab", "lab", "~/x") == "/home/u/x"
    assert db.cached_workspace("lab", "lab", "~/y") is None  # config changed -> invalid
    assert db.cached_workspace("lab", "other", "~/x") is None
