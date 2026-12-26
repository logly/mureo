"""``refresh_provider_registrations``: rewrite pipx provider entries.

Earlier releases registered ``google-ads-official`` and
``ga4-official`` with ``command`` ``pipx``, which a host starts in the folder
it was opened in, where pipx runs and imports files it finds. Every host
mureo's provider install writes (Claude Code, Claude Desktop, Codex) gets the
same cases for both providers: a released form is rewritten with only
``command`` and ``args`` changed; the current form, an operator's own
command, no file or no entry is left byte for byte; a block that cannot be
edited safely is reported once for the host, and the other hosts are still
refreshed. A config that cannot be read at all is left to the ``mureo`` entry
refresh, which reports it. Claude Code with the ``claude`` CLI installed is
covered by ``tests/test_provider_registration_refresh_claude_cli.py``.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from mureo.cli import mcp_registration_refresh as refresh_mod
from mureo.cli.mcp_registration_refresh import (
    HOST_CLAUDE_CODE,
    HOST_CLAUDE_DESKTOP,
    HOST_CODEX,
    refresh_provider_registrations,
    report_mcp_registration_refresh,
    report_provider_registration_refresh,
)
from mureo.providers.catalog import get_provider
from mureo.web.action_result import ActionResult
from mureo.web.codex_mcp import install_codex_server_block, resolve_codex_config_path
from mureo.web.desktop_mcp import resolve_desktop_config_path
from tests._registration_refresh_support import (
    ADS,
    CLAUDE_CODE_HOST,
    CONFLICT,
    CURRENT,
    DESKTOP_HOST,
    ENV,
    GA4,
    NOOP,
    OK,
    PYTHON,
    RELEASED,
    claude_code_path,
    home_without_claude,
    provider_config,
    provider_entry,
    rewritten_provider,
    unchanged,
    write_codex,
    write_json,
)

pytestmark = pytest.mark.unit

_PROVIDERS = pytest.mark.parametrize("server_id", [GA4, ADS])
_JSON_HOSTS = [CLAUDE_CODE_HOST, DESKTOP_HOST]


@pytest.fixture
def home(monkeypatch: pytest.MonkeyPatch) -> Path:
    """The throwaway home of the root conftest, with no ``claude`` CLI."""
    return home_without_claude(monkeypatch)


# ---------------------------------------------------------------------------
# JSON hosts: Claude Code (no CLI), Claude Desktop
# ---------------------------------------------------------------------------


@_PROVIDERS
@pytest.mark.parametrize(("host", "locate"), _JSON_HOSTS)
def test_released_entry_gets_the_new_command_and_args_only(
    home: Path, host: str, locate: Any, server_id: str
) -> None:
    path = locate(home)
    write_json(path, provider_config(server_id, provider_entry(server_id)))

    results = refresh_provider_registrations(home)[host]

    assert results[server_id] == OK
    written = json.loads(path.read_text(encoding="utf-8"))
    assert written == provider_config(server_id, rewritten_provider(server_id))
    assert written["mcpServers"][server_id]["env"] == ENV


@pytest.mark.parametrize(("host", "locate"), _JSON_HOSTS)
def test_both_providers_on_one_host_are_rewritten(
    home: Path, host: str, locate: Any
) -> None:
    path = locate(home)
    config = provider_config(GA4, provider_entry(GA4))
    servers = {**config["mcpServers"], ADS: provider_entry(ADS)}
    write_json(path, {**config, "mcpServers": servers})

    assert refresh_provider_registrations(home)[host] == {ADS: OK, GA4: OK}

    written = json.loads(path.read_text(encoding="utf-8"))["mcpServers"]
    assert written[GA4] == rewritten_provider(GA4)
    assert written[ADS] == rewritten_provider(ADS)


def _untouched_configs(server_id: str) -> list[Any]:
    released = RELEASED[server_id]
    return [
        pytest.param(
            server_id,
            provider_config(server_id, rewritten_provider(server_id)),
            id=f"{server_id}-current",
        ),
        pytest.param(
            server_id,
            provider_config(
                server_id, provider_entry(server_id, command="/usr/local/bin/pipx")
            ),
            id=f"{server_id}-pipx-by-path",
        ),
        pytest.param(
            server_id,
            provider_config(
                server_id, provider_entry(server_id, args=[*released, "-v"])
            ),
            id=f"{server_id}-extra-arg",
        ),
        pytest.param(
            server_id,
            provider_config(server_id, {"command": "uvx", "args": [released[-1]]}),
            id=f"{server_id}-own-command",
        ),
        pytest.param(
            server_id,
            {"mcpServers": {"other": {"command": "node"}}},
            id=f"{server_id}-no-entry",
        ),
        pytest.param(server_id, {"theme": "dark"}, id=f"{server_id}-no-servers"),
    ]


@pytest.mark.parametrize(("host", "locate"), _JSON_HOSTS)
@pytest.mark.parametrize(
    ("server_id", "config"),
    [*_untouched_configs(GA4), *_untouched_configs(ADS)],
)
def test_nothing_to_rewrite_leaves_the_file_alone(
    home: Path, host: str, locate: Any, server_id: str, config: Any
) -> None:
    path = locate(home)
    before = write_json(path, config)
    mtime = os.stat(path).st_mtime_ns

    assert refresh_provider_registrations(home)[host][server_id] == NOOP
    assert unchanged(path, before, mtime)


@pytest.mark.parametrize(("host", "locate"), _JSON_HOSTS)
def test_no_file_is_a_noop(home: Path, host: str, locate: Any) -> None:
    assert refresh_provider_registrations(home)[host] == {ADS: NOOP, GA4: NOOP}
    assert not locate(home).exists()


_UNREADABLE = [
    pytest.param(HOST_CLAUDE_CODE, claude_code_path, b'{"mcpServers": ', id="code"),
    pytest.param(
        HOST_CLAUDE_DESKTOP, resolve_desktop_config_path, b"[1, 2]", id="desktop"
    ),
    pytest.param(HOST_CODEX, resolve_codex_config_path, b"x = '\xff'\n", id="codex"),
]


@pytest.mark.parametrize(("host", "locate", "content"), _UNREADABLE)
def test_unreadable_file_is_left_to_the_mureo_entry_refresh(
    home: Path,
    host: str,
    locate: Any,
    content: bytes,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The ``mureo`` entry refresh, run right before, already prints a line
    for that host; the provider refresh prints nothing more about it, and
    still refreshes the other hosts."""
    for _, other, _ in (p.values for p in _UNREADABLE):
        if other is not locate and other is not resolve_codex_config_path:
            write_json(other(home), provider_config(GA4, provider_entry(GA4)))
    if locate is not resolve_codex_config_path:
        write_codex(home, _GA4_UNTAGGED)
    path = locate(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)

    results = refresh_provider_registrations(home)

    assert results[host] == {ADS: NOOP, GA4: NOOP}
    assert path.read_bytes() == content
    assert [r[GA4] for h, r in results.items() if h != host] == [OK, OK]

    report_mcp_registration_refresh(home)
    mureo_lines = capsys.readouterr().err.splitlines()
    report_provider_registration_refresh(home)
    captured = capsys.readouterr()

    assert any(f"for {host} (internal_error" in line for line in mureo_lines)
    assert (captured.out, captured.err) == ("", "")


