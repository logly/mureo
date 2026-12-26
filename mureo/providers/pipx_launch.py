"""How a pipx-installed official provider is started, and the forms it replaced.

An AI host starts a stdio MCP server in the folder it was opened in. When
that server is ``pipx run …``, pipx reads that folder: without ``--spec``,
``pipx run NAME`` runs a file called NAME found there instead of the
package, and with ``--spec`` it still runs
``__pypackages__/<X.Y>/lib/bin/<app>`` from there, and depending on its
version starts the venv's Python there (which imports a ``sysconfig.py``
found there) and, with no cached venv, imports a ``json.py`` or a ``pip/``
package found there.

So the entry starts the interpreter mureo runs on, which changes to its own
installation folder (``sys.prefix``) and only then starts pipx there.
:func:`pipx_run_entry` builds that entry; :class:`PipxApp` also recognises
the exact forms earlier releases wrote, so a registration they left can be
rewritten to it.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Final

#: Placeholder for the interpreter in a released form (any absolute path).
PYTHON: Final = "<python>"

#: The program the entry's interpreter runs before pipx (``-I -c``).
#:
#: - ``os.chdir(sys.prefix)``: the installation or venv root of this
#:   interpreter, owned by the user or the system rather than by the opened
#:   project. Not the temp directory, which other local users can write to.
#: - POSIX: ``os.execvp`` replaces the process, so the host's pipes and
#:   signals reach pipx and the server as before.
#: - Windows (``os.name == 'nt'``): exec there starts a new process and ends
#:   this one, which the host would read as the server exiting, so pipx is
#:   run as a child and its exit code returned. ``shutil.which`` finds it on
#:   PATH with the PATHEXT suffixes, as a shell would; CreateProcess alone
#:   adds only ``.exe`` and looks in the interpreter's own folder and the
#:   system folders before PATH.
#: - Single quotes only, no double quote or backslash: the JSON and TOML
#:   writers and the ``claude`` CLI carry the line unchanged.
#: - Standard library only; ``-I`` keeps the working directory, the user
#:   site-packages and ``PYTHON*`` variables off this program's own import
#:   path (on 3.13+, ``-c`` imports ``linecache`` before the program), while
#:   pipx and the server still inherit the whole environment.
PROGRAM: Final = (
    "import os,sys;os.chdir(sys.prefix);a=sys.argv[1:];"
    "os.execvp(a[0],a) if os.name!='nt' "
    "else sys.exit(__import__('subprocess').call("
    "[__import__('shutil').which(a[0]) or a[0],*a[1:]]))"
)


def pipx_run_entry(python: str, spec: str, app: str) -> dict[str, Any]:
    """``{"command", "args"}`` starting ``app`` of ``spec`` through ``python``.

    ``python`` is both the interpreter that runs :data:`PROGRAM` and the one
    pipx builds the app's venv with (``--python``).
    """
    return {
        "command": python,
        "args": [
            "-I",
            "-c",
            PROGRAM,
            "pipx",
            "run",
            "--python",
            python,
            "--spec",
            spec,
            app,
        ],
    }


def _matched_python(entry: object, released: tuple[str, ...]) -> str | None:
    """The interpreter of ``entry`` when it is ``pipx`` + exactly ``released``."""
    if not isinstance(entry, dict) or entry.get("command") != "pipx":
        return None
    args = entry.get("args")
    if not isinstance(args, list) or len(args) != len(released):
        return None
    python: str | None = None
    for value, expected in zip(args, released, strict=True):
        if expected == PYTHON and _is_interpreter_path(value):
            python = value
        elif value != expected:
            return None
    return python


def _is_interpreter_path(value: object) -> bool:
    """Whether ``value`` can become the entry's ``command``.

    It is started directly rather than looked up, so a bare name or a
    relative path would resolve against the folder the host is opened in;
    a control character would make it a different file than it reads as.
    """
    return (
        isinstance(value, str)
        and bool(value)
        and os.path.isabs(value)
        and value.isprintable()
    )


@dataclass(frozen=True)
class PipxApp:
    """A provider started through ``pipx run``: package spec and console script.

    ``released`` lists the ``args`` of every form an earlier release wrote
    (with ``command`` ``pipx``), :data:`PYTHON` standing for the interpreter.
    """

    spec: str
    app: str
    released: tuple[tuple[str, ...], ...] = ()

    def entry(self, python: str) -> dict[str, Any]:
        """This release's ``{"command", "args"}`` for ``python``."""
        return pipx_run_entry(python, self.spec, self.app)

    def released_python(self, entry: object) -> str | None:
        """The interpreter ``entry`` names when it is exactly a released form.

        ``None`` for anything else: an operator's own command, extra
        arguments, an absolute path to pipx, this release's form, an
        interpreter that is not an absolute path of printable characters.
        """
        for released in self.released:
            python = _matched_python(entry, released)
            if python is not None:
                return python
        return None


__all__ = ["PROGRAM", "PYTHON", "PipxApp", "pipx_run_entry"]
