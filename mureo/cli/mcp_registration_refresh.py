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

Official provider entries get the same treatment from
:func:`refresh_provider_registrations`, run right after it. Earlier releases
registered the pipx providers (``google-ads-official``,
``ga4-official``) with ``command`` ``pipx``, which the host starts in the
folder it was opened in, where pipx runs and imports files it finds there
(see :mod:`mureo.providers.pipx_launch`). The rule mirrors the one above:

- only the entries named like a pipx provider, on each host the provider
  install writes them to (Claude Code, Claude Desktop, Codex), through that
  install's writer for Claude Code;
- only when one is exactly a form a release wrote
  (:meth:`mureo.providers.pipx_launch.PipxApp.released_python`);
- only ``command`` and ``args`` change, to this release's form for the
  interpreter the entry already names: ``type``, ``env`` and every other key
  or line stay as they are (Claude Code's writer adds ``"type": "stdio"``
  when it is missing);
- a host config that cannot be read at all is left to the ``mureo`` entry
  refresh, which reports it; a Codex block that cannot be edited is
  reported only when it starts ``pipx``.

Each host is refreshed on its own, and a fault in one never stops the
others. Project-scope ``.mcp.json`` files are not searched for: nothing
records where they are.
"""

from __future__ import annotations

import logging
import shutil
import subprocess  # noqa: S404 - only for TimeoutExpired
import sys
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import typer

from mureo import auth_setup
from mureo.cli import setup_gemini
from mureo.core.atomic_json import (
    ConfigWriteError,
    atomic_write_json,
    load_existing_json,
)
from mureo.launch_args import is_stale_mcp_server_args, mcp_server_args
from mureo.providers import config_writer
from mureo.providers.catalog import PIPX_APPS, get_provider
from mureo.web.action_result import ERROR_STATUS, ActionResult
from mureo.web.codex_mcp import (
    CodexConfigConflictError,
    read_codex_server_command,
    read_codex_server_launch,
    resolve_codex_config_path,
    set_codex_server_launch,
)
from mureo.web.desktop_mcp import (
    install_desktop_server_block,
    resolve_desktop_config_path,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from mureo.providers.catalog import ProviderSpec

    #: Turns a host's entry into the entry to write, or the host's result.
    Rewrite = Callable[[object], dict[str, Any] | ActionResult]

logger = logging.getLogger(__name__)

#: The server id every host registers mureo under.
_SERVER_ID: Final = "mureo"

#: Upper bound, in seconds, for each ``claude mcp`` call of the provider
#: refresh. It runs on every start of ``mureo configure``, which must not
#: wait on a CLI that does not answer; ``claude mcp add-json`` writes a file
#: and answers within a second or two when it works. Each rewrite makes two
#: calls (``remove``, ``add-json``), so the refresh blocks at most
#: 2 x this x the number of pipx providers (60 s for two) when every call
#: answers just in time. The first call that runs out of time costs this
#: once: the rest of the run writes the file without the CLI.
_CLAUDE_CLI_TIMEOUT_S: Final = 15.0

#: What a write of the Claude Code entry may raise that the refresh records
#: and recovers from by checking the file (a ``TypeError`` comes from an
#: ``env`` value that is not a string).
_CLAUDE_WRITE_ERRORS: Final = (ConfigWriteError, OSError, ValueError, TypeError)

#: What reading a host config raises when it cannot be read at all.
_UNREADABLE_ERRORS: Final = (ConfigWriteError, OSError, UnicodeDecodeError)

HOST_CLAUDE_CODE: Final = "Claude Code"
HOST_CLAUDE_DESKTOP: Final = "Claude Desktop"
HOST_CODEX: Final = "Codex"
HOST_GEMINI: Final = "Gemini CLI"

#: Nothing to rewrite: no file, no entry, or args that stay.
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


def _rewritten_provider(server_id: str, entry: object) -> dict[str, Any] | ActionResult:
    """``entry`` in this release's form, or ``noop`` for any other form."""
    app = PIPX_APPS[server_id]
    python = app.released_python(entry)
    if python is None or not isinstance(entry, dict):
        return _NOOP
    return {**entry, **app.entry(python)}


def _servers_entry(config: object, server_id: str = _SERVER_ID) -> object:
    """``config["mcpServers"][server_id]``, or ``None`` when either is missing."""
    servers = config.get("mcpServers") if isinstance(config, dict) else None
    return servers.get(server_id) if isinstance(servers, dict) else None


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


@dataclass
class _ClaudeCli:
    """Whether this run calls the ``claude`` CLI, and why not when it does
    not: it is not installed, or a call ran out of time (which clears it, so
    the next provider goes to the file)."""

    usable: bool
    skipped_because: str = "not installed"

    @classmethod
    def found(cls) -> _ClaudeCli:
        """The CLI the provider install's writer would run, as it looks it up."""
        return cls(usable=shutil.which("claude") is not None)


