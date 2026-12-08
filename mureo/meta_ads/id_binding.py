"""Bind the object ids a Meta call names to the run's ad-account allow-list (#1068).

``resolve_account_id`` binds the ``account_id`` a call names to the active
client's allow-list. An object id is an address of its own: the client puts
it into the request path (``/{campaign_id}``, ``/{catalog_id}``,
``/{form_id}`` …), so it is confirmed separately. In a run that has an
allow-list, :func:`verify_ids` reads each id named by a top-level argument
in :data:`ID_ARGUMENTS` once, through the client's own request method, and
refuses the call unless the read shows an object of the expected kind (a
field only that kind has) owned by an allowed ad account or by the business
of one. Catalogs, products and ``business_id`` are bound to the business; a
pixel, an Instagram account or a split test names no owning ad account
itself and must be listed under an allowed one (``adspixels``, the Instagram
edges, ``ad_studies``).

A page is not owned by an ad account. It is confirmed when the business that
owns it is the business of an allowed account, when an allowed account lists
it under ``promote_pages`` (pages already promoted from that account), or
when an allowed account's business lists it under ``client_pages`` (a page
another business owns and shares with it); those are the only relations the
platform exposes between a page and an ad account. A page no business
portfolio owns has none of them, so for it the kind check is all there is. A
lead form belongs to a page: its read names the page, and that page must
pass the same confirmation. A video's read names no owner; it is confirmed
when an allowed account's video library (``advideos``) lists it, asked with
an id filter so one request answers.

The platform answers both a dead token and a token that may not read one
object with the error type the client raises as ``PlatformAuthError``. On
that error the credential is probed once (``/me``): if the probe also fails,
the original ``PlatformAuthError`` is raised unchanged, nothing is sent, and
the caller keeps the signal that the credential needs attention; if the
probe succeeds, the read was refused for that object and the call is
refused. Every other failed read is a refusal.

What is not walked, and why:

- :data:`UNCHECKED_ID_ARGUMENTS` lists the id-like arguments that are not
  verified, each with its reason. Those that are platform object ids
  (:data:`FORMAT_CHECKED_ID_ARGUMENTS`) must still be digit-only ids, so
  their value cannot alter a request path.
- Catalogs and products stay bound to the business, not to one ad account:
  the platform exposes no relation between a catalog and a single ad
  account, only between a catalog and a business.
- Ids nested inside object arguments (``promoted_object``, ``targeting``, …)
  are values of a request addressed to the allowed ad account and are not
  walked.

Only positive results are cached (bounded, oldest entry dropped first), so a
refused id is asked again on the next call. Nothing here imports
``mureo.mcp``.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable, Collection, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from mureo.core.account_scope import (
    canonical_meta_account_id,
    normalize_meta_account_id,
)
from mureo.core.auth_failure import PlatformAuthError
from mureo.meta_ads._page_posts import own_post_id

if TYPE_CHECKING:
    from mureo.meta_ads.client import MetaAdsApiClient

logger = logging.getLogger(__name__)

#: Pages read from one account listing before the id is refused as not found.
LISTING_PAGE_CAP = 10
#: Rows asked for per listing page.
LISTING_PAGE_SIZE = 100
#: Positive results kept; the oldest entry is dropped when full.
CACHE_MAX_ENTRIES = 1024

_REFUSED = (
    "{name} {value!r} could not be confirmed as an object of this client's "
    "configured ad accounts and was refused."
)


class IdBindingRefused(ValueError):  # noqa: N818
    """An object id that could not be confirmed under the allow-list.

    A ``ValueError``, so it leaves a tool handler the way the out-of-list
    ``account_id`` refusal does. The name says the condition, a refusal.
    """


@dataclass(frozen=True)
class _Rule:
    """How one id argument is confirmed.

    ``fields``: the per-id read, or ``None`` when the owner is checked
    without one. ``kind_key``: a key only the expected kind carries in that
    read. ``owner``: the name of the owner check in ``_OWNER_CHECKS``.
    """

    fields: str | None
    kind_key: str | None
    owner: str


_AUDIENCE = _Rule("account_id,subtype", "subtype", "account")
#: ``fan_count`` is a field only a page carries: an ad account or a business
#: read rejects it. ``business`` is absent when no business portfolio owns
#: the page.
_PAGE = _Rule("fan_count,business{id}", "fan_count", "page")

ID_ARGUMENTS: Mapping[str, _Rule] = {
    "campaign_id": _Rule("account_id,objective", "objective", "account"),
    "ad_set_id": _Rule("account_id,billing_event", "billing_event", "account"),
    "ad_id": _Rule("account_id,adset_id", "adset_id", "account"),
    "audience_id": _AUDIENCE,
    "source_audience_id": _AUDIENCE,
    "rule_id": _Rule("account_id,evaluation_spec", "evaluation_spec", "account"),
    "creative_id": _Rule("account_id", None, "account"),
    "catalog_id": _Rule("vertical,business{id}", "vertical", "catalog"),
    "product_id": _Rule(
        "retailer_id,product_catalog{id,business{id}}", "retailer_id", "product"
    ),
    "study_id": _Rule("type", "type", "study"),
    "business_id": _Rule(None, None, "business"),
    "pixel_id": _Rule(None, None, "pixel"),
    "ig_user_id": _Rule(None, None, "instagram"),
    "page_id": _PAGE,
    "form_id": _Rule("questions,page{id}", "questions", "form"),
    "video_id": _Rule(None, None, "video"),
}

_PASSED_AS_VALUE = (
    "passed as a value inside a request addressed to the allowed ad account, "
    "where the platform validates it; its format is checked."
)

UNCHECKED_ID_ARGUMENTS: Mapping[str, str] = {
    "cover_video_id": _PASSED_AS_VALUE,
    "media_id": _PASSED_AS_VALUE,
    "post_id": _PASSED_AS_VALUE,
    "product_ids": _PASSED_AS_VALUE,
    "excluded_publisher_list_ids": (
        "a value of a request addressed to the ad set, which is itself "
        "confirmed; its format is checked."
    ),
    "account_id": "bound to the allow-list by resolve_account_id.",
    "decision_id": "not a platform object id; it names a local decision record.",
    "retailer_id": "the advertiser's own product key, not a platform object id.",
    "content_ids": "the advertiser's own content keys sent with an event.",
}

#: Unconfirmed arguments that are platform object ids, so the value must be a
#: digit-only id that cannot alter a request. ``post_id`` and ``media_id``
#: are joined by the client to the page or Instagram account id itself
#: (``<owner>_<id>``). A ``post_id`` may also come in the
#: ``<page_id>_<post_id>`` form the page's post listing returns, for the
#: call's own ``page_id``; then its post part is checked (#1071), and the
#: ``page_id`` itself is confirmed.
FORMAT_CHECKED_ID_ARGUMENTS: frozenset[str] = frozenset(
    {
        "cover_video_id",
        "media_id",
        "post_id",
        "product_ids",
        "excluded_publisher_list_ids",
    }
)
#: The format-checked arguments whose tool schema declares an array.
_LIST_ID_ARGUMENTS = frozenset({"product_ids", "excluded_publisher_list_ids"})

_INSTAGRAM_EDGES = ("instagram_accounts", "connected_instagram_accounts")

_cache: dict[tuple[Any, ...], str] = {}


def clear_id_binding_cache() -> None:
    """Forget every confirmed result (used by tests)."""
    _cache.clear()


def _remember(key: tuple[Any, ...], value: str) -> None:
    if key not in _cache and len(_cache) >= CACHE_MAX_ENTRIES:
        _cache.pop(next(iter(_cache)))
    _cache[key] = value


def _numeric(value: Any) -> str | None:
    """The id as a digit string, or ``None`` when it is not a numeric id."""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    text = str(value)
    return text if text.isascii() and text.isdigit() else None


def _is_empty(value: Any) -> bool:
    return value is None or (isinstance(value, str) and len(value) == 0)


def _digits_or_refuse(name: str, value: Any) -> str:
    digits = _numeric(value)
    if digits is None:
        raise IdBindingRefused(f"{name} must be a numeric id.")
    return digits


def _check_formats(arguments: Mapping[str, Any]) -> None:
    """Refuse a format-checked argument that is not a digit-only id.

    A list argument is checked element by element; any other value,
    including a list given to a single-value argument, must itself be one.
    """
    for name in sorted(FORMAT_CHECKED_ID_ARGUMENTS):
        value = arguments.get(name)
        if _is_empty(value):
            continue
        page_id = arguments.get("page_id")
        if name == "post_id" and isinstance(value, str) and not _is_empty(page_id):
            try:
                value = own_post_id(str(page_id), value)
            except ValueError as exc:
                raise IdBindingRefused(str(exc)) from None
        items = (
            value if name in _LIST_ID_ARGUMENTS and isinstance(value, list) else [value]
        )
        for item in items:
            _digits_or_refuse(name, item)


def _collect(arguments: Mapping[str, Any]) -> list[tuple[str, Any, str]]:
    """``(name, value, digits)`` for every listed id, form-checked up front.

    Every value is checked before any read, so a malformed id costs no
    request even when a well-formed one precedes it. A confirmed argument
    takes one id: a list, tuple or mapping is refused as malformed, not
    read element by element.
    """
    _check_formats(arguments)
    pending: list[tuple[str, Any, str]] = []
    for name in ID_ARGUMENTS:
        value = arguments.get(name)
        if not _is_empty(value):
            pending.append((name, value, _digits_or_refuse(name, value)))
    return pending


def _ref_id(ref: Any) -> str | None:
    """The ``id`` of a nested ``{"id": …}`` reference, when there is one."""
    if not isinstance(ref, Mapping):
        return None
    return _numeric(ref.get("id"))


async def _read(client: MetaAdsApiClient, path: str, fields: str) -> Any:
    return await client._get(path, {"fields": fields})


async def _account_business(client: MetaAdsApiClient, account: str) -> str | None:
    """The business id of an allowed ad account; ``None`` when it has none."""
    key = ("business", account)
    if key in _cache:
        return _cache[key]
    body = await _read(client, f"/{canonical_meta_account_id(account)}", "business")
    business = _ref_id(body.get("business")) if isinstance(body, Mapping) else None
    if business is not None:
        _remember(key, business)
    return business


async def _allowed_businesses(
    client: MetaAdsApiClient, allowed: frozenset[str]
) -> list[str]:
    businesses: list[str] = []
    for account in sorted(allowed):
        business = await _account_business(client, account)
        if business is not None and business not in businesses:
            businesses.append(business)
    return businesses


async def _is_allowed_business(
    client: MetaAdsApiClient, business: str | None, allowed: frozenset[str]
) -> bool:
    """True when ``business`` is the business of an allowed account.

    Accounts are asked in order and the first match wins, so a later
    account's read is not needed once an earlier one matches.
    """
    if business is None:
        return False
    for account in sorted(allowed):
        if await _account_business(client, account) == business:
            return True
    return False


def _next_cursor(body: Mapping[str, Any]) -> str | None:
    paging = body.get("paging")
    if not isinstance(paging, Mapping) or not paging.get("next"):
        return None
    cursors = paging.get("cursors")
    after = cursors.get("after") if isinstance(cursors, Mapping) else None
    return after if isinstance(after, str) and after else None


async def _listing_contains(
    client: MetaAdsApiClient, path: str, target: str, *, id_filter: bool = False
) -> bool:
    """Whether ``target`` is listed under ``path``, within the page cap.

    The cursor walk follows the ``paging.next`` / ``cursors.after`` shape
    the insights reader uses, but does not call
    ``MetaAdsApiClient._get_all_insights``: that reader collects every page,
    while this walk stops at the first page that lists the id and is bounded
    by :data:`LISTING_PAGE_CAP`.

    ``id_filter`` asks the edge for ``target`` alone (``filtering`` on
    ``id``), for an edge too long to walk. Membership is still each row's id
    compared with ``target``, so an edge that ignored the filter can only
    fail to confirm, never confirm another id.
    """
    params: dict[str, Any] = {"fields": "id", "limit": LISTING_PAGE_SIZE}
    if id_filter:
        params["filtering"] = json.dumps(
            [{"field": "id", "operator": "IN", "value": [target]}]
        )
    for _ in range(LISTING_PAGE_CAP):
        body = await client._get(path, params)
        if not isinstance(body, Mapping):
            return False
        rows = body.get("data")
        if isinstance(rows, list) and any(
            isinstance(row, Mapping) and _numeric(row.get("id")) == target
            for row in rows
        ):
            return True
        after = _next_cursor(body)
        if after is None:
            return False
        params = {**params, "after": after}
    return False


async def _listed(
    client: MetaAdsApiClient,
    owner_path: str,
    edge: str,
    target: str,
    *,
    id_filter: bool = False,
) -> bool:
    """A cached listing membership under ``/{owner_path}/{edge}``."""
    key = ("listing", owner_path, edge, target)
    if key in _cache:
        return True
    if not await _listing_contains(
        client, f"/{owner_path}/{edge}", target, id_filter=id_filter
    ):
        return False
    _remember(key, "")
    return True


async def _listed_under_allowed(
    client: MetaAdsApiClient,
    edges: tuple[str, ...],
    obj_id: str,
    allowed: frozenset[str],
    *,
    id_filter: bool = False,
) -> bool:
    """True when an allowed ad account lists ``obj_id`` under one of ``edges``."""
    for account in sorted(allowed):
        path = canonical_meta_account_id(account)
        for edge in edges:
            if await _listed(client, path, edge, obj_id, id_filter=id_filter):
                return True
    return False


async def _catalog_owned(
    client: MetaAdsApiClient, catalog: str, business_ref: Any, allowed: frozenset[str]
) -> bool:
    """Owned by an allowed account's business, or shared with it as a client."""
    if await _is_allowed_business(client, _ref_id(business_ref), allowed):
        return True
    for business in await _allowed_businesses(client, allowed):
        if await _listed(client, business, "client_product_catalogs", catalog):
            return True
    return False