# ---------------------------------------------------------------------------
# Codex: only the command and args lines change
# ---------------------------------------------------------------------------

_CODEX_PREFIX = '# my settings\nmodel = "gpt-5"\n\n'
_CODEX_SUFFIX = '\n[mcp_servers.other]\ncommand = "node"\nargs = ["x"]\n'


def _toml_str(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _args_line(args: list[str]) -> str:
    return "args = [" + ", ".join(_toml_str(a) for a in args) + "]"


def _codex_tagged(home: Path, server_id: str) -> str:
    """The block as mureo's provider install renders it, with its env."""
    config = write_codex(home, _CODEX_PREFIX)
    block = {"command": "pipx", "args": RELEASED[server_id], "env": ENV}
    install_codex_server_block(config, server_id, block)
    return config.read_text(encoding="utf-8") + _CODEX_SUFFIX


def _codex_untagged(server_id: str, command: str, args: list[str]) -> str:
    """The block after Codex re-serialised it: no markers, literal strings."""
    return (
        'model = "gpt-5"\n'
        "\n"
        f"[mcp_servers.{server_id}]  # analytics\n"
        f"command = {_toml_str(command)}\n"
        f"  {_args_line(args)}\n"
        "startup_timeout_sec = 30\n"
        "\n"
        f"[mcp_servers.{server_id}.env]\n"
        f"GOOGLE_APPLICATION_CREDENTIALS = '{ENV['GOOGLE_APPLICATION_CREDENTIALS']}'\n"
        'GOOGLE_PROJECT_ID = "proj-1"  # keep\n'
    )


_GA4_UNTAGGED = _codex_untagged(GA4, "pipx", RELEASED[GA4])


@_PROVIDERS
@pytest.mark.parametrize("tagged", [True, False], ids=["tagged", "untagged"])
@pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=["lf", "crlf"])
def test_codex_rewrites_only_the_command_and_args_lines(
    home: Path, tagged: bool, newline: str, server_id: str
) -> None:
    released = RELEASED[server_id]
    text = (
        _codex_tagged(home, server_id)
        if tagged
        else _codex_untagged(server_id, "pipx", released)
    ).replace("\n", newline)
    config = write_codex(home, text)
    current = CURRENT[server_id]
    expected = text.replace('command = "pipx"', f"command = {_toml_str(PYTHON)}")
    expected = expected.replace(_args_line(released), _args_line(current["args"]))
    assert expected.count(f"command = {_toml_str(PYTHON)}") == 1
    assert expected.count(_args_line(current["args"])) == 1

    assert refresh_provider_registrations(home)[HOST_CODEX][server_id] == OK

    assert config.read_bytes() == expected.encode("utf-8")


