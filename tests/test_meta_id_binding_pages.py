"""Pages, lead forms and videos named by a Meta call are bound to the allow-list.

A page is confirmed through the business that owns it, the business's client
pages or an allowed account's promoted pages; a lead form through its page;
a video through an allowed account's video library. The fakes live in
``tests/_meta_id_binding_fakes.py``.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from mureo.core.auth_failure import PlatformAuthError
from mureo.meta_ads.id_binding import IdBindingRefused
from tests._meta_id_binding_fakes import (
    AUTH_FAIL,
    ME_OK,
    business,
    denied,
    fresh_id_binding_cache,  # noqa: F401 — a fixture
    make_client,
    pages,
    verify,
)

_PAGE_READ = ("/300", {"fields": "fan_count,business{id}"})
_ACCOUNT_READ = ("/act_111", {"fields": "business"})
_FORM_READ = ("/222", {"fields": "questions,page{id}"})


def _page(biz: str | None) -> dict[str, Any]:
    """A page's read; ``None`` for a page no business portfolio owns."""
    body: dict[str, Any] = {"fan_count": 12}
    return body if biz is None else {**body, "business": {"id": biz}}


def _foreign_page(promoted: list[str], client_pages: list[str]) -> dict[str, Any]:
    """Routes for page 300 owned by business 123, not the account's 900."""
    return {
        "/300": _page("123"),
        "/act_111": business("900"),
        "/act_111/promote_pages": pages(promoted),
        "/900/client_pages": pages(client_pages),
    }


_TWO_ACCOUNTS = frozenset({"111", "222"})


def _two_accounts(promoted_111: list[str], promoted_222: list[str]) -> dict[str, Any]:
    """Two allowed accounts, of businesses 900 and 901, with no client pages."""
    return {
        "/act_111": business("900"),
        "/act_222": business("901"),
        "/act_111/promote_pages": pages(promoted_111),
        "/act_222/promote_pages": pages(promoted_222),
        "/900/client_pages": pages([]),
        "/901/client_pages": pages([]),
    }


@pytest.mark.unit
@pytest.mark.asyncio
class TestPage:
    async def test_owned_by_the_accounts_business(self) -> None:
        client, calls = make_client({"/300": _page("900"), "/act_111": business("900")})
        await verify(client, {"page_id": "300"})
        assert calls == [_PAGE_READ, _ACCOUNT_READ]

    async def test_page_no_business_owns_is_kind_checked_only(self) -> None:
        client, calls = make_client({"/300": _page(None)})
        await verify(client, {"page_id": "300"})
        assert calls == [_PAGE_READ]

    @pytest.mark.parametrize("ref", [{}, None, ""])
    async def test_business_without_an_id_refused(self, ref: Any) -> None:
        client, calls = make_client(
            {"/300": {"fan_count": 12, "business": ref}, "/act_111": business("900")}
        )
        with pytest.raises(IdBindingRefused, match="page_id '300'"):
            await verify(client, {"page_id": "300"})
        assert calls == [_PAGE_READ]

    async def test_promoted_from_the_allowed_account(self) -> None:
        client, calls = make_client(_foreign_page(["300"], []))
        await verify(client, {"page_id": "300"})
        assert [c[0] for c in calls] == ["/300", "/act_111", "/act_111/promote_pages"]
        assert calls[-1][1]["fields"] == "id"
        assert "filtering" not in calls[-1][1]

    async def test_client_page_of_the_allowed_business(self) -> None:
        client, calls = make_client(_foreign_page(["1"], ["300"]))
        await verify(client, {"page_id": "300"})
        assert [c[0] for c in calls] == [
            "/300",
            "/act_111",
            "/act_111/promote_pages",
            "/900/client_pages",
        ]

    async def test_account_without_a_business_is_read_once(self) -> None:
        client, calls = make_client(
            {
                "/300": _page("123"),
                "/act_111": business(None),
                "/act_111/promote_pages": pages(["1"]),
            }
        )
        with pytest.raises(IdBindingRefused, match="page_id '300'"):
            await verify(client, {"page_id": "300"})
        assert calls == [
            _PAGE_READ,
            _ACCOUNT_READ,
            ("/act_111/promote_pages", {"fields": "id", "limit": 100}),
        ]

    async def test_owned_by_the_second_accounts_business(self) -> None:
        client, calls = make_client(
            {
                "/300": _page("901"),
                "/act_111": business("900"),
                "/act_222": business("901"),
            }
        )
        await verify(client, {"page_id": "300"}, _TWO_ACCOUNTS)
        assert [c[0] for c in calls] == ["/300", "/act_111", "/act_222"]

    async def test_promoted_from_the_second_account(self) -> None:
        client, calls = make_client(
            {**_two_accounts(["1"], ["300"]), "/300": _page("123")}
        )
        await verify(client, {"page_id": "300"}, _TWO_ACCOUNTS)
        assert [c[0] for c in calls] == [
            "/300",
            "/act_111",
            "/act_222",
            "/act_111/promote_pages",
            "/act_222/promote_pages",
        ]

    async def test_related_to_neither_account_refused(self) -> None:
        client, calls = make_client(
            {**_two_accounts(["1"], ["2"]), "/300": _page("123")}
        )
        with pytest.raises(IdBindingRefused, match="page_id '300'"):
            await verify(client, {"page_id": "300"}, _TWO_ACCOUNTS)
        assert [c[0] for c in calls] == [
            "/300",
            "/act_111",
            "/act_222",
            "/act_111/promote_pages",
            "/act_222/promote_pages",
            "/900/client_pages",
            "/901/client_pages",
        ]

    async def test_other_business_in_no_listing_refused(self) -> None:
        client, calls = make_client(_foreign_page(["1"], ["2"]))
        with pytest.raises(IdBindingRefused, match="page_id '300'"):
            await verify(client, {"page_id": "300"})
        assert [c[0] for c in calls][-1] == "/900/client_pages"

    async def test_not_a_page_refused(self) -> None:
        client, calls = make_client(
            {"/300": {"business": {"id": "900"}}, "/act_111": business("900")}
        )
        with pytest.raises(IdBindingRefused):
            await verify(client, {"page_id": "300"})
        assert calls == [_PAGE_READ]

    @pytest.mark.parametrize("status", [400, 403])
    async def test_unreadable_page_refused_when_the_credential_works(
        self, status: int
    ) -> None:
        client, calls = make_client({"/300": denied(status), "/me": ME_OK})
        with pytest.raises(IdBindingRefused):
            await verify(client, {"page_id": "300"})
        assert [c[0] for c in calls] == ["/300", "/me"]

    async def test_dead_credential_is_reported_as_itself(self) -> None:
        client, calls = make_client({"/300": AUTH_FAIL, "/me": AUTH_FAIL})
        with pytest.raises(PlatformAuthError, match=r"path=/300\)"):
            await verify(client, {"page_id": "300"})
        assert [c[0] for c in calls] == ["/300", "/me"]

    @pytest.mark.parametrize("value", ["30/x", "300?fields=id", "abc"])
    async def test_malformed_refused_without_request(self, value: str) -> None:
        client, calls = make_client({})
        with pytest.raises(IdBindingRefused, match="page_id must be a numeric id"):
            await verify(client, {"page_id": value})
        assert calls == []

    async def test_second_call_makes_no_request(self) -> None:
        client, calls = make_client(_foreign_page(["300"], []))
        await verify(client, {"page_id": "300"})
        count = len(calls)
        await verify(client, {"page_id": "300"})
        assert len(calls) == count


