"""Google Ads tool definitions — ad groups.

Reads (list, get) and writes (create, update) for ad groups. They share the
customer_id fragment with the campaign tools, so it is imported from there
rather than defined again.

Tool descriptions follow ``docs/tdqs-style-guide.md``.
"""

from __future__ import annotations

from mcp.types import Tool

from mureo.mcp._tools_google_ads_campaigns import _CUSTOMER_ID_PARAM

TOOLS: list[Tool] = [
    Tool(
        name="google_ads_ad_groups_list",
        description=(
            "Lists ad groups in a Google Ads account, optionally scoped to "
            "a single parent campaign and/or filtered by status. Returns id, "
            "name, status, campaign_id, campaign_name, campaign_status and "
            "cpc_bid_micros per ad group. "
            "Read-only. Use this to locate an ad_group_id before calling "
            "ad_groups.create / update or ads.create; if you already have "
            "the id, fetch it directly with google_ads_ad_groups_get."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "customer_id": _CUSTOMER_ID_PARAM,
                "campaign_id": {
                    "type": "string",
                    "description": (
                        "Restrict results to ad groups under this campaign. "
                        "Omit to list across the whole account."
                    ),
                },
                "status_filter": {
                    "type": "string",
                    "enum": ["ENABLED", "PAUSED", "REMOVED"],
                    "description": (
                        "Restrict to ad groups with this status. Omit for "
                        "all statuses."
                    ),
                },
            },
            "required": [],
            "additionalProperties": False,
        },
    ),
    Tool(
        name="google_ads_ad_groups_get",
        description=(
            "Fetches a single ad group by ID. Returns the same row "
            "google_ads_ad_groups_list returns for it: id, name, status, "
            "campaign_id, campaign_name, campaign_status and cpc_bid_micros; "
            "null when no ad group has that ID. Read-only. Use this when you "
            "already have an ad_group_id; for discovery use "
            "google_ads_ad_groups_list."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "customer_id": _CUSTOMER_ID_PARAM,
                "ad_group_id": {
                    "type": "string",
                    "description": (
                        "Ad group ID as returned by ad_groups.list "
                        "(numeric string, e.g. '161234567890')."
                    ),
                },
            },
            "required": ["ad_group_id"],
            "additionalProperties": False,
        },
    ),
    Tool(
        name="google_ads_ad_groups_create",
        description=(
            "Creates a new ad group inside an existing campaign. Returns "
            "the new ad_group's resource_name and id. Mutating — not "
            "automatically reversible; record before-state with "
            "mureo_state_action_log_append if you may need to roll back. "
            "The parent campaign must be ENABLED or PAUSED; "
            "creating under a REMOVED campaign fails. After creation, add "
            "ads with google_ads_ads_create and keywords with "
            "google_ads_keywords_add."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "customer_id": _CUSTOMER_ID_PARAM,
                "campaign_id": {
                    "type": "string",
                    "description": (
                        "Parent campaign ID. Must exist and not be REMOVED."
                    ),
                },
                "name": {
                    "type": "string",
                    "description": (
                        "Ad group name (max 255 chars). Must be unique "
                        "within the parent campaign."
                    ),
                },
                "cpc_bid_micros": {
                    "type": "integer",
                    "minimum": 10000,
                    "description": (
                        "Default CPC bid in micros (1 JPY = 1_000_000 "
                        "micros; 1 USD = 1_000_000 micros). Minimum 10_000 "
                        "(= ¥0.01 / $0.01). Omit to inherit the campaign's "
                        "default."
                    ),
                },
            },
            "required": ["campaign_id", "name"],
            "additionalProperties": False,
        },
    ),
    Tool(
        name="google_ads_ad_groups_update",
        description=(
            "Updates one or more settings on an existing ad group. Partial "
            "update — only provided fields are changed. Returns the updated "
            "ad group. Mutating — not automatically reversible; record "
            "before-state with mureo_state_action_log_append if you may "
            "need to roll back. Does not "
            "cascade to ads or keywords under this ad group; use "
            "google_ads_ads_update / update_status and "
            "google_ads.keywords.* for those."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "customer_id": _CUSTOMER_ID_PARAM,
                "ad_group_id": {
                    "type": "string",
                    "description": "Ad group ID to update.",
                },
                "name": {
                    "type": "string",
                    "description": "New ad group name (max 255 chars).",
                },
                "status": {
                    "type": "string",
                    "enum": ["ENABLED", "PAUSED", "REMOVED"],
                    "description": (
                        "New status. For status-only changes this tool is "
                        "equivalent to setting the status field alone — "
                        "there is no separate ad_groups.update_status call."
                    ),
                },
                "cpc_bid_micros": {
                    "type": "integer",
                    "minimum": 10000,
                    "description": (
                        "New default CPC bid in micros (1_000_000 micros = "
                        "1 unit of account currency)."
                    ),
                },
            },
            "required": ["ad_group_id"],
            "additionalProperties": False,
        },
    ),
]
