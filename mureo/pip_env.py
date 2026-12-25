"""UTF-8 environment for pip subprocess invocations (Windows cp932 safety).

Every pip / ensurepip subprocess mureo spawns must force its child stdio to
UTF-8. On Windows a child Python defaults its stdout/stderr encoding to the
active console code page — cp932 on a Japanese Windows. pip's rich-rendered
``--report -`` JSON and install logs can contain characters outside cp932
(e.g. ``U+00B7`` MIDDLE DOT), so the child raises ``UnicodeEncodeError`` and
exits *before* emitting any output. Decoding our side as UTF-8 (done at each
call site) is necessary but not sufficient — the child must also ENCODE as
UTF-8. ``PYTHONIOENCODING`` + ``PYTHONUTF8`` force that regardless of the code
page, and are a no-op on macOS/Linux (already UTF-8).

Scope: this is for the pip / ensurepip subprocesses only. The pipx / npm
installer in ``mureo.providers.installer`` deliberately runs WITHOUT a custom
``env`` (its docstring explains the anti-tampering reason, and it emits no rich
``--report`` JSON), so it must NOT adopt this helper.

Both pip callers (``mureo upgrade`` and the configure UI's one-click upgrade)
also take their commands from here (``pip_self_upgrade_cmd`` for the pip
self-upgrade that runs first, ``pip_install_cmd`` for the package install),
so each argv is defined once.

Every pip / ensurepip command is run by ``run_pip_subprocess``, which starts
it in a fresh empty directory. ``python -m`` puts the working directory first
on ``sys.path``, and both callers run from whatever directory they were
started in, so a ``pip`` or ``ensurepip`` package there, or a module either of
them imports, would be imported instead of the venv's own.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from typing import Any


def pip_subprocess_env() -> dict[str, str]:
    """Return a copy of ``os.environ`` with child stdio forced to UTF-8.

    See the module docstring for why both variables are set: cp932 cannot
    encode every character pip emits, so the child Python must be told to use
    UTF-8 for its standard streams or it crashes on a Japanese Windows. The
    ``:replace`` error handler is belt-and-suspenders — the encoding goal is
    "the child never dies emitting output", so an unrepresentable byte degrades
    to U+FFFD rather than raising (mirroring the ``errors="replace"`` we already
    decode with on the parent side).
    """
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8:replace"
    env["PYTHONUTF8"] = "1"
    return env


def run_pip_subprocess(
    cmd: list[str], **kwargs: Any
) -> subprocess.CompletedProcess[Any]:
    """Run one pip / ensurepip command from a fresh empty directory with UTF-8 stdio.

    ``-m``, and every ``-c`` child pip or ensurepip starts itself, puts the
    working directory first on ``sys.path``. ``mureo upgrade`` and the
    configure server run from whatever directory they were started in, so
    the child starts in an empty directory of its own instead; the processes
    pip and ensurepip start inherit it. pip is only ever given package names
    here, never relative paths, so the directory does not change what is
    installed.

    ``env`` is ``pip_subprocess_env()`` (see the module docstring for why the
    child must encode its stdio as UTF-8) and the exit code is never checked.
    Callers pass only what differs between them (``capture_output``,
    ``text``, ``encoding``, ``errors``, ``timeout``). An ``OSError`` from
    creating the directory is raised from this call, as one from starting
    the process is.
    """
    with tempfile.TemporaryDirectory(
        prefix="mureo-pip-", ignore_cleanup_errors=True
    ) as empty:
        return subprocess.run(  # noqa: S603 — fixed argv, no shell, trusted exe
            cmd, cwd=empty, env=pip_subprocess_env(), check=False, **kwargs
        )


def pip_self_upgrade_cmd() -> list[str]:
    """Return the ``pip install --upgrade pip`` command for this venv.

    pip < 26.2.2 always loads its vendored certifi, ignoring the OS trust
    store, so the pip that resolves an upgrade must itself be current first
    (#910). ``sys.executable`` pins the command to the running venv.
    """
    return [sys.executable, "-m", "pip", "install", "--upgrade", "pip"]


def pip_install_cmd(targets: list[str]) -> list[str]:
    """Return the ``pip install --upgrade -- <targets>`` command for this venv.

    The ``--`` sentinel keeps a target from being read as a pip option, so a
    hostile name can never be parsed as a flag.
    """
    return [sys.executable, "-m", "pip", "install", "--upgrade", "--", *targets]


__all__ = [
    "pip_install_cmd",
    "pip_self_upgrade_cmd",
    "pip_subprocess_env",
    "run_pip_subprocess",
]
