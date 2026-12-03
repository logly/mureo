"""Meta Ads tool definitions — Ad sets.

Tool descriptions follow ``docs/tdqs-style-guide.md``. Ad sets sit between
campaigns and ads; budgets, schedule, targeting, bidding and the ads'
destination live here. All budgets are passed in minor currency units
(cents for USD, yen for JPY since JPY has no minor unit — Meta treats 1
yen as 1 unit).
"""

from __future__ import annotations

from mcp.types import Tool

from mureo.mcp._meta_ads_params import (
    _ACCOUNT_ID_PARAM,
    _BID_STRATEGY_PARAM,
    _LIMIT_PARAM,
)

# Ad-set bid constraints. roas_average_floor is the minimum-ROAS floor
# scaled x10000 (e.g. 1.2x ROAS -> 12000), used with
# LOWEST_COST_WITH_MIN_ROAS.
_BID_CONSTRAINTS_PARAM = {
    "type": "object",
    "properties": {
        "roas_average_floor": {
            "type": "integer",
            "minimum": 1,
            "description": (
                "Minimum average ROAS floor, scaled x10000 (e.g. a 1.2x "
                "ROAS target is 12000). Required when bid_strategy is "
                "LOWEST_COST_WITH_MIN_ROAS."
            ),
        },
    },
    "description": (
        "Bid constraints object. Currently carries roas_average_floor "
        "for the LOWEST_COST_WITH_MIN_ROAS strategy."
    ),
}

# Ad-set promoted_object: the conversion target for conversion
# optimization. All members are standard Graph promoted_object fields.
_PROMOTED_OBJECT_PARAM = {
    "type": "object",
    "properties": {
        "pixel_id": {
            "type": "string",
            "description": "Meta Pixel ID to optimize conversions toward.",
        },
        "custom_event_type": {
            "type": "string",
            "description": (
                "Standard conversion event to optimize for. Common values: "
                "LEAD, PURCHASE, COMPLETE_REGISTRATION, ADD_TO_CART, "
                "INITIATED_CHECKOUT, CONTENT_VIEW. Graph accepts many "
                "values — passed through unchanged."
            ),
        },
        "page_id": {
            "type": "string",
            "description": "Facebook Page ID (for page-based optimization goals).",
        },
        "application_id": {
            "type": "string",
            "description": "App ID (for app-install / app-event optimization).",
        },
        "object_store_url": {
            "type": "string",
            "description": "App store URL (paired with application_id).",
        },
        "custom_conversion_id": {
            "type": "string",
            "description": "Custom Conversion ID to optimize toward.",
        },
    },
    "description": (
        "Conversion target for conversion optimization, e.g. "
        '{"pixel_id": "123", "custom_event_type": "LEAD"}. Required for '
        "conversion optimization (e.g. OUTCOME_LEADS + optimization_goal "
        "OFFSITE_CONVERSIONS optimizing to a pixel event). For an Instant "
        "Form ad set (destination_type ON_AD) name the Facebook Page: "
        '{"page_id": "<page id>"}.'
    ),
}

# Where the ad set's ads send people. A free string like optimization_goal:
# Meta's value list is long and changes between API versions, and Meta
# rejects a value that does not fit the campaign objective itself.
_DESTINATION_TYPE_VALUES = (
    "Common values: WEBSITE, APP, MESSENGER, WHATSAPP, INSTAGRAM_DIRECT, "
    "PHONE_CALL, ON_AD. ON_AD is an Instant Form (lead form) on the ad, "
    "used with campaign objective OUTCOME_LEADS, optimization_goal "
    'LEAD_GENERATION or QUALITY_LEAD and promoted_object {"page_id": ...}.'
)

# Schedule-time formats Meta accepts for start_time / end_time.
_SCHEDULE_TIME_FORMATS = (
    "ISO 8601 datetime string (e.g. '2026-08-01T00:00:00+0900') or a UTC "
    "UNIX timestamp integer."
)

