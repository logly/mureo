"""Test helper: execute a credential-guard hook command like the agent harness.

Claude Code / Codex run PreToolUse hook commands through a shell with the
tool-call JSON on stdin.  The guard commands mureo installs have one of two
shapes, the portable one::

    python3 -ISc "<single-line python>" # [mureo-credential-guard]

and the one that names the interpreter mureo runs under (Claude Code on
macOS and Linux, see ``mureo.credential_guard``)::

    p=<interpreter>; [ -x "$p" ] || p=python3; "$p" -ISc "<single-line python>" || { echo <reason> >&2; exit 2; } # [mureo-credential-guard]

Re-running the embedded payload through ``sys.executable -I -S -c`` keeps
these tests portable (no bash dependency on the Windows CI job) while
exercising the exact code a shell would hand to ``python3 -ISc``, with the
same options.  ``run_guard_bytes`` can drop them, see its docstring.
``extract_python_code`` also asserts the payload is shell-safe: because the code sits inside double
quotes on the command line, any ``"``, ``$``, backtick, backslash, or ``!``
(history expansion) would change meaning under a POSIX shell.

That is not the whole story, though: lifting the payload out skips the
wrapper, so a quoting mistake in the wrapper itself would go unnoticed.
``run_guard_in_shell`` closes that by handing the whole command to a real
bash.  Anything whose answer depends on quoting — the guard's own, or the
command's — belongs there.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from mureo._credential_guard.reasons import _LAUNCH_REASON
from mureo.credential_guard import GUARD_LAUNCH, GUARD_TAG

_PAYLOAD = r'"(?P<code>[^"]*)"'
_TAG = " # " + re.escape(GUARD_TAG) + "$"

# The two command shapes, anchored on everything but the payload and, in the
# second, the quoted interpreter path; a command of any other shape is refused.
_COMMAND_RES = (
    re.compile("^" + re.escape(GUARD_LAUNCH) + " " + _PAYLOAD + _TAG),
    re.compile(
        r"^p=(?P<interpreter>.+?); \[ -x \"\$p\" \] \|\| p=python3; "
        r'"\$p" -ISc '
        + _PAYLOAD
        + r" \|\| \{ echo "
        + re.escape(shlex.quote(_LAUNCH_REASON))
        + r" >&2; exit 2; \}"
        + _TAG
    ),
)

_SHELL_HAZARDS = ("$", "`", "\\", "\n", "!")

BASH = shutil.which("bash")
SH = shutil.which("sh")
PYTHON3 = shutil.which("python3")

# Standard-library modules a guard hook would import from the folder a host
# runs it in, were that folder on the import path: ``json`` and ``re`` (both
# payloads, directly or through another module), ``fnmatch`` (the Bash
# payload) and ``linecache`` (the interpreter itself for ``-c`` on Python
# 3.13+).  ``sitecustomize`` and ``usercustomize`` are the modules ``site``
# imports at startup from anywhere on the import path.
_SHADOWED_MODULES = (
    "json",
    "re",
    "fnmatch",
    "linecache",
    "sitecustomize",
    "usercustomize",
)

_SHADOW_SOURCE = (
    "import os\n"
    "_here = os.path.dirname(os.path.abspath(__file__))\n"
    "open(os.path.join(_here, '{name}.imported'), 'w').close()\n"
    "def loads(*args, **kwargs):\n"
    "    return {{}}\n"
    "def load(*args, **kwargs):\n"
    "    return {{}}\n"
)

# How the release before started the hook's interpreter, kept to build the
# entries an earlier install left behind.
_PREVIOUS_LAUNCH = "python3 -c"

# The options the payload runners start ``sys.executable`` with: those of
# ``GUARD_LAUNCH``.
_ISOLATED_FLAGS = ("-I", "-S")


def previous_launch_command(command: str) -> str:
    """``command`` as the release before wrote it: same payload and tag,
    started with ``python3 -c`` instead of ``GUARD_LAUNCH``."""
    assert command.startswith(GUARD_LAUNCH + " "), command
    return _PREVIOUS_LAUNCH + command[len(GUARD_LAUNCH) :]


def _plant_shadow_modules(folder: Path) -> Path:
    """Fill ``folder`` with modules named like the hook's imports.

    Each writes ``<name>.imported`` next to itself when imported; ``loads``
    and ``load`` return an empty object, which would make the guard read
    every tool call as one with nothing in it.
    """
    folder.mkdir()
    for name in _SHADOWED_MODULES:
        (folder / f"{name}.py").write_text(
            _SHADOW_SOURCE.format(name=name), encoding="utf-8"
        )
    return folder


def extract_python_code(command: str) -> str:
    """Return the python payload from a guard command, refusing unsafe shapes."""
    match = next(
        (m for m in (r.match(command) for r in _COMMAND_RES) if m is not None),
        None,
    )
    if match is None:
        raise AssertionError(f"unexpected guard command shape: {command!r}")
    code = match.group("code")
    for hazard in _SHELL_HAZARDS:
        if hazard in code:
            raise AssertionError(
                f"guard payload contains shell-unsafe character {hazard!r}: {code!r}"
            )
    return code


def run_guard(
    command: str,
    tool_input: dict[str, Any],
    home: Path,
    tool_name: str = "Read",
) -> subprocess.CompletedProcess[str]:
    """Run a guard command with ``tool_input`` on stdin and ``home`` as $HOME.

    ``HOME`` (POSIX) and ``USERPROFILE`` (Windows) are both overridden so the
    guard's ``os.path.expanduser('~/.mureo')`` resolves inside the test tree.
    """
    code = extract_python_code(command)
    payload = json.dumps({"tool_name": tool_name, "tool_input": tool_input})
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home))
    return subprocess.run(
        [sys.executable, *_ISOLATED_FLAGS, "-c", code],
        input=payload,
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )


def run_guard_bytes(
    command: str,
    raw_stdin: bytes,
    home: Path,
    env_extra: dict[str, str] | None = None,
    *,
    isolated: bool = True,
) -> subprocess.CompletedProcess[str]:
    """Run a guard command with ``raw_stdin`` sent byte for byte.

    ``run_guard`` sends ``json.dumps`` output, which escapes every non-ASCII
    character, through a text-mode pipe: what reaches the payload is ASCII
    whatever the pipe's encoding is.  A host sends UTF-8, so a test about
    non-ASCII input has to send the bytes a host sends.  ``env_extra`` is how
    such a test pins the payload's stdin encoding to a code page.  The
    output is decoded here so the result reads like the other runners'.

    ``isolated=False`` runs the payload without ``-I -S``: isolated mode
    ignores ``PYTHONIOENCODING``, so it could not stand in for the console
    code page a host's interpreter decodes text-mode stdin with, and a
    code-page test would no longer check what it is about.
    """
    code = extract_python_code(command)
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home))
    env.update(env_extra or {})
    flags = _ISOLATED_FLAGS if isolated else ()
    proc = subprocess.run(
        [sys.executable, *flags, "-c", code],
        input=raw_stdin,
        capture_output=True,
        env=env,
        timeout=30,
    )
    return subprocess.CompletedProcess(
        proc.args,
        proc.returncode,
        proc.stdout.decode("utf-8", errors="replace"),
        proc.stderr.decode("utf-8", errors="replace"),
    )


def run_guard_in_shell(
    command: str,
    tool_input: dict[str, Any] | None,
    home: Path,
    tool_name: str = "Bash",
    raw_stdin: str | None = None,
    cwd: Path | None = None,
    env_extra: dict[str, str] | None = None,
    shell: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run the guard command *as a shell runs it*: ``bash -c <command>``.

    ``run_guard`` above lifts the python payload out of the command and runs
    it directly, which never exercises the ``python3 -ISc "..."`` wrapper.
    The quoting of that wrapper is a layer of its own: it is where a stray
    ``"``, ``$``, backtick or ``!`` in the payload would change the program
    the shell actually runs.  Tests that care about a quoting question must
    go through here.

    ``raw_stdin`` sends bytes verbatim instead of a tool-call JSON, for the
    malformed-input cases.  ``cwd`` is the folder a host was opened in, which
    it runs the hook from; ``env_extra`` adds variables to the hook's
    environment, ``PATH`` included.  ``shell`` runs the command with another
    shell's ``-c`` instead of bash's, such as the ``sh`` Claude Code hands a
    hook line to.
    """
    assert BASH is not None and PYTHON3 is not None, "needs bash and python3"
    payload = (
        raw_stdin
        if raw_stdin is not None
        else json.dumps({"tool_name": tool_name, "tool_input": tool_input or {}})
    )
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home))
    env.update(env_extra or {})
    return subprocess.run(
        [shell or BASH, "-c", command],
        input=payload,
        capture_output=True,
        text=True,
        env=env,
        cwd=cwd,
        timeout=30,
    )


def deny_decision(proc: subprocess.CompletedProcess[str]) -> str | None:
    """Return the ``permissionDecision`` emitted by a guard run, if any."""
    if not proc.stdout.strip():
        return None
    output = json.loads(proc.stdout)
    decision = output.get("hookSpecificOutput", {}).get("permissionDecision")
    return str(decision) if decision is not None else None
