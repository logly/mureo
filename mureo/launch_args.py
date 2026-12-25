"""The interpreter arguments every launch of mureo by another program uses.

An AI host starts the mureo MCP server as ``<python> <args>``, and the
configure UI restarts itself and opens its file picker the same way. The
host chooses the working directory: Claude Code and Codex use the project
folder they were opened in. ``-m`` and ``-c`` put that directory first on
``sys.path``, so a ``mureo`` package there, or a file named like a module
the server imports (``asyncio.py``, ``yaml.py``, ``typing.py``), would be
imported in place of the installed one. Keeping the directory off the path
takes one of two forms:

- Python 3.11+: ``-P``, which never adds the entry. Removing it from inside
  a ``-c`` program would be too late there, because Python 3.13+ imports
  ``linecache`` after adding the entry and before the program's first line.
- Python 3.10, which has no ``-P``: a ``-c`` program whose first statement,
  after the built-in ``sys``, drops the empty entries. 3.10 imports nothing
  between adding the entry and running the program.

``-I`` is not used: it also drops the user site-packages a
``pip install --user`` install lives in.

The 3.10 MCP program is written into JSON and TOML host configs, so it is a
single line without quote characters or backslashes, which every config
format stores as is.

Every function returns a new list, so no caller can change another's
arguments. Imports nothing from mureo: the modules that write host configs
and the ones that start processes both use it.
"""

from __future__ import annotations

import sys

#: First Python with ``-P`` ("do not prepend the working directory").
SAFE_PATH_FLAG_SINCE: tuple[int, int] = (3, 11)

#: The arguments of an MCP registration written before ``-P`` was added.
LEGACY_MCP_SERVER_ARGS: tuple[str, ...] = ("-m", "mureo.mcp")

# Drops every empty ``sys.path`` entry (the working directory under ``-c``).
_DROP_WORKING_DIRECTORY = "import sys; sys.path[:] = [p for p in sys.path if p]"

# Host configs hold this text, and ``is_stale_mcp_server_args`` recognises a
# registration by it: a changed program keeps the old text listed there.
_MCP_SERVER_PROGRAM = (
    _DROP_WORKING_DIRECTORY + "; from mureo.mcp.__main__ import run; run()"
)

# ``sys.argv[0]`` is ``-c`` under ``-c``; the usage text names the command.
_CLI_PROGRAM = (
    _DROP_WORKING_DIRECTORY
    + "; sys.argv[0] = 'mureo'; from mureo.__main__ import app; app()"
)


def _has_safe_path_flag() -> bool:
    return sys.version_info >= SAFE_PATH_FLAG_SINCE


def safe_path_flags() -> list[str]:
    """``["-P"]`` on Python 3.11+, ``[]`` on 3.10."""
    return ["-P"] if _has_safe_path_flag() else []


def mcp_server_args() -> list[str]:
    """The arguments that start the mureo MCP server after the interpreter."""
    if _has_safe_path_flag():
        return ["-P", *LEGACY_MCP_SERVER_ARGS]
    return ["-c", _MCP_SERVER_PROGRAM]


def cli_args() -> list[str]:
    """The arguments that run the ``mureo`` CLI after the interpreter."""
    if _has_safe_path_flag():
        return ["-P", "-m", "mureo"]
    return ["-c", _CLI_PROGRAM]


def is_stale_mcp_server_args(args: object) -> bool:
    """True for arguments mureo registered that this interpreter must not keep.

    That is the legacy pair, and either current form once the interpreter at
    the registered path has changed version: the 3.10 ``-c`` program under
    3.11+ (3.13+ would import ``linecache`` from the working directory before
    the program runs), and ``-P`` under 3.10 (which rejects the option).
    Arguments mureo never wrote are not stale: an operator chose them.
    """
    if not isinstance(args, (list, tuple)):
        return False
    found = tuple(args)
    written = (
        LEGACY_MCP_SERVER_ARGS,
        ("-P", *LEGACY_MCP_SERVER_ARGS),
        ("-c", _MCP_SERVER_PROGRAM),
    )
    return found in written and found != tuple(mcp_server_args())


__all__ = [
    "LEGACY_MCP_SERVER_ARGS",
    "SAFE_PATH_FLAG_SINCE",
    "cli_args",
    "is_stale_mcp_server_args",
    "mcp_server_args",
    "safe_path_flags",
]
