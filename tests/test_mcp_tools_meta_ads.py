"""Tests for the Meta Ads MCP tool definitions and handlers.

Verifies tool definitions (inputSchema, required fields) and handlers
(with the client mocked).
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


def _import_meta_ads_tools():
    from mureo.mcp import tools_meta_ads

    return tools_meta_ads


# ---------------------------------------------------------------------------
# Tool-definition tests
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _standalone_meta_ads():
    """Pin these handler tests to STANDALONE (untenanted) Meta Ads.

    Meta Ads gained workspace scoping (#411, mirroring Search Console's
    #375): when a ``mureo.runtime_context_factory`` is installed AND its
    store is a shared-auth multi-account backend, an undeclared
    ``meta_account_ids`` fail-closes every account_id. A dev box carrying such a
    plugin would therefore break these standalone assertions. Neutralize
    the scoping seam so this module always exercises the unrestricted
    path; the scoped behavior lives in test_account_id_tenant_scope.py.
    """
    with patch(
        "mureo.core.account_scope.runtime_meta_account_ids",
        return_value=None,
    ):
        yield


@pytest.mark.unit
class TestMetaAdsToolDefinitions:
    """Verify the Meta Ads tool list is defined correctly."""

    def test_tool_count(self) -> None:
        """All 90 tools are defined (88 + excluded-placement get / set, #544)."""
        mod = _import_meta_ads_tools()
        assert len(mod.TOOLS) == 90

    def test_bidding_control_schema_properties(self) -> None:
        """The four touched write tools expose the new bidding-control
        properties and are strict (additionalProperties: false)."""
        mod = _import_meta_ads_tools()
        by_name = {t.name: t for t in mod.TOOLS}

        cc = by_name["meta_ads_campaigns_create"].inputSchema
        assert cc["additionalProperties"] is False
        assert set(cc["properties"]["bid_strategy"]["enum"]) == {
            "LOWEST_COST_WITHOUT_CAP",
            "LOWEST_COST_WITH_BID_CAP",
            "COST_CAP",
            "LOWEST_COST_WITH_MIN_ROAS",
        }
        assert cc["properties"]["is_adset_budget_sharing_enabled"]["type"] == "boolean"

        cu = by_name["meta_ads_campaigns_update"].inputSchema
        assert cu["additionalProperties"] is False
        assert "bid_strategy" in cu["properties"]

        ac = by_name["meta_ads_ad_sets_create"].inputSchema
        assert ac["additionalProperties"] is False
        assert "bid_strategy" in ac["properties"]
        assert ac["properties"]["bid_constraints"]["type"] == "object"
        assert ac["properties"]["promoted_object"]["type"] == "object"

        au = by_name["meta_ads_ad_sets_update"].inputSchema
        assert au["additionalProperties"] is False
        for key in ("bid_strategy", "bid_amount", "bid_constraints", "promoted_object"):
            assert key in au["properties"], key

    def test_pages_list_tool_registered(self) -> None:
        mod = _import_meta_ads_tools()
        names = {t.name for t in mod.TOOLS}
        assert "meta_ads_pages_list" in names
        assert "meta_ads_pages_list" in mod._HANDLERS

    def test_all_tool_names(self) -> None:
        """Every tool name starts with meta_ads_ (underscore-separated, per MCP spec)."""
        mod = _import_meta_ads_tools()
        for tool in mod.TOOLS:
            assert tool.name.startswith("meta_ads_"), f"Invalid tool name: {tool.name}"

    def test_all_tools_have_input_schema(self) -> None:
        """Every tool defines an inputSchema."""
        mod = _import_meta_ads_tools()
        for tool in mod.TOOLS:
            assert "type" in tool.inputSchema
            assert tool.inputSchema["type"] == "object"
            assert "properties" in tool.inputSchema

    @pytest.mark.parametrize(
        "tool_name,expected_required",
        [
            ("meta_ads_campaigns_list", []),
            ("meta_ads_campaigns_get", ["campaign_id"]),
            (
                "meta_ads_campaigns_create",
                ["name", "objective"],
            ),
            ("meta_ads_campaigns_update", ["campaign_id"]),
            ("meta_ads_ad_sets_list", []),
            (
                "meta_ads_ad_sets_create",
                ["campaign_id", "name"],
            ),
            ("meta_ads_ad_sets_update", ["ad_set_id"]),
            ("meta_ads_ads_list", []),
            (
                "meta_ads_ads_create",
                ["ad_set_id", "name", "creative_id"],
            ),
            ("meta_ads_ads_update", ["ad_id"]),
            ("meta_ads_insights_report", []),
            (
                "meta_ads_insights_breakdown",
                ["campaign_id"],
            ),
            ("meta_ads_audiences_list", []),
            ("meta_ads_audiences_create", ["name"]),
            ("meta_ads_pixels_create", ["name"]),
        ],
    )
    def test_required_fields(
        self, tool_name: str, expected_required: list[str]
    ) -> None:
        """Each tool's required field list is correct."""
        mod = _import_meta_ads_tools()
        tool = next((t for t in mod.TOOLS if t.name == tool_name), None)
        assert tool is not None, f"Tool {tool_name} not found"
        assert set(tool.inputSchema["required"]) == set(expected_required)

    def test_ad_sets_update_exposes_schedule_and_lifetime_budget(self) -> None:
        """meta_ads_ad_sets_update exposes end_time and lifetime_budget (#367)."""
        mod = _import_meta_ads_tools()
        tool = next(t for t in mod.TOOLS if t.name == "meta_ads_ad_sets_update")
        props = tool.inputSchema["properties"]
        assert "end_time" in props
        assert "lifetime_budget" in props
        assert props["lifetime_budget"]["type"] == "integer"

    def test_ad_sets_update_exposes_start_time_and_destination_type(self) -> None:
        mod = _import_meta_ads_tools()
        tool = next(t for t in mod.TOOLS if t.name == "meta_ads_ad_sets_update")
        props = tool.inputSchema["properties"]
        assert props["start_time"]["type"] == ["string", "integer"]
        assert props["destination_type"]["type"] == "string"

    def test_ad_sets_create_exposes_destination_type_and_schedule(self) -> None:
        mod = _import_meta_ads_tools()
        tool = next(t for t in mod.TOOLS if t.name == "meta_ads_ad_sets_create")
        props = tool.inputSchema["properties"]
        assert props["destination_type"]["type"] == "string"
        assert "ON_AD" in props["destination_type"]["description"]
        assert props["start_time"]["type"] == ["string", "integer"]
        assert props["end_time"]["type"] == ["string", "integer"]
        assert "lifetime_budget" not in props
        assert set(tool.inputSchema["required"]) == {"campaign_id", "name"}


# ---------------------------------------------------------------------------
# Handler tests — helpers
# ---------------------------------------------------------------------------


def _mock_meta_ads_context():
    """Return mocks for Meta Ads credentials and the API client."""
    mock_client = AsyncMock()
    mock_creds = MagicMock()
    return mock_creds, mock_client


# ---------------------------------------------------------------------------
# Handler tests — campaigns
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestMetaAdsCampaignHandlers:
    """Campaign-related handler tests."""

    async def test_campaigns_list(self) -> None:
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.list_campaigns.return_value = [{"id": "1", "name": "Meta Camp"}]

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            result = await mod.handle_tool(
                "meta_ads_campaigns_list", {"account_id": "act_123"}
            )

        client.list_campaigns.assert_awaited_once()
        parsed = json.loads(result[0].text)
        assert parsed[0]["id"] == "1"

    async def test_campaigns_get(self) -> None:
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.get_campaign.return_value = {"id": "456", "name": "Detail"}

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            result = await mod.handle_tool(
                "meta_ads_campaigns_get",
                {"account_id": "act_123", "campaign_id": "456"},
            )

        client.get_campaign.assert_awaited_once_with("456")
        assert json.loads(result[0].text) == {"id": "456", "name": "Detail"}

    async def test_campaigns_create(self) -> None:
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.create_campaign.return_value = {"id": "789"}

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            result = await mod.handle_tool(
                "meta_ads_campaigns_create",
                {
                    "account_id": "act_123",
                    "name": "New Camp",
                    "objective": "CONVERSIONS",
                },
            )

        client.create_campaign.assert_awaited_once()
        assert json.loads(result[0].text) == {"id": "789"}

    async def test_campaigns_update(self) -> None:
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.update_campaign.return_value = {"success": True}

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            result = await mod.handle_tool(
                "meta_ads_campaigns_update",
                {"account_id": "act_123", "campaign_id": "456", "name": "Updated"},
            )

        client.update_campaign.assert_awaited_once()
        assert json.loads(result[0].text) == {"success": True}

    async def test_campaigns_create_forwards_bid_strategy(self) -> None:
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.create_campaign.return_value = {"id": "789"}

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            await mod.handle_tool(
                "meta_ads_campaigns_create",
                {
                    "account_id": "act_123",
                    "name": "New Camp",
                    "objective": "OUTCOME_SALES",
                    "bid_strategy": "COST_CAP",
                },
            )

        kwargs = client.create_campaign.await_args.kwargs
        assert kwargs["bid_strategy"] == "COST_CAP"

    async def test_campaigns_create_forwards_budget_sharing_false(self) -> None:
        """is_adset_budget_sharing_enabled=False must reach the client, not be
        dropped by a falsy check."""
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.create_campaign.return_value = {"id": "789"}

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            await mod.handle_tool(
                "meta_ads_campaigns_create",
                {
                    "account_id": "act_123",
                    "name": "New Camp",
                    "objective": "OUTCOME_SALES",
                    "is_adset_budget_sharing_enabled": False,
                },
            )

        kwargs = client.create_campaign.await_args.kwargs
        assert kwargs["is_adset_budget_sharing_enabled"] is False

    async def test_campaigns_update_forwards_bid_strategy(self) -> None:
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.update_campaign.return_value = {"success": True}

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            await mod.handle_tool(
                "meta_ads_campaigns_update",
                {
                    "account_id": "act_123",
                    "campaign_id": "456",
                    "bid_strategy": "LOWEST_COST_WITH_MIN_ROAS",
                },
            )

        kwargs = client.update_campaign.await_args.kwargs
        assert kwargs["bid_strategy"] == "LOWEST_COST_WITH_MIN_ROAS"

    async def test_campaigns_create_rejects_unknown_param(self) -> None:
        """additionalProperties:false makes an undeclared param a schema
        validation error (via the real dispatcher path)."""
        from mureo.mcp import server as mcp_server

        with pytest.raises(ValueError, match="not_a_real_param|additional"):
            await mcp_server.handle_call_tool(
                "meta_ads_campaigns_create",
                {
                    "account_id": "act_123",
                    "name": "C",
                    "objective": "OUTCOME_SALES",
                    "not_a_real_param": "x",
                },
            )

    async def test_campaigns_create_rejects_zero_daily_budget(self) -> None:
        """A 0 daily budget halts delivery — refuse before any API call (#277)."""
        mod = _import_meta_ads_tools()
        with pytest.raises(ValueError, match="greater than 0"):
            await mod.handle_tool(
                "meta_ads_campaigns_create",
                {
                    "account_id": "act_123",
                    "name": "C",
                    "objective": "CONVERSIONS",
                    "daily_budget": 0,
                },
            )

    async def test_campaigns_update_rejects_negative_daily_budget(self) -> None:
        mod = _import_meta_ads_tools()
        with pytest.raises(ValueError, match="greater than 0"):
            await mod.handle_tool(
                "meta_ads_campaigns_update",
                {"account_id": "act_123", "campaign_id": "456", "daily_budget": -10},
            )


# ---------------------------------------------------------------------------
# Handler tests — ad sets
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestMetaAdsAdSetHandlers:
    """Ad-set-related handler tests."""

    async def test_ad_sets_list(self) -> None:
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.list_ad_sets.return_value = [{"id": "10", "name": "AS1"}]

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            result = await mod.handle_tool(
                "meta_ads_ad_sets_list", {"account_id": "act_123"}
            )

        client.list_ad_sets.assert_awaited_once()
        assert json.loads(result[0].text) == [{"id": "10", "name": "AS1"}]

    async def test_ad_sets_create(self) -> None:
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.create_ad_set.return_value = {"id": "20"}

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            result = await mod.handle_tool(
                "meta_ads_ad_sets_create",
                {
                    "account_id": "act_123",
                    "campaign_id": "456",
                    "name": "New AdSet",
                    "daily_budget": 5000,
                },
            )

        client.create_ad_set.assert_awaited_once()
        assert json.loads(result[0].text) == {"id": "20"}

    async def test_ad_sets_update(self) -> None:
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.update_ad_set.return_value = {"success": True}

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            result = await mod.handle_tool(
                "meta_ads_ad_sets_update",
                {"account_id": "act_123", "ad_set_id": "20", "name": "Updated"},
            )

        client.update_ad_set.assert_awaited_once()
        assert json.loads(result[0].text) == {"success": True}

    async def test_ad_sets_update_forwards_lifetime_budget(self) -> None:
        """lifetime_budget reaches update_ad_set unchanged (#367)."""
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.update_ad_set.return_value = {"success": True}

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            await mod.handle_tool(
                "meta_ads_ad_sets_update",
                {"account_id": "act_123", "ad_set_id": "20", "lifetime_budget": 90000},
            )

        kwargs = client.update_ad_set.await_args.kwargs
        assert kwargs["lifetime_budget"] == 90000

    async def test_ad_sets_update_forwards_end_time_string(self) -> None:
        """An ISO 8601 end_time string reaches update_ad_set unchanged (#367)."""
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.update_ad_set.return_value = {"success": True}

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            await mod.handle_tool(
                "meta_ads_ad_sets_update",
                {
                    "account_id": "act_123",
                    "ad_set_id": "20",
                    "end_time": "2026-08-01T00:00:00+09:00",
                },
            )

        kwargs = client.update_ad_set.await_args.kwargs
        assert kwargs["end_time"] == "2026-08-01T00:00:00+09:00"

    async def test_ad_sets_update_end_time_zero_clears_end_date(self) -> None:
        """end_time=0 (Meta convention: no end date) is forwarded, not dropped (#367)."""
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.update_ad_set.return_value = {"success": True}

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            await mod.handle_tool(
                "meta_ads_ad_sets_update",
                {"account_id": "act_123", "ad_set_id": "20", "end_time": 0},
            )

        kwargs = client.update_ad_set.await_args.kwargs
        assert kwargs["end_time"] == 0

    async def test_ad_sets_update_rejects_both_budgets(self) -> None:
        """daily_budget and lifetime_budget are mutually exclusive on Meta (#367)."""
        mod = _import_meta_ads_tools()
        with pytest.raises(ValueError, match="mutually exclusive"):
            await mod.handle_tool(
                "meta_ads_ad_sets_update",
                {
                    "account_id": "act_123",
                    "ad_set_id": "20",
                    "daily_budget": 5000,
                    "lifetime_budget": 90000,
                },
            )

    @pytest.mark.parametrize("no_end", [0, "0", " 0 "])
    async def test_ad_sets_update_rejects_lifetime_budget_with_no_end(
        self, no_end: Any
    ) -> None:
        """A lifetime budget requires an end date — end_time=0 contradicts it,
        including the string form "0" which is wire-identical to 0 (#367)."""
        mod = _import_meta_ads_tools()
        with pytest.raises(ValueError, match="end_time"):
            await mod.handle_tool(
                "meta_ads_ad_sets_update",
                {
                    "account_id": "act_123",
                    "ad_set_id": "20",
                    "lifetime_budget": 90000,
                    "end_time": no_end,
                },
            )

    async def test_ad_sets_update_normalizes_string_zero_end_time(self) -> None:
        """end_time="0" is normalized to the integer 0 before forwarding (#367)."""
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.update_ad_set.return_value = {"success": True}

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            await mod.handle_tool(
                "meta_ads_ad_sets_update",
                {"account_id": "act_123", "ad_set_id": "20", "end_time": "0"},
            )

        kwargs = client.update_ad_set.await_args.kwargs
        assert kwargs["end_time"] == 0

    async def test_ad_sets_update_rejects_zero_lifetime_budget(self) -> None:
        """A 0 lifetime budget halts delivery — refuse before any API call (#367)."""
        mod = _import_meta_ads_tools()
        with pytest.raises(ValueError, match="greater than 0"):
            await mod.handle_tool(
                "meta_ads_ad_sets_update",
                {"account_id": "act_123", "ad_set_id": "20", "lifetime_budget": 0},
            )

    @pytest.mark.parametrize("bad_end_time", [-1, True, "", "  "])
    async def test_ad_sets_update_rejects_invalid_end_time(
        self, bad_end_time: Any
    ) -> None:
        """Negative / boolean / blank end_time values are rejected (#367)."""
        mod = _import_meta_ads_tools()
        with pytest.raises(ValueError, match="end_time"):
            await mod.handle_tool(
                "meta_ads_ad_sets_update",
                {"account_id": "act_123", "ad_set_id": "20", "end_time": bad_end_time},
            )

    async def test_pages_photos_list(self) -> None:
        """meta_ads_pages_photos_list surfaces PAGE photo ids to pick a cover
        from (context_card.cover_photo_id, #703)."""
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.list_page_photos.return_value = [
            {"id": "123_456", "url": "https://scontent/large.jpg"}
        ]

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            result = await mod.handle_tool(
                "meta_ads_pages_photos_list",
                {"account_id": "act_123", "page_id": "111", "limit": 10},
            )

        client.list_page_photos.assert_awaited_once_with("111", limit=10)
        assert "123_456" in result[0].text

    async def test_ad_sets_create_rejects_zero_bid_amount(self) -> None:
        mod = _import_meta_ads_tools()
        with pytest.raises(ValueError, match="greater than 0"):
            await mod.handle_tool(
                "meta_ads_ad_sets_create",
                {
                    "account_id": "act_123",
                    "campaign_id": "456",
                    "name": "AS",
                    "bid_amount": 0,
                },
            )

    async def test_ad_sets_create_forwards_bidding_and_promoted_object(self) -> None:
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.create_ad_set.return_value = {"id": "20"}

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            await mod.handle_tool(
                "meta_ads_ad_sets_create",
                {
                    "account_id": "act_123",
                    "campaign_id": "456",
                    "name": "AS",
                    "bid_strategy": "LOWEST_COST_WITH_MIN_ROAS",
                    "bid_constraints": {"roas_average_floor": 12000},
                    "promoted_object": {"pixel_id": "1", "custom_event_type": "LEAD"},
                },
            )

        kwargs = client.create_ad_set.await_args.kwargs
        assert kwargs["bid_strategy"] == "LOWEST_COST_WITH_MIN_ROAS"
        assert kwargs["bid_constraints"] == {"roas_average_floor": 12000}
        assert kwargs["promoted_object"] == {
            "pixel_id": "1",
            "custom_event_type": "LEAD",
        }

    async def test_ad_sets_update_forwards_bidding_and_promoted_object(self) -> None:
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.update_ad_set.return_value = {"success": True}

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            await mod.handle_tool(
                "meta_ads_ad_sets_update",
                {
                    "account_id": "act_123",
                    "ad_set_id": "20",
                    "bid_strategy": "LOWEST_COST_WITH_BID_CAP",
                    "bid_amount": 500,
                    "bid_constraints": {"roas_average_floor": 15000},
                    "promoted_object": {"pixel_id": "9"},
                },
            )

        kwargs = client.update_ad_set.await_args.kwargs
        assert kwargs["bid_strategy"] == "LOWEST_COST_WITH_BID_CAP"
        assert kwargs["bid_amount"] == 500
        assert kwargs["bid_constraints"] == {"roas_average_floor": 15000}
        assert kwargs["promoted_object"] == {"pixel_id": "9"}

    async def test_ad_sets_create_forwards_destination_type(self) -> None:
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.create_ad_set.return_value = {"id": "20"}

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            await mod.handle_tool(
                "meta_ads_ad_sets_create",
                {
                    "account_id": "act_123",
                    "campaign_id": "456",
                    "name": "AS",
                    "optimization_goal": "LEAD_GENERATION",
                    "destination_type": "ON_AD",
                    "promoted_object": {"page_id": "111"},
                },
            )

        kwargs = client.create_ad_set.await_args.kwargs
        assert kwargs["destination_type"] == "ON_AD"
        assert kwargs["promoted_object"] == {"page_id": "111"}

    @pytest.mark.parametrize("start_time", ["2026-08-01T00:00:00+0900", 1785510000])
    async def test_ad_sets_update_forwards_start_time(self, start_time: Any) -> None:
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.update_ad_set.return_value = {"success": True}

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            await mod.handle_tool(
                "meta_ads_ad_sets_update",
                {"account_id": "act_123", "ad_set_id": "20", "start_time": start_time},
            )

        kwargs = client.update_ad_set.await_args.kwargs
        assert kwargs["start_time"] == start_time

    @pytest.mark.parametrize("bad_start_time", [0, "0", "", -1, True])
    async def test_ad_sets_update_rejects_invalid_start_time(
        self, bad_start_time: Any
    ) -> None:
        """start_time has no "0" convention (only end_time=0 means no end
        date), so 0 and "0" are refused along with blank, negative and bool."""
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
            pytest.raises(ValueError, match="start_time must be an ISO 8601"),
        ):
            await mod.handle_tool(
                "meta_ads_ad_sets_update",
                {
                    "account_id": "act_123",
                    "ad_set_id": "20",
                    "start_time": bad_start_time,
                },
            )

        client.update_ad_set.assert_not_awaited()

    async def test_ad_sets_update_forwards_destination_type(self) -> None:
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.update_ad_set.return_value = {"success": True}

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            await mod.handle_tool(
                "meta_ads_ad_sets_update",
                {
                    "account_id": "act_123",
                    "ad_set_id": "20",
                    "destination_type": "ON_AD",
                },
            )

        kwargs = client.update_ad_set.await_args.kwargs
        assert kwargs["destination_type"] == "ON_AD"

    @pytest.mark.parametrize(
        "args,expected",
        [
            (
                {"start_time": "2026-08-01T00:00:00+0900", "end_time": 1788188400},
                {"start_time": "2026-08-01T00:00:00+0900", "end_time": 1788188400},
            ),
            ({"start_time": 1785510000}, {"start_time": 1785510000}),
            # end_time keeps Meta's 0 = "no end date" value on create too,
            # with "0" normalized to the integer.
            ({"end_time": "0"}, {"end_time": 0}),
            ({"end_time": 0}, {"end_time": 0}),
        ],
    )
    async def test_ad_sets_create_forwards_schedule(
        self, args: dict[str, Any], expected: dict[str, Any]
    ) -> None:
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.create_ad_set.return_value = {"id": "20"}

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            await mod.handle_tool(
                "meta_ads_ad_sets_create",
                {"account_id": "act_123", "campaign_id": "456", "name": "AS", **args},
            )

        kwargs = client.create_ad_set.await_args.kwargs
        schedule = {k: v for k, v in kwargs.items() if k in ("start_time", "end_time")}
        assert schedule == expected
        assert all(type(schedule[k]) is type(expected[k]) for k in expected)

    async def test_ad_sets_create_omits_schedule_when_absent(self) -> None:
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.create_ad_set.return_value = {"id": "20"}

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            await mod.handle_tool(
                "meta_ads_ad_sets_create",
                {"account_id": "act_123", "campaign_id": "456", "name": "AS"},
            )

        kwargs = client.create_ad_set.await_args.kwargs
        assert "start_time" not in kwargs
        assert "end_time" not in kwargs

    @pytest.mark.parametrize(
        "field,bad",
        [
            ("start_time", 0),
            ("start_time", "0"),
            ("start_time", ""),
            ("start_time", -1),
            ("start_time", True),
            ("end_time", -1),
            ("end_time", True),
            ("end_time", "  "),
        ],
    )
    async def test_ad_sets_create_rejects_invalid_schedule(
        self, field: str, bad: Any
    ) -> None:
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
            pytest.raises(ValueError, match=f"{field} must be an ISO 8601"),
        ):
            await mod.handle_tool(
                "meta_ads_ad_sets_create",
                {
                    "account_id": "act_123",
                    "campaign_id": "456",
                    "name": "AS",
                    field: bad,
                },
            )

        client.create_ad_set.assert_not_awaited()


