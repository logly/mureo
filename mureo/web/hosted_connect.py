"""The hosted-provider routes of the configure UI, and the Connect action.

The three ``hosted_http`` provider routes are served here, each a
module-level function taking the handler and the payload (the shape of
``mureo.web.strategy_currency.post_strategy_currency``), named directly
in the route table of ``mureo.web.handlers``:

- ``POST /api/providers/confirm`` → :func:`post_providers_confirm`
  (``setup_actions.confirm_hosted_provider``: disable native once the
  hosted connector works).
- ``POST /api/providers/connect`` → :func:`post_providers_connect`
  (:func:`connect_hosted_provider`, below).
- ``POST /api/providers/hosted-status`` →
  :func:`post_providers_hosted_status` (``setup_actions.hosted_provider_status``
  for the session's host).

The host of confirm and connect is client-authoritative
(``ConfigureHandler.resolve_host``); hosted-status reads the session host.

:func:`connect_hosted_provider` starts the provider's browser sign-in through the host's own CLI
(:func:`mureo.providers.hosted_signin.start_hosted_signin`) and maps its
outcome onto an :class:`~mureo.web.action_result.ActionResult`:

- ``started`` → ``ok``: the browser sign-in is open; the page polls
  ``/api/providers/hosted-status`` until it reads connected.
- ``already_connected`` → ``noop``.
- ``no_cli`` → ``manual``: mureo found no executable to run, so the user
  adds the server in the host's own settings screen.
- ``not_supported`` / ``name_conflict`` / ``server_disabled`` → refused
  (400).
- ``failed`` → failed (500) with ``signin_start_failed``.

Kept out of ``setup_actions.py`` and ``handlers.py``, which are already
past the file-length limit; the catalog lookup and failure shapes are the
same as ``confirm_hosted_provider``.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

# Read through the modules (not bound to names here) so monkeypatched
# catalog lookups and sign-in starts are honoured at call time.
from mureo.providers import catalog, hosted_signin
from mureo.providers.config_writer import _HOST_CODE
from mureo.web._helpers import send_error_json, send_json
from mureo.web.action_result import ActionResult, send_result
from mureo.web.setup_actions import confirm_hosted_provider, hosted_provider_status

if TYPE_CHECKING:
    from collections.abc import Mapping

    from mureo.providers.hosted_signin import HostedSigninOutcome
    from mureo.web.handlers import ConfigureHandler

logger = logging.getLogger(__name__)

# The refusal / failure code of each outcome that is not a success.
_ERROR_RESULTS: Mapping[HostedSigninOutcome, ActionResult] = {
    "not_supported": ActionResult.refused("connect_not_supported"),
    "name_conflict": ActionResult.refused("server_name_conflict"),
    "server_disabled": ActionResult.refused("server_disabled"),
    "failed": ActionResult.failed("signin_start_failed"),
}


def connect_hosted_provider(provider_id: str, host: str = _HOST_CODE) -> ActionResult:
    """Open ``provider_id``'s browser sign-in on ``host``.

    Statuses: ``ok`` (sign-in started), ``noop`` (``already_connected``),
    ``manual`` (no executable found); refused with ``unknown_provider`` /
    ``not_hosted`` / ``connect_not_supported`` / ``server_name_conflict`` /
    ``server_disabled``;
    failed with ``signin_start_failed`` or ``internal_error``.
    """
    try:
        spec = catalog.get_provider(provider_id)
    except KeyError:
        return ActionResult.refused("unknown_provider")
    except Exception as exc:  # noqa: BLE001 — any fault is a failed internal_error
        logger.error(
            "connect_hosted_provider import/resolve failed: %s", type(exc).__name__
        )
        return ActionResult.failed("internal_error", type(exc).__name__)

    if spec.install_kind != "hosted_http":
        return ActionResult.refused("not_hosted")

    try:
        outcome = hosted_signin.start_hosted_signin(spec, host)
    except Exception as exc:  # noqa: BLE001 — any fault is a failed internal_error
        logger.error("connect_hosted_provider failed: %s", type(exc).__name__)
        return ActionResult.failed("internal_error", type(exc).__name__)

    if outcome == "started":
        return ActionResult(status="ok", detail=spec.id)
    if outcome == "already_connected":
        return ActionResult(status="noop", detail="already_connected")
    if outcome == "no_cli":
        return ActionResult(status="manual", detail=spec.id)
    return _ERROR_RESULTS[outcome]


def post_providers_confirm(handler: ConfigureHandler, payload: dict[str, Any]) -> None:
    """POST ``/api/providers/confirm`` — ``{"provider_id", "host"?, "affirm"?}``."""
    provider_id = str(payload.get("provider_id", "")).strip()
    if not provider_id:
        send_error_json(handler, 400, "provider_id_required")
        return
    result = confirm_hosted_provider(
        provider_id,
        home=handler.wizard.home,
        host=handler.resolve_host(payload),
        affirm=bool(payload.get("affirm", False)),
    )
    send_result(handler, result)


def post_providers_connect(handler: ConfigureHandler, payload: dict[str, Any]) -> None:
    """POST ``/api/providers/connect`` — ``{"provider_id", "host"?}``."""
    provider_id = str(payload.get("provider_id", "")).strip()
    if not provider_id:
        send_error_json(handler, 400, "provider_id_required")
        return
    result = connect_hosted_provider(provider_id, host=handler.resolve_host(payload))
    send_result(handler, result)


def post_providers_hosted_status(  # noqa: ARG001
    handler: ConfigureHandler, payload: dict[str, Any]
) -> None:
    """POST ``/api/providers/hosted-status`` — the body is ignored."""
    send_json(
        handler,
        {"hosted_connected": hosted_provider_status(handler.wizard.session.host)},
    )
