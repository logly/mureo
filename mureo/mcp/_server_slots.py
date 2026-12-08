"""Callables mureo.mcp.server publishes at load for the modules below it.

Same discipline as :mod:`mureo.mcp._plugin_tables` (#879): the server
fills these at import, so a module below it imports this module at top
level instead of reaching back up into the half-initialised server.
Reloading the server re-publishes them.

Four slots, one per module that used to import ``server`` (#879, #1064):

- :data:`tool_families` — the journal hook's family classification
  (:func:`mureo.mcp._journal_hook.tool_family`).
- :data:`dispatcher` — the call-tool dispatcher ``rollback_apply`` re-enters
  (:func:`mureo.mcp._handlers_rollback._get_dispatcher`).
- :data:`policy_evaluator` — the policy gates the automatic observation
  closure asks before it writes
  (:func:`mureo.mcp._auto_evaluation_hook._policy_denial`).
- :data:`call_checks` — the injected-parameter sets and the schema check
  the stored-call checks share with dispatch (:mod:`mureo.mcp.tool_checks`).
  ``tool_checks`` imported the server at top level, so a provider module
  importing it was loaded by discovery while half-initialised (#1064).

Each slot is ``None`` until ``server`` has finished loading. A reader gets it
through the matching ``require_*`` function, which raises rather than
falling back: a reader that ran without the server would classify, dispatch,
gate or check against nothing, and that has to be loud.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from typing import Any, TypeVar

from mureo.core.policy import PolicyDecision

#: ``(tool names, family label)`` pairs, in ``server._dispatch_tool`` order.
ToolFamilies = Callable[[], Sequence[tuple[frozenset[str], str]]]
#: ``server.handle_call_tool``'s signature.
Dispatcher = Callable[[str, dict[str, Any]], Awaitable[list[Any]]]
#: ``server._evaluate_policy_gates``'s signature: the first deny, else ``None``.
PolicyEvaluator = Callable[[str, dict[str, Any]], PolicyDecision | None]

#: ``(server._REASON_TOOLS, server._OPS_TOOLS, server._validate_tool_input)``
#: as the server holds them when called: the tools served with ``reason``, the
#: tools in ops-history scope, and the ``inputSchema`` check.
CallChecks = Callable[
    [],
    tuple[frozenset[str], frozenset[str], Callable[[str, dict[str, Any]], None]],
]

#: Filled by ``server`` at the end of its load.
tool_families: ToolFamilies | None = None
#: Filled by ``server`` at the end of its load.
dispatcher: Dispatcher | None = None
#: Filled by ``server`` at the end of its load.
policy_evaluator: PolicyEvaluator | None = None
#: Filled by ``server`` at the end of its load.
call_checks: CallChecks | None = None

_SlotT = TypeVar("_SlotT")


def _require(slot_value: _SlotT | None, name: str) -> _SlotT:
    """Return ``slot_value``, or raise when ``server`` has not filled it."""
    if slot_value is None:
        raise RuntimeError(
            f"mureo.mcp.server has not been loaded; {name} is unset "
            "(import mureo.mcp.server first)"
        )
    return slot_value


def require_tool_families() -> ToolFamilies:
    """The published family view. Raises ``RuntimeError`` when unset."""
    return _require(tool_families, "tool_families")


def require_dispatcher() -> Dispatcher:
    """The published dispatcher. Raises ``RuntimeError`` when unset."""
    return _require(dispatcher, "dispatcher")


def require_policy_evaluator() -> PolicyEvaluator:
    """The published policy evaluator. Raises ``RuntimeError`` when unset."""
    return _require(policy_evaluator, "policy_evaluator")


def require_call_checks() -> CallChecks:
    """The published dispatch checks. Raises ``RuntimeError`` when unset."""
    return _require(call_checks, "call_checks")