@pytest.mark.unit
@pytest.mark.asyncio
class TestForm:
    async def test_page_reference_missing_refused(self) -> None:
        client, calls = make_client({"/222": {"questions": []}})
        with pytest.raises(IdBindingRefused, match="form_id '222'"):
            await verify(client, {"form_id": "222"})
        assert calls == [_FORM_READ]

    async def test_page_reference_not_a_numeric_id_refused(self) -> None:
        client, calls = make_client(
            {"/222": {"questions": [], "page": {"id": "300/leads"}}}
        )
        with pytest.raises(IdBindingRefused, match="form_id '222'"):
            await verify(client, {"form_id": "222"})
        assert calls == [_FORM_READ]
        assert not [c for c in calls if "300/leads" in c[0]]

    async def test_page_of_the_form_bound(self) -> None:
        client, calls = make_client(
            {
                "/222": {"questions": [], "page": {"id": "300"}},
                "/300": _page("900"),
                "/act_111": business("900"),
            }
        )
        await verify(client, {"form_id": "222"})
        assert calls == [_FORM_READ, _PAGE_READ, _ACCOUNT_READ]

    async def test_page_of_another_business_in_no_listing_refused(self) -> None:
        routes = _foreign_page(["1"], ["2"])
        client, _ = make_client(
            {**routes, "/222": {"questions": [], "page": {"id": "300"}}}
        )
        with pytest.raises(IdBindingRefused, match="form_id '222'"):
            await verify(client, {"form_id": "222"})

    async def test_page_that_is_not_a_page_refused(self) -> None:
        client, calls = make_client(
            {
                "/222": {"questions": [], "page": {"id": "300"}},
                "/300": {"business": {"id": "900"}},
            }
        )
        with pytest.raises(IdBindingRefused):
            await verify(client, {"form_id": "222"})
        assert calls == [_FORM_READ, _PAGE_READ]

    async def test_not_a_form_refused(self) -> None:
        client, calls = make_client(
            {"/222": {"id": "222", "page": {"id": "300"}}, "/300": _page(None)}
        )
        with pytest.raises(IdBindingRefused):
            await verify(client, {"form_id": "222"})
        assert calls == [_FORM_READ]


def _id_filter(video: str) -> str:
    return json.dumps([{"field": "id", "operator": "IN", "value": [video]}])


@pytest.mark.unit
@pytest.mark.asyncio
class TestVideo:
    async def test_in_the_allowed_accounts_library(self) -> None:
        client, calls = make_client({"/act_111/advideos": pages(["400"])})
        await verify(client, {"video_id": "400"})
        assert calls == [
            (
                "/act_111/advideos",
                {"fields": "id", "limit": 100, "filtering": _id_filter("400")},
            )
        ]

    async def test_not_in_the_library_refused(self) -> None:
        client, calls = make_client({"/act_111/advideos": pages([])})
        with pytest.raises(IdBindingRefused, match="video_id '400'"):
            await verify(client, {"video_id": "400"})
        assert len(calls) == 1

    async def test_filter_ignored_by_the_platform_refused(self) -> None:
        client, calls = make_client({"/act_111/advideos": pages(["1", "2"], ["3"])})
        with pytest.raises(IdBindingRefused):
            await verify(client, {"video_id": "400"})
        assert [c[1].get("after") for c in calls] == [None, "c1"]
        assert all(c[1]["filtering"] == _id_filter("400") for c in calls)

    async def test_in_the_second_allowed_accounts_library(self) -> None:
        client, calls = make_client(
            {
                "/act_111/advideos": pages([]),
                "/act_222/advideos": pages(["400"]),
            }
        )
        await verify(client, {"video_id": "400"}, frozenset({"111", "222"}))
        assert [c[0] for c in calls] == ["/act_111/advideos", "/act_222/advideos"]