def _cli_write(
    spec: ProviderSpec, extra_env: Mapping[str, str] | None, cli: _ClaudeCli
) -> str | None:
    """Write through the ``claude`` CLI; the name of what stopped it, or ``None``."""
    try:
        config_writer.add_provider_to_claude_settings(
            spec, extra_env=extra_env, timeout=_CLAUDE_CLI_TIMEOUT_S
        )
    except subprocess.TimeoutExpired:
        cli.usable, cli.skipped_because = False, "a call ran out of time"
        return "TimeoutExpired"
    except _CLAUDE_WRITE_ERRORS as exc:
        return type(exc).__name__
    return None


def _file_write(
    spec: ProviderSpec, config_path: Path, extra_env: Mapping[str, str] | None
) -> str | None:
    """Merge the entry into the file; the name of what stopped it, or ``None``."""
    try:
        config_writer.add_provider_to_claude_settings(
            spec, settings_path=config_path, extra_env=extra_env
        )
    except _CLAUDE_WRITE_ERRORS as exc:
        return type(exc).__name__
    return None


def _holds(
    config_path: Path, spec: ProviderSpec, extra_env: Mapping[str, str] | None
) -> bool:
    """Whether the file holds the entry the writer writes for ``spec``."""
    found = _servers_entry(load_existing_json(config_path), spec.id)
    return config_writer.is_current_claude_entry(spec, found, extra_env=extra_env)


def _refresh_provider_claude_code(server_id: str, cli: _ClaudeCli) -> ActionResult:
    """User scope: the root ``mcpServers.<server_id>`` of ``~/.claude.json``.

    Written through the provider install's own writer, so the ``claude`` CLI
    does the write when it is installed and has not run out of time in this
    run. The CLI removes the entry before it adds the new one, and may fail,
    hang or exit 0 without writing, so the file decides the result: when it
    does not hold the new entry afterwards, the entry is merged into the file
    directly, and ``register_failed`` means that write failed too. On an
    interrupt the entry is put back before it propagates. The entry's
    ``env`` is passed again so the writer can redact those values from an
    error message (merging it into itself changes nothing); the log names
    exception types only, as a timeout's text holds the whole command line.
    """
    config_path = auth_setup.claude_user_config_path()
    found = _servers_entry(load_existing_json(config_path), server_id)
    entry = _rewritten_provider(server_id, found)
    if isinstance(entry, ActionResult):
        return entry
    env = entry.get("env")
    extra_env = env if isinstance(env, dict) else None
    spec = replace(get_provider(server_id), mcp_server_config=entry)
    ran, finished = cli.usable, False
    try:
        cli_failure = _cli_write(spec, extra_env, cli) if ran else None
        finished = True
    finally:
        if not finished:
            _file_write(spec, config_path, extra_env)
    if _holds(config_path, spec, extra_env):
        return _UPDATED
    if not ran:
        why = f"the claude CLI was not run ({cli.skipped_because})"
    elif cli_failure:
        why = f"the claude CLI failed ({cli_failure})"
    else:
        why = "the claude CLI returned without writing it"
    logger.info(
        "Claude Code %s registration: %s; writing the file directly", server_id, why
    )
    write_failure = _file_write(spec, config_path, extra_env)
    if _holds(config_path, spec, extra_env):
        return _UPDATED
    logger.info(
        "Claude Code %s registration: the direct write failed (%s)",
        server_id,
        write_failure or "file still differs",
    )
    return ActionResult.failed("register_failed", write_failure or cli_failure)


def _refresh_claude_desktop(
    home: Path, server_id: str = _SERVER_ID, rewrite: Rewrite = _rewritten
) -> ActionResult:
    config_path = resolve_desktop_config_path(home)
    entry = rewrite(_servers_entry(load_existing_json(config_path), server_id))
    if isinstance(entry, ActionResult):
        return entry
    install_desktop_server_block(config_path, server_id, entry)
    return _UPDATED


def _refresh_provider_codex(home: Path, server_id: str) -> ActionResult:
    """:func:`_refresh_codex` for a provider; a block it refuses is reported
    only when it starts ``pipx``, as anything else is no form a release wrote.
    """
    result = _refresh_codex(home, server_id, partial(_rewritten_provider, server_id))
    if result.code != "config_conflict":
        return result
    command = read_codex_server_command(resolve_codex_config_path(home), server_id)
    return result if command == "pipx" else _NOOP


def _refresh_codex(
    home: Path, server_id: str = _SERVER_ID, rewrite: Rewrite = _rewritten
) -> ActionResult:
    """``[mcp_servers.<server_id>]`` in ``~/.codex/config.toml``.

    Only the lines whose value changes are rewritten: ``args`` for the
    ``mureo`` entry, ``command`` and ``args`` for a provider entry.
    """
    config_path = resolve_codex_config_path(home)
    try:
        entry = rewrite(read_codex_server_launch(config_path, server_id))
        if isinstance(entry, ActionResult):
            return entry
        set_codex_server_launch(config_path, server_id, entry["command"], entry["args"])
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


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.exists() else ""


