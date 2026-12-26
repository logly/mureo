"""The guard hooks written on Windows, run the way each host runs them.

Codex hands a hook's ``command`` to PowerShell on Windows
(``-NoProfile -Command``), so the line mureo writes there is PowerShell.
These tests run it the same way, with the tool call on stdin: a call the
guard allows exits 0 with no decision, a protected one prints the deny
decision and exits 0, and an interpreter that cannot run exits 2 with the
reason on stderr, which Codex reads as a block.  Claude Code starts its hook
from ``command`` and ``args`` with no shell; that hook is started the same
way here, and one naming a missing interpreter fails to start.

They only run on Windows.  Every assertion carries the exit code, stdout
and stderr, because a failure here can only be read from a CI log.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from mureo import credential_guard
from mureo._credential_guard.reasons import _LAUNCH_REASON
from tests.hook_guard_runner import deny_decision

pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(os.name != "nt", reason="PowerShell hook lines run on Windows"),
]

_POWERSHELL = shutil.which("powershell")
_PWSH = shutil.which("pwsh")

_SHELLS = [
    pytest.param(
        _POWERSHELL,
        id="powershell",
        marks=pytest.mark.skipif(_POWERSHELL is None, reason="no powershell"),
    ),
    pytest.param(
        _PWSH, id="pwsh", marks=pytest.mark.skipif(_PWSH is None, reason="no pwsh")
    ),
]


def _calls(which: str, home: Path) -> tuple[str, dict[str, str], dict[str, str]]:
    """The tool name, a call the guard denies, and one it allows."""
    if which == "path":
        return (
            "Read",
            {"file_path": str(home / ".mureo" / "credentials.json")},
            {"file_path": str(home / "notes.txt")},
        )
    return (
        "Bash",
        {"command": "cat ~/.mureo/credentials.json"},
        {"command": "ls -la"},
    )


def _codex_line(monkeypatch: pytest.MonkeyPatch, which: str, interpreter: str) -> str:
    """The Codex line for ``which`` guard, naming ``interpreter``."""
    with monkeypatch.context() as patched:
        patched.setattr(credential_guard, "_ON_WINDOWS", True)
        patched.setattr(sys, "executable", interpreter)
        entries = credential_guard.guard_entries(host=credential_guard.HOST_CODEX)
    hook: dict[str, Any] = entries[0 if which == "path" else 1]["hooks"][0]
    assert "onFailure" not in hook and "args" not in hook, hook
    return str(hook["command"])


def _run(
    shell: str, line: str, tool_name: str, tool_input: dict[str, str], home: Path
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home))
    return subprocess.run(  # noqa: S603 - fixed argv built by the test
        [shell, "-NoProfile", "-Command", line],
        input=json.dumps({"tool_name": tool_name, "tool_input": tool_input}),
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )


def _shown(proc: subprocess.CompletedProcess[str]) -> str:
    return f"rc={proc.returncode}\nstdout={proc.stdout!r}\nstderr={proc.stderr!r}"


def _decision(proc: subprocess.CompletedProcess[str]) -> str | None:
    """The run's ``permissionDecision``; stdout that is not the decision JSON
    fails with the run shown rather than with a bare parse error."""
    try:
        return deny_decision(proc)
    except ValueError as exc:
        raise AssertionError(f"stdout is not a hook decision\n{_shown(proc)}") from exc


def _assert_guards(shell: str, line: str, which: str, home: Path) -> None:
    """The line denies the protected call and allows the other, exiting 0."""
    tool_name, denied, allowed = _calls(which, home)
    for tool_input, expected in ((denied, "deny"), (allowed, None)):
        proc = _run(shell, line, tool_name, tool_input, home)
        assert proc.returncode == 0, _shown(proc)
        assert _decision(proc) == expected, _shown(proc)


def _make_venv(tmp_path_factory: pytest.TempPathFactory, name: str) -> str:
    """A venv in a folder called ``name``; its interpreter's path."""
    folder = tmp_path_factory.mktemp("venvs") / name
    proc = subprocess.run(  # noqa: S603 - fixed argv built by the test
        [sys.executable, "-m", "venv", "--without-pip", str(folder)],
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert proc.returncode == 0, _shown(proc)
    interpreter = folder / "Scripts" / "python.exe"
    assert interpreter.exists(), str(interpreter)
    return str(interpreter)


@pytest.fixture(scope="module")
def quoted_venv_python(tmp_path_factory: pytest.TempPathFactory) -> str:
    """An interpreter whose path holds a space and a single quote."""
    return _make_venv(tmp_path_factory, "it's a venv")


@pytest.fixture(scope="module")
def bracketed_venv_python(tmp_path_factory: pytest.TempPathFactory) -> str:
    """An interpreter whose path holds square brackets, which PowerShell
    reads as a wildcard class wherever it takes a path pattern."""
    return _make_venv(tmp_path_factory, "venv [x]")


@pytest.mark.parametrize("shell", _SHELLS)
@pytest.mark.parametrize("which", ["path", "bash"])
class TestCodexLineThroughPowerShell:
    def test_this_interpreter_guards(
        self,
        fake_home: Path,
        monkeypatch: pytest.MonkeyPatch,
        which: str,
        shell: str,
    ) -> None:
        line = _codex_line(monkeypatch, which, sys.executable)
        _assert_guards(shell, line, which, fake_home)

    def test_missing_interpreter_exits_two_with_the_reason(
        self,
        fake_home: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        which: str,
        shell: str,
    ) -> None:
        gone = str(tmp_path / "gone" / "Scripts" / "python.exe")
        line = _codex_line(monkeypatch, which, gone)
        tool_name, denied, allowed = _calls(which, fake_home)
        for tool_input in (denied, allowed):
            proc = _run(shell, line, tool_name, tool_input, fake_home)
            assert proc.returncode == 2, _shown(proc)
            assert _LAUNCH_REASON in proc.stderr, _shown(proc)
            assert _decision(proc) is None, _shown(proc)

    def test_interpreter_path_with_a_space_and_a_quote(
        self,
        fake_home: Path,
        monkeypatch: pytest.MonkeyPatch,
        quoted_venv_python: str,
        which: str,
        shell: str,
    ) -> None:
        line = _codex_line(monkeypatch, which, quoted_venv_python)
        assert line.startswith("& '" + quoted_venv_python.replace("'", "''") + "' ")
        _assert_guards(shell, line, which, fake_home)


@pytest.mark.skipif(_POWERSHELL is None, reason="no powershell")
@pytest.mark.parametrize("which", ["path", "bash"])
def test_codex_line_with_square_brackets_in_the_interpreter_path(
    fake_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    bracketed_venv_python: str,
    which: str,
) -> None:
    line = _codex_line(monkeypatch, which, bracketed_venv_python)
    assert line.startswith(f"& '{bracketed_venv_python}' "), line[:200]
    assert _POWERSHELL is not None
    _assert_guards(_POWERSHELL, line, which, fake_home)


# ---------------------------------------------------------------------------
# The Claude Code shell-free hook, started the way Claude Code starts it
# ---------------------------------------------------------------------------


def _claude_hook(
    monkeypatch: pytest.MonkeyPatch, which: str, interpreter: str
) -> dict[str, Any]:
    """The Claude Code hook for ``which`` guard, naming ``interpreter``."""
    with monkeypatch.context() as patched:
        patched.setattr(credential_guard, "_ON_WINDOWS", True)
        patched.setattr(sys, "executable", interpreter)
        entries = credential_guard.guard_entries(host=credential_guard.HOST_CLAUDE_CODE)
    hook: dict[str, Any] = entries[0 if which == "path" else 1]["hooks"][0]
    assert hook.get("onFailure") == "block" and "args" in hook, hook
    return hook


def _spawn(
    hook: dict[str, Any], tool_name: str, tool_input: dict[str, str], home: Path
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home))
    return subprocess.run(  # noqa: S603 - argv taken from the built hook
        [hook["command"], *hook["args"]],
        input=json.dumps({"tool_name": tool_name, "tool_input": tool_input}),
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )


@pytest.mark.parametrize("which", ["path", "bash"])
def test_claude_code_hook_guards_without_a_shell(
    fake_home: Path, monkeypatch: pytest.MonkeyPatch, which: str
) -> None:
    hook = _claude_hook(monkeypatch, which, sys.executable)
    tool_name, denied, allowed = _calls(which, fake_home)
    for tool_input, expected in ((denied, "deny"), (allowed, None)):
        proc = _spawn(hook, tool_name, tool_input, fake_home)
        assert proc.returncode == 0, _shown(proc)
        assert _decision(proc) == expected, _shown(proc)


@pytest.mark.parametrize("which", ["path", "bash"])
def test_claude_code_hook_with_a_missing_interpreter_fails_to_start(
    fake_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, which: str
) -> None:
    """The hook cannot start, which ``onFailure: block`` turns into a block."""
    gone = str(tmp_path / "gone" / "Scripts" / "python.exe")
    hook = _claude_hook(monkeypatch, which, gone)
    tool_name, denied, _allowed = _calls(which, fake_home)
    with pytest.raises(OSError):
        _spawn(hook, tool_name, denied, fake_home)
