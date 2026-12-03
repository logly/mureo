"""Tests for the Meta Ads mappers.

Feeds mock data to each function in mappers.py and verifies the
conversions.
"""

from __future__ import annotations

import pytest

from mureo.meta_ads._conversion_count import _safe_float
from mureo.meta_ads.mappers import (
    _extract_conversions,
    _extract_cost_per_conversion,
    _minor_units_to_amount,
    _safe_int,
    map_ad,
    map_ad_set,
    map_campaign,
    map_insights,
)

# ---------------------------------------------------------------------------
# Helper functions
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestMinorUnitsToAmount:
    def test_converts_cents_string(self) -> None:
        assert _minor_units_to_amount("100000", "USD") == 1000.0

    def test_converts_cents_integer(self) -> None:
        assert _minor_units_to_amount(50000, "USD") == 500.0

    def test_jpy_offset_one_is_unchanged(self) -> None:
        assert _minor_units_to_amount("5000", "JPY") == 5000.0

    def test_none_is_zero(self) -> None:
        assert _minor_units_to_amount(None, "USD") == 0.0

    def test_zero(self) -> None:
        assert _minor_units_to_amount("0", "USD") == 0.0
        assert _minor_units_to_amount(0, "JPY") == 0.0


@pytest.mark.unit
class TestSafeFloat:
    def test_converts_string(self) -> None:
        assert _safe_float("3.14") == 3.14

    def test_converts_integer(self) -> None:
        assert _safe_float(42) == 42.0

    def test_none_is_zero(self) -> None:
        assert _safe_float(None) == 0.0

    def test_invalid_string_is_zero(self) -> None:
        assert _safe_float("abc") == 0.0


@pytest.mark.unit
class TestSafeInt:
    def test_converts_string(self) -> None:
        assert _safe_int("100") == 100

    def test_none_is_zero(self) -> None:
        assert _safe_int(None) == 0

    def test_invalid_string_is_zero(self) -> None:
        assert _safe_int("abc") == 0


# ---------------------------------------------------------------------------
# _extract_conversions
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestExtractConversions:
    def test_sums_conversion_actions(self) -> None:
        actions = [
            {"action_type": "purchase", "value": "5"},
            {"action_type": "lead", "value": "3"},
            {"action_type": "link_click", "value": "100"},
        ]
        assert _extract_conversions(actions) == 8.0

    def test_none_is_zero(self) -> None:
        assert _extract_conversions(None) == 0.0

    def test_empty_list_is_zero(self) -> None:
        assert _extract_conversions([]) == 0.0

    def test_component_alias_is_not_double_counted(self) -> None:
        # A purchase reported as BOTH the generic aggregate and its component
        # alias must count ONCE (via the generic type only). The previous
        # implementation summed both, double-counting the same conversion.
        actions = [
            {"action_type": "purchase", "value": "3"},
            {"action_type": "offsite_conversion.fb_pixel_purchase", "value": "3"},
            {"action_type": "complete_registration", "value": "1"},
        ]
        # 3 (purchase) + 1 (complete_registration); the offsite alias is ignored.
        assert _extract_conversions(actions) == 4.0

    def test_ignores_non_conversion_actions(self) -> None:
        actions = [
            {"action_type": "post_engagement", "value": "50"},
            {"action_type": "video_view", "value": "200"},
        ]
        assert _extract_conversions(actions) == 0.0


# ---------------------------------------------------------------------------
# _extract_cost_per_conversion
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestExtractCostPerConversion:
    def test_extracts_cpa(self) -> None:
        cost_per_action = [
            {"action_type": "purchase", "value": "1500.50"},
        ]
        assert _extract_cost_per_conversion(cost_per_action) == 1500.50

    def test_none(self) -> None:
        assert _extract_cost_per_conversion(None) is None

    def test_empty_list(self) -> None:
        assert _extract_cost_per_conversion([]) is None

    def test_no_matching_action(self) -> None:
        cost_per_action = [
            {"action_type": "link_click", "value": "100"},
        ]
        assert _extract_cost_per_conversion(cost_per_action) is None


# ---------------------------------------------------------------------------
# map_campaign
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestMapCampaign:
    def test_basic_mapping(self) -> None:
        raw = {
            "id": "campaign_123",
            "name": "テストキャンペーン",
            "status": "ACTIVE",
            "objective": "CONVERSIONS",
            "daily_budget": "500000",
            "lifetime_budget": "0",
            "budget_remaining": "300000",
            "bid_strategy": "LOWEST_COST_WITH_BID_CAP",
            "special_ad_categories": [],
            "created_time": "2024-01-01T00:00:00",
            "updated_time": "2024-06-01T00:00:00",
            "start_time": "2024-01-01T00:00:00",
            "stop_time": "",
        }

        result = map_campaign(raw, currency="USD")

        assert result["campaign_id"] == "campaign_123"
        assert result["campaign_name"] == "テストキャンペーン"
        assert result["status"] == "ACTIVE"
        assert result["objective"] == "CONVERSIONS"
        assert result["daily_budget"] == 5000.0
        assert result["budget_remaining"] == 3000.0

    def test_empty_dict(self) -> None:
        result = map_campaign({}, currency="USD")

        assert result["campaign_id"] == ""
        assert result["campaign_name"] == ""
        assert result["daily_budget"] == 0.0


