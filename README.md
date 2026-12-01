# Labflow

Labflow is a small, agent-native CLI that connects a local research workspace to
remote GPU servers. Code and research context stay on your machine; training,
inference and evaluation run over SSH on the servers you already have.

It is a thin layer over `ssh`, `rsync`, `git` and (optionally) Slurm. Nothing is
installed on the servers.

## Install

Self-contained builds for macOS and Linux (arm64, x86_64) — no Python needed:

```bash
curl -fsSL https://labflow.huyang.ai/install.sh | sh     # or: brew install Penrose0v0/tap/labflow
labflow --help
```

Or with uv, from GitHub (needs Python >= 3.10; uv can provide it):

```bash
uv tool install git+https://github.com/Penrose0v0/labflow        # from a checkout: uv tool install -e .
```

Upgrade: re-run the install script, `brew upgrade labflow`, or
`uv tool upgrade labflow`. Uninstall: `... | sh -s -- --uninstall`,
`brew uninstall labflow`, or `uv tool uninstall labflow`. None of these touch
your workspaces or their `.labflow/` state. Full docs: https://labflow.huyang.ai

Servers are addressed by SSH host alias (`~/.ssh/config`). Use key-based
authentication with an agent; helper calls run with `BatchMode=yes` and never
prompt. `ControlMaster` in your SSH config makes repeated calls much faster.

## Workspace

```bash
labflow init my-research && cd my-research
```

creates `labflow.yaml`, `AGENTS.md` (plus a `CLAUDE.md` that imports it),
`repos/`, `experiments/`, `research/`, `results/` and `.labflow/` (state, never
committed or synced). Existing projects can run `labflow init .` in place; only
missing files are added.

## Configuration

```yaml
name: my-research

servers:
  lab:                            # SSH host alias (override with host:)
    workspace: ~/research/my-research
    env:
      DATA_ROOT: /data/datasets
      OUTPUT_ROOT: /data/outputs
  hpc:
    workspace: /scratch/$USER/my-research
    scheduler: slurm
    sbatch:                       # -> #SBATCH --partition=gpu ...
      partition: gpu
      gres: gpu:1
      time: "24:00:00"
    env:
      DATA_ROOT: /shared/datasets
      OUTPUT_ROOT: /scratch/$USER/outputs

sync:
  include: [repos, experiments]   # relative to the workspace
  exclude: [datasets/, weights/, checkpoints/, results/, .venv/]
```

- `workspace` and `env` values may use `~`, `$VAR` and spaces; they are expanded
  on the server, never locally. `\$` gives a literal dollar sign.
- `.labflow/`, `.git/`, `__pycache__/`, `*.pyc` and `.DS_Store` are always
  excluded from sync; `sync.exclude` adds to that list.
- `host: local` runs everything on this machine without SSH (handy for trying
  the workflow).

## Commands

| Command | What it does |
|---|---|
| `labflow init [path]` | scaffold a workspace |
| `labflow sync <server> [--delete] [--dry-run]` | rsync `sync.include` into the server workspace; never deletes without `--delete` |
| `labflow exec <server> "<cmd>"` | sync, then run `<cmd>` in the workspace in the foreground; exit code is passed through |
| `labflow submit <server> "<cmd>" [-n name] [-o dir] [--sbatch=...]` | sync, freeze a code snapshot, launch in the background (nohup+setsid or sbatch) |
| `labflow status [run-id] [--json] [--all] [--no-refresh]` | server reachability and run states, refreshed from the servers |
| `labflow logs <run-id> [-f] [-n N] [--stream stdout\|stderr]` | tail a run's logs |
| `labflow stop <run-id> [--force]` | SIGTERM the run's process group, or `scancel` its job; refuses anything that is not that run |
| `labflow pull <run-id> [--src dir] [--dest dir] [--all]` | rsync results back into `results/<run-id>/`; checkpoints are skipped unless `--all` |

`status`, `submit`, `stop` and `pull` accept `--json`. Run ids can be given as
unique prefixes. Exit codes: 0 ok, 1 error, 2 configuration/usage, 3 SSH
connection failure, 4 rsync failure; `exec` returns the remote command's code.

## How a run works

`labflow submit lab "python experiments/train.py"`:

1. rsyncs `sync.include` to `<workspace>`;
2. creates `<workspace>/.labflow/runs/<run-id>/` on the server and copies the
   same include set into `code/` there (the snapshot; later syncs cannot touch it);
3. writes `run.sh` (or `job.sbatch`), `env.sh` (mode 600, the server env) and
   `meta.json`, then launches it detached from the SSH session;
4. records the run locally in `.labflow/state.db`: command, server, paths, git
   commit and dirty state of every repo under `repos/`, env (secrets masked),
   PID or Slurm job id, timestamps and exit code.

Inside the run `LABFLOW_RUN_ID`, `LABFLOW_RUN_DIR`, `LABFLOW_WORKSPACE` and
`LABFLOW_SERVER` are set in addition to the server's `env`. `-o/--output` tells
Labflow where the run writes results (it may use `$OUTPUT_ROOT`); `pull` fetches
that directory by default.

Status is taken from the server each time (`kill -0` + command-line check for
direct runs, `squeue`/`sacct` for Slurm). If a server cannot be reached the last
known state is shown with a `?` and `status_fresh: false` in JSON; a run is only
`failed` when its exit code says so, `lost` when it vanished without one.

## Development

```bash
pip install -e '.[dev]'
pytest
```

The test suite runs the full workflow (sync, exec, submit, status, logs, stop,
pull, snapshot isolation, Slurm via fake `sbatch`/`squeue`/`sacct`/`scancel`)
against `host: local`, so it needs no servers.

Set `LABFLOW_BIN=/path/to/labflow` to run the CLI tests against a built
executable instead of the source tree.

## Packaging and releases

- `packaging/build.sh` builds the standalone bundle for the current platform with
  PyInstaller (onedir, so startup is fast and nothing is unpacked to `/tmp`) into
  `dist/labflow-<version>-<os>-<arch>.tar.gz` plus a `.sha256` file.
- `site/` is the website at https://labflow.huyang.ai, including `install.sh`;
  `.github/workflows/pages.yml` publishes it from `main`.
- To release: bump `__version__` in `labflow/__init__.py`, commit, then
  `git tag vX.Y.Z && git push origin vX.Y.Z`. `.github/workflows/release.yml`
  builds and tests all four platforms and creates the GitHub Release with the
  archives and `SHA256SUMS`. Then `packaging/publish_tap.sh X.Y.Z` writes
  `Formula/labflow.rb` into the Homebrew tap (Penrose0v0/homebrew-tap), and the
  manual "Verify install" workflow installs every channel on fresh runners.
