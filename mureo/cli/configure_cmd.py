"""`mureo configure` — open the local web configuration UI in a browser."""

from __future__ import annotations

import typer

from mureo.cli.credential_guard_refresh import report_credential_guard_refresh
from mureo.cli.mcp_registration_refresh import (
    report_mcp_registration_refresh,
    report_provider_registration_refresh,
)
from mureo.logging_setup import LOG_LEVEL_ENV, configure_log_path
from mureo.web import run_configure_wizard
from mureo.web.instance import DEFAULT_CONFIGURE_PORT

configure_app = typer.Typer(
    name="configure",
    help=(
        "Open the local web configuration UI in your browser. "
        f"Binds 127.0.0.1:{DEFAULT_CONFIGURE_PORT} by default (no remote "
        "access); falls back to a free port if that one is busy."
    ),
    invoke_without_command=True,
)


def _serve_daemon(port: int) -> None:
    """Serve headless until a stop signal.

    The daemon contract: never open a browser, never cap the lifetime
    (``timeout_seconds=None``).
    """
    typer.echo(
        "Starting mureo configuration daemon on "
        f"127.0.0.1:{port} (loopback only, headless)..."
    )
    run_configure_wizard(
        open_browser=False,
        timeout_seconds=None,
        preferred_port=port,
    )
    typer.echo("Configure daemon stopped.")


@configure_app.callback(invoke_without_command=True)
def configure(
    no_browser: bool = typer.Option(
        False,
        "--no-browser",
        help="Do not automatically open a browser tab.",
    ),
    serve: bool = typer.Option(
        False,
        "--serve",
        help=(
            "Run headless as a long-lived daemon: no browser, no auto-stop "
            "timeout, no terminal interaction. Serves until SIGTERM/SIGINT. "
            "Used by the auto-start service (`mureo service install`)."
        ),
    ),
    port: int = typer.Option(
        DEFAULT_CONFIGURE_PORT,
        "--port",
        help=(
            "Preferred loopback port for a stable, bookmarkable URL. "
            "If it is busy, mureo falls back to a free port automatically. "
            "Pass 0 for a pure ephemeral port (no fixed default)."
        ),
    ),
    timeout_seconds: float = typer.Option(
        600.0,
        "--timeout-seconds",
        help=(
            "Auto-stop after this many seconds without activity from the page "
            "(an open page keeps it running). Finishing in the browser or "
            "Ctrl+C stops it at once. Ignored under --serve."
        ),
    ),
) -> None:
    """Open the local mureo configuration UI in a browser.

    Prefers the fixed default port for a bookmarkable URL. If a mureo
    configure server is already running on that port, it is re-opened
    instead of starting a second one (single-instance reuse); a foreign
    occupant triggers an automatic fallback to a free port.

    With ``--serve`` the command runs headless: no browser is opened, the
    auto-stop timeout is removed (it serves until SIGTERM/SIGINT), and no
    interactive terminal handling is required. This is the mode the
    auto-start service (``mureo service install``) launches.
    """
    # #581: name the log before anything can go wrong in it — "check the
    # log" is only actionable if the operator was told where it is. The
    # server itself installs the handler (``run_configure_wizard``); this
    # only prints the path it will use.
    typer.echo(
        f"Logs: {configure_log_path()} (raise detail with {LOG_LEVEL_ENV}=DEBUG)"
    )
    # An install upgraded without ``mureo upgrade`` (the UI's own upgrade,
    # which restarts this command, or ``pip install -U``) still holds the
    # credential-guard hooks and the MCP registrations of the release
    # before (the mureo entry and the official provider entries); rewrite
    # the stale ones.
    report_credential_guard_refresh()
    report_mcp_registration_refresh()
    report_provider_registration_refresh()
    if serve:
        _serve_daemon(port)
        return

    typer.echo("Starting mureo configuration UI on 127.0.0.1 (loopback only)...")
    reused = run_configure_wizard(
        open_browser=not no_browser,
        timeout_seconds=timeout_seconds,
        preferred_port=port,
    )
    if reused:
        # Single-instance reuse: an existing server was re-opened, so no
        # new server ran and there is nothing to "stop".
        url = f"http://127.0.0.1:{port}/"
        typer.echo(f"mureo configure is already running at {url} — opening it.")
        return
    typer.echo("Configure UI stopped. Run `mureo configure` again to reopen it.")
