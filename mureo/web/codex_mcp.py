"""Tag-marker ``[mcp_servers.<id>]`` writer/remover for OpenAI Codex.

Codex reads its MCP servers from ``~/.codex/config.toml`` — **TOML**, not
JSON — so the JSON writers (``config_writer`` for Claude Code, ``desktop_mcp``
for Claude Desktop) do not apply. This module gives the configure UI the same
per-host surface for Codex.

Design — tagged regions, not a TOML round-trip
----------------------------------------------
Operators routinely hand-edit ``config.toml`` (comments, ordering, other MCP
servers). A full parse → mutate → serialise round-trip would clobber that, so
— exactly like :mod:`mureo.cli.setup_codex` — each mureo-managed server block
is wrapped in a tagged region::

    # >>> mureo-mcp:mureo >>>
    [mcp_servers.mureo]
    command = "python"
    args = ["-P", "-m", "mureo.mcp"]
    # <<< mureo-mcp:mureo <<<

Only the lines of the server's own block are ever read or rewritten; every
other line of the file is kept as it is. The markers are TOML comments,
so the file stays valid TOML for Codex.

Untagged tables
---------------
The markers are not the only way a block is found. Codex's own
``codex mcp add`` / ``codex mcp remove`` re-serialise the whole
``mcp_servers`` table: they drop the comments inside it (so the markers),
can leave a surviving marker after an unrelated block, and rewrite strings
that hold a backslash or a double quote as TOML literal strings (``'…'``).
A block is therefore located by its tagged region when one exists, and
otherwise by its ``[mcp_servers.<id>]`` table (see
:func:`mureo.web.codex_table.table_span`).

mureo did not render an untagged table, so it is never re-rendered: it may
hold keys, comments and sub-tables the renderer cannot express. A write
first checks that every line is a kind :mod:`mureo.web.codex_table` can
classify ("plain") and that no header of the id sits outside it, then
changes only the lines it needs: an env toggle adds, replaces or deletes one
key line, a launch update replaces the ``command`` and ``args`` lines
whose values change (of a tagged region too), a removal deletes
the table, and a provider install replaces the table with a tagged region
only when that loses nothing. An env toggle leaves the table untagged.

Conflict safety
---------------
:class:`CodexConfigConflictError` is raised, and nothing is written, when a
tagged region has a second ``[mcp_servers.<id>]`` header outside it (a
duplicate TOML key Codex rejects), or when an untagged table cannot be edited
safely: it is not plain, it is split around another table, the env to change
is an inline ``env = { … }``, or an install would drop what it holds. Every
write for an id also refuses when the file spells one of that id's table
headers another way (``[mcp_servers."<id>"]``, ``[ mcp_servers.<id> ]``):
TOML reads it as the same table, but the lookups here match only the
canonical spelling.

``~/.mureo/credentials.json`` is never read, written, or deleted here.
"""

from __future__ import annotations

import contextlib
import os
import re
import sys
import tempfile
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from mureo.launch_args import mcp_server_args
from mureo.web.codex_table import (
    COMMAND_RE,
    ENV_LINE_RE,
    LINE_START,
    STRING_TOKEN,
    env_section,
    expressible,
    header_starts,
    in_multiline_string,
    inline_env_has,
    inline_env_line,
    is_plain_block,
    main_key_line,
    misspelled_header_present,
    set_env_lines,
    split_outside,
    table_span,
    toml_string_value,
    unset_env_lines,
)
from mureo.web.host_paths import get_host_paths

if TYPE_CHECKING:
    from pathlib import Path

__all__ = [
    "CodexConfigConflictError",
    "install_codex_mcp_block",
    "install_codex_server_block",
    "installed_codex_server_ids",
    "is_codex_server_installed",
    "read_codex_server_command",
    "read_codex_server_env",
    "read_codex_server_launch",
    "remove_codex_mcp_block",
    "remove_codex_server_block",
    "resolve_codex_config_path",
    "set_codex_server_launch",
    "set_mureo_disable_env_codex",
    "unset_mureo_disable_env_codex",
]

_MUREO_SERVER_ID = "mureo"


class CodexConfigConflictError(Exception):
    """A server block cannot be written without losing or duplicating data.

    Either the file already holds ``[mcp_servers.<id>]`` twice, or the
    untagged table of that id holds content an edit cannot keep intact; the
    operator must reconcile it manually.
    """


