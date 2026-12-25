"""Tests for :mod:`mureo.pip_env`.

The helper exists so every pip / ensurepip subprocess forces the child
Python's stdio to UTF-8 — without it a Japanese Windows (cp932) crashes pip
on a non-cp932 character (e.g. U+00B7) in its rich-rendered output before any
of it reaches mureo. ``run_pip_subprocess`` runs each of those subprocesses
in an empty directory so a ``pip`` / ``ensurepip`` package, or a module they
import, in the directory mureo was started from is never imported.
"""

from __future__ import annotations

import os
import subprocess
import sys
import venv
from pathlib import Path
from typing import Any

import pytest

import mureo
from mureo.pip_env import (
    pip_install_cmd,
    pip_self_upgrade_cmd,
    pip_subprocess_env,
    run_pip_subprocess,
)

_PACKAGE_ROOT = Path(mureo.__file__).resolve().parent


@pytest.mark.unit
def test_sets_utf8_io_switches() -> None:
    env = pip_subprocess_env()
    assert env["PYTHONIOENCODING"] == "utf-8:replace"
    assert env["PYTHONUTF8"] == "1"


@pytest.mark.unit
def test_preserves_existing_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """The result is a COPY of os.environ plus the switches — pip still needs
    PATH / index config, so we must not hand it a 2-key dict."""
    monkeypatch.setenv("MUREO_TEST_SENTINEL", "kept")
    env = pip_subprocess_env()
    assert env["MUREO_TEST_SENTINEL"] == "kept"
    assert "PATH" in env


@pytest.mark.unit
def test_does_not_mutate_os_environ(monkeypatch: pytest.MonkeyPatch) -> None:
    """Mutating the returned dict must not leak back into the process env."""
    import os

    monkeypatch.delenv("PYTHONUTF8", raising=False)
    env = pip_subprocess_env()
    env["PYTHONUTF8"] = "tampered"
    assert os.environ.get("PYTHONUTF8") != "tampered"


@pytest.mark.unit
def test_pip_self_upgrade_cmd_targets_this_venv() -> None:
    """#910: the pip that resolves an upgrade is upgraded first, in this venv."""
    assert pip_self_upgrade_cmd() == [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--upgrade",
        "pip",
    ]


@pytest.mark.unit
def test_pip_install_cmd_puts_the_sentinel_before_targets() -> None:
    """The ``--`` sentinel precedes every target so none is read as a flag."""
    cmd = pip_install_cmd(["mureo", "mureo-foo==1.2.3"])
    assert cmd == [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--upgrade",
        "--",
        "mureo",
        "mureo-foo==1.2.3",
    ]
    assert cmd[0] == sys.executable
    assert cmd.index("--") < cmd.index("mureo")


@pytest.mark.unit
def test_run_pip_subprocess_starts_in_an_empty_directory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The runner owns ``cwd``, ``env`` and ``check`` and forwards the rest;
    ``cwd`` is an empty directory of its own, removed after the call."""
    seen: dict[str, Any] = {}

    def _fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        cwd = Path(kwargs["cwd"])
        seen.update(kwargs, is_dir=cwd.is_dir(), entries=list(cwd.iterdir()))
        return subprocess.CompletedProcess(cmd, returncode=7)

    monkeypatch.setattr("mureo.pip_env.subprocess.run", _fake_run)

    proc = run_pip_subprocess(["pip", "--version"], capture_output=True, timeout=5)

    assert proc.returncode == 7
    assert seen["is_dir"] is True
    assert seen["entries"] == []
    assert Path(seen["cwd"]).resolve() != Path.cwd().resolve()
    assert not Path(seen["cwd"]).exists()
    assert seen["env"]["PYTHONIOENCODING"] == "utf-8:replace"
    assert seen["env"]["PYTHONUTF8"] == "1"
    assert seen["check"] is False
    assert seen["capture_output"] is True
    assert seen["timeout"] == 5


def _plant(
    directory: Path,
    marker: Path,
    *,
    packages: tuple[str, ...] = (),
    modules: tuple[str, ...] = (),
) -> None:
    """Write packages and modules into ``directory`` that leave ``marker``."""
    planted = f"open({str(marker)!r}, 'a').close()\nraise SystemExit(3)\n"
    directory.mkdir(parents=True, exist_ok=True)
    for package in packages:
        (directory / package).mkdir()
        for name in ("__init__.py", "__main__.py"):
            (directory / package / name).write_text(planted, encoding="utf-8")
    for module in modules:
        (directory / f"{module}.py").write_text(planted, encoding="utf-8")


def test_run_pip_subprocess_ignores_modules_in_the_working_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``mureo upgrade`` and the configure server run pip from whatever
    directory they were started in. Neither a ``pip`` package there nor a
    module pip imports may be imported; the venv's pip must answer."""
    cwd = tmp_path / "untrusted"
    marker = tmp_path / "imported.txt"
    _plant(
        cwd,
        marker,
        packages=("pip", "ensurepip"),
        modules=("optparse", "runpy", "json"),
    )
    monkeypatch.chdir(cwd)

    proc = run_pip_subprocess(
        [sys.executable, "-m", "pip", "--version"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )

    assert not marker.exists()
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.startswith("pip ")


def _venv_python(root: Path) -> Path:
    scripts = "Scripts" if os.name == "nt" else "bin"
    name = "python.exe" if os.name == "nt" else "python"
    return root / scripts / name


# Several seconds: it builds a venv and installs pip into it from the bundled wheel.
@pytest.mark.slow
@pytest.mark.usefixtures("only_when_asked_for")
def test_run_pip_subprocess_covers_the_processes_ensurepip_starts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """ensurepip installs pip by starting a Python process of its own, which
    takes no flag from its parent but does inherit the directory. In a venv
    without pip, a module that process imports must not come from the
    directory mureo was started from."""
    env_dir = tmp_path / "venv"
    venv.EnvBuilder(with_pip=False).create(env_dir)
    python = str(_venv_python(env_dir))
    cwd = tmp_path / "untrusted"
    marker = tmp_path / "imported.txt"
    _plant(cwd, marker, modules=("optparse",))
    monkeypatch.chdir(cwd)

    proc = run_pip_subprocess(
        [python, "-m", "ensurepip", "--upgrade"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )

    assert not marker.exists()
    assert proc.returncode == 0, proc.stderr
    check = run_pip_subprocess(
        [python, "-m", "pip", "--version"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    assert check.returncode == 0, check.stderr
    assert check.stdout.startswith("pip ")


@pytest.mark.unit
def test_only_pip_env_builds_the_pip_child_environment() -> None:
    """Every pip / ensurepip subprocess goes through ``run_pip_subprocess``,
    so no other module needs the child environment; one that builds it is
    starting pip itself, outside the empty directory."""
    offenders = [
        str(path.relative_to(_PACKAGE_ROOT))
        for path in sorted(_PACKAGE_ROOT.rglob("*.py"))
        if path.name != "pip_env.py" or path.parent != _PACKAGE_ROOT
        if "pip_subprocess_env(" in path.read_text(encoding="utf-8")
    ]
    assert offenders == []
