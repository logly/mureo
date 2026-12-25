"""Rewrite the mureo MCP registrations an earlier release wrote.

Registrations written before :mod:`mureo.launch_args` start the server as
``<python> -m mureo.mcp``. The host runs that in the folder it was opened
in, which ``-m`` puts first on ``sys.path``, so the server would import a
``mureo`` package or a module named like one of its imports from that
folder. An upgrade re-runs no setup, and the Claude Desktop and Codex
setups leave an existing entry as it is, so without this an install
keeps the old arguments; ``mureo upgrade`` calls
:func:`refresh_mcp_registrations` from the interpreter it starts after pip
has installed the new release, and ``mureo configure`` calls it on every
start, which covers an install upgraded any other way (the configure UI's
own upgrade, ``pip install -U``).

The rule is the same for every host:

- only the server entry named ``mureo``;
- only when its ``args`` are ones mureo wrote that this interpreter must
  not keep (:func:`mureo.launch_args.is_stale_mcp_server_args`: the
  ``-m mureo.mcp`` pair, or the form of another Python version) and its
  ``command`` is this interpreter. Under another interpreter the right
  arguments depend on that interpreter's version, which is unknown here, so
  such an entry is reported and left alone;
- only ``args`` changes: ``command``, ``type``, ``env`` and every key or
  line the operator added stay as they are.

Each host is refreshed on its own, and a fault in one never stops the
others. Project-scope ``.mcp.json`` files are not searched for: nothing
records where they are.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import typer

from mureo import auth_setup
from mureo.cli import setup_gemini
from mureo.core.atomic_json import atomic_write_json, load_existing_json
from mureo.launch_args import is_stale_mcp_server_args, mcp_server_args
from mureo.web.action_result import ERROR_STATUS, ActionResult
from mureo.web.codex_mcp import (
    CodexConfigConflictError,
    read_mureo_launch_codex,
    resolve_codex_config_path,
    set_mureo_args_codex,
)
from mureo.web.desktop_mcp import (
    install_desktop_server_block,
    resolve_desktop_config_path,
)

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)

#: The server id every host registers mureo under.
_SERVER_ID: Final = "mureo"

HOST_CLAUDE_CODE: Final = "Claude Code"
HOST_CLAUDE_DESKTOP: Final = "Claude Desktop"
HOST_CODEX: Final = "Codex"
HOST_GEMINI: Final = "Gemini CLI"

#: Nothing to rewrite: no file, no ``mureo`` entry, or args that stay.
_NOOP: Final = ActionResult(status="noop")
_UPDATED: Final = ActionResult(status="ok")


def _rewritten(entry: object) -> dict[str, Any] | ActionResult:
    """``entry`` with the new ``args``, or the host's result when it stays."""
    if not isinstance(entry, dict) or not is_stale_mcp_server_args(entry.get("args")):
        return _NOOP
    command = entry.get("command")
    if not isinstance(command, str) or Path(command) != Path(sys.executable):
        return ActionResult.failed("other_interpreter")
    return {**entry, "args": mcp_server_args()}


def _servers_entry(config: object) -> object:
    """``config["mcpServers"]["mureo"]``, or ``None`` when either is missing."""
    servers = config.get("mcpServers") if isinstance(config, dict) else None
    return servers.get(_SERVER_ID) if isinstance(servers, dict) else None


def _refresh_claude_code() -> ActionResult:
    """User scope: the root ``mcpServers.mureo`` of ``~/.claude.json``.

    Read from and written to the file of the setup's own writer, so the
    ``claude`` CLI does the write when it is installed (a running Claude
    Code may be rewriting the file).
    """
    config_path = auth_setup.claude_user_config_path()
    entry = _rewritten(_servers_entry(load_existing_json(config_path)))
    if isinstance(entry, ActionResult):
        return entry
    try:
        auth_setup.register_user_scope_mcp(entry)
    except RuntimeError:
        logger.info("Claude Code MCP registration refresh failed", exc_info=True)
        return ActionResult.failed("register_failed")
    return _UPDATED


def _refresh_claude_desktop(home: Path) -> ActionResult:
    config_path = resolve_desktop_config_path(home)
    entry = _rewritten(_servers_entry(load_existing_json(config_path)))
    if isinstance(entry, ActionResult):
        return entry
    install_desktop_server_block(config_path, _SERVER_ID, entry)
    return _UPDATED


