"""``mureo.providers.pipx_launch``: the entry form and the released forms."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from mureo.providers.catalog import PIPX_APPS
from mureo.providers.pipx_launch import PROGRAM, pipx_run_entry

pytestmark = pytest.mark.unit

_PY = "/opt/older/bin/python3.11"
_ADS_SPEC = "git+https://github.com/googleads/google-ads-mcp.git"
_GA4_RELEASED = ["run", "--python", _PY, "analytics-mcp"]
_ADS_RELEASED = ["run", "--python", _PY, "--spec", _ADS_SPEC, "google-ads-mcp"]


def test_entry_starts_pipx_through_the_interpreter() -> None:
    assert pipx_run_entry(_PY, "pkg", "app") == {
        "command": _PY,
        "args": [
            "-I",
            "-c",
            PROGRAM,
            "pipx",
            "run",
            "--python",
            _PY,
            "--spec",
            "pkg",
            "app",
        ],
    }


def test_program_survives_every_writer_unchanged() -> None:
    """JSON, TOML basic strings and the ``claude`` CLI escape a double quote
    or a backslash; the program has neither and is a single line."""
    assert '"' not in PROGRAM
    assert "\\" not in PROGRAM
    assert "\n" not in PROGRAM
    compile(PROGRAM, "<pipx-launch>", "exec")


def test_program_changes_to_the_installation_folder_before_pipx() -> None:
    assert PROGRAM.index("os.chdir(sys.prefix)") < PROGRAM.index("os.execvp")
    assert "gettempdir" not in PROGRAM


@pytest.mark.parametrize(
    ("provider_id", "args"),
    [
        ("ga4-official", _GA4_RELEASED),
        ("ga4-official", ["run", "--python", "/opt/py 3/bin/python", "analytics-mcp"]),
        ("google-ads-official", _ADS_RELEASED),
    ],
)
def test_released_forms_are_recognised_with_their_interpreter(
    provider_id: str, args: list[str]
) -> None:
    entry = {"type": "stdio", "command": "pipx", "args": args, "env": {"K": "v"}}

    assert PIPX_APPS[provider_id].released_python(entry) == args[2]


_GA4_OTHER = [
    pytest.param({"command": "pipx", "args": [*_GA4_RELEASED, "-v"]}, id="extra-arg"),
    pytest.param(
        {"command": "pipx", "args": ["run", "--python", _PY, "other-mcp"]},
        id="other-app",
    ),
    pytest.param(
        {"command": "pipx", "args": ["run", "--python", _PY, "--spec", "x", "x"]},
        id="spec",
    ),
    pytest.param({"command": "pipx", "args": ["run", "analytics-mcp"]}, id="no-py"),
    *(
        pytest.param(
            {"command": "pipx", "args": ["run", "--python", python, "analytics-mcp"]},
            id=f"python-{name}",
        )
        for name, python in (
            ("empty", ""),
            ("bare-name", "python3"),
            ("relative", "bin/python"),
            ("escape", "/usr/bin/py\x1bthon"),
            ("newline", "/usr/bin/python\n"),
        )
    ),
    pytest.param(
        {"command": "pipx", "args": ["run", "--python", 3, "analytics-mcp"]},
        id="non-string-python",
    ),
    pytest.param({"command": "/usr/local/bin/pipx", "args": _GA4_RELEASED}, id="path"),
    pytest.param({"command": "uvx", "args": _GA4_RELEASED}, id="not-pipx"),
    pytest.param({"command": "pipx", "args": tuple(_GA4_RELEASED)}, id="tuple"),
    pytest.param({"command": "pipx", "args": " ".join(_GA4_RELEASED)}, id="str"),
    pytest.param({"command": "pipx"}, id="no-args"),
    pytest.param(pipx_run_entry(_PY, "analytics-mcp", "analytics-mcp"), id="new"),
    pytest.param(None, id="none"),
    pytest.param(["pipx"], id="not-a-dict"),
    pytest.param({"command": "pipx", "args": _ADS_RELEASED}, id="the-other-app"),
]


@pytest.mark.parametrize("entry", _GA4_OTHER)
def test_other_ga4_entries_are_not_a_released_form(entry: object) -> None:
    assert PIPX_APPS["ga4-official"].released_python(entry) is None


@pytest.mark.parametrize(
    "args",
    [
        pytest.param([*_ADS_RELEASED, "--verbose"], id="extra-arg"),
        pytest.param(_ADS_RELEASED[:3] + _ADS_RELEASED[5:], id="no-spec"),
        pytest.param(
            [*_ADS_RELEASED[:4], "google-ads-mcp", "google-ads-mcp"], id="pypi-spec"
        ),
    ],
)
def test_other_google_ads_entries_are_not_a_released_form(args: list[str]) -> None:
    entry = {"command": "pipx", "args": args}

    assert PIPX_APPS["google-ads-official"].released_python(entry) is None


#: Run by PROGRAM in place of pipx: reports what it was given and exits 7.
_PROBE = (
    "import json,os,sys;"
    "print(json.dumps({'argv': sys.argv[1:], 'cwd': os.getcwd(),"
    " 'stdin': sys.stdin.read()}));"
    "sys.exit(7)"
)
_ARGS = ["two words", 'a "quoted" arg', "it's", "back\\slash", ""]


def _run_program(*argv: str, cwd: Path, stdin: str = "") -> subprocess.CompletedProcess:
    return subprocess.run(  # noqa: S603 — this interpreter and fixed arguments
        [sys.executable, "-I", "-c", PROGRAM, *argv],
        cwd=cwd,
        input=stdin,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_program_hands_the_process_over_unchanged(tmp_path: Path) -> None:
    """Arguments, stdin and the exit code pass through, and the child runs in
    the interpreter's installation folder, not the folder it was started in.
    POSIX takes the ``execvp`` branch and Windows the child-process one."""
    proc = _run_program(
        sys.executable, "-I", "-c", _PROBE, *_ARGS, cwd=tmp_path, stdin="in\nput"
    )

    assert proc.returncode == 7, proc.stderr
    seen = json.loads(proc.stdout)
    assert seen["argv"] == _ARGS
    assert seen["stdin"] == "in\nput"
    assert os.path.samefile(seen["cwd"], sys.prefix)


def test_program_fails_when_the_executable_is_missing(tmp_path: Path) -> None:
    proc = _run_program("mureo-test-no-such-executable", cwd=tmp_path)

    assert proc.returncode != 0