# ---------------------------------------------------------------------------
# Handler tests — ads
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestMetaAdsAdHandlers:
    """Ad-related handler tests."""

    async def test_ads_list(self) -> None:
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.list_ads.return_value = [{"id": "30", "name": "Ad1"}]

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            result = await mod.handle_tool(
                "meta_ads_ads_list", {"account_id": "act_123"}
            )

        client.list_ads.assert_awaited_once()
        assert json.loads(result[0].text) == [{"id": "30", "name": "Ad1"}]

    async def test_ads_create(self) -> None:
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.create_ad.return_value = {"id": "40"}

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            result = await mod.handle_tool(
                "meta_ads_ads_create",
                {
                    "account_id": "act_123",
                    "ad_set_id": "20",
                    "name": "New Ad",
                    "creative_id": "cr_999",
                },
            )

        client.create_ad.assert_awaited_once()
        assert json.loads(result[0].text) == {"id": "40"}

    async def test_ads_update(self) -> None:
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.update_ad.return_value = {"success": True}

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            result = await mod.handle_tool(
                "meta_ads_ads_update",
                {"account_id": "act_123", "ad_id": "40", "name": "Updated Ad"},
            )

        client.update_ad.assert_awaited_once()
        assert json.loads(result[0].text) == {"success": True}


