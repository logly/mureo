"""Threading HTTP server that owns the configure-UI lifecycle.

``ConfigureWizard.serve()`` binds 127.0.0.1 on an ephemeral port and
serves every route in ``handlers.ConfigureHandler``. ``shutdown()``
also tears down any in-flight OAuth bridges so daemon threads do not
outlive the parent process.
"""

from __future__ import annotations

import contextlib
import dataclasses
import http.server
import logging
import signal
import socketserver
import threading
import time
import webbrowser
from importlib import resources
from pathlib import Path

from mureo.core.providers import discover_providers
from mureo.core.runtime_context import runtime_credentials_path
from mureo.core.terminal import force_cooked_mode, terminal_fd
from mureo.logging_setup import setup_configure_logging
from mureo.web.extensions import (
    ServeContext,
    WebExtensionEntry,
    discover_web_extensions,
    start_serve_lifecycles,
    stop_serve_lifecycles,
)
from mureo.web.handlers import ConfigureHandler
from mureo.web.host_paths import HostPaths, get_host_paths
from mureo.web.instance import (  # noqa: F401
    # Re-exported, unused here: the port lives in the leaf ``instance``
    # module so the service backends and the CLI read it without loading
    # this server (#863).
    DEFAULT_CONFIGURE_PORT,
    probe_mureo_instance,
    write_state_file,
)
from mureo.web.oauth_bridge import OAuthBridge
from mureo.web.session import SUPPORTED_HOSTS, ConfigureSession
from mureo.web.version_check import (
    start_periodic_update_check,
    stop_periodic_update_check,
)

logger = logging.getLogger(__name__)

# #227: how often the configure wait loop re-asserts cooked mode on the
# controlling TTY. A leaked raw mode mid-session is healed within one
# tick; the tcgetattr/tcsetattr pair costs microseconds, so a 1s cadence
# is imperceptible. Tests shrink this to exercise the loop quickly.
_COOKED_REASSERT_SECONDS = 1.0


def _resolve_static_dir() -> Path:
    """Locate the bundled ``mureo/_data/web`` directory.

    Mirrors ``cli._skill_paths.get_data_path`` — tries ``importlib.resources``
    first (pip install) and falls back to the source-tree layout.
    """
    try:
        ref = resources.files("mureo") / "_data" / "web"
        with resources.as_file(ref) as p:
            if p.exists():
                return Path(p)
    except (TypeError, FileNotFoundError):
        pass
    pkg_root = Path(__file__).parent.parent
    candidate = pkg_root / "_data" / "web"
    return candidate


class _ConfigureServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    """Threaded HTTP server with a back-reference to the wizard."""

    daemon_threads = True
    allow_reuse_address = True
    wizard: ConfigureWizard


@dataclasses.dataclass(frozen=True)
class HostSnapshot:
    """An atomically-captured ``(host, paths)`` pair (#407).

    Reading :attr:`ConfigureWizard.session`'s ``host`` and
    :attr:`ConfigureWizard.host_paths` as two separate accesses lets a
    concurrent :meth:`ConfigureWizard.set_host` land between them and pair one
    host with another host's bundle. :meth:`ConfigureWizard.host_snapshot`
    returns both captured under one lock, so the pair is always consistent.
    """

    host: str
    paths: HostPaths


