"""Line-level reading and editing of an untagged ``[mcp_servers.<id>]`` table.

:mod:`mureo.web.codex_mcp` wraps every server block it writes into
``~/.codex/config.toml`` in tag comments. Codex's own ``codex mcp add`` /
``codex mcp remove`` re-serialise the whole ``mcp_servers`` table and drop
those comments, and an operator may write the table by hand, so a block can
also be a plain TOML table that mureo did not render. Such a table may hold
keys, comments and sub-tables the renderer cannot express, so it is never
re-rendered: these helpers locate it, decide whether every line is a kind
they can classify ("plain"), and change only the lines an edit needs.

Everything here is a pure function over strings and line lists; reading the
file, writing it and refusing an edit are left to :mod:`mureo.web.codex_mcp`.
"""

from __future__ import annotations

import re
import string
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = [
    "COMMAND_RE",
    "ENV_LINE_RE",
    "LINE_START",
    "STRING_TOKEN",
    "env_section",
    "expressible",
    "header_starts",
    "in_multiline_string",
    "inline_env_has",
    "inline_env_line",
    "is_plain_block",
    "main_key_line",
    "misspelled_header_present",
    "set_env_lines",
    "split_outside",
    "toml_string_value",
    "table_span",
    "unset_env_lines",
]

# One TOML string token: a basic string ("…", backslash escapes) or a
# literal string ('…', taken verbatim). Codex writes the literal form for
# values that hold a backslash or a double quote.
STRING_TOKEN = r"\"(?:[^\"\\]|\\.)*\"|'[^'\n]*'"
ENV_LINE_RE = re.compile(
    r"^(?P<key>[A-Za-z_][A-Za-z0-9_]*)\s*=\s*(?P<val>"
    + STRING_TOKEN
    + r")\s*(?P<comment>#.*)?$"
)
COMMAND_RE = re.compile(r"^command\s*=\s*(?P<val>" + STRING_TOKEN + r")\s*$")

_KEY = r"(?:[A-Za-z0-9_-]+|" + STRING_TOKEN + r")"
_STRING_ARRAY = (
    r"\[\s*(?:(?:" + STRING_TOKEN + r")\s*(?:,\s*(?:" + STRING_TOKEN + r")\s*)*"
    r",?\s*)?\]"
)
_INLINE_TABLE = r"\{(?:[^{}\"'\n]|" + STRING_TOKEN + r")*\}"
_NUMBER_OR_BOOL = r"[+-]?[0-9][0-9_]*(?:\.[0-9_]+)?(?:[eE][+-]?[0-9_]+)?|true|false"
_PLAIN_KEY_LINE_RE = re.compile(
    r"^" + _KEY + r"\s*=\s*(?:" + STRING_TOKEN + r"|" + _NUMBER_OR_BOOL + r"|"
    r"" + _STRING_ARRAY + r"|" + _INLINE_TABLE + r")\s*(?:#.*)?$"
)
_ARGS_LINE_RE = re.compile(r"^args\s*=\s*" + _STRING_ARRAY + r"$")
_VALUE_ONE_RE = re.compile(r"=\s*(?:\"1\"|'1')\s*(?:#.*)?$")


# A line start, or the position just after a byte-order mark that opens the
# file (``read_text`` keeps it as U+FEFF before the first header).
LINE_START = r"(?:^|(?<=\A\ufeff))"


def _header_re(server_id: str) -> re.Pattern[str]:
    """A whole-line ``[mcp_servers.<id>]`` header, optionally followed by a
    comment.

    Anchored at a line start, so a sub-table (``[mcp_servers.<id>.env]``), a
    longer id (``[mcp_servers.<id>2]``) or a commented-out header never
    matches.
    """
    header = re.escape(f"[mcp_servers.{server_id}]")
    return re.compile(
        LINE_START + r"[ \t]*" + header + r"[ \t\r]*(?:#.*)?$", re.MULTILINE
    )


