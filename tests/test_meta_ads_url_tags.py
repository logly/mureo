"""URL parameters (``url_tags``) on Meta ad creatives (#1085).

Covers the pure helpers in :mod:`mureo.meta_ads._url_tags`, ``url_tags`` on
the five creative constructors, changing an existing ad's URL parameters
through ``update_ad`` (copy the creative onto the same post, then swap it in),
and the MCP handlers / schemas that expose the argument.
"""

from __future__ import annotations

import json
import logging
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mureo.mcp import tools_meta_ads
from mureo.meta_ads._ads import AdsMixin
from mureo.meta_ads._creatives import CreativesMixin
from mureo.meta_ads._url_tags import (
    COPY_SOURCE_FIELDS,
    copy_differences,
    creative_copy_payload,
    normalize_url_tags,
    with_url_tags,
)

_SUFFIX = " 2026-12-06-c81ca1b5c4409b57679409b695737f78"


@pytest.fixture(autouse=True)
def _standalone_meta_ads():
    """Pin the handler tests to standalone Meta Ads (no account allow-list)."""
    with patch(
        "mureo.core.account_scope.runtime_meta_account_ids",
        return_value=None,
    ):
        yield


def _make_client(mixin_cls: type) -> Any:
    class MockClient(mixin_cls):  # type: ignore[misc, valid-type]
        def __init__(self) -> None:
            self._ad_account_id = "act_123"
            self._get = AsyncMock(return_value={"data": []})
            self._post = AsyncMock(return_value={"id": "new_id"})
            self._delete = AsyncMock(return_value={"success": True})

    return MockClient()


def _posted(client: Any) -> dict[str, Any]:
    return client._post.call_args[0][1]  # type: ignore[no-any-return]


# ---------------------------------------------------------------------------
# normalize_url_tags / with_url_tags
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestNormalizeUrlTags:
    def test_none_is_empty(self) -> None:
        assert normalize_url_tags(None) == ""

    def test_empty_is_empty(self) -> None:
        assert normalize_url_tags("") == ""
        assert normalize_url_tags("   ") == ""

    @pytest.mark.parametrize("raw", ["?utm_source=meta", "&utm_source=meta"])
    def test_leading_separator_is_dropped(self, raw: str) -> None:
        assert normalize_url_tags(raw) == "utm_source=meta"

    def test_surrounding_whitespace_is_stripped(self) -> None:
        assert normalize_url_tags("  ?a=1&b=2 \n") == "a=1&b=2"

    def test_braces_are_kept(self) -> None:
        raw = "utm_source=meta&utm_content={{ad.name}}"
        assert normalize_url_tags(raw) == raw

    @pytest.mark.parametrize(
        "raw",
        [
            "utm_source=meta utm_medium=paid",
            "utm_source=meta\tx=1",
            "utm_source=meta#section",
            "https://example.com/?utm_source=meta",
        ],
    )
    def test_malformed_values_are_rejected(self, raw: str) -> None:
        with pytest.raises(ValueError, match="utm_source=meta&utm_content=video_a"):
            normalize_url_tags(raw)

    def test_non_string_is_rejected(self) -> None:
        with pytest.raises(ValueError):
            normalize_url_tags(123)  # type: ignore[arg-type]


@pytest.mark.unit
class TestWithUrlTags:
    def test_adds_normalized_value_in_a_new_dict(self) -> None:
        data = {"name": "x"}
        result = with_url_tags(data, "?a=1")
        assert result == {"name": "x", "url_tags": "a=1"}
        assert result is not data
        assert data == {"name": "x"}

    @pytest.mark.parametrize("value", [None, "", "  "])
    def test_empty_value_adds_nothing(self, value: str | None) -> None:
        data = {"name": "x"}
        result = with_url_tags(data, value)
        assert result == {"name": "x"}
        assert result is not data


# ---------------------------------------------------------------------------
# creative_copy_payload / copy_differences
# ---------------------------------------------------------------------------


def _source(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "cr_1",
        "name": "Spring creative" + _SUFFIX,
        "url_tags": "utm_source=meta",
        "effective_object_story_id": "page_1_post_9",
        "object_type": "SHARE",
        "call_to_action_type": "LEARN_MORE",
        "body": "Body",
        "title": "Title",
    }
    return {**base, **overrides}


