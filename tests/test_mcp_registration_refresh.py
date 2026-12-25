"""``refresh_mcp_registrations``: rewrite the args of a legacy registration.

Every host gets the same cases: a legacy entry of this interpreter is
rewritten with only ``args`` changed; an entry with the new args, no file or
no entry is left byte for byte; a legacy entry of another interpreter and a
file that cannot be edited safely are reported and left byte for byte.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from mureo.cli import mcp_registration_refresh as refresh_mod
from mureo.cli.mcp_registration_refresh import (
    HOST_CLAUDE_CODE,
    HOST_CLAUDE_DESKTOP,
    HOST_CODEX,
    HOST_GEMINI,
    refresh_mcp_registrations,
    report_mcp_registration_refresh,
)
from mureo.cli.setup_gemini import gemini_manifest_path
from mureo.launch_args import LEGACY_MCP_SERVER_ARGS, mcp_server_args
from mureo.web.action_result import ActionResult
from mureo.web.codex_mcp import install_codex_mcp_block, resolve_codex_config_path
from mureo.web.codex_table import toml_string_value
from mureo.web.desktop_mcp import resolve_desktop_config_path

pytestmark = pytest.mark.unit

_LEGACY = ["-m", "mureo.mcp"]
_OTHER_PYTHON = "/opt/other/bin/python3"
_NOOP = ActionResult(status="noop")
_OK = ActionResult(status="ok")
_OTHER_INTERPRETER = ActionResult.failed("other_interpreter")
_CONFLICT = ActionResult.failed("config_conflict")
_NEW_ARGS_LINE = f"args = {json.dumps(mcp_server_args())}"
_LEGACY_ARGS_LINE = 'args = ["-m", "mureo.mcp"]'


@pytest.fixture
def home(monkeypatch: pytest.MonkeyPatch) -> Path:
    """The throwaway home of the root conftest, with no ``claude`` CLI."""
    monkeypatch.setattr("mureo.auth_setup.shutil.which", lambda _name: None)
    return Path.home()


def _entry(command: str = sys.executable, args: list[str] | None = None) -> dict:
    return {
        "type": "stdio",
        "command": command,
        "args": list(_LEGACY if args is None else args),
        "env": {"MUREO_DISABLE_META_ADS": "1"},
        "operatorKey": {"kept": True},
    }


def _write_json(path: Path, data: Any) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=4), encoding="utf-8")
    return path.read_bytes()


def _json_config(entry: dict) -> dict:
    return {
        "theme": "dark",
        "mcpServers": {"other": {"command": "node", "args": ["x"]}, "mureo": entry},
    }


def _unchanged(path: Path, before: bytes, mtime: int) -> bool:
    return path.read_bytes() == before and os.stat(path).st_mtime_ns == mtime


# ---------------------------------------------------------------------------
# JSON hosts: Claude Code (no CLI), Claude Desktop, Gemini CLI
# ---------------------------------------------------------------------------


def _claude_code_path(home: Path) -> Path:
    return home / ".claude.json"


def _gemini_path(home: Path) -> Path:
    return gemini_manifest_path(home)


_JSON_HOSTS = [
    pytest.param(HOST_CLAUDE_CODE, _claude_code_path, id="claude-code"),
    pytest.param(HOST_CLAUDE_DESKTOP, resolve_desktop_config_path, id="desktop"),
    pytest.param(HOST_GEMINI, _gemini_path, id="gemini"),
]


@pytest.mark.parametrize(("host", "locate"), _JSON_HOSTS)
def test_legacy_entry_of_this_interpreter_is_rewritten(
    home: Path, host: str, locate: Any
) -> None:
    path = locate(home)
    _write_json(path, _json_config(_entry()))

    results = refresh_mcp_registrations(home)

    assert results[host] == _OK
    written = json.loads(path.read_text(encoding="utf-8"))
    assert tuple(written["mcpServers"]["mureo"]["args"]) != LEGACY_MCP_SERVER_ARGS
    assert json.loads(path.read_text(encoding="utf-8")) == _json_config(
        {**_entry(), "args": mcp_server_args()}
    )


@pytest.mark.parametrize(("host", "locate"), _JSON_HOSTS)
@pytest.mark.parametrize(
    "config",
    [
        pytest.param(_json_config({**_entry(), "args": mcp_server_args()}), id="new"),
        pytest.param({"mcpServers": {"other": {"command": "node"}}}, id="no-entry"),
        pytest.param({"theme": "dark"}, id="no-servers"),
        pytest.param(_json_config(_entry(args=["-m", "mureo.mcp", "-v"])), id="own"),
    ],
)
def test_nothing_to_rewrite_leaves_the_file_alone(
    home: Path, host: str, locate: Any, config: Any
) -> None:
    path = locate(home)
    before = _write_json(path, config)
    mtime = os.stat(path).st_mtime_ns

    assert refresh_mcp_registrations(home)[host] == _NOOP
    assert _unchanged(path, before, mtime)


@pytest.mark.parametrize(("host", "locate"), _JSON_HOSTS)
def test_no_file_is_a_noop(home: Path, host: str, locate: Any) -> None:
    assert refresh_mcp_registrations(home)[host] == _NOOP
    assert not locate(home).exists()


@pytest.mark.parametrize(("host", "locate"), _JSON_HOSTS)
def test_legacy_entry_of_another_interpreter_is_reported(
    home: Path, host: str, locate: Any
) -> None:
    path = locate(home)
    before = _write_json(path, _json_config(_entry(command=_OTHER_PYTHON)))

    assert refresh_mcp_registrations(home)[host] == _OTHER_INTERPRETER
    assert path.read_bytes() == before


@pytest.mark.parametrize(("host", "locate"), _JSON_HOSTS)
def test_malformed_file_is_reported_and_kept(
    home: Path, host: str, locate: Any
) -> None:
    path = locate(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"mcpServers": {"mureo": ', encoding="utf-8")
    before = path.read_bytes()

    result = refresh_mcp_registrations(home)[host]

    assert result.status == "error"
    assert result.code == "internal_error"
    assert path.read_bytes() == before


@pytest.mark.parametrize(("host", "locate"), _JSON_HOSTS)
def test_non_object_root_is_reported_and_kept(
    home: Path, host: str, locate: Any
) -> None:
    path = locate(home)
    before = _write_json(path, [1, 2])

    result = refresh_mcp_registrations(home)[host]

    assert (result.code, result.detail) == ("internal_error", "ConfigWriteError")
    assert path.read_bytes() == before


@pytest.mark.parametrize(("host", "locate"), _JSON_HOSTS)
def test_the_form_of_another_python_version_is_rewritten(
    home: Path, host: str, locate: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The interpreter at the registered path was replaced by another version:
    its registration holds the other version's form."""
    running = sys.version_info
    other = (3, 10, 14, "final", 0) if running >= (3, 11) else (3, 13, 1, "final", 0)
    with monkeypatch.context() as patched:
        patched.setattr("mureo.launch_args.sys.version_info", other)
        other_form = mcp_server_args()
    assert other_form != mcp_server_args()
    path = locate(home)
    _write_json(path, _json_config(_entry(args=other_form)))

    assert refresh_mcp_registrations(home)[host] == _OK

    assert json.loads(path.read_text(encoding="utf-8")) == _json_config(
        {**_entry(), "args": mcp_server_args()}
    )