# ---------------------------------------------------------------------------
# map_ad_set
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestMapAdSet:
    def test_basic_mapping(self) -> None:
        raw = {
            "id": "adset_456",
            "name": "テスト広告セット",
            "status": "ACTIVE",
            "campaign_id": "campaign_123",
            "daily_budget": "200000",
            "lifetime_budget": "0",
            "billing_event": "IMPRESSIONS",
            "optimization_goal": "REACH",
            "targeting": {"age_min": 25, "age_max": 55},
            "bid_amount": "5000",
            "created_time": "2024-01-01T00:00:00",
            "updated_time": "2024-06-01T00:00:00",
            "start_time": "2024-01-01T00:00:00",
            "end_time": "",
            "destination_type": "ON_AD",
        }

        result = map_ad_set(raw, currency="USD")

        assert result["ad_set_id"] == "adset_456"
        assert result["ad_set_name"] == "テスト広告セット"
        assert result["daily_budget"] == 2000.0
        assert result["bid_amount"] == 50.0
        assert result["targeting"] == {"age_min": 25, "age_max": 55}
        assert result["destination_type"] == "ON_AD"

    def test_empty_dict(self) -> None:
        result = map_ad_set({}, currency="USD")

        assert result["ad_set_id"] == ""
        assert result["daily_budget"] == 0.0
        assert result["destination_type"] == ""


# ---------------------------------------------------------------------------
# map_ad
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestMapAd:
    def test_basic_mapping(self) -> None:
        raw = {
            "id": "ad_789",
            "name": "テスト広告",
            "status": "ACTIVE",
            "adset_id": "adset_456",
            "campaign_id": "campaign_123",
            "creative": {"id": "creative_001", "name": "クリエイティブ1"},
            "created_time": "2024-01-01T00:00:00",
            "updated_time": "2024-06-01T00:00:00",
        }

        result = map_ad(raw)

        assert result["ad_id"] == "ad_789"
        assert result["ad_name"] == "テスト広告"
        assert result["status"] == "ACTIVE"
        assert result["creative_id"] == "creative_001"

    def test_without_creative(self) -> None:
        raw = {
            "id": "ad_999",
            "name": "テスト",
            "status": "PAUSED",
        }

        result = map_ad(raw)

        assert result["creative_id"] == ""
        assert result["creative_name"] == ""

    def test_carries_delivery_status(self) -> None:
        """#468 — delivery status must survive mapping.

        ``status`` alone reports what the ad is *configured* as; a pause made
        at the ad-set/campaign level or a policy rejection only shows up in
        ``effective_status`` / ``issues_info`` / ``ad_review_feedback``.
        """
        raw = {
            "id": "ad_1",
            "name": "A",
            "status": "ACTIVE",
            "effective_status": "ADSET_PAUSED",
            "configured_status": "ACTIVE",
            "issues_info": [{"level": "AD", "error_summary": "Ad set is paused"}],
            "ad_review_feedback": {"global": {"CIRCUMVENTION": "Policy hit"}},
        }

        result = map_ad(raw)

        assert result["effective_status"] == "ADSET_PAUSED"
        assert result["configured_status"] == "ACTIVE"
        assert result["issues_info"] == raw["issues_info"]
        assert result["ad_review_feedback"] == raw["ad_review_feedback"]

    def test_missing_delivery_status_adds_no_keys(self) -> None:
        """A response without the structural status fields keeps the mapped
        shape unchanged — no empty ``issues_info`` that reads as 'checked, no
        issues' when it was in fact never returned."""
        result = map_ad({"id": "ad_1", "name": "A", "status": "ACTIVE"})

        assert result["effective_status"] == ""
        assert result["configured_status"] == ""
        assert "issues_info" not in result
        assert "ad_review_feedback" not in result


# ---------------------------------------------------------------------------
# map_insights
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestMapInsights:
    def test_basic_mapping(self) -> None:
        raw = {
            "campaign_id": "campaign_123",
            "campaign_name": "テスト",
            "adset_id": "",
            "adset_name": "",
            "ad_id": "",
            "ad_name": "",
            "impressions": "10000",
            "clicks": "500",
            "spend": "15000.50",
            "cpc": "30.001",
            "cpm": "1500.05",
            "ctr": "5.0",
            "reach": "8000",
            "frequency": "1.25",
            "actions": [
                {"action_type": "purchase", "value": "3"},
                {"action_type": "lead", "value": "2"},
            ],
            "cost_per_action_type": [
                {"action_type": "purchase", "value": "5000.17"},
            ],
        }

        result = map_insights(raw)

        assert result["impressions"] == 10000
        assert result["clicks"] == 500
        assert result["spend"] == 15000.50
        assert result["conversions"] == 5.0
        assert result["cpa"] == 5000.17

    def test_breakdown_fields(self) -> None:
        raw = {
            "impressions": "100",
            "clicks": "10",
            "spend": "500",
            "cpc": "50",
            "cpm": "5000",
            "ctr": "10",
            "reach": "80",
            "frequency": "1.2",
            "age": "25-34",
            "gender": "male",
        }

        result = map_insights(raw)

        assert result["age"] == "25-34"
        assert result["gender"] == "male"
        assert "country" not in result

    def test_without_actions(self) -> None:
        raw = {
            "impressions": "100",
            "clicks": "10",
            "spend": "500",
            "cpc": "50",
            "cpm": "5000",
            "ctr": "10",
            "reach": "80",
            "frequency": "1.2",
        }

        result = map_insights(raw)

        assert result["conversions"] == 0.0
        assert result["cpa"] is None
