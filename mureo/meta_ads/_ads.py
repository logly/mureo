from __future__ import annotations

import json
import logging
from typing import Any

from mureo.meta_ads._url_tags import (
    COPY_SOURCE_FIELDS,
    copy_differences,
    creative_copy_payload,
    normalize_url_tags,
)

logger = logging.getLogger(__name__)


class AdsMixin:
    """Meta Ads ad operations mixin

    Used via multiple inheritance with MetaAdsApiClient.
    """

    _ad_account_id: str

    async def _get(  # type: ignore[empty-body]
        self, path: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]: ...

    async def _post(  # type: ignore[empty-body]
        self, path: str, data: dict[str, Any] | None = None
    ) -> dict[str, Any]: ...

    async def _delete(self, path: str) -> dict[str, Any]: ...  # type: ignore[empty-body]

    # Common field definitions
    #
    # ``status`` is only what the ad is CONFIGURED as. An ad whose ad set or
    # campaign was paused, whose creative was rejected, or whose budget ran
    # out still reports ``status: ACTIVE`` — so a delivery stop made outside
    # mureo (typically in the platform UI, which is how most accounts are run
    # early on) was invisible to every read tool. ``effective_status`` is the
    # field that actually says whether the ad is delivering, with
    # ``issues_info`` / ``ad_review_feedback`` explaining why it is not, and
    # ``configured_status`` preserving the operator's own setting so the two
    # can be told apart (#468).
    #
    # ``creative{url_tags}`` carries the tracking parameters Meta appends to
    # the destination link at delivery time. Without it the link read out of
    # ``object_story_spec`` looks untagged even when it is not, and the
    # tracking-consistency check (#550) would compare ads on the wrong string.
    _AD_FIELDS = (
        "id,name,status,effective_status,configured_status,adset_id,campaign_id,"
        "creative{id,name,title,body,image_url,thumbnail_url,object_story_spec,"
        "url_tags},"
        "issues_info,ad_review_feedback,created_time,updated_time"
    )

    async def list_ads(
        self,
        ad_set_id: str | None = None,
        *,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """List ads.

        Args:
            ad_set_id: Ad set ID (when specified, only ads under this ad set)
            limit: Maximum number of results

        Returns:
            List of ad information
        """
        params: dict[str, Any] = {
            "fields": self._AD_FIELDS,
            "limit": limit,
        }

        if ad_set_id:
            path = f"/{ad_set_id}/ads"
        else:
            account_id = self._ad_account_id
            path = f"/{account_id}/ads"

        result = await self._get(path, params)
        return result.get("data", [])  # type: ignore[no-any-return]

    async def get_ad(self, ad_id: str) -> dict[str, Any]:
        """Get ad details.

        Args:
            ad_id: Ad ID

        Returns:
            Ad detail information
        """
        params: dict[str, Any] = {"fields": self._AD_FIELDS}
        return await self._get(f"/{ad_id}", params)

    async def create_ad(
        self,
        ad_set_id: str,
        name: str,
        creative_id: str,
        status: str = "PAUSED",
    ) -> dict[str, Any]:
        """Create an ad.

        Args:
            ad_set_id: Parent ad set ID
            name: Ad name
            creative_id: Creative ID
            status: Initial status (default: PAUSED)

        Returns:
            Created ad information
        """
        account_id = self._ad_account_id
        data: dict[str, Any] = {
            "name": name,
            "adset_id": ad_set_id,
            "creative": json.dumps({"creative_id": creative_id}),
            "status": status,
        }
        return await self._post(f"/{account_id}/ads", data)

    async def update_ad(
        self,
        ad_id: str,
        *,
        url_tags: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Update an ad.

        ``url_tags`` changes the ad's URL parameters. An existing creative's
        ``url_tags`` cannot be edited, so the ad is moved onto a copy of its
        creative that reuses the same Page post (same image, text and call to
        action) and carries the new value; see :mod:`mureo.meta_ads._url_tags`.
        Because that copy is made from the ad's current creative, ``url_tags``
        cannot be combined with ``creative``.

        Args:
            ad_id: Ad ID
            url_tags: New URL parameters; ``""`` removes them, ``None``
                leaves the creative alone.
            **kwargs: Fields to update (name, status, creative, etc.)

        Returns:
            Update result. With ``url_tags`` it also reports ``ad_id``,
            ``url_tags``, ``previous_url_tags``, ``creative_id`` and
            ``previous_creative_id``.

        Raises:
            ValueError: ``url_tags`` is malformed or combined with
                ``creative``, the ad has no creative, the creative cannot be
                copied onto the same post, or the copy does not read back
                with the same content and URL parameters.
            RuntimeError: Meta returned no id for the creative copy.
        """
        fields = {key: value for key, value in kwargs.items() if value is not None}
        if url_tags is None:
            return await self._post(f"/{ad_id}", fields)
        if "creative" in fields:
            raise ValueError(
                "url_tags and creative cannot be combined: url_tags attaches a "
                "copy of the ad's current creative"
            )
        return await self._update_ad_url_tags(
            ad_id, normalize_url_tags(url_tags), fields
        )

    async def _update_ad_url_tags(
        self, ad_id: str, tags: str, fields: dict[str, Any]
    ) -> dict[str, Any]:
        """Move the ad onto a creative carrying ``tags`` (no-op when equal)."""
        ad = await self._get(
            f"/{ad_id}", {"fields": f"id,creative{{{COPY_SOURCE_FIELDS}}}"}
        )
        source: dict[str, Any] = ad.get("creative") or {}
        if not source.get("id"):
            raise ValueError(f"ad {ad_id} has no creative to copy")
        previous = source.get("url_tags") or ""
        creative_id = source["id"]
        # Compared the way Meta applies it, never validated: a stored value
        # Meta accepted must not make this call fail.
        if tags == str(previous).strip().lstrip("?&"):
            result = await self._post(f"/{ad_id}", fields) if fields else None
        else:
            creative_id = await self._create_creative_copy(source, tags)
            result = await self._attach_creative_copy(
                ad_id, source, creative_id, tags, fields
            )
        return {
            **(result if result is not None else {"success": True}),
            "ad_id": ad_id,
            "url_tags": tags,
            "previous_url_tags": previous,
            "creative_id": creative_id,
            "previous_creative_id": source["id"],
        }

    async def _create_creative_copy(self, source: dict[str, Any], tags: str) -> str:
        """Create the copy of ``source`` on the same post; return its id."""
        payload = creative_copy_payload(source, tags)
        created = await self._post(f"/{self._ad_account_id}/adcreatives", payload)
        copy_id = created.get("id")
        if not isinstance(copy_id, str) or not copy_id:
            raise RuntimeError(
                f"Meta returned no id for the creative copy of creative "
                f"{source.get('id')}"
            )
        return copy_id

    async def _attach_creative_copy(
        self,
        ad_id: str,
        source: dict[str, Any],
        copy_id: str,
        tags: str,
        fields: dict[str, Any],
    ) -> dict[str, Any]:
        """Check the copy, then swap it onto the ad in one request."""
        try:
            await self._check_creative_copy(source, copy_id, tags)
        except Exception:
            await self._discard_creative_copy(copy_id, source["id"])
            raise
        data = {**fields, "creative": json.dumps({"creative_id": copy_id})}
        try:
            return await self._post(f"/{ad_id}", data)
        except Exception:
            # The request can fail on this side after Meta applied it, so the
            # copy is deleted only once the ad is seen on another creative.
            await self._settle_failed_swap(ad_id, source["id"], copy_id)
            raise

    async def _check_creative_copy(
        self, source: dict[str, Any], copy_id: str, tags: str
    ) -> None:
        """Raise unless the copy reads back with the same content and tags."""
        copy = await self._get(f"/{copy_id}", {"fields": COPY_SOURCE_FIELDS})
        differences = copy_differences(source, copy)
        if differences:
            raise ValueError(
                f"The copy of creative {source.get('id')} read back with "
                f"different {', '.join(differences)}, so it would not show "
                f"the same content; the ad was left unchanged"
            )
        if (copy.get("url_tags") or "") != tags:
            raise ValueError(
                f"The copy of creative {source.get('id')} read back with "
                f"different URL parameters; the ad was left unchanged"
            )

    async def _settle_failed_swap(
        self, ad_id: str, source_id: str, copy_id: str
    ) -> None:
        """Delete the copy only when the ad reports another creative."""
        try:
            ad = await self._get(f"/{ad_id}", {"fields": "creative{id}"})
            current = (ad.get("creative") or {}).get("id")
        # The swap error is what the caller raises; this read only decides
        # whether the copy is safe to delete. Only the class is logged.
        except Exception as exc:  # noqa: BLE001 — see above
            logger.warning(
                "Swap request for ad %s failed and the ad could not be re-read "
                "(%s); keeping creative copy %s",
                ad_id,
                type(exc).__name__,
                copy_id,
            )
            return
        if current and current != copy_id:
            await self._discard_creative_copy(copy_id, source_id)
            return
        logger.warning(
            "Swap request for ad %s failed but the ad reports creative %s; "
            "keeping creative copy %s",
            ad_id,
            current,
            copy_id,
        )

    async def _discard_creative_copy(self, copy_id: str, source_id: str) -> None:
        """Delete an unused copy; a failure here is logged, not raised."""
        if copy_id == source_id:
            return
        try:
            await self._delete(f"/{copy_id}")
        # A cleanup failure must not mask the error that triggered the cleanup,
        # which the caller re-raises. Only the class is logged: the exception
        # text may carry a platform response body.
        except Exception as exc:  # noqa: BLE001 — see above
            logger.warning(
                "Could not delete unused creative copy %s (%s)",
                copy_id,
                type(exc).__name__,
            )

    async def pause_ad(self, ad_id: str) -> dict[str, Any]:
        """Pause an ad.

        Args:
            ad_id: Ad ID

        Returns:
            Update result
        """
        return await self._post(f"/{ad_id}", {"status": "PAUSED"})

    async def enable_ad(self, ad_id: str) -> dict[str, Any]:
        """Enable an ad.

        Args:
            ad_id: Ad ID

        Returns:
            Update result
        """
        return await self._post(f"/{ad_id}", {"status": "ACTIVE"})
