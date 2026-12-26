"""``refresh_provider_registrations`` on Claude Code with the ``claude`` CLI.

The rewrite goes through the provider install's writer, which runs
``claude mcp remove`` and then ``claude mcp add-json``. Whatever the CLI
does (fails either call, hangs, exits 0 without writing, does nothing), the
result is decided by the file afterwards: when it does not hold the new
entry, the entry is written to the file directly, and ``register_failed`` is
reported only when that write fails too. No credential value or path from
the entry's ``env`` reaches the log.
"""

from __future__ import annotations

import json
import logging
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from mureo.cli import mcp_registration_refresh as refresh_mod
from mureo.cli.mcp_registration_refresh import (
    HOST_CLAUDE_CODE,
    HOST_CLAUDE_DESKTOP,
    refresh_provider_registrations,
)
from mureo.web.action_result import ActionResult
from mureo.web.desktop_mcp import resolve_desktop_config_path
from tests._registration_refresh_support import (
    ADS,
    ENV,
    GA4,
    OK,
    claude_code_path,
    fake_claude,
    home_without_claude,
    provider_config,
    provider_entry,
    rewritten_provider,
    write_json,
)

pytestmark = pytest.mark.unit

#: What a fake ``claude mcp <subcommand>`` does.
_DONE = "done"  # what the real CLI does: remove the entry / write the payload
_FAILS = "fails"  # exits 1, echoing a credential path on stderr
_HANGS = "hangs"  # runs out of time (a ``remove`` has removed the entry first)
_IDLE = "idle"  # exits 0 and changes nothing
_INTERRUPTED = "interrupted"  # the operator presses Ctrl-C


@pytest.fixture
def home(monkeypatch: pytest.MonkeyPatch) -> Path:
    """The throwaway home of the root conftest; each test adds its CLI."""
    return home_without_claude(monkeypatch)


def _servers(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))["mcpServers"]


def _apply(path: Path, argv: list[str]) -> None:
    """Edit ``path`` as ``claude mcp remove`` / ``add-json`` would."""
    config = json.loads(path.read_text(encoding="utf-8"))
    servers = dict(config["mcpServers"])
    if argv[2] == "remove":
        servers.pop(argv[3], None)
    else:
        servers[argv[3]] = json.loads(argv[4])
    path.write_text(json.dumps({**config, "mcpServers": servers}), "utf-8")


def _claude(
    monkeypatch: pytest.MonkeyPatch, path: Path, remove: str, add: str
) -> list[tuple[str, float | None]]:
    """A fake ``claude``; returns ``(subcommand, timeout)`` of every call."""
    calls: list[tuple[str, float | None]] = []
    behaviour = {"remove": remove, "add-json": add}

    def fake_run(argv: list[str], **kwargs: Any) -> SimpleNamespace:
        how = behaviour[argv[2]]
        calls.append((argv[2], kwargs.get("timeout")))
        if how == _DONE or (how == _HANGS and argv[2] == "remove"):
            _apply(path, argv)
        if how == _HANGS:
            raise subprocess.TimeoutExpired(argv, kwargs.get("timeout") or 0)
        if how == _INTERRUPTED:
            raise KeyboardInterrupt
        failed = how == _FAILS
        stderr = f"invalid: {ENV['GOOGLE_APPLICATION_CREDENTIALS']}" if failed else ""
        return SimpleNamespace(returncode=int(failed), stdout="", stderr=stderr)

    monkeypatch.setattr("mureo.auth_setup.shutil.which", lambda _n: "/usr/bin/claude")
    monkeypatch.setattr("mureo.auth_setup.subprocess.run", fake_run)
    return calls


def _no_secret_logged(caplog: pytest.LogCaptureFixture, env: dict) -> None:
    for value in env.values():
        assert str(value) not in caplog.text
    for record in caplog.records:
        assert record.exc_info is None or not isinstance(
            record.exc_info[1], subprocess.TimeoutExpired
        )