def test_gemini_keeps_the_managed_fields_as_they_are(home: Path) -> None:
    """Only ``args`` changes: the version, description and context file name
    a setup wrote stay, unlike a re-run of ``install_gemini_extension``."""
    path = gemini_manifest_path(home)
    manifest = {
        "name": "mureo",
        "version": "0.1.0",
        "description": "old",
        "contextFileName": "NOTES.md",
        "excludeTools": ["x"],
        **_json_config(_entry()),
    }
    _write_json(path, manifest)

    refresh_mcp_registrations(home)

    expected = {**manifest, **_json_config({**_entry(), "args": mcp_server_args()})}
    assert json.loads(path.read_text(encoding="utf-8")) == expected


# ---------------------------------------------------------------------------
# Claude Code through the ``claude`` CLI
# ---------------------------------------------------------------------------


def _fake_claude(
    monkeypatch: pytest.MonkeyPatch, returncode: int = 0
) -> list[list[str]]:
    calls: list[list[str]] = []

    def fake_run(argv: list[str], **_: object) -> SimpleNamespace:
        calls.append(argv)
        return SimpleNamespace(returncode=returncode, stdout="", stderr="boom")

    monkeypatch.setattr("mureo.auth_setup.shutil.which", lambda _n: "/usr/bin/claude")
    monkeypatch.setattr("mureo.auth_setup.subprocess.run", fake_run)
    return calls