# ---------------------------------------------------------------------------
# Handler tests — insights
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestMetaAdsInsightsHandlers:
    """Insight-related handler tests."""

    async def test_insights_report(self) -> None:
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.get_performance_report.return_value = [{"impressions": 1000}]

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            result = await mod.handle_tool(
                "meta_ads_insights_report", {"account_id": "act_123"}
            )

        client.get_performance_report.assert_awaited_once()
        assert json.loads(result[0].text) == [{"impressions": 1000}]

    async def test_insights_breakdown(self) -> None:
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.get_breakdown_report.return_value = [{"age": "18-24"}]

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            result = await mod.handle_tool(
                "meta_ads_insights_breakdown",
                {"account_id": "act_123", "campaign_id": "456"},
            )

        client.get_breakdown_report.assert_awaited_once()
        assert json.loads(result[0].text) == [{"age": "18-24"}]


# ---------------------------------------------------------------------------
# Handler tests — audiences
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestMetaAdsAudienceHandlers:
    """Audience-related handler tests."""

    async def test_audiences_list(self) -> None:
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.list_custom_audiences.return_value = [{"id": "50", "name": "Aud1"}]

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            result = await mod.handle_tool(
                "meta_ads_audiences_list", {"account_id": "act_123"}
            )

        client.list_custom_audiences.assert_awaited_once()
        assert json.loads(result[0].text) == [{"id": "50", "name": "Aud1"}]

    async def test_audiences_create(self) -> None:
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.create_custom_audience.return_value = {"id": "60"}

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            result = await mod.handle_tool(
                "meta_ads_audiences_create",
                {
                    "account_id": "act_123",
                    "name": "New Audience",
                    "subtype": "WEBSITE",
                },
            )

        client.create_custom_audience.assert_awaited_once()
        assert json.loads(result[0].text) == {"id": "60"}


