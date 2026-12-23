"""``POST /api/heartbeat`` — the open configure page says it is still there.

``mureo configure`` stops after ``--timeout-seconds`` without activity from
the page. The page (``mureo/_data/web/connection.js``) posts here every 30
seconds while it is open. Reaching this function is itself the activity:
``ConfigureHandler.do_POST`` records it once the Host, body and CSRF gates
have passed, for every POST route alike, so nothing here touches the clock.

The answer carries the installed mureo version, the same value ``GET
/api/ping`` reports, so a page that finds the server again after a stop can
tell a restart of the same mureo (carry on) from an upgrade (reload the page
to get the new scripts). Named directly in the route table of
:mod:`mureo.web.handlers`, the shape of
``mureo.web.hosted_connect.post_providers_hosted_status``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mureo.web._helpers import send_json
from mureo.web.instance import mureo_version

if TYPE_CHECKING:
    from mureo.web.handlers import ConfigureHandler


def post_heartbeat(  # noqa: ARG001
    handler: ConfigureHandler, payload: dict[str, Any]
) -> None:
    """POST ``/api/heartbeat`` — the body is ignored."""
    send_json(handler, {"status": "ok", "version": mureo_version})