TOOLS: list[Tool] = [
    # === Ad sets ===
    Tool(
        name="meta_ads_ad_sets_list",
        description=(
            "Lists ad sets in a Meta Ads account, optionally scoped to a "
            "single parent campaign. Returns, per ad set, the fields "
            "meta_ads_ad_sets_get returns, including id, name, campaign_id, "
            "status, effective_status, daily_budget, lifetime_budget, "
            "optimization_goal, billing_event, destination_type, targeting, "
            "start_time, end_time, and issues_info. Read-only. Ad sets are "
            "where budgets and targeting live — use this to audit delivery "
            "settings or to find an ad_set_id before creating ads."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "account_id": _ACCOUNT_ID_PARAM,
                "campaign_id": {
                    "type": "string",
                    "description": (
                        "Restrict results to ad sets under this campaign. "
                        "Omit to list across the whole account."
                    ),
                },
                "limit": _LIMIT_PARAM,
            },
            "required": [],
            "additionalProperties": False,
        },
    ),
    Tool(
        name="meta_ads_ad_sets_create",
        description=(
            "Creates a new ad set inside an existing campaign. Returns the "
            "new ad_set id. Mutating — not automatically reversible; record "
            "before-state with mureo_state_action_log_append if you may "
            "need to roll back. Targeting is passed as a "
            "Meta targeting spec object; at minimum supply "
            "geo_locations and age bounds. Default initial status is "
            "PAUSED — only ACTIVE when the operator has confirmed spend. "
            "Since Marketing API v26.0, an ad set under a special-ad-"
            "category campaign (HOUSING, EMPLOYMENT, CREDIT, "
            "FINANCIAL_PRODUCTS_SERVICES) whose targeting is relaxable is "
            "rejected unless targeting.targeting_automation."
            "advantage_audience is set to 1 or 0 — targeting is passed "
            "through as-is, so put it inside targeting. "
            "An Instant Form ad needs an ad set with destination_type "
            "ON_AD; when omitted Meta stores UNDEFINED. "
            "After creation, attach ads with meta_ads_ads_create."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "account_id": _ACCOUNT_ID_PARAM,
                "campaign_id": {
                    "type": "string",
                    "description": (
                        "Parent campaign ID. Must exist and not be " "DELETED."
                    ),
                },
                "name": {
                    "type": "string",
                    "description": "Ad set name, up to 400 characters.",
                },
                "daily_budget": {
                    "type": "integer",
                    "minimum": 1,
                    "description": (
                        "Daily budget in account currency minor units "
                        "(cents for USD, yen for JPY). Required unless "
                        "the parent campaign uses CBO; mutually exclusive "
                        "with lifetime-budget settings on the same ad set."
                    ),
                },
                "billing_event": {
                    "type": "string",
                    "enum": [
                        "IMPRESSIONS",
                        "LINK_CLICKS",
                        "PAGE_LIKES",
                        "POST_ENGAGEMENT",
                        "VIDEO_VIEWS",
                        "THRUPLAY",
                    ],
                    "description": (
                        "What Meta charges for. Default IMPRESSIONS. The "
                        "valid options depend on the optimization_goal — "
                        "incompatible pairings are rejected by Meta."
                    ),
                },
                "optimization_goal": {
                    "type": "string",
                    "description": (
                        "What Meta optimises delivery for (e.g. REACH, "
                        "LINK_CLICKS, OFFSITE_CONVERSIONS, LANDING_PAGE_VIEWS, "
                        "THRUPLAY). Default REACH. Must be compatible with "
                        "the parent campaign's objective."
                    ),
                },
                "targeting": {
                    "type": "object",
                    "description": (
                        "Meta targeting spec. Typical keys: "
                        "geo_locations (e.g. {'countries': ['JP']}), "
                        "age_min, age_max, genders, interests, custom_audiences. "
                        "See Meta Marketing API targeting docs for the "
                        "full schema."
                    ),
                },
                "status": {
                    "type": "string",
                    "enum": ["ACTIVE", "PAUSED"],
                    "description": (
                        "Initial status. Default PAUSED. Only ACTIVE "
                        "after operator sign-off."
                    ),
                },
                "bid_amount": {
                    "type": "integer",
                    "minimum": 1,
                    "description": (
                        "Bid cap in account currency minor units. Required "
                        "when bid_strategy is LOWEST_COST_WITH_BID_CAP or "
                        "COST_CAP. Omit for LOWEST_COST_WITHOUT_CAP "
                        "(automatic bidding)."
                    ),
                },
                "bid_strategy": _BID_STRATEGY_PARAM,
                "bid_constraints": _BID_CONSTRAINTS_PARAM,
                "promoted_object": _PROMOTED_OBJECT_PARAM,
                "destination_type": {
                    "type": "string",
                    "description": (
                        "Where the ad set's ads send people. "
                        + _DESTINATION_TYPE_VALUES
                        + " When omitted Meta stores UNDEFINED, and an ad set "
                        "that is not ON_AD cannot carry an Instant Form ad — "
                        "set it here or change it with "
                        "meta_ads_ad_sets_update. Meta rejects values that do "
                        "not fit the campaign objective."
                    ),
                },
                "start_time": {
                    "type": ["string", "integer"],
                    "description": (
                        "Schedule start. "
                        + _SCHEDULE_TIME_FORMATS
                        + " Defaults to the creation time when omitted. Meta "
                        "refuses to change it once that time has passed, so "
                        "set a later start here."
                    ),
                },
                "end_time": {
                    "type": ["string", "integer"],
                    "description": (
                        "Schedule end. "
                        + _SCHEDULE_TIME_FORMATS
                        + " 0 or omitted means the ad set runs continuously."
                    ),
                },
            },
            "required": ["campaign_id", "name"],
            "additionalProperties": False,
        },
    ),
    Tool(
        name="meta_ads_ad_sets_update",
        description=(
            "Updates one or more settings on an existing ad set. Partial "
            "update — only provided fields are changed. Returns the updated "
            "ad set. Mutating; not automatically reversible — record "
            "before-state if you need to roll back. For status-only "
            "transitions prefer meta_ads_ad_sets_pause / "
            "meta_ads_ad_sets_enable. Changing `targeting` is a safe "
            "read-modify-write by default: the supplied top-level keys are "
            "merged onto the current spec, so keys you omit are preserved. "
            "Set `replace_targeting` to true to replace the whole spec "
            "instead (e.g. to clear a facet)."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "account_id": _ACCOUNT_ID_PARAM,
                "ad_set_id": {
                    "type": "string",
                    "description": "Ad set ID to update.",
                },
                "name": {
                    "type": "string",
                    "description": "New ad set name.",
                },
                "status": {
                    "type": "string",
                    "enum": ["ACTIVE", "PAUSED", "DELETED", "ARCHIVED"],
                    "description": (
                        "New ad set status. Prefer the dedicated "
                        "pause/enable tools for simple ACTIVE ↔ PAUSED."
                    ),
                },
                "daily_budget": {
                    "type": "integer",
                    "minimum": 1,
                    "description": (
                        "New daily budget in account currency minor units. "
                        "Only valid when the campaign is not using CBO. "
                        "Mutually exclusive with lifetime_budget."
                    ),
                },
                "lifetime_budget": {
                    "type": "integer",
                    "minimum": 1,
                    "description": (
                        "New lifetime budget in account currency minor units "
                        "(cents for USD, yen for JPY). Mutually exclusive "
                        "with daily_budget. Requires the ad set to have an "
                        "end_time — supply one in the same call if it is "
                        "not already set."
                    ),
                },
                "start_time": {
                    "type": ["string", "integer"],
                    "description": (
                        "New schedule start. "
                        + _SCHEDULE_TIME_FORMATS
                        + " Meta refuses the change once the current start "
                        "time has passed (also for a paused ad set) — it can "
                        "only move a start that is still in the future."
                    ),
                },
                "end_time": {
                    "type": ["string", "integer"],
                    "description": (
                        "New schedule end. Accepts an ISO 8601 datetime "
                        "string (e.g. '2026-08-01T00:00:00+0900') or a UTC "
                        "UNIX timestamp integer. Pass 0 to clear the end "
                        "date so the ad set runs continuously (Meta API "
                        "convention; only valid with a daily budget — a "
                        "lifetime budget requires an end date)."
                    ),
                },
                "targeting": {
                    "type": "object",
                    "description": (
                        "Targeting spec changes. Merged onto the current "
                        "spec by default (top-level keys you omit are kept). "
                        "Supply only the facets you want to change, e.g. "
                        '{"age_min": 25}. Set replace_targeting=true to '
                        "replace the whole spec instead."
                    ),
                },
                "replace_targeting": {
                    "type": "boolean",
                    "description": (
                        "When true, `targeting` replaces the entire spec "
                        "instead of merging onto the current one. Use only "
                        "to deliberately clear targeting facets. Default "
                        "false (safe merge)."
                    ),
                },
                "bid_strategy": _BID_STRATEGY_PARAM,
                "bid_amount": {
                    "type": "integer",
                    "minimum": 1,
                    "description": (
                        "Bid cap in account currency minor units. Set when "
                        "switching to a capped strategy "
                        "(LOWEST_COST_WITH_BID_CAP or COST_CAP)."
                    ),
                },
                "bid_constraints": _BID_CONSTRAINTS_PARAM,
                "promoted_object": _PROMOTED_OBJECT_PARAM,
                "destination_type": {
                    "type": "string",
                    "description": (
                        "Changes where the ad set's ads send people (same "
                        "values as meta_ads_ad_sets_create, e.g. ON_AD so the "
                        "ad set can carry an Instant Form ad). Meta decides "
                        "whether a change is still accepted."
                    ),
                },
            },
            "required": ["ad_set_id"],
            "additionalProperties": False,
        },
    ),
    # === Ad set get / pause / enable ===
    Tool(
        name="meta_ads_ad_sets_get",
        description=(
            "Fetches the full detail record for a single ad set, including "
            "the complete targeting spec and budget/bidding configuration. "
            "Returns id, name, campaign_id, status, effective_status, "
            "daily_budget, lifetime_budget, optimization_goal, billing_event, "
            "destination_type, targeting (full spec), start_time, end_time, "
            "and issues_info "
            "(non-empty when the ad set is not delivering). Read-only. An "
            "edit made in Ads Manager appears here only after it is "
            "published there; an unpublished draft is not returned. Call "
            "this before meta_ads_ad_sets_update when you plan to modify "
            "targeting, so you can merge instead of overwrite."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "account_id": _ACCOUNT_ID_PARAM,
                "ad_set_id": {
                    "type": "string",
                    "description": "Ad set ID to inspect.",
                },
            },
            "required": ["ad_set_id"],
            "additionalProperties": False,
        },
    ),
    Tool(
        name="meta_ads_ad_sets_pause",
        description=(
            "Pauses a single ad set by setting its status to PAUSED. "
            "Ads under this ad set stop serving while it is PAUSED, even "
            "if their own status is ACTIVE. Lightweight, reversible via "
            "rollback_apply or meta_ads_ad_sets_enable. Returns the "
            "ad_set_id and new status. Does not affect sibling ad sets."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "account_id": _ACCOUNT_ID_PARAM,
                "ad_set_id": {
                    "type": "string",
                    "description": "Ad set ID to pause.",
                },
            },
            "required": ["ad_set_id"],
            "additionalProperties": False,
        },
    ),
    Tool(
        name="meta_ads_ad_sets_enable",
        description=(
            "Resumes a paused ad set by setting its status to ACTIVE. The "
            "parent campaign must also be ACTIVE for the ad set to "
            "actually serve. Ads underneath retain their own status — "
            "PAUSED ads do not auto-resume. Returns the ad_set_id and "
            "new status. Reversible via rollback_apply or "
            "meta_ads_ad_sets_pause."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "account_id": _ACCOUNT_ID_PARAM,
                "ad_set_id": {
                    "type": "string",
                    "description": "Ad set ID to activate.",
                },
            },
            "required": ["ad_set_id"],
            "additionalProperties": False,
        },
    ),
]