def resolve_codex_config_path(home: Path | None = None) -> Path:
    """Resolve ``~/.codex/config.toml`` via ``host_paths`` (home-aware)."""
    return get_host_paths("codex", home=home).mcp_registry_path


# ---------------------------------------------------------------------------
# Tagged-region helpers
# ---------------------------------------------------------------------------


def _begin(server_id: str) -> str:
    return f"# >>> mureo-mcp:{server_id} >>>"


def _end(server_id: str) -> str:
    return f"# <<< mureo-mcp:{server_id} <<<"


def _region_span(text: str, server_id: str) -> tuple[int, int] | None:
    """Return ``(start, end)`` byte offsets of the tagged region, or ``None``.

    The span is inclusive of both marker lines and a trailing newline so a
    removed region leaves no blank gap.
    """
    begin = _begin(server_id)
    end = _end(server_id)
    start = text.find(begin)
    if start == -1:
        return None
    end_idx = text.find(end, start)
    if end_idx == -1:
        return None
    stop = end_idx + len(end)
    # Swallow one trailing newline so repeated install/remove cycles don't
    # accrete blank lines.
    if stop < len(text) and text[stop] == "\n":
        stop += 1
    return start, stop


def _block_span(text: str, server_id: str) -> tuple[int, int] | None:
    """Locate a server's block: its tagged region, else its untagged table.

    Another tool (``codex mcp add`` / ``remove``) may rewrite the file and
    drop the marker comments, so the table itself is the fallback.
    """
    span = _region_span(text, server_id)
    return span if span is not None else table_span(text, server_id)


def _drop_stray_markers(text: str, server_id: str, keep: tuple[int, int] | None) -> str:
    """Delete whole-line markers of ``server_id`` outside the ``keep`` span.

    A rewrite by another tool can leave a lone marker after an unrelated
    block; once an install puts a tagged region in place of the block, that
    marker would pair with the region's markers and mis-locate it. Markers of
    other ids are kept.
    """
    markers = {_begin(server_id), _end(server_id)}
    kept: list[str] = []
    pos = 0
    for line in text.splitlines(keepends=True):
        inside = keep is not None and keep[0] <= pos < keep[1]
        if inside or line.strip() not in markers:
            kept.append(line)
        pos += len(line)
    return "".join(kept)


def _toml_str(value: str) -> str:
    """Render ``value`` as a TOML basic string (quotes + escapes)."""
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def _toml_str_array(values: list[str]) -> str:
    return "[" + ", ".join(_toml_str(str(v)) for v in values) + "]"


_BARE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def _toml_key(key: str) -> str:
    """Render a TOML table key: bare when safe, else a quoted basic-string.

    Every env key in practice is from a closed allow-list (``GOOGLE_*`` /
    ``META_*`` / ``MUREO_DISABLE_*`` — all bare-safe); quoting an odd key is
    defense-in-depth so a stray name can never break out of the assignment
    and produce invalid TOML.
    """
    return key if _BARE_KEY_RE.match(key) else _toml_str(key)


def _coerce_block(server_config: Mapping[str, Any]) -> dict[str, Any]:
    """Normalise a (possibly frozen) catalog block to a plain stdio dict.

    Codex provider blocks are always stdio: ``command`` (str), ``args``
    (list[str]), optional ``env`` (str→str). Hosted_http providers have no
    Codex connector and are handled as ``manual_required`` upstream, so a
    ``url`` shape never reaches here. ``type`` (a Claude add-json artefact)
    is dropped — Codex infers stdio from ``command``.
    """
    command = str(server_config.get("command", ""))
    raw_args = server_config.get("args", [])
    args = [str(a) for a in raw_args] if isinstance(raw_args, (list, tuple)) else []
    raw_env = server_config.get("env", {})
    env = (
        {str(k): str(v) for k, v in raw_env.items()}
        if isinstance(raw_env, Mapping)
        else {}
    )
    return {"command": command, "args": args, "env": env}


