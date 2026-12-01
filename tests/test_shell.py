import subprocess

import pytest

from labflow.shell import cd_expr, env_exports, quote, remote_expr


def bash_eval(expr: str, env: dict | None = None) -> str:
    return subprocess.run(["bash", "-c", f"printf '%s' {expr}"], capture_output=True, text=True,
                          env={"HOME": "/home/u", "SCRATCH": "/scr atch", **(env or {})}).stdout


@pytest.mark.parametrize(
    "value,expected",
    [
        ("/abs/path", "/abs/path"),
        ("~", "/home/u"),
        ("~/research/x", "/home/u/research/x"),
        ("~/with space/x", "/home/u/with space/x"),
        ("$SCRATCH/out", "/scr atch/out"),
        ("${SCRATCH}/out", "/scr atch/out"),
        ("a $b 'c' \"d\" ;rm", "a  'c' \"d\" ;rm"),
        ("\\$literal", "$literal"),
        ("", ""),
        ("user~/x", "user~/x"),
    ],
)
def test_remote_expr_expands_on_remote_shell(value, expected):
    assert bash_eval(remote_expr(value)) == expected


def test_remote_expr_does_not_expand_locally():
    assert "$HOME" in remote_expr("~/x") and "/Users" not in remote_expr("~/x")


def test_env_exports_quoting():
    script = env_exports({"A": "x y", "B": "$A/z", "C": "it's"})
    out = subprocess.run(["bash", "-c", script + '\nprintf "%s|%s|%s" "$A" "$B" "$C"'], capture_output=True, text=True)
    assert out.stdout == "x y|x y/z|it's"


def test_env_exports_rejects_bad_names():
    with pytest.raises(ValueError):
        env_exports({"1BAD": "x"})
    with pytest.raises(ValueError):
        env_exports({"A;rm -rf": "x"})


def test_quote_empty():
    assert quote("") == "''"


def test_cd_expr_fails_loudly(tmp_path):
    out = subprocess.run(["bash", "-c", cd_expr(str(tmp_path / "missing")) + "; echo reached"], capture_output=True, text=True)
    assert out.returncode == 97 and "reached" not in out.stdout
