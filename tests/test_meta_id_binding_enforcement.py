"""Meta tool calls check the object ids they name before any request is sent.

Driven through ``mureo.mcp.tools_meta_ads.handle_tool`` with the real opener,
the real ``MetaAdsApiClient`` (its HTTP layer replaced at ``client._http``),
and a runtime context whose store declares ``meta_account_ids``, so the
allow-list reaches both ``resolve_account_id`` and the id check through the
same resolver a multi-account backend uses.
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mureo.client_factory import AccountIdRefused
from mureo.core.runtime_context import default_runtime_context, reset_runtime_context
from mureo.mcp import tools_meta_ads
from mureo.meta_ads.client import MetaAdsApiClient
from mureo.meta_ads.id_binding import IdBindingRefused, clear_id_binding_cache

_GROUP = "mureo.runtime_context_factory"
_BASE = MetaAdsApiClient.BASE_URL


class _FakeEP:
    def __init__(self, target: Any) -> None:
        self.name = "scoped"
        self._target = target

    def load(self) -> Any:
        return self._target


def _scope_to(monkeypatch: pytest.MonkeyPatch, accounts: list[str] | None) -> None:
    """Install a runtime context that declares ``accounts`` (or no scoping)."""
    if accounts is None:
        eps: list[_FakeEP] = []
    else:
        store = MagicMock(spec=[])
        store.meta_account_ids = accounts
        ctx = dataclasses.replace(default_runtime_context(), secret_store=store)
        eps = [_FakeEP(lambda: ctx)]

    def fake_entry_points(*, group: str) -> list[_FakeEP]:
        assert group == _GROUP
        return eps

    monkeypatch.setattr("mureo.core.runtime_context.entry_points", fake_entry_points)


@pytest.fixture(autouse=True)
def _reset() -> Iterator[None]:
    reset_runtime_context()
    clear_id_binding_cache()
    yield
    reset_runtime_context()
    clear_id_binding_cache()


def _resp(body: Any) -> MagicMock:
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.headers = {}
    mock_resp.json.return_value = body
    return mock_resp


class _Http:
    """Answers GET/POST from a path table and records every request."""

    def __init__(self, routes: dict[tuple[str, str], Any]) -> None:
        self.routes = routes
        self.calls: list[tuple[str, str]] = []
        self.mock = MagicMock()
        self.mock.get = AsyncMock(side_effect=self._answer("GET"))
        self.mock.post = AsyncMock(side_effect=self._answer("POST"))
        self.mock.delete = AsyncMock(side_effect=self._answer("DELETE"))
        self.mock.aclose = AsyncMock()

    def _answer(self, method: str) -> Any:
        async def answer(url: str, **_: Any) -> MagicMock:
            path = url[len(_BASE) :]
            self.calls.append((method, path))
            return _resp(self.routes.get((method, path), {"success": True}))

        return answer


@contextlib.contextmanager
def _live(http: _Http) -> Iterator[None]:
    """Patch the live opener to build a real client over ``http``."""
    creds = MagicMock(account_id="act_111")

    def build(_creds: Any, account_id: str, throttler: Any = None) -> Any:
        client = MetaAdsApiClient("token", account_id)
        client._http = http.mock
        return client

    with (
        patch("mureo.client_factory.byod_has", return_value=False),
        patch("mureo.auth.load_meta_ads_credentials", return_value=creds),
        patch(
            "mureo.auth.refresh_meta_token_if_needed",
            new=AsyncMock(return_value=creds),
        ),
        patch("mureo.auth.create_meta_ads_client", side_effect=build),
    ):
        yield


_FOREIGN_CAMPAIGN = {("GET", "/555"): {"account_id": "999", "objective": "X"}}
_OWN_CAMPAIGN = {("GET", "/555"): {"account_id": "111", "objective": "X"}}


@pytest.mark.unit
@pytest.mark.asyncio
class TestWithAllowList:
    async def test_write_with_foreign_id_refused_before_write(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _scope_to(monkeypatch, ["act_111"])
        http = _Http(_FOREIGN_CAMPAIGN)
        with _live(http), pytest.raises(IdBindingRefused, match="campaign_id"):
            await tools_meta_ads.handle_tool(
                "meta_ads_campaigns_pause",
                {"account_id": "act_111", "campaign_id": "555"},
            )
        assert [c for c in http.calls if c[0] != "GET"] == []

    async def test_delete_of_another_kind_refused(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _scope_to(monkeypatch, ["act_111"])
        http = _Http({("GET", "/777"): {"name": "a form", "business": {"id": "9"}}})
        with _live(http), pytest.raises(IdBindingRefused, match="catalog_id"):
            await tools_meta_ads.handle_tool(
                "meta_ads_catalogs_delete",
                {"account_id": "act_111", "catalog_id": "777"},
            )
        assert ("DELETE", "/777") not in http.calls

    async def test_read_with_foreign_id_refused(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _scope_to(monkeypatch, ["act_111"])
        http = _Http(_FOREIGN_CAMPAIGN)
        with _live(http), pytest.raises(IdBindingRefused):
            await tools_meta_ads.handle_tool(
                "meta_ads_campaigns_get",
                {"account_id": "act_111", "campaign_id": "555"},
            )
        assert http.calls == [("GET", "/555")]

    async def test_matching_id_proceeds(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _scope_to(monkeypatch, ["111"])
        http = _Http(_OWN_CAMPAIGN)
        with _live(http):
            result = await tools_meta_ads.handle_tool(
                "meta_ads_campaigns_pause",
                {"account_id": "act_111", "campaign_id": "555"},
            )
        assert ("POST", "/555") in http.calls
        assert json.loads(result[0].text) == {"success": True}

    async def test_matching_read_returns_platform_answer(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _scope_to(monkeypatch, ["act_111"])
        http = _Http(_OWN_CAMPAIGN)
        with _live(http):
            await tools_meta_ads.handle_tool(
                "meta_ads_campaigns_get",
                {"account_id": "act_111", "campaign_id": "555"},
            )
        # one check read, then the tool's own read of the same object
        assert http.calls == [("GET", "/555"), ("GET", "/555")]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_empty_allow_list_refused_before_any_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _scope_to(monkeypatch, [])
    http = _Http(_OWN_CAMPAIGN)
    with _live(http), pytest.raises(AccountIdRefused, match="not configured"):
        await tools_meta_ads.handle_tool(
            "meta_ads_campaigns_pause",
            {"account_id": "act_111", "campaign_id": "555"},
        )
    assert http.calls == []


@pytest.mark.unit
@pytest.mark.asyncio
class TestWithoutAllowList:
    async def test_no_extra_request(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _scope_to(monkeypatch, None)
        http = _Http(_FOREIGN_CAMPAIGN)
        with _live(http):
            result = await tools_meta_ads.handle_tool(
                "meta_ads_campaigns_pause",
                {"account_id": "act_111", "campaign_id": "555"},
            )
        assert http.calls == [("POST", "/555")]
        assert json.loads(result[0].text) == {"success": True}

    async def test_read_unchanged(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _scope_to(monkeypatch, None)
        http = _Http(_FOREIGN_CAMPAIGN)
        with _live(http):
            await tools_meta_ads.handle_tool(
                "meta_ads_campaigns_get",
                {"account_id": "act_111", "campaign_id": "555"},
            )
        assert http.calls == [("GET", "/555")]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_csv_backed_client_is_not_checked(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _scope_to(monkeypatch, ["act_111"])
    data = tmp_path / "meta_ads"
    data.mkdir()
    (data / "campaigns.csv").write_text(
        "campaign_id,name,status,objective\n555,c,ACTIVE,X\n", encoding="utf-8"
    )
    with (
        patch("mureo.client_factory.byod_has", return_value=True),
        patch("mureo.client_factory.byod_data_dir", return_value=tmp_path),
    ):
        result = await tools_meta_ads.handle_tool(
            "meta_ads_campaigns_get",
            {"account_id": "act_111", "campaign_id": "555"},
        )
    assert "555" in result[0].text