def _codex_untouched(server_id: str) -> list[Any]:
    released = RELEASED[server_id]
    current = CURRENT[server_id]
    return [
        pytest.param(
            server_id,
            _codex_untagged(server_id, current["command"], current["args"]),
            id=f"{server_id}-current",
        ),
        pytest.param(
            server_id,
            _codex_untagged(server_id, "pipx", [*released, "-v"]),
            id=f"{server_id}-extra-arg",
        ),
        pytest.param(
            server_id,
            _codex_untagged(server_id, "/opt/pipx", released),
            id=f"{server_id}-pipx-path",
        ),
        pytest.param(
            server_id,
            '[mcp_servers.other]\ncommand = "node"\n',
            id=f"{server_id}-no-entry",
        ),
        pytest.param(
            server_id,
            f'[mcp_servers.mureo]\ncommand = "pipx"\n{_args_line(released)}\n',
            id=f"{server_id}-same-launch-under-another-id",
        ),
    ]


@pytest.mark.parametrize(
    ("server_id", "text"),
    [*_codex_untouched(GA4), *_codex_untouched(ADS)],
)
def test_codex_nothing_to_rewrite_leaves_the_file_alone(
    home: Path, server_id: str, text: str
) -> None:
    config = write_codex(home, text)
    before = config.read_bytes()
    mtime = os.stat(config).st_mtime_ns

    assert refresh_provider_registrations(home)[HOST_CODEX][server_id] == NOOP
    assert unchanged(config, before, mtime)


def test_codex_no_file_is_a_noop(home: Path) -> None:
    assert refresh_provider_registrations(home)[HOST_CODEX] == {
        ADS: NOOP,
        GA4: NOOP,
    }