@pytest.mark.unit
class TestCreativeCopyPayload:
    def test_minimal_payload(self) -> None:
        payload = creative_copy_payload(_source(), "utm_source=meta&v=2")
        assert payload == {
            "name": "Spring creative",
            "object_story_id": "page_1_post_9",
            "url_tags": "utm_source=meta&v=2",
        }

    def test_carried_fields(self) -> None:
        dof = {"creative_features_spec": {"enhance_cta": {"enroll_status": "OPT_IN"}}}
        multi = {"enroll_status": "OPT_OUT"}
        source = _source(
            instagram_user_id="ig_7",
            degrees_of_freedom_spec=dof,
            contextual_multi_ads=multi,
        )
        payload = creative_copy_payload(source, "a=1")
        assert payload["instagram_user_id"] == "ig_7"
        assert json.loads(payload["degrees_of_freedom_spec"]) == dof
        assert json.loads(payload["contextual_multi_ads"]) == multi

    def test_retired_enhancement_bundle_is_not_written_back(self) -> None:
        opt_in = {"enroll_status": "OPT_IN"}
        dof = {
            "creative_features_spec": {
                "standard_enhancements": opt_in,
                "enhance_cta": opt_in,
            }
        }
        payload = creative_copy_payload(_source(degrees_of_freedom_spec=dof), "a=1")
        assert json.loads(payload["degrees_of_freedom_spec"]) == {
            "creative_features_spec": {"enhance_cta": opt_in}
        }

    def test_only_the_retired_bundle_leaves_nothing_to_carry(self) -> None:
        dof = {"creative_features_spec": {"standard_enhancements": {}}}
        payload = creative_copy_payload(_source(degrees_of_freedom_spec=dof), "a=1")
        assert "degrees_of_freedom_spec" not in payload

    def test_empty_optional_fields_are_not_carried(self) -> None:
        source = _source(degrees_of_freedom_spec={}, contextual_multi_ads=None)
        payload = creative_copy_payload(source, "a=1")
        assert "degrees_of_freedom_spec" not in payload
        assert "contextual_multi_ads" not in payload
        assert "instagram_user_id" not in payload

    def test_stacked_suffixes_are_stripped(self) -> None:
        source = _source(name="Spring creative" + _SUFFIX + _SUFFIX)
        assert creative_copy_payload(source, "a=1")["name"] == "Spring creative"

    def test_name_without_suffix_is_kept(self) -> None:
        source = _source(name="Spring creative")
        assert creative_copy_payload(source, "a=1")["name"] == "Spring creative"

    def test_name_is_omitted_when_empty(self) -> None:
        assert "name" not in creative_copy_payload(_source(name=_SUFFIX), "a=1")
        assert "name" not in creative_copy_payload(_source(name=None), "a=1")

    def test_empty_tags_mean_no_url_tags_key(self) -> None:
        assert "url_tags" not in creative_copy_payload(_source(), "")

    def test_source_is_not_mutated(self) -> None:
        source = _source(degrees_of_freedom_spec={"a": 1})
        snapshot = json.dumps(source, sort_keys=True)
        creative_copy_payload(source, "a=1")
        assert json.dumps(source, sort_keys=True) == snapshot

    @pytest.mark.parametrize(
        ("overrides", "reason"),
        [
            ({"effective_object_story_id": None}, "effective_object_story_id"),
            ({"asset_feed_spec": {"bodies": [{"text": "x"}]}}, "asset_feed_spec"),
            ({"product_set_id": "ps_1"}, "product_set_id"),
        ],
    )
    def test_refusals(self, overrides: dict[str, Any], reason: str) -> None:
        with pytest.raises(ValueError, match=reason) as exc:
            creative_copy_payload(_source(**overrides), "a=1")
        assert "new creative with url_tags" in str(exc.value)

    def test_empty_asset_feed_spec_is_not_refused(self) -> None:
        assert creative_copy_payload(_source(asset_feed_spec={}), "a=1")


