"""How a credential-guard hook line starts the interpreter that runs its payload.

A payload that ran always exits 0, with or without a deny decision.  A line
whose interpreter could not run the payload at all -- no ``python3`` on
PATH, or a version-manager shim that fails for the folder the host was
opened in -- ends non-zero without a decision, and a host reads any failing
exit other than 2 as a non-blocking error and lets the call through.  The
form that names mureo's own interpreter closes that for a host that hands
the line to a POSIX shell; these tests run it through real shells, with the
interpreter present, gone, and shadowed by a failing ``python3``.
"""

from __future__ import annotations

import json
import os
import shlex
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from mureo import credential_guard
from mureo._credential_guard.bash_guard import _BASH_GUARD_CODE
from mureo._credential_guard.path_guard import _PATH_GUARD_CODE
from mureo._credential_guard.reasons import _LAUNCH_REASON
from mureo.auth_setup import install_credential_guard
from mureo.cli.setup_codex import install_codex_credential_guard
from tests.credential_guard_support import needs_shell, pre_tool_use
from tests.hook_guard_runner import (
    BASH,
    SH,
    _plant_shadow_modules,
    deny_decision,
    extract_python_code,
    run_guard_in_shell,
)

_TAG_SUFFIX = f" # {credential_guard.GUARD_TAG}"

posix_only = pytest.mark.skipif(
    os.name == "nt", reason="the own-interpreter form is only written off Windows"
)

# A failing version-manager shim: what ``python3`` resolves to when the
# folder a host is opened in names a version that is not installed.  It
# leaves a marker next to itself so a test can tell whether it was run.
_FAILING_SHIM = (
    "#!/bin/sh\n"
    ': > "$0.ran"\n'
    "echo \"python3: version '3.99' is not installed\" >&2\n"
    "exit 1\n"
)


def _portable_entries() -> list[dict[str, Any]]:
    """Both entries in the portable form, built without the keyword."""
    return [
        {
            "matcher": matcher,
            "hooks": [
                {
                    "type": "command",
                    "command": f'{credential_guard.GUARD_LAUNCH} "{code}"{_TAG_SUFFIX}',
                }
            ],
        }
        for matcher, code in (
            (credential_guard.PATH_TOOLS_MATCHER, _PATH_GUARD_CODE),
            (credential_guard.BASH_MATCHER, _BASH_GUARD_CODE),
        )
    ]


def _commands(entries: list[dict[str, Any]]) -> list[str]:
    return [str(entry["hooks"][0]["command"]) for entry in entries]


@pytest.fixture
def posix_host(monkeypatch: pytest.MonkeyPatch) -> None:
    """Build the commands as they are built off Windows, on any platform."""
    monkeypatch.setattr(credential_guard, "_ON_WINDOWS", False)


