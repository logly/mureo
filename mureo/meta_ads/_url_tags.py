"""URL parameters (``url_tags``) on Meta ad creatives (#1085).

``url_tags`` is the query string Meta appends to a creative's destination
link at delivery time (the "URL parameters" field in Ads Manager). It is set
when a creative is created; an existing creative's ``url_tags`` cannot be
edited. Changing them on a running ad therefore means creating a copy of its
creative on the same Page post (``object_story_id``) with the new value and
attaching the copy to the ad. This module holds the pure parts of that: value
normalization and the copy's payload and checks. It does no I/O.
"""

from __future__ import annotations

import json
import re
from typing import Any

_EXPECTED_FORM = "utm_source=meta&utm_content=video_a"

# Creative fields read from the source creative and from its copy.
COPY_SOURCE_FIELDS = (
    "id,name,url_tags,effective_object_story_id,instagram_user_id,"
    "degrees_of_freedom_spec,contextual_multi_ads,asset_feed_spec,"
    "product_set_id,object_type,call_to_action_type,body,title"
)

# Fields that must read back identically on the copy for it to show the same
# content. ``degrees_of_freedom_spec`` is left out: Meta may add newly
# introduced feature keys to it on the copy.
_COMPARED_FIELDS = (
    "effective_object_story_id",
    "object_type",
    "call_to_action_type",
    "body",
    "title",
    "instagram_user_id",
)

# Meta appends " YYYY-MM-DD-<32 hex>" to creative names. Reusing a read-back
# name verbatim would stack another suffix on each copy.
_GENERATED_NAME_SUFFIX = re.compile(r"(?: \d{4}-\d{2}-\d{2}-[0-9a-fA-F]{32})+$")

# Meta still returns the retired ``standard_enhancements`` bundle when a
# creative is read, but rejects it on write (error 100 / subcode 3858504) and
# asks for the individual features instead, which are carried as they are.
_RETIRED_FEATURES = frozenset({"standard_enhancements"})


def normalize_url_tags(url_tags: str | None) -> str:
    """Return ``url_tags`` in the form Meta stores, or ``""`` for none.

    A leading ``?`` or ``&`` is dropped because Meta appends the value to the
    link itself (the reader side in ``mureo.analysis.tracking`` applies the
    same normalization).

    Raises:
        ValueError: The value is not a string, or contains whitespace, a
            ``#`` or ``://`` (a full URL rather than its parameters).
    """
    if url_tags is None:
        return ""
    if not isinstance(url_tags, str):
        raise ValueError(f"url_tags must be a string such as {_EXPECTED_FORM!r}")
    tags = url_tags.strip().lstrip("?&")
    if any(ch.isspace() for ch in tags) or "#" in tags or "://" in tags:
        raise ValueError(
            f"url_tags must be URL parameters only, such as {_EXPECTED_FORM!r} "
            f"— no spaces, no '#', and not a full URL (got {url_tags!r})"
        )
    return tags


def with_url_tags(data: dict[str, Any], url_tags: str | None) -> dict[str, Any]:
    """Return a copy of ``data`` carrying ``url_tags`` when there are any.

    ``None`` and ``""`` both mean "no URL parameters", so the payload is
    left exactly as it was.
    """
    tags = normalize_url_tags(url_tags)
    return {**data, "url_tags": tags} if tags else {**data}


def _copy_refusal(source: dict[str, Any], reason: str) -> ValueError:
    return ValueError(
        f"Cannot change url_tags on creative {source.get('id')}: {reason}. "
        f"Create a new creative with url_tags and a replacement ad instead."
    )


def _writable_enhancements(spec: Any) -> dict[str, Any]:
    """``degrees_of_freedom_spec`` as Meta accepts it back; ``{}`` for none."""
    if not isinstance(spec, dict):
        return {}
    features = spec.get("creative_features_spec")
    if not isinstance(features, dict):
        return {**spec}
    kept = {k: v for k, v in features.items() if k not in _RETIRED_FEATURES}
    rest = {k: v for k, v in spec.items() if k != "creative_features_spec"}
    return {**rest, "creative_features_spec": kept} if kept else rest


def creative_copy_payload(source: dict[str, Any], url_tags: str) -> dict[str, Any]:
    """The ``/adcreatives`` payload for a copy of ``source`` on the same post.

    Raises:
        ValueError: ``source`` has no reusable Page post, is an asset-feed
            creative, or is a catalog creative.
    """
    story_id = source.get("effective_object_story_id")
    if not story_id:
        raise _copy_refusal(
            source, "it has no Page post to reuse (no effective_object_story_id)"
        )
    if source.get("asset_feed_spec"):
        raise _copy_refusal(source, "it is an asset-feed creative (asset_feed_spec)")
    if source.get("product_set_id"):
        raise _copy_refusal(source, "it is a catalog creative (product_set_id)")

    name = _GENERATED_NAME_SUFFIX.sub("", source.get("name") or "")
    payload: dict[str, Any] = {"name": name} if name else {}
    payload = {**payload, "object_story_id": story_id}
    if source.get("instagram_user_id"):
        payload = {**payload, "instagram_user_id": source["instagram_user_id"]}
    carried = {
        "degrees_of_freedom_spec": _writable_enhancements(
            source.get("degrees_of_freedom_spec")
        ),
        "contextual_multi_ads": source.get("contextual_multi_ads"),
    }
    for key, value in carried.items():
        if value:
            payload = {**payload, key: json.dumps(value)}
    return with_url_tags(payload, url_tags)


def copy_differences(source: dict[str, Any], copy: dict[str, Any]) -> tuple[str, ...]:
    """Names of the compared fields whose values differ (missing == ``None``)."""
    return tuple(
        field for field in _COMPARED_FIELDS if source.get(field) != copy.get(field)
    )