async def _page_bound(
    client: MetaAdsApiClient,
    page: str,
    body: Mapping[str, Any],
    allowed: frozenset[str],
) -> bool:
    """Owned by an allowed account's business, promoted from an allowed
    account, or shared with an allowed account's business as a client page.

    A page no business portfolio owns (no ``business`` key) is confirmed on
    its kind alone: the platform exposes no relation between such a page and
    an ad account to bind it with. A ``business`` key without a numeric id is
    malformed and refused, never read as "no business".

    The allowed accounts' businesses are read once and serve both the owner
    comparison and the ``client_pages`` walk, so an account without a
    business (never cached) costs one read per call, not two.
    """
    if "business" not in body:
        return True
    owner = _ref_id(body.get("business"))
    if owner is None:
        return False
    businesses = await _allowed_businesses(client, allowed)
    if owner in businesses:
        return True
    if await _listed_under_allowed(client, ("promote_pages",), page, allowed):
        return True
    for business in businesses:
        if await _listed(client, business, "client_pages", page):
            return True
    return False


async def _owner_account(
    client: MetaAdsApiClient,
    obj_id: str,
    body: Mapping[str, Any],
    allowed: frozenset[str],
) -> bool:
    owner = body.get("account_id")
    if not isinstance(owner, (str, int)) or isinstance(owner, bool):
        return False
    return normalize_meta_account_id(str(owner)) in allowed


