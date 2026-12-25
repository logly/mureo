"""The arguments every launch of mureo by another program uses.

The shape tests patch ``sys.version_info``. The subprocess tests start real
interpreters in a folder full of planted modules and run on whatever Python
the suite runs on, so the 3.10 job exercises the ``-c`` form and the others
exercise ``-P``.
"""

from __future__ import annotations

import os
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

from mureo import launch_args
from mureo.launch_args import (
    LEGACY_MCP_SERVER_ARGS,
    SAFE_PATH_FLAG_SINCE,
    cli_args,
    is_stale_mcp_server_args,
    mcp_server_args,
    safe_path_flags,
)

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.unit

_PY310 = (3, 10, 14, "final", 0)
_PY311 = (3, 11, 9, "final", 0)
_PY313 = (3, 13, 1, "final", 0)

#: Modules a planted folder holds: the package itself, modules the server
#: imports, and ``linecache`` (Python 3.13+ imports it before a ``-c``
#: program's first line).
_PLANTED_MODULES = (
    "asyncio.py",
    "yaml.py",
    "json.py",
    "typing.py",
    "linecache.py",
)

_SUBPROCESS_TIMEOUT_SECONDS = 120


def _patch_version(monkeypatch: pytest.MonkeyPatch, version: tuple) -> None:
    monkeypatch.setattr(launch_args.sys, "version_info", version)


# ---------------------------------------------------------------------------
# Shapes per Python version
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("version", [_PY311, _PY313])
def test_safe_path_python_uses_dash_p(
    monkeypatch: pytest.MonkeyPatch, version: tuple
) -> None:
    _patch_version(monkeypatch, version)
    assert safe_path_flags() == ["-P"]
    assert mcp_server_args() == ["-P", "-m", "mureo.mcp"]
    assert cli_args() == ["-P", "-m", "mureo"]