# The tokens that decide whether an offset is inside a multi-line string:
# comments and single-line strings are consumed whole, so a triple quote
# inside them opens nothing; a multi-line string runs to its closing
# delimiter (an escaped quote does not close a basic one) or to EOF.
_TOKEN_RE = re.compile(
    r"#[^\n]*"
    r"|\"\"\"(?:\\.|[^\\])*?(?:\"\"\"|\Z)"
    r"|'''.*?(?:'''|\Z)"
    r"|\"(?:\\.|[^\"\\\n])*\""
    r"|'[^'\n]*'",
    re.S,
)


def in_multiline_string(text: str, offset: int) -> bool:
    """True when ``offset`` lies inside a ``\"\"\"`` or ``'''`` string.

    The file is scanned token by token from the start, so a header-looking
    line inside such a string is string content, not a table, while a triple
    quote in a comment or a single-line string does not count.
    """
    for m in _TOKEN_RE.finditer(text):
        if m.start() >= offset:
            return False
        if offset < m.end() and m.group(0)[:3] in ('"""', "'''"):
            return True
    return False


def header_starts(text: str, server_id: str) -> list[int]:
    """Offsets of every real ``[mcp_servers.<id>]`` header line."""
    return [
        m.start()
        for m in _header_re(server_id).finditer(text)
        if not in_multiline_string(text, m.start())
    ]


def _line_end(text: str, pos: int) -> int:
    """Offset just past the newline that ends the line holding ``pos``."""
    newline = text.find("\n", pos)
    return len(text) if newline == -1 else newline + 1


def table_span(text: str, server_id: str) -> tuple[int, int] | None:
    """Return the span of an untagged ``[mcp_servers.<id>]`` table, or ``None``.

    The span runs from the start of the first real header line through the
    last key/value line of the table and of its ``[mcp_servers.<id>.<sub>]``
    sub-tables. Any other line that starts with ``[`` ends it, without
    trying to parse that header (quoted keys may hold ``#``, ``[`` or
    ``]``). Blank and comment lines that trail the block are left out: they
    lead into whatever follows, not into this block.
    """
    starts = header_starts(text, server_id)
    if not starts:
        return None
    sub_prefix = f"[mcp_servers.{server_id}."
    pos = stop = _line_end(text, starts[0])
    while pos < len(text):
        nxt = _line_end(text, pos)
        line = text[pos:nxt].strip()
        if line.startswith("[") and not line.startswith(sub_prefix):
            break
        if line and not line.startswith("#"):
            stop = nxt
        pos = nxt
    return starts[0], stop


def _sub_header_re(
    server_id: str, sub: str = r"(?:\.[A-Za-z0-9_-]+)*"
) -> re.Pattern[str]:
    """A stripped header line of the block or of one of its sub-tables."""
    name = re.escape(f"mcp_servers.{server_id}")
    return re.compile(r"^\[" + name + sub + r"\]\s*(?:#.*)?$")


def _is_content(line: str) -> bool:
    stripped = line.strip()
    return bool(stripped) and not stripped.startswith("#")


def is_plain_block(block_text: str, server_id: str) -> bool:
    """True iff every line of the block is a kind these helpers can classify.

    Accepted: blank lines, ``#`` comment lines, the block or a sub-table
    header (optional trailing comment), and a single-line ``key = value``
    whose value is a string, number, boolean, single-line string array or
    single-line inline table (optional trailing comment). Anything else —
    a multi-line string or array, a continuation line, a dotted key — is not
    plain.
    """
    header = _sub_header_re(server_id)
    for raw in block_text.splitlines():
        line = raw.strip()
        if not _is_content(line):
            continue
        if not (header.match(line) or _PLAIN_KEY_LINE_RE.match(line)):
            return False
    return True


def split_outside(text: str, span: tuple[int, int], server_id: str) -> bool:
    """True iff a header of this id or of its sub-tables sits outside ``span``.

    Such a split or duplicated block cannot be edited as one unit.
    """
    name = re.escape(f"mcp_servers.{server_id}")
    pattern = re.compile(
        LINE_START + r"[ \t]*\[{1,2}\s*" + name + r"\s*[.\]]", re.MULTILINE
    )
    return any(
        not (span[0] <= m.start() < span[1])
        and not in_multiline_string(text, m.start())
        for m in pattern.finditer(text)
    )