class ConfigureWizard:
    """Configure-UI lifecycle owner."""

    def __init__(
        self,
        *,
        bind_host: str = "127.0.0.1",
        home: Path | None = None,
        static_dir: Path | None = None,
    ) -> None:
        self._bind_host = bind_host
        self.home = home
        self.static_dir = (
            static_dir if static_dir is not None else _resolve_static_dir()
        )
        self.session = ConfigureSession()
        self._host_paths: HostPaths = self._build_host_paths()
        self.oauth_bridge = OAuthBridge()
        # Discover third-party extensions once at wizard construction.
        # ``discover_web_extensions`` caches internally, so this call
        # plus every subsequent call within the same process re-uses
        # the same tuple — see :mod:`mureo.web.extensions`.
        self.extensions = discover_web_extensions()
        # #268 — also populate the *provider* registry here. Without it the
        # configure UI's Plugin-credentials section is always empty:
        # ``/api/credentials/plugins`` iterates ``default_registry``, which
        # only the MCP startup path otherwise discovers. Idempotent +
        # cached and fault-isolated — see ``_discover_providers_safely``.
        self._discover_providers_safely()

        self._server: _ConfigureServer | None = None
        self._ready = threading.Event()
        self._stop = threading.Event()
        self._lock = threading.Lock()
        # Guards the (session.host, _host_paths) pair so set_host publishes both
        # together and host_snapshot() reads both together (#407). Separate from
        # _lock (server lifecycle) to avoid coupling the two concerns.
        self._host_lock = threading.Lock()
        # When the page last did something (see note_activity). Written by the
        # HTTP threads, read by the wait loop on the main thread. Construction
        # counts as the first activity, so the idle limit starts at launch.
        self._activity_lock = threading.Lock()
        self._last_activity = time.monotonic()

    @staticmethod
    def _discover_providers_safely() -> None:
        """Populate the provider registry, never raising on failure.

        Mirrors ``mcp.tool_provider.collect_plugin_tools``: ``discover``
        already isolates per-plugin faults, so the only way out here is a
        wholesale failure (e.g. the underlying ``entry_points`` call
        raising). Swallow it with a warning rather than aborting
        ``mureo configure`` — an empty Plugin-credentials section degrades
        gracefully; a crashed configure UI does not.

        ``BaseException`` (not just ``Exception``) is caught for parity
        with the MCP path: a plugin whose discovery hook raises
        ``SystemExit`` must not tear down configure startup. Only
        ``KeyboardInterrupt`` is honoured so Ctrl+C still works.

        #121 — the providers bundled in mureo (the Amazon Ads bridge today)
        are not ``mureo.providers`` entry points, so they are registered
        explicitly (idempotently, from the same table the MCP startup path
        uses, :mod:`mureo.bundled_providers`) or their credentials cards
        never render. They go FIRST so a wholesale entry-point failure cannot
        take the bundled cards down with it. Imported lazily to keep the
        bridges — and the mcp SDK types they pull in — off the configure-UI
        import path.

        Audit #53 — a bundled provider's ``MUREO_DISABLE_*`` gate (e.g.
        ``MUREO_DISABLE_AMAZON_ADS=1``) skips its registration, matching the
        MCP server's own gate. Both processes must agree: a card rendered here
        for a provider the server does not serve would invite the operator to
        configure credentials that go nowhere.
        """
        try:
            # Startup cost (~240 ms CPU): the bridges and the mcp SDK types
            # they pull in wait for provider discovery (#863).
            from mureo.bundled_providers import (  # noqa: PLC0415 — startup cost (#863)
                register_bundled_providers,
            )

            register_bundled_providers()
            discover_providers()
        except KeyboardInterrupt:
            raise
        except BaseException:  # noqa: BLE001 — fault isolation boundary
            logger.warning(
                "provider discovery failed; the configure UI's plugin "
                "credentials section may be empty",
                exc_info=True,
            )

    # ------------------------------------------------------------------
    # Public surface
    # ------------------------------------------------------------------
    @property
    def host_paths(self) -> HostPaths:
        return self._host_paths

    @property
    def port(self) -> int:
        if self._server is None:
            raise RuntimeError("serve() has not been called yet")
        return int(self._server.server_address[1])

    def home_url(self) -> str:
        return f"http://{self._bind_host}:{self.port}/"

    def set_host(self, host: str) -> None:
        """Switch the Claude host and recompute path resolution.

        No-op when ``host`` is already the session host (``resolve_host``
        relays the client's host on every host-carrying POST) or when it is
        not an allow-listed host — the rebuild is not free (the credentials
        override may resolve a runtime-context factory).

        The new bundle is built OUTSIDE the lock (a single, fully-resolved
        ``HostPaths`` — publishing a half-built bundle let concurrent requests
        read the unresolved host-default credentials path, #406), then the host
        and the bundle are published TOGETHER under ``_host_lock`` so a
        concurrent :meth:`host_snapshot` never pairs one host with another
        host's bundle (#407).
        """
        if host == self.session.host or host not in SUPPORTED_HOSTS:
            return
        new_paths = self._build_host_paths(host)
        with self._host_lock:
            self.session.set_host(host)
            self._host_paths = new_paths

    def host_snapshot(self) -> HostSnapshot:
        """Atomically capture the current ``(host, host_paths)`` pair (#407).

        Both fields are read under the lock :meth:`set_host` publishes them
        under, so a concurrent switch can never expose a host paired with
        another host's bundle. A handler that needs BOTH values in one request
        takes a single snapshot instead of two separate ``self.wizard`` reads.
        """
        with self._host_lock:
            return HostSnapshot(host=self.session.host, paths=self._host_paths)

    def mark_oauth_complete(
        self, provider: str, *, success: bool, error: str | None = None
    ) -> None:
        """Update the session OAuth status (called by the bridge watcher)."""
        self.session.mark_oauth_complete(provider, success=success, error=error)

    def _bind_server(self, preferred_port: int) -> _ConfigureServer:
        """Bind ``_ConfigureServer`` with fixed-port + ephemeral fallback.

        ``preferred_port == 0`` is the pure-ephemeral path (existing
        behaviour). A non-zero preferred port is attempted first; on an
        :class:`OSError` (typically ``EADDRINUSE`` — the port is held by
        a foreign process) the bind degrades to an ephemeral port so a
        collision can never crash startup. The returned server is bound
        but not yet serving.
        """
        if preferred_port != 0:
            try:
                return _ConfigureServer(
                    (self._bind_host, preferred_port), ConfigureHandler
                )
            except OSError:
                logger.info(
                    "configure port %d busy; falling back to an ephemeral port",
                    preferred_port,
                )
        return _ConfigureServer((self._bind_host, 0), ConfigureHandler)

    def serve(self, preferred_port: int = 0) -> None:
        """Block and serve until ``shutdown()`` is called.

        ``preferred_port`` defaults to ``0`` (ephemeral) so existing
        callers and test fixtures are unchanged. A non-zero value asks
        for that fixed port with a graceful ephemeral fallback on
        collision — see :meth:`_bind_server`.
        """
        with self._bind_server(preferred_port) as server:
            server.wizard = self
            self._server = server
            self._persist_state()
            self._ready.set()
            try:
                server.serve_forever(poll_interval=0.1)
            finally:
                with self._lock:
                    self._server = None

    def _persist_state(self) -> None:
        """Best-effort: record the actually-bound port for ``mureo open``.

        Writes ``<home>/.mureo/configure.json`` honouring an injected
        ``home`` (tests) and falling back to ``Path.home()`` in
        production. A write failure is swallowed inside
        :func:`write_state_file` — persisting the port must never crash
        ``configure``.
        """
        home = self.home if self.home is not None else Path.home()
        # ``write_state_file`` is already best-effort, but guard the call
        # site too so an unexpected failure (e.g. a patched/raising
        # resolver) can never tear down the serving thread.
        with contextlib.suppress(Exception):
            write_state_file(home, port=self.port, url=self.home_url())

    def wait_until_ready(self, timeout: float = 5.0) -> None:
        if not self._ready.wait(timeout=timeout):
            raise TimeoutError("configure wizard failed to bind within timeout")

    @property
    def stop_event(self) -> threading.Event:
        """Set when the CLI loop should stop serving and exit."""
        return self._stop

    def note_activity(self) -> None:
        """Record that the page did something, pushing the idle stop back.

        Called for every POST that passed the Host, body and CSRF gates
        (``ConfigureHandler.do_POST``), the page's heartbeat included. A GET
        never counts: any page open in the browser can send one to the
        loopback port, and it must not be able to keep the server running.
        """
        with self._activity_lock:
            self._last_activity = time.monotonic()

    def idle_seconds(self) -> float:
        """Seconds since the last :meth:`note_activity` (or construction)."""
        with self._activity_lock:
            last = self._last_activity
        return time.monotonic() - last

    def request_stop(self) -> None:
        """Ask ``run_configure_wizard`` to stop serving and return.

        Called from a SIGINT/SIGTERM handler or the ``/api/shutdown``
        route so the terminal is freed the moment the user finishes (or
        presses Ctrl+C) instead of blocking until the idle limit.
        """
        self._stop.set()

    def shutdown(self) -> None:
        with self._lock:
            server = self._server
        if server is not None:
            with contextlib.suppress(Exception):
                server.shutdown()
        with contextlib.suppress(Exception):
            self.oauth_bridge.cancel_all()

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------
    def _build_host_paths(self, host: str | None = None) -> HostPaths:
        """Resolve the FULL paths bundle for ``host`` (default: session host).

        ``host`` is passed by :meth:`set_host` so the target bundle is built
        BEFORE the session host is switched — keeping the potentially slow
        build off the ``_host_lock`` critical section (#407).

        Base resolution plus the credentials override are both applied to
        a local value; the caller publishes the result in one assignment.
        The configure server is threaded, and mutating ``self._host_paths``
        step-by-step opened a window in which concurrent requests observed
        the unresolved host-default credentials path (#406) — with a slow
        runtime-context factory the window spanned most of a dashboard
        page load.
        """
        paths = get_host_paths(
            host if host is not None else self.session.host, home=self.home
        )
        return self._with_credentials_override(paths)

    def _with_credentials_override(self, paths: HostPaths) -> HostPaths:
        """Align the configure-UI credentials path with the active
        RuntimeContext when running against the real home (#194).

        Every web write site (OAuth, env-var, provider install, plugin
        credentials, credential removal) and the status read share
        ``host_paths.credentials_path``. Resolving that one value from
        :func:`runtime_credentials_path` makes the whole web layer write
        to — and read from — the same location the MCP runtime reads
        from, so a ``mureo.runtime_context_factory`` that relocates the
        ``SecretStore`` is no longer bypassed on write.

        Gated on ``home is None`` (production). An explicitly-injected
        ``home`` means the caller — tests, or alternate-home tooling —
        wants a self-contained path bundle rooted at that home. The
        process-global runtime-context factory is resolved from entry
        points and its paths live OUTSIDE that sandbox (in dev/CI a
        third-party runtime-context factory resolves against the
        operator's real ``~/.mureo``), so consulting it here would let a
        configure-UI write escape the injected home and clobber real
        credentials. Production ``mureo configure`` always runs with
        ``home=None`` and so still honors the factory. The factory's path
        is resolved by :func:`runtime_credentials_path`, unit-tested
        directly; this method only decides *whether* to apply it.

        Pure: returns a new bundle instead of mutating ``self._host_paths``
        so the caller can publish the fully-resolved result atomically
        (#406).
        """
        if self.home is not None:
            return paths
        resolved = runtime_credentials_path(paths.credentials_path)
        if resolved == paths.credentials_path:
            return paths
        return dataclasses.replace(paths, credentials_path=resolved)