def _refresh_provider_host(
    host: str, read: Callable[[], object], refresh: Callable[[str], ActionResult]
) -> dict[str, ActionResult]:
    """Every pipx provider on ``host``; ``noop`` when ``read`` cannot read
    its config, which the ``mureo`` entry refresh run right before reports."""
    try:
        read()
    except _UNREADABLE_ERRORS as exc:
        logger.info("%s config not read (%s)", host, type(exc).__name__)
        return dict.fromkeys(PIPX_APPS, _NOOP)
    return {sid: _refresh_host(host, partial(refresh, sid)) for sid in PIPX_APPS}


def refresh_provider_registrations(
    home: Path | None = None,
) -> dict[str, dict[str, ActionResult]]:
    """Rewrite each host's pipx provider entries a release wrote; never raises.

    Keyed by host label, then by provider id (every pipx provider, in
    catalog order). The results are those of :func:`refresh_mcp_registrations`:
    ``ok`` (rewritten), ``noop`` (no file, no entry, any other form, or a
    config that cannot be read, which that refresh reports), and the error
    results ``config_conflict`` (a Codex block that starts ``pipx`` and
    cannot be edited safely), ``internal_error`` and ``register_failed``
    (Claude Code's file does not hold the new entry after the ``claude`` CLI
    and a direct write). ``home`` locates the Claude Desktop and Codex
    files, as there. An interrupt still propagates.
    """
    resolved = Path.home() if home is None else home
    cli = _ClaudeCli.found()
    claude_code = auth_setup.claude_user_config_path()
    desktop = resolve_desktop_config_path(resolved)
    codex = resolve_codex_config_path(resolved)
    hosts: tuple[
        tuple[str, Callable[[], object], Callable[[str], ActionResult]], ...
    ] = (
        (
            HOST_CLAUDE_CODE,
            partial(load_existing_json, claude_code),
            lambda sid: _refresh_provider_claude_code(sid, cli),
        ),
        (
            HOST_CLAUDE_DESKTOP,
            partial(load_existing_json, desktop),
            lambda sid: _refresh_claude_desktop(
                resolved, sid, partial(_rewritten_provider, sid)
            ),
        ),
        (
            HOST_CODEX,
            partial(_read_text, codex),
            partial(_refresh_provider_codex, resolved),
        ),
    )
    return {
        host: _refresh_provider_host(host, read, refresh)
        for host, read, refresh in hosts
    }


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


def _registrations(server_ids: list[str]) -> str:
    noun = "registration" if len(server_ids) == 1 else "registrations"
    return f"{', '.join(server_ids)} MCP {noun}"


def _provider_remedy(host: str, server_ids: list[str]) -> str:
    """What an entry left as it was does, and how to put it right by hand.

    The same for every host and reason: the entry may still be there or may
    be gone (Claude Code), and the host's own install path refuses the same
    files the refresh could not edit, so the remedy is the entry to write.
    """
    one = len(server_ids) == 1
    it, its, starts = ("it", "its", "starts") if one else ("they", "their", "start")
    commands = " and ".join(
        f"`mureo providers add {sid} --dry-run`" for sid in server_ids
    )
    prints = "prints" if one else "print"
    providers = "provider" if one else "providers"
    return (
        f"if {it} {'is' if one else 'are'} still there, {it} {starts} pipx in "
        f"the folder {host} is opened in. Set {its} `command` and `args` to "
        f"the ones {commands} {prints}, or add the {providers} again."
    )


def report_provider_registration_refresh(home: Path | None = None) -> None:
    """Run :func:`refresh_provider_registrations` and print what it did.

    Per host, one line naming the entries it rewrote and one stderr line per
    reason it could not rewrite some, so a file that cannot be read is
    reported once, not once per provider. Never raises.
    """
    for host, results in refresh_provider_registrations(home).items():
        updated = [sid for sid, result in results.items() if result.status == "ok"]
        if updated:
            typer.echo(f"Updated the {_registrations(updated)} for {host}.")
        failures: dict[tuple[str | None, str | None], list[str]] = {}
        for sid, result in results.items():
            if result.status == ERROR_STATUS:
                failures.setdefault((result.code, result.detail), []).append(sid)
        for (code, detail), sids in failures.items():
            reason = ": ".join(p for p in (code, detail) if p)
            typer.echo(
                f"Could not update the {_registrations(sids)} for {host} "
                f"({reason}); {_provider_remedy(host, sids)}",
                err=True,
            )


__all__ = [
    "HOST_CLAUDE_CODE",
    "HOST_CLAUDE_DESKTOP",
    "HOST_CODEX",
    "HOST_GEMINI",
    "refresh_mcp_registrations",
    "refresh_provider_registrations",
    "report_mcp_registration_refresh",
    "report_provider_registration_refresh",
]
