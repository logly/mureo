"""Untagged ``[mcp_servers.<id>]`` tables in the Codex ``config.toml``.

``codex mcp add`` / ``codex mcp remove`` re-serialise the whole
``mcp_servers`` table: they drop the tag comments mureo wraps its blocks in,
can leave one marker after an unrelated block, and rewrite strings holding a
backslash or a double quote as TOML literal strings. An operator may also
write a table by hand. Such a table is found by its header, edited only line
by line, and refused when it holds anything an edit could not keep intact.
Every write test compares the whole resulting file.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from mureo.web import codex_mcp as cx
from mureo.web import codex_table as ct

if TYPE_CHECKING:
    from pathlib import Path

# Files Codex CLI 0.160.0 produced.
_TAGGED_BEFORE_CODEX = """\
# user comment at top
model = "gpt-5"

# >>> mureo-mcp:mureo >>>
[mcp_servers.mureo]
command = "/usr/bin/true"
args = ["-m", "mureo.mcp"]

[mcp_servers.mureo.env]
MUREO_DISABLE_META_ADS = "1"
# <<< mureo-mcp:mureo <<<

# >>> mureo-mcp:other-server >>>
[mcp_servers.other-server]
command = "/usr/bin/true"
args = ["x"]
# <<< mureo-mcp:other-server <<<

# user comment before projects
[projects."/tmp/example"]
trust_level = "trusted"
"""

_REWRITTEN_BY_CODEX = """\
# user comment at top
model = "gpt-5"

[mcp_servers.mureo]
command = "/usr/bin/true"
args = ["-m", "mureo.mcp"]

[mcp_servers.mureo.env]
MUREO_DISABLE_META_ADS = "1"

[mcp_servers.other-server]
command = "/usr/bin/true"
args = ["x"]

[mcp_servers.probe-stdio]
command = "/usr/bin/true"
# <<< mureo-mcp:other-server <<<

# user comment before projects
[projects."/tmp/example"]
trust_level = "trusted"
"""

_LITERAL_STRINGS_BY_CODEX = """\
[mcp_servers.mureo]
command = 'C:\\Users\\A B\\venv\\Scripts\\python.exe'
args = ["-m", "mureo.mcp", 'say "hi"']

[mcp_servers.mureo.env]
MUREO_DISABLE_META_ADS = "1"
PATH_LIKE = 'C:\\x;D:\\y'
# <<< mureo-mcp:mureo <<<
"""

_MUREO_TABLES = """\
[mcp_servers.mureo]
command = "/usr/bin/true"
args = ["-m", "mureo.mcp"]