async def _owner_catalog(
    client: MetaAdsApiClient,
    obj_id: str,
    body: Mapping[str, Any],
    allowed: frozenset[str],
) -> bool:
    return await _catalog_owned(client, obj_id, body.get("business"), allowed)


async def _owner_product(
    client: MetaAdsApiClient,
    obj_id: str,
    body: Mapping[str, Any],
    allowed: frozenset[str],
) -> bool:
    catalog = body.get("product_catalog")
    catalog_id = _ref_id(catalog)
    if catalog_id is None or not isinstance(catalog, Mapping):
        return False
    return await _catalog_owned(client, catalog_id, catalog.get("business"), allowed)


async def _owner_study(
    client: MetaAdsApiClient,
    obj_id: str,
    body: Mapping[str, Any],
    allowed: frozenset[str],
) -> bool:
    """Listed under an allowed account's ``ad_studies``.

    A split test's read carries no ad-account or business field; the
    split-test client creates and lists split tests under the ad account
    (``/{ad_account_id}/ad_studies``), so that listing ties one to an account.
    """
    return await _listed_under_allowed(client, ("ad_studies",), obj_id, allowed)


async def _owner_business(
    client: MetaAdsApiClient,
    obj_id: str,
    body: Mapping[str, Any],
    allowed: frozenset[str],
) -> bool:
    return await _is_allowed_business(client, obj_id, allowed)


