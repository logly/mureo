"""Meta Ads tool definitions — Campaigns and ads.

The ad set tools live in ``_tools_meta_ads_ad_sets.py`` and are spliced in
between the two, so ``TOOLS`` keeps the campaign → ad set → ad order.

Tool descriptions follow ``docs/tdqs-style-guide.md``. Meta hierarchy:
Campaign → Ad Set → Ad. Budgets and targeting live on Ad Sets; creative
assets live on Ads. All budgets are passed in minor currency units
(cents for USD, yen for JPY since JPY has no minor unit — Meta treats 1
yen as 1 unit).
"""

from __future__ import annotations

from mcp.types import Tool

from mureo.mcp._meta_ads_params import (
    _ACCOUNT_ID_PARAM,
    _BID_STRATEGY_PARAM,
    _LIMIT_PARAM,
    _URL_TAGS_DESCRIPTION,
)
from mureo.mcp._tools_meta_ads_ad_sets import TOOLS as _TOOLS_AD_SETS

_TOOLS_CAMPAIGNS: list[Tool] = [
    # === Campaigns ===
    Tool(
        name="meta_ads_campaigns_list",
        description=(
            "Lists campaigns in a Meta Ads account with optional status "
            "filtering. Returns id, name, status (ACTIVE / PAUSED / "
            "DELETED / ARCHIVED), effective_status, objective "
            "(OUTCOME_SALES / OUTCOME_LEADS / etc.), bid_strategy, "
            "daily_budget, and lifetime_budget per campaign. Read-only. "
            "Use this to find a campaign_id before calling campaigns.get "
            "or the pause/enable helpers. For a single campaign's full "
            "detail record use meta_ads_campaigns_get."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "account_id": _ACCOUNT_ID_PARAM,
                "status_filter": {
                    "type": "string",
                    "enum": [
                        "ACTIVE",
                        "PAUSED",
                        "DELETED",
                        "ARCHIVED",
                        "IN_PROCESS",
                        "WITH_ISSUES",
                    ],
                    "description": (
                        "Restrict results to campaigns with this status. "
                        "Omit to return all non-DELETED statuses."
                    ),
                },
                "limit": _LIMIT_PARAM,
            },
            "required": [],
            "additionalProperties": False,
        },
    ),
    Tool(
        name="meta_ads_campaigns_get",
        description=(
            "Fetches the full detail record for a single campaign by ID. "
            "Returns the same fields as campaigns.list plus "
            "special_ad_categories, budget_remaining, start_time, stop_time, "
            "and issues_info (non-empty when status is WITH_ISSUES). "
            "Read-only. Use this when a campaign_id is already known; for "
            "discovery use meta_ads_campaigns_list."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "account_id": _ACCOUNT_ID_PARAM,
                "campaign_id": {
                    "type": "string",
                    "description": (
                        "Campaign ID (numeric string) as returned by "
                        "meta_ads_campaigns_list."
                    ),
                },
            },
            "required": ["campaign_id"],
            "additionalProperties": False,
        },
    ),
    Tool(
        name="meta_ads_campaigns_create",
        description=(
            "Creates a new campaign in the specified Meta Ads account. "
            "Returns the new campaign id. Mutating — not automatically "
            "reversible; record before-state with "
            "mureo_state_action_log_append if you may need to roll back. "
            "Default initial status is PAUSED — explicitly "
            "pass status='ACTIVE' only if the operator has confirmed "
            "immediate spend. A campaign acts as a container; ad sets "
            "(where budgets and targeting live) and ads must be created "
            "separately via meta_ads_ad_sets_create and meta_ads_ads_create."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "account_id": _ACCOUNT_ID_PARAM,
                "name": {
                    "type": "string",
                    "description": (
                        "Campaign name. Visible in Ads Manager; Meta "
                        "allows up to 400 characters."
                    ),
                },
                "objective": {
                    "type": "string",
                    "enum": [
                        "OUTCOME_AWARENESS",
                        "OUTCOME_TRAFFIC",
                        "OUTCOME_ENGAGEMENT",
                        "OUTCOME_LEADS",
                        "OUTCOME_APP_PROMOTION",
                        "OUTCOME_SALES",
                    ],
                    "description": (
                        "Campaign objective using Meta's ODAX taxonomy. "
                        "Older names (CONVERSIONS, LINK_CLICKS) are "
                        "rejected by current API versions — use the "
                        "OUTCOME_* forms."
                    ),
                },
                "status": {
                    "type": "string",
                    "enum": ["ACTIVE", "PAUSED"],
                    "description": (
                        "Initial status. Default PAUSED. Only set ACTIVE "
                        "when the operator has signed off on spend."
                    ),
                },
                "daily_budget": {
                    "type": "integer",
                    "minimum": 1,
                    "description": (
                        "Daily budget in account currency minor units "
                        "(cents for USD, yen for JPY). Mutually exclusive "
                        "with lifetime_budget. Budgets can live on the "
                        "campaign (CBO) or the ad set — not both."
                    ),
                },
                "lifetime_budget": {
                    "type": "integer",
                    "minimum": 1,
                    "description": (
                        "Lifetime budget in account currency minor units. "
                        "Requires a stop_time on at least one ad set. "
                        "Mutually exclusive with daily_budget."
                    ),
                },
                "bid_strategy": _BID_STRATEGY_PARAM,
                "is_adset_budget_sharing_enabled": {
                    "type": "boolean",
                    "description": (
                        "Required by Meta when creating a campaign WITHOUT "
                        "campaign budget optimization (i.e. budgets live on "
                        "the ad sets). Set false for per-ad-set budgets; set "
                        "true to let ad sets share a campaign-level budget."
                    ),
                },
            },
            "required": ["name", "objective"],
            "additionalProperties": False,
        },
    ),
    Tool(
        name="meta_ads_campaigns_update",
        description=(
            "Updates fields on an existing campaign. Partial update — only "
            "the supplied fields are changed. Returns the updated campaign. "
            "Mutating — not automatically reversible; record before-state "
            "with mureo_state_action_log_append if you may need to roll "
            "back. For status-only "
            "transitions prefer meta_ads_campaigns_pause / "
            "meta_ads_campaigns_enable, which are safer and map to a "
            "single explicit operator intent."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "account_id": _ACCOUNT_ID_PARAM,
                "campaign_id": {
                    "type": "string",
                    "description": "Campaign ID to update.",
                },
                "name": {
                    "type": "string",
                    "description": "New campaign name.",
                },
                "status": {
                    "type": "string",
                    "enum": ["ACTIVE", "PAUSED", "DELETED", "ARCHIVED"],
                    "description": (
                        "New campaign status. Prefer the dedicated "
                        "meta_ads_campaigns_pause / enable tools for "
                        "ACTIVE ↔ PAUSED transitions."
                    ),
                },
                "daily_budget": {
                    "type": "integer",
                    "minimum": 1,
                    "description": (
                        "New daily budget in account currency minor units "
                        "(cents for USD, yen for JPY). Only settable when "
                        "the campaign is configured for CBO; ad-set-level "
                        "budgets must be edited via meta_ads_ad_sets_update."
                    ),
                },
                "bid_strategy": _BID_STRATEGY_PARAM,
            },
            "required": ["campaign_id"],
            "additionalProperties": False,
        },
    ),
    # === Campaign pause / enable ===
    Tool(
        name="meta_ads_campaigns_pause",
        description=(
            "Pauses a single campaign by setting its status to PAUSED. "
            "Cascades to active ad sets and ads — nothing underneath the "
            "campaign will serve while it is PAUSED. Lightweight and "
            "reversible via rollback_apply or meta_ads_campaigns_enable. "
            "Returns the campaign id and new status. Use for immediate "
            "stop-spend situations; use meta_ads_campaigns_update with "
            "status='DELETED' to soft-delete instead."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "account_id": _ACCOUNT_ID_PARAM,
                "campaign_id": {
                    "type": "string",
                    "description": "Campaign ID to pause.",
                },
            },
            "required": ["campaign_id"],
            "additionalProperties": False,
        },
    ),
    Tool(
        name="meta_ads_campaigns_enable",
        description=(
            "Resumes a paused campaign by setting its status to ACTIVE. "
            "Ad sets and ads underneath retain their own status — if they "
            "are still PAUSED they do NOT auto-resume; call "
            "meta_ads_ad_sets_enable / meta_ads_ads_enable for those too. "
            "Returns the campaign id and new status. Reversible via "
            "rollback_apply or meta_ads_campaigns_pause."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "account_id": _ACCOUNT_ID_PARAM,
                "campaign_id": {
                    "type": "string",
                    "description": "Campaign ID to activate.",
                },
            },
            "required": ["campaign_id"],
            "additionalProperties": False,
        },
    ),
]