[mcp_servers.mureo.env]
MUREO_DISABLE_META_ADS = "1"
"""

_OTHER_TABLE = """\
[mcp_servers.other-server]
command = "/usr/bin/true"
args = ["x"]
"""

_META = 'MUREO_DISABLE_META_ADS = "1"\n'
_GOOGLE = 'MUREO_DISABLE_GOOGLE_ADS = "1"\n'
_STRAY_OTHER_END = "# <<< mureo-mcp:other-server <<<\n"


def _write(tmp_path: Path, text: str) -> Path:
    cfg = tmp_path / ".codex" / "config.toml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(text, encoding="utf-8")
    return cfg


def _read(cfg: Path) -> str:
    return cfg.read_text(encoding="utf-8")


def _set(cfg: Path) -> bool:
    return cx.set_mureo_disable_env_codex(cfg, "MUREO_DISABLE_GOOGLE_ADS")


def _unset(cfg: Path, var: str = "MUREO_DISABLE_GOOGLE_ADS") -> bool:
    return cx.unset_mureo_disable_env_codex(cfg, var)


def _assert_refused(cfg: Path, action: object) -> None:
    before = _read(cfg)
    with pytest.raises(cx.CodexConfigConflictError, match="could not be edited"):
        action()  # type: ignore[operator]
    assert _read(cfg) == before


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_tagged_fixture_reads(tmp_path: Path) -> None:
    cfg = _write(tmp_path, _TAGGED_BEFORE_CODEX)
    assert cx.installed_codex_server_ids(cfg) == {"mureo", "other-server"}
    assert cx.read_codex_server_env(cfg, "mureo") == {"MUREO_DISABLE_META_ADS": "1"}


@pytest.mark.unit
def test_rewritten_fixture_reads(tmp_path: Path) -> None:
    cfg = _write(tmp_path, _REWRITTEN_BY_CODEX)
    assert cx.is_codex_server_installed(cfg, "mureo") is True
    assert cx.is_codex_server_installed(cfg, "other-server") is True
    assert cx.is_codex_server_installed(cfg, "absent") is False
    assert cx.installed_codex_server_ids(cfg) == {
        "mureo",
        "other-server",
        "probe-stdio",
    }
    assert cx.read_codex_server_env(cfg, "mureo") == {"MUREO_DISABLE_META_ADS": "1"}


@pytest.mark.unit
def test_literal_string_fixture_reads(tmp_path: Path) -> None:
    cfg = _write(tmp_path, _LITERAL_STRINGS_BY_CODEX)
    span = ct.table_span(_LITERAL_STRINGS_BY_CODEX, "mureo")
    assert span is not None
    block = cx._parse_region(_LITERAL_STRINGS_BY_CODEX[span[0] : span[1]], "mureo")
    assert block["command"] == r"C:\Users\A B\venv\Scripts\python.exe"
    assert block["args"] == ["-m", "mureo.mcp", 'say "hi"']
    assert cx.read_codex_server_env(cfg, "mureo") == {
        "MUREO_DISABLE_META_ADS": "1",
        "PATH_LIKE": r"C:\x;D:\y",
    }


@pytest.mark.unit
def test_span_stops_before_trailing_blank_and_next_table() -> None:
    span = ct.table_span(_REWRITTEN_BY_CODEX, "mureo")
    assert span is not None
    assert _REWRITTEN_BY_CODEX[span[0] : span[1]] == _MUREO_TABLES


@pytest.mark.unit
def test_header_with_trailing_comment_is_found(tmp_path: Path) -> None:
    text = (
        "[mcp_servers.mureo]  # pinned\n"
        'command = "/v/python"\n\n'
        "[mcp_servers.mureo.env] # flags\n" + _META
    )
    cfg = _write(tmp_path, text)
    assert cx.is_codex_server_installed(cfg, "mureo") is True
    assert cx.installed_codex_server_ids(cfg) == {"mureo"}
    assert cx.read_codex_server_env(cfg, "mureo") == {"MUREO_DISABLE_META_ADS": "1"}
    assert _set(cfg) is True
    assert _read(cfg) == text + _GOOGLE


@pytest.mark.unit
@pytest.mark.parametrize("quote", ['"""', "'''"])
def test_header_inside_multiline_string_is_not_a_table(
    tmp_path: Path, quote: str
) -> None:
    text = f'developer_instructions = {quote}\n[mcp_servers.mureo]\ncommand = "x"\n{quote}\n'
    cfg = _write(tmp_path, text)
    assert cx.is_codex_server_installed(cfg, "mureo") is False
    assert cx.installed_codex_server_ids(cfg) == set()
    assert cx.read_codex_server_env(cfg, "mureo") == {}
    assert _set(cfg) is False
    assert cx.remove_codex_mcp_block(cfg) is False
    assert _read(cfg) == text


@pytest.mark.unit
@pytest.mark.parametrize("quote", ['"""', "'''"])
def test_remove_leaves_a_multiline_string_holding_a_fake_header(
    tmp_path: Path, quote: str
) -> None:
    string = f'developer_instructions = {quote}\n[mcp_servers.mureo]\ncommand = "x"\n{quote}\n'
    real = '[mcp_servers.mureo]\ncommand = "/v/python"\nargs = ["-m", "mureo.mcp"]\n'
    cfg = _write(tmp_path, string + "\n" + real)
    assert cx.remove_codex_mcp_block(cfg) is True
    assert _read(cfg) == string + "\n"


