"""Which guard hook each host gets on each operating system.

A host decides how a hook starts: Claude Code and Codex hand a ``command``
string to a POSIX shell on macOS and Linux, Claude Code starts a hook with
an ``args`` list directly with no shell, and on Windows Codex hands the
string to PowerShell.  The guard is written in the form that each host runs
the same way everywhere, and every form must still be recognised as mureo's
by the code that upgrades, reports and removes it.
"""

from __future__ import annotations

import json
import os
import subprocess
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
from mureo.cli.settings_remove import remove_credential_guard
from mureo.cli.setup_codex import (
    CODEX_HOOK_TRUST_NOTICE,
    install_codex_credential_guard,
    remove_codex_credential_guard,
)
from mureo.web.status_collector import _detect_auth_hook
from tests.credential_guard_support import pre_tool_use
from tests.hook_guard_runner import deny_decision

_CODES = (_PATH_GUARD_CODE, _BASH_GUARD_CODE)
_HOSTS = (credential_guard.HOST_CLAUDE_CODE, credential_guard.HOST_CODEX)
_WINDOWS_PYTHON = "C:\\Python312\\python.exe"
# The characters PowerShell reads as a single quote: the ASCII one and
# U+2018, U+2019, U+201A, U+201B.
_POWERSHELL_QUOTES = ("'", "\u2018", "\u2019", "\u201a", "\u201b")
_FOREIGN_HOOK = {
    "matcher": "Bash",
    "hooks": [{"type": "command", "command": "echo foreign-hook"}],
}


