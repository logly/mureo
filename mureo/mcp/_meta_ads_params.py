"""Meta Ads tool parameter fragments shared by more than one tool module.

The campaign and ad-set tool definitions live in separate modules; the
fragments both of them use are defined once here so the two schemas cannot
drift apart.
"""

from __future__ import annotations

_ACCOUNT_ID_PARAM = {
    "type": "string",
    "description": (
        "Meta Ads account ID in the format 'act_XXXXXXXXXX' (e.g. "
        "'act_1234567890'). Optional — falls back to META_ADS_ACCOUNT_ID "
        "from the configured credentials. The leading 'act_' prefix is "
        "required."
    ),
}

# URL parameters on a creative (#1085). Meta stores them on the creative and
# appends them to the destination link when the ad is delivered.
_URL_TAGS_DESCRIPTION = (
    "URL parameters (query string) Meta appends to the destination URL at "
    "delivery time; shown as 'URL parameters' in Ads Manager. Format "
    "key=value pairs joined by '&', without a leading '?' (e.g. "
    "'utm_source=meta&utm_medium=paid&utm_content=video_a'). A leading '?' "
    "or '&' is dropped; spaces, '#' and full URLs are rejected."
)

_URL_TAGS_PARAM = {"type": "string", "description": _URL_TAGS_DESCRIPTION}

_LIMIT_PARAM = {
    "type": "integer",
    "minimum": 1,
    "maximum": 1000,
    "description": (
        "Maximum records to return in a single call. Default 50. "
        "Meta Graph API caps at 1000 per page; for larger result sets "
        "reduce limit and filter client-side on the returned fields."
    ),
}

# Bid strategy enum shared by campaign and ad-set write tools. The
# description documents the cross-field requirements each strategy
# imposes; combinations are NOT pre-validated in handlers — invalid
# pairings surface as Graph's own error (consistent tool philosophy).
_BID_STRATEGY_PARAM = {
    "type": "string",
    "enum": [
        "LOWEST_COST_WITHOUT_CAP",
        "LOWEST_COST_WITH_BID_CAP",
        "COST_CAP",
        "LOWEST_COST_WITH_MIN_ROAS",
    ],
    "description": (
        "Bid strategy for automatic auction bidding. "
        "LOWEST_COST_WITHOUT_CAP is fully automatic (do NOT set "
        "bid_amount). LOWEST_COST_WITH_BID_CAP and COST_CAP both require "
        "a bid_amount on the ad set (the cap). LOWEST_COST_WITH_MIN_ROAS "
        "requires bid_constraints.roas_average_floor on the ad set. When "
        "set on the campaign, budgets typically live at the campaign (CBO) "
        "level; when set on the ad set, at the ad-set level."
    ),
}
