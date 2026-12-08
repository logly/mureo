"""Object ids named by a Meta call are bound to the run's ad-account allow-list.

Driven through the real :class:`MetaAdsApiClient` with its HTTP layer
replaced (``client._http.get``), the same seam ``tests/test_meta_ads_client.py``
uses, so the reads go through the client's own request path (throttle,
error mapping) exactly as they do in a tool call.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from mureo.core.auth_failure import PlatformAuthError
from mureo.mcp.tools_meta_ads import TOOLS
from mureo.meta_ads import id_binding
from mureo.meta_ads.client import MetaAdsApiClient
from mureo.meta_ads.id_binding import (
    FORMAT_CHECKED_ID_ARGUMENTS,
    IdBindingRefused,
    clear_id_binding_cache,
    verify_ids,
)

_ALLOWED = frozenset({"act_111"})
_BASE = MetaAdsApiClient.BASE_URL
_SECRET = "RESPONSE-MARKER-5eed"

Route = Any  # a body, an error status, or a callable taking the query params


def _resp(body: Any, status: int = 200) -> MagicMock:
    mock_resp = MagicMock()
    mock_resp.status_code = status
    mock_resp.headers = {}
    mock_resp.text = _SECRET
    mock_resp.json.return_value = body
    return mock_resp


_FAIL = object()
_AUTH_FAIL = object()  # the platform refuses the credential, not the request
_ME_OK = {"id": "42"}  # the credential probe succeeds


def _denied(status: int) -> dict[str, Any]:
    """The error shape the platform uses when a token may not read one object."""
    return {
        "status": status,
        "body": {"error": {"type": "OAuthException", "code": 200, "message": _SECRET}},
    }


def _client(routes: dict[str, Route]) -> tuple[MetaAdsApiClient, list[tuple]]:
    """A client whose GETs are answered from ``routes`` (path -> body)."""
    client = MetaAdsApiClient("token", "act_111")
    calls: list[tuple] = []

    async def fake_get(url: str, params: Any = None, **_: Any) -> MagicMock:
        path = url[len(_BASE) :]
        calls.append((path, dict(params or {})))
        route = routes.get(path)
        if route is _AUTH_FAIL:
            return _resp({"error": {"message": _SECRET, "code": 190}}, 400)
        if isinstance(route, dict) and "status" in route:
            return _resp(route["body"], route["status"])
        if route is None or route is _FAIL:
            return _resp({"error": {"message": _SECRET, "code": 100}}, 400)
        if callable(route):
            route = route(params or {})
        return _resp(route)

    client._http = MagicMock()
    client._http.get = AsyncMock(side_effect=fake_get)
    return client, calls


@pytest.fixture(autouse=True)
def _fresh_cache() -> Iterator[None]:
    clear_id_binding_cache()
    yield
    clear_id_binding_cache()


async def _verify(
    client: MetaAdsApiClient,
    arguments: dict[str, Any],
    allowed: frozenset[str] = _ALLOWED,
) -> None:
    await verify_ids(client, arguments, allowed_account_ids=allowed)


# ---------------------------------------------------------------------------
# Account-owned objects: kind key + account_id
# ---------------------------------------------------------------------------

_ACCOUNT_RULES = [
    ("campaign_id", "account_id,objective", "objective"),
    ("ad_set_id", "account_id,billing_event", "billing_event"),
    ("ad_id", "account_id,adset_id", "adset_id"),
    ("audience_id", "account_id,subtype", "subtype"),
    ("source_audience_id", "account_id,subtype", "subtype"),
    ("rule_id", "account_id,evaluation_spec", "evaluation_spec"),
]


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize(("name", "fields", "kind"), _ACCOUNT_RULES)
class TestAccountOwnedRules:
    async def test_accepted_when_kind_present_and_owner_allowed(
        self, name: str, fields: str, kind: str
    ) -> None:
        client, calls = _client({"/555": {"account_id": "111", kind: "X"}})
        await _verify(client, {name: "555"})
        assert calls == [("/555", {"fields": fields})]

    async def test_refused_when_kind_key_absent(
        self, name: str, fields: str, kind: str
    ) -> None:
        client, _ = _client({"/555": {"account_id": "111", "other": "X"}})
        with pytest.raises(IdBindingRefused):
            await _verify(client, {name: "555"})

    async def test_refused_when_owner_outside_allow_list(
        self, name: str, fields: str, kind: str
    ) -> None:
        client, _ = _client({"/555": {"account_id": "999", kind: "X"}})
        with pytest.raises(IdBindingRefused):
            await _verify(client, {name: "555"})

    async def test_refused_when_read_fails(
        self, name: str, fields: str, kind: str
    ) -> None:
        client, _ = _client({"/555": _FAIL})
        with pytest.raises(IdBindingRefused):
            await _verify(client, {name: "555"})

    async def test_refused_when_response_not_a_mapping(
        self, name: str, fields: str, kind: str
    ) -> None:
        client, _ = _client({"/555": ["account_id", "111", kind]})
        with pytest.raises(IdBindingRefused):
            await _verify(client, {name: "555"})

    async def test_refused_credential_is_reported_as_itself(
        self, name: str, fields: str, kind: str
    ) -> None:
        client, calls = _client({"/555": _AUTH_FAIL, "/me": _AUTH_FAIL})
        with pytest.raises(PlatformAuthError, match=r"path=/555\)"):
            await _verify(client, {name: "555"})
        # Nothing was confirmed, so the next call reads again.
        with pytest.raises(PlatformAuthError):
            await _verify(client, {name: "555"})
        assert [c[0] for c in calls] == ["/555", "/me", "/555", "/me"]
        assert calls[1] == ("/me", {"fields": "id"})


@pytest.mark.unit
@pytest.mark.asyncio
class TestUnreadableObject:
    @pytest.mark.parametrize("status", [400, 403])
    async def test_refused_when_the_credential_works(self, status: int) -> None:
        client, calls = _client({"/555": _denied(status), "/me": _ME_OK})
        with pytest.raises(IdBindingRefused) as excinfo:
            await _verify(client, {"campaign_id": "555"})
        assert _SECRET not in str(excinfo.value)
        # Nothing was cached, so the next call reads again.
        with pytest.raises(IdBindingRefused):
            await _verify(client, {"campaign_id": "555"})
        assert [c[0] for c in calls] == ["/555", "/me", "/555", "/me"]

    async def test_probe_failing_otherwise_keeps_the_original_error(self) -> None:
        client, _ = _client({"/555": _AUTH_FAIL, "/me": _FAIL})
        with pytest.raises(PlatformAuthError) as excinfo:
            await _verify(client, {"campaign_id": "555"})
        assert "path=/555)" in str(excinfo.value)

    async def test_probe_failing_on_the_listing_path(self) -> None:
        client, _ = _client({"/act_111/adspixels": _AUTH_FAIL, "/me": _AUTH_FAIL})
        with pytest.raises(PlatformAuthError):
            await _verify(client, {"pixel_id": "666"})


@pytest.mark.unit
@pytest.mark.asyncio
class TestCreative:
    async def test_accepted_on_owner_alone(self) -> None:
        client, calls = _client({"/555": {"account_id": "111"}})
        await _verify(client, {"creative_id": "555"})
        assert calls == [("/555", {"fields": "account_id"})]

    async def test_refused_without_account_id(self) -> None:
        client, _ = _client({"/555": {"id": "555"}})
        with pytest.raises(IdBindingRefused):
            await _verify(client, {"creative_id": "555"})

    async def test_refused_for_foreign_account(self) -> None:
        client, _ = _client({"/555": {"account_id": "999"}})
        with pytest.raises(IdBindingRefused):
            await _verify(client, {"creative_id": "555"})


@pytest.mark.unit
@pytest.mark.asyncio
class TestAccountComparison:
    async def test_prefix_insensitive_both_ways(self) -> None:
        client, _ = _client({"/555": {"account_id": "act_111", "objective": "X"}})
        await _verify(client, {"campaign_id": "555"}, frozenset({"111"}))

    async def test_any_of_several_allowed_accounts(self) -> None:
        client, _ = _client({"/555": {"account_id": "222", "objective": "X"}})
        await _verify(client, {"campaign_id": "555"}, frozenset({"act_111", "222"}))

    async def test_empty_allow_list_refuses(self) -> None:
        client, _ = _client({"/555": {"account_id": "111", "objective": "X"}})
        with pytest.raises(IdBindingRefused):
            await _verify(client, {"campaign_id": "555"}, frozenset())


# ---------------------------------------------------------------------------
# Business-owned objects
# ---------------------------------------------------------------------------


def _business(biz: str | None) -> dict[str, Any]:
    return {"id": "act_111"} if biz is None else {"business": {"id": biz}}


@pytest.mark.unit
@pytest.mark.asyncio
class TestCatalog:
    async def test_owned_by_the_accounts_business(self) -> None:
        client, calls = _client(
            {
                "/777": {"vertical": "commerce", "business": {"id": "900"}},
                "/act_111": _business("900"),
            }
        )
        await _verify(client, {"catalog_id": "777"})
        assert calls[0] == ("/777", {"fields": "vertical,business{id}"})
        assert calls[1] == ("/act_111", {"fields": "business"})

    async def test_listed_under_client_product_catalogs(self) -> None:
        client, calls = _client(
            {
                "/777": {"vertical": "commerce", "business": {"id": "123"}},
                "/act_111": _business("900"),
                "/900/client_product_catalogs": {"data": [{"id": "777"}]},
            }
        )
        await _verify(client, {"catalog_id": "777"})
        assert calls[-1][0] == "/900/client_product_catalogs"
        assert calls[-1][1]["fields"] == "id"

    async def test_neither_refused(self) -> None:
        client, _ = _client(
            {
                "/777": {"vertical": "commerce", "business": {"id": "123"}},
                "/act_111": _business("900"),
                "/900/client_product_catalogs": {"data": [{"id": "778"}]},
            }
        )
        with pytest.raises(IdBindingRefused):
            await _verify(client, {"catalog_id": "777"})

    async def test_kind_key_absent_refused(self) -> None:
        client, _ = _client(
            {"/777": {"business": {"id": "900"}}, "/act_111": _business("900")}
        )
        with pytest.raises(IdBindingRefused):
            await _verify(client, {"catalog_id": "777"})

    async def test_account_without_business_contributes_nothing(self) -> None:
        client, _ = _client(
            {
                "/777": {"vertical": "commerce", "business": {"id": "900"}},
                "/act_111": _business(None),
            }
        )
        with pytest.raises(IdBindingRefused):
            await _verify(client, {"catalog_id": "777"})

    async def test_business_read_failure_refused(self) -> None:
        client, _ = _client(
            {"/777": {"vertical": "commerce", "business": {"id": "900"}}}
        )
        with pytest.raises(IdBindingRefused):
            await _verify(client, {"catalog_id": "777"})


@pytest.mark.unit
@pytest.mark.asyncio
class TestProduct:
    _FIELDS = "retailer_id,product_catalog{id,business{id}}"

    async def test_catalog_business_owned(self) -> None:
        client, calls = _client(
            {
                "/444": {
                    "retailer_id": "sku",
                    "product_catalog": {"id": "777", "business": {"id": "900"}},
                },
                "/act_111": _business("900"),
            }
        )
        await _verify(client, {"product_id": "444"})
        assert calls[0] == ("/444", {"fields": self._FIELDS})

    async def test_catalog_listed_under_client_catalogs(self) -> None:
        client, _ = _client(
            {
                "/444": {
                    "retailer_id": "sku",
                    "product_catalog": {"id": "777", "business": {"id": "123"}},
                },
                "/act_111": _business("900"),
                "/900/client_product_catalogs": {"data": [{"id": "777"}]},
            }
        )
        await _verify(client, {"product_id": "444"})

    async def test_foreign_catalog_refused(self) -> None:
        client, _ = _client(
            {
                "/444": {
                    "retailer_id": "sku",
                    "product_catalog": {"id": "777", "business": {"id": "123"}},
                },
                "/act_111": _business("900"),
                "/900/client_product_catalogs": {"data": []},
            }
        )
        with pytest.raises(IdBindingRefused):
            await _verify(client, {"product_id": "444"})

    async def test_not_a_product_refused(self) -> None:
        client, _ = _client(
            {
                "/444": {"product_catalog": {"id": "777", "business": {"id": "900"}}},
                "/act_111": _business("900"),
            }
        )
        with pytest.raises(IdBindingRefused):
            await _verify(client, {"product_id": "444"})

    async def test_missing_catalog_refused(self) -> None:
        client, _ = _client(
            {"/444": {"retailer_id": "sku"}, "/act_111": _business("900")}
        )
        with pytest.raises(IdBindingRefused):
            await _verify(client, {"product_id": "444"})


@pytest.mark.unit
@pytest.mark.asyncio
class TestStudyAndBusiness:
    # Split tests are created and listed under ``/{ad_account_id}/ad_studies``.
    _STUDY = {"type": "SPLIT_TEST"}
    _LISTED = {"/333": _STUDY, "/act_111/ad_studies": {"data": [{"id": "333"}]}}

    async def test_study_listed_under_allowed_account(self) -> None:
        client, calls = _client(self._LISTED)
        await _verify(client, {"study_id": "333"})
        assert calls[0] == ("/333", {"fields": "type"})
        assert calls[1][0] == "/act_111/ad_studies"

    async def test_study_of_allowed_business_not_listed_refused(self) -> None:
        client, _ = _client(
            {
                "/333": {"type": "SPLIT_TEST", "business": {"id": "900"}},
                "/act_111": _business("900"),
                "/act_111/ad_studies": _pages(["334"]),
            }
        )
        with pytest.raises(IdBindingRefused):
            await _verify(client, {"study_id": "333"})

    async def test_study_kind_absent_refused(self) -> None:
        client, calls = _client({**self._LISTED, "/333": {"id": "333"}})
        with pytest.raises(IdBindingRefused):
            await _verify(client, {"study_id": "333"})
        assert [c[0] for c in calls] == ["/333"]

    async def test_study_listed_on_second_allowed_account(self) -> None:
        routes = {"/333": self._STUDY, "/act_111/ad_studies": _pages(["1"])}
        client, _ = _client({**routes, "/act_222/ad_studies": _pages(["333"])})
        await _verify(client, {"study_id": "333"}, frozenset({"111", "222"}))

    async def test_study_found_after_paging(self) -> None:
        paged = {"/act_111/ad_studies": _pages(["1"], ["333"])}
        client, calls = _client({**self._LISTED, **paged})
        await _verify(client, {"study_id": "333"})
        assert [c[1].get("after") for c in calls[1:]] == [None, "c1"]

    async def test_study_beyond_page_cap_refused(self) -> None:
        cap = id_binding.LISTING_PAGE_CAP
        pages = [[str(i)] for i in range(cap)] + [["333"]]
        client, calls = _client({**self._LISTED, "/act_111/ad_studies": _pages(*pages)})
        with pytest.raises(IdBindingRefused):
            await _verify(client, {"study_id": "333"})
        assert len(calls) == cap + 1

    async def test_study_listing_read_failure_refused(self) -> None:
        client, _ = _client({"/333": self._STUDY})
        with pytest.raises(IdBindingRefused):
            await _verify(client, {"study_id": "333"})

    async def test_study_second_call_makes_no_request(self) -> None:
        client, calls = _client(self._LISTED)
        await _verify(client, {"study_id": "333"})
        await _verify(client, {"study_id": "333"})
        assert len(calls) == 2

    async def test_business_id_of_allowed_account(self) -> None:
        client, calls = _client({"/act_111": _business("900")})
        await _verify(client, {"business_id": "900"})
        assert calls == [("/act_111", {"fields": "business"})]

    async def test_business_id_of_second_allowed_account(self) -> None:
        client, _ = _client(
            {"/act_111": _business("900"), "/act_222": _business("901")}
        )
        await _verify(client, {"business_id": "901"}, frozenset({"111", "act_222"}))

    async def test_foreign_business_id_refused(self) -> None:
        client, _ = _client({"/act_111": _business("900")})
        with pytest.raises(IdBindingRefused):
            await _verify(client, {"business_id": "123"})


# ---------------------------------------------------------------------------
# Account listings: pixels and Instagram accounts
# ---------------------------------------------------------------------------


def _pages(*pages: list[str]) -> Callable[[dict[str, Any]], dict[str, Any]]:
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


@pytest.mark.unit
@pytest.mark.asyncio
class TestPixel:
    async def test_listed_on_first_page(self) -> None:
        client, calls = _client({"/act_111/adspixels": _pages(["666"])})
        await _verify(client, {"pixel_id": "666"})
        assert calls[0][1]["fields"] == "id"

    async def test_found_after_paging(self) -> None:
        client, calls = _client({"/act_111/adspixels": _pages(["1"], ["2"], ["666"])})
        await _verify(client, {"pixel_id": "666"})
        assert [c[1].get("after") for c in calls] == [None, "c1", "c2"]

    async def test_not_listed_refused(self) -> None:
        client, _ = _client({"/act_111/adspixels": _pages(["1"], ["2"])})
        with pytest.raises(IdBindingRefused):
            await _verify(client, {"pixel_id": "666"})

    async def test_page_cap_reached_refused(self) -> None:
        cap = id_binding.LISTING_PAGE_CAP
        pages = [[str(i)] for i in range(cap)] + [["666"]]
        client, calls = _client({"/act_111/adspixels": _pages(*pages)})
        with pytest.raises(IdBindingRefused):
            await _verify(client, {"pixel_id": "666"})
        assert len(calls) == cap

    async def test_listed_on_another_allowed_account(self) -> None:
        client, _ = _client(
            {
                "/act_111/adspixels": _pages(["1"]),
                "/act_222/adspixels": _pages(["666"]),
            }
        )
        await _verify(client, {"pixel_id": "666"}, frozenset({"111", "222"}))

    async def test_listing_read_failure_refused(self) -> None:
        client, _ = _client({})
        with pytest.raises(IdBindingRefused):
            await _verify(client, {"pixel_id": "666"})


@pytest.mark.unit
@pytest.mark.asyncio
class TestInstagram:
    async def test_listed_under_instagram_accounts(self) -> None:
        client, _ = _client({"/act_111/instagram_accounts": _pages(["888"])})
        await _verify(client, {"ig_user_id": "888"})

    async def test_listed_under_connected_instagram_accounts(self) -> None:
        client, _ = _client(
            {
                "/act_111/instagram_accounts": _pages(["1"]),
                "/act_111/connected_instagram_accounts": _pages(["2"], ["888"]),
            }
        )
        await _verify(client, {"ig_user_id": "888"})

    async def test_listed_nowhere_refused(self) -> None:
        client, _ = _client(
            {
                "/act_111/instagram_accounts": _pages(["1"]),
                "/act_111/connected_instagram_accounts": _pages(["2"]),
            }
        )
        with pytest.raises(IdBindingRefused):
            await _verify(client, {"ig_user_id": "888"})


@pytest.mark.unit
@pytest.mark.asyncio
class TestForm:
    async def test_kind_only(self) -> None:
        client, calls = _client({"/222": {"questions": []}})
        await _verify(client, {"form_id": "222"})
        assert calls == [("/222", {"fields": "questions"})]

    async def test_not_a_form_refused(self) -> None:
        client, _ = _client({"/222": {"id": "222", "name": "a catalog"}})
        with pytest.raises(IdBindingRefused):
            await _verify(client, {"form_id": "222"})


# ---------------------------------------------------------------------------
# Form of the value, message, scope of the walk
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.asyncio
class TestValueForm:
    @pytest.mark.parametrize(
        "value", ["12a", "-5", " 12", "\u0661\u0662", -5, 1.5, {"id": 1}]
    )
    async def test_non_numeric_refused_without_request(self, value: Any) -> None:
        client, calls = _client({})
        with pytest.raises(IdBindingRefused, match="campaign_id must be a numeric"):
            await _verify(client, {"campaign_id": value})
        assert calls == []

    async def test_bool_refused_without_request(self) -> None:
        client, calls = _client({})
        with pytest.raises(IdBindingRefused, match="must be a numeric id"):
            await _verify(client, {"campaign_id": True})
        assert calls == []

    async def test_int_value_accepted(self) -> None:
        client, calls = _client({"/555": {"account_id": "111", "objective": "X"}})
        await _verify(client, {"campaign_id": 555})
        assert calls[0][0] == "/555"

    @pytest.mark.parametrize("value", [None, ""])
    async def test_empty_skipped(self, value: Any) -> None:
        client, calls = _client({})
        await _verify(client, {"campaign_id": value})
        assert calls == []

    @pytest.mark.parametrize("value", [["555"], ("555",), [], {"555": "555"}])
    async def test_collection_value_refused_without_request(self, value: Any) -> None:
        client, calls = _client({"/555": {"account_id": "111", "objective": "X"}})
        with pytest.raises(IdBindingRefused, match="campaign_id must be a numeric"):
            await _verify(client, {"campaign_id": value})
        assert calls == []

    async def test_malformed_value_refuses_before_any_request(self) -> None:
        client, calls = _client({})
        with pytest.raises(IdBindingRefused):
            await _verify(client, {"ad_id": "5", "campaign_id": "x"})
        assert calls == []

    async def test_unlisted_arguments_are_ignored(self) -> None:
        client, calls = _client({})
        await _verify(
            client,
            {
                "account_id": "act_999",
                "retailer_id": "sku-1",
                "promoted_object": {"x": 1},
            },
        )
        assert calls == []


_LIST_VALUED = frozenset({"product_ids", "excluded_publisher_list_ids"})
_BAD_FORMS = ["12?fields=x", "12#x", "12/edges", "12 3", "abc", "12a", "-5", 1.5]


def _shaped(name: str, value: Any) -> Any:
    """``value`` as the argument carries it: list arguments get a good element first."""
    return ["123", value] if name in _LIST_VALUED else value


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize("name", sorted(FORMAT_CHECKED_ID_ARGUMENTS))
class TestFormatCheckedArguments:
    @pytest.mark.parametrize("value", _BAD_FORMS)
    async def test_malformed_refused_without_request(
        self, name: str, value: Any
    ) -> None:
        client, calls = _client({})
        with pytest.raises(IdBindingRefused, match=f"{name} must be a numeric id"):
            await _verify(client, {name: _shaped(name, value)})
        assert calls == []

    @pytest.mark.parametrize("value", ["123456789", 123456789])
    async def test_digit_id_accepted_without_request(
        self, name: str, value: Any
    ) -> None:
        client, calls = _client({})
        await _verify(client, {name: _shaped(name, value)})
        assert calls == []

    async def test_malformed_refused_before_a_confirmed_read(self, name: str) -> None:
        client, calls = _client({"/555": {"account_id": "111", "objective": "X"}})
        with pytest.raises(IdBindingRefused):
            await _verify(client, {"campaign_id": "555", name: _shaped(name, "1/x")})
        assert calls == []


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize("name", sorted(_LIST_VALUED))
async def test_empty_list_argument_is_accepted(name: str) -> None:
    client, calls = _client({})
    await _verify(client, {name: []})
    assert calls == []


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize("name", sorted(FORMAT_CHECKED_ID_ARGUMENTS - _LIST_VALUED))
async def test_list_given_to_single_value_argument_refused(name: str) -> None:
    client, calls = _client({})
    with pytest.raises(IdBindingRefused, match=f"{name} must be a numeric id"):
        await _verify(client, {name: ["123"]})
    assert calls == []


@pytest.mark.unit
@pytest.mark.asyncio
class TestListedPagePostId:
    """``post_id`` may be the ``<page_id>_<post_id>`` id the post listing returns."""

    async def test_listed_id_of_the_page_accepted_without_request(self) -> None:
        client, calls = _client({})
        await _verify(client, {"page_id": "111", "post_id": "111_222"})
        assert calls == []

    async def test_listed_id_of_another_page_refused(self) -> None:
        client, calls = _client({})
        with pytest.raises(IdBindingRefused, match="post_id '999_222'") as excinfo:
            await _verify(client, {"page_id": "111", "post_id": "999_222"})
        assert excinfo.value.__cause__ is None
        assert calls == []

    async def test_listed_id_without_a_page_id_refused(self) -> None:
        client, calls = _client({})
        with pytest.raises(IdBindingRefused, match="post_id must be a numeric id"):
            await _verify(client, {"post_id": "111_222"})
        assert calls == []

    async def test_malformed_post_part_refused(self) -> None:
        client, calls = _client({})
        with pytest.raises(IdBindingRefused, match="post_id must be a numeric id"):
            await _verify(client, {"page_id": "111", "post_id": "111_2/x"})
        assert calls == []


@pytest.mark.unit
def test_list_valued_format_arguments_match_the_schemas() -> None:
    arrays = {
        prop
        for tool in TOOLS
        for prop, schema in (tool.inputSchema.get("properties") or {}).items()
        if prop in FORMAT_CHECKED_ID_ARGUMENTS and schema.get("type") == "array"
    }
    assert arrays == _LIST_VALUED


@pytest.mark.unit
@pytest.mark.asyncio
class TestRefusalMessage:
    async def test_names_argument_and_value_only(self) -> None:
        client, _ = _client(
            {"/555": {"account_id": "999", "objective": _SECRET, "name": _SECRET}}
        )
        with pytest.raises(IdBindingRefused) as excinfo:
            await _verify(client, {"campaign_id": "555"})
        text = str(excinfo.value)
        assert text == (
            "campaign_id '555' could not be confirmed as an object of this "
            "client's configured ad accounts and was refused."
        )
        assert _SECRET not in text
        assert "999" not in text

    async def test_read_error_text_not_leaked(self) -> None:
        client, _ = _client({"/555": _FAIL})
        with pytest.raises(IdBindingRefused) as excinfo:
            await _verify(client, {"campaign_id": "555"})
        assert _SECRET not in str(excinfo.value)
        assert excinfo.value.__cause__ is None


@pytest.mark.unit
def test_refusal_is_a_value_error() -> None:
    assert issubclass(IdBindingRefused, ValueError)


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.asyncio
class TestCache:
    async def test_second_call_makes_no_request(self) -> None:
        client, calls = _client({"/555": {"account_id": "111", "objective": "X"}})
        await _verify(client, {"campaign_id": "555"})
        await _verify(client, {"campaign_id": "555"})
        assert len(calls) == 1

    async def test_refused_id_is_asked_again(self) -> None:
        client, calls = _client({"/555": {"account_id": "999", "objective": "X"}})
        for _ in range(2):
            with pytest.raises(IdBindingRefused):
                await _verify(client, {"campaign_id": "555"})
        assert len(calls) == 2

    async def test_keyed_by_allow_list(self) -> None:
        client, calls = _client({"/555": {"account_id": "111", "objective": "X"}})
        await _verify(client, {"campaign_id": "555"})
        with pytest.raises(IdBindingRefused):
            await _verify(client, {"campaign_id": "555"}, frozenset({"222"}))
        assert len(calls) == 2

    async def test_keyed_by_rule(self) -> None:
        client, calls = _client({"/555": {"account_id": "111", "objective": "X"}})
        await _verify(client, {"campaign_id": "555"})
        with pytest.raises(IdBindingRefused):
            await _verify(client, {"ad_set_id": "555"})
        assert len(calls) == 2

    async def test_account_business_cached(self) -> None:
        client, calls = _client({"/act_111": _business("900")})
        await _verify(client, {"business_id": "900"})
        clear_ids = [c for c in calls if c[0] == "/act_111"]
        await _verify(client, {"business_id": "900"}, frozenset({"111", "222"}))
        assert [c for c in calls if c[0] == "/act_111"] == clear_ids

    async def test_bounded(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(id_binding, "CACHE_MAX_ENTRIES", 2)
        client, calls = _client(
            {f"/{i}": {"account_id": "111", "objective": "X"} for i in (1, 2, 3)}
        )
        for i in (1, 2, 3):
            await _verify(client, {"campaign_id": str(i)})
        await _verify(client, {"campaign_id": "3"})
        assert len(calls) == 3
        await _verify(client, {"campaign_id": "1"})
        assert len(calls) == 4