_GA4_ARGS_LINE = _args_line(RELEASED[GA4])
_GA4_INLINE_ARGS = ", ".join(_toml_str(a) for a in RELEASED[GA4])


def test_codex_pipx_block_that_cannot_be_edited_safely_is_reported(
    home: Path,
) -> None:
    """The block starts ``pipx`` but its ``args`` line carries a comment,
    which a one-line edit would drop."""
    text = _GA4_UNTAGGED.replace(_GA4_ARGS_LINE, _GA4_ARGS_LINE + "  # n")
    config = write_codex(home, text)

    assert refresh_provider_registrations(home)[HOST_CODEX][GA4] == CONFLICT
    assert config.read_text(encoding="utf-8") == text


@pytest.mark.parametrize(
    "text",
    [
        pytest.param(
            _codex_untagged(GA4, "uvx", RELEASED[GA4]).replace(
                _GA4_ARGS_LINE, _GA4_ARGS_LINE + "  # n"
            ),
            id="own-command-unsafe-args",
        ),
        pytest.param(
            _GA4_UNTAGGED.replace(
                "[mcp_servers.ga4-official]", '[mcp_servers."ga4-official"]'
            ),
            id="quoted-header",
        ),
        pytest.param(
            "[mcp_servers]\n"
            f'ga4-official = {{ command = "pipx", args = [{_GA4_INLINE_ARGS}] }}\n',
            id="inline-table",
        ),
        pytest.param(
            "[mcp_servers]\n"
            'ga4-official.command = "pipx"\n'
            f"ga4-official.args = [{_GA4_INLINE_ARGS}]\n",
            id="dotted-key",
        ),
        pytest.param(
            _GA4_UNTAGGED.replace('command = "pipx"', 'command = "pipx"  # launcher'),
            id="commented-command",
        ),
        pytest.param(
            "".join(f"# {line}\n" for line in _GA4_UNTAGGED.splitlines()),
            id="commented-out",
        ),
        pytest.param(
            _GA4_UNTAGGED.replace(_toml_str(PYTHON), '"/opt/py\\bthon"'),
            id="interpreter-with-a-control-escape",
        ),
    ],
)
def test_codex_other_spellings_are_left_without_a_message(
    home: Path, text: str
) -> None:
    config = write_codex(home, text)
    before = config.read_bytes()
    mtime = os.stat(config).st_mtime_ns

    assert refresh_provider_registrations(home)[HOST_CODEX][GA4] == NOOP
    assert unchanged(config, before, mtime)


# ---------------------------------------------------------------------------
# Hosts are independent; the mureo entry is not this refresh's
# ---------------------------------------------------------------------------


