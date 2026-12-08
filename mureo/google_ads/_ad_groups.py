"""Ad group read operations mixin.

Provides list_ad_groups and get_ad_group. Both read the same GAQL field list
and map rows through the same mapper, so a single ad group fetched by id is
exactly the row the listing returns for it (#1074). The ad group writes stay
on the client class.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mureo.google_ads.mappers import map_ad_group

if TYPE_CHECKING:
    from google.ads.googleads.client import GoogleAdsClient

#: Field list shared by the listing and the single read.
_AD_GROUP_SELECT = """
            SELECT
                ad_group.id, ad_group.name, ad_group.status,
                ad_group.campaign, ad_group.cpc_bid_micros,
                campaign.id, campaign.name, campaign.status
            FROM ad_group
        """


class _AdGroupsMixin:
    """Ad group listing and single-ad-group reads."""

    _customer_id: str
    _client: GoogleAdsClient

    @staticmethod
    def _validate_id(value: str, field_name: str) -> str: ...  # type: ignore[empty-body]
    @staticmethod
    def _validate_status(status: str) -> str: ...  # type: ignore[empty-body]
    async def _search(self, query: str) -> Any: ...

    async def list_ad_groups(
        self,
        campaign_id: str | None = None,
        status_filter: str | None = None,
    ) -> list[dict[str, Any]]:
        """List ad groups."""
        query = _AD_GROUP_SELECT
        conditions: list[str] = []
        if campaign_id:
            self._validate_id(campaign_id, "campaign_id")
            conditions.append(
                f"ad_group.campaign = 'customers/{self._customer_id}/campaigns/{campaign_id}'"
            )
        if status_filter:
            validated = self._validate_status(status_filter)
            conditions.append(f"ad_group.status = '{validated}'")
        if conditions:
            query += "\n            WHERE " + " AND ".join(conditions)
        query += "\n            ORDER BY ad_group.id"
        response = await self._search(query)
        return [map_ad_group(row.ad_group, row.campaign) for row in response]

    async def get_ad_group(self, ad_group_id: str) -> dict[str, Any] | None:
        """One ad group by id, as the row list_ad_groups returns; None if absent."""
        self._validate_id(ad_group_id, "ad_group_id")
        query = _AD_GROUP_SELECT + f"\n            WHERE ad_group.id = {ad_group_id}"
        response = await self._search(query)
        for row in response:
            return map_ad_group(row.ad_group, row.campaign)
        return None
