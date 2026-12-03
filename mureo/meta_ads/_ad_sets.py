from __future__ import annotations

import json
import logging
from typing import Any

logger = logging.getLogger(__name__)

# Dict-valued ad set fields that Meta requires form-encoded as JSON (it
# rejects a bare Python-repr dict).
_JSON_DICT_KWARGS: frozenset[str] = frozenset(
    {"targeting", "bid_constraints", "promoted_object"}
)

# Targeting sent on create when the caller supplies none (all of Japan).
_DEFAULT_TARGETING: dict[str, Any] = {"geo_locations": {"countries": ["JP"]}}


def _encode_ad_set_fields(fields: dict[str, Any]) -> dict[str, Any]:
    """Build the form body for an ad set write from ``fields``.

    ``None`` values are dropped (the field is left unset), and dict values of
    the keys in ``_JSON_DICT_KWARGS`` are ``json.dumps``-encoded. Returns a new
    dict; ``fields`` is not modified.
    """
    return {
        key: (
            json.dumps(value)
            if key in _JSON_DICT_KWARGS and isinstance(value, dict)
            else value
        )
        for key, value in fields.items()
        if value is not None
    }


class AdSetsMixin:
    """Meta Ads ad set operations mixin

    Used via multiple inheritance with MetaAdsApiClient.
    """

    _ad_account_id: str

    async def _get(  # type: ignore[empty-body]
        self, path: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]: ...

    async def _post(  # type: ignore[empty-body]
        self, path: str, data: dict[str, Any] | None = None
    ) -> dict[str, Any]: ...

    # Common field definitions
    # ``effective_status`` / ``issues_info``: an ad set paused (or stopped by
    # its campaign / schedule / budget) is the level at which an ACTIVE ad
    # silently stops delivering, so the status the tool descriptions already
    # advertised has to be requested here too (#468).
    _AD_SET_FIELDS = (
        "id,name,status,effective_status,campaign_id,daily_budget,"
        "lifetime_budget,billing_event,optimization_goal,targeting,start_time,"
        "end_time,created_time,updated_time,bid_amount,bid_strategy,"
        "issues_info,promoted_object,destination_type"
    )

    async def list_ad_sets(
        self,
        campaign_id: str | None = None,
        *,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """List ad sets.

        Args:
            campaign_id: Campaign ID (when specified, only ad sets under this campaign)
            limit: Maximum number of results

        Returns:
            List of ad set information
        """
        params: dict[str, Any] = {
            "fields": self._AD_SET_FIELDS,
            "limit": limit,
        }

        if campaign_id:
            path = f"/{campaign_id}/adsets"
        else:
            account_id = self._ad_account_id
            path = f"/{account_id}/adsets"

        result = await self._get(path, params)
        return result.get("data", [])  # type: ignore[no-any-return]

    async def get_ad_set(self, ad_set_id: str) -> dict[str, Any]:
        """Get ad set details.

        Args:
            ad_set_id: Ad set ID

        Returns:
            Ad set detail information
        """
        params: dict[str, Any] = {"fields": self._AD_SET_FIELDS}
        return await self._get(f"/{ad_set_id}", params)

    async def create_ad_set(
        self,
        campaign_id: str,
        name: str,
        daily_budget: int = 0,
        billing_event: str = "IMPRESSIONS",
        optimization_goal: str = "REACH",
        targeting: dict[str, Any] | None = None,
        status: str = "PAUSED",
        use_dynamic_creative: bool = False,
        bid_amount: int | None = None,
        bid_strategy: str | None = None,
        bid_constraints: dict[str, Any] | None = None,
        promoted_object: dict[str, Any] | None = None,
        destination_type: str | None = None,
        start_time: int | str | None = None,
        end_time: int | str | None = None,
    ) -> dict[str, Any]:
        """Create an ad set

        Args:
            campaign_id: Parent campaign ID
            name: Ad set name
            daily_budget: Daily budget in the currency's minor units
                (cents for USD, whole yen for JPY). Set to 0 for CBO campaigns.
            billing_event: Billing event (IMPRESSIONS, LINK_CLICKS, etc.)
            optimization_goal: Optimization goal (REACH, LINK_CLICKS, CONVERSIONS, etc.)
            targeting: Targeting settings, sent to Meta as-is. Since
                Marketing API v26.0 an ad set under a special-ad-category
                campaign (HOUSING, EMPLOYMENT, CREDIT,
                FINANCIAL_PRODUCTS_SERVICES) with relaxable targeting must set
                ``targeting_automation.advantage_audience`` to 1 or 0 in here.
            status: Initial status (default: PAUSED)
            use_dynamic_creative: Enable dynamic creative
            bid_amount: Bid amount in the currency's minor units (required
                for some optimization goals)
            bid_strategy: LOWEST_COST_WITHOUT_CAP, LOWEST_COST_WITH_BID_CAP,
                COST_CAP or LOWEST_COST_WITH_MIN_ROAS.
            bid_constraints: e.g. ``{"roas_average_floor": 12000}`` for
                LOWEST_COST_WITH_MIN_ROAS. json.dumps-encoded.
            promoted_object: Conversion target, e.g. ``{"pixel_id": "123",
                "custom_event_type": "LEAD"}``, or ``{"page_id": "<page id>"}``
                for an Instant Form. json.dumps-encoded.
            destination_type: Where the ads send people (WEBSITE, ON_AD, ...).
                Meta stores UNDEFINED when omitted; an Instant Form needs ON_AD.
            start_time: Schedule start (ISO 8601 string or UNIX timestamp);
                Meta starts at creation time when omitted.
            end_time: Schedule end, same formats; 0 means no end date.

        Returns:
            Created ad set information.
        """
        data = _encode_ad_set_fields(
            {
                "campaign_id": campaign_id,
                "name": name,
                "billing_event": billing_event,
                "optimization_goal": optimization_goal,
                "status": status,
                # CBO campaigns manage budget at the campaign level
                "daily_budget": daily_budget if daily_budget > 0 else None,
                "bid_amount": bid_amount,
                "bid_strategy": bid_strategy,
                "bid_constraints": bid_constraints,
                "promoted_object": promoted_object,
                "destination_type": destination_type,
                "start_time": start_time,
                "end_time": end_time,
                "targeting": _DEFAULT_TARGETING if targeting is None else targeting,
                "use_dynamic_creative": True if use_dynamic_creative else None,
            }
        )
        return await self._post(f"/{self._ad_account_id}/adsets", data)

    async def update_ad_set(
        self,
        ad_set_id: str,
        *,
        replace_targeting: bool = False,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Update an ad set.

        Meta replaces the **entire** targeting spec on write, so a partial
        ``targeting`` dict would silently clear every key not supplied
        (geo_locations, custom_audiences, interests, ...). To prevent that
        data loss this method performs a read-modify-write by default: it
        fetches the current spec and shallow-merges the supplied top-level
        keys over it. Pass ``replace_targeting=True`` to skip the merge and
        replace the whole spec deliberately (e.g. to clear a facet).

        Args:
            ad_set_id: Ad set ID
            replace_targeting: When True, ``targeting`` replaces the whole
                spec instead of being merged onto the current one.
            **kwargs: Fields to update (name, status, daily_budget,
                      lifetime_budget, start_time, end_time, targeting,
                      optimization_goal, etc.)

        Returns:
            Update result.
        """
        fields = kwargs
        targeting = kwargs.get("targeting")
        if isinstance(targeting, dict) and not replace_targeting:
            merged = await self._merge_targeting(ad_set_id, targeting)
            fields = {**kwargs, "targeting": merged}
        return await self._post(f"/{ad_set_id}", _encode_ad_set_fields(fields))

    async def _merge_targeting(
        self, ad_set_id: str, delta: dict[str, Any]
    ) -> dict[str, Any]:
        """Shallow-merge a targeting ``delta`` onto the ad set's current spec.

        Read-modify-write guard against Meta's whole-spec replacement: the
        current spec's top-level keys are preserved unless overridden by a
        key present in ``delta``. Merging is top-level only — a supplied key
        replaces that key wholesale (nested lists like ``flexible_spec`` are
        not deep-merged, which would be ambiguous).
        """
        current = await self.get_ad_set(ad_set_id)
        existing = current.get("targeting")
        if not isinstance(existing, dict):
            existing = {}
        return {**existing, **delta}

    async def pause_ad_set(self, ad_set_id: str) -> dict[str, Any]:
        """Pause an ad set

        Args:
            ad_set_id: Ad set ID

        Returns:
            Update result.
        """
        return await self.update_ad_set(ad_set_id, status="PAUSED")

    async def enable_ad_set(self, ad_set_id: str) -> dict[str, Any]:
        """Enable an ad set

        Args:
            ad_set_id: Ad set ID

        Returns:
            Update result.
        """
        return await self.update_ad_set(ad_set_id, status="ACTIVE")
