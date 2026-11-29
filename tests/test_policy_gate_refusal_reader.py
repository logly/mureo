"""A policy-gate refusal reads as a failure (#1066).

``handle_call_tool`` answers a call a gate denied with the refusal text of
``_refuse_text_content``. ``failure_of`` reads that text as a ``refused``
failure, so a caller that dispatches a call and then asks "did this fail?"
— the rollback executor among them — does not mistake a call that never
reached a handler for a success. The text the agent sees is unchanged.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from mcp.types import TextContent

from mureo.context.models import ActionLogEntry, StateDocument
from mureo.context.state import read_state_file, write_state_file
from mureo.core.policy import PolicyDecision, PolicyGate
from mureo.core.runtime_context import reset_runtime_context
from mureo.core.tool_failure import (
    POLICY_REFUSAL_CODE,
    Failure,
    failure_of,
    is_error_result,
)
from mureo.mcp import journal
from mureo.mcp.server import handle_call_tool

pytestmark = [pytest.mark.unit, pytest.mark.asyncio]

_REVERSAL_TOOL = "google_ads_budget_update"
_DENIAL_REASON = "budget changes are frozen this week"


def _deny_tool(tool: str, reason: str) -> MagicMock:
    """A gate that denies ``tool`` and allows every other call."""
    gate = MagicMock(spec=PolicyGate)
    gate.evaluate.side_effect = lambda name, _args: (
        PolicyDecision(allowed=False, reason=reason)
        if name == tool
        else PolicyDecision(allowed=True)
    )
    return gate


async def _denied_call(reason: str) -> list[Any]:
    gate = _deny_tool("rollback_plan_get", reason)
    handler = AsyncMock()
    with (
        patch("mureo.mcp.server._load_policy_gates", return_value=(gate,)),
        patch("mureo.mcp.server.handle_rollback_tool", new=handler),
    ):
        result = await handle_call_tool("rollback_plan_get", {"index": 0})
    handler.assert_not_awaited()
    return result


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A cwd workspace with its own journal and no inherited runtime context."""
    monkeypatch.setattr(journal, "journal_path", lambda: tmp_path / "JOURNAL.jsonl")
    monkeypatch.chdir(tmp_path)
    reset_runtime_context()
    try:
        yield tmp_path
    finally:
        reset_runtime_context()


class TestTheGateRefusalIsAFailure:
    async def test_failure_of_reads_the_dispatched_refusal(self) -> None:
        result = await _denied_call("read-only mode is active")
        assert failure_of(result) == Failure(
            "refused", POLICY_REFUSAL_CODE, result[0].text
        )
        assert POLICY_REFUSAL_CODE == "policy_refused"
        assert is_error_result(result)

    async def test_an_allowed_call_is_not_a_failure(self) -> None:
        handler = AsyncMock(return_value=[TextContent(type="text", text="plan")])
        with (
            patch("mureo.mcp.server._load_policy_gates", return_value=()),
            patch("mureo.mcp.server.handle_rollback_tool", new=handler),
        ):
            result = await handle_call_tool("rollback_plan_get", {"index": 0})
        assert failure_of(result) is None
        assert not is_error_result(result)


class TestTheRefusalTextIsUnchanged:
    async def test_with_a_reason(self) -> None:
        result = await _denied_call("  read-only mode is active ")
        assert len(result) == 1
        assert result[0].text == (
            "Tool call refused by policy gate.\n"
            "  Tool: rollback_plan_get\n"
            "  Reason: read-only mode is active\n"
        )

    @pytest.mark.parametrize("reason", ["", "   "])
    async def test_without_a_reason(self, reason: str) -> None:
        result = await _denied_call(reason)
        assert result[0].text == (
            "Tool call refused by policy gate.\n"
            "  Tool: rollback_plan_get\n"
            "  Reason: (no reason provided by the policy gate)\n"
        )


def _write_budget_change(state_file: Path) -> None:
    entry = ActionLogEntry(
        timestamp="2026-04-15T10:00:00",
        action=_REVERSAL_TOOL,
        platform="google_ads",
        campaign_id="100",
        summary="Increased budget for traffic test",
        reversible_params={
            "operation": _REVERSAL_TOOL,
            "params": {"budget_id": "B1", "amount": 5000},
        },
    )
    write_state_file(state_file, StateDocument(version="2", action_log=(entry,)))


async def _rollback_apply(gates: tuple[Any, ...], handler: AsyncMock) -> list[Any]:
    with (
        patch("mureo.mcp.server._load_policy_gates", return_value=gates),
        patch("mureo.mcp.server.handle_google_ads_tool", new=handler),
    ):
        return await handle_call_tool("rollback_apply", {"index": 0, "confirm": True})


class TestRollbackOfAGateDeniedReversal:
    async def test_is_a_failure_and_records_no_rollback(self, workspace: Path) -> None:
        state_file = workspace / "STATE.json"
        _write_budget_change(state_file)
        handler = AsyncMock()

        result = await _rollback_apply(
            (_deny_tool(_REVERSAL_TOOL, _DENIAL_REASON),), handler
        )

        handler.assert_not_awaited()
        payload = json.loads(result[0].text)
        assert payload["status"] == "error"
        assert payload["error"] == "rollback_dispatch_failed"
        assert payload["detail"] == (
            "Tool call refused by policy gate.\n"
            f"  Tool: {_REVERSAL_TOOL}\n"
            f"  Reason: {_DENIAL_REASON}\n"
        )
        assert payload["dispatched_tool"] == _REVERSAL_TOOL
        assert payload["rollback_of"] == 0
        log = read_state_file(state_file).action_log
        assert [e.rollback_of for e in log] == [None]

    async def test_a_retry_the_gate_allows_succeeds(self, workspace: Path) -> None:
        state_file = workspace / "STATE.json"
        _write_budget_change(state_file)
        await _rollback_apply(
            (_deny_tool(_REVERSAL_TOOL, _DENIAL_REASON),), AsyncMock()
        )

        handler = AsyncMock(
            return_value=[TextContent(type="text", text='{"budget_id": "B1"}')]
        )
        result = await _rollback_apply((), handler)

        handler.assert_awaited_once()
        payload = json.loads(result[0].text)
        assert payload["status"] == "applied"
        log = read_state_file(state_file).action_log
        assert [e.rollback_of for e in log] == [None, 0]