# ---------------------------------------------------------------------------
# Handler tests — pages
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestMetaAdsPageHandlers:
    """Page-listing handler tests."""

    async def test_pages_list_success(self) -> None:
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.list_pages.return_value = [
            {"id": "p1", "name": "Page One", "category": "Business"}
        ]

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            result = await mod.handle_tool(
                "meta_ads_pages_list", {"account_id": "act_123"}
            )

        client.list_pages.assert_awaited_once()
        parsed = json.loads(result[0].text)
        assert parsed[0]["id"] == "p1"

    async def test_pages_list_no_credentials(self) -> None:
        mod = _import_meta_ads_tools()
        with patch("mureo.auth.load_meta_ads_credentials", return_value=None):
            result = await mod.handle_tool(
                "meta_ads_pages_list", {"account_id": "act_123"}
            )
        assert "Credentials not found" in result[0].text


@pytest.mark.unit
class TestMetaAdsTargetingToolDefinitions:
    """Targeting-discovery tool schema tests."""

    def test_targeting_tools_present_and_strict(self) -> None:
        mod = _import_meta_ads_tools()
        by_name = {t.name: t for t in mod.TOOLS}
        for name in ("meta_ads_targeting_search", "meta_ads_targeting_categories"):
            assert name in by_name, f"{name} missing"
            assert by_name[name].inputSchema["additionalProperties"] is False

    def test_targeting_search_required_and_limit_bounds(self) -> None:
        mod = _import_meta_ads_tools()
        tool = next(t for t in mod.TOOLS if t.name == "meta_ads_targeting_search")
        schema = tool.inputSchema
        assert set(schema["required"]) == {"query"}
        assert schema["properties"]["limit"]["maximum"] == 100
        # account_id stays optional (credential fallback).
        assert "account_id" in schema["properties"]
        assert "account_id" not in schema.get("required", [])

    def test_targeting_categories_class_enum(self) -> None:
        mod = _import_meta_ads_tools()
        tool = next(t for t in mod.TOOLS if t.name == "meta_ads_targeting_categories")
        schema = tool.inputSchema
        assert set(schema["required"]) == {"category_class"}
        assert set(schema["properties"]["category_class"]["enum"]) == {
            "behaviors",
            "demographics",
            "life_events",
            "industries",
            "income",
            "family_statuses",
            "user_device",
            "user_os",
        }