async def _owner_pixel(
    client: MetaAdsApiClient,
    obj_id: str,
    body: Mapping[str, Any],
    allowed: frozenset[str],
) -> bool:
    return await _listed_under_allowed(client, ("adspixels",), obj_id, allowed)


async def _owner_instagram(
    client: MetaAdsApiClient,
    obj_id: str,
    body: Mapping[str, Any],
    allowed: frozenset[str],
) -> bool:
    return await _listed_under_allowed(client, _INSTAGRAM_EDGES, obj_id, allowed)


async def _owner_page(
    client: MetaAdsApiClient,
    obj_id: str,
    body: Mapping[str, Any],
    allowed: frozenset[str],
) -> bool:
    return await _page_bound(client, obj_id, body, allowed)


async def _owner_form(
    client: MetaAdsApiClient,
    obj_id: str,
    body: Mapping[str, Any],
    allowed: frozenset[str],
) -> bool:
    """The form's page passes the page rule (read, kind and owner).

    A lead form belongs to a page, not to an ad account, so the page it
    names is what ties it to the allow-list.
    """
    page = _ref_id(body.get("page"))
    if page is None:
        return False
    return await _confirm(client, _PAGE, page, allowed)


async def _owner_video(
    client: MetaAdsApiClient,
    obj_id: str,
    body: Mapping[str, Any],
    allowed: frozenset[str],
) -> bool:
    """Listed in an allowed account's video library (``advideos``).

    A video's read names no owner. The library can be long, so it is asked
    for this id alone.
    """
    return await _listed_under_allowed(
        client, ("advideos",), obj_id, allowed, id_filter=True
    )