def test_the_cli_writes_the_entry_with_a_timeout(
    home: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    path = claude_code_path(home)
    write_json(path, provider_config(GA4, provider_entry(GA4)))
    calls = _claude(monkeypatch, path, remove=_DONE, add=_DONE)

    with caplog.at_level(logging.DEBUG):
        assert refresh_provider_registrations(home)[HOST_CLAUDE_CODE][GA4] == OK

    timeout = refresh_mod._CLAUDE_CLI_TIMEOUT_S
    assert calls == [("remove", timeout), ("add-json", timeout)]
    assert _servers(path)[GA4] == rewritten_provider(GA4)
    assert "directly" not in caplog.text


def test_a_type_the_cli_adds_is_not_a_difference(
    home: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """An entry written without ``type`` comes back with ``"type": "stdio"``
    from the CLI, which is the entry the writer wants."""
    path = claude_code_path(home)
    released = {k: v for k, v in provider_entry(GA4).items() if k != "type"}
    write_json(path, provider_config(GA4, released))
    _claude(monkeypatch, path, remove=_DONE, add=_DONE)

    with caplog.at_level(logging.DEBUG):
        assert refresh_provider_registrations(home)[HOST_CLAUDE_CODE][GA4] == OK

    assert _servers(path)[GA4] == rewritten_provider(GA4)
    assert "directly" not in caplog.text


_CLI_FAILED = "the claude CLI failed ({})"
_CLI_RETURNED = "the claude CLI returned without writing it"

_ENDS_WRITTEN = [
    pytest.param(_FAILS, _DONE, ["remove", "add-json"], None, id="remove-fails"),
    pytest.param(
        _DONE,
        _FAILS,
        ["remove", "add-json"],
        _CLI_FAILED.format("ConfigWriteError"),
        id="add-fails",
    ),
    pytest.param(
        _DONE,
        _HANGS,
        ["remove", "add-json"],
        _CLI_FAILED.format("TimeoutExpired"),
        id="add-hangs",
    ),
    pytest.param(
        _HANGS,
        _DONE,
        ["remove"],
        _CLI_FAILED.format("TimeoutExpired"),
        id="remove-hangs",
    ),
    pytest.param(
        _DONE, _IDLE, ["remove", "add-json"], _CLI_RETURNED, id="add-writes-nothing"
    ),
    pytest.param(
        _IDLE, _IDLE, ["remove", "add-json"], _CLI_RETURNED, id="cli-does-nothing"
    ),
]


@pytest.mark.parametrize(("remove", "add", "called", "logged"), _ENDS_WRITTEN)
def test_the_file_holds_the_entry_whatever_the_cli_does(
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    remove: str,
    add: str,
    called: list[str],
    logged: str | None,
) -> None:
    path = claude_code_path(home)
    write_json(path, provider_config(GA4, provider_entry(GA4)))
    calls = _claude(monkeypatch, path, remove=remove, add=add)

    with caplog.at_level(logging.DEBUG):
        result = refresh_provider_registrations(home)[HOST_CLAUDE_CODE][GA4]

    assert result == OK
    assert _servers(path)[GA4] == rewritten_provider(GA4)
    assert [sub for sub, _ in calls[: len(called)]] == called
    if logged is None:
        assert "directly" not in caplog.text
    else:
        assert logged in caplog.text
    _no_secret_logged(caplog, ENV)


def test_a_non_string_env_value_with_a_failing_add(
    home: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Redacting the CLI's stderr cannot handle a number; the entry is still
    written and the value stays out of the log."""
    env = {**ENV, "GOOGLE_PROJECT_ID": 31415926}
    path = claude_code_path(home)
    write_json(path, provider_config(GA4, provider_entry(GA4, env=env)))
    _claude(monkeypatch, path, remove=_DONE, add=_FAILS)

    with caplog.at_level(logging.DEBUG):
        result = refresh_provider_registrations(home)[HOST_CLAUDE_CODE][GA4]

    assert result == OK
    assert _servers(path)[GA4] == {**rewritten_provider(GA4), "env": env}
    _no_secret_logged(caplog, env)


def test_register_failed_only_when_the_file_write_fails_too(
    home: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    path = claude_code_path(home)
    write_json(path, provider_config(GA4, provider_entry(GA4)))
    _claude(monkeypatch, path, remove=_DONE, add=_FAILS)

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise PermissionError("read-only")

    monkeypatch.setattr(refresh_mod.config_writer, "atomic_write_json", refuse)

    with caplog.at_level(logging.DEBUG):
        result = refresh_provider_registrations(home)[HOST_CLAUDE_CODE][GA4]

    assert result == ActionResult.failed("register_failed", "PermissionError")
    assert GA4 not in _servers(path)
    assert _CLI_FAILED.format("ConfigWriteError") in caplog.text
    assert "the direct write failed (PermissionError)" in caplog.text
    _no_secret_logged(caplog, ENV)


def test_without_the_cli_the_log_names_the_direct_write(
    home: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """With no ``claude`` installed the file is the only path tried, and a
    failure there is not reported as the CLI's."""
    path = claude_code_path(home)
    write_json(path, provider_config(GA4, provider_entry(GA4)))

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise PermissionError("read-only")

    monkeypatch.setattr(refresh_mod.config_writer, "atomic_write_json", refuse)

    with caplog.at_level(logging.DEBUG):
        result = refresh_provider_registrations(home)[HOST_CLAUDE_CODE][GA4]

    assert result == ActionResult.failed("register_failed", "PermissionError")
    assert "the claude CLI was not run (not installed)" in caplog.text
    assert "the direct write failed (PermissionError)" in caplog.text
    assert "the claude CLI failed" not in caplog.text


def test_an_interrupt_puts_the_entry_back_and_propagates(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = claude_code_path(home)
    write_json(path, provider_config(GA4, provider_entry(GA4)))
    _claude(monkeypatch, path, remove=_DONE, add=_INTERRUPTED)

    with pytest.raises(KeyboardInterrupt):
        refresh_provider_registrations(home)

    assert _servers(path)[GA4] == rewritten_provider(GA4)


def test_after_a_timeout_the_run_writes_the_file_directly(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One CLI that does not answer costs one timeout per run, not one per
    call: the next provider skips the CLI."""
    path = claude_code_path(home)
    config = provider_config(GA4, provider_entry(GA4))
    write_json(
        path,
        {**config, "mcpServers": {**config["mcpServers"], ADS: provider_entry(ADS)}},
    )
    calls = _claude(monkeypatch, path, remove=_HANGS, add=_DONE)

    results = refresh_provider_registrations(home)[HOST_CLAUDE_CODE]

    assert results == {ADS: OK, GA4: OK}
    assert calls == [("remove", refresh_mod._CLAUDE_CLI_TIMEOUT_S)]
    assert _servers(path)[GA4] == rewritten_provider(GA4)
    assert _servers(path)[ADS] == rewritten_provider(ADS)


def test_the_cli_is_not_run_without_a_released_entry(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_json(claude_code_path(home), provider_config(GA4, rewritten_provider(GA4)))
    calls = fake_claude(monkeypatch)

    refresh_provider_registrations(home)

    assert calls == []


#: A real ``claude`` for the hang tests: it logs each subcommand, removes the
#: entry on ``remove`` as the real one does, and never answers ``hang``.
_HANGING_CLAUDE = """
import json, sys, time
path, hang, log = sys.argv[1:4]
sub, server_id = sys.argv[5], sys.argv[6]
with open(log, "a", encoding="utf-8") as calls:
    calls.write(sub + "\\n")
if sub == "remove":
    config = json.load(open(path, encoding="utf-8"))
    config["mcpServers"].pop(server_id, None)
    json.dump(config, open(path, "w", encoding="utf-8"))
if sub == hang:
    time.sleep(60)
"""


def _hanging_claude(directory: Path, path: Path, hang: str) -> tuple[Path, Path]:
    """The executable and its call log. A ``/bin/sh`` wrapper starts this
    interpreter by a quoted path, which may hold spaces."""
    fake = directory / "fake_claude.py"
    fake.write_text(_HANGING_CLAUDE, encoding="utf-8")
    log = directory / "calls.log"
    fixed = " ".join(shlex.quote(str(p)) for p in (sys.executable, fake, path))
    claude = directory / "claude"
    claude.write_text(
        f'#!/bin/sh\nexec {fixed} {shlex.quote(hang)} {shlex.quote(str(log))} "$@"\n',
        encoding="utf-8",
    )
    claude.chmod(0o755)
    return claude, log


@pytest.mark.skipif(os.name == "nt", reason="the hanging fake is a shell script")
@pytest.mark.parametrize("hang", ["add-json", "remove"])
def test_a_real_hanging_cli_costs_one_timeout_for_both_providers(
    home: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, hang: str
) -> None:
    """``mureo configure`` runs this on every start; a ``claude`` that never
    answers is cut off once, both entries are written, the other hosts are
    still refreshed, and only the call that hung was waited for."""
    path = claude_code_path(home)
    config = provider_config(GA4, provider_entry(GA4))
    write_json(
        path,
        {**config, "mcpServers": {**config["mcpServers"], ADS: provider_entry(ADS)}},
    )
    write_json(
        resolve_desktop_config_path(home), provider_config(GA4, provider_entry(GA4))
    )
    folder = tmp_path / "a folder with spaces"
    folder.mkdir()
    claude, log = _hanging_claude(folder, path, hang)
    monkeypatch.setattr("mureo.auth_setup.shutil.which", lambda _n: str(claude))
    timeout = 3.0
    monkeypatch.setattr(refresh_mod, "_CLAUDE_CLI_TIMEOUT_S", timeout)

    started = time.monotonic()
    results = refresh_provider_registrations(home)
    elapsed = time.monotonic() - started

    assert results[HOST_CLAUDE_CODE] == {ADS: OK, GA4: OK}
    assert results[HOST_CLAUDE_DESKTOP][GA4] == OK
    servers = _servers(path)
    assert (servers[ADS], servers[GA4]) == (
        rewritten_provider(ADS),
        rewritten_provider(GA4),
    )
    expected = ["remove"] if hang == "remove" else ["remove", "add-json"]
    assert log.read_text(encoding="utf-8").split() == expected
    assert elapsed < 2 * timeout + 10