@pytest.mark.unit
class TestMetaAdsTargetingHandlers:
    """Targeting-discovery handler tests."""

    async def test_targeting_search_success(self) -> None:
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.search_targeting_interests.return_value = [
            {"id": "6003", "name": "Camping", "audience_size_lower_bound": 1000}
        ]

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            result = await mod.handle_tool(
                "meta_ads_targeting_search",
                {"account_id": "act_123", "query": "camping", "limit": 10},
            )

        client.search_targeting_interests.assert_awaited_once()
        call = client.search_targeting_interests.await_args
        assert call.args[0] == "camping"
        assert call.kwargs["limit"] == 10
        parsed = json.loads(result[0].text)
        assert parsed[0]["id"] == "6003"

    async def test_targeting_search_forwards_locale(self) -> None:
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.search_targeting_interests.return_value = []

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            await mod.handle_tool(
                "meta_ads_targeting_search",
                {"account_id": "act_123", "query": "camping", "locale": "ja_JP"},
            )
        assert client.search_targeting_interests.await_args.kwargs["locale"] == "ja_JP"

    async def test_targeting_search_missing_query(self) -> None:
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
            pytest.raises(ValueError),
        ):
            await mod.handle_tool(
                "meta_ads_targeting_search", {"account_id": "act_123"}
            )

    async def test_targeting_search_no_credentials(self) -> None:
        mod = _import_meta_ads_tools()
        with patch("mureo.auth.load_meta_ads_credentials", return_value=None):
            result = await mod.handle_tool(
                "meta_ads_targeting_search",
                {"account_id": "act_123", "query": "camping"},
            )
        assert "Credentials not found" in result[0].text

    async def test_targeting_categories_success(self) -> None:
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.list_targeting_categories.return_value = [
            {"id": "6002", "name": "Facebook Page admins"}
        ]

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            result = await mod.handle_tool(
                "meta_ads_targeting_categories",
                {"account_id": "act_123", "category_class": "behaviors"},
            )

        client.list_targeting_categories.assert_awaited_once()
        assert client.list_targeting_categories.await_args.args[0] == "behaviors"
        parsed = json.loads(result[0].text)
        assert parsed[0]["id"] == "6002"

    async def test_targeting_categories_missing_class(self) -> None:
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
            pytest.raises(ValueError),
        ):
            await mod.handle_tool(
                "meta_ads_targeting_categories", {"account_id": "act_123"}
            )

    async def test_targeting_categories_no_credentials(self) -> None:
        mod = _import_meta_ads_tools()
        with patch("mureo.auth.load_meta_ads_credentials", return_value=None):
            result = await mod.handle_tool(
                "meta_ads_targeting_categories",
                {"account_id": "act_123", "category_class": "behaviors"},
            )
        assert "Credentials not found" in result[0].text

    async def test_targeting_search_rejects_unknown_param(self) -> None:
        """additionalProperties:false rejects an undeclared param through
        the real validating dispatcher path."""
        from mureo.mcp import server as mcp_server

        with pytest.raises(ValueError, match="not_a_real_param|additional"):
            await mcp_server.handle_call_tool(
                "meta_ads_targeting_search",
                {"account_id": "act_123", "query": "camping", "not_a_real_param": "x"},
            )


