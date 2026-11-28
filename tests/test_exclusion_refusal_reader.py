"""An exclusion-guardrail refusal reads as a failure (#1066).

When the exclusion delivery-impact guardrail refuses a batch,
``handle_call_tool`` answers with the text of ``refusal_content`` instead of
the tool's output. ``failure_of`` reads that text as a ``refused`` failure,
so a caller that dispatches the call itself — ``rollback_apply``, whose Meta
exclusion reversal is a guarded exclusion surface, among them — does not
mistake a call that never reached a handler for a success. The text the
agent sees is unchanged.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from mureo.analysis.exclusion_impact import estimate_exclusion_impact
from mureo.context.models import ActionLogEntry, StateDocument
from mureo.context.state import read_state_file, write_state_file
from mureo.core.tool_failure import (
    EXCLUSION_REFUSAL_CODE,
    Failure,
    failure_of,
    is_error_result,
)
from mureo.mcp import journal
from mureo.mcp.exclusion_preflight import ExclusionPreflight, refusal_content
from mureo.mcp.server import handle_call_tool
from tests.test_exclusion_impact_preview import (  # noqa: F401 — autouse fixture
    _PLACEMENT_TYPES,
    META_SET,
    _activate_workspace,
    _rec,
    _restore_workspace,
    _site,
)

pytestmark = pytest.mark.unit

_BLOCK_UNMEASURED = "## Guardrails\n\n- block_exclusions_without_impact_data: true\n"
_NO_GUARDRAILS = "# Strategy\n\n## Goals\n\n- grow\n"
_FACETS = {"ad_set_id": "1", "excluded_publisher_categories": ["household"]}


class _FakeMetaClient:
    def __init__(self) -> None:
        self.mutated: list[str] = []

    async def set_excluded_placements(
        self, ad_set_id: str, **facets: Any
    ) -> dict[str, Any]:
        self.mutated.append(ad_set_id)
        return {"ad_set_id": ad_set_id}


def _install_meta_client(monkeypatch: pytest.MonkeyPatch) -> _FakeMetaClient:
    client = _FakeMetaClient()

    async def _client(args: dict[str, Any]) -> Any:
        return client

    monkeypatch.setattr("mureo.mcp._handlers_meta_ads_extended._get_client", _client)
    return client


def _workspace(monkeypatch: pytest.MonkeyPatch, directory: Path, body: str) -> None:
    _activate_workspace(monkeypatch, directory, body)
    monkeypatch.setattr("mureo.mcp.server._load_policy_gates", lambda: ())
    monkeypatch.setattr(journal, "journal_path", lambda: directory / "JOURNAL.jsonl")


@pytest.mark.asyncio
class TestTheGuardrailRefusalIsAFailure:
    async def test_failure_of_reads_the_dispatched_refusal(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        _workspace(monkeypatch, tmp_path, _BLOCK_UNMEASURED)
        client = _install_meta_client(monkeypatch)

        result = await handle_call_tool(META_SET, dict(_FACETS))

        assert client.mutated == []
        assert failure_of(result) == Failure(
            "refused", EXCLUSION_REFUSAL_CODE, result[0].text
        )
        assert EXCLUSION_REFUSAL_CODE == "exclusion_impact_refused"
        assert is_error_result(result)

    async def test_an_allowed_exclusion_is_not_a_failure(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        _workspace(monkeypatch, tmp_path, _NO_GUARDRAILS)
        client = _install_meta_client(monkeypatch)

        result = await handle_call_tool(META_SET, dict(_FACETS))

        assert client.mutated == ["1"]
        assert failure_of(result) is None


class TestTheRefusalTextIsUnchanged:
    def test_without_impact(self) -> None:
        preflight = ExclusionPreflight(tool=META_SET, refusal_reason="r")
        assert refusal_content(preflight)[0].text == (
            "Tool call refused by the exclusion delivery-impact guardrail.\n"
            f"  Tool: {META_SET}\n"
            "  Reason: r\n"
        )

    def test_with_impact(self) -> None:
        impact = estimate_exclusion_impact(
            targets=[_site("big.example")],
            records=[_rec("big.example", 94), _rec("rest.example", 6)],
            attributable_types=_PLACEMENT_TYPES,
            basis="b",
            window_days=30,
        )
        preflight = ExclusionPreflight(tool="t", impact=impact, refusal_reason="r")
        assert refusal_content(preflight)[0].text == (
            "Tool call refused by the exclusion delivery-impact guardrail.\n"
            "  Tool: t\n"
            "  Reason: r\n"
            "  Coverage: measured (basis: b)\n"
            "  Share of the last 30 days removed by this batch: "
            "impressions 94.0%\n"
        )


def _write_exclusion_change(state_file: Path) -> None:
    entry = ActionLogEntry(
        timestamp="2026-04-15T10:00:00",
        action=META_SET,
        platform="meta_ads",
        summary="Cleared publisher-category exclusions",
        reversible_params={"operation": META_SET, "params": dict(_FACETS)},
    )
    write_state_file(state_file, StateDocument(version="2", action_log=(entry,)))


async def _rollback_apply() -> dict[str, Any]:
    result = await handle_call_tool("rollback_apply", {"index": 0, "confirm": True})
    return json.loads(result[0].text)


@pytest.mark.asyncio
class TestRollbackOfAGuardrailRefusedReversal:
    async def test_is_a_failure_and_records_no_rollback(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        _workspace(monkeypatch, tmp_path, _BLOCK_UNMEASURED)
        client = _install_meta_client(monkeypatch)
        _write_exclusion_change(tmp_path / "STATE.json")

        payload = await _rollback_apply()

        assert client.mutated == []
        assert payload["status"] == "error"
        assert payload["error"] == "rollback_dispatch_failed"
        assert payload["detail"].startswith(
            "Tool call refused by the exclusion delivery-impact guardrail.\n"
            f"  Tool: {META_SET}\n"
        )
        log = read_state_file(tmp_path / "STATE.json").action_log
        assert [e.rollback_of for e in log] == [None]

    async def test_a_retry_the_guardrail_allows_succeeds(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        _workspace(monkeypatch, tmp_path, _BLOCK_UNMEASURED)
        client = _install_meta_client(monkeypatch)
        _write_exclusion_change(tmp_path / "STATE.json")
        await _rollback_apply()

        _workspace(monkeypatch, tmp_path, _NO_GUARDRAILS)
        payload = await _rollback_apply()

        assert payload["status"] == "applied"
        assert client.mutated == ["1"]
        log = read_state_file(tmp_path / "STATE.json").action_log
        assert [e.rollback_of for e in log] == [None, 0]
