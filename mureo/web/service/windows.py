"""Windows Task Scheduler backend for ``mureo service`` (#241 Phase 2, #1075).

Registers the headless configure daemon as an on-logon Scheduled Task
named ``MureoConfigure`` via ``schtasks``. A Scheduled Task is more robust
than a Startup-folder shortcut: it survives profile churn, restarts
cleanly and can be started and ended on demand (``/Run`` / ``/End``).

The task is registered from a Task Scheduler XML definition
(``schtasks /Create /TN MureoConfigure /XML <file> /F``; ``/F`` overwrites,
so re-install is idempotent) rather than from ``/SC ONLOGON``, which
creates a logon trigger for *any* user. Task Scheduler lets a
non-administrator register a logon trigger only when its ``UserId`` is
the caller, so the definition names the installing user in both the
trigger and the principal; a normal (non-elevated) shell can then create,
run and delete the task. The principal runs with the interactive token at
least privilege, never elevated.

Every setting a long-running daemon depends on is stated instead of
inherited from the scheduler's defaults:

* ``DisallowStartIfOnBatteries=false`` — a laptop on battery at logon
  still starts the daemon;
* ``StopIfGoingOnBatteries=false`` — unplugging the charger does not stop
  it;
* ``ExecutionTimeLimit=PT0S`` — no run-time limit (the default 72 hours
  applies to logon-triggered starts and would end the daemon mid-session);
* ``MultipleInstancesPolicy=IgnoreNew`` — a second start while one runs
  is ignored rather than launching a duplicate on the same port.

``schtasks /Run`` starts the task now and its result is checked;
``schtasks /Delete ... /F`` removes it; installed-ness is queried with
``schtasks /Query``. A task registered earlier from an elevated shell
cannot be replaced or deleted from a normal one; schtasks reports that
with a localized message and the same exit code as every other error, so
the guidance in :data:`ELEVATED_TASK_HINT` is appended to any failure on
a task that exists rather than matched on the message text.

All ``subprocess`` calls use a fixed argv with ``shell=False``. The task
definition interpolates only the ``DOMAIN\\user`` name of the account the
process runs as, that user's own ``sys.executable`` and an int port, each XML-escaped. Every
failure path (missing ``schtasks``, nonzero exit) returns a structured
result rather than raising.
"""

from __future__ import annotations

import ctypes
import logging
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

from mureo.web.instance import probe_mureo_instance, read_state_file
from mureo.web.service import (
    SERVICE_BIND_HOST,
    SERVICE_PORT,
    OpResult,
    StatusResult,
    dashboard_url,
)
from mureo.web.service._common import service_argv

logger = logging.getLogger(__name__)

#: Scheduled Task name registered with the per-user Task Scheduler.
TASK_NAME = "MureoConfigure"

#: ``EXTENDED_NAME_FORMAT`` value that makes ``GetUserNameExW`` return
#: ``DOMAIN\\user``, the account form Task Scheduler accepts as a ``UserId``.
_NAME_SAM_COMPATIBLE = 2

#: Appended to a failure on an existing task: a task registered from an
#: elevated shell can only be removed from an elevated one.
ELEVATED_TASK_HINT = (
    "If the task was registered from an elevated (Run as administrator) "
    "shell, run `mureo service uninstall` once from an elevated shell, "
    "then `mureo service install` from a normal shell."
)

#: Task Scheduler 1.2 definition. ``{user_id}``, ``{command}`` and
#: ``{arguments}`` are filled with XML-escaped values; the settings are the
#: ones the module docstring explains.
_TASK_XML_TEMPLATE = """\
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>mureo configure daemon (mureo service)</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>{user_id}</UserId>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{user_id}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>false</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{command}</Command>
      <Arguments>{arguments}</Arguments>
    </Exec>
  </Actions>
</Task>
"""