def _refresh_codex(home: Path) -> ActionResult:
    """``[mcp_servers.mureo]`` in ``~/.codex/config.toml``: one line changes."""
    config_path = resolve_codex_config_path(home)
    try:
        entry = _rewritten(read_mureo_launch_codex(config_path))
        if isinstance(entry, ActionResult):
            return entry
        set_mureo_args_codex(config_path, entry["args"])
    except CodexConfigConflictError:
        logger.info("Codex MCP registration refresh refused", exc_info=True)
        return ActionResult.failed("config_conflict")
    return _UPDATED


def _refresh_gemini(home: Path) -> ActionResult:
    """The extension manifest; only ``mcpServers.mureo.args`` changes.

    ``install_gemini_extension`` is not reused: it replaces the whole
    ``mureo`` entry (dropping keys such as ``env``) and rewrites the managed
    top-level fields.
    """
    manifest = setup_gemini.gemini_manifest_path(home)
    config = load_existing_json(manifest)
    entry = _rewritten(_servers_entry(config))
    if isinstance(entry, ActionResult):
        return entry
    servers = {**config["mcpServers"], _SERVER_ID: entry}
    atomic_write_json({**config, "mcpServers": servers}, manifest)
    return _UPDATED


def _refresh_host(host: str, refresh: Callable[[], ActionResult]) -> ActionResult:
    try:
        return refresh()
    except Exception as exc:  # noqa: BLE001 — one host's fault must not stop the others
        logger.info("%s MCP registration refresh failed", host, exc_info=True)
        return ActionResult.failed("internal_error", type(exc).__name__)


def refresh_mcp_registrations(home: Path | None = None) -> dict[str, ActionResult]:
    """Rewrite each host's legacy mureo MCP registration; never raises.

    Keyed by host label. ``ok``: the entry was rewritten. ``noop``: nothing
    to rewrite. An error result (``ActionResult.failed``): a stale entry
    was found but not rewritten — ``other_interpreter`` (its command is not
    this interpreter), ``config_conflict`` (the Codex block cannot be edited
    safely), ``internal_error`` (anything else, e.g. a file that does not
    parse), all three with the file as it was, and ``register_failed`` (the
    ``claude`` CLI refused to add the entry, after it removed the old one).

    ``home`` (default ``Path.home()``) locates the Claude Desktop, Codex
    and Gemini CLI files. The Claude Code entry is always the current
    user's ``~/.claude.json``: the ``claude`` CLI that writes it knows no
    other.
    """
    resolved = Path.home() if home is None else home
    hosts: tuple[tuple[str, Callable[[], ActionResult]], ...] = (
        (HOST_CLAUDE_CODE, _refresh_claude_code),
        (HOST_CLAUDE_DESKTOP, lambda: _refresh_claude_desktop(resolved)),
        (HOST_CODEX, lambda: _refresh_codex(resolved)),
        (HOST_GEMINI, lambda: _refresh_gemini(resolved)),
    )
    return {host: _refresh_host(host, refresh) for host, refresh in hosts}


def report_mcp_registration_refresh(home: Path | None = None) -> None:
    """Run :func:`refresh_mcp_registrations` and print what it did.

    One line per host it rewrote, one line on stderr per host whose stale
    entry it could not rewrite, nothing for a host with nothing to rewrite.
    Never raises.
    """
    for host, result in refresh_mcp_registrations(home).items():
        if result.status == "ok":
            typer.echo(f"Updated the mureo MCP registration for {host}.")
        elif result.status == ERROR_STATUS:
            reason = ": ".join(p for p in (result.code, result.detail) if p)
            typer.echo(
                f"Could not update the mureo MCP registration for {host} "
                f"({reason}); re-run the setup for {host}, after removing its "
                "mureo entry if one is still there.",
                err=True,
            )


__all__ = [
    "HOST_CLAUDE_CODE",
    "HOST_CLAUDE_DESKTOP",
    "HOST_CODEX",
    "HOST_GEMINI",
    "refresh_mcp_registrations",
    "report_mcp_registration_refresh",
]