def _hooks(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [entry["hooks"][0] for entry in entries]


def _portable(code: str) -> str:
    return f'{credential_guard.GUARD_LAUNCH} "{code}" # {credential_guard.GUARD_TAG}'


def _powershell(interpreter: str, code: str) -> str:
    """The PowerShell line, written out by hand for a quote-free reason."""
    quoted = interpreter.replace("'", "''")
    return (
        f"& '{quoted}' -ISc \"{code}\"; if ($LASTEXITCODE -ne 0) "
        f"{{ [Console]::Error.WriteLine('{_LAUNCH_REASON}'); exit 2 }} "
        f"# {credential_guard.GUARD_TAG}"
    )


@pytest.fixture
def on_posix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(credential_guard, "_ON_WINDOWS", False)


@pytest.fixture
def on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(credential_guard, "_ON_WINDOWS", True)
    monkeypatch.setattr(sys, "executable", _WINDOWS_PYTHON)


# ---------------------------------------------------------------------------
# The form per host and OS
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestFormsPerHost:
    def test_no_host_is_the_portable_form_without_extra_keys(self) -> None:
        assert _hooks(credential_guard.guard_entries()) == [
            {"type": "command", "command": _portable(code)} for code in _CODES
        ]

    @pytest.mark.usefixtures("on_posix")
    def test_claude_code_on_posix_names_this_interpreter_and_blocks_on_failure(
        self,
    ) -> None:
        hooks = _hooks(
            credential_guard.guard_entries(host=credential_guard.HOST_CLAUDE_CODE)
        )
        assert hooks == [
            {
                "type": "command",
                "command": credential_guard._guard_command(code, True),
                "onFailure": "block",
            }
            for code in _CODES
        ]
        assert all(hook["command"].startswith("p=") for hook in hooks)

    @pytest.mark.usefixtures("on_posix")
    def test_codex_on_posix_names_this_interpreter_without_on_failure(
        self,
    ) -> None:
        """Codex trusts a hook by its definition, so the hook carries no key
        that one Codex release reads and another drops."""
        hooks = _hooks(credential_guard.guard_entries(host=credential_guard.HOST_CODEX))
        assert hooks == [
            {"type": "command", "command": credential_guard._guard_command(code, True)}
            for code in _CODES
        ]
        assert all(hook["command"].startswith("p=") for hook in hooks)

    @pytest.mark.usefixtures("on_windows")
    def test_claude_code_on_windows_starts_the_interpreter_directly(self) -> None:
        hooks = _hooks(
            credential_guard.guard_entries(host=credential_guard.HOST_CLAUDE_CODE)
        )
        assert hooks == [
            {
                "type": "command",
                "command": _WINDOWS_PYTHON,
                "args": ["-ISc", code, credential_guard.GUARD_TAG],
                "onFailure": "block",
            }
            for code in _CODES
        ]

    @pytest.mark.usefixtures("on_windows")
    def test_codex_on_windows_gets_a_powershell_line(self) -> None:
        hooks = _hooks(credential_guard.guard_entries(host=credential_guard.HOST_CODEX))
        assert hooks == [
            {"type": "command", "command": _powershell(_WINDOWS_PYTHON, code)}
            for code in _CODES
        ]

    @pytest.mark.parametrize("windows", [False, True])
    @pytest.mark.parametrize("host", _HOSTS)
    def test_unknown_interpreter_falls_back_to_the_portable_line(
        self, monkeypatch: pytest.MonkeyPatch, host: str, windows: bool
    ) -> None:
        monkeypatch.setattr(credential_guard, "_ON_WINDOWS", windows)
        monkeypatch.setattr(sys, "executable", "")
        # Only Claude Code off Windows: on Windows ``python3`` is often not a
        # command, so blocking on its failure would block every guarded call.
        blocks = host == credential_guard.HOST_CLAUDE_CODE and not windows
        extra = {"onFailure": "block"} if blocks else {}
        assert _hooks(credential_guard.guard_entries(host=host)) == [
            {"type": "command", "command": _portable(code), **extra} for code in _CODES
        ]

    @pytest.mark.parametrize(
        "build",
        [
            credential_guard.path_guard_entry,
            credential_guard.bash_guard_entry,
            credential_guard.guard_entries,
        ],
    )
    def test_unknown_host_is_refused(self, build: Any) -> None:
        with pytest.raises(ValueError, match="cursor"):
            build(host="cursor")

    @pytest.mark.parametrize("windows", [False, True])
    @pytest.mark.parametrize("host", _HOSTS)
    def test_entries_are_fresh_copies(
        self, monkeypatch: pytest.MonkeyPatch, host: str, windows: bool
    ) -> None:
        monkeypatch.setattr(credential_guard, "_ON_WINDOWS", windows)
        first = credential_guard.guard_entries(host=host)
        second = credential_guard.guard_entries(host=host)
        assert first == second
        for one, two in zip(_hooks(first), _hooks(second), strict=True):
            assert one is not two
            if "args" in one:
                assert one["args"] is not two["args"]

    @pytest.mark.parametrize("windows", [False, True])
    @pytest.mark.parametrize("host", [None, *_HOSTS])
    def test_every_form_is_a_guard_entry(
        self, monkeypatch: pytest.MonkeyPatch, host: str | None, windows: bool
    ) -> None:
        monkeypatch.setattr(credential_guard, "_ON_WINDOWS", windows)
        entries = credential_guard.guard_entries(host=host)
        assert all(credential_guard.is_guard_entry(e) for e in entries)


# ---------------------------------------------------------------------------
# The PowerShell line
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestThePowerShellLine:
    def test_plain_interpreter(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(sys, "executable", _WINDOWS_PYTHON)
        for code in _CODES:
            line = credential_guard._powershell_guard_command(code)
            assert line == _powershell(_WINDOWS_PYTHON, code)
            assert line.count(f'"{code}"') == 1

    def test_space_and_single_quote_in_the_interpreter_path(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """PowerShell's single-quoted string takes everything literally but
        ``'``, which is written twice."""
        interpreter = "C:\\Users\\O'Brien\\my venv\\Scripts\\python.exe"
        monkeypatch.setattr(sys, "executable", interpreter)
        line = credential_guard._powershell_guard_command(_PATH_GUARD_CODE)
        assert line.startswith(
            "& 'C:\\Users\\O''Brien\\my venv\\Scripts\\python.exe' -ISc \""
        )
        assert line.endswith(f"# {credential_guard.GUARD_TAG}")

    def test_the_reason_is_single_quoted_with_quotes_doubled(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sys, "executable", _WINDOWS_PYTHON)
        monkeypatch.setattr(credential_guard, "_LAUNCH_REASON", "it's down")
        line = credential_guard._powershell_guard_command(_PATH_GUARD_CODE)
        assert "[Console]::Error.WriteLine('it''s down'); exit 2 }" in line

    @pytest.mark.parametrize("quote", _POWERSHELL_QUOTES)
    def test_every_single_quote_character_in_the_path_is_doubled(
        self, monkeypatch: pytest.MonkeyPatch, quote: str
    ) -> None:
        """PowerShell ends a single-quoted string on any of these, so each is
        written twice, which reads back as the one character."""
        monkeypatch.setattr(sys, "executable", f"C:\\a{quote}b\\python.exe")
        line = credential_guard._powershell_guard_command(_PATH_GUARD_CODE)
        assert line.startswith(f"& 'C:\\a{quote}{quote}b\\python.exe' -ISc \"")

    @pytest.mark.parametrize("quote", _POWERSHELL_QUOTES)
    def test_every_single_quote_character_in_the_reason_is_doubled(
        self, monkeypatch: pytest.MonkeyPatch, quote: str
    ) -> None:
        monkeypatch.setattr(sys, "executable", _WINDOWS_PYTHON)
        monkeypatch.setattr(credential_guard, "_LAUNCH_REASON", f"a{quote}b")
        line = credential_guard._powershell_guard_command(_PATH_GUARD_CODE)
        assert f"[Console]::Error.WriteLine('a{quote}{quote}b'); exit 2 }}" in line

    def test_exits_two_only_when_the_interpreter_did_not_succeed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sys, "executable", _WINDOWS_PYTHON)
        line = credential_guard._powershell_guard_command(_BASH_GUARD_CODE)
        tail = line.split(f'"{_BASH_GUARD_CODE}"', 1)[1]
        assert tail.startswith("; if ($LASTEXITCODE -ne 0) { ")


# ---------------------------------------------------------------------------
# Recognising mureo's hooks
# ---------------------------------------------------------------------------

_TAG = credential_guard.GUARD_TAG


@pytest.mark.unit
class TestTagDetection:
    @pytest.mark.parametrize(
        "hook",
        [
            {"type": "command", "command": f"python3 -ISc pass # {_TAG}"},
            {"type": "command", "command": "python.exe", "args": ["-ISc", "x", _TAG]},
        ],
    )
    def test_tagged_hooks_are_claimed(self, hook: dict[str, Any]) -> None:
        assert credential_guard.is_guard_hook(hook)
        assert credential_guard.is_guard_entry({"matcher": "Bash", "hooks": [hook]})

    @pytest.mark.parametrize(
        "hook",
        [
            None,
            "python3 # " + _TAG,
            {"type": "command", "command": "echo hi"},
            {"type": "command", "command": "python.exe", "args": _TAG},
            {"type": "command", "command": "python.exe", "args": {"a": _TAG}},
            {"type": "command", "command": "python.exe", "args": [1, None, [_TAG]]},
            {"type": "command", "command": "python.exe", "args": [{"x": _TAG}]},
            {"type": "command", "matcher": _TAG, "args": ["-ISc"]},
        ],
    )
    def test_untagged_or_malformed_hooks_are_not_claimed(self, hook: Any) -> None:
        assert not credential_guard.is_guard_hook(hook)
        assert not credential_guard.is_guard_entry({"matcher": "Bash", "hooks": [hook]})


# ---------------------------------------------------------------------------
# Installers, removers and the status row
# ---------------------------------------------------------------------------

_FORMS = [
    pytest.param(None, False, id="portable"),
    pytest.param(credential_guard.HOST_CLAUDE_CODE, False, id="claude-posix"),
    pytest.param(credential_guard.HOST_CLAUDE_CODE, True, id="claude-windows"),
    pytest.param(credential_guard.HOST_CODEX, False, id="codex-posix"),
    pytest.param(credential_guard.HOST_CODEX, True, id="codex-windows"),
]


def _entries_in_form(
    monkeypatch: pytest.MonkeyPatch, host: str | None, windows: bool
) -> list[dict[str, Any]]:
    with monkeypatch.context() as patched:
        patched.setattr(credential_guard, "_ON_WINDOWS", windows)
        return credential_guard.guard_entries(host=host)


def _write(config: Path, entries: list[Any]) -> None:
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(json.dumps({"hooks": {"PreToolUse": entries}}), encoding="utf-8")


@pytest.mark.unit
@pytest.mark.parametrize(("host", "windows"), _FORMS)
class TestEveryFormIsRemovedAndReported:
    def test_claude_code_remove(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        host: str | None,
        windows: bool,
    ) -> None:
        settings = tmp_path / ".claude" / "settings.json"
        _write(settings, [_FOREIGN_HOOK, *_entries_in_form(monkeypatch, host, windows)])

        assert remove_credential_guard(settings_path=settings).changed is True
        assert pre_tool_use(settings) == [_FOREIGN_HOOK]

    def test_codex_remove(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        host: str | None,
        windows: bool,
    ) -> None:
        hooks_file = tmp_path / ".codex" / "hooks.json"
        _write(
            hooks_file, [*_entries_in_form(monkeypatch, host, windows), _FOREIGN_HOOK]
        )

        assert remove_codex_credential_guard(hooks_file) == hooks_file
        assert pre_tool_use(hooks_file) == [_FOREIGN_HOOK]

    def test_status_row_reads_it_as_installed(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        host: str | None,
        windows: bool,
    ) -> None:
        settings = tmp_path / ".claude" / "settings.json"
        _write(settings, _entries_in_form(monkeypatch, host, windows))
        _write(
            settings.parent / "hooks.json", _entries_in_form(monkeypatch, host, windows)
        )

        assert _detect_auth_hook(credential_guard.HOST_CLAUDE_CODE, settings)
        assert _detect_auth_hook(credential_guard.HOST_CODEX, settings)


@pytest.mark.unit
@pytest.mark.parametrize("windows", [False, True])
class TestInstallersWriteTheirHostsForm:
    def test_claude_code(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, windows: bool
    ) -> None:
        monkeypatch.setattr(credential_guard, "_ON_WINDOWS", windows)
        with patch("mureo.auth_setup.Path.home", return_value=tmp_path):
            result = install_credential_guard()

        assert result == tmp_path / ".claude" / "settings.json"
        assert pre_tool_use(result) == credential_guard.guard_entries(
            host=credential_guard.HOST_CLAUDE_CODE
        )

    def test_codex(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, windows: bool
    ) -> None:
        monkeypatch.setattr(credential_guard, "_ON_WINDOWS", windows)
        hooks_file = tmp_path / ".codex" / "hooks.json"

        assert install_codex_credential_guard(hooks_file) == hooks_file
        assert pre_tool_use(hooks_file) == credential_guard.guard_entries(
            host=credential_guard.HOST_CODEX
        )


# ---------------------------------------------------------------------------
# The trust notice of ``mureo setup codex``
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_setup_codex_prints_the_trust_notice_in_both_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """mureo cannot tell whether the hooks are trusted, so the notice follows
    the guard line whether the hooks were just written or already there."""
    import typer.testing

    from mureo.cli.main import app

    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    monkeypatch.setattr("mureo.cli.setup_cmd.is_tty", lambda: False)
    runner = typer.testing.CliRunner()

    outputs = [runner.invoke(app, ["setup", "codex", "--skip-auth"]) for _ in range(2)]

    for result, guard_line in zip(
        outputs,
        ("Credential guard installed:", "Credential guard already installed."),
        strict=True,
    ):
        assert result.exit_code == 0, result.output
        lines = result.output.splitlines()
        index = next(i for i, line in enumerate(lines) if line.startswith(guard_line))
        assert lines[index + 1] == CODEX_HOOK_TRUST_NOTICE
        assert result.output.count(CODEX_HOOK_TRUST_NOTICE) == 1


# ---------------------------------------------------------------------------
# The shell-free form, run the way Claude Code runs it
# ---------------------------------------------------------------------------


def _exec_hooks(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """The shell-free hooks, built for the interpreter running the tests."""
    with monkeypatch.context() as patched:
        patched.setattr(credential_guard, "_ON_WINDOWS", True)
        hooks = _hooks(
            credential_guard.guard_entries(host=credential_guard.HOST_CLAUDE_CODE)
        )
    assert all("args" in hook for hook in hooks)
    return hooks


def _run_exec(
    hook: dict[str, Any], tool_name: str, tool_input: dict[str, str], home: Path
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home))
    return subprocess.run(  # noqa: S603 - fixed argv built by the test
        [hook["command"], *hook["args"]],
        input=json.dumps({"tool_name": tool_name, "tool_input": tool_input}),
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )


@pytest.mark.unit
class TestTheShellFreeFormRuns:
    def test_path_guard(self, fake_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        hook = _exec_hooks(monkeypatch)[0]
        denied = {"file_path": str(fake_home / ".mureo" / "credentials.json")}
        allowed = {"file_path": str(fake_home / "notes.txt")}
        for tool_input, expected in ((denied, "deny"), (allowed, None)):
            proc = _run_exec(hook, "Read", tool_input, fake_home)
            assert proc.returncode == 0, (proc.returncode, proc.stdout, proc.stderr)
            assert deny_decision(proc) == expected, (proc.stdout, proc.stderr)

    def test_bash_guard(self, fake_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        hook = _exec_hooks(monkeypatch)[1]
        denied = {"command": "cat ~/.mureo/credentials.json"}
        allowed = {"command": "ls -la"}
        for tool_input, expected in ((denied, "deny"), (allowed, None)):
            proc = _run_exec(hook, "Bash", tool_input, fake_home)
            assert proc.returncode == 0, (proc.returncode, proc.stdout, proc.stderr)
            assert deny_decision(proc) == expected, (proc.stdout, proc.stderr)