_OwnerCheck = Callable[
    ["MetaAdsApiClient", str, Mapping[str, Any], frozenset[str]], Awaitable[bool]
]

_OWNER_CHECKS: Mapping[str, _OwnerCheck] = {
    "account": _owner_account,
    "catalog": _owner_catalog,
    "product": _owner_product,
    "study": _owner_study,
    "business": _owner_business,
    "pixel": _owner_pixel,
    "instagram": _owner_instagram,
    "page": _owner_page,
    "form": _owner_form,
    "video": _owner_video,
}


async def _confirm(
    client: MetaAdsApiClient, rule: _Rule, obj_id: str, allowed: frozenset[str]
) -> bool:
    """Apply ``rule`` to ``obj_id``: the kind key first, then the owner."""
    body: Mapping[str, Any] = {}
    if rule.fields is not None:
        read = await _read(client, f"/{obj_id}", rule.fields)
        if not isinstance(read, Mapping):
            return False
        if rule.kind_key is not None and rule.kind_key not in read:
            return False
        body = read
    return await _OWNER_CHECKS[rule.owner](client, obj_id, body, allowed)


async def _credential_works(client: MetaAdsApiClient) -> bool:
    """Whether the client's credential can still read its own user.

    The platform reports an object the token may not read and a dead token
    with the same error type, which the client raises as
    ``PlatformAuthError``. Telling an operator to re-authorize a healthy
    account is the failure this avoids: when this read succeeds, the
    earlier failure was about the object, not the credential.
    """
    try:
        await client._get("/me", {"fields": "id"})
    except Exception:  # noqa: BLE001 — any failure leaves the credential in doubt
        return False
    return True


async def _verify_one(
    client: MetaAdsApiClient,
    name: str,
    value: Any,
    obj_id: str,
    allowed: frozenset[str],
) -> None:
    rule = ID_ARGUMENTS[name]
    # A confirmation is a fact about the object (its kind and owner), not
    # about the credential that read it, so the key carries the allow-list
    # and not the token.
    key = ("id", tuple(sorted(allowed)), rule, obj_id)
    if key in _cache:
        return
    try:
        confirmed = await _confirm(client, rule, obj_id, allowed)
    except PlatformAuthError:
        if not await _credential_works(client):
            raise
        logger.warning("could not confirm %s under the allow-list (refused)", name)
        confirmed = False
    except Exception as exc:  # noqa: BLE001 — any other failed read is a refusal
        logger.warning(
            "could not confirm %s under the allow-list (%s)", name, type(exc).__name__
        )
        confirmed = False
    if not confirmed:
        raise IdBindingRefused(_REFUSED.format(name=name, value=value))
    _remember(key, "")


async def verify_ids(
    client: MetaAdsApiClient,
    arguments: Mapping[str, Any],
    *,
    allowed_account_ids: Collection[str],
) -> None:
    """Refuse the call unless every listed id is confirmed under the allow-list.

    Raises :class:`IdBindingRefused` for a malformed id (before any request)
    or for an id the rule for its argument does not confirm. The message
    names the argument and value only, never the response or the error.
    A failed read that the credential probe shows is a dead credential
    raises ``PlatformAuthError`` instead; one the probe shows is about the
    object alone is a refusal.
    """
    pending = _collect(arguments)
    allowed = frozenset(normalize_meta_account_id(str(a)) for a in allowed_account_ids)
    for name, value, obj_id in pending:
        await _verify_one(client, name, value, obj_id, allowed)


__all__ = [
    "CACHE_MAX_ENTRIES",
    "FORMAT_CHECKED_ID_ARGUMENTS",
    "ID_ARGUMENTS",
    "LISTING_PAGE_CAP",
    "LISTING_PAGE_SIZE",
    "UNCHECKED_ID_ARGUMENTS",
    "IdBindingRefused",
    "clear_id_binding_cache",
    "verify_ids",
]