@pytest.mark.unit
class TestCopyDifferences:
    def test_identical(self) -> None:
        source = _source()
        copy = {**source, "id": "cr_2", "name": "other", "url_tags": "a=1"}
        assert copy_differences(source, copy) == ()

    def test_degrees_of_freedom_spec_is_not_compared(self) -> None:
        source = _source(degrees_of_freedom_spec={"a": 1})
        copy = {**source, "degrees_of_freedom_spec": {"a": 1, "b": 2}}
        assert copy_differences(source, copy) == ()

    def test_differing_fields_are_named(self) -> None:
        source = _source(instagram_user_id="ig_7")
        copy = {**source, "body": "Other", "instagram_user_id": None}
        del copy["title"]
        assert copy_differences(source, copy) == (
            "body",
            "title",
            "instagram_user_id",
        )

    def test_missing_equals_none(self) -> None:
        source = _source()
        copy = {**source, "instagram_user_id": None}
        assert copy_differences(source, copy) == ()

    def test_every_field_the_copy_uses_is_requested(self) -> None:
        """A field read from the creative but not requested would always be
        missing, so its check or carry-over would silently do nothing."""
        payload_source = _RecordingDict(_source(instagram_user_id="ig_7"))
        creative_copy_payload(payload_source, "a=1")
        compared_source = _RecordingDict(_source())
        copy_differences(compared_source, _RecordingDict(_source()))
        used = payload_source.read | compared_source.read | {"id", "url_tags"}
        assert used - set(COPY_SOURCE_FIELDS.split(",")) == set()
        assert {"degrees_of_freedom_spec", "body"} <= used


class _RecordingDict(dict):  # type: ignore[type-arg]
    """A dict that remembers which keys were read."""

    def __init__(self, data: dict[str, Any]) -> None:
        super().__init__(data)
        self.read: set[str] = set()

    def get(self, key: Any, default: Any = None) -> Any:
        self.read.add(key)
        return super().get(key, default)

    def __getitem__(self, key: Any) -> Any:
        self.read.add(key)
        return super().__getitem__(key)


# ---------------------------------------------------------------------------
# url_tags on the five creative constructors
# ---------------------------------------------------------------------------

_CONSTRUCTOR_CALLS: list[tuple[str, str, dict[str, Any]]] = [
    (
        "create_ad_creative_image",
        "create_ad_creative",
        {
            "name": "C",
            "page_id": "p",
            "link_url": "https://example.com",
            "image_hash": "h",
        },
    ),
    (
        "create_ad_creative_video",
        "create_ad_creative",
        {
            "name": "C",
            "page_id": "p",
            "link_url": "https://example.com",
            "video_id": "v",
            "video_thumbnail_image_hash": "t",
            "call_to_action": "LEARN_MORE",
        },
    ),
    (
        "create_lead_ad_creative_image",
        "create_lead_ad_creative",
        {
            "name": "L",
            "page_id": "p",
            "form_id": "f",
            "link_url": "https://example.com",
            "image_hash": "h",
        },
    ),
    (
        "create_lead_ad_creative_video",
        "create_lead_ad_creative",
        {
            "name": "L",
            "page_id": "p",
            "form_id": "f",
            "link_url": "https://example.com",
            "video_id": "v",
            "image_hash": "h",
        },
    ),
    (
        "create_dynamic_creative",
        "create_dynamic_creative",
        {
            "name": "D",
            "page_id": "p",
            "image_hashes": ["h1", "h2"],
            "bodies": ["b"],
            "titles": ["t"],
            "link_url": "https://example.com",
        },
    ),
    (
        "create_carousel_creative",
        "create_carousel_creative",
        {
            "page_id": "p",
            "cards": [{"link": "https://a.example"}, {"link": "https://b.example"}],
            "link": "https://example.com",
            "name": "K",
        },
    ),
    (
        "create_collection_creative",
        "create_collection_creative",
        {
            "page_id": "p",
            "product_ids": ["1"],
            "link": "https://example.com",
            "name": "Co",
        },
    ),
]