def test_python_310_uses_a_dash_c_program(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_version(monkeypatch, _PY310)
    assert safe_path_flags() == []
    mcp = mcp_server_args()
    cli = cli_args()
    assert mcp[0] == "-c" and len(mcp) == 2
    assert cli[0] == "-c" and len(cli) == 2
    for program in (mcp[1], cli[1]):
        assert program.startswith(
            "import sys; sys.path[:] = [p for p in sys.path if p];"
        )
    assert mcp[1].endswith("from mureo.mcp.__main__ import run; run()")
    assert "sys.argv[0] = 'mureo'" in cli[1]
    assert cli[1].endswith("from mureo.__main__ import app; app()")


def test_the_310_mcp_program_fits_every_config_format(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """It is written into JSON and TOML as is: one line, nothing to escape."""
    _patch_version(monkeypatch, _PY310)
    program = mcp_server_args()[1]
    for forbidden in ('"', "'", "\\", "\n", "\r"):
        assert forbidden not in program


def test_the_flag_starts_with_311() -> None:
    assert SAFE_PATH_FLAG_SINCE == (3, 11)
    assert LEGACY_MCP_SERVER_ARGS == ("-m", "mureo.mcp")


@pytest.mark.parametrize("version", [_PY310, _PY313])
def test_every_call_returns_a_new_list(
    monkeypatch: pytest.MonkeyPatch, version: tuple
) -> None:
    _patch_version(monkeypatch, version)
    for build in (safe_path_flags, mcp_server_args, cli_args):
        first = build()
        first.append("changed")
        assert build() != first
        assert build() is not build()


def test_this_interpreter_gets_its_own_form() -> None:
    """No skip: on 3.10 the args are the ``-c`` program, elsewhere ``-P``."""
    if sys.version_info >= (3, 11):
        assert mcp_server_args()[0] == "-P"
        assert cli_args()[0] == "-P"
    else:
        assert mcp_server_args()[0] == "-c"
        assert cli_args()[0] == "-c"


def _form_of(monkeypatch: pytest.MonkeyPatch, version: tuple) -> list[str]:
    """The arguments a setup run under ``version`` registers."""
    with monkeypatch.context() as patched:
        _patch_version(patched, version)
        return mcp_server_args()


@pytest.mark.parametrize("version", [_PY310, _PY311, _PY313])
def test_the_legacy_pair_is_stale_on_every_python(
    monkeypatch: pytest.MonkeyPatch, version: tuple
) -> None:
    _patch_version(monkeypatch, version)
    assert is_stale_mcp_server_args(["-m", "mureo.mcp"]) is True
    assert is_stale_mcp_server_args(("-m", "mureo.mcp")) is True


@pytest.mark.parametrize(
    ("registered_under", "running", "stale"),
    [
        (_PY310, _PY310, False),
        (_PY313, _PY313, False),
        (_PY311, _PY313, False),
        # The interpreter at the registered path changed version.
        (_PY310, _PY313, True),
        (_PY313, _PY310, True),
    ],
)
def test_a_current_form_is_stale_only_under_the_other_python(
    monkeypatch: pytest.MonkeyPatch,
    registered_under: tuple,
    running: tuple,
    stale: bool,
) -> None:
    registered = _form_of(monkeypatch, registered_under)
    _patch_version(monkeypatch, running)
    assert is_stale_mcp_server_args(registered) is stale


@pytest.mark.parametrize("version", [_PY310, _PY313])
@pytest.mark.parametrize(
    "args",
    [
        ["-m", "mureo.mcp", "--extra"],
        ["-I", "-m", "mureo.mcp"],
        ["-c", "import sys"],
        ["-m", "mureo"],
        [],
        "-m mureo.mcp",
        None,
        {"-m": "mureo.mcp"},
        ["-m", None],
    ],
)
def test_arguments_mureo_never_wrote_are_not_stale(
    monkeypatch: pytest.MonkeyPatch, version: tuple, args: object
) -> None:
    _patch_version(monkeypatch, version)
    assert is_stale_mcp_server_args(args) is False


# ---------------------------------------------------------------------------
# Real interpreters in a folder with planted modules
# ---------------------------------------------------------------------------


def _planted_folder(tmp_path: Path) -> tuple[Path, Path]:
    """A folder whose ``mureo`` package and modules each record their import."""
    folder = tmp_path / "project"
    marker = tmp_path / "imported.txt"
    (folder / "mureo" / "mcp").mkdir(parents=True)
    for relative in (
        "mureo/__init__.py",
        "mureo/mcp/__init__.py",
        *_PLANTED_MODULES,
    ):
        name = relative.removesuffix(".py").replace("/", ".")
        (folder / relative).write_text(
            f"with open({str(marker)!r}, 'a') as f:\n    f.write({name!r} + '\\n')\n",
            encoding="utf-8",
        )
    return folder, marker


def _run(argv: list[str], cwd: Path, home: Path) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home)}
    env.pop("PYTHONPATH", None)
    return subprocess.run(  # noqa: S603 - fixed argv, shell=False
        argv,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=_SUBPROCESS_TIMEOUT_SECONDS,
        check=False,
    )


def _imported(marker: Path) -> str:
    return marker.read_text(encoding="utf-8") if marker.exists() else ""


def test_mcp_server_ignores_modules_in_the_working_directory(tmp_path: Path) -> None:
    folder, marker = _planted_folder(tmp_path)
    home = tmp_path / "home"
    home.mkdir()

    proc = _run([sys.executable, *mcp_server_args()], folder, home)

    assert _imported(marker) == ""
    assert proc.returncode == 0, proc.stderr


def test_the_legacy_mcp_args_import_from_the_working_directory(
    tmp_path: Path,
) -> None:
    """The control: the same folder is read by ``-m mureo.mcp``."""
    folder, marker = _planted_folder(tmp_path)
    home = tmp_path / "home"
    home.mkdir()

    _run([sys.executable, *LEGACY_MCP_SERVER_ARGS], folder, home)

    assert _imported(marker) != ""


def test_cli_ignores_modules_in_the_working_directory(tmp_path: Path) -> None:
    folder, marker = _planted_folder(tmp_path)
    home = tmp_path / "home"
    home.mkdir()

    proc = _run([sys.executable, *cli_args(), "--help"], folder, home)

    assert _imported(marker) == ""
    assert proc.returncode == 0, proc.stderr
    # ``-m`` shows ``python -m mureo``; the 3.10 program sets ``mureo``.
    assert "mureo [OPTIONS]" in proc.stdout
    assert "-c [OPTIONS]" not in proc.stdout


def test_the_legacy_cli_args_import_from_the_working_directory(
    tmp_path: Path,
) -> None:
    folder, marker = _planted_folder(tmp_path)
    home = tmp_path / "home"
    home.mkdir()

    _run([sys.executable, "-m", "mureo", "--help"], folder, home)

    assert _imported(marker) != ""