def test_claude_code_rewrite_goes_through_the_cli(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _claude_code_path(home)
    before = _write_json(path, _json_config(_entry()))
    calls = _fake_claude(monkeypatch)

    assert refresh_mcp_registrations(home)[HOST_CLAUDE_CODE] == _OK

    remove, add = calls
    assert remove[1:4] == ["mcp", "remove", "mureo"]
    assert add[1:4] == ["mcp", "add-json", "mureo"]
    assert json.loads(add[4]) == {**_entry(), "args": mcp_server_args()}
    # The CLI owns the write; the file is not edited by hand on this path.
    assert path.read_bytes() == before


def test_claude_code_cli_failure_is_reported(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_json(_claude_code_path(home), _json_config(_entry()))
    _fake_claude(monkeypatch, returncode=1)

    result = refresh_mcp_registrations(home)[HOST_CLAUDE_CODE]

    assert result == ActionResult.failed("register_failed")


def test_claude_code_cli_is_not_run_without_a_legacy_entry(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_json(_claude_code_path(home), _json_config(_entry(command=_OTHER_PYTHON)))
    calls = _fake_claude(monkeypatch)

    refresh_mcp_registrations(home)

    assert calls == []


# ---------------------------------------------------------------------------
# Codex: only the args line of [mcp_servers.mureo] changes
# ---------------------------------------------------------------------------

_COMMAND = f"command = {json.dumps(sys.executable)}"

_WEB_TAGGED_PREFIX = '# my settings\nmodel = "gpt-5"\n\n'
_WEB_TAGGED_SUFFIX = '\n[mcp_servers.other]\ncommand = "node"\nargs = ["x"]\n'

_SETUP_TAGGED = (
    '# my settings\nmodel = "gpt-5"\n'
    "# >>> [mureo-mcp-config] >>>\n"
    "[mcp_servers.mureo]\n"
    f"{_COMMAND}\n"
    f"{_LEGACY_ARGS_LINE}\n"
    "# <<< [mureo-mcp-config] <<<\n"
    '\n[mcp_servers.other]\ncommand = "node"\n'
)

_UNTAGGED_LITERAL = (
    'model = "gpt-5"\n'
    "\n"
    "[mcp_servers.mureo]  # mine\n"
    f"command = '{sys.executable}'\n"
    "  args = ['-m', 'mureo.mcp']\n"
    "startup_timeout_sec = 30\n"
    "\n"
    "[mcp_servers.mureo.env]\n"
    'MUREO_DISABLE_META_ADS = "1"  # keep\n'
    "args = 'not the server args'\n"
)


def _codex_web_tagged(home: Path) -> str:
    config = resolve_codex_config_path(home)
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(_WEB_TAGGED_PREFIX, encoding="utf-8")
    install_codex_mcp_block(config, sys.executable, _LEGACY)
    # The block as the web setup rendered it, in LF whatever the platform.
    return config.read_text(encoding="utf-8") + _WEB_TAGGED_SUFFIX


def _write_codex(home: Path, text: str) -> Path:
    config = resolve_codex_config_path(home)
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_bytes(text.encode("utf-8"))
    return config


@pytest.mark.parametrize(
    ("original", "old_line", "new_line"),
    [
        pytest.param(None, _LEGACY_ARGS_LINE, _NEW_ARGS_LINE, id="web-tagged"),
        pytest.param(_SETUP_TAGGED, _LEGACY_ARGS_LINE, _NEW_ARGS_LINE, id="setup"),
        pytest.param(
            _UNTAGGED_LITERAL,
            "  args = ['-m', 'mureo.mcp']\n",
            f"  {_NEW_ARGS_LINE}\n",
            id="untagged-literal",
        ),
    ],
)
def test_codex_rewrites_only_the_args_line(
    home: Path, original: str | None, old_line: str, new_line: str
) -> None:
    text = _codex_web_tagged(home) if original is None else original
    config = _write_codex(home, text)
    assert text.count(old_line) == 1

    assert refresh_mcp_registrations(home)[HOST_CODEX] == _OK

    assert config.read_bytes() == text.replace(old_line, new_line).encode("utf-8")
    assert old_line not in config.read_text(encoding="utf-8")


@pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=["lf", "crlf"])
def test_codex_keeps_the_line_endings_of_the_file(home: Path, newline: str) -> None:
    """Whatever the platform: an LF file stays LF and a CRLF file CRLF."""
    text = _SETUP_TAGGED.replace("\n", newline)
    config = _write_codex(home, text)

    assert refresh_mcp_registrations(home)[HOST_CODEX] == _OK

    expected = text.replace(_LEGACY_ARGS_LINE, _NEW_ARGS_LINE)
    assert config.read_bytes() == expected.encode("utf-8")


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(f"[mcp_servers.mureo]\n{_COMMAND}\n{_NEW_ARGS_LINE}\n", id="new"),
        pytest.param('[mcp_servers.other]\ncommand = "node"\n', id="no-entry"),
        pytest.param(f"[mcp_servers.mureo]\n{_COMMAND}\n", id="no-args"),
        pytest.param(
            f'[mcp_servers.mureo]\n{_COMMAND}\nargs = ["-m", "mureo.mcp", "-v"]\n',
            id="own-args",
        ),
        pytest.param(
            f"[mcp_servers.mureo]\n{_COMMAND}\nargs = []\n"
            f"[mcp_servers.mureo.env]\n{_LEGACY_ARGS_LINE}\n",
            id="args-in-a-sub-table",
        ),
    ],
)
def test_codex_nothing_to_rewrite_leaves_the_file_alone(home: Path, text: str) -> None:
    config = _write_codex(home, text)
    before = config.read_bytes()
    mtime = os.stat(config).st_mtime_ns

    assert refresh_mcp_registrations(home)[HOST_CODEX] == _NOOP
    assert _unchanged(config, before, mtime)