@pytest.mark.unit
class TestConstructorsForwardUrlTags:
    @pytest.mark.parametrize(
        ("method", "kwargs"),
        [(m, k) for _, m, k in _CONSTRUCTOR_CALLS],
        ids=[case for case, _, _ in _CONSTRUCTOR_CALLS],
    )
    async def test_url_tags_reach_payload_normalized(
        self, method: str, kwargs: dict[str, Any]
    ) -> None:
        client = _make_client(CreativesMixin)
        await getattr(client, method)(**kwargs, url_tags="?utm_source=meta")
        assert client._post.call_args[0][0] == "/act_123/adcreatives"
        assert _posted(client)["url_tags"] == "utm_source=meta"

    @pytest.mark.parametrize(
        ("method", "kwargs"),
        [(m, k) for _, m, k in _CONSTRUCTOR_CALLS],
        ids=[case for case, _, _ in _CONSTRUCTOR_CALLS],
    )
    async def test_omitted_or_empty_url_tags_leave_payload_unchanged(
        self, method: str, kwargs: dict[str, Any]
    ) -> None:
        baseline = _make_client(CreativesMixin)
        await getattr(baseline, method)(**kwargs)
        empty = _make_client(CreativesMixin)
        await getattr(empty, method)(**kwargs, url_tags="")
        assert "url_tags" not in _posted(baseline)
        assert _posted(empty) == _posted(baseline)

    async def test_invalid_url_tags_post_nothing(self) -> None:
        client = _make_client(CreativesMixin)
        _, method, kwargs = _CONSTRUCTOR_CALLS[0]
        with pytest.raises(ValueError):
            await getattr(client, method)(**kwargs, url_tags="https://x.example/")
        client._post.assert_not_awaited()

    @pytest.mark.parametrize(
        ("method", "extra"),
        [
            ("create_ad_creative", {}),
            ("create_lead_ad_creative", {"form_id": "f"}),
        ],
    )
    async def test_invalid_url_tags_fail_before_image_auto_upload(
        self, method: str, extra: dict[str, Any]
    ) -> None:
        client = _make_client(CreativesMixin)
        client.upload_ad_image = AsyncMock(return_value={"hash": "h"})
        with pytest.raises(ValueError):
            await getattr(client, method)(
                name="C",
                page_id="p",
                link_url="https://example.com",
                image_url="https://example.com/a.png",
                url_tags="a=1#x",
                **extra,
            )
        client.upload_ad_image.assert_not_awaited()
        client._post.assert_not_awaited()

    async def test_creative_payload_shape_is_unchanged(self) -> None:
        client = _make_client(CreativesMixin)
        await client.create_carousel_creative(
            page_id="p",
            cards=[{"link": "https://a.example"}, {"link": "https://b.example"}],
            link="https://example.com",
        )
        assert set(_posted(client)) == {"object_story_spec"}


# ---------------------------------------------------------------------------
# update_ad
# ---------------------------------------------------------------------------


def _ads_client(
    source: dict[str, Any], copy: dict[str, Any] | None = None
) -> tuple[Any, list[tuple[str, str, Any]]]:
    """An AdsMixin whose transport records every call in order."""
    client = _make_client(AdsMixin)
    calls: list[tuple[str, str, Any]] = []

    async def fake_get(path: str, params: dict[str, Any] | None = None) -> Any:
        calls.append(("GET", path, params))
        if path == "/ad_1":
            return {"id": "ad_1", "creative": source}
        return copy

    async def fake_post(path: str, data: dict[str, Any] | None = None) -> Any:
        calls.append(("POST", path, data))
        if path == "/act_123/adcreatives":
            return {"id": "cr_2"}
        return {"success": True}

    async def fake_delete(path: str) -> Any:
        calls.append(("DELETE", path, None))
        return {"success": True}

    client._get = AsyncMock(side_effect=fake_get)
    client._post = AsyncMock(side_effect=fake_post)
    client._delete = AsyncMock(side_effect=fake_delete)
    return client, calls