def _render_region(server_id: str, block: Mapping[str, Any]) -> str:
    """Render the full tagged region (markers + TOML body) for one server."""
    lines = [
        _begin(server_id),
        f"[mcp_servers.{server_id}]",
        f"command = {_toml_str(str(block.get('command', '')))}",
        f"args = {_toml_str_array(list(block.get('args', [])))}",
    ]
    env = block.get("env") or {}
    if env:
        lines.append("")
        lines.append(f"[mcp_servers.{server_id}.env]")
        for key in sorted(env):
            lines.append(f"{_toml_key(key)} = {_toml_str(str(env[key]))}")
    lines.append(_end(server_id))
    return "\n".join(lines) + "\n"


_ARGS_RE = re.compile(r"^args\s*=\s*\[(?P<body>.*)\]\s*$")
_ITEM_RE = re.compile(STRING_TOKEN)
# An ``args`` line a one-line edit may replace: one array of strings and
# nothing after it. ``_ARGS_RE`` also matches a line whose trailing comment
# ends in ``]``, and replacing that line would drop the comment.
_ARGS_ONLY_RE = re.compile(
    r"^args\s*=\s*\[\s*(?:(?:" + STRING_TOKEN + r")\s*(?:,\s*|(?=\])))*\]$"
)


def _parse_region(region_text: str, server_id: str) -> dict[str, Any]:
    """Parse a located block back into ``{command, args, env}``.

    Tolerant line parsing of the block's own lines — never the operator's
    surrounding TOML. A tagged region is re-rendered from this result; an
    untagged table is only read through it (its ``env`` comes from the
    ``[mcp_servers.<id>.env]`` sub-table lines, so an inline
    ``env = { … }`` reads as ``{}``). Keys of any other sub-table are
    ignored. Missing pieces default empty so a hand-trimmed region degrades
    to a re-render rather than a crash.
    """
    command = ""
    args: list[str] = []
    env: dict[str, str] = {}
    sections = {
        f"[mcp_servers.{server_id}]": "server",
        f"[mcp_servers.{server_id}.env]": "env",
    }
    section = "server"
    for raw in region_text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            section = sections.get(line.split("#", 1)[0].strip(), "other")
            continue
        if section == "env":
            m = ENV_LINE_RE.match(line)
            if m:
                env[m.group("key")] = toml_string_value(m.group("val"))
            continue
        cmd = COMMAND_RE.match(line) if section == "server" else None
        arr = _ARGS_RE.match(line) if section == "server" else None
        if cmd:
            command = toml_string_value(cmd.group("val"))
        elif arr:
            items = _ITEM_RE.findall(arr.group("body"))
            args = [toml_string_value(i) for i in items]
    # Repair a hand-trimmed region: if the command/args lines were removed or
    # malformed, re-rendering the parsed block would emit `command = ""`, which
    # breaks Codex's launch of the mureo MCP. Restore the canonical mureo
    # invocation (sys.executable, mcp_server_args()) so an env-toggle
    # re-render can never blank the command.
    if server_id == _MUREO_SERVER_ID and not command:
        command = sys.executable
        if not args:
            args = mcp_server_args()
    return {"command": command, "args": args, "env": env}


def _duplicate_block_present(text: str, server_id: str) -> bool:
    """True iff ``[mcp_servers.<id>]`` appears outside the tagged region.

    That is a second copy of the same TOML key; rewriting only the region
    would leave the duplicate in place. The header is matched by
    :func:`header_starts`, so ``[mcp_servers.<id>.env]`` (a sub-table) and
    a header-looking line inside a multi-line string do not count.
    """
    span = _region_span(text, server_id)
    if span is None:
        return False
    return any(not (span[0] <= s < span[1]) for s in header_starts(text, server_id))


# ---------------------------------------------------------------------------
# Untagged tables: edited line by line, never re-rendered
#
# An untagged table was written by someone else (the operator, or Codex when
# it re-serialised the file), so it may hold keys, comments and sub-tables
# that :func:`_render_region` cannot express. Writes touch only the lines
# they change, and only on a "plain" table whose every line
# :mod:`mureo.web.codex_table` can classify; anything else is refused with
# :class:`CodexConfigConflictError`.
# ---------------------------------------------------------------------------


def _unsafe_error(config_path: Path, server_id: str) -> CodexConfigConflictError:
    return CodexConfigConflictError(
        f"The [mcp_servers.{server_id}] block in {config_path} could not be "
        "edited safely. Edit it by hand or remove it, then retry."
    )


