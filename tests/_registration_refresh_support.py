"""Files and fakes shared by the registration-refresh tests.

``tests/test_mcp_registration_refresh.py`` (the ``mureo`` entry),
``tests/test_provider_registration_refresh.py`` and
``tests/test_provider_registration_refresh_claude_cli.py`` (provider entries)
write the same host files and fake the same ``claude`` CLI, so the helpers
live here rather than in any of them.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from mureo.cli.mcp_registration_refresh import HOST_CLAUDE_CODE, HOST_CLAUDE_DESKTOP
from mureo.providers.pipx_launch import pipx_run_entry
from mureo.web.action_result import ActionResult
from mureo.web.codex_mcp import resolve_codex_config_path
from mureo.web.desktop_mcp import resolve_desktop_config_path

NOOP = ActionResult(status="noop")
OK = ActionResult(status="ok")
CONFLICT = ActionResult.failed("config_conflict")


def home_without_claude(monkeypatch: pytest.MonkeyPatch) -> Path:
    """The throwaway home of the root conftest, with no ``claude`` CLI.

    A function rather than a fixture: a fixture imported into a test module
    is shadowed by every test argument of the same name.
    """
    monkeypatch.setattr("mureo.auth_setup.shutil.which", lambda _name: None)
    return Path.home()


def claude_code_path(home: Path) -> Path:
    """Claude Code's user-scope config, which both refreshes read."""
    return home / ".claude.json"


#: ``(host, locate)`` params for the JSON hosts both refreshes cover; the
#: ``mureo`` refresh adds the Gemini CLI manifest.
CLAUDE_CODE_HOST = pytest.param(HOST_CLAUDE_CODE, claude_code_path, id="claude-code")
DESKTOP_HOST = pytest.param(
    HOST_CLAUDE_DESKTOP, resolve_desktop_config_path, id="desktop"
)


def write_json(path: Path, data: Any) -> bytes:
    """Write ``data`` as indented JSON and return the bytes on disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=4), encoding="utf-8")
    return path.read_bytes()


def json_config(entry: dict, server_id: str = "mureo") -> dict:
    """A host config holding ``entry`` under ``server_id`` beside other keys."""
    return {
        "theme": "dark",
        "mcpServers": {"other": {"command": "node", "args": ["x"]}, server_id: entry},
    }


def unchanged(path: Path, before: bytes, mtime: int) -> bool:
    """True when ``path`` holds ``before`` and was not written again."""
    return path.read_bytes() == before and os.stat(path).st_mtime_ns == mtime


def write_codex(home: Path, text: str) -> Path:
    """Write ``text`` as the Codex config of ``home``, byte for byte."""
    config = resolve_codex_config_path(home)
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_bytes(text.encode("utf-8"))
    return config


def fake_claude(
    monkeypatch: pytest.MonkeyPatch, returncode: int = 0
) -> list[list[str]]:
    """Put a fake ``claude`` CLI on PATH; returns the argv of every call.

    ``shutil.which`` and ``subprocess.run`` are patched on the modules
    themselves, so every writer that runs the CLI (the ``mureo`` entry's and
    the provider entries') sees the fake.
    """
    calls: list[list[str]] = []

    def fake_run(argv: list[str], **_: object) -> SimpleNamespace:
        calls.append(argv)
        return SimpleNamespace(returncode=returncode, stdout="", stderr="boom")

    monkeypatch.setattr("mureo.auth_setup.shutil.which", lambda _n: "/usr/bin/claude")
    monkeypatch.setattr("mureo.auth_setup.subprocess.run", fake_run)
    return calls


# ---------------------------------------------------------------------------
# Provider entries
# ---------------------------------------------------------------------------

GA4 = "ga4-official"
ADS = "google-ads-official"
ADS_SPEC = "git+https://github.com/googleads/google-ads-mcp.git"
PYTHON = "/opt/older/bin/python3.11"
#: The ``args`` earlier releases registered, under ``pipx``.
RELEASED = {
    GA4: ["run", "--python", PYTHON, "analytics-mcp"],
    ADS: ["run", "--python", PYTHON, "--spec", ADS_SPEC, "google-ads-mcp"],
}
CURRENT = {
    GA4: pipx_run_entry(PYTHON, "analytics-mcp", "analytics-mcp"),
    ADS: pipx_run_entry(PYTHON, ADS_SPEC, "google-ads-mcp"),
}
#: A credential file path and a project id, as the provider install writes.
ENV = {
    "GOOGLE_APPLICATION_CREDENTIALS": "/home/op/keys/ga4 service \u5409.json",
    "GOOGLE_PROJECT_ID": "proj-1",
}


def provider_entry(server_id: str, **launch: Any) -> dict:
    """The entry as the install wrote it, ``launch`` replacing command/args."""
    return {
        "type": "stdio",
        "command": "pipx",
        "args": list(RELEASED[server_id]),
        "env": dict(ENV),
        "operatorKey": {"kept": True},
        **launch,
    }


def rewritten_provider(server_id: str) -> dict:
    """:func:`provider_entry` after the refresh."""
    return provider_entry(server_id, **CURRENT[server_id])


def provider_config(server_id: str, entry: dict) -> dict:
    """A host config with ``entry`` and a ``mureo`` entry beside it."""
    config = json_config(entry, server_id)
    mureo = {"command": "/py", "args": ["-m", "mureo.mcp"]}
    return {**config, "mcpServers": {**config["mcpServers"], "mureo": mureo}}