def misspelled_header_present(text: str, server_id: str) -> bool:
    """True iff a table header names this id in a non-canonical spelling.

    TOML lets ``[mcp_servers."<id>".env]`` or ``[ mcp_servers . <id> ]``
    name the same table as the canonical ``[mcp_servers.<id>.env]``, but
    every lookup here matches the canonical spelling only; an edit would then
    add a second copy of a table or leave an orphan behind, so a file holding
    such a header is not edited at all.
    """
    k = re.escape(server_id)
    any_spelling = re.compile(
        LINE_START + r"[ \t]*\[\[?\s*mcp_servers\s*\.\s*"
        r"(?:" + k + r"|\"" + k + r"\"|'" + k + r"')\s*[.\]]",
        re.MULTILINE,
    )
    canonical = _sub_header_re(server_id)
    for m in any_spelling.finditer(text):
        line = text[m.start() : _line_end(text, m.start())].strip()
        if not canonical.match(line) and not in_multiline_string(text, m.start()):
            return True
    return False


def _key_line_re(key: str) -> re.Pattern[str]:
    """A ``key = …`` line for ``key``, bare or quoted."""
    k = re.escape(key)
    return re.compile(r"^\s*(?:" + k + r"|\"" + k + r"\"|'" + k + r"')\s*=")


def main_key_line(lines: list[str], server_id: str, key: str) -> int | None:
    """Index of the ``key = …`` line of the ``[mcp_servers.<id>]`` table.

    Only the table's own lines count: a key of the same name in one of its
    sub-tables (``[mcp_servers.<id>.env]``) or before the header does not.
    """
    header = _sub_header_re(server_id, "")
    key_re = _key_line_re(key)
    in_main = False
    for index, raw in enumerate(lines):
        line = raw.strip()
        if line.startswith("["):
            in_main = header.match(line) is not None
        elif in_main and key_re.match(raw):
            return index
    return None


#: The one-character escapes of a TOML basic string. ``\b`` and ``\f``
#: decode to control characters, so a value holding one is not read as
#: printable text.
_TOML_UNESCAPE = {
    "\\": "\\",
    '"': '"',
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
}

#: Hex digits after ``\u`` / ``\U``. ``mureo setup codex`` writes ``command``
#: with ``json.dumps``, which spells a non-ASCII path character this way.
_TOML_UNICODE_ESCAPE = {"u": 4, "U": 8}

_LAST_CODE_POINT = 0x10FFFF


def _escaped_char(digits: str, width: int) -> str | None:
    r"""The character of a ``\uXXXX`` / ``\UXXXXXXXX`` escape, else ``None``.

    ``None`` for anything TOML does not accept there: too few digits, a
    non-hex digit, a surrogate or a value past the last code point.
    """
    if len(digits) != width or any(d not in string.hexdigits for d in digits):
        return None
    code = int(digits, 16)
    if code > _LAST_CODE_POINT or 0xD800 <= code <= 0xDFFF:
        return None
    return chr(code)


def _unescape_toml(value: str) -> str:
    """Decode the body of a TOML basic string — a single left-to-right scan.

    Chained ``str.replace`` calls are NOT a correct inverse: after ``\\\\``
    collapses to one backslash, a following ``n``/``t``/``"`` would be
    mis-read as an escape. A windows ``command`` like ``C:\\nina`` (rendered
    on disk as ``"C:\\\\nina"``) must round-trip back to ``C:\\nina``, not
    ``C:<newline>ina`` — otherwise the env-toggle re-render emits invalid
    TOML and Codex fails to parse the whole file. A scanner consumes the
    backslash and exactly one following char, so it is order-independent.
    A unicode escape is decoded too, so a path reads back as the string
    ``sys.executable`` holds.
    """
    out: list[str] = []
    i, n = 0, len(value)
    while i < n:
        ch = value[i]
        if ch == "\\" and i + 1 < n:
            nxt = value[i + 1]
            width = _TOML_UNICODE_ESCAPE.get(nxt, 0)
            char = _escaped_char(value[i + 2 : i + 2 + width], width) if width else None
            if char is not None:
                out.append(char)
                i += 2 + width
                continue
            out.append(_TOML_UNESCAPE.get(nxt, "\\" + nxt))
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def toml_string_value(token: str) -> str:
    """Decode one :data:`STRING_TOKEN` match (basic or literal string)."""
    if token.startswith("'"):
        return token[1:-1]
    return _unescape_toml(token[1:-1])