def _read_for_write(config_path: Path, server_id: str) -> str:
    """The config text a writer works on (``""`` when absent).

    Raises :class:`CodexConfigConflictError` when the file names this id in
    another table-header spelling (see
    :func:`mureo.web.codex_table.misspelled_header_present`).
    """
    text = config_path.read_text(encoding="utf-8") if config_path.exists() else ""
    if misspelled_header_present(text, server_id):
        raise _unsafe_error(config_path, server_id)
    return text


def _plain_span(text: str, server_id: str, config_path: Path) -> tuple[int, int] | None:
    """Span of the untagged table, ``None`` if absent; raises when not plain."""
    span = table_span(text, server_id)
    if span is None:
        return None
    block = text[span[0] : span[1]]
    if not is_plain_block(block, server_id) or split_outside(text, span, server_id):
        raise _unsafe_error(config_path, server_id)
    return span


def _edit_untagged_env(
    config_path: Path, text: str, env_var: str, *, enable: bool
) -> str | None:
    """Set or unset ``env_var`` in an untagged mureo table, line by line.

    Returns the new file text, or ``None`` when there is no table or nothing
    changes. Raises :class:`CodexConfigConflictError` for a table that is
    not plain, or whose inline ``env = { … }`` would have to change.
    """
    span = _plain_span(text, _MUREO_SERVER_ID, config_path)
    if span is None:
        return None
    lines = text[span[0] : span[1]].splitlines(keepends=True)
    inline = inline_env_line(lines)
    if enable:
        if inline is not None and env_section(lines, _MUREO_SERVER_ID) is None:
            raise _unsafe_error(config_path, _MUREO_SERVER_ID)
        edited = set_env_lines(lines, _MUREO_SERVER_ID, env_var)
    else:
        if inline is not None and inline_env_has(inline, env_var):
            raise _unsafe_error(config_path, _MUREO_SERVER_ID)
        edited = unset_env_lines(lines, _MUREO_SERVER_ID, env_var)
    if edited is None:
        return None
    return text[: span[0]] + "".join(edited) + text[span[1] :]