@pytest.mark.unit
def test_crlf_file_is_found(tmp_path: Path) -> None:
    cfg = tmp_path / "config.toml"
    cfg.write_bytes(
        b'[mcp_servers.mureo]\r\ncommand = "c"\r\n\r\n'
        b'[mcp_servers.mureo.env]\r\nMUREO_DISABLE_GA4 = "1"\r\n'
    )
    assert cx.is_codex_server_installed(cfg, "mureo") is True
    assert cx.installed_codex_server_ids(cfg) == {"mureo"}
    assert cx.read_codex_server_env(cfg, "mureo") == {"MUREO_DISABLE_GA4": "1"}


@pytest.mark.unit
def test_similar_ids_are_not_the_block(tmp_path: Path) -> None:
    cfg = _write(
        tmp_path,
        '[mcp_servers.mureo2]\ncommand = "a"\n\n[mcp_servers.mureo.env]\nK = "v"\n',
    )
    assert cx.is_codex_server_installed(cfg, "mureo") is False
    assert cx.installed_codex_server_ids(cfg) == {"mureo2"}


@pytest.mark.unit
def test_inline_env_reads_as_empty(tmp_path: Path) -> None:
    cfg = _write(
        tmp_path,
        '[mcp_servers.mureo]\ncommand = "c"\nenv = { MUREO_DISABLE_META_ADS = "1" }\n',
    )
    assert cx.read_codex_server_env(cfg, "mureo") == {}


# ---------------------------------------------------------------------------
# The plain check
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(
    "line",
    [
        "",
        "# a comment",
        'command = "/v/python"',
        "command = 'C:\\v\\python.exe'",
        'command = "/v/python" # pinned',
        "startup_timeout_sec = 30",
        "tool_timeout_sec = 1.5",
        "enabled = false",
        "enabled = true",
        "args = []",
        'args = ["-m", \'say "hi"\', ]',
        "env = { A = \"x\", B = 'y' }",
        '"quoted-key" = "v"',
        "[mcp_servers.p.env]",
        "[mcp_servers.p.tools.search]  # note",
    ],
)
def test_plain_lines(line: str) -> None:
    assert ct.is_plain_block(f"[mcp_servers.p]\n{line}\n", "p") is True


@pytest.mark.unit
@pytest.mark.parametrize(
    "line",
    [
        'description = """one line"""',
        "description = '''one line'''",
        'description = """',
        "args = [",
        '  "continued",',
        "]",
        "env = {",
        'a.b = "c"',
        "x = { a = { b = 1 } }",
        "x = [1, 2]",
        "x = 1979-05-27",
        "[[mcp_servers.p.list]]",
        '[mcp_servers.p."quoted"]',
    ],
)
def test_not_plain_lines(line: str) -> None:
    assert ct.is_plain_block(f"[mcp_servers.p]\n{line}\n", "p") is False


@pytest.mark.unit
def test_split_block_is_detected() -> None:
    text = (
        '[mcp_servers.mureo]\ncommand = "c"\n\n'
        '[mcp_servers.other]\ncommand = "o"\n\n'
        "[mcp_servers.mureo.env]\n" + _META
    )
    span = ct.table_span(text, "mureo")
    assert span is not None
    assert ct.split_outside(text, span, "mureo") is True


# ---------------------------------------------------------------------------
# Env toggle on an untagged mureo table
# ---------------------------------------------------------------------------

_RICH_MUREO = """\
model = "gpt-5"

[mcp_servers.mureo]  # pinned interpreter
command = "/v/python" # pinned
args = ["-m", "mureo.mcp"]
startup_timeout_sec = 30
enabled = false
# operator note
cwd = 'C:\\work'

[mcp_servers.mureo.env]
PATH_LIKE = 'C:\\x;D:\\y'  # literal

[mcp_servers.mureo.tools.search]
approval = "never"

[projects."/u/app"]
trust_level = "trusted"
"""


@pytest.mark.unit
def test_toggle_keeps_every_other_byte_and_round_trips(tmp_path: Path) -> None:
    cfg = _write(tmp_path, _RICH_MUREO)
    literal = "PATH_LIKE = 'C:\\x;D:\\y'  # literal\n"
    assert _set(cfg) is True
    assert _read(cfg) == _RICH_MUREO.replace(literal, literal + _GOOGLE)
    assert _set(cfg) is False
    assert _unset(cfg) is True
    assert _read(cfg) == _RICH_MUREO
    assert _unset(cfg) is False