def _copy_of(source: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    return {**source, "id": "cr_2", **overrides}


@pytest.mark.unit
class TestUpdateAdWithoutUrlTags:
    async def test_posts_non_none_fields_only(self) -> None:
        client = _make_client(AdsMixin)
        client._post = AsyncMock(return_value={"success": True})
        result = await client.update_ad("ad_1", name="N", status=None)
        client._post.assert_awaited_once_with("/ad_1", {"name": "N"})
        client._get.assert_not_awaited()
        assert result == {"success": True}


@pytest.mark.unit
class TestUpdateAdUrlTagsChange:
    async def test_sequence_and_payloads(self) -> None:
        source = _source(instagram_user_id="ig_7")
        client, calls = _ads_client(source, _copy_of(source, url_tags="a=1"))

        result = await client.update_ad(
            "ad_1", name="New name", status="PAUSED", url_tags="?a=1"
        )

        assert [(m, p) for m, p, _ in calls] == [
            ("GET", "/ad_1"),
            ("POST", "/act_123/adcreatives"),
            ("GET", "/cr_2"),
            ("POST", "/ad_1"),
        ]
        assert calls[0][2] == {"fields": f"id,creative{{{COPY_SOURCE_FIELDS}}}"}
        assert calls[1][2] == {
            "name": "Spring creative",
            "object_story_id": "page_1_post_9",
            "instagram_user_id": "ig_7",
            "url_tags": "a=1",
        }
        assert calls[2][2] == {"fields": COPY_SOURCE_FIELDS}
        assert calls[3][2] == {
            "name": "New name",
            "status": "PAUSED",
            "creative": json.dumps({"creative_id": "cr_2"}),
        }
        assert result == {
            "success": True,
            "ad_id": "ad_1",
            "url_tags": "a=1",
            "previous_url_tags": "utm_source=meta",
            "creative_id": "cr_2",
            "previous_creative_id": "cr_1",
        }

    async def test_empty_string_clears(self) -> None:
        source = _source()
        client, calls = _ads_client(source, _copy_of(source, url_tags=None))

        result = await client.update_ad("ad_1", url_tags="")

        assert "url_tags" not in calls[1][2]
        assert calls[3][2] == {"creative": json.dumps({"creative_id": "cr_2"})}
        assert result["url_tags"] == ""
        assert result["previous_url_tags"] == "utm_source=meta"
        assert result["creative_id"] == "cr_2"


@pytest.mark.unit
class TestUpdateAdUrlTagsUnchanged:
    async def test_same_value_without_other_fields_posts_nothing(self) -> None:
        client, calls = _ads_client(_source())

        result = await client.update_ad("ad_1", url_tags="?utm_source=meta")

        assert [(m, p) for m, p, _ in calls] == [("GET", "/ad_1")]
        assert result == {
            "success": True,
            "ad_id": "ad_1",
            "url_tags": "utm_source=meta",
            "previous_url_tags": "utm_source=meta",
            "creative_id": "cr_1",
            "previous_creative_id": "cr_1",
        }

    async def test_same_value_with_other_fields_posts_them(self) -> None:
        client, calls = _ads_client(_source())

        result = await client.update_ad(
            "ad_1", name="N", status=None, url_tags="utm_source=meta"
        )

        assert [(m, p, d) for m, p, d in calls[1:]] == [
            ("POST", "/ad_1", {"name": "N"})
        ]
        assert result["creative_id"] == result["previous_creative_id"] == "cr_1"

    async def test_clearing_absent_tags_is_a_no_op(self) -> None:
        client, calls = _ads_client(_source(url_tags=None))
        result = await client.update_ad("ad_1", url_tags="")
        assert len(calls) == 1
        assert result["previous_url_tags"] == ""


@pytest.mark.unit
class TestUpdateAdUrlTagsRefusals:
    @pytest.mark.parametrize(
        "overrides",
        [
            {"effective_object_story_id": None},
            {"asset_feed_spec": {"bodies": [{"text": "x"}]}},
            {"product_set_id": "ps_1"},
        ],
    )
    async def test_refusal_makes_no_write(self, overrides: dict[str, Any]) -> None:
        client, calls = _ads_client(_source(**overrides))
        with pytest.raises(ValueError):
            await client.update_ad("ad_1", name="N", url_tags="a=1")
        assert [m for m, _, _ in calls] == ["GET"]

    async def test_invalid_value_makes_no_call(self) -> None:
        client, calls = _ads_client(_source())
        with pytest.raises(ValueError):
            await client.update_ad("ad_1", url_tags="a=1 b=2")
        assert calls == []


@pytest.mark.unit
class TestUpdateAdUrlTagsCleanup:
    async def test_read_back_difference_deletes_copy(self) -> None:
        source = _source()
        client, calls = _ads_client(source, _copy_of(source, body="Other"))

        with pytest.raises(ValueError, match="body"):
            await client.update_ad("ad_1", url_tags="a=1")

        assert [(m, p) for m, p, _ in calls] == [
            ("GET", "/ad_1"),
            ("POST", "/act_123/adcreatives"),
            ("GET", "/cr_2"),
            ("DELETE", "/cr_2"),
        ]

    async def test_copy_with_other_url_tags_is_deleted(self) -> None:
        source = _source()
        client, calls = _ads_client(source, _copy_of(source, url_tags="a=2"))

        with pytest.raises(ValueError, match="URL parameters"):
            await client.update_ad("ad_1", url_tags="a=1")

        assert [(m, p) for m, p, _ in calls][-1] == ("DELETE", "/cr_2")
        assert all(p != "/ad_1" for m, p, _ in calls if m == "POST")

    async def test_read_back_failure_deletes_copy(self) -> None:
        source = _source()
        client, _ = _ads_client(source)
        original = client._get.side_effect

        async def failing_get(path: str, params: dict[str, Any] | None = None) -> Any:
            if path == "/cr_2":
                raise RuntimeError("read failed")
            return await original(path, params)

        client._get.side_effect = failing_get

        with pytest.raises(RuntimeError, match="read failed"):
            await client.update_ad("ad_1", url_tags="a=1")
        client._delete.assert_awaited_once_with("/cr_2")

    async def test_delete_failure_logs_and_keeps_original_error(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        source = _source()
        client, _ = _ads_client(source, _copy_of(source, title="Other"))
        client._delete.side_effect = RuntimeError("delete failed")

        with (
            caplog.at_level(logging.WARNING, logger="mureo.meta_ads._ads"),
            pytest.raises(ValueError, match="title"),
        ):
            await client.update_ad("ad_1", url_tags="a=1")

        assert any("cr_2" in r.getMessage() for r in caplog.records)
        client._post.assert_any_await(
            "/act_123/adcreatives",
            creative_copy_payload(source, "a=1"),
        )
        assert all(c.args[0] != "/ad_1" for c in client._post.await_args_list)


def _failing_swap(
    client: Any, reread: dict[str, Any] | Exception
) -> tuple[RuntimeError, list[tuple[str, Any]]]:
    """Make the swap POST fail and answer the ad re-read with ``reread``."""
    swap_error = RuntimeError("swap timed out")
    rereads: list[tuple[str, Any]] = []
    original_post = client._post.side_effect
    original_get = client._get.side_effect

    async def failing_post(path: str, data: dict[str, Any] | None = None) -> Any:
        if path == "/ad_1":
            raise swap_error
        return await original_post(path, data)

    async def get(path: str, params: dict[str, Any] | None = None) -> Any:
        if path == "/ad_1" and params == {"fields": "creative{id}"}:
            rereads.append((path, params))
            if isinstance(reread, Exception):
                raise reread
            return reread
        return await original_get(path, params)

    client._post.side_effect = failing_post
    client._get.side_effect = get
    return swap_error, rereads


@pytest.mark.unit
class TestUpdateAdUrlTagsSwapFailure:
    async def test_ad_still_on_source_deletes_copy(self) -> None:
        source = _source()
        client, _ = _ads_client(source, _copy_of(source, url_tags="a=1"))
        swap_error, rereads = _failing_swap(
            client, {"id": "ad_1", "creative": {"id": "cr_1"}}
        )

        with pytest.raises(RuntimeError) as exc:
            await client.update_ad("ad_1", url_tags="a=1")

        assert exc.value is swap_error
        assert len(rereads) == 1
        client._delete.assert_awaited_once_with("/cr_2")

    async def test_ad_on_the_copy_keeps_it(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        source = _source()
        client, _ = _ads_client(source, _copy_of(source, url_tags="a=1"))
        swap_error, _ = _failing_swap(
            client, {"id": "ad_1", "creative": {"id": "cr_2"}}
        )

        with (
            caplog.at_level(logging.WARNING, logger="mureo.meta_ads._ads"),
            pytest.raises(RuntimeError) as exc,
        ):
            await client.update_ad("ad_1", url_tags="a=1")

        assert exc.value is swap_error
        client._delete.assert_not_awaited()
        messages = [r.getMessage() for r in caplog.records]
        assert any("ad_1" in m and "cr_2" in m for m in messages)
        assert all(r.exc_info is None for r in caplog.records)

    async def test_failed_reread_keeps_copy(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        source = _source()
        client, _ = _ads_client(source, _copy_of(source, url_tags="a=1"))
        swap_error, _ = _failing_swap(client, RuntimeError("re-read failed"))

        with (
            caplog.at_level(logging.WARNING, logger="mureo.meta_ads._ads"),
            pytest.raises(RuntimeError) as exc,
        ):
            await client.update_ad("ad_1", url_tags="a=1")

        assert exc.value is swap_error
        client._delete.assert_not_awaited()
        messages = [r.getMessage() for r in caplog.records]
        assert any("ad_1" in m and "cr_2" in m for m in messages)
        assert all(r.exc_info is None for r in caplog.records)


@pytest.mark.unit
class TestUpdateAdUrlTagsGuards:
    async def test_creative_and_url_tags_cannot_be_combined(self) -> None:
        client, calls = _ads_client(_source())
        with pytest.raises(ValueError, match="cannot be combined"):
            await client.update_ad(
                "ad_1",
                url_tags="a=1",
                creative=json.dumps({"creative_id": "cr_9"}),
            )
        assert calls == []

    async def test_missing_copy_id_is_a_runtime_error(self) -> None:
        source = _source()
        client, calls = _ads_client(source)
        original = client._post.side_effect

        async def no_id_post(path: str, data: dict[str, Any] | None = None) -> Any:
            if path == "/act_123/adcreatives":
                calls.append(("POST", path, data))
                return {"success": True}
            return await original(path, data)

        client._post.side_effect = no_id_post

        with pytest.raises(RuntimeError, match="no id for the creative copy"):
            await client.update_ad("ad_1", url_tags="a=1")
        assert [m for m, _, _ in calls] == ["GET", "POST"]
        client._delete.assert_not_awaited()

    async def test_copy_id_equal_to_source_is_never_deleted(self) -> None:
        source = _source()
        client, _ = _ads_client(source, _copy_of(source, id="cr_1", body="Other"))
        original = client._post.side_effect

        async def same_id_post(path: str, data: dict[str, Any] | None = None) -> Any:
            if path == "/act_123/adcreatives":
                return {"id": "cr_1"}
            return await original(path, data)

        client._post.side_effect = same_id_post

        with pytest.raises(ValueError):
            await client.update_ad("ad_1", url_tags="a=1")
        client._delete.assert_not_awaited()

    @pytest.mark.parametrize("creative", [None, {}, {"name": "no id"}])
    @pytest.mark.parametrize("tags", ["a=1", ""])
    async def test_ad_without_creative_is_refused(
        self, creative: dict[str, Any] | None, tags: str
    ) -> None:
        client, calls = _ads_client({})
        client._get.side_effect = None
        client._get.return_value = {"id": "ad_1", "creative": creative}
        with pytest.raises(ValueError, match="ad ad_1 has no creative to copy"):
            await client.update_ad("ad_1", url_tags=tags)
        client._post.assert_not_awaited()

    async def test_stored_value_is_compared_leniently_and_reported_raw(
        self,
    ) -> None:
        client, calls = _ads_client(_source(url_tags=" ?utm_source=meta"))
        result = await client.update_ad("ad_1", url_tags="utm_source=meta")
        assert len(calls) == 1
        assert result["previous_url_tags"] == " ?utm_source=meta"
        assert result["creative_id"] == "cr_1"

    async def test_stored_value_meta_accepted_never_raises(self) -> None:
        source = _source(url_tags="utm_content={{ad.name}} x")
        client, _ = _ads_client(source, _copy_of(source, url_tags="a=1"))
        result = await client.update_ad("ad_1", url_tags="a=1")
        assert result["previous_url_tags"] == "utm_content={{ad.name}} x"
        assert result["creative_id"] == "cr_2"


# ---------------------------------------------------------------------------
# MCP handlers and schemas
# ---------------------------------------------------------------------------


def _tools_module() -> Any:
    return tools_meta_ads


async def _call(tool: str, args: dict[str, Any]) -> AsyncMock:
    client = AsyncMock()
    for method in (
        "create_ad_creative",
        "create_lead_ad_creative",
        "create_dynamic_creative",
        "create_carousel_creative",
        "create_collection_creative",
        "update_ad",
    ):
        getattr(client, method).return_value = {"id": "x"}
    with (
        patch("mureo.auth.load_meta_ads_credentials", return_value=MagicMock()),
        patch("mureo.auth.create_meta_ads_client", return_value=client),
    ):
        await _tools_module().handle_tool(tool, {"account_id": "act_123", **args})
    return client


_HANDLER_CASES: list[tuple[str, str, dict[str, Any]]] = [
    (
        "meta_ads_creatives_create",
        "create_ad_creative",
        {"name": "C", "page_id": "p", "link_url": "https://example.com"},
    ),
    (
        "meta_ads_creatives_create_lead",
        "create_lead_ad_creative",
        {
            "name": "L",
            "page_id": "p",
            "form_id": "f",
            "link_url": "https://example.com",
        },
    ),
    (
        "meta_ads_creatives_create_dynamic",
        "create_dynamic_creative",
        {
            "name": "D",
            "page_id": "p",
            "image_hashes": ["h"],
            "bodies": ["b"],
            "titles": ["t"],
            "link_url": "https://example.com",
        },
    ),
    (
        "meta_ads_creatives_create_carousel",
        "create_carousel_creative",
        {
            "page_id": "p",
            "cards": [{"link": "https://a.example"}, {"link": "https://b.example"}],
            "link": "https://example.com",
        },
    ),
    (
        "meta_ads_creatives_create_collection",
        "create_collection_creative",
        {"page_id": "p", "product_ids": ["1"], "link": "https://example.com"},
    ),
]


@pytest.mark.unit
class TestHandlersForwardUrlTags:
    @pytest.mark.parametrize(("tool", "method", "args"), _HANDLER_CASES)
    async def test_creative_handlers_forward(
        self, tool: str, method: str, args: dict[str, Any]
    ) -> None:
        client = await _call(tool, {**args, "url_tags": "utm_source=meta"})
        assert getattr(client, method).await_args.kwargs["url_tags"] == (
            "utm_source=meta"
        )

    async def test_ads_update_forwards_url_tags(self) -> None:
        client = await _call(
            "meta_ads_ads_update",
            {"ad_id": "ad_1", "name": "N", "url_tags": "a=1"},
        )
        client.update_ad.assert_awaited_once_with("ad_1", name="N", url_tags="a=1")

    async def test_ads_update_forwards_empty_string(self) -> None:
        client = await _call("meta_ads_ads_update", {"ad_id": "ad_1", "url_tags": ""})
        client.update_ad.assert_awaited_once_with("ad_1", url_tags="")

    async def test_ads_update_without_url_tags_is_unchanged(self) -> None:
        client = await _call(
            "meta_ads_ads_update", {"ad_id": "ad_1", "status": "PAUSED"}
        )
        client.update_ad.assert_awaited_once_with("ad_1", status="PAUSED")


@pytest.mark.unit
class TestSchemasExposeUrlTags:
    @pytest.mark.parametrize(
        "tool",
        [case[0] for case in _HANDLER_CASES] + ["meta_ads_ads_update"],
    )
    def test_url_tags_property(self, tool: str) -> None:
        by_name = {t.name: t for t in _tools_module().TOOLS}
        prop = by_name[tool].inputSchema["properties"]["url_tags"]
        assert prop["type"] == "string"
        assert "utm_source=" in prop["description"]
        assert "url_tags" not in by_name[tool].inputSchema["required"]

    def test_ads_update_describes_removal_and_report(self) -> None:
        by_name = {t.name: t for t in _tools_module().TOOLS}
        tool = by_name["meta_ads_ads_update"]
        assert (
            "empty string" in tool.inputSchema["properties"]["url_tags"]["description"]
        )
        for field in (
            "previous_url_tags",
            "creative_id",
            "previous_creative_id",
        ):
            assert field in tool.description