def _atomic_write_text(path: Path, content: str, newline: str | None = None) -> None:
    """Write ``content`` atomically (temp file + fsync + rename).

    ``newline`` is the line ending written for each line of ``content``;
    ``None`` is the platform's.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=path.parent
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline=newline) as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


def _newline_of(path: Path) -> str:
    """The line ending ``path`` uses: CRLF when any line has one, else LF."""
    with path.open(encoding="utf-8", newline="") as fh:
        return "\r\n" if "\r\n" in fh.read() else "\n"


def _collapse_seam(head: str, tail: str) -> str:
    """Join ``head``+``tail`` after a region removal, tidying ONLY the seam.

    Removing a middle region can leave a 3+ newline run straddling the
    junction (e.g. ``...\\n\\n`` + ``\\n[next]``). Collapse that run to a
    single blank line — but only the run touching the seam, so an
    operator's intentional blank-line spacing elsewhere in the file is
    kept as it is (the module's "every other line" contract).
    """
    joined = head + tail
    seam = len(head)
    start = seam
    while start > 0 and joined[start - 1] == "\n":
        start -= 1
    end = seam
    while end < len(joined) and joined[end] == "\n":
        end += 1
    if end - start >= 3:
        joined = joined[:start] + "\n\n" + joined[end:]
    return joined


def _splice_region(text: str, server_id: str, region: str | None) -> str:
    """Replace/remove the located block in ``text``; append when adding new.

    The block is found by :func:`_block_span` (tagged region, else untagged
    table; the callers have already checked an untagged table is safe to
    drop). ``region=None`` removes it; a string replaces it in place or,
    when there is none, appends a new one (separated by a blank line from
    prior content). Marker lines of ``server_id`` left outside the result's
    region are deleted, so the next lookup finds exactly that region.
    """
    span = _block_span(text, server_id)
    if span is not None:
        head, tail = text[: span[0]], text[span[1] :]
        if region is None:
            return _drop_stray_markers(_collapse_seam(head, tail), server_id, None)
        keep = (len(head), len(head) + len(region))
        return _drop_stray_markers(head + region + tail, server_id, keep)
    if region is None:
        return text
    if not text:
        return region
    separator = (
        "" if text.endswith("\n\n") else ("\n" if text.endswith("\n") else "\n\n")
    )
    joined = text + separator + region
    keep = (len(joined) - len(region), len(joined))
    return _drop_stray_markers(joined, server_id, keep)


# ---------------------------------------------------------------------------
# Public surface (mirrors desktop_mcp.py for parity)
# ---------------------------------------------------------------------------


def install_codex_server_block(
    config_path: Path,
    server_id: str,
    server_config: Mapping[str, Any],
) -> bool:
    """Surgically register ``[mcp_servers.<server_id>]`` in the Codex config.

    Returns ``True`` when the region was written, ``False`` when an identical
    tagged region already exists (idempotent — the file is not written). An
    untagged table of that id is replaced in place by the tagged region only
    when the replacement loses nothing (see :func:`expressible`). Raises
    :class:`CodexConfigConflictError`, writing nothing, when a tagged region
    has a second ``[mcp_servers.<server_id>]`` header outside it, or when the
    untagged table holds anything else. All other file content is preserved.
    """
    text = _read_for_write(config_path, server_id)
    block = _coerce_block(server_config)
    region = _render_region(server_id, block)
    span = _region_span(text, server_id)
    if span is not None:
        if _duplicate_block_present(text, server_id):
            raise CodexConfigConflictError(
                f"[mcp_servers.{server_id}] appears more than once in "
                f"{config_path}. Remove the extra copy and retry."
            )
        if text[span[0] : span[1]] == region:
            return False
    else:
        table = _plain_span(text, server_id, config_path)
        if table is not None and not expressible(
            text[table[0] : table[1]], server_id, block["env"]
        ):
            raise _unsafe_error(config_path, server_id)
    _atomic_write_text(config_path, _splice_region(text, server_id, region))
    return True


def install_codex_mcp_block(
    config_path: Path,
    command: str,
    args: list[str],
) -> bool:
    """Register the ``[mcp_servers.mureo]`` block in the Codex config.

    Presence-based idempotency (mirrors ``install_desktop_mcp_block``):
    returns ``False`` without writing when ANY ``mureo`` block already
    exists, tagged or untagged, so a stale/legacy block is never silently
    overwritten.
    """
    text = _read_for_write(config_path, _MUREO_SERVER_ID)
    if _block_span(text, _MUREO_SERVER_ID) is not None:
        return False
    return install_codex_server_block(
        config_path,
        _MUREO_SERVER_ID,
        {"command": command, "args": list(args)},
    )


def remove_codex_server_block(config_path: Path, server_id: str) -> bool:
    """Remove only the ``[mcp_servers.<server_id>]`` block. Idempotent.

    The tagged region, or a plain untagged table with its sub-tables (a
    table that is not plain raises :class:`CodexConfigConflictError`); that
    id's leftover marker lines go with it.
    """
    if not config_path.exists():
        return False
    text = _read_for_write(config_path, server_id)
    if (
        _region_span(text, server_id) is None
        and _plain_span(text, server_id, config_path) is None
    ):
        return False
    _atomic_write_text(config_path, _splice_region(text, server_id, None))
    return True


def remove_codex_mcp_block(config_path: Path) -> bool:
    """Remove only the ``[mcp_servers.mureo]`` region. Idempotent."""
    return remove_codex_server_block(config_path, _MUREO_SERVER_ID)


def _toggle_disable_env(config_path: Path, env_var: str, *, enable: bool) -> bool:
    """Set (``enable``) or pop ``[mcp_servers.mureo.env] <env_var>``.

    A tagged region is re-rendered preserving its command/args and other env
    keys. An untagged table is edited line by line and never re-rendered or
    re-tagged (see :func:`_edit_untagged_env`). ``False`` when there is no
    mureo block or nothing changes.
    """
    if not config_path.exists():
        return False
    text = _read_for_write(config_path, _MUREO_SERVER_ID)
    span = _region_span(text, _MUREO_SERVER_ID)
    if span is None:
        edited = _edit_untagged_env(config_path, text, env_var, enable=enable)
        if edited is None:
            return False
        _atomic_write_text(config_path, edited)
        return True
    block = _parse_region(text[span[0] : span[1]], _MUREO_SERVER_ID)
    env = dict(block["env"])
    if (env.get(env_var) == "1") if enable else (env_var not in env):
        return False
    if enable:
        env[env_var] = "1"
    else:
        del env[env_var]
    region = _render_region(_MUREO_SERVER_ID, {**block, "env": env})
    _atomic_write_text(config_path, _splice_region(text, _MUREO_SERVER_ID, region))
    return True


def set_mureo_disable_env_codex(config_path: Path, env_var: str) -> bool:
    """Set ``[mcp_servers.mureo.env] <env_var> = "1"``. Idempotent ``False``.

    No-op (``False``) when there is no mureo block or the var is already
    ``"1"``. Raises :class:`CodexConfigConflictError` for an untagged table
    that cannot be edited safely.
    """
    return _toggle_disable_env(config_path, env_var, enable=True)


def unset_mureo_disable_env_codex(config_path: Path, env_var: str) -> bool:
    """Pop ``[mcp_servers.mureo.env] <env_var>``. Idempotent ``False`` no-op.

    Raises :class:`CodexConfigConflictError` like
    :func:`set_mureo_disable_env_codex`.
    """
    return _toggle_disable_env(config_path, env_var, enable=False)


def _launch_block(
    config_path: Path, text: str, server_id: str
) -> tuple[tuple[int, int], list[str]] | None:
    """Span and lines of a server's block for a launch edit, or ``None``.

    A tagged region (of either writer) and an untagged table alike: the edit
    changes only the ``command`` and ``args`` lines, so every other byte is
    kept whoever wrote the block. Raises :class:`CodexConfigConflictError`
    for a block that is not plain, a duplicate or split table, or an
    ``args`` line that is not one string array.
    """
    span = _region_span(text, server_id)
    if span is not None and _duplicate_block_present(text, server_id):
        raise _unsafe_error(config_path, server_id)
    span = span or _plain_span(text, server_id, config_path)
    if span is None:
        return None
    block = text[span[0] : span[1]]
    lines = block.splitlines(keepends=True)
    args = main_key_line(lines, server_id, "args")
    if not is_plain_block(block, server_id) or (
        args is not None and _ARGS_ONLY_RE.match(lines[args].strip()) is None
    ):
        raise _unsafe_error(config_path, server_id)
    return span, lines


def read_codex_server_launch(
    config_path: Path, server_id: str
) -> dict[str, Any] | None:
    """``{"command", "args"}`` of ``[mcp_servers.<server_id>]``, ``None`` if absent.

    Read under the checks :func:`set_codex_server_launch` writes under, and
    raises like it. A missing or unreadable value reads as ``None``.
    """
    text = _read_for_write(config_path, server_id)
    block = _launch_block(config_path, text, server_id)
    if block is None:
        return None
    lines = block[1]
    found: dict[str, Any] = {"command": None, "args": None}
    command = main_key_line(lines, server_id, "command")
    cmd = COMMAND_RE.match(lines[command].strip()) if command is not None else None
    if cmd:
        found["command"] = toml_string_value(cmd.group("val"))
    args = main_key_line(lines, server_id, "args")
    arr = _ARGS_RE.match(lines[args].strip()) if args is not None else None
    if arr:
        items = _ITEM_RE.findall(arr.group("body"))
        found["args"] = [toml_string_value(item) for item in items]
    return found


def _with_value(old: str, key: str, value: str) -> str:
    """``old`` with its value replaced, keeping indentation and line ending."""
    body = old.rstrip("\r\n")
    indent = body[: len(body) - len(body.lstrip())]
    return f"{indent}{key} = {value}{old[len(body):]}"


def set_codex_server_launch(
    config_path: Path, server_id: str, command: str, args: list[str]
) -> bool:
    """Set the ``command`` and ``args`` lines of ``[mcp_servers.<server_id>]``.

    A line is replaced only when its value differs (so a ``command`` that
    stays keeps its spelling), and every other line of the file is kept as
    it is, and so are the lines' indentation and the file's line endings (a
    file that mixes LF and CRLF comes back with CRLF). ``False`` when there
    is no block, either line is missing, the ``command`` line is not
    ``command = <one string>`` (one with a trailing comment included), or
    nothing changes. Raises
    :class:`CodexConfigConflictError`, writing nothing, like
    :func:`read_codex_server_launch`.
    """
    text = _read_for_write(config_path, server_id)
    block = _launch_block(config_path, text, server_id)
    if block is None:
        return False
    span, lines = block
    cmd_index = main_key_line(lines, server_id, "command")
    args_index = main_key_line(lines, server_id, "args")
    if cmd_index is None or args_index is None:
        return False
    cmd = COMMAND_RE.match(lines[cmd_index].strip())
    if cmd is None:
        return False
    edited = list(lines)
    if toml_string_value(cmd.group("val")) != command:
        edited[cmd_index] = _with_value(lines[cmd_index], "command", _toml_str(command))
    edited[args_index] = _with_value(lines[args_index], "args", _toml_str_array(args))
    if edited == lines:
        return False
    _atomic_write_text(
        config_path,
        text[: span[0]] + "".join(edited) + text[span[1] :],
        newline=_newline_of(config_path),
    )
    return True


def is_codex_server_installed(config_path: Path, server_id: str) -> bool:
    """True iff a ``[mcp_servers.<server_id>]`` block exists (tagged or not)."""
    if not config_path.exists():
        return False
    return _block_span(config_path.read_text(encoding="utf-8"), server_id) is not None


_REGION_ID_RE = re.compile(
    r"^# >>> mureo-mcp:(?P<id>[A-Za-z0-9._-]+) >>>", re.MULTILINE
)
# A top-level server table header; a dot after the id would make it a
# sub-table (``[mcp_servers.<id>.env]``), so the id excludes dots.
_SERVER_TABLE_ID_RE = re.compile(
    LINE_START + r"[ \t]*\[mcp_servers\.(?P<id>[A-Za-z0-9_-]+)\][ \t\r]*(?:#.*)?$",
    re.MULTILINE,
)


def installed_codex_server_ids(config_path: Path) -> set[str]:
    """Every server id in the Codex config: tagged-region ids plus the ids
    of top-level ``[mcp_servers.<id>]`` tables.

    The table ids cover blocks whose markers another tool's rewrite dropped,
    and they include servers mureo does not manage (anything Codex itself
    added); callers intersect the result with the ids they know.

    Tolerant read: an existing-but-unreadable config (path is a directory,
    permission denied) returns an empty set rather than raising — this feeds
    the status snapshot, which must never crash on one host's bad config.
    """
    try:
        text = config_path.read_text(encoding="utf-8")
    except OSError:
        return set()
    tagged = {m.group("id") for m in _REGION_ID_RE.finditer(text)}
    tables = {
        m.group("id")
        for m in _SERVER_TABLE_ID_RE.finditer(text)
        if not in_multiline_string(text, m.start())
    }
    return tagged | tables


def read_codex_server_env(config_path: Path, server_id: str) -> dict[str, str]:
    """Return the ``env`` table of a mureo-managed server, ``{}`` if absent.

    Read-only; used by the status snapshot to surface which
    ``MUREO_DISABLE_<platform>`` flags the mureo block currently carries.
    Parses only the server's own block (tagged region, else untagged table),
    never the operator's surrounding TOML. For an untagged table only the
    ``[mcp_servers.<id>.env]`` sub-table is read; an inline
    ``env = { … }`` reads as ``{}``.
    """
    parsed = _parsed_block(config_path, server_id)
    return dict(parsed["env"]) if parsed else {}


def read_codex_server_command(config_path: Path, server_id: str) -> str | None:
    """The ``command`` of a provider's block, read as tolerantly as its env
    (``None`` without a block or a ``command = <one string>`` line), so a
    caller can tell what a block :func:`read_codex_server_launch` refuses
    starts."""
    parsed = _parsed_block(config_path, server_id)
    return (parsed["command"] or None) if parsed else None


def _parsed_block(config_path: Path, server_id: str) -> dict[str, Any] | None:
    """:func:`_parse_region` of the server's block, ``None`` if unreadable or absent."""
    try:
        text = config_path.read_text(encoding="utf-8")
    except OSError:
        return None
    span = _block_span(text, server_id)
    return None if span is None else _parse_region(text[span[0] : span[1]], server_id)
