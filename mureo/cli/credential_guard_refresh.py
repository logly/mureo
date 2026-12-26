"""Rewrite the credential-guard hooks an earlier release installed.

The guard installers replace mureo's tagged hook entries with the current
templates, but they run only from setup: an upgrade alone leaves the hooks
of the release before in ``~/.claude/settings.json`` and
``~/.codex/hooks.json``. ``mureo upgrade`` calls
:func:`report_credential_guard_refresh` from the interpreter it starts after
pip has installed the new release (the templates written are the ones this
process imported), and ``mureo configure`` calls it on every start, which
covers an install upgraded any other way (the configure UI's own upgrade,
``pip install -U``).

A file is rewritten only when a tagged guard hook in it is not one of the
current templates for its host. Both hosts' current entries name the
interpreter this process runs under, in the form that host runs on this
operating system (see :func:`mureo.credential_guard.guard_entries`), so an
entry written for another interpreter, in another form, or in the portable
``python3 -ISc`` form, is not current and is rewritten for this one. A file
whose tagged hooks are all current is left as it is, so a guard that was
removed (both hooks, or one of the two) is not brought back by a start or an
upgrade that has nothing to rewrite. A rewrite goes through the installer,
which replaces every tagged entry as a whole and writes both hooks. Each
file is refreshed on its own, and a file that cannot be read, parsed or
written is reported without stopping the other.

Codex does not run a rewritten hook until the user trusts it again, so a
rewrite of the Codex file is followed by
:data:`mureo.cli.setup_codex.CODEX_HOOK_TRUST_NOTICE`.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

import typer

from mureo import credential_guard
from mureo.auth_setup import install_credential_guard
from mureo.cli.setup_codex import (
    CODEX_HOOK_TRUST_NOTICE,
    install_codex_credential_guard,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    # A host's hook file, its installer, the entries that installer writes,
    # and the line to print after a rewrite of that file (or ``None``).
    _Surface = tuple[Path, Callable[[], Path | None], list[dict[str, Any]], str | None]

logger = logging.getLogger(__name__)


def _has_stale_guard(config: Path, current: list[dict[str, Any]]) -> bool:
    """True when ``config`` carries a tagged guard entry that is not current.

    "Current" is a whole-entry match with one of ``current``, the entries the
    host's installer writes, which is the same comparison the installers
    make. Only real hook entries count: the tag literal appearing
    anywhere else (a comment field, an unrelated key) is not a guard. Checks
    the nested ``hooks.PreToolUse`` list (Claude settings.json / current
    Codex hooks.json). The top-level ``PreToolUse`` list a pre-#393 mureo
    wrote to Codex hooks.json counts only while the nested key has never
    been written, and any tagged entry in it is stale: that is how such an
    install gets a working nested guard, and once the nested list exists
    (even emptied by a remove) the stranded list no longer brings the guard
    back.

    A missing file, or one whose top level is not an object, has nothing to
    refresh. Any other failure to read or parse the file is raised for the
    caller to report.
    """
    try:
        text = config.read_text(encoding="utf-8")
    except FileNotFoundError:
        return False
    data = json.loads(text)
    if not isinstance(data, dict):
        return False
    candidates: list[Any] = []
    hooks = data.get("hooks")
    if isinstance(hooks, dict) and isinstance(hooks.get("PreToolUse"), list):
        candidates.extend(e for e in hooks["PreToolUse"] if e not in current)
    nested_written = isinstance(hooks, dict) and "PreToolUse" in hooks
    if isinstance(data.get("PreToolUse"), list) and not nested_written:
        candidates.extend(data["PreToolUse"])
    return any(credential_guard.is_guard_entry(entry) for entry in candidates)


def report_credential_guard_refresh() -> None:
    """Rewrite installed credential-guard hooks that are not current; say so.

    For ``~/.claude/settings.json`` and ``~/.codex/hooks.json``, runs the
    host's installer only when the file holds a tagged hook that is not one
    of that host's current templates, and prints one line per file it
    rewrote, followed by the Codex trust notice for the Codex file. A
    file whose tagged hooks are all current is not touched, so a removed
    guard hook (one or both) is not brought back. A rewrite replaces every
    tagged entry as a whole and writes both hooks. A file that cannot be
    read, parsed or written is reported on stderr and logged; never raises.

    Writes the guard templates this process has imported, so after an
    upgrade it has to run in an interpreter started after pip replaced the
    package; ``mureo.cli.upgrade_cmd._refresh_in_new_interpreter`` starts
    one. An entry written for another interpreter, in another form, or in
    the portable form, is not current and is rewritten for this one.
    """
    surfaces: list[_Surface] = [
        (
            Path.home() / ".claude" / "settings.json",
            install_credential_guard,
            credential_guard.guard_entries(host=credential_guard.HOST_CLAUDE_CODE),
            None,
        ),
        (
            Path.home() / ".codex" / "hooks.json",
            install_codex_credential_guard,
            credential_guard.guard_entries(host=credential_guard.HOST_CODEX),
            CODEX_HOOK_TRUST_NOTICE,
        ),
    ]
    for config, installer, current, notice in surfaces:
        try:
            if not _has_stale_guard(config, current):
                continue
            if installer() is not None:
                typer.echo(f"Refreshed credential-guard hooks at {config}.")
                if notice is not None:
                    typer.echo(notice)
        except Exception as exc:  # noqa: BLE001 — refresh is best-effort
            logger.info("Credential-guard refresh failed for %s", config, exc_info=True)
            typer.echo(
                f"Credential-guard refresh skipped for {config} "
                f"({type(exc).__name__}); its hooks were left as they are. "
                "Fix that file (it must be readable, writable JSON) and start "
                "`mureo configure` again.",
                err=True,
            )


__all__ = ["report_credential_guard_refresh"]