def env_section(lines: list[str], server_id: str) -> tuple[int, int] | None:
    """``(header index, end index)`` of the ``.env`` sub-table in ``lines``."""
    header = _sub_header_re(server_id, r"\.env")
    for i, raw in enumerate(lines):
        if header.match(raw.strip()):
            rest = range(i + 1, len(lines))
            end = next((j for j in rest if lines[j].strip().startswith("[")), None)
            return i, len(lines) if end is None else end
    return None


def inline_env_line(lines: list[str]) -> str | None:
    """The main table's inline ``env = { … }`` line, if it has one."""
    env_key = _key_line_re("env")
    for raw in lines[1:]:
        if raw.strip().startswith("["):
            return None
        if env_key.match(raw):
            return raw
    return None


def inline_env_has(line: str, key: str) -> bool:
    """True iff the inline ``env = { … }`` line sets ``key``."""
    k = re.escape(key)
    pattern = r"[{,]\s*(?:" + k + r"|\"" + k + r"\"|'" + k + r"')\s*="
    return re.search(pattern, line) is not None


def set_env_lines(lines: list[str], server_id: str, env_var: str) -> list[str] | None:
    """``lines`` with ``env_var = "1"`` in the env sub-table; ``None`` if set.

    An existing key line is replaced; a new key goes after the last key
    line of the sub-table; with no sub-table one is appended to the block.
    The caller has already refused an inline ``env = { … }``.
    """
    new_line = f'{env_var} = "1"\n'
    section = env_section(lines, server_id)
    if section is None:
        last = lines[-1] if lines[-1].endswith("\n") else lines[-1] + "\n"
        added = ["\n", f"[mcp_servers.{server_id}.env]\n", new_line]
        return [*lines[:-1], last, *added]
    start, end = section
    key_re = _key_line_re(env_var)
    hit = next((i for i in range(start + 1, end) if key_re.match(lines[i])), None)
    if hit is not None:
        if _VALUE_ONE_RE.search(lines[hit]):
            return None
        ending = new_line if lines[hit].endswith("\n") else new_line.rstrip("\n")
        return [*lines[:hit], ending, *lines[hit + 1 :]]
    last_key = max(
        (i for i in range(start + 1, end) if _is_content(lines[i])), default=start
    )
    anchor = lines[last_key]
    anchor = anchor if anchor.endswith("\n") else anchor + "\n"
    return [*lines[:last_key], anchor, new_line, *lines[last_key + 1 :]]


def unset_env_lines(lines: list[str], server_id: str, env_var: str) -> list[str] | None:
    """``lines`` without the env sub-table's ``env_var`` line; ``None`` if absent.

    A sub-table left with no key loses its header line and one blank line
    before it, so no empty table remains.
    """
    section = env_section(lines, server_id)
    if section is None:
        return None
    start, end = section
    key_re = _key_line_re(env_var)
    hit = next((i for i in range(start + 1, end) if key_re.match(lines[i])), None)
    if hit is None:
        return None
    rest = [*lines[:hit], *lines[hit + 1 :]]
    if any(_is_content(rest[i]) for i in range(start + 1, end - 1)):
        return rest
    drop_from = start - 1 if start > 0 and not rest[start - 1].strip() else start
    return [*rest[:drop_from], *rest[start + 1 :]]


def expressible(block_text: str, server_id: str, env: Mapping[str, str]) -> bool:
    """True iff replacing the block by a rendered region loses nothing.

    Only the header, ``command``, a string ``args`` array, the ``.env``
    header and string env keys that the new block also sets are allowed;
    no comments, no other key or sub-table.
    """
    headers = {
        f"[mcp_servers.{server_id}]": "main",
        f"[mcp_servers.{server_id}.env]": "env",
    }
    section = ""
    for raw in block_text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line in headers:
            section = headers[line]
            continue
        env_line = ENV_LINE_RE.match(line) if section == "env" else None
        if env_line and not env_line.group("comment") and env_line.group("key") in env:
            continue
        if section == "main" and (COMMAND_RE.match(line) or _ARGS_LINE_RE.match(line)):
            continue
        return False
    return True
