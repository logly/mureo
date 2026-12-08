"""Tests for the Google Ads MCP tool definitions and handlers.

Verifies tool definitions (inputSchema, required fields) and handlers
(with the client mocked).
"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

import jsonschema
import pytest


def _import_google_ads_tools():
    from mureo.mcp import tools_google_ads

    return tools_google_ads


# ---------------------------------------------------------------------------
# Tool-definition tests
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _standalone_google_ads():
    """Pin these handler tests to STANDALONE (untenanted) Google Ads.

    Google Ads gained workspace scoping (#411, mirroring Search Console's
    #375): when a ``mureo.runtime_context_factory`` is installed AND its
    store is a shared-auth multi-account backend, an undeclared
    ``google_ads_customer_ids`` fail-closes every customer_id. A dev box carrying such a
    plugin would therefore break these standalone assertions. Neutralize
    the scoping seam so this module always exercises the unrestricted
    path; the scoped behavior lives in test_account_id_tenant_scope.py.
    """
    with patch(
        "mureo.core.account_scope.runtime_google_ads_customer_ids",
        return_value=None,
    ):
        yield


@pytest.mark.unit
class TestGoogleAdsToolDefinitions:
    """Verify the Google Ads tool list is defined correctly."""

    def test_tool_count(self) -> None:
        """All 93 tools are defined (89 + P-MAX asset-group list/replace
        (#590) + the P-MAX asset-group image swap (#626) + the single ad
        group read (#1074))."""
        mod = _import_google_ads_tools()
        assert len(mod.TOOLS) == 93

    def test_all_tool_names(self) -> None:
        """Every tool name starts with google_ads_ (underscore-separated, per MCP spec)."""
        mod = _import_google_ads_tools()
        for tool in mod.TOOLS:
            assert tool.name.startswith(
                "google_ads_"
            ), f"Invalid tool name: {tool.name}"

    def test_all_tools_have_input_schema(self) -> None:
        """Every tool defines an inputSchema."""
        mod = _import_google_ads_tools()
        for tool in mod.TOOLS:
            assert "type" in tool.inputSchema
            assert tool.inputSchema["type"] == "object"
            assert "properties" in tool.inputSchema

    @pytest.mark.parametrize(
        "tool_name,expected_required",
        [
            ("google_ads_campaigns_list", []),
            ("google_ads_campaigns_get", ["campaign_id"]),
            ("google_ads_campaigns_create", ["name"]),
            ("google_ads_campaigns_update", ["campaign_id"]),
            (
                "google_ads_campaigns_update_status",
                ["campaign_id", "status"],
            ),
            ("google_ads_ad_groups_list", []),
            ("google_ads_ad_groups_get", ["ad_group_id"]),
            (
                "google_ads_ad_groups_create",
                ["campaign_id", "name"],
            ),
            ("google_ads_ad_groups_update", ["ad_group_id"]),
            ("google_ads_ads_list", []),
            (
                "google_ads_ads_create",
                ["ad_group_id", "headlines", "descriptions"],
            ),
            (
                "google_ads_ads_create_display",
                [
                    "ad_group_id",
                    "headlines",
                    "long_headline",
                    "descriptions",
                    "business_name",
                    "marketing_image_paths",
                    "square_marketing_image_paths",
                    "final_url",
                ],
            ),
            ("google_ads_ads_update", ["ad_group_id", "ad_id"]),
            (
                "google_ads_ads_update_status",
                ["ad_group_id", "ad_id", "status"],
            ),
            ("google_ads_keywords_list", []),
            (
                "google_ads_keywords_add",
                ["ad_group_id", "keywords"],
            ),
            (
                "google_ads_keywords_remove",
                ["ad_group_id", "criterion_id"],
            ),
            ("google_ads_keywords_suggest", ["seed_keywords"]),
            ("google_ads_keywords_diagnose", ["campaign_id"]),
            ("google_ads_negative_keywords_list", ["campaign_id"]),
            (
                "google_ads_negative_keywords_add",
                ["campaign_id", "keywords"],
            ),
            ("google_ads_budget_get", ["campaign_id"]),
            (
                # amount / amount_micros moved to an anyOf (one-of) so either
                # may satisfy the schema (#277); only budget_id is unconditional.
                "google_ads_budget_update",
                ["budget_id"],
            ),
            ("google_ads_performance_report", []),
            ("google_ads_search_terms_report", []),
            (
                "google_ads_search_terms_review",
                ["campaign_id"],
            ),
            (
                "google_ads_auction_insights_analyze",
                ["campaign_id"],
            ),
            ("google_ads_cpc_detect_trend", ["campaign_id"]),
            ("google_ads_device_analyze", ["campaign_id"]),
            ("google_ads_demographic_targeting_list", []),
            ("google_ads_audience_targeting_list", []),
            ("google_ads_image_assets_list", []),
        ],
    )
    def test_required_fields(
        self, tool_name: str, expected_required: list[str]
    ) -> None:
        """Each tool's required field list is correct."""
        mod = _import_google_ads_tools()
        tool = next((t for t in mod.TOOLS if t.name == tool_name), None)
        assert tool is not None, f"Tool {tool_name} not found"
        assert set(tool.inputSchema["required"]) == set(expected_required)


# ---------------------------------------------------------------------------
# Handler tests — helpers
# ---------------------------------------------------------------------------


def _mock_google_ads_context():
    """Return mocks for Google Ads credentials and the API client."""
    mock_client = AsyncMock()
    mock_creds = MagicMock()
    return mock_creds, mock_client


# ---------------------------------------------------------------------------
# Handler tests — budget type (daily vs total / CUSTOM_PERIOD) (#366)
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestGoogleAdsBudgetPeriodHandlers:
    """Total-budget / period parameters on the budget tools."""

    def test_budget_update_schema_exposes_total(self) -> None:
        mod = _import_google_ads_tools()
        tool = next(t for t in mod.TOOLS if t.name == "google_ads_budget_update")
        props = tool.inputSchema["properties"]
        assert "total_amount" in props
        assert "total_amount_micros" in props
        assert {"required": ["total_amount_micros"]} in tool.inputSchema["anyOf"]

    def test_budget_create_schema_exposes_period_and_total(self) -> None:
        mod = _import_google_ads_tools()
        tool = next(t for t in mod.TOOLS if t.name == "google_ads_budget_create")
        props = tool.inputSchema["properties"]
        assert props["period"]["enum"] == ["DAILY", "CUSTOM_PERIOD"]
        assert "total_amount_micros" in props
        assert tool.inputSchema["required"] == ["name"]

    async def test_budget_update_forwards_total(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.update_budget.return_value = {"resource_name": "x"}

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            await mod.handle_tool(
                "google_ads_budget_update",
                {
                    "customer_id": "123",
                    "budget_id": "100",
                    "total_amount_micros": 900_000_000_000,
                },
            )

        params = client.update_budget.await_args.args[0]
        assert params["total_amount_micros"] == 900_000_000_000
        assert "amount" not in params and "amount_micros" not in params

    async def test_budget_update_still_requires_some_amount(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
            pytest.raises(ValueError, match="required"),
        ):
            await mod.handle_tool(
                "google_ads_budget_update",
                {"customer_id": "123", "budget_id": "100"},
            )

    async def test_budget_create_forwards_period_and_total(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.create_budget.return_value = {"resource_name": "y"}

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            await mod.handle_tool(
                "google_ads_budget_create",
                {
                    "customer_id": "123",
                    "name": "Q3 total",
                    "period": "CUSTOM_PERIOD",
                    "total_amount_micros": 900_000_000_000,
                },
            )

        params = client.create_budget.await_args.args[0]
        assert params["period"] == "CUSTOM_PERIOD"
        assert params["total_amount_micros"] == 900_000_000_000
        assert "amount" not in params

    async def test_budget_create_daily_unchanged(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.create_budget.return_value = {"resource_name": "z"}

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            await mod.handle_tool(
                "google_ads_budget_create",
                {"customer_id": "123", "name": "daily", "amount": 3000},
            )

        params = client.create_budget.await_args.args[0]
        assert params == {"name": "daily", "amount": 3000}


# ---------------------------------------------------------------------------
# Handler tests — read-only criteria / asset retrievals (#366)
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestGoogleAdsCriteriaReadHandlers:
    """Demographic / audience criteria and image-asset read handlers."""

    async def test_demographic_targeting_list(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.list_demographic_criteria.return_value = [
            {"criterion_id": "1", "type": "AGE_RANGE", "value": "AGE_RANGE_25_34"}
        ]

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_demographic_targeting_list",
                {"customer_id": "123", "ad_group_id": "456"},
            )

        client.list_demographic_criteria.assert_awaited_once_with(
            ad_group_id="456", campaign_id=None
        )
        parsed = json.loads(result[0].text)
        assert parsed[0]["type"] == "AGE_RANGE"

    async def test_audience_targeting_list(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.list_audience_criteria.return_value = [
            {"criterion_id": "2", "type": "USER_LIST", "value": "customers/1/x/9"}
        ]

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_audience_targeting_list",
                {"customer_id": "123", "campaign_id": "789"},
            )

        client.list_audience_criteria.assert_awaited_once_with(
            ad_group_id=None, campaign_id="789"
        )
        parsed = json.loads(result[0].text)
        assert parsed[0]["type"] == "USER_LIST"

    async def test_image_assets_list(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.list_image_assets.return_value = [{"id": "5", "name": "hero"}]

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_image_assets_list", {"customer_id": "123"}
            )

        client.list_image_assets.assert_awaited_once_with(limit=100)
        parsed = json.loads(result[0].text)
        assert parsed[0]["name"] == "hero"

    async def test_image_assets_list_custom_limit(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.list_image_assets.return_value = []

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            await mod.handle_tool(
                "google_ads_image_assets_list", {"customer_id": "123", "limit": 25}
            )

        client.list_image_assets.assert_awaited_once_with(limit=25)


# ---------------------------------------------------------------------------
# Handler tests — campaigns
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestGoogleAdsCampaignHandlers:
    """Campaign-related handler tests."""

    async def test_campaigns_list(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.list_campaigns.return_value = [{"id": "1", "name": "Test"}]

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_campaigns_list", {"customer_id": "123"}
            )

        client.list_campaigns.assert_awaited_once()
        parsed = json.loads(result[0].text)
        assert parsed[0]["id"] == "1"

    async def test_campaigns_get(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.get_campaign.return_value = {"id": "456", "name": "Detail"}

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_campaigns_get",
                {"customer_id": "123", "campaign_id": "456"},
            )

        client.get_campaign.assert_awaited_once_with("456")
        parsed = json.loads(result[0].text)
        assert parsed["id"] == "456"

    async def test_campaigns_create(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.create_campaign.return_value = {
            "resource_name": "customers/123/campaigns/789"
        }

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_campaigns_create",
                {"customer_id": "123", "name": "New Campaign"},
            )

        client.create_campaign.assert_awaited_once()
        parsed = json.loads(result[0].text)
        assert "resource_name" in parsed

    async def test_campaigns_create_forwards_channel_type(self) -> None:
        """handle_campaigns_create forwards channel_type to client.create_campaign."""
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.create_campaign.return_value = {
            "resource_name": "customers/123/campaigns/999"
        }

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            await mod.handle_tool(
                "google_ads_campaigns_create",
                {
                    "customer_id": "123",
                    "name": "Display Campaign",
                    "channel_type": "DISPLAY",
                    "budget_id": "555",
                    "bidding_strategy": "MAXIMIZE_CLICKS",
                },
            )

        client.create_campaign.assert_awaited_once()
        call_params = client.create_campaign.call_args[0][0]
        assert call_params["name"] == "Display Campaign"
        assert call_params["channel_type"] == "DISPLAY"
        assert call_params["budget_id"] == "555"
        assert call_params["bidding_strategy"] == "MAXIMIZE_CLICKS"

    async def test_campaigns_update(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.update_campaign.return_value = {
            "resource_name": "customers/123/campaigns/456"
        }

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_campaigns_update",
                {"customer_id": "123", "campaign_id": "456", "name": "Updated"},
            )

        client.update_campaign.assert_awaited_once()
        parsed = json.loads(result[0].text)
        assert "resource_name" in parsed

    async def test_campaigns_update_status(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.update_campaign_status.return_value = {
            "resource_name": "customers/123/campaigns/456"
        }

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_campaigns_update_status",
                {"customer_id": "123", "campaign_id": "456", "status": "PAUSED"},
            )

        client.update_campaign_status.assert_awaited_once_with("456", "PAUSED")
        assert json.loads(result[0].text) == {
            "resource_name": "customers/123/campaigns/456"
        }


# ---------------------------------------------------------------------------
# Handler tests — ad groups
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestGoogleAdsAdGroupHandlers:
    """Ad-group-related handler tests."""

    async def test_ad_groups_list(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.list_ad_groups.return_value = [{"id": "10", "name": "AG1"}]

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_ad_groups_list",
                {"customer_id": "123"},
            )

        client.list_ad_groups.assert_awaited_once()
        parsed = json.loads(result[0].text)
        assert len(parsed) == 1

    async def test_ad_groups_get(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.get_ad_group.return_value = {"id": "10", "name": "AG1"}

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_ad_groups_get",
                {"customer_id": "123", "ad_group_id": "10"},
            )

        client.get_ad_group.assert_awaited_once_with("10")
        assert json.loads(result[0].text) == {"id": "10", "name": "AG1"}

    async def test_ad_groups_get_returns_null_when_not_found(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.get_ad_group.return_value = None

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_ad_groups_get",
                {"customer_id": "123", "ad_group_id": "999"},
            )

        assert json.loads(result[0].text) is None

    async def test_ad_groups_get_without_credentials(self) -> None:
        mod = _import_google_ads_tools()
        with patch(
            "mureo.auth.load_google_ads_credentials",
            return_value=None,
        ):
            result = await mod.handle_tool(
                "google_ads_ad_groups_get", {"ad_group_id": "10"}
            )
        assert any("Credentials not found" in r.text for r in result)

    def test_ad_groups_get_schema_refuses_unknown_properties(self) -> None:
        mod = _import_google_ads_tools()
        tool = next(t for t in mod.TOOLS if t.name == "google_ads_ad_groups_get")
        assert set(tool.inputSchema["properties"]) == {"customer_id", "ad_group_id"}
        jsonschema.validate({"ad_group_id": "10"}, tool.inputSchema)
        with pytest.raises(jsonschema.ValidationError, match="Additional properties"):
            jsonschema.validate(
                {"ad_group_id": "10", "campaign_id": "1"}, tool.inputSchema
            )

    async def test_ad_groups_create(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.create_ad_group.return_value = {
            "resource_name": "customers/123/adGroups/99"
        }

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_ad_groups_create",
                {"customer_id": "123", "campaign_id": "456", "name": "New AG"},
            )

        client.create_ad_group.assert_awaited_once()
        assert json.loads(result[0].text) == {
            "resource_name": "customers/123/adGroups/99"
        }

    async def test_ad_groups_update(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.update_ad_group.return_value = {
            "resource_name": "customers/123/adGroups/99"
        }

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_ad_groups_update",
                {"customer_id": "123", "ad_group_id": "99", "name": "Updated AG"},
            )

        client.update_ad_group.assert_awaited_once()
        assert json.loads(result[0].text) == {
            "resource_name": "customers/123/adGroups/99"
        }


# ---------------------------------------------------------------------------
# Handler tests — ads
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestGoogleAdsAdHandlers:
    """Ad-related handler tests."""

    async def test_ads_list(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.list_ads.return_value = [{"id": "77", "type": "RSA"}]

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_ads_list", {"customer_id": "123"}
            )

        client.list_ads.assert_awaited_once()
        parsed = json.loads(result[0].text)
        assert len(parsed) == 1

    async def test_ads_create(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.create_ad.return_value = {"resource_name": "customers/123/ads/55"}

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_ads_create",
                {
                    "customer_id": "123",
                    "ad_group_id": "10",
                    "headlines": ["H1", "H2", "H3"],
                    "descriptions": ["D1", "D2"],
                },
            )

        client.create_ad.assert_awaited_once()
        assert json.loads(result[0].text) == {"resource_name": "customers/123/ads/55"}

    async def test_ads_update_status(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.update_ad_status.return_value = {"resource_name": "res"}

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_ads_update_status",
                {
                    "customer_id": "123",
                    "ad_group_id": "10",
                    "ad_id": "55",
                    "status": "PAUSED",
                },
            )

        client.update_ad_status.assert_awaited_once()
        assert json.loads(result[0].text) == {"resource_name": "res"}

    async def test_ads_create_display(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.create_display_ad.return_value = {
            "resource_name": "customers/123/adGroupAds/10~99",
            "uploaded_assets": {
                "marketing": ["customers/123/assets/1"],
                "square_marketing": ["customers/123/assets/2"],
                "logo": [],
            },
        }

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_ads_create_display",
                {
                    "customer_id": "123",
                    "ad_group_id": "10",
                    "headlines": ["H1", "H2"],
                    "long_headline": "Long Headline Sample",
                    "descriptions": ["D1"],
                    "business_name": "Acme",
                    "marketing_image_paths": ["/tmp/m.jpg"],
                    "square_marketing_image_paths": ["/tmp/s.jpg"],
                    "final_url": "https://example.com",
                },
            )

        client.create_display_ad.assert_awaited_once()
        call_args = client.create_display_ad.call_args[0][0]
        assert call_args["ad_group_id"] == "10"
        assert call_args["long_headline"] == "Long Headline Sample"
        assert call_args["business_name"] == "Acme"
        parsed = json.loads(result[0].text)
        assert "uploaded_assets" in parsed


# ---------------------------------------------------------------------------
# Handler tests — keywords
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestGoogleAdsKeywordHandlers:
    """Keyword-related handler tests."""

    async def test_keywords_list(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.list_keywords.return_value = [{"text": "test", "match_type": "BROAD"}]

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_keywords_list", {"customer_id": "123"}
            )

        client.list_keywords.assert_awaited_once()
        assert json.loads(result[0].text) == [{"text": "test", "match_type": "BROAD"}]

    async def test_keywords_add(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.add_keywords.return_value = [{"resource_name": "res"}]

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_keywords_add",
                {
                    "customer_id": "123",
                    "ad_group_id": "10",
                    "keywords": [{"text": "test", "match_type": "BROAD"}],
                },
            )

        client.add_keywords.assert_awaited_once()
        assert json.loads(result[0].text) == [{"resource_name": "res"}]

    async def test_keywords_remove(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.remove_keyword.return_value = {"resource_name": "res"}

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_keywords_remove",
                {
                    "customer_id": "123",
                    "ad_group_id": "10",
                    "criterion_id": "99",
                },
            )

        client.remove_keyword.assert_awaited_once()
        assert json.loads(result[0].text) == {"resource_name": "res"}

    async def test_keywords_suggest(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.suggest_keywords.return_value = [{"keyword": "suggested"}]

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_keywords_suggest",
                {"customer_id": "123", "seed_keywords": ["test"]},
            )

        client.suggest_keywords.assert_awaited_once()
        assert json.loads(result[0].text) == [{"keyword": "suggested"}]

    async def test_keywords_diagnose(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.diagnose_keywords.return_value = {"total": 10, "issues": []}

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_keywords_diagnose",
                {"customer_id": "123", "campaign_id": "456"},
            )

        client.diagnose_keywords.assert_awaited_once_with("456")
        assert json.loads(result[0].text) == {"total": 10, "issues": []}

    async def test_negative_keywords_list(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.list_negative_keywords.return_value = [{"text": "neg"}]

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_negative_keywords_list",
                {"customer_id": "123", "campaign_id": "456"},
            )

        client.list_negative_keywords.assert_awaited_once_with("456")
        assert json.loads(result[0].text) == [{"text": "neg"}]

    async def test_negative_keywords_add(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.add_negative_keywords.return_value = [{"resource_name": "res"}]

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_negative_keywords_add",
                {
                    "customer_id": "123",
                    "campaign_id": "456",
                    "keywords": [{"text": "neg", "match_type": "EXACT"}],
                },
            )

        client.add_negative_keywords.assert_awaited_once()
        assert json.loads(result[0].text) == [{"resource_name": "res"}]


# ---------------------------------------------------------------------------
# Handler tests — budget
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestGoogleAdsBudgetHandlers:
    """Budget-related handler tests."""

    async def test_budget_get(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.get_budget.return_value = {"id": "1", "daily_budget": 5000}

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_budget_get",
                {"customer_id": "123", "campaign_id": "456"},
            )

        client.get_budget.assert_awaited_once_with("456")
        assert json.loads(result[0].text) == {"id": "1", "daily_budget": 5000}

    async def test_budget_update(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.update_budget.return_value = {"resource_name": "res"}

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_budget_update",
                {"customer_id": "123", "budget_id": "789", "amount": 10000},
            )

        client.update_budget.assert_awaited_once()
        assert json.loads(result[0].text) == {"resource_name": "res"}


# ---------------------------------------------------------------------------
# Handler tests — analysis
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestGoogleAdsAnalysisHandlers:
    """Analysis-related handler tests."""

    async def test_performance_report(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.get_performance_report.return_value = [{"clicks": 100}]

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_performance_report",
                {"customer_id": "123"},
            )

        client.get_performance_report.assert_awaited_once()
        assert json.loads(result[0].text) == [{"clicks": 100}]

    async def test_search_terms_report(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.get_search_terms_report.return_value = [{"term": "query"}]

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_search_terms_report",
                {"customer_id": "123"},
            )

        client.get_search_terms_report.assert_awaited_once()
        assert json.loads(result[0].text) == [{"term": "query"}]

    async def test_search_terms_review(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.review_search_terms.return_value = {"candidates": []}

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_search_terms_review",
                {"customer_id": "123", "campaign_id": "456"},
            )

        client.review_search_terms.assert_awaited_once()
        assert json.loads(result[0].text) == {"candidates": []}

    async def test_auction_insights_analyze(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.analyze_auction_insights.return_value = {"competitors": []}

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_auction_insights_analyze",
                {"customer_id": "123", "campaign_id": "456"},
            )

        client.analyze_auction_insights.assert_awaited_once()
        assert json.loads(result[0].text) == {"competitors": []}

    async def test_cpc_detect_trend(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.detect_cpc_trend.return_value = {"direction": "rising"}

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_cpc_detect_trend",
                {"customer_id": "123", "campaign_id": "456"},
            )

        client.detect_cpc_trend.assert_awaited_once()
        assert json.loads(result[0].text) == {"direction": "rising"}

    async def test_device_analyze(self) -> None:
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.analyze_device_performance.return_value = {"devices": []}

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_device_analyze",
                {"customer_id": "123", "campaign_id": "456"},
            )

        client.analyze_device_performance.assert_awaited_once()
        assert json.loads(result[0].text) == {"devices": []}


# ---------------------------------------------------------------------------
# Error-handling tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestGoogleAdsErrorHandling:
    """Verify error handling."""

    async def test_missing_required_param(self) -> None:
        """Returns error text when customer_id is missing and credentials.json has none."""
        mod = _import_google_ads_tools()
        with patch(
            "mureo.auth.load_google_ads_credentials",
            return_value=None,
        ):
            result = await mod.handle_tool("google_ads_campaigns_list", {})
            assert any("Credentials not found" in r.text for r in result)

    async def test_unknown_tool_raises_error(self) -> None:
        """An unknown tool name raises ValueError."""
        mod = _import_google_ads_tools()
        with pytest.raises(ValueError, match="Unknown"):
            await mod.handle_tool("google_ads_unknown_tool", {"customer_id": "123"})

    async def test_no_credentials_returns_error_text(self) -> None:
        """Returns error text when no credentials are present."""
        mod = _import_google_ads_tools()
        with patch(
            "mureo.auth.load_google_ads_credentials",
            return_value=None,
        ):
            result = await mod.handle_tool(
                "google_ads_campaigns_list", {"customer_id": "123"}
            )
        assert len(result) == 1
        assert "Credentials not found" in result[0].text

    async def test_diagnose_campaign_handler(self) -> None:
        """The campaigns.diagnose handler works."""
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.diagnose_campaign_delivery.return_value = {"issues": []}

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_campaigns_diagnose",
                {"customer_id": "123", "campaign_id": "456"},
            )

        client.diagnose_campaign_delivery.assert_awaited_once_with("456")
        assert json.loads(result[0].text) == {"issues": []}

    async def test_handler_api_error(self) -> None:
        """API exceptions are converted into TextContent error messages."""
        mod = _import_google_ads_tools()
        creds, client = _mock_google_ads_context()
        client.list_campaigns.side_effect = RuntimeError("API接続エラー")

        with (
            patch(
                "mureo.auth.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.auth.create_google_ads_client",
                return_value=client,
            ),
        ):
            result = await mod.handle_tool(
                "google_ads_campaigns_list", {"customer_id": "123"}
            )

        assert len(result) == 1
        assert "API error" in result[0].text
        assert "API接続エラー" in result[0].text