def test_codex_legacy_entry_of_another_interpreter_is_reported(home: Path) -> None:
    text = f'[mcp_servers.mureo]\ncommand = "{_OTHER_PYTHON}"\n{_LEGACY_ARGS_LINE}\n'
    config = _write_codex(home, text)

    assert refresh_mcp_registrations(home)[HOST_CODEX] == _OTHER_INTERPRETER
    assert config.read_text(encoding="utf-8") == text


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(
            f'[mcp_servers.mureo]\n{_COMMAND}\nargs = [\n  "-m",\n  "mureo.mcp",\n]\n',
            id="multi-line-args",
        ),
        pytest.param(
            f"[mcp_servers.mureo]\n{_COMMAND}\n{_LEGACY_ARGS_LINE}  # note\n",
            id="args-with-a-comment",
        ),
        pytest.param(
            f"[mcp_servers.mureo]\n{_COMMAND}\n{_LEGACY_ARGS_LINE} # see [docs]\n",
            id="args-with-a-comment-ending-in-a-bracket",
        ),
        pytest.param(
            f'[mcp_servers.mureo]\n{_COMMAND}\nargs = ["-m"] # "mureo.mcp"]\n',
            id="args-completed-by-a-comment",
        ),
        pytest.param(
            f"[mcp_servers.mureo]\n{_COMMAND}\n{_LEGACY_ARGS_LINE}\n"
            '[mcp_servers.other]\ncommand = "x"\n'
            '[mcp_servers.mureo.env]\nK = "1"\n',
            id="split-table",
        ),
        pytest.param(
            f'[mcp_servers."mureo"]\n{_COMMAND}\n{_LEGACY_ARGS_LINE}\n',
            id="misspelled-header",
        ),
    ],
)
def test_codex_block_that_cannot_be_edited_safely_is_reported(
    home: Path, text: str
) -> None:
    config = _write_codex(home, text)

    assert refresh_mcp_registrations(home)[HOST_CODEX] == _CONFLICT
    assert config.read_text(encoding="utf-8") == text


