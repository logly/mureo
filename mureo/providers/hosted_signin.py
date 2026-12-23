"""Start a hosted provider's browser sign-in through the host's own CLI.

A ``hosted_http`` provider whose endpoint supports OAuth dynamic client
registration can be registered by the host itself; on Codex,
``codex mcp add <name> --url <url>`` registers the server, opens the
provider's sign-in page in the default browser and keeps running until the
browser comes back with the authorization. ``codex mcp login <name>`` runs
the same sign-in again for a server that is already registered. mureo never
sees the credential: Codex stores it.

The process is started detached from any pipe (nothing reads its output,
and a full pipe would block it) and left running while the user signs in.
At most one sign-in runs per provider; a second start ends the first. A
watchdog thread ends a sign-in that outlives :data:`_SIGNIN_TIMEOUT_S`, and
an ``atexit`` hook ends whatever is still running when mureo exits; the
configure server's restart paths, which leave through ``os._exit`` /
``os.execv`` where ``atexit`` does not run, call
:func:`stop_all_signins` themselves. On Windows the whole process tree
is ended (``codex`` on PATH can be ``codex.cmd``, whose child is
``cmd.exe``).

Imports nothing from ``mureo.web``; the configure UI calls
:func:`start_hosted_signin` from ``mureo.web.hosted_connect``.
"""

from __future__ import annotations

import atexit
import logging
import subprocess  # noqa: S404 - fixed argv, shell=False (codex mcp ...)
import sys
import threading
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Literal