_TOOLS_ADS: list[Tool] = [
    # === Ads ===
    Tool(
        name="meta_ads_ads_list",
        description=(
            "Lists ads in a Meta Ads account, optionally scoped to one ad "
            "set. Returns id, name, ad_set_id, campaign_id, status, "
            "effective_status and configured_status per ad, plus issues_info "
            "and ad_review_feedback (populated only when Meta reports a "
            "delivery or policy problem — absent means nothing was reported, "
            "not that the ad was checked and cleared). ``status`` is only "
            "what the ad is configured as; ``effective_status`` is whether it "
            "is actually delivering, so it is what reveals a pause applied in "
            "the platform UI outside mureo, or one inherited from the ad set "
            "/ campaign. Read-only. Use this to find an ad_id before calling "
            "ads.update / pause / enable, or to audit which creatives are "
            "in flight. For the creative itself (image URL, copy), follow "
            "up with meta_ads_creatives_list."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "account_id": _ACCOUNT_ID_PARAM,
                "ad_set_id": {
                    "type": "string",
                    "description": (
                        "Restrict to ads under this ad set. Omit to list "
                        "across the whole account."
                    ),
                },
                "limit": _LIMIT_PARAM,
            },
            "required": [],
            "additionalProperties": False,
        },
    ),
    Tool(
        name="meta_ads_ads_create",
        description=(
            "Creates a new ad inside an existing ad set, binding it to a "
            "pre-existing creative. Returns the new ad id. Mutating — not "
            "automatically reversible; record before-state with "
            "mureo_state_action_log_append if you may need to roll back. "
            "Default initial status is "
            "PAUSED. The creative must already exist — use "
            "meta_ads_creatives_create (or sibling constructors like "
            "meta_ads_creatives_create_carousel) to produce a creative_id "
            "before calling this tool."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "account_id": _ACCOUNT_ID_PARAM,
                "ad_set_id": {
                    "type": "string",
                    "description": ("Parent ad set ID. Must exist and not be DELETED."),
                },
                "name": {
                    "type": "string",
                    "description": "Ad name visible in Ads Manager.",
                },
                "creative_id": {
                    "type": "string",
                    "description": (
                        "Existing AdCreative ID to bind to this ad. "
                        "Obtain from meta_ads_creatives_list / create."
                    ),
                },
                "status": {
                    "type": "string",
                    "enum": ["ACTIVE", "PAUSED"],
                    "description": (
                        "Initial status. Default PAUSED; only ACTIVE "
                        "after operator sign-off."
                    ),
                },
            },
            "required": ["ad_set_id", "name", "creative_id"],
            "additionalProperties": False,
        },
    ),
    Tool(
        name="meta_ads_ads_update",
        description=(
            "Updates fields on an existing ad. Partial update. Returns "
            "Meta's success flag. Mutating — not automatically reversible; record "
            "before-state with mureo_state_action_log_append if you may "
            "need to roll back. The ad's creative content cannot be "
            "swapped via this call — creative changes require creating a "
            "replacement ad with a new creative_id and pausing the old one. "
            "The exception is url_tags: an existing creative's URL "
            "parameters cannot be edited in place, so url_tags attaches a "
            "copy of the ad's creative and the ad ends up on a new creative "
            "id. The copy carries the post (image, text and call to "
            "action), the Instagram account, and the creative-enhancement "
            "and multi-advertiser settings; other creative-level settings "
            "(for example ad labels) are not carried. The result then also "
            "reports url_tags, "
            "previous_url_tags, creative_id and previous_creative_id; pass "
            "previous_url_tags back to reverse. Refused for creatives that "
            "cannot be copied this way (no reusable Page post, asset-feed "
            "creatives, catalog creatives) — create a new creative with "
            "url_tags and a replacement ad instead. For status-only "
            "transitions use meta_ads_ads_pause / meta_ads_ads_enable."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "account_id": _ACCOUNT_ID_PARAM,
                "ad_id": {
                    "type": "string",
                    "description": "Ad ID to update.",
                },
                "name": {
                    "type": "string",
                    "description": "New ad name.",
                },
                "status": {
                    "type": "string",
                    "enum": ["ACTIVE", "PAUSED", "DELETED", "ARCHIVED"],
                    "description": (
                        "New ad status. Prefer meta_ads_ads_pause / "
                        "meta_ads_ads_enable for ACTIVE ↔ PAUSED."
                    ),
                },
                "url_tags": {
                    "type": "string",
                    "description": (
                        "New URL parameters for the ad; an empty string "
                        "removes them. " + _URL_TAGS_DESCRIPTION
                    ),
                },
            },
            "required": ["ad_id"],
            "additionalProperties": False,
        },
    ),
    # === Ad get / pause / enable ===
    Tool(
        name="meta_ads_ads_get",
        description=(
            "Fetches the full detail record for a single ad, including "
            "creative_id and ad_review_feedback (populated when the ad is "
            "in WITH_ISSUES). Returns id, name, ad_set_id, campaign_id, "
            "status, effective_status, creative_id, configured_status, "
            "issues_info, and ad_review_feedback. Read-only. Call this "
            "when an ad shows up as WITH_ISSUES in ads.list — "
            "ad_review_feedback explains the policy rejection."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "account_id": _ACCOUNT_ID_PARAM,
                "ad_id": {
                    "type": "string",
                    "description": "Ad ID to inspect.",
                },
            },
            "required": ["ad_id"],
            "additionalProperties": False,
        },
    ),
    Tool(
        name="meta_ads_ads_pause",
        description=(
            "Pauses a single ad by setting its status to PAUSED. "
            "Lightweight; the ad stops serving immediately. Reversible "
            "via rollback_apply or meta_ads_ads_enable. Returns the ad_id "
            "and new status. Does not affect the parent ad set or sibling "
            "ads. Use for creative-level pause; use "
            "meta_ads_ad_sets_pause to stop a whole ad set."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "account_id": _ACCOUNT_ID_PARAM,
                "ad_id": {
                    "type": "string",
                    "description": "Ad ID to pause.",
                },
            },
            "required": ["ad_id"],
            "additionalProperties": False,
        },
    ),
    Tool(
        name="meta_ads_ads_enable",
        description=(
            "Resumes a paused ad by setting its status to ACTIVE. The "
            "parent ad set and campaign must also be ACTIVE for the ad "
            "to actually serve. Returns the ad_id and new status. "
            "Reversible via rollback_apply or meta_ads_ads_pause."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "account_id": _ACCOUNT_ID_PARAM,
                "ad_id": {
                    "type": "string",
                    "description": "Ad ID to activate.",
                },
            },
            "required": ["ad_id"],
            "additionalProperties": False,
        },
    ),
]

# Campaign → ad set → ad order, as the aggregated tool list presents them.
TOOLS: list[Tool] = _TOOLS_CAMPAIGNS + _TOOLS_AD_SETS + _TOOLS_ADS