@pytest.mark.unit
def test_toggle_without_env_sub_table_round_trips(tmp_path: Path) -> None:
    text = (
        'model = "gpt-5"\n\n'
        '[mcp_servers.mureo]\ncommand = "/v/python"\nargs = ["-m", "mureo.mcp"]\n\n'
        '[projects."/u/app"]\ntrust_level = "trusted"\n'
    )
    args = 'args = ["-m", "mureo.mcp"]\n'
    cfg = _write(tmp_path, text)
    assert _set(cfg) is True
    assert _read(cfg) == text.replace(
        args, args + "\n[mcp_servers.mureo.env]\n" + _GOOGLE
    )
    assert _unset(cfg) is True
    assert _read(cfg) == text


@pytest.mark.unit
def test_set_replaces_another_value_and_skips_literal_one(tmp_path: Path) -> None:
    text = (
        '[mcp_servers.mureo]\ncommand = "c"\n\n[mcp_servers.mureo.env]\n'
        'MUREO_DISABLE_GOOGLE_ADS = "0"\n'
        "MUREO_DISABLE_META_ADS = '1'\n"
    )
    cfg = _write(tmp_path, text)
    assert _set(cfg) is True
    assert _read(cfg) == text.replace('ADS = "0"\n', 'ADS = "1"\n')
    before = _read(cfg)
    assert cx.set_mureo_disable_env_codex(cfg, "MUREO_DISABLE_META_ADS") is False
    assert _read(cfg) == before


@pytest.mark.unit
def test_set_on_table_at_eof_without_newline(tmp_path: Path) -> None:
    cfg = _write(tmp_path, '[mcp_servers.mureo]\ncommand = "c"')
    assert _set(cfg) is True
    assert _read(cfg) == (
        '[mcp_servers.mureo]\ncommand = "c"\n\n[mcp_servers.mureo.env]\n' + _GOOGLE
    )


@pytest.mark.unit
def test_toggle_on_rewritten_fixture(tmp_path: Path) -> None:
    cfg = _write(tmp_path, _REWRITTEN_BY_CODEX)
    assert _set(cfg) is True
    assert _read(cfg) == _REWRITTEN_BY_CODEX.replace(_META, _META + _GOOGLE)
    cfg = _write(tmp_path, _REWRITTEN_BY_CODEX)
    assert _unset(cfg, "MUREO_DISABLE_META_ADS") is True
    assert _read(cfg) == _REWRITTEN_BY_CODEX.replace(
        "\n[mcp_servers.mureo.env]\n" + _META, ""
    )


@pytest.mark.unit
def test_toggle_on_literal_string_fixture(tmp_path: Path) -> None:
    cfg = _write(tmp_path, _LITERAL_STRINGS_BY_CODEX)
    literal = "PATH_LIKE = 'C:\\x;D:\\y'\n"
    assert _set(cfg) is True
    assert _read(cfg) == _LITERAL_STRINGS_BY_CODEX.replace(literal, literal + _GOOGLE)
    assert _unset(cfg) is True
    assert _read(cfg) == _LITERAL_STRINGS_BY_CODEX


@pytest.mark.unit
def test_toggle_before_a_table_whose_key_holds_brackets(tmp_path: Path) -> None:
    args = 'args = ["-m", "mureo.mcp"]\n'
    text = (
        '[mcp_servers.mureo]\ncommand = "/v/python"\n' + args + "\n"
        '[projects."/u/app/[id]"]\ntrust_level = "trusted"\n'
    )
    cfg = _write(tmp_path, text)
    assert _set(cfg) is True
    assert _read(cfg) == text.replace(
        args, args + "\n[mcp_servers.mureo.env]\n" + _GOOGLE
    )