def _wait_for_stop(
    wizard: ConfigureWizard, timeout_seconds: float | None, fd: int | None
) -> None:
    """Block until a stop is requested or the page has been idle too long.

    The limit counts time without activity (:meth:`ConfigureWizard.note_activity`),
    not time since launch: an open page sends a heartbeat, so a server stops
    on its own only once nothing has used it for ``timeout_seconds``.
    ``None`` (headless serve) means no limit: block until ``request_stop``
    (SIGTERM/SIGINT). Cooked mode is re-asserted on every tick (#227);
    ``force_cooked_mode`` is a no-op on a non-TTY, so the daemon never depends
    on a terminal.
    """
    while not wizard.stop_event.is_set():
        wait_for = _COOKED_REASSERT_SECONDS
        if timeout_seconds is not None:
            remaining = timeout_seconds - wizard.idle_seconds()
            if remaining <= 0:
                return
            wait_for = min(wait_for, remaining)
        wizard.stop_event.wait(timeout=wait_for)
        force_cooked_mode(fd)


def run_configure_wizard(
    *,
    home: Path | None = None,
    open_browser: bool = True,
    timeout_seconds: float | None = 600.0,
    preferred_port: int = 0,
    bind_host: str = "127.0.0.1",
) -> bool:
    """CLI entry point: spin the wizard, open the browser, wait.

    ``preferred_port`` (#241): when non-zero, the server tries that fixed
    port for a stable, bookmarkable URL. BEFORE starting, if the port is
    already serving *our* instance (verified via the ``/api/ping`` probe)
    we do NOT double-start — we just open the browser at the existing URL
    and return (single-instance reuse). A foreign occupant proceeds to a
    normal start where :meth:`ConfigureWizard.serve` falls back to an
    ephemeral port. ``0`` (the default) keeps pure-ephemeral behaviour.

    ``timeout_seconds`` (#241 Phase 2 — headless serve): the interactive
    default ``600.0`` auto-stops the wait loop after ten minutes without
    activity from the page (see :func:`_wait_for_stop`). Passing
    ``None`` removes the limit entirely, so the server runs indefinitely
    until SIGTERM/SIGINT (or ``request_stop``) — the mode the auto-start
    service uses. ``None`` is the daemon signal throughout: with it the
    function skips opening a browser even on reuse (the service IS the
    instance) and serves headless.

    Returns ``True`` when it reused an already-running instance (no server
    was started), ``False`` when it started and ran its own server. The
    CLI uses this to print the right "already running" vs "stopped"
    message.

    Logging (#581) is installed here rather than in the CLI callback:
    every way the configure server starts — interactive, ``--serve``, and
    all three auto-start backends — funnels through this function, and it
    inherits the ``home`` seam so a test never writes to the real
    ``~/.mureo``. It is a call, not an import side effect, so importing
    mureo as a library still leaves logging to the host application.
    """
    setup_configure_logging(home=home)
    serve_forever = timeout_seconds is None
    if preferred_port != 0 and probe_mureo_instance(bind_host, preferred_port):
        # Single-instance reuse: a mureo configure server already answers
        # the fixed port. In headless serve mode (``serve_forever``) the
        # service IS the instance — if one already runs, just exit 0
        # quietly without touching a browser. Otherwise re-open it.
        url = f"http://{bind_host}:{preferred_port}/"
        logger.info("mureo configure already running at %s", url)
        if open_browser and not serve_forever:
            with contextlib.suppress(Exception):
                webbrowser.open(url)
        return True

    wizard = ConfigureWizard(home=home)
    thread = threading.Thread(
        target=wizard.serve, kwargs={"preferred_port": preferred_port}, daemon=True
    )
    thread.start()
    wizard.wait_until_ready()

    url = wizard.home_url()
    logger.info("mureo configure UI ready at %s", url)
    if open_browser:
        with contextlib.suppress(Exception):
            webbrowser.open(url)

    # #244: only the always-on service (``serve_forever``) polls for updates
    # in the background. A short-lived interactive launch relies on the lazy
    # check that fires when the UI is opened, so it never spawns a poller.
    #
    # #249: the same guard governs extension lifecycle hooks — only the
    # always-on daemon lets extensions run background jobs. The server is
    # already serving (``wait_until_ready`` returned), so a hook may safely
    # call its own routes. ``started_extensions`` is filled only here and
    # consumed in ``finally`` for the symmetric stop.
    started_extensions: tuple[WebExtensionEntry, ...] = ()
    if serve_forever:
        start_periodic_update_check()
        # Hooks run synchronously here — before the SIGINT/SIGTERM
        # handlers below — and sequentially across extensions, so a
        # well-behaved hook returns promptly and offloads ongoing work to
        # its own thread (see the WebExtension docstring). Faults are
        # isolated inside ``start_serve_lifecycles``.
        serve_ctx = ServeContext(
            stop_event=wizard.stop_event,
            request_stop=wizard.request_stop,
            home=wizard.home if wizard.home is not None else Path.home(),
        )
        started_extensions = start_serve_lifecycles(wizard.extensions, serve_ctx)

    # Stop the moment the user finishes (UI POSTs /api/shutdown ->
    # request_stop), presses Ctrl+C (SIGINT) or the process is asked to
    # terminate (SIGTERM); otherwise once the page has been idle for
    # timeout_seconds.
    # An explicit signal handler that sets the stop Event is reliable in
    # this multi-threaded process (the HTTP server runs on a daemon
    # thread) where bare KeyboardInterrupt delivery is not. Signal
    # handlers can only be registered from the main thread, so degrade
    # gracefully (e.g. under pytest) to a plain timed wait.
    prev_handlers: list[tuple[int, object]] = []

    def _on_signal(_signum: int, _frame: object) -> None:
        wizard.request_stop()

    try:
        for sig in (signal.SIGINT, signal.SIGTERM):
            with contextlib.suppress(ValueError, OSError):
                prev_handlers.append((sig, signal.signal(sig, _on_signal)))
        # #227: a prior step (a leaked arrow-key menu in a third-party
        # backend, or an earlier CLI command) can leave the TTY in raw mode
        # with ISIG off — Ctrl+C then never generates SIGINT, so _on_signal
        # never fires and the operator is stranded with a dead terminal
        # (no echo) for the full timeout. Force cooked mode before blocking
        # so Ctrl+C reliably delivers the stop signal, and RE-assert it on
        # every tick: a configure action handled on the HTTP thread can
        # run plugin code that re-flips the TTY to raw while we are
        # already blocked here, which a one-shot fix cannot recover from.
        # No-op on a non-TTY either way.
        fd = terminal_fd()
        force_cooked_mode(fd)
        _wait_for_stop(wizard, timeout_seconds, fd)
    except KeyboardInterrupt:
        # Belt-and-braces: if a KeyboardInterrupt still surfaces (e.g.
        # the handler could not be installed), treat it as a stop.
        pass
    finally:
        if serve_forever:
            # Reverse of startup: stop extension jobs first, then the
            # update poller. ``stop_serve_lifecycles`` stops only the
            # extensions whose ``on_serve_start`` actually ran.
            stop_serve_lifecycles(started_extensions)
            stop_periodic_update_check()
        for signum, prev in prev_handlers:
            with contextlib.suppress(ValueError, OSError):
                signal.signal(signum, prev)  # type: ignore[arg-type]
        wizard.shutdown()
        thread.join(timeout=2.0)
    return False
