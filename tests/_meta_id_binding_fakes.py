"""Shared fakes for the ``tests/test_meta_id_binding*`` modules.

Not a test module (no ``test_`` prefix). The real :class:`MetaAdsApiClient`
runs with its HTTP layer replaced (``client._http.get``), the same seam
``tests/test_meta_ads_client.py`` uses, so the reads go through the client's
own request path (throttle, error mapping) exactly as they do in a tool call.
Nothing reaches the network.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from mureo.meta_ads.client import MetaAdsApiClient
from mureo.meta_ads.id_binding import clear_id_binding_cache, verify_ids

ALLOWED = frozenset({"act_111"})
SECRET = "RESPONSE-MARKER-5eed"
_BASE = MetaAdsApiClient.BASE_URL

Route = Any  # a body, an error status, or a callable taking the query params

FAIL = object()
AUTH_FAIL = object()  # the platform refuses the credential, not the request
ME_OK = {"id": "42"}  # the credential probe succeeds


def _resp(body: Any, status: int = 200) -> MagicMock:
    mock_resp = MagicMock()
    mock_resp.status_code = status
    mock_resp.headers = {}
    mock_resp.text = SECRET
    mock_resp.json.return_value = body
    return mock_resp


def denied(status: int) -> dict[str, Any]:
    """The error shape the platform uses when a token may not read one object."""
    return {
        "status": status,
        "body": {"error": {"type": "OAuthException", "code": 200, "message": SECRET}},
    }


def make_client(routes: dict[str, Route]) -> tuple[MetaAdsApiClient, list[tuple]]:
    """A client whose GETs are answered from ``routes`` (path -> body)."""
    client = MetaAdsApiClient("token", "act_111")
    calls: list[tuple] = []

    async def fake_get(url: str, params: Any = None, **_: Any) -> MagicMock:
        path = url[len(_BASE) :]
        calls.append((path, dict(params or {})))
        route = routes.get(path)
        if route is AUTH_FAIL:
            return _resp({"error": {"message": SECRET, "code": 190}}, 400)
        if isinstance(route, dict) and "status" in route:
            return _resp(route["body"], route["status"])
        if route is None or route is FAIL:
            return _resp({"error": {"message": SECRET, "code": 100}}, 400)
        if callable(route):
            route = route(params or {})
        return _resp(route)

    client._http = MagicMock()
    client._http.get = AsyncMock(side_effect=fake_get)
    return client, calls


@pytest.fixture(autouse=True)
def fresh_id_binding_cache() -> Iterator[None]:
    clear_id_binding_cache()
    yield
    clear_id_binding_cache()


async def verify(
    client: MetaAdsApiClient,
    arguments: dict[str, Any],
    allowed: frozenset[str] = ALLOWED,
) -> None:
    await verify_ids(client, arguments, allowed_account_ids=allowed)


def business(biz: str | None) -> dict[str, Any]:
    """An ad account's ``business`` read; ``None`` for an account without one."""
    return {"id": "act_111"} if biz is None else {"business": {"id": biz}}


def pages(*pages: list[str]) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """A paged listing: page N carries cursor ``cN`` to page N+1."""

    def answer(params: dict[str, Any]) -> dict[str, Any]:
        after = params.get("after")
        index = 0 if after is None else int(after[1:])
        body: dict[str, Any] = {"data": [{"id": i} for i in pages[index]]}
        if index + 1 < len(pages):
            body["paging"] = {
                "cursors": {"after": f"c{index + 1}"},
                "next": "https://graph.facebook.com/next",
            }
        return body

    return answer