def test_one_host_raising_does_not_stop_the_others(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _boom(*_args: object, **_kwargs: object) -> ActionResult:
        raise PermissionError("denied")

    monkeypatch.setattr(refresh_mod, "_refresh_provider_claude_code", _boom)
    write_json(
        resolve_desktop_config_path(home), provider_config(GA4, provider_entry(GA4))
    )
    write_codex(home, _GA4_UNTAGGED)

    results = refresh_provider_registrations(home)

    denied = ActionResult.failed("internal_error", "PermissionError")
    assert results[HOST_CLAUDE_CODE] == {ADS: denied, GA4: denied}
    assert results[HOST_CLAUDE_DESKTOP][GA4] == OK
    assert results[HOST_CODEX][GA4] == OK


def test_the_mureo_entry_is_left_to_the_mureo_refresh(home: Path) -> None:
    path = resolve_desktop_config_path(home)
    write_json(path, provider_config(GA4, provider_entry(GA4)))

    refresh_provider_registrations(home)

    mureo = json.loads(path.read_text(encoding="utf-8"))["mcpServers"]["mureo"]
    assert mureo == {"command": "/py", "args": ["-m", "mureo.mcp"]}


def test_home_defaults_to_the_current_user(home: Path) -> None:
    write_json(
        resolve_desktop_config_path(home), provider_config(GA4, provider_entry(GA4))
    )

    assert refresh_provider_registrations()[HOST_CLAUDE_DESKTOP][GA4] == OK


def test_a_new_install_writes_what_the_refresh_writes() -> None:
    """For the interpreter running mureo, the rewrite ends in the catalog's
    entry, so a refreshed and a newly installed registration are the same."""
    for server_id, released in RELEASED.items():
        args = [sys.executable if a == PYTHON else a for a in released]
        rewritten = refresh_mod._rewritten_provider(
            server_id, {"command": "pipx", "args": args}
        )
        catalog = json.loads(
            json.dumps(dict(get_provider(server_id).mcp_server_config))
        )
        assert rewritten == catalog


# ---------------------------------------------------------------------------
# The printed report
# ---------------------------------------------------------------------------


def test_report_prints_one_line_per_host_and_reason(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Updated ids share one line per host; failures share one stderr line
    per host and reason. The remedy is the same for every host: it never
    asks the operator to remove an entry, holds whether or not the entry is
    still there, and names the entry to write rather than an install path
    that refuses the same file."""
    denied = ActionResult.failed("internal_error", "PermissionError")
    monkeypatch.setattr(
        refresh_mod,
        "refresh_provider_registrations",
        lambda _home=None: {
            HOST_CLAUDE_CODE: {ADS: OK, GA4: OK},
            HOST_CLAUDE_DESKTOP: {ADS: denied, GA4: denied},
            HOST_CODEX: {ADS: NOOP, GA4: CONFLICT},
        },
    )

    report_provider_registration_refresh()

    captured = capsys.readouterr()
    assert captured.out == (
        "Updated the google-ads-official, ga4-official MCP registrations "
        "for Claude Code.\n"
    )
    assert captured.err.splitlines() == [
        "Could not update the google-ads-official, ga4-official MCP "
        "registrations for Claude Desktop (internal_error: PermissionError); "
        "if they are still there, they start pipx in the folder Claude "
        "Desktop is opened in. Set their `command` and `args` to the ones "
        "`mureo providers add google-ads-official --dry-run` and "
        "`mureo providers add ga4-official --dry-run` print, or add the "
        "providers again.",
        "Could not update the ga4-official MCP registration for Codex "
        "(config_conflict); if it is still there, it starts pipx in the "
        "folder Codex is opened in. Set its `command` and `args` to the ones "
        "`mureo providers add ga4-official --dry-run` prints, or add the "
        "provider again.",
    ]


def test_report_holds_for_an_entry_left_absent_on_claude_code(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``register_failed`` means the file does not hold the new entry; the
    CLI may have removed the old one, so the line does not claim it is there."""
    failed = ActionResult.failed("register_failed", "PermissionError")
    monkeypatch.setattr(
        refresh_mod,
        "refresh_provider_registrations",
        lambda _home=None: {HOST_CLAUDE_CODE: {ADS: failed, GA4: failed}},
    )

    report_provider_registration_refresh()

    assert capsys.readouterr().err == (
        "Could not update the google-ads-official, ga4-official MCP "
        "registrations for Claude Code (register_failed: PermissionError); "
        "if they are still there, they start pipx in the folder Claude Code "
        "is opened in. Set their `command` and `args` to the ones "
        "`mureo providers add google-ads-official --dry-run` and "
        "`mureo providers add ga4-official --dry-run` print, or add the "
        "providers again.\n"
    )


def test_report_is_silent_when_nothing_is_stale(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_json(
        resolve_desktop_config_path(home),
        provider_config(GA4, rewritten_provider(GA4)),
    )

    report_provider_registration_refresh(home)

    captured = capsys.readouterr()
    assert (captured.out, captured.err) == ("", "")