@pytest.mark.unit
def test_inline_env_is_refused_where_it_would_change(tmp_path: Path) -> None:
    text = (
        '[mcp_servers.mureo]\ncommand = "/v/python"\n'
        'env = { MUREO_DISABLE_META_ADS = "1", A = "x" }\n'
    )
    cfg = _write(tmp_path, text)
    _assert_refused(cfg, lambda: _set(cfg))
    _assert_refused(cfg, lambda: _unset(cfg, "MUREO_DISABLE_META_ADS"))
    assert _unset(cfg) is False
    assert _read(cfg) == text


@pytest.mark.unit
@pytest.mark.parametrize(
    "body",
    [
        'args = [\n  "-m",\n  "mureo.mcp",\n]\n',
        'description = """\nmulti\n"""\n',
    ],
)
def test_not_plain_table_is_refused_for_every_write(tmp_path: Path, body: str) -> None:
    cfg = _write(tmp_path, '[mcp_servers.mureo]\ncommand = "/v/python"\n' + body)
    assert cx.is_codex_server_installed(cfg, "mureo") is True
    _assert_refused(cfg, lambda: _set(cfg))
    _assert_refused(cfg, lambda: _unset(cfg))
    _assert_refused(cfg, lambda: cx.remove_codex_mcp_block(cfg))


@pytest.mark.unit
def test_split_table_is_refused(tmp_path: Path) -> None:
    cfg = _write(
        tmp_path,
        '[mcp_servers.mureo]\ncommand = "c"\n\n'
        '[mcp_servers.other]\ncommand = "o"\n\n'
        "[mcp_servers.mureo.env]\n" + _META,
    )
    _assert_refused(cfg, lambda: _set(cfg))
    _assert_refused(cfg, lambda: _unset(cfg, "MUREO_DISABLE_META_ADS"))
    _assert_refused(cfg, lambda: cx.remove_codex_mcp_block(cfg))


# ---------------------------------------------------------------------------
# Remove
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_remove_on_rewritten_fixture(tmp_path: Path) -> None:
    cfg = _write(tmp_path, _REWRITTEN_BY_CODEX)
    assert cx.remove_codex_mcp_block(cfg) is True
    assert _read(cfg) == _REWRITTEN_BY_CODEX.replace(_MUREO_TABLES + "\n", "")
    cfg = _write(tmp_path, _REWRITTEN_BY_CODEX)
    assert cx.remove_codex_server_block(cfg, "other-server") is True
    assert _read(cfg) == _REWRITTEN_BY_CODEX.replace(_OTHER_TABLE + "\n", "").replace(
        _STRAY_OTHER_END, ""
    )
    assert cx.remove_codex_server_block(cfg, "other-server") is False


@pytest.mark.unit
def test_remove_before_a_table_whose_key_holds_hash(tmp_path: Path) -> None:
    project = '[projects."/u/C#/app"]\ntrust_level = "trusted"\n'
    mureo = '[mcp_servers.mureo]\ncommand = "/v/python"\nargs = ["-m", "mureo.mcp"]\n'
    cfg = _write(tmp_path, 'model = "gpt-5"\n\n' + mureo + "\n" + project)
    assert cx.remove_codex_mcp_block(cfg) is True
    assert _read(cfg) == 'model = "gpt-5"\n\n' + project


@pytest.mark.unit
def test_remove_before_tables_whose_keys_hold_hash(tmp_path: Path) -> None:
    rest = '[[hooks."a#b"]]\nrun = "x"\n\n[profiles."gpt#5"]\nmodel = "gpt-5"\n'
    provider = '[mcp_servers.p]\ncommand = "uvx"\nargs = ["p"]\n'
    cfg = _write(tmp_path, 'approval_policy = "never"\n\n' + provider + "\n" + rest)
    assert cx.remove_codex_server_block(cfg, "p") is True
    assert _read(cfg) == 'approval_policy = "never"\n\n' + rest


# ---------------------------------------------------------------------------
# Install
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_install_retags_an_expressible_table_in_place(tmp_path: Path) -> None:
    cfg = _write(tmp_path, _REWRITTEN_BY_CODEX)
    block = {"command": "/usr/bin/true", "args": ["x"]}
    region = cx._render_region("other-server", block)
    assert cx.install_codex_server_block(cfg, "other-server", block) is True
    assert _read(cfg) == _REWRITTEN_BY_CODEX.replace(_OTHER_TABLE, region).replace(
        _STRAY_OTHER_END + "\n# user", "\n# user"
    )
    assert cx.install_codex_server_block(cfg, "other-server", block) is False