def task_definition_xml(*, user_id: str, port: int = SERVICE_PORT) -> str:
    """Return the task's XML definition for ``user_id`` and ``port``.

    The executable goes into ``<Command>`` unquoted (Task Scheduler takes
    it as one path, spaces included); the remaining argv tokens are fixed
    literals and an int port, joined into ``<Arguments>``.
    """
    executable, *rest = service_argv(port=port)
    return _TASK_XML_TEMPLATE.format(
        user_id=escape(user_id),
        command=escape(executable),
        arguments=escape(" ".join(rest)),
    )


def current_user_id() -> str | None:
    """Return ``DOMAIN\\user`` of the account this process runs as.

    Read from the process token (``GetUserNameExW`` with
    ``NameSamCompatible``) rather than ``%USERDOMAIN%`` / ``%USERNAME%``:
    those are inherited from the parent process, so a process started as
    another account (``runas``, ``Start-Process -Credential``) still
    carries the parent's names, and Task Scheduler refuses a logon trigger
    whose ``UserId`` is not the caller. ``None`` off Windows or when the
    name cannot be read.
    """
    if sys.platform != "win32":
        return None
    try:
        secur32 = ctypes.WinDLL("secur32")
    except OSError:
        return None
    size = ctypes.c_ulong(0)
    secur32.GetUserNameExW(_NAME_SAM_COMPATIBLE, None, ctypes.byref(size))
    if size.value == 0:
        return None
    buffer = ctypes.create_unicode_buffer(size.value)
    if not secur32.GetUserNameExW(_NAME_SAM_COMPATIBLE, buffer, ctypes.byref(size)):
        return None
    return buffer.value or None


def _run(argv: list[str]) -> subprocess.CompletedProcess[str]:
    """Run ``argv`` with a fixed list and ``shell=False`` (never a string)."""
    return subprocess.run(  # noqa: S603 — fixed argv, shell=False
        argv, capture_output=True, text=True, shell=False, check=False
    )


def _register_task(name: str, xml: str) -> subprocess.CompletedProcess[str]:
    """Register task ``name`` from ``xml`` via a temporary UTF-16 file.

    ``schtasks /XML`` reads a file, and Task Scheduler expects UTF-16 with
    a byte-order mark, which the ``utf-16`` codec writes. The bytes are
    written as-is so the file matches ``xml`` exactly on every platform.
    The directory is removed once ``schtasks`` returns; a file still held
    open (for example by a virus scanner) must not turn a registered task
    into a reported failure, so cleanup errors are ignored.
    """
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        path = Path(tmp) / "task.xml"
        path.write_bytes(xml.encode("utf-16"))
        return _run(["schtasks", "/Create", "/TN", name, "/XML", str(path), "/F"])


def _detail(proc: subprocess.CompletedProcess[str]) -> str:
    """Return schtasks' own message: stderr, else stdout, stripped."""
    return (proc.stderr or proc.stdout or "").strip()


def _task_exists() -> bool:
    """Return ``True`` iff ``schtasks /Query`` finds the task (exit 0)."""
    try:
        proc = _run(["schtasks", "/Query", "/TN", TASK_NAME])
    except (FileNotFoundError, OSError):
        return False
    return proc.returncode == 0


def install(*, home: Path | None = None, port: int = SERVICE_PORT) -> OpResult:
    """Create the on-logon task and run it now. Idempotent (``/F``).

    ``home`` is accepted and ignored for signature parity with the
    file-writing backends (launchd/systemd) — Task Scheduler stores the
    task itself, so there is no unit file under a home dir to place.
    """
    user_id = current_user_id()
    if user_id is None:
        return OpResult(
            ok=False,
            message="cannot determine the current Windows user",
        )
    try:
        proc = _register_task(
            TASK_NAME, task_definition_xml(user_id=user_id, port=port)
        )
        if proc.returncode != 0:
            detail = _detail(proc)
            if _task_exists():
                detail = f"{detail} {ELEVATED_TASK_HINT}"
            return OpResult(ok=False, message=detail)
        # Start immediately so the user need not log out / in.
        run = _run(["schtasks", "/Run", "/TN", TASK_NAME])
        if run.returncode != 0:
            detail = _detail(run)
            return OpResult(
                ok=False, message=f"task created, but starting it failed: {detail}"
            )
    except FileNotFoundError:
        return OpResult(ok=False, message="schtasks not found on PATH")
    except OSError as exc:  # pragma: no cover - defensive
        return OpResult(ok=False, message=str(exc))
    return OpResult(ok=True, message="task created")


