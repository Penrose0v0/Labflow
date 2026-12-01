"""Shell quoting helpers for commands that run on the *remote* machine.

Everything here produces POSIX/bash shell fragments. Remote paths and env
values are never expanded locally: `~` and `$VAR` references are turned into
shell expressions that the remote shell expands.
"""

from __future__ import annotations

import re
import shlex
from typing import Iterable, Mapping

ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_VAR_RE = re.compile(r"\\\$|\$\{[A-Za-z_][A-Za-z0-9_]*\}|\$[A-Za-z_][A-Za-z0-9_]*")


def quote(s: str) -> str:
    """shlex.quote, but always returns a non-empty token."""
    return shlex.quote(s) if s else "''"


def remote_expr(value: str) -> str:
    """Return a shell expression that evaluates to `value` on the remote side.

    - A leading `~` or `~/` becomes `$HOME`.
    - `$VAR` and `${VAR}` stay as variable references (expanded remotely).
    - `\\$` yields a literal dollar sign.
    - Everything else is quoted literally (spaces and special chars are safe).
    """
    if value == "":
        return "''"
    parts: list[str] = []
    rest = value
    if rest == "~":
        return '"$HOME"'
    if rest.startswith("~/"):
        parts.append('"$HOME"')
        rest = rest[1:]
    pos = 0
    for m in _VAR_RE.finditer(rest):
        if m.start() > pos:
            parts.append(quote(rest[pos : m.start()]))
        tok = m.group(0)
        if tok == "\\$":
            parts.append("'$'")
        else:
            parts.append('"' + tok + '"')
        pos = m.end()
    if pos < len(rest):
        parts.append(quote(rest[pos:]))
    return "".join(parts) or "''"


def env_exports(env: Mapping[str, str]) -> str:
    """Render `export NAME=<expr>` lines for the remote shell."""
    lines = []
    for name, value in env.items():
        if not ENV_NAME_RE.match(name):
            raise ValueError(f"invalid environment variable name: {name!r}")
        lines.append(f"export {name}={remote_expr(str(value))}")
    return "\n".join(lines)


def cd_expr(path: str) -> str:
    """`cd` into a remote path expression, failing loudly if it does not exist."""
    expr = remote_expr(path)
    return f'cd -- {expr} || {{ echo "labflow: cannot cd to {quote(path)}" >&2; exit 97; }}'


def join_lines(lines: Iterable[str]) -> str:
    return "\n".join(line for line in lines if line is not None)


def bash_wrap(script: str, login: bool = True) -> list[str]:
    """Argument vector that makes a remote shell run `script` under bash."""
    flags = "-lc" if login else "-c"
    return ["bash", flags, quote(script)]
