"""The failure-envelope reader for MCP tool results (#862, #863).

A tool call that fails without raising leaves mureo in one of five shapes:

- the ``API error: <detail>`` text that ``api_error_handler`` stamps on a
  caught exception (:data:`API_ERROR_PREFIX`);
- the ``Tool call refused by policy gate.`` text ``handle_call_tool``
  returns instead of the tool's output when a policy gate denies the call
  (:data:`POLICY_REFUSAL_PREFIX`);
- the ``Tool call refused by the exclusion delivery-impact guardrail.`` text
  it returns instead when the exclusion guardrail refuses an exclusion batch
  (:data:`EXCLUSION_REFUSAL_PREFIX`);
- the :data:`~mureo.core.auth_failure.AUTH_ERROR_STATUS` JSON payload of a
  missing or rejected credential (:mod:`mureo.core.auth_failure`);
- the ``{"status": "refused" | "error", "error": <code>, "detail": <text>}``
  JSON envelope (:data:`FAILURE_STATUSES`).

:func:`failure_of` is the single reader of all five; :func:`is_error_result`
and :func:`is_auth_error_result` are its yes/no forms. They only read
``.text`` off the result items, so nothing here needs the MCP SDK and the
layers below :mod:`mureo.mcp` (rollback, the Amazon bridge) can ask "did this
call fail?" without importing the server.

:func:`exception_text` is the one place a caught exception becomes the text
such an envelope (or a library result) carries. It lives here, not in
:mod:`mureo.mcp`, so the platform packages can use it too (#603, #865).

:func:`failure_payload` builds the ``refused`` / ``error`` envelope as a plain
dict, so those lower layers can also write it without the server. Wrapping a
payload in MCP ``TextContent`` stays in :mod:`mureo.mcp._helpers`
(``_failure_result``, ``_auth_error_result``, ``_json_result``,
``api_error_handler``), because only that layer depends on the MCP SDK; it
re-exports every name defined here, so the two halves keep one vocabulary.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any, NamedTuple

from mureo.core.auth_failure import AUTH_ERROR_STATUS, is_auth_failure_payload

#: The ``status`` words of the JSON failure envelope :func:`_failure_result`
#: writes (#862). ``"refused"``: mureo declined before touching the platform
#: (a preflight, a batch or rollback precondition). ``"error"``: the call
#: could not be evaluated, or the operation it attempted failed.
FAILURE_STATUSES: frozenset[str] = frozenset({"refused", "error"})


# The single prefix ``api_error_handler`` stamps onto a caught-exception
# result. Detectors key off this exact string to recognise "the API call
# failed but was returned as content instead of raised" — kept with the
# reader, as the one source of truth.
API_ERROR_PREFIX = "API error:"

#: The :class:`Failure` ``code`` :func:`failure_of` gives the ``API error:``
#: text envelope, which carries no code of its own.
API_ERROR_CODE = "api_error"

# The first line of the text ``handle_call_tool`` returns instead of the
# tool's output when a policy gate denies the call
# (:func:`mureo.mcp._result_decorations._refuse_text_content` builds it from
# this). Kept with the reader, as the one source of truth, so the writer and
# :func:`failure_of` cannot drift apart (#1066).
POLICY_REFUSAL_PREFIX = "Tool call refused by policy gate."

#: The :class:`Failure` ``code`` :func:`failure_of` gives the policy-gate
#: refusal text, which carries no code of its own.
POLICY_REFUSAL_CODE = "policy_refused"

# The first line of the text ``handle_call_tool`` returns instead of the
# tool's output when the exclusion delivery-impact guardrail refuses an
# exclusion batch (:func:`mureo.mcp.exclusion_preflight.refusal_content`
# builds it from this). Kept with the reader for the same reason as
# :data:`POLICY_REFUSAL_PREFIX` (#1066).
EXCLUSION_REFUSAL_PREFIX = (
    "Tool call refused by the exclusion delivery-impact guardrail."
)

#: The :class:`Failure` ``code`` :func:`failure_of` gives the exclusion
#: guardrail's refusal text, which carries no code of its own.
EXCLUSION_REFUSAL_CODE = "exclusion_impact_refused"

# The refusals written as text rather than as the JSON envelope, each with
# the code :func:`failure_of` reads it as. All are ``refused``: the call was
# stopped before any handler ran.
_TEXT_REFUSALS: tuple[tuple[str, str], ...] = (
    (POLICY_REFUSAL_PREFIX, POLICY_REFUSAL_CODE),
    (EXCLUSION_REFUSAL_PREFIX, EXCLUSION_REFUSAL_CODE),
)


def is_auth_error_result(result: list[Any] | None) -> bool:
    """True if ``result`` is the :data:`AUTH_ERROR_STATUS` envelope (#580)."""
    if not result:
        return False
    text = getattr(result[0], "text", "")
    if not isinstance(text, str) or AUTH_ERROR_STATUS not in text:
        return False
    try:
        return is_auth_failure_payload(json.loads(text))
    except ValueError:
        return False


class Failure(NamedTuple):
    """What :func:`failure_of` read out of a failure envelope."""

    #: ``"error"`` | ``"refused"`` | ``"auth_error"``.
    status: str
    #: The envelope's ``error``; the ``auth_cause`` for an auth failure;
    #: :data:`API_ERROR_CODE` for the ``API error:`` text envelope;
    #: :data:`POLICY_REFUSAL_CODE` / :data:`EXCLUSION_REFUSAL_CODE` for the
    #: policy-gate / exclusion-guardrail refusal text.
    code: str
    #: The envelope's ``detail``; the full text for a text envelope.
    detail: str


def failure_of(result: list[Any] | None) -> Failure | None:
    """Read the failure envelope out of ``result``, or ``None`` for a success.

    The one spelling of "this result is a failure" (#862). Five envelopes
    count: the ``API error:`` text of :func:`api_error_handler`, the two
    refusal texts of :data:`_TEXT_REFUSALS` (the policy gate's and the
    exclusion guardrail's, read as ``refused`` with their code, #1066), the
    :data:`AUTH_ERROR_STATUS` JSON of :func:`_auth_error_result`, and the
    ``refused`` / ``error`` JSON of :func:`_failure_result`. A text counts
    only as the start of the first item's text. Anything else — plain text,
    a list, a success payload whose ``status`` is a state word (``"ok"``,
    ``"open"``, ``"capability_not_available"``) — is not a failure. Never raises.
    """
    if not result:
        return None
    text = getattr(result[0], "text", "")
    if not isinstance(text, str):
        return None
    if text.startswith(API_ERROR_PREFIX):
        return Failure("error", API_ERROR_CODE, text)
    for prefix, refusal_code in _TEXT_REFUSALS:
        if text.startswith(prefix):
            return Failure("refused", refusal_code, text)
    # Cheap pre-check: every JSON failure envelope is an object that carries
    # an ``error`` key or is the auth envelope, so a success body without
    # either is never parsed.
    if not text.lstrip().startswith("{"):
        return None
    if '"error"' not in text and AUTH_ERROR_STATUS not in text:
        return None
    try:
        payload = json.loads(text)
    except (ValueError, RecursionError):  # malformed, or nested past the limit
        return None
    if not isinstance(payload, dict):
        return None
    if is_auth_failure_payload(payload):
        return Failure(
            AUTH_ERROR_STATUS,
            str(payload.get("auth_cause") or ""),
            str(payload.get("detail") or ""),
        )
    status, code = payload.get("status"), payload.get("error")
    # ``isinstance`` first: an unhashable ``status`` must not reach ``in``.
    if not isinstance(status, str) or status not in FAILURE_STATUSES:
        return None
    if not isinstance(code, str):
        return None
    return Failure(status, code, str(payload.get("detail") or ""))


def failure_payload(
    code: str, detail: str, /, *, refused: bool = False, **fields: Any
) -> dict[str, Any]:
    """The ``refused`` / ``error`` JSON envelope as a dict (#862).

    ``status`` is ``"refused"`` when mureo declined before touching the
    platform and ``"error"`` otherwise; ``code`` is a stable snake_case
    identifier an agent can branch on, ``detail`` the operator-readable text.
    ``fields`` ride along beside the envelope (``findings``, ``plan`` ...) and
    never override it. :func:`failure_of` is the reader; keep the two in step.
    """
    return {
        **fields,
        "status": "refused" if refused else "error",
        "error": code,
        "detail": detail,
    }


def is_error_result(result: list[Any] | None) -> bool:
    """True if ``result`` is an :func:`api_error_handler` error envelope.

    An ``api_error_handler``-wrapped mutation turns an API-level failure into
    an ``"API error: ..."`` TextContent instead of raising. Detecting it lets
    the dispatch paths skip recording an ``action_log`` entry for a mutation
    that did not actually change platform state. Shared by the native
    (:mod:`mureo.mcp.native_reversal`) and plugin (:mod:`mureo.mcp.server`)
    promotion paths so both skip the identical envelope.

    The auth-failure envelope counts too: a mutation refused for a missing
    or rejected credential never reached the platform either, and recording
    it would put a change that did not happen into ``action_log`` — with an
    ``observation_due`` and a reversal plan for it (#580).

    So does the ``refused`` / ``error`` JSON envelope of
    :func:`_failure_result`: a handler that returns it changed nothing
    either (#862), and neither did a call a policy gate or the exclusion
    guardrail refused, which never reached a handler (#1066).
    :func:`failure_of` is the one reader of all five.
    """
    return failure_of(result) is not None


def exception_text(exc: BaseException) -> str:
    """Turn a caught exception into text an operator may safely see.

    The ONE place a caught exception becomes operator-visible text, because
    ``str(exc)`` is not safe for every exception mureo catches.
    ``GoogleAdsException`` does not curate its ``__str__``: formatting it
    prints the underlying ``grpc.Call`` repr, which carries
    ``debug_error_string()`` and with it the request metadata — the
    developer token and the ``authorization`` header. The curated text is
    the server-side ``failure.errors[0].message`` (#603). The mutation
    paths learned that in #603; every read path returned ``str(exc)``, and
    since #758 that text is also copied into the journal.

    Duck-typed on ``failure.errors`` rather than imported from
    :mod:`mureo.google_ads.client`, like
    :func:`mureo.core.auth_failure._is_google_ads_auth_failure`: this module
    is shared by every platform and must not depend on the Google client.
    """
    errors = getattr(getattr(exc, "failure", None), "errors", None)
    if isinstance(errors, Iterable):
        # A platform-shaped failure: ``str(exc)`` is off limits even when the
        # curated message is missing, so an empty ``errors`` costs the detail,
        # never the credential.
        for error in errors:
            message = str(getattr(error, "message", "") or "")
            if message:
                return message
        return type(exc).__name__
    # Every other exception mureo catches already curates its own message,
    # so the operator-facing text stays exactly what it was; only an empty
    # message falls back to the type name so the envelope is never blank.
    return str(exc) or type(exc).__name__
