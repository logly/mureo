"""Every launch of the mureo server or CLI takes its arguments from one place.

A hand-written ``["-m", "mureo.mcp"]`` or ``["-m", "mureo"]`` in a writer or
a process start would import from the working directory again (see
:mod:`mureo.launch_args`). The literals are found in the syntax tree, as
adjacent elements of a list or tuple display, so prose such as
``python -m mureo.mcp`` in a docstring does not count.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import mureo

pytestmark = pytest.mark.unit

_PACKAGE_ROOT = Path(mureo.__file__).resolve().parent

_MODULES = frozenset({"mureo", "mureo.mcp"})

#: Files that may spell the arguments out, and why.
_ALLOWED: dict[str, str] = {
    # The one owner of the launch arguments.
    "launch_args.py": "defines them",
    # Registers bare ``python`` from PATH, whose version is unknown, for a
    # workspace folder the demo itself creates.
    "demo/installer.py": "demo workspace",
    # (``desktop_installer.py`` renders ``mcp_server_args()`` into a shell
    # wrapper; it holds no argv literal.)
    # The service manager chooses the working directory (the filesystem
    # root, the home directory or the system directory), never a folder an
    # AI host was opened in.
    "web/service/_common.py": "service units",
}


def _argv_literals(tree: ast.AST) -> list[int]:
    """Line numbers of list/tuple displays holding ``"-m", "mureo[.mcp]"``."""
    found: list[int] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.List, ast.Tuple)):
            continue
        values = [
            elt.value if isinstance(elt, ast.Constant) else None for elt in node.elts
        ]
        if any(
            first == "-m" and second in _MODULES
            for first, second in zip(values, values[1:], strict=False)
        ):
            found.append(node.lineno)
    return found


def _offenders() -> dict[str, list[int]]:
    offenders: dict[str, list[int]] = {}
    for path in sorted(_PACKAGE_ROOT.rglob("*.py")):
        relative = path.relative_to(_PACKAGE_ROOT).as_posix()
        if relative in _ALLOWED:
            continue
        lines = _argv_literals(ast.parse(path.read_text(encoding="utf-8")))
        if lines:
            offenders[relative] = lines
    return offenders


def test_no_module_spells_out_the_launch_arguments() -> None:
    assert _offenders() == {}


def test_every_allowed_file_still_needs_its_exemption() -> None:
    """An exemption whose literal is gone would hide a new one later."""
    for relative in _ALLOWED:
        source = (_PACKAGE_ROOT / relative).read_text(encoding="utf-8")
        assert _argv_literals(ast.parse(source)), relative


def test_the_scan_sees_a_literal_and_ignores_prose() -> None:
    tree = ast.parse(
        '"""Run python -m mureo.mcp."""\n'
        'a = ["-m", "mureo.mcp"]\n'
        'b = (sys.executable, "-m", "mureo", "configure")\n'
        'c = ["-m", "pip"]\n'
        'd = "-m mureo"\n'
    )
    assert _argv_literals(tree) == [2, 3]
