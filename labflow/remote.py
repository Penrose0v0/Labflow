"""Run commands on a server over SSH and move files with rsync.

`Remote` is the only place that spawns `ssh`/`rsync`. `LocalRemote` executes
the same scripts on the local machine (used by tests and by `host: localhost`
style experiments without SSH).
"""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
from dataclasses import dataclass
from typing import Sequence

from .errors import ConnectionFailed, RemoteCommandError, SyncError
from .shell import bash_wrap

SSH_CONNECT_TIMEOUT = "15"
MARK = "LF\t"  # prefix for machine-readable lines emitted by helper scripts


@dataclass
class Result:
    returncode: int
    stdout: str
    stderr: str

    def marked_lines(self) -> list[list[str]]:
        """Lines emitted by helper scripts as `LF<TAB>field<TAB>field...`."""
        out = []
        for line in self.stdout.splitlines():
            if line.startswith(MARK):
                out.append(line[len(MARK):].split("\t"))
        return out

    def marked(self, key: str) -> str | None:
        for fields in self.marked_lines():
            if fields and fields[0] == key:
                return fields[1] if len(fields) > 1 else ""
        return None


class Remote:
    """A server reachable as an SSH host alias."""

    def __init__(self, host: str, login_shell: bool = True):
        self.host = host
        self.login_shell = login_shell

    # ---- ssh -----------------------------------------------------------
    def _ssh_base(self, batch: bool, tty: bool = False) -> list[str]:
        args = ["ssh", "-o", f"ConnectTimeout={SSH_CONNECT_TIMEOUT}"]
        if batch:
            args += ["-o", "BatchMode=yes"]
        if tty:
            args.append("-t")
        else:
            args.append("-T")
        return args

    def run(self, script: str, batch: bool = True, timeout: float | None = None) -> Result:
        """Run a bash script remotely and capture its output."""
        cmd = self._ssh_base(batch) + [self.host, "--", *bash_wrap(script, self.login_shell)]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired as exc:
            raise ConnectionFailed(f"ssh {self.host}: timed out after {timeout}s") from exc
        except FileNotFoundError as exc:
            raise ConnectionFailed("ssh executable not found") from exc
        res = Result(proc.returncode, proc.stdout, proc.stderr)
        if proc.returncode == 255:
            raise ConnectionFailed(f"ssh {self.host}: {proc.stderr.strip() or 'connection failed'}")
        return res

    def check(self, script: str, what: str, timeout: float | None = None) -> Result:
        """Like run(), but raise RemoteCommandError if the script fails."""
        res = self.run(script, timeout=timeout)
        if res.returncode != 0:
            detail = (res.stderr.strip() or res.stdout.strip())[-2000:]
            raise RemoteCommandError(f"{what} failed on {self.host} (exit {res.returncode}): {detail}")
        return res

    def stream(self, script: str, tty: bool | None = None) -> int:
        """Run a bash script remotely, attached to this terminal. Returns exit status."""
        if tty is None:
            tty = sys.stdin.isatty() and sys.stdout.isatty()
        cmd = self._ssh_base(batch=False, tty=tty) + [self.host, "--", *bash_wrap(script, self.login_shell)]
        try:
            proc = subprocess.run(cmd)
        except FileNotFoundError as exc:
            raise ConnectionFailed("ssh executable not found") from exc
        except KeyboardInterrupt:
            return 130
        if proc.returncode == 255:
            raise ConnectionFailed(f"ssh {self.host}: connection failed (exit 255)")
        return proc.returncode

    # ---- rsync ---------------------------------------------------------
    def rsync_path(self, remote_abs_path: str) -> str:
        """Format an absolute remote path as an rsync remote spec."""
        # rsync hands the path to the remote shell; quote it so spaces survive.
        return f"{self.host}:{shlex.quote(remote_abs_path)}"

    def rsync(self, args: Sequence[str], cwd: str | None = None, show_output: bool = False) -> Result:
        cmd = ["rsync", "-e", f"ssh -o ConnectTimeout={SSH_CONNECT_TIMEOUT}", *args]
        try:
            if show_output:
                proc = subprocess.run(cmd, cwd=cwd, text=True, stderr=subprocess.PIPE)
                res = Result(proc.returncode, "", proc.stderr)
                if proc.stderr:
                    sys.stderr.write(proc.stderr)
            else:
                proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
                res = Result(proc.returncode, proc.stdout, proc.stderr)
        except FileNotFoundError as exc:
            raise SyncError("rsync executable not found") from exc
        except KeyboardInterrupt:
            raise SyncError("rsync interrupted")
        if res.returncode == 255 or (res.returncode == 12 and "ssh:" in res.stderr):
            raise ConnectionFailed(f"rsync to {self.host}: {res.stderr.strip() or 'connection failed'}")
        if res.returncode != 0:
            raise SyncError(f"rsync failed (exit {res.returncode}): {res.stderr.strip()[-2000:]}")
        return res

    def describe(self) -> str:
        return self.host


class LocalRemote(Remote):
    """Executes the same scripts locally. Used for tests and local runs."""

    def __init__(self, login_shell: bool = False):
        super().__init__(host="localhost", login_shell=login_shell)

    def run(self, script: str, batch: bool = True, timeout: float | None = None) -> Result:
        flags = "-lc" if self.login_shell else "-c"
        proc = subprocess.run(["bash", flags, script], capture_output=True, text=True, timeout=timeout,
                              stdin=subprocess.DEVNULL, env=os.environ.copy())
        return Result(proc.returncode, proc.stdout, proc.stderr)

    def stream(self, script: str, tty: bool | None = None) -> int:
        flags = "-lc" if self.login_shell else "-c"
        try:
            return subprocess.run(["bash", flags, script]).returncode
        except KeyboardInterrupt:
            return 130

    def rsync_path(self, remote_abs_path: str) -> str:
        return remote_abs_path

    def rsync(self, args: Sequence[str], cwd: str | None = None, show_output: bool = False) -> Result:
        cmd = ["rsync", *args]
        proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
        res = Result(proc.returncode, proc.stdout, proc.stderr)
        if show_output and proc.stdout:
            sys.stdout.write(proc.stdout)
        if res.returncode != 0:
            raise SyncError(f"rsync failed (exit {res.returncode}): {res.stderr.strip()[-2000:]}")
        return res

    def describe(self) -> str:
        return "local"


def make_remote(host: str) -> Remote:
    if host == "local":
        return LocalRemote()
    return Remote(host)