# ---------------------------------------------------------------------------
# Error-handling tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestMetaAdsErrorHandling:
    """Verify error handling."""

    async def test_missing_required_param(self) -> None:
        """Returns error text when account_id is missing and credentials.json has none."""
        mod = _import_meta_ads_tools()
        with patch(
            "mureo.auth.load_meta_ads_credentials",
            return_value=None,
        ):
            result = await mod.handle_tool("meta_ads_campaigns_list", {})
            assert any("Credentials not found" in r.text for r in result)

    async def test_unknown_tool_raises_error(self) -> None:
        """An unknown tool name raises ValueError."""
        mod = _import_meta_ads_tools()
        with pytest.raises(ValueError, match="Unknown"):
            await mod.handle_tool("meta_ads_unknown_tool", {"account_id": "act_123"})

    async def test_no_credentials_returns_error_text(self) -> None:
        """Returns error text when no credentials are present."""
        mod = _import_meta_ads_tools()
        with patch("mureo.auth.load_meta_ads_credentials", return_value=None):
            result = await mod.handle_tool(
                "meta_ads_campaigns_list", {"account_id": "act_123"}
            )
        assert len(result) == 1
        assert "Credentials not found" in result[0].text

    async def test_handler_api_error(self) -> None:
        """API exceptions are converted into TextContent error messages."""
        mod = _import_meta_ads_tools()
        creds, client = _mock_meta_ads_context()
        client.list_campaigns.side_effect = RuntimeError("Meta API接続エラー")

        with (
            patch(
                "mureo.auth.load_meta_ads_credentials",
                return_value=creds,
            ),
            patch("mureo.auth.create_meta_ads_client", return_value=client),
        ):
            result = await mod.handle_tool(
                "meta_ads_campaigns_list", {"account_id": "act_123"}
            )

        assert len(result) == 1
        assert "API error" in result[0].text
        assert "Meta API接続エラー" in result[0].text