@pytest.mark.unit
def test_install_mcp_block_leaves_an_untagged_mureo_table(tmp_path: Path) -> None:
    cfg = _write(tmp_path, _REWRITTEN_BY_CODEX)
    assert cx.install_codex_mcp_block(cfg, "python", ["-m", "mureo.mcp"]) is False
    assert _read(cfg) == _REWRITTEN_BY_CODEX


_HAND_PROVIDER = (
    'model = "gpt-5"\n\n'
    '[mcp_servers.google-ads-official]\ncommand = "uvx"\nargs = ["x"]\n\n'
    '[mcp_servers.google-ads-official.env]\nTOKEN = "secret"\n'
)


@pytest.mark.unit
def test_install_refuses_to_drop_an_env_key_it_would_not_write(
    tmp_path: Path,
) -> None:
    cfg = _write(tmp_path, _HAND_PROVIDER)
    block = {"command": "uvx", "args": ["x"]}
    _assert_refused(
        cfg, lambda: cx.install_codex_server_block(cfg, "google-ads-official", block)
    )


@pytest.mark.unit
def test_install_replaces_a_table_whose_keys_it_rewrites(tmp_path: Path) -> None:
    cfg = _write(tmp_path, _HAND_PROVIDER)
    block = {"command": "uvx", "args": ["x"], "env": {"TOKEN": "new"}}
    region = cx._render_region("google-ads-official", block)
    assert cx.install_codex_server_block(cfg, "google-ads-official", block) is True
    assert _read(cfg) == 'model = "gpt-5"\n\n' + region


@pytest.mark.unit
@pytest.mark.parametrize(
    "table",
    [
        '[mcp_servers.p]\n# note\ncommand = "old"\n',
        '[mcp_servers.p] # mine\ncommand = "old"\n',
        '[mcp_servers.p]\ncommand = "old"\nstartup_timeout_sec = 30\n',
        '[mcp_servers.p]\ncommand = "old"\n\n[mcp_servers.p.tools.x]\na = "b"\n',
    ],
)
def test_install_refuses_a_table_it_cannot_express(tmp_path: Path, table: str) -> None:
    cfg = _write(tmp_path, table)
    _assert_refused(
        cfg, lambda: cx.install_codex_server_block(cfg, "p", {"command": "new"})
    )


@pytest.mark.unit
def test_install_keeps_comments_that_trail_the_table(tmp_path: Path) -> None:
    rest = "\n# note about the next table\n# second line\n[other]\nx = 1\n"
    cfg = _write(tmp_path, '[mcp_servers.p]\ncommand = "old"\n' + rest)
    region = cx._render_region("p", {"command": "new", "args": []})
    assert cx.install_codex_server_block(cfg, "p", {"command": "new"}) is True
    assert _read(cfg) == region + rest
    assert cx.remove_codex_server_block(cfg, "p") is True
    assert _read(cfg) == rest


@pytest.mark.unit
def test_install_on_table_at_eof_without_newline(tmp_path: Path) -> None:
    cfg = _write(tmp_path, 'a = 1\n\n[mcp_servers.p]\ncommand = "old"')
    assert cx.install_codex_server_block(cfg, "p", {"command": "new"}) is True
    assert _read(cfg) == "a = 1\n\n" + cx._render_region(
        "p", {"command": "new", "args": []}
    )


@pytest.mark.unit
def test_duplicate_tagged_and_untagged_still_raises(tmp_path: Path) -> None:
    text = _TAGGED_BEFORE_CODEX + '\n[mcp_servers.mureo]\ncommand = "dup"\n'
    cfg = _write(tmp_path, text)
    with pytest.raises(cx.CodexConfigConflictError, match="more than once"):
        cx.install_codex_server_block(cfg, "mureo", {"command": "y", "args": []})
    assert _read(cfg) == text