def uninstall(*, home: Path | None = None) -> OpResult:
    """Delete the task. Clean no-op when the task does not exist.

    Queries ``schtasks`` directly (rather than via the error-swallowing
    :func:`_task_exists`) so a missing ``schtasks`` binary surfaces as a
    structured error instead of being mistaken for "task absent". A
    ``/Delete`` failure on the existing task carries
    :data:`ELEVATED_TASK_HINT` after the raw schtasks text.
    """
    try:
        query = _run(["schtasks", "/Query", "/TN", TASK_NAME])
        if query.returncode != 0:
            # Task not registered → clean no-op.
            return OpResult(ok=True, message="not installed (nothing to remove)")
        proc = _run(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"])
        if proc.returncode != 0:
            detail = _detail(proc)
            return OpResult(ok=False, message=f"{detail} {ELEVATED_TASK_HINT}")
    except FileNotFoundError:
        return OpResult(ok=False, message="schtasks not found on PATH")
    except OSError as exc:  # pragma: no cover - defensive
        return OpResult(ok=False, message=str(exc))
    return OpResult(ok=True, message="removed")


def restart(*, home: Path | None = None, port: int = SERVICE_PORT) -> OpResult:
    """Restart the on-logon task: end the running instance, then run it.

    Picks up new code / static assets without a re-install. Requires the
    task to exist — a clean "not installed" message points the user at
    ``mureo service install``. ``schtasks /End`` stops the current instance
    (a not-running task makes ``/End`` return nonzero, which is ignored so
    it never fails the restart) and ``/Run`` starts a fresh one.
    """
    try:
        query = _run(["schtasks", "/Query", "/TN", TASK_NAME])
        if query.returncode != 0:
            return OpResult(
                ok=False, message="not installed (run `mureo service install`)"
            )
        # Best-effort stop of any running instance before relaunching.
        _run(["schtasks", "/End", "/TN", TASK_NAME])
        proc = _run(["schtasks", "/Run", "/TN", TASK_NAME])
        if proc.returncode != 0:
            return OpResult(ok=False, message=_detail(proc))
    except FileNotFoundError:
        return OpResult(ok=False, message="schtasks not found on PATH")
    except OSError as exc:  # pragma: no cover - defensive
        return OpResult(ok=False, message=str(exc))
    return OpResult(ok=True, message="restarted")


def status(*, home: Path | None = None, port: int = SERVICE_PORT) -> StatusResult:
    """Report installed (task exists) and running (``/api/ping``) state.

    Prefer the actually-bound port/url from configure.json so an ephemeral-port
    fallback (SERVICE_PORT busy at launch) is not misreported as "not running".
    """
    installed = _task_exists()
    persisted = read_state_file(home if home is not None else Path.home())
    if persisted is not None:
        effective_port = int(persisted["port"])
        url = str(persisted["url"])
    else:
        effective_port = port
        url = dashboard_url(port=port)
    running = probe_mureo_instance(SERVICE_BIND_HOST, effective_port)
    return StatusResult(installed=installed, running=running, url=url)


__all__ = [
    "ELEVATED_TASK_HINT",
    "TASK_NAME",
    "current_user_id",
    "install",
    "restart",
    "status",
    "task_definition_xml",
    "uninstall",
]
