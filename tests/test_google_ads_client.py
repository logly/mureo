"""Tests for Google Ads client.py.

Covers GoogleAdsApiClient's constructor, validation, and the
campaign / ad group / budget / report methods. All Google Ads API
calls are mocked.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from google.ads.googleads.errors import GoogleAdsException

from mureo.google_ads._ad_groups import _AdGroupsMixin
from mureo.google_ads._api_version import GOOGLE_ADS_API_VERSION
from mureo.google_ads.client import (
    _VALID_MATCH_TYPES,
    _VALID_STATUSES,
    PARTNER_CPA_WARNING_RATIO,
    GoogleAdsApiClient,
    _wrap_mutate_error,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_client(
    customer_id: str = "1234567890",
    developer_token: str = "test-dev-token",
    login_customer_id: str | None = None,
) -> GoogleAdsApiClient:
    """Build a GoogleAdsApiClient for tests (the underlying GoogleAdsClient is mocked)."""
    creds = MagicMock()
    with patch("mureo.google_ads.client.GoogleAdsClient") as mock_gads:
        mock_instance = MagicMock()
        mock_gads.return_value = mock_instance
        client = GoogleAdsApiClient(
            credentials=creds,
            customer_id=customer_id,
            developer_token=developer_token,
            login_customer_id=login_customer_id,
        )
    return client


def _make_google_ads_exception(
    message: str = "test error",
    attr_name: str | None = None,
    error_name: str | None = None,
) -> GoogleAdsException:
    """Construct a mock GoogleAdsException."""
    error = MagicMock()
    error.message = message
    if attr_name and error_name:
        code_attr = MagicMock()
        code_attr.name = error_name
        error.error_code = MagicMock(**{attr_name: code_attr})
    else:
        error.error_code = MagicMock(spec=[])
    failure = MagicMock()
    failure.errors = [error]
    exc = GoogleAdsException.__new__(GoogleAdsException)
    # Assign on the INSTANCE. `type(exc)` is GoogleAdsException itself, so a
    # class-level property here would edit the class for the rest of the
    # session and make the real __init__ (`self.failure = failure`) raise
    # AttributeError in every module collected afterwards. `failure` is a
    # plain instance attribute, so the property was never needed.
    exc.failure = failure
    exc._call = MagicMock()
    exc._request_id = "req-123"
    # Mock the failure property.
    return exc


def _make_search_row(**kwargs: Any) -> MagicMock:
    """Mock GAQL search-result row."""
    row = MagicMock()
    for key, value in kwargs.items():
        parts = key.split(".")
        obj = row
        for part in parts[:-1]:
            obj = getattr(obj, part)
        setattr(obj, parts[-1], value)
    return row


# ---------------------------------------------------------------------------
# Constructor
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestGoogleAdsApiClientInit:
    def test_constructor_strips_hyphens_from_customer_id(self) -> None:
        client = _make_client(customer_id="123-456-7890")
        assert client._customer_id == "1234567890"

    def test_constructor_passes_explicit_login_customer_id(self) -> None:
        creds = MagicMock()
        with patch("mureo.google_ads.client.GoogleAdsClient") as mock_gads:
            GoogleAdsApiClient(
                credentials=creds,
                customer_id="1234567890",
                developer_token="tok",
                login_customer_id="9999999999",
            )
            mock_gads.assert_called_once_with(
                credentials=creds,
                developer_token="tok",
                login_customer_id="9999999999",
                version=GOOGLE_ADS_API_VERSION,
            )

    def test_constructor_defaults_login_customer_id_to_customer_id(self) -> None:
        creds = MagicMock()
        with patch("mureo.google_ads.client.GoogleAdsClient") as mock_gads:
            GoogleAdsApiClient(
                credentials=creds,
                customer_id="123-456-7890",
                developer_token="tok",
            )
            mock_gads.assert_called_once_with(
                credentials=creds,
                developer_token="tok",
                login_customer_id="1234567890",
                version=GOOGLE_ADS_API_VERSION,
            )

    def test_constructor_builds_with_none_when_developer_token_omitted(self) -> None:
        """#751: Google stopped issuing developer tokens on 2026-09-09.

        The client must build without one — the SDK accepts ``None`` and
        the API ignores the header — and it must pin the API version so a
        google-ads-python upgrade cannot silently move the services away
        from the ``google.ads.googleads.v25`` types mureo imports.
        """
        creds = MagicMock()
        with patch("mureo.google_ads.client.GoogleAdsClient") as mock_gads:
            client = GoogleAdsApiClient(
                credentials=creds,
                customer_id="1234567890",
            )
            mock_gads.assert_called_once_with(
                credentials=creds,
                developer_token=None,
                login_customer_id="1234567890",
                version=GOOGLE_ADS_API_VERSION,
            )
        assert client._customer_id == "1234567890"

    def test_api_version_constant_is_v25(self) -> None:
        assert GOOGLE_ADS_API_VERSION == "v25"


# ---------------------------------------------------------------------------
# Static validation methods
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestValidateId:
    def test_digits_only_accepted(self) -> None:
        assert GoogleAdsApiClient._validate_id("12345", "test") == "12345"

    def test_non_numeric_rejected(self) -> None:
        with pytest.raises(ValueError, match="Invalid test"):
            GoogleAdsApiClient._validate_id("abc", "test")

    def test_empty_string_rejected(self) -> None:
        with pytest.raises(ValueError):
            GoogleAdsApiClient._validate_id("", "test")

    def test_hyphenated_rejected(self) -> None:
        with pytest.raises(ValueError):
            GoogleAdsApiClient._validate_id("123-456", "test")


@pytest.mark.unit
class TestValidateStatus:
    def test_valid_statuses_accepted(self) -> None:
        for s in _VALID_STATUSES:
            assert GoogleAdsApiClient._validate_status(s) == s

    def test_lowercase_input_converted_to_uppercase(self) -> None:
        assert GoogleAdsApiClient._validate_status("enabled") == "ENABLED"

    def test_invalid_status_rejected(self) -> None:
        with pytest.raises(ValueError, match="Invalid status"):
            GoogleAdsApiClient._validate_status("INVALID")


@pytest.mark.unit
class TestValidateMatchType:
    def test_valid_match_types_accepted(self) -> None:
        for mt in _VALID_MATCH_TYPES:
            assert GoogleAdsApiClient._validate_match_type(mt) == mt

    def test_lowercase_input_converted_to_uppercase(self) -> None:
        assert GoogleAdsApiClient._validate_match_type("broad") == "BROAD"

    def test_invalid_match_type_rejected(self) -> None:
        with pytest.raises(ValueError, match="Invalid match_type"):
            GoogleAdsApiClient._validate_match_type("INVALID")


@pytest.mark.unit
class TestValidateDate:
    def test_valid_yyyy_mm_dd_accepted(self) -> None:
        assert GoogleAdsApiClient._validate_date("2024-01-15", "start") == "2024-01-15"

    def test_invalid_format_rejected(self) -> None:
        with pytest.raises(ValueError, match="YYYY-MM-DD"):
            GoogleAdsApiClient._validate_date("2024/01/15", "start")


@pytest.mark.unit
class TestValidateRecommendationType:
    def test_valid_type_accepted(self) -> None:
        assert GoogleAdsApiClient._validate_recommendation_type("KEYWORD") == "KEYWORD"

    def test_invalid_type_rejected(self) -> None:
        with pytest.raises(ValueError, match="Invalid recommendation_type"):
            GoogleAdsApiClient._validate_recommendation_type("INVALID")


@pytest.mark.unit
class TestValidateResourceName:
    def test_valid_resource_name_accepted(self) -> None:
        import re

        pattern = re.compile(r"customers/\d+/campaigns/\d+")
        result = GoogleAdsApiClient._validate_resource_name(
            "customers/123/campaigns/456", pattern, "resource"
        )
        assert result == "customers/123/campaigns/456"

    def test_invalid_resource_name_rejected(self) -> None:
        import re

        pattern = re.compile(r"customers/\d+/campaigns/\d+")
        with pytest.raises(ValueError, match="Invalid resource"):
            GoogleAdsApiClient._validate_resource_name("invalid", pattern, "resource")


# ---------------------------------------------------------------------------
# Utility methods
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestEscapeGaqlString:
    def test_escapes_single_quote(self) -> None:
        assert GoogleAdsApiClient._escape_gaql_string("it's") == "it\\'s"

    def test_escapes_backslash(self) -> None:
        assert GoogleAdsApiClient._escape_gaql_string("a\\b") == "a\\\\b"

    def test_plain_string_unchanged(self) -> None:
        assert GoogleAdsApiClient._escape_gaql_string("hello") == "hello"


@pytest.mark.unit
class TestExtractErrorDetail:
    def test_returns_message_when_present(self) -> None:
        exc = _make_google_ads_exception("テストエラー")
        assert GoogleAdsApiClient._extract_error_detail(exc) == "テストエラー"

    def test_returns_string_without_message(self) -> None:
        exc = _make_google_ads_exception()
        # If a `message` attribute is present, return it.
        result = GoogleAdsApiClient._extract_error_detail(exc)
        assert isinstance(result, str)

    def test_no_errors_falls_back_to_the_class_name(self) -> None:
        """Never ``str(exc)``: its args carry the request metadata (#603)."""
        exc = _make_google_ads_exception()
        exc.failure.errors = []
        exc.args = ("developer-token: s3cret, authorization: Bearer s3cret",)

        result = GoogleAdsApiClient._extract_error_detail(exc)

        assert result == "GoogleAdsException"
        assert "s3cret" not in result


@pytest.mark.unit
class TestHasErrorCode:
    def test_matching_error_code(self) -> None:
        exc = _make_google_ads_exception(
            attr_name="mutate_error", error_name="RESOURCE_NOT_FOUND"
        )
        assert GoogleAdsApiClient._has_error_code(
            exc, "mutate_error", "RESOURCE_NOT_FOUND"
        )

    def test_non_matching_error_code(self) -> None:
        exc = _make_google_ads_exception(
            attr_name="mutate_error", error_name="OTHER_ERROR"
        )
        assert not GoogleAdsApiClient._has_error_code(
            exc, "mutate_error", "RESOURCE_NOT_FOUND"
        )


@pytest.mark.unit
class TestExtractEvidences:
    def test_returns_evidence_texts(self) -> None:
        entry = MagicMock()
        ev = MagicMock()
        ev.text_list.texts = ["証拠1", "証拠2"]
        entry.evidences = [ev]
        result = GoogleAdsApiClient._extract_evidences(entry)
        assert result == ["証拠1", "証拠2"]

    def test_empty_evidences_return_empty_list(self) -> None:
        entry = MagicMock()
        entry.evidences = []
        assert GoogleAdsApiClient._extract_evidences(entry) == []

    def test_none_evidences_return_empty_list(self) -> None:
        entry = MagicMock()
        entry.evidences = None
        assert GoogleAdsApiClient._extract_evidences(entry) == []


# ---------------------------------------------------------------------------
# _search
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestSearch:
    @pytest.mark.asyncio
    async def test_search_returns_rows(self) -> None:
        client = _make_client()
        mock_row = MagicMock()
        mock_service = MagicMock()
        mock_service.search.return_value = [mock_row]
        client._client.get_service.return_value = mock_service

        result = await client._search("SELECT campaign.id FROM campaign")
        assert len(result) == 1
        assert result[0] is mock_row


# ---------------------------------------------------------------------------
# _period_to_date_clause
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestPeriodToDateClause:
    def test_predefined_period(self) -> None:
        client = _make_client()
        assert client._period_to_date_clause("LAST_30_DAYS") == "DURING LAST_30_DAYS"
        assert client._period_to_date_clause("TODAY") == "DURING TODAY"
        assert client._period_to_date_clause("YESTERDAY") == "DURING YESTERDAY"

    def test_case_insensitive(self) -> None:
        client = _make_client()
        assert client._period_to_date_clause("last_7_days") == "DURING LAST_7_DAYS"

    def test_between_clause_passed_through(self) -> None:
        client = _make_client()
        result = client._period_to_date_clause("BETWEEN '2024-01-01' AND '2024-01-31'")
        assert result == "BETWEEN '2024-01-01' AND '2024-01-31'"

    def test_dotted_range_builds_the_same_clause(self) -> None:
        client = _make_client()
        result = client._period_to_date_clause("2024-01-01..2024-01-31")
        assert result == "BETWEEN '2024-01-01' AND '2024-01-31'"

    def test_invalid_period_rejected(self) -> None:
        client = _make_client()
        with pytest.raises(ValueError):
            client._period_to_date_clause("INVALID")

    def test_BETWEEN_injection_rejected(self) -> None:
        client = _make_client()
        with pytest.raises(ValueError):
            client._period_to_date_clause(
                "BETWEEN '2024-01-01' AND '2024-01-31' OR 1=1"
            )

    def test_BETWEEN_malformed_rejected(self) -> None:
        client = _make_client()
        with pytest.raises(ValueError):
            client._period_to_date_clause("BETWEEN '2024/01/01' AND '2024/01/31'")

    def test_ALL_TIME_rejected(self) -> None:
        client = _make_client()
        with pytest.raises(ValueError):
            client._period_to_date_clause("ALL_TIME")


# ---------------------------------------------------------------------------
# list_accounts
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestListAccounts:
    @pytest.mark.asyncio
    async def test_returns_accessible_customers(self) -> None:
        client = _make_client()
        mock_service = MagicMock()
        mock_response = MagicMock()
        mock_response.resource_names = [
            "customers/111",
            "customers/222",
        ]
        mock_service.list_accessible_customers.return_value = mock_response
        client._client.get_service.return_value = mock_service

        result = await client.list_accounts()
        assert len(result) == 2
        assert result[0] == {"customer_id": "customers/111"}


# ---------------------------------------------------------------------------
# list_campaigns
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestListCampaigns:
    @pytest.mark.asyncio
    async def test_returns_campaigns(self) -> None:
        client = _make_client()
        row = MagicMock()
        row.campaign.id = 111
        row.campaign.name = "テストキャンペーン"
        row.campaign.status = 2  # ENABLED
        row.campaign.serving_status = 2
        row.campaign.bidding_strategy_type = 9
        row.campaign.primary_status = 0
        row.campaign.primary_status_reasons = []
        row.campaign_budget.amount_micros = 5000_000_000  # 5000 JPY

        with patch.object(client, "_search", return_value=[row]):
            result = await client.list_campaigns()

        assert len(result) == 1
        assert result[0]["id"] == "111"
        assert result[0]["daily_budget"] == 5000.0

    @pytest.mark.asyncio
    async def test_status_filter_added_to_query(self) -> None:
        client = _make_client()
        with patch.object(client, "_search", return_value=[]) as mock_search:
            await client.list_campaigns(status_filter="ENABLED")
            query = mock_search.call_args[0][0]
            assert "campaign.status = 'ENABLED'" in query

    @pytest.mark.asyncio
    async def test_invalid_status_filter_rejected(self) -> None:
        client = _make_client()
        with pytest.raises(ValueError, match="Invalid status"):
            await client.list_campaigns(status_filter="INVALID")


# ---------------------------------------------------------------------------
# get_campaign
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestGetCampaign:
    @pytest.mark.asyncio
    async def test_returns_campaign(self) -> None:
        client = _make_client()
        row = MagicMock()
        row.campaign.id = 111
        row.campaign.name = "テスト"
        row.campaign.status = 2
        row.campaign.serving_status = 2
        row.campaign.bidding_strategy_type = 9
        row.campaign.primary_status = 0
        row.campaign.primary_status_reasons = []
        row.campaign_budget.amount_micros = 3000_000_000
        row.campaign_budget.status = 2
        row.campaign.target_impression_share.location = 0
        row.campaign.target_impression_share.location_fraction_micros = 0
        row.campaign.target_impression_share.cpc_bid_ceiling_micros = 0

        with patch.object(client, "_search", return_value=[row]):
            result = await client.get_campaign("111")

        assert result is not None
        assert result["id"] == "111"
        assert result["budget_daily"] == 3000.0

    @pytest.mark.asyncio
    async def test_returns_none_when_not_found(self) -> None:
        client = _make_client()
        with patch.object(client, "_search", return_value=[]):
            result = await client.get_campaign("999")
        assert result is None

    @pytest.mark.asyncio
    async def test_invalid_id_rejected(self) -> None:
        client = _make_client()
        with pytest.raises(ValueError, match="Invalid campaign_id"):
            await client.get_campaign("abc")


# ---------------------------------------------------------------------------
# create_campaign
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestCreateCampaign:
    @pytest.mark.asyncio
    async def test_creates_campaign(self) -> None:
        client = _make_client()
        mock_result = MagicMock()
        mock_result.resource_name = "customers/123/campaigns/456"
        mock_response = MagicMock()
        mock_response.results = [mock_result]
        mock_service = MagicMock()
        mock_service.mutate_campaigns.return_value = mock_response
        client._client.get_service.return_value = mock_service
        client._client.get_type.return_value = MagicMock()
        client._client.enums = MagicMock()

        result = await client.create_campaign(
            {"name": "新規", "bidding_strategy": "MAXIMIZE_CLICKS"}
        )
        assert result["resource_name"] == "customers/123/campaigns/456"

    @pytest.mark.asyncio
    async def test_name_over_256_chars_rejected(self) -> None:
        client = _make_client()
        with pytest.raises(ValueError, match="256 characters"):
            await client.create_campaign({"name": "a" * 257})

    @pytest.mark.asyncio
    async def test_duplicate_name_returns_existing(self) -> None:
        client = _make_client()
        exc = _make_google_ads_exception(
            attr_name="campaign_error",
            error_name="DUPLICATE_CAMPAIGN_NAME",
        )
        mock_service = MagicMock()
        mock_service.mutate_campaigns.side_effect = exc
        client._client.get_service.return_value = mock_service
        client._client.get_type.return_value = MagicMock()
        client._client.enums = MagicMock()

        with patch.object(
            client,
            "_find_campaign_by_name",
            return_value={
                "resource_name": "existing",
                "campaign_id": "1",
                "note": "既存",
            },
        ):
            result = await client.create_campaign({"name": "既存キャンペーン"})
            assert result["note"] == "既存"

    @pytest.mark.asyncio
    async def test_channel_type_display_creates_display_campaign(self) -> None:
        """channel_type=DISPLAY creates a display campaign.

        The network settings are configured for display (content_network=True).
        """
        client = _make_client()
        mock_result = MagicMock()
        mock_result.resource_name = "customers/123/campaigns/789"
        mock_response = MagicMock()
        mock_response.results = [mock_result]
        mock_service = MagicMock()
        mock_service.mutate_campaigns.return_value = mock_response
        client._client.get_service.return_value = mock_service

        # We later verify the values set on campaign_op.create, so we
        # rely on MagicMock's default behaviour (it retains set attributes).
        captured_op = MagicMock()
        client._client.get_type.return_value = captured_op
        client._client.enums = MagicMock()

        result = await client.create_campaign(
            {
                "name": "ディスプレイ新規",
                "bidding_strategy": "MAXIMIZE_CLICKS",
                "channel_type": "DISPLAY",
            }
        )
        assert result["resource_name"] == "customers/123/campaigns/789"

        # Network settings should be configured for display.
        campaign = captured_op.create
        assert campaign.network_settings.target_google_search is False
        assert campaign.network_settings.target_search_network is False
        assert campaign.network_settings.target_content_network is True

    @pytest.mark.asyncio
    async def test_channel_type_omitted_creates_search_campaign(self) -> None:
        """When channel_type is unspecified, a SEARCH campaign is created (legacy behaviour)."""
        client = _make_client()
        mock_result = MagicMock()
        mock_result.resource_name = "customers/123/campaigns/100"
        mock_response = MagicMock()
        mock_response.results = [mock_result]
        mock_service = MagicMock()
        mock_service.mutate_campaigns.return_value = mock_response
        client._client.get_service.return_value = mock_service

        captured_op = MagicMock()
        client._client.get_type.return_value = captured_op
        client._client.enums = MagicMock()

        await client.create_campaign(
            {"name": "検索キャンペーン", "bidding_strategy": "MAXIMIZE_CLICKS"}
        )

        # Search-oriented network settings should be preserved.
        campaign = captured_op.create
        assert campaign.network_settings.target_google_search is True
        assert campaign.network_settings.target_search_network is True
        assert campaign.network_settings.target_content_network is False

    @pytest.mark.asyncio
    async def test_channel_type_search_creates_search_campaign(self) -> None:
        """channel_type=SEARCH behaves the same as omitting it."""
        client = _make_client()
        mock_result = MagicMock()
        mock_result.resource_name = "customers/123/campaigns/200"
        mock_response = MagicMock()
        mock_response.results = [mock_result]
        mock_service = MagicMock()
        mock_service.mutate_campaigns.return_value = mock_response
        client._client.get_service.return_value = mock_service

        captured_op = MagicMock()
        client._client.get_type.return_value = captured_op
        client._client.enums = MagicMock()

        await client.create_campaign(
            {
                "name": "検索キャンペーン",
                "bidding_strategy": "MAXIMIZE_CLICKS",
                "channel_type": "SEARCH",
            }
        )

        campaign = captured_op.create
        assert campaign.network_settings.target_google_search is True
        assert campaign.network_settings.target_content_network is False

    @pytest.mark.asyncio
    async def test_invalid_channel_type_rejected(self) -> None:
        client = _make_client()
        with pytest.raises(ValueError, match="channel_type"):
            await client.create_campaign({"name": "新規", "channel_type": "VIDEO"})


# ---------------------------------------------------------------------------
# update_campaign_status
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestUpdateCampaignStatus:
    @pytest.mark.asyncio
    async def test_ENABLED(self) -> None:
        client = _make_client()
        mock_result = MagicMock()
        mock_result.resource_name = "customers/123/campaigns/456"
        mock_response = MagicMock()
        mock_response.results = [mock_result]
        mock_service = MagicMock()
        mock_service.mutate_campaigns.return_value = mock_response
        client._client.get_service.return_value = mock_service
        client._client.get_type.return_value = MagicMock()
        client._client.enums = MagicMock()

        result = await client.update_campaign_status("111", "ENABLED")
        assert result["resource_name"] == "customers/123/campaigns/456"

    @pytest.mark.asyncio
    async def test_removed_uses_remove_operation(self) -> None:
        client = _make_client()
        mock_result = MagicMock()
        mock_result.resource_name = "customers/123/campaigns/456"
        mock_response = MagicMock()
        mock_response.results = [mock_result]
        mock_service = MagicMock()
        mock_service.mutate_campaigns.return_value = mock_response
        mock_service.campaign_path.return_value = "customers/123/campaigns/111"
        client._client.get_service.return_value = mock_service
        op = MagicMock()
        client._client.get_type.return_value = op
        client._client.enums = MagicMock()

        result = await client.update_campaign_status("111", "REMOVED")
        assert result["resource_name"] == "customers/123/campaigns/456"

    @pytest.mark.asyncio
    async def test_GoogleAdsException_RuntimeError(self) -> None:
        client = _make_client()
        exc = _make_google_ads_exception("mutateエラー")
        mock_service = MagicMock()
        mock_service.mutate_campaigns.side_effect = exc
        client._client.get_service.return_value = mock_service
        client._client.get_type.return_value = MagicMock()
        client._client.enums = MagicMock()

        with pytest.raises(RuntimeError, match="error occurred"):
            await client.update_campaign_status("111", "PAUSED")


# ---------------------------------------------------------------------------
# list_ad_groups
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestListAdGroups:
    @pytest.mark.asyncio
    async def test_returns_ad_groups(self) -> None:
        client = _make_client()
        row = MagicMock()
        row.ad_group.id = 10
        row.ad_group.name = "テストグループ"
        row.ad_group.status = 2
        row.ad_group.cpc_bid_micros = 100_000_000
        row.campaign.id = 1
        row.campaign.name = "テスト"
        row.campaign.status = 2

        with patch.object(client, "_search", return_value=[row]):
            result = await client.list_ad_groups()

        assert len(result) == 1

    @pytest.mark.asyncio
    async def test_campaign_id_filter_added_to_query(self) -> None:
        client = _make_client()
        with patch.object(client, "_search", return_value=[]) as mock_search:
            await client.list_ad_groups(campaign_id="111")
            query = mock_search.call_args[0][0]
            assert "campaigns/111" in query


# ---------------------------------------------------------------------------
# get_ad_group
# ---------------------------------------------------------------------------


def _ad_group_row() -> MagicMock:
    row = MagicMock()
    row.ad_group.id = 10
    row.ad_group.name = "Group A"
    row.ad_group.status = 2
    row.ad_group.campaign = "customers/1234567890/campaigns/1"
    row.ad_group.cpc_bid_micros = 100_000_000
    row.campaign.id = 1
    row.campaign.name = "Campaign A"
    row.campaign.status = 2
    return row


@pytest.mark.unit
def test_ad_group_reads_resolve_to_the_ad_groups_mixin() -> None:
    """_DiagnosticsMixin declares an empty-body list_ad_groups stub, so a base
    order that puts it ahead of _AdGroupsMixin would make the read return None."""
    assert GoogleAdsApiClient.list_ad_groups is _AdGroupsMixin.list_ad_groups
    assert GoogleAdsApiClient.get_ad_group is _AdGroupsMixin.get_ad_group


@pytest.mark.unit
class TestGetAdGroup:
    @pytest.mark.asyncio
    async def test_queries_one_ad_group_by_id(self) -> None:
        client = _make_client()
        with patch.object(client, "_search", return_value=[]) as mock_search:
            await client.get_ad_group("10")
        assert mock_search.call_count == 1
        query = mock_search.call_args[0][0]
        assert "FROM ad_group" in query
        assert "ad_group.id = 10" in query

    @pytest.mark.asyncio
    async def test_selects_the_same_fields_as_list_ad_groups(self) -> None:
        client = _make_client()
        with patch.object(client, "_search", return_value=[]) as mock_search:
            await client.get_ad_group("10")
            await client.list_ad_groups()
        get_query, list_query = (c[0][0] for c in mock_search.call_args_list)
        assert get_query.split("WHERE")[0] == list_query.split("ORDER BY")[0]

    @pytest.mark.asyncio
    async def test_returns_the_row_list_ad_groups_returns(self) -> None:
        client = _make_client()
        row = _ad_group_row()
        with patch.object(client, "_search", return_value=[row]):
            listed = await client.list_ad_groups()
            result = await client.get_ad_group("10")
        assert result == listed[0]
        assert result is not None
        assert result["id"] == "10"
        assert result["campaign_name"] == "Campaign A"

    @pytest.mark.asyncio
    async def test_returns_none_when_not_found(self) -> None:
        client = _make_client()
        with patch.object(client, "_search", return_value=[]):
            result = await client.get_ad_group("999")
        assert result is None

    @pytest.mark.asyncio
    async def test_invalid_id_rejected_before_any_query(self) -> None:
        client = _make_client()
        with (
            patch.object(client, "_search", return_value=[]) as mock_search,
            pytest.raises(ValueError, match="Invalid ad_group_id"),
        ):
            await client.get_ad_group("10 OR 1=1")
        mock_search.assert_not_called()


# ---------------------------------------------------------------------------
# create_ad_group
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestCreateAdGroup:
    @pytest.mark.asyncio
    async def test_creates_ad_group(self) -> None:
        client = _make_client()
        mock_result = MagicMock()
        mock_result.resource_name = "customers/123/adGroups/789"
        mock_response = MagicMock()
        mock_response.results = [mock_result]
        mock_service = MagicMock()
        mock_service.mutate_ad_groups.return_value = mock_response
        client._client.get_service.return_value = mock_service
        client._client.get_type.return_value = MagicMock()
        client._client.enums = MagicMock()

        result = await client.create_ad_group(
            {
                "name": "新規グループ",
                "campaign_id": "111",
            }
        )
        assert result["resource_name"] == "customers/123/adGroups/789"


# ---------------------------------------------------------------------------
# update_ad_group
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestUpdateAdGroup:
    @pytest.mark.asyncio
    async def test_updates_name(self) -> None:
        client = _make_client()
        mock_result = MagicMock()
        mock_result.resource_name = "customers/123/adGroups/789"
        mock_response = MagicMock()
        mock_response.results = [mock_result]
        mock_service = MagicMock()
        mock_service.mutate_ad_groups.return_value = mock_response
        client._client.get_service.return_value = mock_service
        client._client.get_type.return_value = MagicMock()
        client._client.enums = MagicMock()

        result = await client.update_ad_group(
            {
                "ad_group_id": "789",
                "name": "更新名",
            }
        )
        assert result["resource_name"] == "customers/123/adGroups/789"

    @pytest.mark.asyncio
    async def test_no_fields_returns_error(self) -> None:
        client = _make_client()
        client._client.get_service.return_value = MagicMock()
        client._client.get_type.return_value = MagicMock()

        result = await client.update_ad_group({"ad_group_id": "789"})
        assert result["error"] is True

    @pytest.mark.asyncio
    async def test_invalid_status_returns_error(self) -> None:
        client = _make_client()
        client._client.get_service.return_value = MagicMock()
        client._client.get_type.return_value = MagicMock()
        client._client.enums = MagicMock()

        result = await client.update_ad_group(
            {
                "ad_group_id": "789",
                "status": "INVALID",
            }
        )
        assert result["error"] is True
        assert "Invalid status" in result["message"]

    @pytest.mark.asyncio
    async def test_cpc_bid_micros_refused_under_automated_bidding(self) -> None:
        """When the parent campaign uses an automated bidding strategy
        (e.g. MAXIMIZE_CLICKS), updating cpc_bid_micros is rejected
        upfront with a clear error.
        """
        client = _make_client()
        # Return that the parent campaign is MAXIMIZE_CLICKS (enum 9, TARGET_SPEND).
        row = MagicMock()
        row.campaign.bidding_strategy_type = 9  # MAXIMIZE_CLICKS
        with patch.object(client, "_search", return_value=[row]):
            result = await client.update_ad_group(
                {
                    "ad_group_id": "789",
                    "cpc_bid_micros": 200_000,
                }
            )
        assert result["error"] is True
        assert "cpc_bid_micros" in result["message"]
        assert "MAXIMIZE_CLICKS" in result["message"]

    @pytest.mark.asyncio
    async def test_cpc_bid_micros_allowed_under_manual_cpc(self) -> None:
        """For MANUAL_CPC campaigns, cpc_bid_micros is updated as usual."""
        client = _make_client()
        row = MagicMock()
        row.campaign.bidding_strategy_type = 3  # MANUAL_CPC

        mock_result = MagicMock()
        mock_result.resource_name = "customers/123/adGroups/789"
        mock_response = MagicMock()
        mock_response.results = [mock_result]
        mock_service = MagicMock()
        mock_service.mutate_ad_groups.return_value = mock_response
        client._client.get_service.return_value = mock_service
        client._client.get_type.return_value = MagicMock()
        client._client.enums = MagicMock()

        with patch.object(client, "_search", return_value=[row]):
            result = await client.update_ad_group(
                {
                    "ad_group_id": "789",
                    "cpc_bid_micros": 200_000,
                }
            )
        assert result["resource_name"] == "customers/123/adGroups/789"


# ---------------------------------------------------------------------------
# get_budget / update_budget / create_budget
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestBudget:
    @pytest.mark.asyncio
    async def test_get_budget_returns_budget(self) -> None:
        client = _make_client()
        row = MagicMock()
        row.campaign_budget.id = 100
        row.campaign_budget.amount_micros = 10000_000_000
        row.campaign_budget.status = 2

        with patch.object(client, "_search", return_value=[row]):
            result = await client.get_budget("111")

        assert result is not None
        assert result["daily_budget"] == 10000.0

    @pytest.mark.asyncio
    async def test_get_budget_returns_none_when_not_found(self) -> None:
        client = _make_client()
        with patch.object(client, "_search", return_value=[]):
            result = await client.get_budget("999")
        assert result is None

    @pytest.mark.asyncio
    async def test_update_budget_succeeds(self) -> None:
        client = _make_client()
        mock_result = MagicMock()
        mock_result.resource_name = "customers/123/budgets/100"
        mock_response = MagicMock()
        mock_response.results = [mock_result]
        mock_service = MagicMock()
        mock_service.mutate_campaign_budgets.return_value = mock_response
        client._client.get_service.return_value = mock_service
        client._client.get_type.return_value = MagicMock()

        result = await client.update_budget(
            {
                "budget_id": "100",
                "amount": 5000,
            }
        )
        assert result["resource_name"] == "customers/123/budgets/100"

    @pytest.mark.asyncio
    async def test_update_budget_amount_micros_exact(self) -> None:
        """``amount_micros`` is sent verbatim — no float round-trip (#277)."""
        client = _make_client()
        mock_result = MagicMock()
        mock_result.resource_name = "customers/123/budgets/100"
        mock_response = MagicMock()
        mock_response.results = [mock_result]
        mock_service = MagicMock()
        mock_service.mutate_campaign_budgets.return_value = mock_response
        client._client.get_service.return_value = mock_service
        budget_op = MagicMock()
        client._client.get_type.return_value = budget_op

        await client.update_budget({"budget_id": "100", "amount_micros": 1_234_567})

        assert budget_op.update.amount_micros == 1_234_567

    @pytest.mark.asyncio
    async def test_update_budget_zero_amount_rejected(self) -> None:
        client = _make_client()
        with pytest.raises(ValueError, match="positive number"):
            await client.update_budget({"budget_id": "100", "amount": 0})

    @pytest.mark.asyncio
    async def test_update_budget_negative_amount_rejected(self) -> None:
        client = _make_client()
        with pytest.raises(ValueError, match="positive number"):
            await client.update_budget({"budget_id": "100", "amount": -100})

    @pytest.mark.asyncio
    async def test_update_budget_over_ceiling_rejected(self) -> None:
        client = _make_client()
        with pytest.raises(ValueError, match="ceiling"):
            await client.update_budget({"budget_id": "100", "amount": 2_000_000_000})

    @pytest.mark.asyncio
    async def test_update_budget_both_amounts_rejected(self) -> None:
        client = _make_client()
        with pytest.raises(ValueError, match="not both"):
            await client.update_budget(
                {"budget_id": "100", "amount": 5000, "amount_micros": 5_000_000}
            )

    @pytest.mark.asyncio
    async def test_update_budget_no_amount_rejected(self) -> None:
        client = _make_client()
        with pytest.raises(ValueError, match="required"):
            await client.update_budget({"budget_id": "100"})

    @pytest.mark.asyncio
    async def test_update_budget_amount_micros_bool_rejected(self) -> None:
        client = _make_client()
        with pytest.raises(ValueError, match="integer"):
            await client.update_budget({"budget_id": "100", "amount_micros": True})

    @pytest.mark.asyncio
    async def test_update_budget_inf_rejected(self) -> None:
        client = _make_client()
        with pytest.raises(ValueError, match="finite"):
            await client.update_budget({"budget_id": "100", "amount": float("inf")})

    # --- Budget type (daily vs total/CUSTOM_PERIOD) — #366 task 3 ---

    @pytest.mark.asyncio
    async def test_get_budget_exposes_period_and_total(self) -> None:
        """get_budget surfaces period / delivery_method / total / name (#366)."""
        client = _make_client()
        row = MagicMock()
        row.campaign_budget.id = 100
        row.campaign_budget.name = "Q3 total budget"
        row.campaign_budget.amount_micros = 10000_000_000
        row.campaign_budget.total_amount_micros = 900_000_000_000
        row.campaign_budget.status = 2  # ENABLED
        row.campaign_budget.period = 5  # CUSTOM_PERIOD
        row.campaign_budget.delivery_method = 2  # STANDARD
        row.campaign_budget.reference_count = 2

        with patch.object(client, "_search", return_value=[row]):
            result = await client.get_budget("111")

        assert result is not None
        assert result["name"] == "Q3 total budget"
        assert result["period"] == "CUSTOM_PERIOD"
        assert result["delivery_method"] == "STANDARD"
        assert result["status"] == "ENABLED"
        assert result["total_amount_micros"] == 900_000_000_000
        assert result["total_budget"] == 900_000.0
        assert result["reference_count"] == 2

    @pytest.mark.asyncio
    async def test_get_budget_daily_has_no_total(self) -> None:
        """A DAILY budget reports period=DAILY and null total fields."""
        client = _make_client()
        row = MagicMock()
        row.campaign_budget.id = 100
        row.campaign_budget.name = "daily"
        row.campaign_budget.amount_micros = 10000_000_000
        row.campaign_budget.total_amount_micros = 0  # proto default = unset
        row.campaign_budget.status = 2
        row.campaign_budget.period = 2  # DAILY
        row.campaign_budget.delivery_method = 2
        row.campaign_budget.reference_count = 1

        with patch.object(client, "_search", return_value=[row]):
            result = await client.get_budget("111")

        assert result is not None
        assert result["period"] == "DAILY"
        assert result["total_amount_micros"] is None
        assert result["total_budget"] is None

    @pytest.mark.asyncio
    async def test_update_budget_total_amount_micros_exact(self) -> None:
        """total_amount_micros is sent verbatim on a CUSTOM_PERIOD budget."""
        client = _make_client()
        mock_result = MagicMock()
        mock_result.resource_name = "customers/123/budgets/100"
        mock_response = MagicMock()
        mock_response.results = [mock_result]
        mock_service = MagicMock()
        mock_service.mutate_campaign_budgets.return_value = mock_response
        client._client.get_service.return_value = mock_service
        budget_op = MagicMock()
        client._client.get_type.return_value = budget_op

        await client.update_budget(
            {"budget_id": "100", "total_amount_micros": 900_000_000_000}
        )

        assert budget_op.update.total_amount_micros == 900_000_000_000

    @pytest.mark.asyncio
    async def test_update_budget_total_amount_units_converted(self) -> None:
        client = _make_client()
        mock_response = MagicMock()
        mock_response.results = [MagicMock()]
        mock_service = MagicMock()
        mock_service.mutate_campaign_budgets.return_value = mock_response
        client._client.get_service.return_value = mock_service
        budget_op = MagicMock()
        client._client.get_type.return_value = budget_op

        await client.update_budget({"budget_id": "100", "total_amount": 900_000})

        assert budget_op.update.total_amount_micros == 900_000_000_000

    @pytest.mark.asyncio
    async def test_update_budget_total_both_amounts_rejected(self) -> None:
        client = _make_client()
        with pytest.raises(ValueError, match="not both"):
            await client.update_budget(
                {
                    "budget_id": "100",
                    "total_amount": 900_000,
                    "total_amount_micros": 900_000_000_000,
                }
            )

    @pytest.mark.asyncio
    async def test_update_budget_total_zero_amount_rejected(self) -> None:
        client = _make_client()
        with pytest.raises(ValueError, match="positive number"):
            await client.update_budget({"budget_id": "100", "total_amount_micros": 0})

    @pytest.mark.asyncio
    async def test_update_budget_total_over_ceiling_rejected(self) -> None:
        client = _make_client()
        with pytest.raises(ValueError, match="ceiling"):
            await client.update_budget(
                {"budget_id": "100", "total_amount": 2_000_000_000}
            )

    @pytest.mark.asyncio
    async def test_update_budget_daily_and_total_together(self) -> None:
        """Daily and total amounts may be updated in a single mutate."""
        client = _make_client()
        mock_response = MagicMock()
        mock_response.results = [MagicMock()]
        mock_service = MagicMock()
        mock_service.mutate_campaign_budgets.return_value = mock_response
        client._client.get_service.return_value = mock_service
        budget_op = MagicMock()
        client._client.get_type.return_value = budget_op

        await client.update_budget(
            {
                "budget_id": "100",
                "amount_micros": 5_000_000,
                "total_amount_micros": 900_000_000_000,
            }
        )

        assert budget_op.update.amount_micros == 5_000_000
        assert budget_op.update.total_amount_micros == 900_000_000_000

    @pytest.mark.asyncio
    async def test_create_budget_custom_period_total(self) -> None:
        """create_budget sets period=CUSTOM_PERIOD and total_amount_micros."""
        client = _make_client()
        mock_result = MagicMock()
        mock_result.resource_name = "customers/123/budgets/200"
        mock_response = MagicMock()
        mock_response.results = [mock_result]
        mock_service = MagicMock()
        mock_service.mutate_campaign_budgets.return_value = mock_response
        client._client.get_service.return_value = mock_service
        budget_op = MagicMock()
        client._client.get_type.return_value = budget_op
        client._client.enums = MagicMock()

        result = await client.create_budget(
            {
                "name": "Q3 total",
                "period": "CUSTOM_PERIOD",
                "total_amount_micros": 900_000_000_000,
            }
        )

        assert result["resource_name"] == "customers/123/budgets/200"
        assert budget_op.create.total_amount_micros == 900_000_000_000
        assert (
            budget_op.create.period
            == client._client.enums.BudgetPeriodEnum.CUSTOM_PERIOD
        )

    @pytest.mark.asyncio
    async def test_create_budget_total_requires_custom_period(self) -> None:
        """A total amount without period=CUSTOM_PERIOD is contradictory."""
        client = _make_client()
        with pytest.raises(ValueError, match="CUSTOM_PERIOD"):
            await client.create_budget(
                {"name": "bad", "total_amount_micros": 900_000_000_000}
            )

    @pytest.mark.asyncio
    async def test_create_budget_custom_period_requires_total(self) -> None:
        """CUSTOM_PERIOD without a total fails fast, before any API call."""
        client = _make_client()
        with pytest.raises(ValueError, match="total_amount"):
            await client.create_budget(
                {"name": "bad", "amount": 1000, "period": "CUSTOM_PERIOD"}
            )

    @pytest.mark.asyncio
    async def test_create_budget_invalid_period(self) -> None:
        client = _make_client()
        with pytest.raises(ValueError, match="period"):
            await client.create_budget(
                {"name": "bad", "amount": 1000, "period": "WEEKLY"}
            )

    @pytest.mark.asyncio
    async def test_create_budget_requires_some_amount(self) -> None:
        client = _make_client()
        with pytest.raises(ValueError, match="required"):
            await client.create_budget({"name": "empty"})

    @pytest.mark.asyncio
    async def test_create_budget_succeeds(self) -> None:
        client = _make_client()
        mock_result = MagicMock()
        mock_result.resource_name = "customers/123/budgets/200"
        mock_response = MagicMock()
        mock_response.results = [mock_result]
        mock_service = MagicMock()
        mock_service.mutate_campaign_budgets.return_value = mock_response
        client._client.get_service.return_value = mock_service
        client._client.get_type.return_value = MagicMock()
        client._client.enums = MagicMock()

        result = await client.create_budget(
            {
                "name": "テスト予算",
                "amount": 3000,
            }
        )
        assert result["resource_name"] == "customers/123/budgets/200"

    @pytest.mark.asyncio
    async def test_create_budget_name_over_256_chars_rejected(self) -> None:
        client = _make_client()
        with pytest.raises(ValueError, match="256 characters"):
            await client.create_budget({"name": "a" * 257, "amount": 1000})

    @pytest.mark.asyncio
    async def test_create_budget_zero_amount_rejected(self) -> None:
        client = _make_client()
        with pytest.raises(ValueError, match="positive number"):
            await client.create_budget({"name": "test", "amount": 0})

    @pytest.mark.asyncio
    async def test_create_budget_duplicate_name_returns_existing(self) -> None:
        client = _make_client()
        exc = _make_google_ads_exception(
            attr_name="campaign_budget_error",
            error_name="DUPLICATE_NAME",
        )
        mock_service = MagicMock()
        mock_service.mutate_campaign_budgets.side_effect = exc
        client._client.get_service.return_value = mock_service
        client._client.get_type.return_value = MagicMock()
        client._client.enums = MagicMock()

        with patch.object(
            client,
            "_find_budget_by_name",
            return_value={
                "resource_name": "existing",
                "budget_id": "100",
                "note": "既存",
            },
        ):
            result = await client.create_budget({"name": "既存", "amount": 1000})
            assert result["note"] == "既存"


# ---------------------------------------------------------------------------
# update_campaign
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestUpdateCampaign:
    @pytest.mark.asyncio
    async def test_updates_name(self) -> None:
        client = _make_client()
        mock_result = MagicMock()
        mock_result.resource_name = "customers/123/campaigns/111"
        mock_response = MagicMock()
        mock_response.results = [mock_result]
        mock_service = MagicMock()
        mock_service.mutate_campaigns.return_value = mock_response
        client._client.get_service.return_value = mock_service
        client._client.get_type.return_value = MagicMock()

        result = await client.update_campaign(
            {
                "campaign_id": "111",
                "name": "新名前",
            }
        )
        assert result["resource_name"] == "customers/123/campaigns/111"

    @pytest.mark.asyncio
    async def test_no_fields_rejected(self) -> None:
        client = _make_client()
        client._client.get_service.return_value = MagicMock()
        client._client.get_type.return_value = MagicMock()

        with pytest.raises(ValueError, match="No fields specified"):
            await client.update_campaign({"campaign_id": "111"})

    @pytest.mark.asyncio
    async def test_maximize_clicks_with_target_cpa_rejected(self) -> None:
        client = _make_client()
        client._client.get_service.return_value = MagicMock()
        client._client.get_type.return_value = MagicMock()

        with pytest.raises(ValueError, match="MAXIMIZE_CLICKS"):
            await client.update_campaign(
                {
                    "campaign_id": "111",
                    "bidding_strategy": "MAXIMIZE_CLICKS",
                    "target_cpa_micros": 1000,
                }
            )


# ---------------------------------------------------------------------------
# _set_bidding_strategy
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestSetBiddingStrategy:
    def test_unsupported_strategy_rejected(self) -> None:
        client = _make_client()
        campaign = MagicMock()
        with pytest.raises(ValueError, match="Unsupported bidding strategy"):
            client._set_bidding_strategy(campaign, "INVALID_STRATEGY", {})

    def test_target_cpa_missing_parameter_rejected(self) -> None:
        client = _make_client()
        campaign = MagicMock()
        with pytest.raises(ValueError, match="target_cpa_micros"):
            client._set_bidding_strategy(campaign, "TARGET_CPA", {})

    def test_target_cpa_negative_value_rejected(self) -> None:
        client = _make_client()
        campaign = MagicMock()
        with pytest.raises(ValueError, match="positive integer"):
            client._set_bidding_strategy(
                campaign, "TARGET_CPA", {"target_cpa_micros": -1}
            )

    def test_target_roas_missing_parameter_rejected(self) -> None:
        client = _make_client()
        campaign = MagicMock()
        with pytest.raises(ValueError, match="target_roas_value"):
            client._set_bidding_strategy(campaign, "TARGET_ROAS", {})

    def test_target_roas_negative_value_rejected(self) -> None:
        client = _make_client()
        campaign = MagicMock()
        with pytest.raises(ValueError, match="positive number"):
            client._set_bidding_strategy(
                campaign, "TARGET_ROAS", {"target_roas_value": -1.0}
            )

    def test_maximize_clicks_negative_cpc_ceiling_rejected(self) -> None:
        client = _make_client()
        campaign = MagicMock()
        client._client.get_type.return_value = MagicMock()
        with pytest.raises(ValueError, match="positive integer"):
            client._set_bidding_strategy(
                campaign, "MAXIMIZE_CLICKS", {"cpc_bid_ceiling_micros": -100}
            )


# ---------------------------------------------------------------------------
# get_performance_report
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestGetPerformanceReport:
    @pytest.mark.asyncio
    async def test_returns_report_rows(self) -> None:
        client = _make_client()
        row = MagicMock()
        row.campaign.id = 111
        row.campaign.name = "テスト"
        row.metrics.impressions = 1000
        row.metrics.clicks = 50
        row.metrics.cost_micros = 5000_000_000
        row.metrics.conversions = 5
        row.metrics.ctr = 0.05
        row.metrics.average_cpc = 100_000_000
        row.metrics.cost_per_conversion = 1000_000_000

        with patch.object(client, "_search", return_value=[row]):
            result = await client.get_performance_report()

        assert len(result) >= 1


# ---------------------------------------------------------------------------
# get_network_performance_report
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestGetNetworkPerformanceReport:
    @pytest.mark.asyncio
    async def test_returns_search_network_row(self) -> None:
        client = _make_client()
        row = MagicMock()
        row.campaign.id = 111
        row.campaign.name = "テスト"
        row.segments.ad_network_type = "SEARCH"
        row.metrics.impressions = 1000
        row.metrics.clicks = 50
        row.metrics.cost_micros = 5000_000_000
        row.metrics.conversions = 5.0
        row.metrics.ctr = 0.05
        row.metrics.average_cpc = 100_000_000
        row.metrics.cost_per_conversion = 1000_000_000

        with patch.object(client, "_search", return_value=[row]):
            result = await client.get_network_performance_report()

        assert len(result) == 1
        assert result[0]["network_type"] == "SEARCH"
        assert result[0]["network_label"] == "Google Search"

    @pytest.mark.asyncio
    async def test_network_type_on_the_real_row_shape(self) -> None:
        """The same split, driven by the row ``_search`` actually returns.

        The MagicMock tests here assign the string "SEARCH"; the real row is
        raw protobuf and ``segments.ad_network_type`` is a plain int. This read
        worked in production only because it carried hardcoded digit fallbacks
        ("2", "3") beside the names; it now resolves the enum instead, so the
        fallbacks are gone and this pins the behaviour they used to carry
        (#588).
        """
        from google.ads.googleads import util
        from google.ads.googleads.v25.services.types.google_ads_service import (
            GoogleAdsRow,
        )

        def _raw_row(network: int) -> Any:
            row = GoogleAdsRow()
            row.campaign.id = 111
            row.campaign.name = "テスト"
            row.segments.ad_network_type = network
            row.metrics.impressions = 1000
            row.metrics.clicks = 50
            row.metrics.cost_micros = 5000_000_000
            row.metrics.conversions = 5.0
            row.metrics.ctr = 0.05
            row.metrics.average_cpc = 100_000_000
            return util.convert_proto_plus_to_protobuf(row)

        client = _make_client()
        rows = [
            _raw_row(2),
            _raw_row(3),
            _raw_row(4),
        ]  # SEARCH, SEARCH_PARTNERS, CONTENT
        assert isinstance(rows[0].segments.ad_network_type, int)  # delivered shape

        with patch.object(client, "_search", return_value=rows):
            result = await client.get_network_performance_report()

        assert [r["network_type"] for r in result] == ["SEARCH", "SEARCH_PARTNERS"]
        assert [r["network_label"] for r in result] == [
            "Google Search",
            "Search Partners",
        ]

    @pytest.mark.asyncio
    async def test_display_and_other_networks_skipped(self) -> None:
        client = _make_client()
        row = MagicMock()
        row.segments.ad_network_type = "DISPLAY"

        with patch.object(client, "_search", return_value=[row]):
            result = await client.get_network_performance_report()

        assert len(result) == 0

    @pytest.mark.asyncio
    async def test_zero_conversions_gives_zero_cpa(self) -> None:
        client = _make_client()
        row = MagicMock()
        row.campaign.id = 111
        row.campaign.name = "テスト"
        row.segments.ad_network_type = "SEARCH_PARTNERS"
        row.metrics.impressions = 100
        row.metrics.clicks = 10
        row.metrics.cost_micros = 1000_000_000
        row.metrics.conversions = 0.0
        row.metrics.ctr = 0.1
        row.metrics.average_cpc = 100_000_000
        row.metrics.cost_per_conversion = 0

        with patch.object(client, "_search", return_value=[row]):
            result = await client.get_network_performance_report()

        assert result[0]["cost_per_conversion"] == 0


# ---------------------------------------------------------------------------
# _wrap_mutate_error decorator
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestWrapMutateError:
    @pytest.mark.asyncio
    async def test_passes_result_through_on_success(self) -> None:
        """The decorator does not interfere with normal execution."""

        class FakeClient:
            _customer_id = "123"

            @staticmethod
            def _extract_error_detail(exc: Any) -> str:
                return "detail"

            @staticmethod
            def _has_error_code(exc: Any, attr: str, name: str) -> bool:
                return False

            @_wrap_mutate_error("テスト操作")
            async def do_something(self) -> dict[str, str]:
                return {"ok": "true"}

        client = FakeClient()
        result = await client.do_something()
        assert result == {"ok": "true"}

    @pytest.mark.asyncio
    async def test_RESOURCE_NOT_FOUND(self) -> None:
        """For RESOURCE_NOT_FOUND, returns a concrete hint."""
        exc = _make_google_ads_exception(
            attr_name="mutate_error",
            error_name="RESOURCE_NOT_FOUND",
        )

        class FakeClient:
            _customer_id = "123"

            @staticmethod
            def _extract_error_detail(e: Any) -> str:
                return "not found"

            @staticmethod
            def _has_error_code(e: Any, attr: str, name: str) -> bool:
                return attr == "mutate_error" and name == "RESOURCE_NOT_FOUND"

            @_wrap_mutate_error("テスト操作")
            async def do_something(self) -> dict[str, str]:
                raise exc

        client = FakeClient()
        with pytest.raises(RuntimeError, match="not found"):
            await client.do_something()

    @pytest.mark.asyncio
    async def test_generic_google_ads_exception_raises_runtime_error(self) -> None:
        exc = _make_google_ads_exception("一般エラー")

        class FakeClient:
            _customer_id = "123"

            @staticmethod
            def _extract_error_detail(e: Any) -> str:
                return "general error"

            @staticmethod
            def _has_error_code(e: Any, attr: str, name: str) -> bool:
                return False

            @_wrap_mutate_error("テスト操作")
            async def do_something(self) -> dict[str, str]:
                raise exc

        client = FakeClient()
        with pytest.raises(RuntimeError, match="error occurred"):
            await client.do_something()

    @pytest.mark.asyncio
    async def test_api_error_detail_included_in_message(self) -> None:
        """The detailed message returned by the Google Ads API is included in
        the RuntimeError.

        This surfaces concrete rejection reasons (e.g. "bid is below
        the minimum") to the agent.
        """
        exc = _make_google_ads_exception("bid too low")

        detail_text = "The cpc_bid_micros is below the minimum bid of 1000000 micros"

        class FakeClient:
            _customer_id = "123"

            @staticmethod
            def _extract_error_detail(e: Any) -> str:
                return detail_text

            @staticmethod
            def _has_error_code(e: Any, attr: str, name: str) -> bool:
                return False

            @_wrap_mutate_error("ad group update")
            async def do_something(self) -> dict[str, str]:
                raise exc

        client = FakeClient()
        with pytest.raises(RuntimeError) as exc_info:
            await client.do_something()
        # The detailed message should be included.
        assert "minimum bid" in str(exc_info.value)
        assert "ad group update" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_resource_not_found_also_includes_detail(self) -> None:
        """Includes the API detail in addition to the RESOURCE_NOT_FOUND hint."""
        exc = _make_google_ads_exception(
            attr_name="mutate_error",
            error_name="RESOURCE_NOT_FOUND",
        )

        class FakeClient:
            _customer_id = "123"

            @staticmethod
            def _extract_error_detail(e: Any) -> str:
                return "Resource customer/123/ads/999 not found"

            @staticmethod
            def _has_error_code(e: Any, attr: str, name: str) -> bool:
                return attr == "mutate_error" and name == "RESOURCE_NOT_FOUND"

            @_wrap_mutate_error("ads update")
            async def do_something(self) -> dict[str, str]:
                raise exc

        client = FakeClient()
        with pytest.raises(RuntimeError) as exc_info:
            await client.do_something()
        msg = str(exc_info.value)
        # The existing hint should be included.
        assert "not found" in msg
        assert "list tool" in msg
        # The API detail should also be included.
        assert "customer/123/ads/999" in msg


# ---------------------------------------------------------------------------
# _check_budget_bidding_compatibility
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestCheckBudgetBiddingCompatibility:
    @pytest.mark.asyncio
    async def test_shared_budget_with_smart_bidding_rejected(self) -> None:
        client = _make_client()
        row = MagicMock()
        row.campaign_budget.explicitly_shared = True

        with (
            patch.object(client, "_search", return_value=[row]),
            pytest.raises(ValueError, match="misconfigured unless every campaign"),
        ):
            await client._check_budget_bidding_compatibility(
                "100", "MAXIMIZE_CONVERSIONS"
            )

    @pytest.mark.asyncio
    async def test_shared_budget_maximize_conversion_value_refused(self) -> None:
        """Maximize conversion value is a smart strategy too (#900)."""
        client = _make_client()
        row = MagicMock()
        row.campaign_budget.explicitly_shared = True

        with (
            patch.object(client, "_search", return_value=[row]),
            pytest.raises(ValueError, match="misconfigured unless every campaign"),
        ):
            await client._check_budget_bidding_compatibility(
                "100", "MAXIMIZE_CONVERSION_VALUE"
            )

    @pytest.mark.asyncio
    async def test_shared_budget_refusal_remedy_omits_maximize_clicks(
        self,
    ) -> None:
        """MAXIMIZE_CLICKS is in Help's misconfigured group; not a remedy (#908)."""
        client = _make_client()
        row = MagicMock()
        row.campaign_budget.explicitly_shared = True

        with (
            patch.object(client, "_search", return_value=[row]),
            pytest.raises(ValueError) as exc_info,
        ):
            await client._check_budget_bidding_compatibility(
                "100", "MAXIMIZE_CONVERSIONS"
            )
        msg = str(exc_info.value)
        assert "MAXIMIZE_CLICKS" not in msg
        assert "google_ads_budget_create" in msg
        assert "MANUAL_CPC" in msg

    @pytest.mark.asyncio
    async def test_non_shared_budget_allowed(self) -> None:
        client = _make_client()
        row = MagicMock()
        row.campaign_budget.explicitly_shared = False

        with patch.object(client, "_search", return_value=[row]):
            await client._check_budget_bidding_compatibility("100", "TARGET_CPA")

    @pytest.mark.asyncio
    async def test_non_smart_bidding_skips_check(self) -> None:
        client = _make_client()
        # Verify that _search is not called.
        with patch.object(client, "_search") as mock_search:
            await client._check_budget_bidding_compatibility("100", "MANUAL_CPC")
            mock_search.assert_not_called()


# ---------------------------------------------------------------------------
# PARTNER_CPA_WARNING_RATIO constant
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestConstants:
    def test_partner_cpa_warning_ratio(self) -> None:
        assert PARTNER_CPA_WARNING_RATIO == 2.0