# ---------------------------------------------------------------------------
# Header recognition around strings, a BOM, and other spellings
# ---------------------------------------------------------------------------

_REAL = '[mcp_servers.mureo]\ncommand = "/v/python"\nargs = ["-m", "mureo.mcp"]\n'

# Lines that hold a triple-quote token without leaving a multi-line string
# open, so the header after them is a real table.
_NOT_OPEN_STRINGS = [
    '# """\n',
    "x = \"'''\"\n",
    'notes = """\nit\'\'\'s\n"""\n',
    'x = """a \\""" b"""\n',
]


@pytest.mark.unit
@pytest.mark.parametrize("before", _NOT_OPEN_STRINGS)
def test_header_after_a_closed_or_quoted_triple_quote_is_found(
    tmp_path: Path, before: str
) -> None:
    text = before + "\n" + _REAL
    cfg = _write(tmp_path, text)
    assert cx.is_codex_server_installed(cfg, "mureo") is True
    assert cx.installed_codex_server_ids(cfg) == {"mureo"}
    assert cx.install_codex_mcp_block(cfg, "python", ["-m", "mureo.mcp"]) is False
    assert _read(cfg) == text


@pytest.mark.unit
def test_header_after_an_unterminated_triple_quote_is_string_content(
    tmp_path: Path,
) -> None:
    cfg = _write(tmp_path, 'notes = """\n' + _REAL)
    assert cx.is_codex_server_installed(cfg, "mureo") is False
    assert cx.installed_codex_server_ids(cfg) == set()


@pytest.mark.unit
def test_header_after_a_bom_is_found(tmp_path: Path) -> None:
    text = "\ufeff" + _REAL
    cfg = _write(tmp_path, text)
    assert cx.is_codex_server_installed(cfg, "mureo") is True
    assert cx.installed_codex_server_ids(cfg) == {"mureo"}
    assert cx.install_codex_mcp_block(cfg, "python", ["-m", "mureo.mcp"]) is False
    assert _read(cfg) == text
    assert _set(cfg) is True
    assert _read(cfg) == text + "\n[mcp_servers.mureo.env]\n" + _GOOGLE


_MISSPELLED = [
    '[mcp_servers.mureo]\ncommand = "c"\n\n[mcp_servers."mureo".env]\n' + _META,
    "[mcp_servers.mureo]\ncommand = \"c\"\n\n[mcp_servers.'mureo'.env]\n" + _META,
    '[mcp_servers.mureo]\ncommand = "c"\n\n[mcp_servers . mureo . env]\n' + _META,
    '[mcp_servers.mureo]\ncommand = "c"\n\n[ mcp_servers.mureo.env ]\n' + _META,
    '[mcp_servers."mureo"]\ncommand = "c"\n',
    '[mcp_servers . mureo]\ncommand = "c"\n',
    '[ mcp_servers.mureo ]\ncommand = "c"\n',
    _TAGGED_BEFORE_CODEX + '\n[mcp_servers."mureo".env]\nX = "1"\n',
]


@pytest.mark.unit
@pytest.mark.parametrize("text", _MISSPELLED)
def test_every_write_refuses_another_spelling_of_the_id(
    tmp_path: Path, text: str
) -> None:
    cfg = _write(tmp_path, text)
    block = {"command": "c", "args": []}
    for action in (
        lambda: _set(cfg),
        lambda: _unset(cfg, "MUREO_DISABLE_META_ADS"),
        lambda: cx.remove_codex_mcp_block(cfg),
        lambda: cx.install_codex_server_block(cfg, "mureo", block),
        lambda: cx.install_codex_mcp_block(cfg, "python", ["-m", "mureo.mcp"]),
    ):
        _assert_refused(cfg, action)


@pytest.mark.unit
def test_another_spelling_of_a_different_id_is_not_a_conflict(tmp_path: Path) -> None:
    text = _REAL + '\n[mcp_servers."mureo2".env]\nX = "1"\n'
    cfg = _write(tmp_path, text)
    assert _set(cfg) is True
    assert _read(cfg) == text.replace(
        _REAL, _REAL + "\n[mcp_servers.mureo.env]\n" + _GOOGLE
    )
