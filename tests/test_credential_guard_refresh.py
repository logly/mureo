"""Tests for ``mureo.cli.credential_guard_refresh``.

The refresh runs on every ``mureo configure`` start and after ``mureo
upgrade``, so it must rewrite a host's hook file only when a tagged guard
hook in it is not the current one, leave every other file byte for byte as
it is, and report a file it could not read without raising.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from mureo import credential_guard
from mureo.cli.credential_guard_refresh import report_credential_guard_refresh
from mureo.cli.setup_codex import CODEX_HOOK_TRUST_NOTICE
from tests.credential_guard_support import pre_tool_use
from tests.hook_guard_runner import previous_launch_command

_FOREIGN_HOOK = {
    "matcher": "Bash",
    "hooks": [{"type": "command", "command": "echo foreign-hook"}],
}


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Redirect ``Path.home()`` at ``tmp_path`` for each test."""
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    return tmp_path


def _claude(home: Path) -> Path:
    return home / ".claude" / "settings.json"


def _codex(home: Path) -> Path:
    return home / ".codex" / "hooks.json"


_HOSTS = {
    "claude": credential_guard.HOST_CLAUDE_CODE,
    "codex": credential_guard.HOST_CODEX,
}


def _current(host: str) -> list[dict[str, Any]]:
    """The entries each host's installer writes."""
    return credential_guard.guard_entries(host=_HOSTS[host])


def _previous_entries() -> list[dict[str, Any]]:
    """Both guard entries as the release before wrote them."""
    return [
        {
            "matcher": entry["matcher"],
            "hooks": [
                {
                    "type": "command",
                    "command": previous_launch_command(entry["hooks"][0]["command"]),
                }
            ],
        }
        for entry in credential_guard.guard_entries()
    ]


def _write(config: Path, entries: list[Any]) -> str:
    config.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps({"hooks": {"PreToolUse": entries}}, indent=2)
    config.write_text(text, encoding="utf-8")
    return text


def _skipped_line(config: Path, exc_name: str) -> str:
    return (
        f"Credential-guard refresh skipped for {config} ({exc_name}); its hooks "
        "were left as they are. Fix that file (it must be readable, writable "
        "JSON) and start `mureo configure` again."
    )