def test_codex_command_with_unicode_escapes_is_this_interpreter(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``mureo setup codex`` writes ``command`` with ``json.dumps``, which
    spells a non-ASCII character of the install path as ``\\uXXXX``."""
    python = "/home/\u5409\u6c38/venv/bin/python"
    monkeypatch.setattr(sys, "executable", python)
    command_line = f"command = {json.dumps(python)}"
    assert "\\u5409" in command_line
    text = f"[mcp_servers.mureo]\n{command_line}\n{_LEGACY_ARGS_LINE}\n"
    config = _write_codex(home, text)

    assert refresh_mcp_registrations(home)[HOST_CODEX] == _OK

    assert config.read_text(encoding="utf-8") == text.replace(
        _LEGACY_ARGS_LINE, _NEW_ARGS_LINE
    )


@pytest.mark.parametrize(
    ("token", "value"),
    [
        ('"a\\u5409b"', "a\u5409b"),
        ('"\\U0001F600"', "\U0001f600"),
        # An escaped backslash followed by ``u``: a Windows path, not an escape.
        ('"C:\\\\users\\\\u1234"', "C:\\users\\u1234"),
        # Not valid TOML escapes: kept as written.
        ('"\\ud83d"', "\\ud83d"),
        ('"\\u12"', "\\u12"),
        ('"\\U00110000"', "\\U00110000"),
        ('"\\uZZZZ"', "\\uZZZZ"),
        # A literal string has no escapes.
        ("'\\u5409'", "\\u5409"),
    ],
)
def test_toml_string_value_decodes_unicode_escapes(token: str, value: str) -> None:
    assert toml_string_value(token) == value


def test_codex_duplicate_of_a_tagged_region_is_reported(home: Path) -> None:
    text = _codex_web_tagged(home) + (
        f"\n[mcp_servers.mureo]\n{_COMMAND}\n{_LEGACY_ARGS_LINE}\n"
    )
    config = _write_codex(home, text)

    assert refresh_mcp_registrations(home)[HOST_CODEX] == _CONFLICT
    assert config.read_text(encoding="utf-8") == text


# ---------------------------------------------------------------------------
# Hosts are independent
# ---------------------------------------------------------------------------


def test_one_host_raising_does_not_stop_the_others(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _boom(_home: Path) -> ActionResult:
        raise PermissionError("denied")

    monkeypatch.setattr(refresh_mod, "_refresh_claude_desktop", _boom)
    _write_json(_claude_code_path(home), _json_config(_entry()))
    _write_codex(home, f"[mcp_servers.mureo]\n{_COMMAND}\n{_LEGACY_ARGS_LINE}\n")
    _write_json(gemini_manifest_path(home), _json_config(_entry()))

    results = refresh_mcp_registrations(home)

    assert results == {
        HOST_CLAUDE_CODE: _OK,
        HOST_CLAUDE_DESKTOP: ActionResult.failed("internal_error", "PermissionError"),
        HOST_CODEX: _OK,
        HOST_GEMINI: _OK,
    }


def test_home_defaults_to_the_current_user(home: Path) -> None:
    _write_json(gemini_manifest_path(home), _json_config(_entry()))

    assert refresh_mcp_registrations()[HOST_GEMINI] == _OK


# ---------------------------------------------------------------------------
# The printed report
# ---------------------------------------------------------------------------


def test_report_prints_one_line_per_changed_or_failed_host(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``ok`` prints one line, a failure one stderr line, ``noop`` nothing."""
    monkeypatch.setattr(
        refresh_mod,
        "refresh_mcp_registrations",
        lambda _home=None: {
            HOST_CLAUDE_CODE: _OK,
            HOST_CLAUDE_DESKTOP: _NOOP,
            HOST_CODEX: _CONFLICT,
            HOST_GEMINI: ActionResult.failed("internal_error", "ConfigWriteError"),
        },
    )

    report_mcp_registration_refresh()

    captured = capsys.readouterr()
    assert captured.out == "Updated the mureo MCP registration for Claude Code.\n"
    assert captured.err.count("\n") == 2
    assert "for Codex (config_conflict)" in captured.err
    assert "re-run the setup for Codex" in captured.err
    assert "for Gemini CLI (internal_error: ConfigWriteError)" in captured.err


def test_report_is_silent_when_nothing_is_stale(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_json(
        gemini_manifest_path(home),
        _json_config({**_entry(), "args": mcp_server_args()}),
    )

    report_mcp_registration_refresh(home)

    captured = capsys.readouterr()
    assert (captured.out, captured.err) == ("", "")