from mureo.providers.config_writer import (
    _HOST_CODEX,
    _VALID_PROVIDER_ID,
    _codex_bin,
    _codex_endpoint_state,
    _codex_entry_url,
    _codex_mcp_entries,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from mureo.providers.catalog import ProviderSpec

logger = logging.getLogger(__name__)

HostedSigninOutcome = Literal[
    "started",  # the host CLI is now waiting for the browser sign-in
    "already_connected",  # a credential is already stored for the endpoint
    "no_cli",  # no Codex executable found on this machine
    "not_supported",  # this provider cannot be registered directly on this host
    "name_conflict",  # the server name is taken by a different endpoint
    "server_disabled",  # the server name is registered but switched off
    "failed",  # the listing could not be read, or the CLI exited at once with an error
]

# Why the server name cannot be used for ``codex mcp add`` (see
# :func:`_signin_args`).
SigninRefusal = Literal["name_conflict", "server_disabled"]

# Providers Codex can register directly, and the server name each gets.
# Only endpoints with OAuth dynamic client registration belong here: Codex
# cannot sign in to one without it (Meta's hosted MCP has none).
_CODEX_SERVER_NAMES: Mapping[str, str] = MappingProxyType(
    {"tiktok-ads-official": "tiktok-ads"}
)

# How long to wait for the CLI to fail fast (an unusable argument, a config
# it cannot write) before treating it as waiting for the browser.
_SIGNIN_GRACE_S = 2.0

# A sign-in nobody finished in this long is ended, so an abandoned browser
# tab does not leave a process listening for its callback indefinitely.
# The page asks for the connected state for the same span
# (POLL_LIMIT_MS in mureo/_data/web/hosted_connect.js); keep them equal.
_SIGNIN_TIMEOUT_S = 600.0

# How long an ended sign-in gets to exit after ``terminate`` before ``kill``.
_TERMINATE_WAIT_S = 5.0

_running: dict[str, subprocess.Popen[bytes]] = {}
_running_lock = threading.Lock()


def start_hosted_signin(spec: ProviderSpec, host: str) -> HostedSigninOutcome:
    """Register ``spec`` with ``host`` if needed and open its browser sign-in.

    Returns ``"started"`` once the CLI is running (or has finished cleanly
    within the grace period); never raises for the conditions the
    :data:`HostedSigninOutcome` values name.
    """
    server_name = _CODEX_SERVER_NAMES.get(spec.id)
    url = spec.mcp_server_config.get("url")
    if host != _HOST_CODEX or server_name is None:
        return "not_supported"
    if not isinstance(url, str) or not url:
        return "not_supported"
    codex_bin = _codex_bin()
    if codex_bin is None:
        return "no_cli"
    entries = _codex_mcp_entries()
    if entries is None:
        return "failed"
    if _codex_endpoint_state(entries, url) == "connected":
        return "already_connected"
    args = _signin_args(entries, url, server_name)
    if isinstance(args, str):
        return args
    return _spawn(spec.id, [codex_bin, "mcp", *args])


def _signin_args(
    entries: Sequence[Any], url: str, server_name: str
) -> tuple[str, ...] | SigninRefusal:
    """The ``codex mcp`` arguments that sign in to ``url``, or why not.

    An enabled entry already registered for the endpoint is signed in to
    under its own name. Otherwise the server is added as ``server_name``,
    unless an entry of that name exists, which ``codex mcp add`` would
    replace: ``"name_conflict"`` when it holds a different endpoint,
    ``"server_disabled"`` when it is switched off (the add would switch it
    on and drop its other settings). A name is used only when it cannot be
    read as an option (the same rule as a provider id).
    """
    usable = [entry for entry in entries if isinstance(entry, dict)]
    for entry in usable:
        name = entry.get("name")
        if entry.get("enabled") is False or _codex_entry_url(entry) != url:
            continue
        if isinstance(name, str) and _VALID_PROVIDER_ID.match(name):
            return ("login", name)
    for entry in usable:
        if entry.get("name") != server_name:
            continue
        if _codex_entry_url(entry) != url:
            return "name_conflict"
        if entry.get("enabled") is False:
            return "server_disabled"
    return ("add", server_name, "--url", url)


def _spawn(provider_id: str, argv: list[str]) -> HostedSigninOutcome:
    """Start ``argv`` as the provider's one sign-in and read its first moments."""
    with _running_lock:
        _stop(_running.pop(provider_id, None))
        try:
            proc = subprocess.Popen(  # noqa: S603 - fixed argv, shell=False
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                shell=False,
            )
        except OSError:
            logger.exception("could not start the sign-in for %s", provider_id)
            return "failed"
        _running[provider_id] = proc
    try:
        returncode = proc.wait(timeout=_SIGNIN_GRACE_S)
    except subprocess.TimeoutExpired:
        threading.Thread(
            target=_watch,
            args=(provider_id, proc),
            name=f"mureo-signin-{provider_id}",
            daemon=True,
        ).start()
        return "started"
    if not _forget(provider_id, proc):
        return "started"  # a newer sign-in for the provider replaced this one
    if returncode != 0:
        logger.warning(
            "the sign-in for %s exited at once (rc=%s)", provider_id, returncode
        )
        return "failed"
    return "started"


def _watch(provider_id: str, proc: subprocess.Popen[bytes]) -> None:
    """End ``proc`` once it outlives :data:`_SIGNIN_TIMEOUT_S`."""
    try:
        proc.wait(timeout=_SIGNIN_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        logger.warning(
            "the sign-in for %s was not finished within %s s; ending it",
            provider_id,
            _SIGNIN_TIMEOUT_S,
        )
        _stop(proc)
    _forget(provider_id, proc)


def _forget(provider_id: str, proc: subprocess.Popen[bytes]) -> bool:
    """Drop ``proc`` from the running table unless a newer one replaced it.

    ``True`` when ``proc`` was the provider's sign-in and is now dropped.
    """
    with _running_lock:
        if _running.get(provider_id) is not proc:
            return False
        del _running[provider_id]
        return True


def _stop(proc: subprocess.Popen[bytes] | None) -> None:
    """End ``proc``, then ``kill`` it if it does not exit in time.

    POSIX sends ``terminate``; Windows ends the process tree.
    """
    if proc is None or proc.poll() is not None:
        return
    if _ends_tree():
        _end_tree(proc)
    else:
        proc.terminate()
    try:
        proc.wait(timeout=_TERMINATE_WAIT_S)
        return
    except subprocess.TimeoutExpired:
        proc.kill()
    try:
        proc.wait(timeout=_TERMINATE_WAIT_S)
    except subprocess.TimeoutExpired:
        logger.warning("a sign-in process (pid %s) did not exit after kill", proc.pid)


def _ends_tree() -> bool:
    """Whether ending a sign-in has to end its whole process tree."""
    return sys.platform == "win32"


def _end_tree(proc: subprocess.Popen[bytes]) -> None:
    """``taskkill /T /F`` ``proc`` and its children; ``kill`` it on failure."""
    try:
        completed = subprocess.run(  # noqa: S603 - fixed argv, shell=False
            ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
            check=False,
            shell=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=_TERMINATE_WAIT_S,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("taskkill of a sign-in failed: %s", type(exc).__name__)
        proc.kill()
        return
    if completed.returncode != 0:
        logger.warning("taskkill of a sign-in exited rc=%s", completed.returncode)
        proc.kill()


def stop_all_signins() -> None:
    """End every sign-in still running. Never raises for a process error.

    Registered with :mod:`atexit`; a caller that leaves the process without
    running ``atexit`` (``os._exit``, ``os.execv``) calls it first.
    """
    with _running_lock:
        procs = list(_running.values())
        _running.clear()
    for proc in procs:
        try:
            _stop(proc)
        except OSError as exc:
            logger.warning("ending a sign-in failed: %s", type(exc).__name__)


atexit.register(stop_all_signins)
