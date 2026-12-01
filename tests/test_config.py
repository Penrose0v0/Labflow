from pathlib import Path

import pytest

from labflow.config import BUILTIN_EXCLUDE, DEFAULT_EXCLUDE, ConfigError, find_project_root, load_config, mask_secrets, parse_config


def test_minimal_config_defaults(tmp_path):
    cfg = parse_config({"servers": {"lab": {"workspace": "~/r"}}}, tmp_path)
    s = cfg.server("lab")
    assert cfg.name == tmp_path.name
    assert s.host == "lab" and s.scheduler == "direct" and s.env == {}
    assert cfg.sync.include == ["repos", "experiments"]
    assert cfg.sync.exclude == DEFAULT_EXCLUDE
    for pat in BUILTIN_EXCLUDE:
        assert pat in cfg.sync.all_excludes


def test_full_config(tmp_path):
    data = {
        "name": "x",
        "servers": {
            "hpc": {"host": "hpc-login", "workspace": "/scratch/$USER/x", "scheduler": "slurm",
                     "env": {"DATA_ROOT": "/d", "N": 3}, "sbatch": {"partition": "gpu", "gres": "gpu:1", "exclusive": None}},
        },
        "sync": {"include": ["./repos/", "experiments/x"], "exclude": ["foo/"]},
    }
    cfg = parse_config(data, tmp_path)
    s = cfg.server("hpc")
    assert s.host == "hpc-login" and s.env == {"DATA_ROOT": "/d", "N": "3"}
    assert s.sbatch_lines() == ["#SBATCH --partition=gpu", "#SBATCH --gres=gpu:1", "#SBATCH --exclusive"]
    assert cfg.sync.include == ["repos", "experiments/x"]
    assert cfg.sync.all_excludes[-1] == "foo/" and ".labflow/" in cfg.sync.all_excludes


@pytest.mark.parametrize(
    "data,msg",
    [
        ({"servers": {"a": {}}}, "workspace is required"),
        ({"servers": {"a": {"workspace": "/x", "scheduler": "pbs"}}}, "scheduler must be"),
        ({"servers": {"a": {"workspace": "/x", "sbatch": {"p": 1}}}}, "only valid with scheduler: slurm"),
        ({"servers": {"a": {"workspace": "/x", "env": {"bad-name": 1}}}}, "invalid variable name"),
        ({"servers": {"a": {"workspace": "/x", "bogus": 1}}}, "unknown key"),
        ({"typo": 1}, "unknown key"),
        ({"sync": {"include": ["/abs"]}}, "relative paths"),
        ({"sync": {"include": [".labflow/x"]}}, "relative paths"),
        ({"servers": "nope"}, "must be a mapping"),
    ],
)
def test_invalid_configs(tmp_path, data, msg):
    with pytest.raises(ConfigError, match=msg):
        parse_config(data, tmp_path)


def test_unknown_server(tmp_path):
    cfg = parse_config({"servers": {"lab": {"workspace": "/x"}}}, tmp_path)
    with pytest.raises(ConfigError, match="unknown server 'nope'"):
        cfg.server("nope")


def test_find_root_walks_up(tmp_path):
    (tmp_path / "labflow.yaml").write_text("name: t\n")
    sub = tmp_path / "experiments" / "deep"
    sub.mkdir(parents=True)
    assert find_project_root(sub) == tmp_path.resolve()
    assert find_project_root(Path("/")) is None


def test_load_config_errors(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ConfigError, match="no labflow.yaml"):
        load_config()
    (tmp_path / "labflow.yaml").write_text("servers: [\n")
    with pytest.raises(ConfigError, match="cannot parse"):
        load_config()


def test_mask_secrets():
    env = {"DATA_ROOT": "/d", "WANDB_API_KEY": "k", "HF_TOKEN": "t", "DB_PASSWORD": "p", "KEYFRAMES": "ok"}
    masked = mask_secrets(env)
    assert masked["DATA_ROOT"] == "/d" and masked["KEYFRAMES"] == "ok"
    assert masked["WANDB_API_KEY"] == masked["HF_TOKEN"] == masked["DB_PASSWORD"] == "***"