# ---------------------------------------------------------------------------
# The two forms
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestTheTwoForms:
    def test_portable_form_is_unchanged(self) -> None:
        assert credential_guard.guard_entries() == _portable_entries()

    @pytest.mark.usefixtures("posix_host")
    def test_own_interpreter_form_names_this_interpreter(self) -> None:
        commands = _commands(
            credential_guard.guard_entries(host=credential_guard.HOST_CLAUDE_CODE)
        )
        for command, code in zip(
            commands, (_PATH_GUARD_CODE, _BASH_GUARD_CODE), strict=True
        ):
            assert command.startswith(f"p={shlex.quote(sys.executable)}; "), command
            assert command.count(f'"{code}"') == 1
            assert command.endswith(_TAG_SUFFIX)
            assert extract_python_code(command) == code

    @pytest.mark.usefixtures("posix_host")
    def test_entry_builders_agree_with_the_command_builders(self) -> None:
        host = credential_guard.HOST_CLAUDE_CODE
        assert credential_guard.path_guard_entry(host=host)["hooks"][0][
            "command"
        ] == credential_guard.path_guard_command(own_interpreter=True)
        assert credential_guard.bash_guard_entry(host=host)["hooks"][0][
            "command"
        ] == credential_guard.bash_guard_command(own_interpreter=True)

    def test_windows_command_is_the_portable_line(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The shell line naming this interpreter is POSIX ``sh`` syntax, so
        the command builders never produce it on Windows."""
        monkeypatch.setattr(credential_guard, "_ON_WINDOWS", True)
        assert credential_guard.path_guard_command(own_interpreter=True) == (
            credential_guard.path_guard_command()
        )
        assert credential_guard.bash_guard_command(own_interpreter=True) == (
            credential_guard.bash_guard_command()
        )

    @pytest.mark.usefixtures("posix_host")
    def test_an_unknown_interpreter_gets_the_portable_line(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sys, "executable", "")
        assert _commands(
            credential_guard.guard_entries(host=credential_guard.HOST_CLAUDE_CODE)
        ) == _commands(credential_guard.guard_entries())

    @pytest.mark.usefixtures("posix_host")
    def test_own_interpreter_entries_are_fresh_copies(self) -> None:
        first = credential_guard.guard_entries(host=credential_guard.HOST_CLAUDE_CODE)
        second = credential_guard.guard_entries(host=credential_guard.HOST_CLAUDE_CODE)
        assert first == second
        assert first[0] is not second[0]
        assert first[0]["hooks"] is not second[0]["hooks"]

    def test_launch_reason_is_one_literal_shell_word(self) -> None:
        """The reason is printed by the shell line, not by a payload, so it
        is held to what single quotes on that line can carry unchanged."""
        assert _LAUNCH_REASON.isascii()
        for hazard in ('"', "'", "`", "$", "!", "\\", "\n"):
            assert hazard not in _LAUNCH_REASON, hazard
        assert shlex.quote(_LAUNCH_REASON) == f"'{_LAUNCH_REASON}'"


# ---------------------------------------------------------------------------
# Through a real shell
# ---------------------------------------------------------------------------

_SHELLS = [
    pytest.param(SH, id="sh", marks=pytest.mark.skipif(SH is None, reason="no sh")),
    pytest.param(BASH, id="bash"),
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


def _own_command(which: str) -> str:
    """The guard line built for the interpreter ``sys.executable`` names."""
    if which == "path":
        return credential_guard.path_guard_command(own_interpreter=True)
    return credential_guard.bash_guard_command(own_interpreter=True)


def _assert_guards(
    which: str,
    home: Path,
    shell: str | None,
    *,
    path: str | None = None,
    cwd: Path | None = None,
) -> None:
    """The line built now denies the credentials read and allows the other."""
    command = _own_command(which)
    tool_name, denied, allowed = _calls(which, home)
    env = {"PATH": path} if path is not None else None
    for tool_input, expected in ((denied, "deny"), (allowed, None)):
        proc = run_guard_in_shell(
            command,
            tool_input,
            home,
            tool_name=tool_name,
            cwd=cwd,
            env_extra=env,
            shell=shell,
        )
        assert proc.returncode == 0, proc.stderr
        assert deny_decision(proc) == expected, (tool_input, proc.stdout)


def _assert_blocked(which: str, home: Path, shell: str | None, path: str) -> None:
    """The line exits 2 with the reason on stderr and no decision."""
    tool_name, denied, allowed = _calls(which, home)
    for tool_input in (denied, allowed):
        proc = run_guard_in_shell(
            _own_command(which),
            tool_input,
            home,
            tool_name=tool_name,
            env_extra={"PATH": path},
            shell=shell,
        )
        assert proc.returncode == 2, (proc.returncode, proc.stderr)
        assert _LAUNCH_REASON in proc.stderr
        assert proc.stdout == ""


def _failing_shim(folder: Path) -> Path:
    """A folder whose ``python3`` is ``_FAILING_SHIM``."""
    folder.mkdir()
    shim = folder / "python3"
    shim.write_text(_FAILING_SHIM, encoding="utf-8")
    shim.chmod(0o755)
    return folder


def _missing_interpreter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Point ``sys.executable`` at an interpreter that no longer exists."""
    monkeypatch.setattr(sys, "executable", str(tmp_path / "gone" / "bin" / "python3"))


@needs_shell
@posix_only
@pytest.mark.unit
@pytest.mark.parametrize("shell", _SHELLS)
@pytest.mark.parametrize("which", ["path", "bash"])
class TestOwnInterpreterThroughARealShell:
    """Run the own-interpreter line the way Claude Code runs it: ``sh -c``."""

    def test_present_interpreter_guards(
        self, fake_home: Path, which: str, shell: str | None
    ) -> None:
        _assert_guards(which, fake_home, shell)

    def test_present_interpreter_ignores_modules_in_the_working_folder(
        self, fake_home: Path, which: str, shell: str | None
    ) -> None:
        folder = _plant_shadow_modules(fake_home / "project")
        _assert_guards(which, fake_home, shell, cwd=folder)
        assert sorted(p.name for p in folder.glob("*.imported")) == []

    def test_missing_interpreter_falls_back_to_python3_on_path(
        self,
        fake_home: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        which: str,
        shell: str | None,
    ) -> None:
        _missing_interpreter(tmp_path, monkeypatch)
        _assert_guards(which, fake_home, shell)

    def test_missing_interpreter_and_no_python3_blocks(
        self,
        fake_home: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        which: str,
        shell: str | None,
    ) -> None:
        """PATH holds only an empty folder: the line uses nothing but the
        shell's builtins, so ``python3`` is the one thing not found."""
        _missing_interpreter(tmp_path, monkeypatch)
        empty = tmp_path / "empty-bin"
        empty.mkdir()
        _assert_blocked(which, fake_home, shell, str(empty))

    def test_missing_interpreter_and_a_failing_python3_blocks(
        self,
        fake_home: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        which: str,
        shell: str | None,
    ) -> None:
        _missing_interpreter(tmp_path, monkeypatch)
        shim = _failing_shim(tmp_path / "shims")
        _assert_blocked(
            which, fake_home, shell, f"{shim}{os.pathsep}{os.environ['PATH']}"
        )
        assert (shim / "python3.ran").exists()

    def test_present_interpreter_that_fails_blocks_without_the_fallback(
        self,
        fake_home: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        which: str,
        shell: str | None,
    ) -> None:
        """The fallback is for an interpreter file that is gone.  One that is
        still there but cannot run the payload blocks the call, even with a
        working ``python3`` on PATH: which interpreter runs the guard is
        settled before the payload starts."""
        broken = _failing_shim(tmp_path / "broken-venv") / "python3"
        monkeypatch.setattr(sys, "executable", str(broken))
        _assert_blocked(which, fake_home, shell, os.environ["PATH"])
        assert (broken.parent / "python3.ran").exists()

    def test_present_interpreter_never_runs_a_failing_python3(
        self, fake_home: Path, tmp_path: Path, which: str, shell: str | None
    ) -> None:
        shim = _failing_shim(tmp_path / "shims")
        _assert_guards(
            which, fake_home, shell, path=f"{shim}{os.pathsep}{os.environ['PATH']}"
        )
        assert not (shim / "python3.ran").exists()

    def test_interpreter_path_with_a_space_and_a_quote(
        self,
        fake_home: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        which: str,
        shell: str | None,
    ) -> None:
        """The path is one shell word however it is spelled.  A failing
        ``python3`` first on PATH shows the named interpreter is the one
        that ran, rather than the fallback."""
        folder = tmp_path / "it's a dir"
        folder.mkdir()
        link = folder / "python3"
        link.symlink_to(os.path.realpath(sys.executable))
        monkeypatch.setattr(sys, "executable", str(link))
        assert _own_command(which).startswith(f"p={shlex.quote(str(link))}; ")
        shim = _failing_shim(tmp_path / "shims")
        _assert_guards(
            which, fake_home, shell, path=f"{shim}{os.pathsep}{os.environ['PATH']}"
        )
        assert not (shim / "python3.ran").exists()


# ---------------------------------------------------------------------------
# What each installer writes
# ---------------------------------------------------------------------------


@posix_only
@pytest.mark.unit
class TestInstallersWriteTheirHostsForm:
    def test_claude_code_gets_the_own_interpreter_form(self, tmp_path: Path) -> None:
        with patch("mureo.auth_setup.Path.home", return_value=tmp_path):
            result = install_credential_guard()

        assert result == tmp_path / ".claude" / "settings.json"
        entries = pre_tool_use(result)
        assert entries == credential_guard.guard_entries(
            host=credential_guard.HOST_CLAUDE_CODE
        )
        assert all(c.startswith("p=") for c in _commands(entries))

    def test_codex_gets_the_own_interpreter_form(self, tmp_path: Path) -> None:
        """Codex hands the line to a POSIX shell off Windows too."""
        hooks_file = tmp_path / ".codex" / "hooks.json"

        assert install_codex_credential_guard(hooks_file) == hooks_file
        entries = pre_tool_use(hooks_file)
        assert entries == credential_guard.guard_entries(
            host=credential_guard.HOST_CODEX
        )
        assert all(c.startswith("p=") for c in _commands(entries))

    def test_claude_code_rewrites_the_portable_form(self, tmp_path: Path) -> None:
        """A Claude Code file can hold the portable form (an earlier release wrote it);
        it is not current there, so a re-install rewrites it."""
        settings_path = tmp_path / ".claude" / "settings.json"
        settings_path.parent.mkdir()
        settings_path.write_text(
            json.dumps({"hooks": {"PreToolUse": _portable_entries()}}),
            encoding="utf-8",
        )

        with patch("mureo.auth_setup.Path.home", return_value=tmp_path):
            result = install_credential_guard()

        assert result == settings_path
        assert pre_tool_use(settings_path) == credential_guard.guard_entries(
            host=credential_guard.HOST_CLAUDE_CODE
        )