@pytest.mark.unit
def test_stale_entries_are_rewritten_on_both_hosts(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for config in (_claude(home), _codex(home)):
        _write(config, [_FOREIGN_HOOK, *_previous_entries()])

    report_credential_guard_refresh()

    captured = capsys.readouterr()
    for host, config in (("claude", _claude(home)), ("codex", _codex(home))):
        assert pre_tool_use(config) == [_FOREIGN_HOOK, *_current(host)]
        assert captured.out.count(f"Refreshed credential-guard hooks at {config}.")
    assert captured.out.count("Refreshed credential-guard hooks") == 2
    assert captured.out.count(CODEX_HOOK_TRUST_NOTICE) == 1
    assert captured.err == ""


@pytest.mark.unit
@pytest.mark.parametrize("host", ["claude", "codex"])
@pytest.mark.parametrize("kept", [0, 1])
def test_one_current_guard_left_alone(
    home: Path, capsys: pytest.CaptureFixture[str], host: str, kept: int
) -> None:
    """A guard hook that was removed is not brought back while the one that
    is left is current: there is nothing to rewrite."""
    config = _claude(home) if host == "claude" else _codex(home)
    original = _write(config, [_current(host)[kept]])

    report_credential_guard_refresh()

    assert config.read_text(encoding="utf-8") == original
    assert capsys.readouterr() == ("", "")


@pytest.mark.unit
@pytest.mark.parametrize("host", ["claude", "codex"])
def test_current_guards_before_a_foreign_entry_left_alone(
    home: Path, capsys: pytest.CaptureFixture[str], host: str
) -> None:
    config = _claude(home) if host == "claude" else _codex(home)
    original = _write(config, [*_current(host), _FOREIGN_HOOK])

    report_credential_guard_refresh()

    assert config.read_text(encoding="utf-8") == original
    assert capsys.readouterr() == ("", "")


@pytest.mark.unit
def test_malformed_file_is_reported_and_the_other_host_refreshed(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    claude = _claude(home)
    claude.parent.mkdir(parents=True)
    claude.write_text("{not json", encoding="utf-8")
    _write(_codex(home), _previous_entries())

    report_credential_guard_refresh()

    captured = capsys.readouterr()
    assert claude.read_text(encoding="utf-8") == "{not json"
    assert captured.err.strip() == _skipped_line(claude, "JSONDecodeError")
    assert f"Refreshed credential-guard hooks at {_codex(home)}." in captured.out
    assert pre_tool_use(_codex(home)) == _current("codex")


@pytest.mark.unit
def test_unreadable_file_is_reported_and_the_other_host_refreshed(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A directory where the file should be cannot be read on any platform,
    without depending on file permissions."""
    _write(_claude(home), _previous_entries())
    codex = _codex(home)
    codex.mkdir(parents=True)

    report_credential_guard_refresh()

    captured = capsys.readouterr()
    lines = captured.err.strip().splitlines()
    assert len(lines) == 1
    assert lines[0].startswith(f"Credential-guard refresh skipped for {codex} (")
    assert lines[0].endswith("and start `mureo configure` again.")
    assert f"Refreshed credential-guard hooks at {_claude(home)}." in captured.out
    assert pre_tool_use(_claude(home)) == _current("claude")


@pytest.mark.unit
def test_missing_file_is_silent(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _write(_codex(home), _previous_entries())

    report_credential_guard_refresh()

    captured = capsys.readouterr()
    assert not _claude(home).exists()
    assert captured.err == ""
    assert captured.out == (
        f"Refreshed credential-guard hooks at {_codex(home)}.\n"
        f"{CODEX_HOOK_TRUST_NOTICE}\n"
    )


@pytest.mark.unit
def test_top_level_not_an_object_is_nothing_to_refresh(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    claude = _claude(home)
    claude.parent.mkdir(parents=True)
    claude.write_text("[]", encoding="utf-8")

    report_credential_guard_refresh()

    assert claude.read_text(encoding="utf-8") == "[]"
    assert capsys.readouterr() == ("", "")


@pytest.mark.unit
def test_claude_portable_form_is_rewritten_for_this_interpreter(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A Claude Code file holding the portable form (an earlier release wrote
    it) is rewritten, and the Codex trust notice is not printed for it."""
    _write(_claude(home), credential_guard.guard_entries())

    report_credential_guard_refresh()

    assert pre_tool_use(_claude(home)) == _current("claude")
    assert capsys.readouterr() == (
        f"Refreshed credential-guard hooks at {_claude(home)}.\n",
        "",
    )


@pytest.mark.unit
def test_claude_entries_for_another_interpreter_are_rewritten(
    home: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A venv recreated elsewhere, or mureo run from another install."""
    with monkeypatch.context() as patched:
        patched.setattr(sys, "executable", str(home / "other-venv" / "bin" / "python"))
        other = _current("claude")
    assert other != _current("claude")
    _write(_claude(home), other)

    report_credential_guard_refresh()

    assert pre_tool_use(_claude(home)) == _current("claude")
    assert capsys.readouterr().out.count("Refreshed credential-guard hooks") == 1


@pytest.mark.unit
def test_codex_portable_form_is_rewritten_with_the_trust_notice(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Codex runs a rewritten hook only once it is trusted again, so the
    rewrite says so, once."""
    _write(_codex(home), credential_guard.guard_entries())

    report_credential_guard_refresh()

    assert pre_tool_use(_codex(home)) == _current("codex")
    assert capsys.readouterr() == (
        f"Refreshed credential-guard hooks at {_codex(home)}.\n"
        f"{CODEX_HOOK_TRUST_NOTICE}\n",
        "",
    )


@pytest.mark.unit
def test_both_hosts_current_is_nothing_to_refresh(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    claude = _write(_claude(home), _current("claude"))
    codex = _write(_codex(home), _current("codex"))

    report_credential_guard_refresh()

    assert _claude(home).read_text(encoding="utf-8") == claude
    assert _codex(home).read_text(encoding="utf-8") == codex
    assert capsys.readouterr() == ("", "")
