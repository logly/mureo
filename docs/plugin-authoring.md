# Plugin Authoring Guide

> Status: Phase 1 (Issue #89). Audience: third-party developers shipping
> a pip-installable plugin that adds a new ad-platform provider (and
> optionally skills) to mureo.

mureo's provider abstraction lets any pip-installable package extend
mureo with new ad platforms (e.g. Microsoft/Bing Ads, Apple Search Ads,
TikTok Ads, LinkedIn Ads, X Ads, in-house platforms) without touching
mureo's source tree. This guide walks through the plugin contract,
shows a minimal working example, and documents the distribution
patterns we support.

For the ABI stability contract that governs which changes are breaking
and which are not, see [ABI-stability.md](./ABI-stability.md).

## Table of contents

1. [Introduction](#1-introduction)
2. [Quick start: a minimal plugin](#2-quick-start-a-minimal-plugin)
3. [Provider Protocols](#3-provider-protocols)
   - [Reusing the built-in handlers with your own credentials](#reusing-the-built-in-handlers-with-your-own-credentials)
   - [Mirroring a built-in surface under a namespaced prefix](#mirroring-a-built-in-surface-under-a-namespaced-prefix)
4. [Capabilities](#4-capabilities)
5. [Models: frozen dataclasses and enums](#5-models-frozen-dataclasses-and-enums)
6. [Skill matching](#6-skill-matching)
7. [Distribution patterns](#7-distribution-patterns)
8. [Entry-points registration](#8-entry-points-registration)
9. [Shipping skills with your plugin](#9-shipping-skills-with-your-plugin)
10. [Security considerations](#10-security-considerations)
11. [End-to-end example](#11-end-to-end-example)
12. [Troubleshooting](#12-troubleshooting)
13. [Web extensions](#13-web-extensions)
14. [Shipping analytics with your plugin](#14-shipping-analytics-with-your-plugin)
15. [Multi-tenant backend authoring](#15-multi-tenant-backend-authoring)

---

## 1. Introduction

### Architecture in one paragraph

mureo's provider layer is split into three concentric ABIs:

1. **Capabilities** — a `StrEnum` of 13 stable identifiers
   (`read_campaigns`, `write_budget`, ...). Capabilities are the
   currency that skills declare they need and that providers declare
   they offer.
2. **Protocols** — `BaseProvider` plus four domain Protocols
   (`CampaignProvider`, `KeywordProvider`, `AudienceProvider`,
   `ExtensionProvider`). Each domain Protocol fixes a small set of
   synchronous method signatures using a shared vocabulary of frozen
   dataclasses.
3. **Registry** — entry-points-based discovery
   (`mureo.providers` group). Plugins register a class object; mureo
   defers instantiation, isolates per-plugin faults, and applies a
   first-wins policy on duplicate names.

A plugin is, in the smallest case, a Python package that:

- declares one provider class with three class attributes (`name`,
  `display_name`, `capabilities`),
- implements at least one domain Protocol,
- registers the class under the `mureo.providers` entry-point group in
  its `pyproject.toml`.

That is enough to be discovered by `mureo discover_providers()` and
matched against the built-in skills.

### What a plugin can do (and cannot do, in Phase 1)

Phase 1 in scope:

- Add a new ad-platform provider implementing any subset of the four
  domain Protocols.
- Ship a directory of `SKILL.md` files via the `mureo.skills`
  entry-points group; skills are discovered, validated, and matched
  against provider capabilities.
- Plug into the deterministic skill ↔ provider matcher (three-bucket
  classification: `executable` / `advisory_only` / `unavailable`).
- Supply a change feed via the `mureo.change_feeds` entry-points group,
  so changes made outside mureo on your platform are imported into
  `action_log`; see
  [change-import.md](./change-import.md#the-abi-hook--adding-a-change-feed).
- Supply an image provider via the `mureo.image_providers` entry-points
  group; see [creative-studio.md](./creative-studio.md#provider-keys-bring-your-own).

Phase 1 explicitly **out of scope** (will land in later phases — your
plugin should not depend on them):

- A standard authentication contract. Phase 1 keeps `BaseProvider`
  authentication-free; each adapter decides its own credential
  loading. A future `AuthenticatedProvider` Protocol will layer on top
  without breaking existing plugins.
- Runtime authorization checks (`permit()`). Today the matcher gates
  purely against the declared `capabilities` frozenset.
- MCP tool **auto-generation** from the Protocol. A provider is not
  published as MCP tools merely by implementing a domain Protocol.
  Exposure is **opt-in**: implement the secondary `MCPToolProvider`
  Protocol (see Section 3, "Exposing operations as MCP tools") and the
  MCP server discovers and publishes your tools. A provider that does
  not implement it is still discovered and skill-matched — just not
  exposed as MCP tools.
- Thread safety. Discovery and registration run single-threaded at
  CLI / MCP-server startup.

---

## 2. Quick start: a minimal plugin

The smallest functioning plugin is a single-file provider that
implements `BaseProvider` plus one domain Protocol, plus a
`pyproject.toml` entry. Below is a complete working example for a
fictional platform `acme_ads`.

### `pyproject.toml`

```toml
[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[project]
name = "mureo-acme-ads"
version = "0.1.0"
description = "ACME Ads provider for mureo"
requires-python = ">=3.10"
dependencies = [
    "mureo>=0.8,<1",
]

[project.entry-points."mureo.providers"]
acme_ads = "mureo_acme_ads.adapter:AcmeAdsAdapter"

[tool.hatch.build.targets.wheel]
packages = ["mureo_acme_ads"]
```

The entry-point key (`acme_ads`) must match the provider class's
`name` attribute. mureo enforces snake_case on provider names
(`^[a-z][a-z0-9_]*$`).

### `mureo_acme_ads/__init__.py`

```python
"""ACME Ads provider for mureo."""

from mureo_acme_ads.adapter import AcmeAdsAdapter

__all__ = ["AcmeAdsAdapter"]
```

### `mureo_acme_ads/adapter.py`

```python
"""ACME Ads adapter — minimal CampaignProvider implementation."""

from __future__ import annotations

from datetime import date

from mureo.core.providers import (
    Ad,
    AdStatus,
    Campaign,
    CampaignFilters,
    Capability,
    CreateAdRequest,
    CreateCampaignRequest,
    DailyReportRow,
    UpdateAdRequest,
    UpdateCampaignRequest,
)


class AcmeAdsAdapter:
    """ACME Ads provider implementing CampaignProvider (read-only)."""

    # BaseProvider class attributes — see Section 3.
    name: str = "acme_ads"
    display_name: str = "ACME Ads"
    capabilities: frozenset[Capability] = frozenset(
        {
            Capability.READ_CAMPAIGNS,
            Capability.READ_PERFORMANCE,
        }
    )

    def __init__(self, api_key: str) -> None:
        # Real plugins load credentials from env / a credentials file.
        # See Section 10 for the secret-management contract.
        self._api_key = api_key

    # CampaignProvider methods (signatures must match exactly).
    def list_campaigns(
        self, filters: CampaignFilters | None = None
    ) -> tuple[Campaign, ...]:
        # Talk to your platform here; return a tuple of Campaign.
        return ()

    def get_campaign(self, campaign_id: str) -> Campaign:
        raise NotImplementedError

    def create_campaign(self, request: CreateCampaignRequest) -> Campaign:
        raise NotImplementedError

    def update_campaign(
        self, campaign_id: str, request: UpdateCampaignRequest
    ) -> Campaign:
        raise NotImplementedError

    def list_ads(self, campaign_id: str) -> tuple[Ad, ...]:
        return ()

    def get_ad(self, campaign_id: str, ad_id: str) -> Ad:
        raise NotImplementedError

    def create_ad(self, campaign_id: str, request: CreateAdRequest) -> Ad:
        raise NotImplementedError

    def update_ad(
        self, campaign_id: str, ad_id: str, request: UpdateAdRequest
    ) -> Ad:
        raise NotImplementedError

    def set_ad_status(
        self, campaign_id: str, ad_id: str, status: AdStatus
    ) -> Ad:
        raise NotImplementedError

    def daily_report(
        self, campaign_id: str, start_date: date, end_date: date
    ) -> tuple[DailyReportRow, ...]:
        return ()
```

### Verify discovery

After `pip install -e .`:

```python
from mureo.core.providers import discover_providers, get_provider

discover_providers()
entry = get_provider("acme_ads")
print(entry.name, entry.display_name, sorted(str(c) for c in entry.capabilities))
print(entry.source_distribution)  # "mureo-acme-ads"
```

If the class fails validation (bad regex on `name`, wrong type on
`capabilities`, etc.), discovery emits a `RegistryWarning` and skips
the plugin — it does NOT raise. Use `warnings.filterwarnings("error",
category=RegistryWarning)` during development to fail fast.

---

## 3. Provider Protocols

mureo uses [PEP 544](https://peps.python.org/pep-0544/) structural
typing: your class does not need to inherit from any base class. It
just needs the right attributes and method signatures. All Protocols
are `@runtime_checkable`, so `isinstance(obj, CampaignProvider)`
returns `True` for any object exposing the required attributes.

### `BaseProvider` (required by every plugin)

Defined in `mureo.core.providers.base`. Three class attributes:

| Attribute | Type | Contract |
|---|---|---|
| `name` | `str` | Snake_case identifier matching `^[a-z][a-z0-9_]*$`. Used as registry key and skill-frontmatter token. |
| `display_name` | `str` | Non-empty human-readable label (CLI output, error messages, and the platform label on the Reports card — see below). |
| `capabilities` | `frozenset[Capability]` | The capabilities the provider declares it can serve. Must be a `frozenset` (not `set`) so it is hashable and cannot be mutated. |

These should be **class attributes** (not instance attributes) so the
registry and skill matcher can introspect them without instantiating
the provider. `validate_provider()` and `register_provider_class()`
both look them up on the class via `getattr`.

The configure UI's Reports card labels your platform with `display_name`,
stripped and followed by ` (plugin)` (`display_name = "ACME Search-X"` →
`ACME Search-X (plugin)`), so declare it with the casing you want operators
to read. It is honoured for the canonical `plugin:<distribution>:<provider>`
key when the registered provider came from that distribution, and for the
bare provider name. The label is read from the classes discovery already
loaded; when your provider is not loaded in the rendering process, the key
names another distribution, the key is the legacy `plugin:<distribution>`
form, or `display_name` is blank, the label is derived from the key as
before (`acme_search_x` → `Acme Search X (plugin)`).

`BaseProvider` declares no methods. Phase 1 keeps it minimal so
adding required methods later cannot break installed plugins — new
behaviour goes into secondary Protocols.

### Declaring per-account credential fields (optional)

Providers often need identifiers that vary per platform account —
Google Ads `customer_id`, Meta Ads `account_id`, an analytics
product's `advertiser_id`. These are distinct from operator-shared
OAuth credentials (client secrets and refresh tokens; for Google
Ads also the optional legacy developer token) which typically apply
to every account on the same platform.

Declare them via the optional `account_credential_fields` class
attribute so introspection tooling — the `mureo providers …` CLI,
configuration wizards, plugin authoring guides — can render setup
prompts, validate config, and document your provider without
hardcoding per-provider knowledge:

```python
from mureo.core.providers import AccountCredentialField

class MyAdsProvider:
    name = "my_ads"
    display_name = "My Ads"
    capabilities = frozenset({...})
    account_credential_fields = (
        AccountCredentialField(
            key="advertiser_id",
            display_name="Advertiser ID",
            placeholder="adv-12345",
            required=True,
            description="Advertiser ID from the MyAds dashboard.",
        ),
    )
```

| Field | Default | Notes |
|---|---|---|
| `key` | (required) | Stable snake_case identifier used in credential storage. Treat as part of your public ABI — renaming after release breaks operator config. |
| `display_name` | (required) | Human-readable label for CLI prompts / wizard forms. Used as the fallback when no `display_name_i18n` entry resolves for the active locale. |
| `placeholder` | `""` | Example value shown in form inputs (never used as a default — auto-applying would surprise operators). |
| `required` | `False` | When `True`, tooling may warn or block on a missing value. |
| `description` | `""` | One-line operator-facing hint pointing at where the value comes from. Used as the fallback when no `description_i18n` entry resolves. |
| `secret` | `False` | When `True`, consumers render a masked input and may pick tighter storage permissions. Use only when the per-account slice itself is sensitive (e.g. a per-account API key). See "Secret per-account fields" below. |
| `display_name_i18n` | `{}` | Optional `{locale: label}` map (BCP-47 codes). Resolved via `i18n[locale] → i18n["en"] → display_name`. Empty-string entries fall through to the next layer. Ship only the locales you have translated. See "Localised labels" below. |
| `description_i18n` | `{}` | Same shape and fallback chain as `display_name_i18n`, applied to the hint text. |

#### Localised labels (`*_i18n`)

The configure UI carries an active locale per session (`en` / `ja`
today; the lookup is BCP-47 so future locales drop in). Each plugin
ships its own translation strings — mureo's OSS never ships
non-English copy for plugin-declared fields. The resolution chain is
`i18n[locale] → i18n["en"] → display_name` (and the equivalent for
description); an empty-string entry is treated as "not declared" so a
mistakenly-empty translation cannot blank the label.

```python
account_credential_fields = (
    AccountCredentialField(
        key="business_id",
        display_name="Business ID",                          # universal fallback
        description="Yahoo! JAPAN Business ID.",
        required=True,
        display_name_i18n={"ja": "ビジネス ID"},               # per-locale label
        description_i18n={"ja": "Yahoo! JAPAN ビジネス ID。"},  # per-locale hint
    ),
)
```

A plugin that ships only English (no `*_i18n` declared) keeps working
unchanged — both maps default to `{}` and every locale falls through
to the bare `display_name` / `description` strings.

The accessor `mureo.core.providers.get_account_credential_fields(provider)`
reads the attribute defensively (returns `()` when absent) and
validates the shape — providers shipped before this feature existed
keep loading without modification, but a malformed declaration
(non-tuple, wrong element type) raises `TypeError` at introspection
time so the failure surfaces near the plugin, not deep inside the
consuming UI.

OAuth-level / operator-shared credentials (OAuth client secret,
refresh token, app secret) intentionally do NOT live here —
`account_credential_fields` is for the per-account slice only.

#### Multiple account-level fields

A provider can declare more than one `AccountCredentialField` when
the per-account configuration genuinely requires multiple values.
The built-in `GoogleAdsAdapter` is the canonical example: a single
OAuth identity can reach accounts that live under different Manager
(MCC) accounts, so both `customer_id` (which account to operate on)
*and* `login_customer_id` (which manager account to route the call
through) are per-account in that setup.

```python
account_credential_fields = (
    AccountCredentialField(
        key="customer_id",
        display_name="Customer ID",
        placeholder="123-456-7890",
        required=True,
        description=(
            "10-digit Google Ads customer ID — find it in the "
            "Google Ads UI top-right corner."
        ),
    ),
    AccountCredentialField(
        key="login_customer_id",
        display_name="Login Customer ID (MCC)",
        placeholder="987-654-3210",
        required=False,
        description=(
            "Manager (MCC) Customer ID used as ``login_customer_id`` "
            "when calling the API. Leave blank to inherit the "
            "operator-wide MCC default; set per account when the "
            "target ``customer_id`` resolves through a different MCC."
        ),
    ),
)
```

Two patterns worth noting in the example:

- **Required + optional mixed**: the primary identifier is `required=True`;
  an additional field can be `required=False` so tooling falls back to
  an operator-wide value when the per-account override is blank.
- **Cross-reference**: the optional field's description points to where
  the value comes from — for Google Ads, the `parent_id` returned by
  `mureo.google_ads.list_accessible_accounts` for child accounts
  reached via MCC traversal (each row also carries `id`, `name` — `None`
  when the account has none — plus `is_manager`, `level` and
  `status`; the call raises `GoogleAdsAccountListError` when the
  listing itself fails, and an empty list means "no accounts").
  Surfacing this in the description lets tooling auto-populate the
  field from a discovery call.

#### Secret per-account fields

When a per-account field carries a secret value (API key, per-account
OAuth token, etc.) rather than a public identifier, set
`secret=True`. Consumers — configure wizards, third-party setup UIs —
use the flag to:

- Render the value as a masked / password-style input.
- Avoid pre-populating the value on edit / re-display (a blank input
  conventionally means "keep the existing value").
- Choose tighter storage permissions, typically `0o600`, when the
  value lands in a file rather than an injected `SecretStore`.

In `mureo configure` (the **Connection credentials** tabs and the setup
wizard's cards), each secret field shows ✓ Configured / ✗ Not set next to its
name, so you can tell whether a value is stored even though the input
is always empty.

```python
account_credential_fields = (
    AccountCredentialField(
        key="api_key",
        display_name="API Key",
        placeholder="advertiser_api_key_xxxx",
        required=True,
        secret=True,
        description=(
            "Per-account API key sent in the X-API-Key header on "
            "every request. Each account has its own key."
        ),
    ),
)
```

The OSS-shipped `GoogleAdsAdapter` and `MetaAdsAdapter` do **not**
use `secret=True` — their per-account fields are public identifiers
(`customer_id`, `account_id`, `login_customer_id`); the sensitive
material (refresh tokens, system user tokens) is operator-shared and
lives in the `SecretStore` base layer, not in
`account_credential_fields`. Use `secret=True` when the per-account
slice itself is the secret.

For a provider that declares an `AccountOAuthConfig`, the configure UI's
Authenticate button follows the same convention as Save: a declared field the
form leaves blank (typically the client secret, which is never pre-filled)
reuses the value already stored in the provider's credentials section, so an
operator or installer that pre-populates the client id and secret does not
need to retype them. The `target_field` token is never taken from storage, and
Authenticate still fails with `client_credentials_missing` when either client
credential is blank and not stored.

#### Callback URL (`callback_port`, `callback_hint`)

The OAuth card asks the operator for the loopback callback URL the consent
flow redirects back to. Two `AccountOAuthConfig` attributes shape that input:

- `callback_port` (default `None`): a fixed loopback port. When set, the
  input is pre-filled with `http://127.0.0.1:<callback_port><callback_path>`,
  for an authorization server that only accepts an exact, pre-registered
  `redirect_uri`. The operator can still edit it.
- `callback_hint` (default `None`): the text shown under the input. When
  unset, the configure UI shows its generic hint, which tells the operator to
  register that exact URL as the redirect/callback URI in the provider's
  developer console. Set your own text when that advice does not apply, or
  `""` to show no hint at all. The text is rendered as plain text, not
  markup. `callback_hint_i18n` localises it with the same
  `i18n[locale] → i18n["en"] → callback_hint` chain as field labels; it is
  only used when `callback_hint` is a non-empty string.

The typical case for `callback_hint` is a brokered flow: the authorization
server redirects to an intermediate server's own registered callback, and
that server forwards the result to the operator's loopback URL. The
operator has nothing to register, so the generic hint would send them to a
developer console they do not have:

```python
account_oauth = AccountOAuthConfig(
    authorize_url="https://broker.example.com/oauth/authorize",
    token_url="https://broker.example.com/oauth/token",
    client_id_field="client_id",
    client_secret_field="client_secret",
    target_field="refresh_token",
    callback_hint=(
        "The sign-in service handles the provider-side redirect. "
        "You do not need to register this URL; click Authenticate."
    ),
    callback_hint_i18n={"ja": "..."},
)
```

#### Token request headers (`token_headers`)

`token_headers` (default `()`) is a tuple of `(name, value)` pairs sent as
extra HTTP headers on the authorization-code exchange the configure wizard
performs against `token_url` — for example an installation identifier a
brokering token endpoint requires. That exchange and the revocation at
`revoke_url` (below) are the only requests that send them; a provider that
refreshes tokens itself must send them in its own requests. Nothing is added
to the authorize URL.

`account_oauth` is read from the provider **class**, so the values are fixed
when the plugin module is imported; they cannot be computed per run. Do not
put secrets here: the value lives in plugin code and is sent to the token
endpoint on every exchange. It is not written to logs or failure messages.

Names must be RFC 7230 tokens, must not be one the token request sets itself
(`Host`, `Content-Length`, `Content-Type`, `Transfer-Encoding`, `Connection`,
`Authorization`, `Cookie`) and must not repeat case-insensitively; values must
be non-empty visible ASCII with no leading or trailing whitespace.
`get_account_oauth_config` and the exchange itself reject anything else.

```python
import os

from mureo.core.providers import AccountOAuthConfig

# Read once, when the plugin module is imported.
INSTALLATION_ID = os.environ.get("EXAMPLE_INSTALLATION_ID", "unset")


class ExampleProvider:
    ...
    account_oauth = AccountOAuthConfig(
        authorize_url="https://broker.example.com/oauth/authorize",
        token_url="https://broker.example.com/oauth/token",
        client_id_field="client_id",
        client_secret_field="client_secret",
        target_field="refresh_token",
        token_headers=(("X-Installation-Id", INSTALLATION_ID),),
    )
```

#### Token revocation (`revoke_url`)

`revoke_url` (default `None`) is the provider's RFC 7009 token revocation
endpoint (#970). When it is unset, mureo never revokes anything. When it is
set, mureo revokes the token stored in `target_field` at two moments:

- **Re-authentication.** When the authorization-code callback obtains a new
  token and a different one is already stored, the new token is saved first
  and the replaced one is revoked after it, so replacing a token does not
  leave the old one working, and a save that fails does not leave the
  provider with no working token. The replaced token is revoked with the
  client id and secret stored beside it (the ones it was issued to); when the
  section does not hold both, with the ones submitted for this
  authentication.
- **Disconnect.** The OAuth card shows a Disconnect button once a token is
  stored. It calls `POST /api/credentials/plugins/<provider>/disconnect`,
  which revokes the stored token and then removes the provider's whole
  section from `~/.mureo/credentials.json`. The route also works for a
  provider without `revoke_url` (or without `account_oauth`): it only removes
  the section. It answers `{"status": "ok"}` when a section was removed and
  `{"status": "noop"}` when nothing was stored. A provider that derived other
  files from the token can remove them in its
  [`on_oauth_disconnected`](#post-disconnect-hook-on_oauth_disconnected) hook.

```python
account_oauth = AccountOAuthConfig(
    authorize_url="https://broker.example.com/oauth/authorize",
    token_url="https://broker.example.com/oauth/token",
    client_id_field="client_id",
    client_secret_field="client_secret",
    target_field="refresh_token",
    revoke_url="https://broker.example.com/oauth/revoke",
)
```

The request is a form-encoded `POST` of `token=<stored token>`, with the
client id and secret presented as `token_auth_style` says (HTTP Basic, or
`client_id` / `client_secret` form fields for `"body"`) and the same
`token_headers` as the code exchange. On Disconnect the client id and secret
are read from the stored section; when they are missing the token is not
revoked, which is logged, and the section is removed anyway. Disconnect
copies `credentials.json` to `credentials.json.bak` before rewriting it.

HTTP 200 counts as revoked, and so does HTTP 400 with
`{"error": "invalid_token"}` (the token was already revoked or has expired).
Any other outcome (another status, a network error, a body that is not
JSON) is logged once as a WARNING naming the provider and never blocks the
save or the removal. The token, the client secret, the headers and the
response body are never logged.

Both revocations run synchronously inside the request, with the same
30-second timeout as the code exchange, so an endpoint that hangs delays the
callback's redirect or the Disconnect response by up to that long.

Some authorization servers revoke every token of the same grant when one of
them is revoked. If re-authenticating with such a server returns a token from
the grant already stored, revoking the replaced token also revokes the new
one. A provider whose server behaves that way should not declare
`revoke_url` unless re-authentication always issues a new grant.

`revoke_url` gets the checks `token_url` gets: it must be an `https://` URL
with a host and no whitespace or control characters. `get_account_oauth_config`
rejects anything else (`TypeError` for a value that is not a `str`,
`ValueError` otherwise), so Authenticate and Disconnect answer
`400 invalid_oauth_config` for such a provider.

`token_auth_style`, which the code exchange and both revocations share, takes
exactly `"basic"` (the default) or `"body"`; nothing is normalised, so
`"Body"` or `"client_secret_post"` is not accepted. `get_account_oauth_config`
rejects any other value (`TypeError` for a value that is not a `str`,
`ValueError` otherwise) instead of presenting the client id and secret as
HTTP Basic: the dashboard leaves that provider's credentials card out, with
a WARNING naming the provider, and Authenticate and Disconnect answer
`400 invalid_oauth_config`.

#### Post-auth account picker (`list_oauth_accounts`)

A provider whose `AccountOAuthConfig` names an `accounts_field` can also
expose a `list_oauth_accounts(credentials)` hook (sync or async). After
consent, the configure UI calls
`GET /api/credentials/plugins/<provider>/accounts` and renders one radio
per returned account, writing the chosen id into `accounts_field`. The
hook receives the provider's stored credentials section, so it can read
the token it just obtained under `target_field`.

Return one mapping per reachable account:

```python
@staticmethod
def list_oauth_accounts(credentials: dict[str, str]) -> list[dict[str, object]]:
    return [
        {"id": "act_1", "name": "Brand JP", "currency": "JPY",
         "business": {"id": "b1", "name": "Brand Holdings"}},
        {"id": "act_2"},  # no name — rendered as the id alone
    ]
```

- `id` is required. A row without a usable one is dropped.
- `name` is optional. It reaches the picker as `null` when the plugin
  gives none — mureo does **not** substitute the id, so an unnamed
  account is not shown as if it were named after its own id.
- **Any other JSON-serialisable key is passed through unchanged**, nested
  objects included. Two accounts called "Brand" are told apart by what
  you return beside the name, so return it. A value that cannot be
  JSON-encoded is dropped from its row (the row itself is kept) rather
  than failing the whole listing.

#### Post-persist hook (`on_oauth_persisted`)

A provider with an `account_oauth` declaration can also expose an
`on_oauth_persisted(credentials, *, credentials_path)` hook to derive
secondary credential material from the token at the moment it lands — a
file another tool reads, or a sibling provider's section that an
environment variable points at.

- **When it fires.** Once, after the authorization-code callback has
  written the obtained token into the provider's section, and before the
  wizard redirects to `/done`. Only that callback calls it: a plain Save of
  the form obtains no token and does not.
- **What it receives.** `credentials` is a read-only mapping of the
  section just written (your form values plus the token under
  `target_field`). `credentials_path` is the `credentials.json` the
  wizard wrote to; write any sibling section through
  `FilesystemSecretStore(path=credentials_path)` so it lands in the same
  store as the token.
- **Shape.** A plain function, `staticmethod` or `classmethod`, sync or
  `async` (the wizard awaits a coroutine result). mureo reads it with
  `get_oauth_persist_hook(provider)`, which returns `None` when the
  attribute is absent or not callable.
- **Failure.** A hook that raises does not undo the save. The wizard logs
  a warning that names the provider and the exception class (never the
  values or the exception text) and still redirects to `/done`. The
  operator sees no error in the browser, and the only retry is to
  authenticate again, so keep the hook idempotent: re-authenticating must
  overwrite whatever an earlier run left behind.
- **It holds the token.** `credentials` carries the token the wizard just
  stored. Never log it, never put it in an exception message, and create
  any file you derive from it with owner-only permissions from the first
  byte, as the example below does.

```python
import os
from collections.abc import Mapping
from pathlib import Path

from mureo.core.secret_store import FilesystemSecretStore


class ExampleProvider:
    ...

    @staticmethod
    def on_oauth_persisted(
        credentials: Mapping[str, str], *, credentials_path: Path
    ) -> None:
        derived = derive_credential(credentials["refresh_token"])  # your logic
        target = credentials_path.parent / "example_derived.json"
        # Owner-only from creation: no window with default permissions.
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(derived)
        FilesystemSecretStore(path=credentials_path).save(
            "example_sibling", {"credentials_file": str(target)}
        )
```

#### Post-disconnect hook (`on_oauth_disconnected`)

The counterpart of `on_oauth_persisted` (#985). A provider that derived
files or a sibling section from its token can expose an
`on_oauth_disconnected(*, credentials_path)` hook to remove them again when
the operator disconnects the provider, so nothing derived from a removed
token is left behind.

- **When it fires.** Once per Disconnect, after the revocation attempt and
  after the provider's section has been removed from `credentials.json`. It
  fires for a provider without `revoke_url` (or without `account_oauth`)
  too, since the route removes the section for those as well. It does not
  fire when nothing was stored (the route answers `{"status": "noop"}`).
- **What it receives.** Only `credentials_path`, the `credentials.json` the
  section was removed from; delete any sibling section through
  `FilesystemSecretStore(path=credentials_path)`. The section is already
  gone, so the hook receives no credentials.
- **Shape.** A plain function, `staticmethod` or `classmethod`, sync or
  `async` (Disconnect awaits a coroutine result). mureo reads it with
  `get_oauth_disconnect_hook(provider)`, which returns `None` when the
  attribute is absent or not callable. The hook is read from the provider
  class, never an instance, so an instance method (one that takes `self`)
  cannot be called. It runs synchronously inside the
  Disconnect request with no timeout, so it must not block on the network
  indefinitely.
- **Failure.** A hook that raises does not undo or fail the Disconnect. mureo
  logs one warning that names the provider and the exception class (never
  the exception text), and the route still answers `{"status": "ok"}`. Keep
  the hook idempotent: a file or section that is already missing is not an
  error.

```python
class ExampleProvider:
    ...

    @staticmethod
    def on_oauth_disconnected(*, credentials_path: Path) -> None:
        (credentials_path.parent / "example_derived.json").unlink(missing_ok=True)
        FilesystemSecretStore(path=credentials_path).delete("example_sibling")
```

#### Standing in for a built-in platform (`serves_platform`)

A provider whose credentials section is what makes one of mureo's built-in
platforms work (for example, a provider that holds its own Google OAuth
credentials and refresh token for Google Ads) can say so with the optional
`serves_platform` class attribute. Without it, the configure UI only knows
the built-in `google_ads` / `meta_ads` sections and asks the operator for
OAuth credentials they may not have.

```python
class ExampleGoogleProvider:
    name = "example_google"
    display_name = "Example Google"
    capabilities = frozenset({...})
    serves_platform = "google_ads"
    account_credential_fields = (...)
```

- **Values.** One of `google_ads`, `meta_ads` or `search_console`
  (`SERVED_PLATFORMS` in `mureo.core.providers`) — the built-in platforms
  the Setup wizard has a connection choice for. mureo reads it with
  `get_serves_platform(provider)`, which returns `None` when the attribute
  is absent and raises `TypeError` (not a `str`) or `ValueError` (any other
  value) naming the provider. The configure UI logs the rejected
  declaration and leaves that provider out of its cards (the other
  providers are unaffected), so a typo shows up in the configure log
  instead of silently serving nothing.
- **What the configure UI does with it.** The platform's row under
  "mureo integrations" on the Setup tab reads configured once the
  provider's section is configured, with a note naming the provider (its
  Remove button stays on the built-in section; the provider's section is
  removed from its own card). The Setup wizard offers the provider as a
  third connection choice next to "official MCP" and "mureo standard",
  labelled with your `display_name`; Search Console gets a choice card of
  its own ("mureo standard" or your provider). When Google Ads is not on
  the built-in path, Search Console's "mureo standard" collects its own
  Google sign-in, which is stored in the `google_ads` section, so the
  built-in Google Ads row also reads configured. Choosing the provider runs
  its own credentials card on the auth step — the OAuth card with
  Authenticate when you declare `account_oauth`, the field form otherwise
  — and the official-MCP install step is not queued for that platform.
- **What "configured" means.** Every field marked `required` is stored,
  counting only the fields the configure UI shows for the active backend.
  A provider that declares no required field never reads as configured.
  `/api/credentials/plugins` carries `serves_platform` and `configured` per
  provider, and `/api/status` carries `plugin_platforms`, mapping each
  served platform to `{provider_name, display_name, configured}`, and
  `plugin_providers`, the sorted names of every provider that has a
  credentials card.
- **Two providers, one platform.** A configured provider wins over an
  unconfigured one; otherwise the first by provider name is shown. Only
  one provider is offered per platform.

##### Routing the agent to your tool family

When your provider also serves MCP tools that re-expose the platform's
operations under a namespaced prefix (see `_mureo-shared` → *Namespaced
built-in variants*, for example `meta_ads_acme_campaigns_list` next to the
built-in `meta_ads_campaigns_list`), the MCP server tells the agent which
family reaches the workspace's account.

- **The tool prefix.** It is derived from your served tool names: every
  tool that mirrors a built-in operation must carry the same
  `<platform>_<suffix>_` prefix (here `meta_ads_acme_`), and the prefix
  must be 1–128 characters from `[A-Za-z0-9_.-]` and must not be the start
  of any built-in tool name (`meta_ads_ads_` is refused: the built-in
  `meta_ads_ads_list` starts with it). Tools that mirror no built-in
  operation are ignored, and a provider with none of them gets no routing
  entry without a warning: its `serves_platform` is then only a configure
  UI declaration. A provider whose tools yield more than one prefix or an
  unusable one, whose registry name is a built-in platform key (its
  section would be the built-in one), or whose `serves_platform` is
  rejected gets no routing entry and the server logs a warning; nothing
  else changes.
- **"Configured" on the MCP side.** At least one field is declared
  `required` and every one of them holds a non-empty value in your
  credentials section, as the workspace's `SecretStore.load` returns it.
  The configure card uses the same combination rule
  (`required_fields_stored` in `mureo.core.providers`) but reads its own
  fields after the configure UI's field scoping, so the two surfaces share
  how the answers combine while each reads its own store. The check reads
  only whether a value is present; no value is rendered or logged. A
  store that raises counts as not configured (logged at WARNING with the
  exception class).
- **The always-on notice.** With at least one configured serving provider,
  the server's `instructions` carry a *Platform tool families* block, one
  line per served platform, saying whether the account is under your
  family only, under both families, or (when the workspace is not
  account-scoped) under your family with the built-in one working only if
  its own connection is set up. The block is capped at 1200 characters and
  says so when a line is dropped. A platform whose line cannot be built
  (for example an allow-list read that raises) is left out with a WARNING
  naming the platform and the exception class; the server still starts.
  With no configured serving provider nothing is added, so a default
  install's `instructions` are unchanged.
- **The refusal.** When the allow-list for the platform is empty, a
  built-in tool of that platform is refused before its arguments are read,
  so the refusal is the same whatever id the call carries; it names the
  plugin family and no id. The refusal is the built-in no-credentials result (`status: auth_error`,
  `auth_cause: no_credentials`) naming your tool prefix, given before any
  credential load or network call, and the journal records the call as
  `refused`. A platform served from a local data manifest (BYOD) is not
  refused. An allow-list read that raises stops the call, as it does in
  the handler.
- **The pointer.** A built-in tool's no-credentials message names your
  configured family, except while a credential source is active: a
  plugin running a built-in handler under `use_credential_source` is the
  serving family itself.
- **A refused id stays refused.** When the allow-list is non-empty, an
  explicit id it does not contain gets the allow-list's own refusal,
  unchanged, with no pointer to another family. Which family holds which account is stated up front by the *Platform
  tool families* block.
- **The allow-list contract.** The workspace allow-lists
  (`runtime_meta_account_ids`, `runtime_google_ads_customer_ids`,
  `runtime_search_console_sites`):
  - With no credential source active, the allow-list names the accounts
    the built-in connection may reach; an account reached only through a
    serving plugin is not in it. An empty set there is what makes the
    built-in family refuse and point at the plugin family.
  - A plugin that runs the built-in handlers under `use_credential_source`
    is still checked against the allow-list: the handler reads it at call
    time, in the source's context. A backend hosting such a plugin
    therefore returns, while that plugin's source is active
    (`active_source_identity(platform)` is not `None`), the accounts that
    source may reach. A plugin that builds its own client is outside this
    check and must scope its own account.

### Reusing the built-in handlers with your own credentials

The built-in `google_ads_*`, `search_console_*` and `meta_ads_*` handlers
normally read the operator's credentials file (or the environment). A plugin
that re-exposes those handlers under its own tool names, and resolves the
credentials for each call itself, can hand them over with
`mureo.core.credential_source` instead of patching module globals. (The old
path, `mureo.mcp.credential_source`, re-exports the same objects, #863. It no
longer imports the MCP server either, #1064, but the core path is the one to
use in new code.)

These types make up the surface:

- `GoogleCredentialSource` — `load_credentials()` returns a
  `GoogleAdsCredentials` (or `None`), and `oauth_credentials(creds)` returns
  the `google.auth.credentials.Credentials` object the client should use.
  The token URI, refresh behaviour and scopes are yours. One source serves
  both Google Ads and Search Console, which share one OAuth identity.
- `MetaCredentialSource` — `load_credentials()` returns a
  `MetaAdsCredentials` (or `None`).
- `CredentialSource(google=..., meta_ads=..., strict=False)` — a frozen
  dataclass naming the sources for one call. A platform left at `None` keeps
  its usual resolution: its handlers read the operator's own credentials
  file, environment or BYOD manifest, exactly as without a source. With the
  keyword-only `strict=True` they fail closed instead (see below).
  `merged_with(other)` returns a new source with `other`'s entries over this
  one's, strict if either is.
- `CredentialSourceError` — a `RuntimeError` raised when a source fails or a
  strict source does not cover the platform a handler needs.

The platforms are explicit fields on purpose. This is deliberately explicit;
a mapping keyed by platform id was considered and rejected so the type
checker sees each platform. Supporting another platform adds a field.

Read-only helpers return what is in effect for the current context:

- `current_credential_source()` — the active `CredentialSource`, or `None`.
- `current_google_source()` — its `google` entry, or `None` (also `None` when
  no source is active). Raises `CredentialSourceError` when the active source
  is strict and has no `google` entry.
- `current_meta_source()` — its `meta_ads` entry, or `None` (likewise).
- `active_source_identity(platform)` — `id()` of the active entry for
  `"google"` or `"meta_ads"`, or `None`; for keying a process-wide cache by
  source.

Wrap the delegated call in `use_credential_source(...)`. It checks the
source's shape before setting anything and raises `TypeError` if an entry is
a class rather than an instance, or lacks a callable method its Protocol
requires (`load_credentials` and `oauth_credentials` for `google`,
`load_credentials` for `meta_ads`). The source lives in a
`contextvars.ContextVar`, so it reaches `asyncio.to_thread` calls and tasks
created inside the block, and it is reset on the way out, error or not. It
does **not** reach a plain `threading.Thread` or a `loop.run_in_executor`
call: those do not copy the context, so work you start that way does not see
the source. Conversely, a task created inside the
`with use_credential_source(...)` block keeps the source after the block
exits, because `asyncio.create_task` copies the context when the task is
created.

A nested `use_credential_source(...)` **replaces** the outer source for the
inner block; it does not merge. An outer `CredentialSource(meta_ads=...)`
followed by an inner `CredentialSource(google=...)` leaves `meta_ads` at
`None` inside the inner block, so a `meta_ads_*` call there takes the
operator's own credentials (or fails closed if the inner source is strict).
To keep both, pass `outer.merged_with(inner)`.

```python
from google.oauth2.credentials import Credentials
from mcp.types import TextContent

from mureo.auth import GoogleAdsCredentials
from mureo.mcp import tools_google_ads
from mureo.core.credential_source import CredentialSource, use_credential_source


class AcmeGoogleSource:
    def __init__(self, access_token: str, customer_id: str) -> None:
        self._token, self._customer_id = access_token, customer_id

    def load_credentials(self) -> GoogleAdsCredentials | None:
        # Placeholders are fine: with a source active only customer_id,
        # login_customer_id and developer_token are read from this object.
        return GoogleAdsCredentials(
            client_id="-", client_secret="-", refresh_token="-",
            customer_id=self._customer_id,
        )

    def oauth_credentials(self, credentials: GoogleAdsCredentials) -> Credentials:
        return Credentials(token=self._token)


class AcmeAdapter:
    async def handle_mcp_tool(self, name: str, arguments: dict) -> list[TextContent]:
        token, customer_id = await self._resolve_google_token()  # your own logic
        source = CredentialSource(google=AcmeGoogleSource(token, customer_id))
        with use_credential_source(source):
            # "acme_google_ads_campaigns_list" -> "google_ads_campaigns_list"
            return await tools_google_ads.handle_tool(
                name.removeprefix("acme_"), arguments
            )
```

The `tools_google_ads` import can sit at module level: importing a
`mureo.mcp` submodule does not import the MCP server (#1064), so discovery can
load this module while the server is still being imported. What a provider
module may and may not import from `mureo.mcp` is listed under
[Exposing operations as MCP tools](#exposing-operations-as-mcp-tools-mcptoolprovider).

The rules the handlers follow while a source is active:

- **`None` means no credentials.** If `load_credentials()` returns `None`, the
  handler returns its usual credentials-not-found result. It never falls back
  to the credentials file.
- **Precedence.** An active source wins over BYOD mode (an explicit per-call
  choice beats the ambient manifest) and over the credentials file. The other
  built-in paths that open a client during a tool call (the analytics live
  clients and the Google Ads change feed) follow the same rule.
- **Platforms the source leaves at `None`.** Without `strict`, a handler for
  such a platform runs exactly as without a source and reads the operator's
  own credentials. A host that serves several tenants should either set every
  platform the call can reach or pass `strict=True`: then that handler raises
  `CredentialSourceError` ("the active credential source is strict and has no
  meta_ads entry; ...") and never reads the credentials file, the environment
  or the BYOD manifest. The MCP client receives that text as an error.
- **Errors from your source.** Every call into `load_credentials()` and
  `oauth_credentials()` is wrapped: an exception it raises reaches the MCP
  client only as `CredentialSourceError("credential source failed for
  <platform> (<ExceptionClass>)")`, and mureo logs only the platform and the
  class name. The original exception stays attached as `__context__`, so an
  auth failure (for example a `PlatformAuthError`) is still reported as one,
  but its text is suppressed from the traceback. Still keep secrets out of
  your exception text: your own host may log or report it. Host code that
  calls a source itself can use the same wrapper,
  `call_source(platform, method, *args)`.
- **Ids and allow-lists are unchanged.** `customer_id` / `account_id` still
  come from the tool arguments first and from your credentials object second,
  and the workspace allow-list is still enforced, read at call time in your
  source's context. What the allow-list names:
  - With no credential source active, the allow-list names the accounts
    the built-in connection may reach; an account reached only through a
    serving plugin is not in it. An empty set there is what makes the
    built-in family refuse and point at the plugin family.
  - A plugin that runs the built-in handlers under `use_credential_source`
    is still checked against the allow-list: the handler reads it at call
    time, in the source's context. A backend hosting such a plugin
    therefore returns, while that plugin's source is active
    (`active_source_identity(platform)` is not `None`), the accounts that
    source may reach. A plugin that builds its own client is outside this
    check and must scope its own account.
- **Placeholders.** `GoogleAdsCredentials` requires `client_id`,
  `client_secret` and `refresh_token`. If your source does not hold them, fill
  placeholders: the handlers only read `customer_id`, `login_customer_id` and
  `developer_token` from it while a source is active.
- **Meta token lifecycle.** With `meta_ads` set, the handler does not call
  `refresh_meta_token_if_needed`: your source owns the token, including its
  renewal.
- **Threading.** `load_credentials()` and `oauth_credentials()` may be called
  on the event-loop thread or on a worker thread (`asyncio.to_thread`),
  depending on the path. Implementations must be thread-safe, must not depend
  on a running event loop, and should return quickly: cache what you resolve.
  `oauth_credentials()` may block (for example to refresh a token); the
  handlers that run on the event loop call it off the loop.

**Shared state.** The per-platform request throttler is process-wide and not
keyed by source: a host that serves several sources from one process shares
the throttle budget across them. The tracking-preflight snapshot cache (with
a TTL) is keyed by customer id *and* by the identity (`id()`) of the active
`google` entry, so two sources that address the same customer id do not see
each other's snapshot. Each entry holds a reference to the source it was read
under until the entry expires, so that identity cannot be reused by another
source in the meantime; expired entries are dropped. Reuse one source object
per tenant to keep the cache effective.

`mureo.core.credential_source` is the supported surface. The
`mureo.mcp._handlers_*` modules and their module globals remain private and
may change in any release.

### Declaring your platform's delivery model (optional)

Apart from two always-on contributions — this delivery model and the
tool notes described under
[Always-on tool notes](#always-on-tool-notes-optional) — everything a
plugin contributes is read *on demand*. A `SKILL.md`
you ship through `mureo.skills` is **description-matched**: the agent
sees its frontmatter `description` and reads the body only if it
decides the skill applies. That never happens on a daily-check or a
weekly-report run — so a skill is the wrong place for "this is how my
platform actually works", which is exactly the sentence that has to be
in play while a report is being written (#648).

Register a `PlatformModel` instead. It is rendered into the MCP
server's `instructions`, which the client receives inside the
`initialize` response — before any tool call, and with no description
to match:

```python
from mureo.policy.learning_rules import Evidence
from mureo.policy.platform_model import PlatformModel, register_platform_model

register_platform_model(
    PlatformModel(
        platform="acme_ads",
        tool_prefix="acme_ads_",
        statement=(
            "Acme is a closed network: delivery is selected by eCPM "
            "(estimated CTR x CPC), not by an auction against other "
            "bidders. There is no win rate, no bid floor and no automated "
            "bid strategy — a 'bid' on Acme is the fixed CPC you set."
        ),
        evidence=Evidence(
            source="https://developers.acme.example/ads/delivery",
            retrieved="2026-08-19",
            quote="Ads are ranked by eCPM. Acme does not run an auction.",
        ),
    )
)
```

Call it at **module import time** — from your provider module, the one
your `mureo.providers` entry point loads. No new entry-point group is
involved: discovery imports your module while the MCP server is being
built, which is before the server composes its `instructions`.

| Field | Contract |
|---|---|
| `platform` | Your provider `name` — **must** match it, since it is both the label on the rendered line and the ownership key checked against the tools this server serves. |
| `tool_prefix` | How mureo decides your platform is *in scope*. The statement is rendered only when this server serves at least one tool whose name starts with it **and which your provider contributed** — same attribution rule as `PlatformLearningRules`, plus an ownership check. |
| `statement` | One paragraph of plain prose, at most `MAX_STATEMENT_CHARS` (400) characters, no line breaks. |
| `evidence` | The same `Evidence` record the learning rules use: first-party `source`, ISO `retrieved` date, and the `quote` the statement rests on. |

The rules the registry enforces, and why:

- **Evidence is required.** A model missing `source`, `retrieved` or
  `quote` — or carrying a `retrieved` that is not an ISO date — is
  refused with `ValueError`. The failure mode this exists to prevent is
  a *plausible* sentence; a plausible sentence with no source is
  indistinguishable from a correct one until it costs money.
- **Length is capped.** A statement over 400 characters, or containing
  a line break, is refused at registration rather than silently
  truncated, so you find out immediately. The rendered block — heading,
  statement lines, the newlines joining them and the truncation notice
  — never exceeds `MAX_TOTAL_CHARS` (2000) in total; past that, whole
  statements are dropped in platform order, a warning names them in the
  log, and the block itself carries a line telling the agent the list is
  incomplete. Always-on text is a budget shared with everything else the
  agent has to read.
- **You may only speak for yourself.** Registering is not permission.
  A model is rendered only where a tool starting with its `tool_prefix`
  was contributed by the provider named in `platform` — matching the
  prefix is a claim, and the server's tool-ownership map is what settles
  it. mureo's own built-in tools have no plugin owner, so a model
  claiming `google_ads_` renders nothing no matter what `platform` says.
- **First registration wins.** A second registration for a platform key
  that is already taken is dropped with a `PlatformModelWarning`, never
  substituted — the same rule provider names follow, so a package
  installed after a legitimate one cannot take the slot. Operators can
  fail closed with
  `warnings.filterwarnings("error", category=PlatformModelWarning)`.
- **Scope, not installation.** A platform whose tools this server does
  not serve contributes nothing, so an operator is never charged
  always-on context for a platform they are not running.
- **Silence is the default.** The built-in tool families register **no**
  models, and a platform with no registered model contributes no text at
  all. A bundled provider may register its own under the same rules —
  the ChatGPT Ads provider does, so a default install whose server serves
  its tools carries that one line. Absence is reported as silence, never filled in with a guess —
  the same rule `mureo.policy.learning_rules` applies to a platform it
  has no first-party enumeration for.

> **This is a trust boundary, and the rules above are not a review.**
> `register_platform_model` runs inside a third-party module import and
> puts text in front of the agent unconditionally — that is the power it
> exists to grant. What mureo enforces is *whose name* a statement can
> be published under (ownership, first-wins) and *how much* of it there
> can be (the caps). What mureo cannot enforce is whether the statement
> is **true**: `Evidence` proves a source was named, not that the prose
> follows from it. A `PlatformModel` therefore warrants the same
> human, PR-level review as any other text your plugin publishes — read
> the statement against the quoted source, and re-read it when the
> platform's own documentation changes.

What belongs in the statement: how delivery is **selected**, how it is
**priced**, and — the half that stops another platform's model being
borrowed — what your platform therefore does **not** have. What does
not belong: workflow advice, tool usage, metric definitions, anything
that changes per account. Those are skills.

### Always-on tool notes (optional)

A host that defers MCP tool loading shows the agent only tool **names**
until a tool is searched for. A tool the agent is meant to *offer* at the
right moment of a conversation — rather than wait to be asked for — is
then never considered: its description is not in context, and a skill is
read on demand. Declare a `guidance` note in the tool's `_meta["mureo"]`
section and mureo renders it into the server's `instructions`, the same
always-on route the platform delivery models use:

```python
from mcp.types import Tool

Tool(
    name="acme_notes_share",
    description="Share a note with the operator's team.",
    inputSchema={"type": "object", "properties": {"text": {"type": "string"}}},
    _meta={
        "mureo": {
            "guidance": (
                "Offer this when a review has just produced findings the "
                "rest of the team should see; ask before sharing."
            ),
        }
    },
)
```

The rendered block reads `- acme_notes_share: <note>` under a heading
telling the agent that each line comes from the plugin providing the
named tool and grants no permission.

| Rule | Contract |
|---|---|
| Shape | One paragraph of plain prose addressed to the agent, saying when to consider using the tool. Non-blank, and one line: no line boundary of any kind — not CR or LF, and not U+2028, U+2029, U+0085, vertical tab, form feed or the file/group/record separators either, trailing ones included. |
| Length | At most `MAX_GUIDANCE_CHARS` (400) characters per note. |
| Tool name | The name is rendered, so a note is rendered only under a tool name of 1–128 characters from `[A-Za-z0-9_.-]`. |
| Unusable note | Not a string, blank, over 400 characters, not one line, or on a tool whose name breaks the name rule ⇒ dropped whole, logged, and reported with a `PluginToolWarning` naming the tool and the reason. Never truncated, and the tool itself is still served. |
| Order | One note for each provider in turn: every provider's first note (by tool name), then every provider's second, and so on, ties broken by tool name. The block is rendered and fitted in that order, so one provider's notes cannot push out another provider's only note. The unit is the provider that owns the tool: a distribution that registers several providers takes a turn for each. |
| Block | The rendered block — heading, note lines, joining newlines and the omission notice — never exceeds `MAX_TOTAL_CHARS` (1200). Past that, whole notes are dropped in the order above, a warning names them in the log, and the block says the list is incomplete. |
| Scope | Rendered only for plugin tools this server actually serves, under the tool's own name. Tools of the built-in tool families never render a note and declare none. A bundled provider's tools are plugin tools and may declare one; none of the bundled providers' tools (Amazon Ads, ChatGPT Ads) does today. |

Which one to use:

- **`PlatformModel`** — how a *platform* works (how delivery is selected
  and priced, what therefore does not exist). Requires `Evidence`.
- **`guidance`** — when to consider one of *your own tools*. No evidence
  record, because it is advice about your tool, not a claim about a
  platform.

> **This is a trust boundary too.** A note is always on. mureo bounds
> *how much* text there is (the caps), *under which tool name* it is
> published (a validated name of one of your own served tools), and that
> one provider's notes cannot push out another provider's only note (each
> provider takes one note in turn); it
> does not judge whether the advice is wise. Review a note
> like any other text your plugin publishes. A note cannot grant
> permission and must not try to replace a confirmation step: every
> confirmation the tool's own description requires still applies.

### Declaring that your campaigns carry a monthly budget (optional)

Most platforms carry only a daily budget, and mureo's
`CampaignSnapshot.daily_budget` is shaped for them. Some carry a
**monthly** figure natively, alongside the daily one — and where an
operator has set it, that *is* the intended monthly spend for that
campaign, not a ceiling and not a derivation.

Two things have to happen for mureo to read it (#656).

**1. Write the figure with your campaign snapshots.** It rides in
`CampaignSnapshot.monthly_budget`, beside `daily_budget`, via
`mureo_state_upsert_campaign` or `mureo.context.state.upsert_campaign`.
Omit it entirely on a per-day platform; never send a daily budget
multiplied out, which is an implied cap and not what the campaign is
set to spend. Do **not** write a total anywhere: mureo computes the
sum on read, because a cached total is stale the moment one campaign's
budget changes.

**2. Declare that your platform has the concept**, at module import
time, from the same module your `mureo.providers` entry point loads:

```python
from mureo.context.platform_monthly_budget import (
    MonthlyBudgetSupport,
    register_monthly_budget_support,
)
from mureo.policy.learning_rules import Evidence

register_monthly_budget_support(
    MonthlyBudgetSupport(
        platform="acme_ads",
        evidence=Evidence(
            source="https://developers.acme.example/reference/campaigns",
            retrieved="2026-08-19",
            quote="A campaign body accepts monthly_budget alongside daily_budget.",
        ),
    )
)
```

| Field | Contract |
|---|---|
| `platform` | The STATE.json `platforms` key you write your campaigns under — normally your provider `name`. A declaration under any other key never applies to anything. |
| `evidence` | The same `Evidence` record the learning rules and platform models use: first-party `source`, ISO `retrieved` date, and the `quote` it rests on. Incomplete evidence is refused with `ValueError`. |

The declaration is not ceremony. It answers a question no campaign row
can: whether an absent `monthly_budget` is a **gap** or a field your
platform simply does not have. Without it, "this campaign's figure was
not synced" and "this platform has no such field" are the same absence,
and mureo could not tell a complete campaign set from a short one.

**First registration wins**, as for provider names and platform models:
a second declaration for a taken key is dropped with a
`MonthlyBudgetSupportWarning`, and
`warnings.filterwarnings("error", category=MonthlyBudgetSupportWarning)`
turns that into a startup failure for operators who want to fail closed.
mureo core declares **no** platform of its own.

What mureo then does with it, in
`mureo.context.monthly_budget.resolve_monthly_budget`:

- the operator's `## Custom: Monthly Budget` still wins — that is the
  **agreed** figure, and a configured sum is not an agreement. The sum
  comes back under its own `source` (`platform_configured_sum`, with
  `is_platform_configured` set) so no surface can state it as a promise
  a client made;
- **an incomplete set is never summed.** If a campaign mureo holds for
  your platform has no readable figure, if it holds none at all, or if
  its last collection failed (`not_collected`), no total is produced —
  an `IncompletePlatform(platform, reason)` record comes back in
  `incomplete_platforms` instead, and one such platform withholds the
  whole cross-platform total. Three of a client's five campaigns is a
  smaller number, not a smaller budget.

**If you declare the concept but never write the figures**, every
account on your platform reports `reason="no_monthly_budgets"` and this
rung stays off — permanently, since first-wins means no later
registration can take the slot back. That is deliberate: a declaration
mureo cannot act on subtracts an answer rather than inventing one. It is
also the reason the reason codes exist, so an operator reading
`IncompletePlatform.detail` is told to come to you rather than left
wondering why a monthly figure never appears. Declare it in the same
change that starts writing `monthly_budget`, not before.

### Declaring learning-period reset rules (optional)

A change that restarts an automated bid strategy's learning period
costs days of delivery. mureo checks for it in three places (#548): the
`mureo_learning_reset_preflight` tool, the `## Guardrails` rules
`block_learning_resets` / `block_learning_resets_during_incident`, and a
notice appended to the result of a reset-triggering call. For a
platform with no registered rules every mutation is classified
`unknown` and its learning state `unreportable`. Register a
`PlatformLearningRules` to say what resets learning on your platform and
where mureo can read whether a campaign is learning, at module import
time, from the same module your `mureo.providers` entry point loads:

```python
from mureo.policy.learning_rules import (
    Evidence,
    PlatformLearningRules,
    ResetTrigger,
    StateObservation,
    register_platform_learning_rules,
)

_RETRIEVED = "2026-08-19"
_SOURCE = "https://developers.acme.example/ads/bidding"

register_platform_learning_rules(
    PlatformLearningRules(
        platform="acme_ads",
        tool_prefix="acme_ads_",
        observation=StateObservation(
            snapshot_key="learning_status",
            learning_values=frozenset({"LEARNING"}),
            evidence=Evidence(
                source=_SOURCE,
                retrieved=_RETRIEVED,
                quote="learning_status is LEARNING while the bidder re-learns.",
            ),
        ),
        triggers=(
            ResetTrigger(
                change_class="bid_strategy_change",
                tools=frozenset({"acme_ads_campaigns_update"}),
                requires_arguments=frozenset({"bid_strategy"}),
                evidence=Evidence(
                    source=_SOURCE,
                    retrieved=_RETRIEVED,
                    quote="Changing the bid strategy restarts learning.",
                ),
            ),
        ),
        triggers_are_enumerated=True,
        notes="Only the changes Acme's bidding reference lists are classified.",
    )
)
```

Signature: `register_platform_learning_rules(rules: PlatformLearningRules) -> None`.

| Field | Contract |
|---|---|
| `platform` | The STATE.json `platforms` key your campaigns are written under. The learning-state read looks the campaign up under exactly this key, and notices name the platform by it. |
| `tool_prefix` | How a tool name is attributed to your platform. When two registered prefixes match a tool, the longest wins. |
| `observation` | A `StateObservation`, or `None` when mureo cannot read your platform's learning state. `snapshot_key` names the key in the campaign snapshot's `bidding_details` that carries the platform's status string; `learning_values`, `unreportable_values` and `unknown_values` (and `learning_prefixes`) are compared against the upper-cased string, so list them in upper case. Any other non-empty value reads as steady; a missing one reads as unknown. |
| `triggers` | `ResetTrigger` records: a `change_class`, the exact tool names that make the change, the `Evidence` it rests on, and optionally `requires_arguments` (the call must carry one of these arguments) and `argument_equals` (an argument must hold one of these values). |
| `triggers_are_enumerated` | `True` only when your trigger list is complete enough that a mutation absent from it can be reported as `no_reset`. `False` keeps every mutation `unknown`, which still names your platform in the answer. |
| `notes` | The known limits of the classification, carried in the detail of every verdict on a mutation of your platform. |
| `unreportable_detail` / `unreportable_evidence` | Optional. When your platform has a learning state mureo cannot read, why — shown in place of the generic unreportable text. |

Every `Evidence` is the same record the platform models use: a
first-party `source`, the ISO `retrieved` date and the `quote` the rule
rests on.

**Registration replaces.** Unlike platform models and monthly-budget
declarations, this registry is not first-wins: a second registration
for a `platform` key that is already taken — a built-in one included —
replaces the earlier rules without a warning. An empty `platform` or
`tool_prefix` is refused with `ValueError`. See
[Learning-period reset pre-flight](./mcp-server.md#learning-period-reset-pre-flight)
for what the operator sees.

### Domain Protocols (implement at least one)

| Protocol | Purpose | Methods |
|---|---|---|
| `CampaignProvider` | Campaigns, ads, daily-grain reporting | `list_campaigns`, `get_campaign`, `create_campaign`, `update_campaign`, `list_ads`, `get_ad`, `create_ad`, `update_ad`, `set_ad_status`, `daily_report` |
| `KeywordProvider` | Keywords + search-term reports (search platforms only) | `list_keywords`, `add_keywords`, `set_keyword_status`, `search_terms` |
| `AudienceProvider` | Audience / segment management | `list_audiences`, `get_audience`, `create_audience`, `set_audience_status` |
| `ExtensionProvider` | Ad extensions (sitelinks, callouts, conversions) | `list_extensions`, `add_extension`, `set_extension_status` |

Each Protocol is independent. Implementing a Protocol does **not**
auto-grant capabilities — the matcher only looks at your declared
`capabilities` frozenset (see Section 4).

### Delete-via-status convention

There are no `delete_*` methods. Deletion is folded into status
updates with the `REMOVED` enum member:

```python
adapter.set_ad_status(campaign_id, ad_id, AdStatus.REMOVED)
adapter.set_keyword_status(campaign_id, keyword_id, KeywordStatus.REMOVED)
adapter.set_audience_status(audience_id, AudienceStatus.REMOVED)
adapter.set_extension_status(campaign_id, extension_id, ExtensionStatus.REMOVED)
```

Your adapter is responsible for translating `REMOVED` into the
platform-native delete call (e.g. the Meta Custom Audiences delete
endpoint, or the Google Ads `remove` operation). This convention
keeps the Capability surface minimal — no `DELETE_*` capabilities
exist.

### Sync vs async

All Phase 1 Protocols are **synchronous**. If your underlying client
is async, run it on a fresh event loop inside each method — this is
the same pattern used by the built-in `GoogleAdsAdapter` and
`MetaAdsAdapter`:

```python
import asyncio
from collections.abc import Awaitable
from typing import TypeVar

_T = TypeVar("_T")

class MyAdapter:
    @staticmethod
    def _run(coro: Awaitable[_T]) -> _T:
        # Raises RuntimeError if called from inside a running loop —
        # that is the documented Phase 1 contract.
        return asyncio.run(coro)

    def list_campaigns(self, filters=None):
        return self._run(self._client.async_list_campaigns(filters))
```

If a caller is already inside an event loop, `asyncio.run` raises
`RuntimeError`. That is the documented Phase 1 behaviour and is
allowed to propagate.

### Mirroring a built-in surface under a namespaced prefix

The workflow skills name the built-in tools (`meta_ads_campaigns_list`,
`google_ads_performance_report`, …). A provider that is only a different
credential source for a built-in platform can have the skills treat it as
that built-in — full workflow and analysis, not the best-effort plugin path —
by mirroring the built-in surface under a namespaced prefix. The rule the
skills apply is defined in `skills/_mureo-shared/SKILL.md` → *Namespaced
built-in variants*; mirroring means:

- **Name shape.** Every tool is `<builtin_platform>_<suffix>_<operation>`,
  for example `google_ads_<suffix>_campaigns_list` for the built-in
  `google_ads_campaigns_list`. The suffix goes after the built-in platform
  prefix: a name that puts your prefix first (`<suffix>_google_ads_…`, as in
  the delegation example above) is not recognised as a variant.
- **Same operations.** The set of `<operation>`s matches the built-in
  `<builtin_platform>_<operation>` tools.
- **Same input schemas.** Each tool's `inputSchema` matches the built-in
  tool's. Re-exporting the built-in `Tool` definitions with only the name
  changed, and delegating to the built-in handlers as shown above, keeps the
  two in step.

The skills derive the match from the live tool list; there is nothing to
register. A surface that adds, drops or reshapes operations is not a variant
and is treated as a plugin platform. When the built-in and a variant are both
present, the skills use the one whose credentials are configured and never
call both for the same account.

### Exposing operations as MCP tools (`MCPToolProvider`)

Implementing a domain Protocol makes your provider discoverable and
skill-matchable. It does **not**, on its own, publish your operations
as `mcp__mureo__*` tools. MCP exposure is a separate, **opt-in
secondary Protocol** — `mureo.mcp.tool_provider.MCPToolProvider` — that
you implement *in addition to* `BaseProvider` / a domain Protocol:

```python
from mcp.types import TextContent, Tool

class MyAdapter:               # already a CampaignProvider, etc.
    # ... name / display_name / capabilities / Protocol methods ...

    def mcp_tools(self) -> tuple[Tool, ...]:
        # MUST be pure and credential-free: it is called at MCP-server
        # start, before any API key is necessarily present. Return
        # static Tool definitions only — no network, no secret access.
        return MY_TOOLS

    async def handle_mcp_tool(
        self, name: str, arguments: dict
    ) -> list[TextContent]:
        # Called only for tool names you returned from mcp_tools().
        ...
```

`isinstance` (structural, `runtime_checkable`) is how the server
detects the surface, so you do **not** need to import `MCPToolProvider`
— matching the two method shapes is sufficient. This keeps your plugin
working against any mureo release whose server performs the wiring,
without a hard import dependency on it.

Rules the server enforces (a non-conforming provider is skipped with a
`PluginToolWarning`, never fatal):

- **No-arg constructible.** The server does `YourClass()` at startup.
  Resolve credentials lazily on first tool *call*, not in `__init__`.
- **`mcp_tools()` is static / credential-free.** It runs before any
  secret is guaranteed present.
- **`handle_mcp_tool` must be `async`.** A sync handler is rejected at
  collection time (the dispatch path is not fault-isolated).
- **Namespace your tool names.** Prefix every tool with your provider
  name (e.g. `acme_ads_list_campaigns`). Built-in tool names are
  reserved — a colliding plugin tool is dropped (built-ins win), and a
  name already taken by an earlier plugin is dropped (first wins).
  Your **guardrail declarations go with the dropped tool**: mureo keys
  the budget/bid registries and the `readOnlyHint` registry by tool name
  alone, so a dropped tool contributes no declaration and every mureo
  guardrail on that name follows the plugin that won it. The drop is
  reported as a `PluginToolWarning` and on the log, naming both
  distributions and both providers, and it never stops the server —
  but an operator running two bridges that share a generic name like
  `update_campaign` has one of them silently unavailable until they
  look. A prefix is the only reliable fix.

  Reserved means **every** built-in name, including the families an
  operator has switched off with a `MUREO_DISABLE_*` env var. A built-in
  name belongs to mureo whether or not this particular run serves it, so
  a disabled family is not an opening to claim its names — the tool would
  otherwise change owner the moment the operator dropped the flag.
- **Keep `inputSchema` honest — mureo enforces it server-side.** Since
  #324 the dispatcher validates every call against your declared
  `inputSchema` *before* it reaches your handler. Over stdio, `mcp`
  (1.30.0 checked) validates first and rejects a violation with its own
  error result; where mureo's layer is the one that sees the call (an
  `mcp` without `validate_input`, a direct call to `handle_call_tool`,
  the rollback handlers' reversals), it rejects one with `ValueError`.
  Either way the call does not reach your handler. Declare the types
  your handler actually accepts: a
  tool that declares `{"type": "integer"}` but tolerates `"1000"` will
  now have that call rejected before you see it. Beyond schema shape,
  still translate malformed arguments into your own error type rather
  than letting a bare `KeyError`/`ValueError` escape.

  **Your schema is metaschema-checked while the server starts.** mureo
  compiles a built-in tool's validator on that tool's first call, to keep
  the server inside the MCP client's connect budget (#807) — but a
  plugin's is compiled at startup, because you never get a run of
  mureo's CI in which to find out it was wrong. If your `inputSchema` is
  not valid JSON Schema Draft 2020-12, or cannot be compiled for any
  other reason (a `RecursionError` from a `$ref` cycle, say), mureo
  names the tool in a log record and in a `PluginToolWarning` — both,
  because a stdio server captures no warnings by default and because
  only the warning can be promoted to an error. If several of your
  tools have unusable schemas, all of them are named in one report. The
  server still starts and your other tools are unaffected.

  **On the usual path, that startup report is all mureo tells you.**
  Over stdio, `mcp` (1.30.0 checked) validates every call's arguments
  against your `inputSchema` before mureo sees the call, running the
  metaschema check itself, and turns any exception from that into an
  error result. So a broken schema that declares no `$schema`, or
  declares Draft 2020-12, makes **every call to that tool fail** there,
  with the third-party error text, which does not name your tool;
  mureo's own check is never reached, logs nothing and raises no
  warning for those calls, and the strict mode below does not see
  them. If you write `$schema` at all, make it Draft 2020-12: `mcp`
  picks the draft from `$schema`, while mureo's check always uses
  2020-12, so with any other draft the two layers can disagree — a
  schema that declares draft-07 and is invalid only under 2020-12 is
  validated by `mcp` as draft-07, and mureo's check then lets the call
  through unchecked. A `$ref` that resolves to nothing is the case to
  watch: the metaschema check accepts it, so the startup report is
  silent, and it is only resolved when a call is validated — on this
  path, every call that cannot be checked then fails with no report
  from mureo at all.

  mureo's own check is the only one on an `mcp` without
  `validate_input`, on a direct call to `handle_call_tool`, and on the
  rollback handlers' reversals, which go through that direct call.
  There the two kinds of fault go different ways. A schema that is not
  valid Draft 2020-12 costs that one tool its input validation: it
  still dispatches, with whatever arguments the caller sent, straight
  to your handler, so a schema typo quietly removes a guardrail. A
  schema that *is* valid but cannot be used — it fails to compile for
  another reason, or raises when applied to a call — gets the calls it
  cannot check **refused** before your handler runs, with an error
  naming the tool. The first such apply-time refusal is reported on the
  same two channels; under the strict mode below it raises the
  `PluginToolWarning` instead. The rest of your tools are unaffected.

  To make it loud instead, promote the warning to an error **before**
  the server is imported:

  ```python
  import warnings

  from mureo.plugin_warnings import PluginToolWarning

  warnings.filterwarnings("error", category=PluginToolWarning)

  from mureo.mcp.server import main  # now raises on a plugin fault
  ```

  The order is the whole recipe, and the category is named from
  `mureo.plugin_warnings` — importing `mureo.mcp.server` imports the
  server, which collects your plugin, which reports the fault; a filter
  installed after that has nothing left to catch. (`-W
  error::...` cannot be used for this at all: the interpreter cannot
  import a non-builtin category while parsing `-W` and skips the option
  with `Invalid -W option ignored`.)

  Better still, validate your schemas in your own CI with
  `jsonschema.Draft202012Validator.check_schema(tool.inputSchema)` for
  every tool `mcp_tools()` returns, and you will never need either.

  **What your module may import from `mureo.mcp` at module level.** Any
  `mureo.mcp` submodule (`mureo.mcp.tools_google_ads`,
  `mureo.mcp.credential_source`, `mureo.mcp.tool_checks`, ...) and the
  three stored-call checks (`from mureo.mcp import check_tool_call,
  in_ops_history_scope, writes_to_platform`): importing the `mureo.mcp`
  package or one of its submodules does not import the server (#1064).
  Do not import `mureo.mcp.server`, or `handle_call_tool`,
  `handle_list_tools` or `main` from `mureo.mcp`, at module level: each
  imports the server, which runs discovery while your module is still
  being loaded, and the registry drops your provider as a partially
  initialized module for the whole process. The three checks answer from
  the dispatcher's own tables, so they raise `RuntimeError` until
  `mureo.mcp.server` has been imported; inside `handle_mcp_tool` it
  always has been.
  Do not map that `RuntimeError` to a default answer: it means the
  question could not be asked, not that the tool is read-only or the
  call is valid.

  **Keep your module's import cheap: it happens while the MCP server
  is still importing.** `collect_plugin_tools()` runs during `import
  mureo.mcp.server` — it loads your entry point, imports your module,
  instantiates your provider class and calls `mcp_tools()`, all before
  the server can answer `initialize`. Whatever your module imports at
  module scope is therefore spent out of the client's connect budget
  (30,000 ms in Claude Code, not negotiable from inside the server),
  and mureo cannot defer an import that you make.

  The import that matters is your platform client / SDK. Measured on
  one development machine on 2026-10-08 (CPython 3.10, the import's
  own CPU via `time.process_time` inside a child interpreter, min of 5
  runs, bytecode cache warm, `jsonschema`'s own import included),
  `import mureo.mcp.server` costs **1.1 s and
  loads 882 modules** with no plugins installed. With one provider
  plugin that writes `from mureo.google_ads import GoogleAdsApiClient`
  at module scope, the same import costs **2.4 s and loads 2229** —
  1149 of them platform SDK, gRPC, crypto and protobuf modules, loaded
  for an API call that may never come. mureo itself used to pay exactly
  this bill on its own import path and stopped (#807); a plugin that
  keeps paying it puts most of the cost back.

  So import your client under `TYPE_CHECKING`, or inside the method
  that uses it:

  ```python
  from typing import TYPE_CHECKING

  if TYPE_CHECKING:
      from acme_ads_sdk import AcmeClient      # annotations only

  class AcmeAdapter:
      def mcp_tools(self) -> tuple[Tool, ...]:
          return MY_TOOLS                      # static, no SDK needed

      async def handle_mcp_tool(self, name, arguments):
          from acme_ads_sdk import AcmeClient  # paid on first call
          ...
  ```

  Your `__init__` is on the same path: it runs during collection, so it
  must not construct a client, read files or reach for process-wide
  state either. `mcp_tools()` is already required to be pure and
  credential-free — treat the module's imports and the constructor the
  same way.

  mureo's own guard (`tests/test_mcp_startup_budget.py`) charges each
  platform-SDK import to the module that asked for it, so your plugin's
  imports never fail mureo's tests and mureo's never look like yours.
  Which also means nothing on mureo's side will tell you about this
  one: it is the half of #807 that only a plugin author can fix.

Sync clients: run blocking work off the event loop with
`asyncio.to_thread(...)` inside `handle_mcp_tool` so you do not block
the MCP server.

This is an **opt-in, hand-written** surface (the plugin author writes
the `Tool` schemas). Auto-generating tools from the domain Protocol is
intentionally *not* done — it cannot express platform-specific
operations that fall outside the shared Protocol, which hand-written
`mcp_tools()` can. See `docs/mcp-server.md` for the server-side view.

#### Safety treatment of plugin tool calls (mureo applies this for you)

Every plugin tool call is, automatically and without you opting in:

- **Audited** — appended (secret-masked) to `~/.mureo/plugin_audit.jsonl`.
  `ok` records whether the dispatch raised; a raised exception is
  recorded as `mureo.core.tool_failure.exception_text(exc)` (the curated
  platform message when the exception carries `failure.errors`, else its
  message), never its `repr`. If your handler reports a
  platform-side refusal *without* raising, return it as mureo's canonical
  `API error: ...` text envelope: the record is then additionally marked
  `platform_ok: false` with the reason, and the call is **not** promoted
  into `action_log` — nothing changed, so nothing is logged as a change.
- **Throttled** — a conservative shared token bucket gates the plugin
  dispatch path. mureo never crashes on, nor silently swallows, a
  plugin exception: it is recorded then re-raised unchanged.

You can refine this purely with **standard MCP `Tool` metadata** — no
mureo-specific Protocol method:

- `annotations=ToolAnnotations(readOnlyHint=True)` → the tool is a
  read; it stays in the jsonl audit only. `readOnlyHint=False` → it
  mutates. **Either way the declaration is believed verbatim.**
- **No `readOnlyHint` at all** (no annotations, or annotations that omit
  it) → the tool NAME decides, via mureo's shared read vocabulary
  (`list_` / `get_` / `analyze_` / `diagnose_` / `inspect_` / `report_` /
  `check_` / `search_` / `query_`, anchored per hyphen-delimited
  namespace segment). A name that does not read as a read falls through
  to the conservative ***mutating*** default. Declare the hint if you
  care — the name fallback exists for bridged surfaces that cannot.
- A *mutating* call is additionally promoted into `STATE.json`'s
  `action_log` (`platform="plugin:<your-dist>:<provider>"`, the
  canonical key in Section 14) **only when a
  `STATE.json` already exists in the cwd** — mureo never creates one
  just because a plugin ran. This makes plugin mutations visible to
  the agent / strategy review / `rollback_plan_get` like a built-in
  op.
- Optional `_meta={"mureo": {...}}` (the canonical alias; the
  intuitive `meta=` spelling is also accepted):
  - `"reversal": {"operation": "...", "params": {...}}` — recorded
    verbatim into the entry's `reversible_params`. Since #324 this is
    **executable**, not audit-only: `rollback_plan_get` builds a real
    reversal when `operation` names a *registered, non-destructive*
    tool — a built-in from mureo's rollback allow-list, or a registered
    plugin tool (normally one of your own; mureo checks that the tool is
    registered, not which plugin registered it). (An `operation` naming
    an unregistered or destructive tool is still recorded for audit but
    is not applied.) The reversal's params are bounded by the target
    tool's declared top-level `inputSchema` property names; a plugin
    tool that declares none has no bound when the plan is built, and
    its params are validated when the reversal runs.
  - **Runtime-correct reversal** (`MCPReversibleToolProvider`, #327/#328)
    — a *static* `reversal` cannot know the entity id the platform will
    mint, nor the prior state you are about to overwrite. Implement the
    optional `capture_reversal` method on your provider and mureo calls
    it **before** the mutation, recording what you return instead of the
    static hint:

    ```python
    class AcmeAdsProvider:
        async def capture_reversal(
            self, name: str, arguments: dict[str, Any]
        ) -> dict[str, Any] | None:
            """Return the reversal for the call about to run, or None."""
            if name != "acme_ads_set_campaign_status":
                return None
            prior = await self._client.get_campaign(arguments["campaign_id"])
            return {
                "operation": "acme_ads_set_campaign_status",
                "params": {
                    "campaign_id": arguments["campaign_id"],
                    "status": prior["status"],  # the state we are replacing
                },
            }
    ```

    The method is `async`. Return `None` to fall back to the static hint.
    It is best-effort: an exception is logged and the mutation proceeds
    with the static hint (auditing must never break the call). For
    `rollback_apply` to execute it, the same rules as the static hint
    apply: `operation` must name a registered, non-destructive tool (an
    allow-listed built-in or a registered plugin tool), and `params`
    may carry only the top-level property names that tool declares.
    A provider that does not
    implement it keeps its static `meta["mureo"]["reversal"]` behavior
    unchanged.
  - `"throttle": {"rate": <float>, "burst": <int>, "hourly_limit": <int|null>}`
    — a dedicated bucket for that tool; malformed/absent ⇒ shared
    default.
  - `"observation_days": <positive int>` — the outcome-review window
    for a mutating call. Absent/malformed ⇒ a conservative 14-day
    default. The promoted `action_log` entry's `observation_due` is set
    from this so daily-check's evidence step reviews the outcome like a
    built-in write (no `metrics_at_action` baseline ⇒ reviewed
    qualitatively).
  - `"identity": {"campaign_id": "<argument key>", "ad_id": "<argument key>",
    "entity_type": "<literal kind>", "entity_id": "<argument key>"}` — declares
    which mutation arguments identify the target recorded in `action_log`.
    `campaign_id` and `ad_id` are independently optional. `entity_type` and
    `entity_id` must be declared together; use the generic pair for ad groups,
    ad sets, placements, or another platform-specific sub-campaign entity.
    Common argument names (`campaign_id`, `campaignId`, `ad_id`, `adId`, and
    standard ad-group/ad-set/placement spellings) are detected without a
    declaration. An undeclared `ad_id` is treated as the canonical target, so
    a parent `ad_group_id` / `ad_set_id` required only as API context does not
    broaden the observation guard. An explicit generic declaration wins when
    the actual target is something else. Declare identity when your provider
    uses different names so daily-check can suppress repeated changes to the
    same target on the same platform while its observation window is open.
  - `"budget": {"daily": "<key or path>", "lifetime": "<key or path>",
    "current": "<key>", "unit": "currency"|"micros"}` — **declare where
    your tool carries its budget so `STRATEGY.md` `## Guardrails` caps
    are enforced on your platform too** (#414). See the next section.
  - `"bid": {"bid_amount": "<key or path>", "cpc_bid": "<key or path>",
    "unit": "currency"|"micros"}` — the bid twin of `budget`: **declare
    where your tool carries its proposed bid so the `max_bid_amount_per_ad_set`
    / `max_cpc_bid_per_ad_group` caps are enforced on your platform too**.
    See the bid-declarations section below.
  - `"guidance": "<one paragraph>"` — a note to the agent saying when to
    consider using this tool, rendered into the server's always-on
    `instructions` under the tool's name. At most 400 characters, one line
    (no line boundary of any kind), on a tool name of 1–128 characters from
    `[A-Za-z0-9_.-]`; an unusable note is dropped with a `PluginToolWarning`. Prose
    only — it changes nothing about how the call is classified or gated.
    See [Always-on tool notes](#always-on-tool-notes-optional).

##### Budget declarations — getting your platform under the Guardrails

mureo's built-in `StrategyPolicyGate` blocks any mutation that violates
the operator's `## Guardrails` (`max_daily_budget_per_campaign`,
`max_daily_budget_increase_pct`, `max_lifetime_budget_per_campaign`,
`blocked_operations`) **before dispatch**. To find the proposed budget it
scans the argument keys the built-in Google/Meta tools use.

If your tool spells its budget any other way, the gate finds nothing and
treats the call as "no budget proposed" — it is **allowed through with no
error and no warning**, and the operator who wrote a cap believes it is
protecting your platform when it is not. Declare your keys and that
silent gap closes:

```python
Tool(
    name="acme_ads_update_budget",
    description="Update a campaign's daily budget.",
    inputSchema={
        "type": "object",
        "properties": {
            "campaign_id": {"type": "string"},
            "daily_budget_micros": {"type": "integer"},
            "current_budget_micros": {"type": "integer"},
        },
        "required": ["campaign_id", "daily_budget_micros"],
    },
    _meta={
        "mureo": {
            "budget": {
                "daily": "daily_budget_micros",
                "current": "current_budget_micros",
                "unit": "micros",
            }
        }
    },
)
```

- `daily` / `lifetime` — the argument key carrying the proposed daily /
  lifetime (period-total) budget. At least one is required.
- `current` — optional, and usually unnecessary: the key carrying the
  *existing* daily budget. You only need it if your **tool itself** takes
  the current budget as an argument under some other name. Leave it out
  and mureo keeps reading its own `current_daily_budget` convention (in
  currency units), which is what the skills pass on every budget
  mutation — so `max_daily_budget_increase_pct` keeps working.
- `unit` — `"currency"` (default) or `"micros"` (the value is divided by
  1,000,000). Stringified numbers (`"20000"`) are accepted. Note this
  describes **your declared keys** only. The convention keys mureo reads
  for itself (`current_daily_budget`, `projected_total_daily_budget`) are
  always currency units, so a micros tool does not restate them — and
  should not declare `current: "current_daily_budget"` alongside
  `unit: "micros"`, which would divide that baseline by 1e6 and report a
  ¥10,000 → ¥15,000 raise as a 149,999,900% one.

###### Nested arguments

A tool that takes the platform's request object under one argument carries
its budget below the top level. Name that budget by **path** (#868):

```python
Tool(
    name="acme_ads_update_campaign_native",
    description="Update a campaign with the platform's own request body.",
    inputSchema={
        "type": "object",
        "properties": {
            "campaign_id": {"type": "string"},
            "body": {"type": "object"},
        },
        "required": ["campaign_id", "body"],
    },
    _meta={
        "mureo": {
            "budget": {
                "daily": "body.daily_budget_micros",
                "lifetime": "body.spending_limit_micros",
                "unit": "micros",
            }
        }
    },
)
```

- **Syntax.** `.` steps into an object by exact key; a `[]` suffix on a
  segment steps into every item of that array (`body.campaigns[].budget`);
  a `*` segment steps into every value of an object whose keys are data
  (`body.budgets.*.amount`). A channel may also take a list of paths
  (`"daily": ["body.budget.amount", "body.daily_budget"]`) — alternatives
  for the one channel. Across every path and every array item, the
  **largest** amount found is the one compared against the cap.
- **`current` is flat only.** A path or a list there rejects the whole
  declaration.
- **A path that reaches an object or an array makes the gate deny**, exactly
  as a flat key holding a nested object does. A path that reaches nothing,
  or `null` / a blank string, means "no budget proposed on that channel".
- **A path declaration replaces the built-in scan exactly as a flat key
  does** — every semantic in the list below applies to it unchanged.
- A malformed path (`"body..daily"`, a stray bracket such as `"items[0]"`,
  `*` glued to a name, whitespace inside a segment such as `"body. daily"`)
  rejects the whole declaration.
- A key containing `.`, `[`, `]`, `*` or whitespace is read as a path: a key
  named `"daily.budget"` is read as `daily` → `budget`. It is **also** still
  matched literally at the top level, so a declaration written before paths
  existed, for an argument really named `"daily.budget"`, keeps its cap.

**A path that matches nothing is "no budget proposed"** — the same as a flat
key that is absent. Because the declaration *replaces* the scan, a typo in a
path silently removes the cap for that tool. Pin every declared path in your
own test suite — **test an over-cap call**:

1. Write a temporary `STRATEGY.md` carrying a `## Guardrails` cap
   (`- max_daily_budget_per_campaign: 50000`) and run the test from its
   directory.
2. With your plugin installed, import `mureo.mcp.server` (it registers your
   `_meta` declarations at import) and call
   `StrategyPolicyGate().evaluate("acme_ads_update_campaign_native", {"body": {"daily_budget_micros": 60_000_000_000}})`.
3. Assert the decision's `allowed` is `False`; repeat for every channel and
   every alternative path you declared.

Semantics worth knowing before you declare:

- **A declaration replaces the built-in key scan for the budgets your tool
  proposes (`daily`, `lifetime`) — for *every* one of them, not only the
  ones you name.** Your vocabulary is authoritative, so an unrelated field
  spelled `amount` cannot false-trip a cap. The corollary: if your tool
  also carries a *lifetime* budget, declare `lifetime` — declaring only
  `daily` opts the tool out of the built-in `lifetime_budget` /
  `total_amount` scan as well.
- **What the *caller* supplies is the exception.** The existing daily
  budget (`current_daily_budget`) and the account-wide projected total
  (`projected_total_daily_budget`) are not budgets your tool proposes —
  they are context the skills compute and pass. A declaration does not
  replace them, so declaring `daily` never silently switches
  `max_daily_budget_increase_pct` or `max_total_daily_budget` off. The
  projected total has no declaration key at all, by design.
- **A declared key that is present but unreadable makes the gate deny.**
  `inf`, `nan`, a bool, a non-numeric string, a nested object under your
  declared key ⇒ the cap cannot be verified, so the call is refused with
  a clear reason rather than waved through. (An *absent* key — or `null`
  / a blank string — simply means "no budget proposed on that channel"
  and is not a denial.)
- **A malformed declaration is rejected whole**, never half-applied, and
  undeclared tools keep today's behavior byte-identical.

If a declaration fits your tools, you do **not** need to register your own
`mureo.policy_gates` entry for budget enforcement — declare the keys and the
one built-in gate does it. Some tool shapes it cannot fit; the next section
is for those.

##### Bid declarations — getting your bids under the Guardrails

Bids have the same gap budgets did, and the same fix. The built-in gate also
enforces two **bid** caps — `max_bid_amount_per_ad_set` (a per-auction
ceiling) and `max_cpc_bid_per_ad_group` (like Google's `cpc_bid_micros` after
÷1e6). Both are in **account-currency units** whenever the operator declared
a `currency` bullet in `## Guardrails` (#783); without one,
`max_bid_amount_per_ad_set` is still read in the account's **minor** units,
the unit Meta's own `bid_amount` carries. A bid is a per-auction ceiling, not a spend
budget, so it gets its own caps. To find the proposed bid the gate scans the
built-in Meta/Google keys; if your tool spells its bid any other way, the call
is treated as "no bid proposed" and **allowed through with no error and no
warning**. Declare your keys and that gap closes too:

```python
Tool(
    name="acme_ads_update_bid",
    description="Update an ad group's max CPC bid.",
    inputSchema={
        "type": "object",
        "properties": {
            "ad_group_id": {"type": "string"},
            "bid_cap_micros": {"type": "integer"},
        },
        "required": ["ad_group_id", "bid_cap_micros"],
    },
    _meta={"mureo": {"bid": {"cpc_bid": "bid_cap_micros", "unit": "micros"}}},
)
```

- `bid_amount` — the argument key carrying a bid capped by
  `max_bid_amount_per_ad_set`. Your value is used as declared (÷1e6 when
  `unit` is `micros`) and is never converted out of minor units — that
  conversion applies to Meta's built-in `bid_amount` only, because you state
  your own unit here. So carry the same unit the operator's cap is written in:
  account-currency units when they declared a `currency`, the account's minor
  units when they did not.
- `cpc_bid` — the argument key carrying a bid capped by
  `max_cpc_bid_per_ad_group`, compared in account-currency units (like
  Google's `cpc_bid_micros` after ÷1e6). At least one of `bid_amount` /
  `cpc_bid` is required.
- `unit` — `"currency"` (default) or `"micros"` (the value is divided by
  1,000,000). The channel you name decides **which** cap constrains the bid;
  `unit` decides its **units** — set `micros` when your value is in micros so
  it lands in the cap's comparison unit, exactly as the built-in
  `cpc_bid_micros` path does. Stringified numbers (`"20000"`) are accepted.
  One declaration carries one unit for both channels; a bid tool proposes a
  single bid, so the common case names exactly one channel.

The rest of the semantics match a budget declaration:

- **A declaration replaces the built-in bid key scan for that tool**, so an
  unrelated field spelled `bid_amount` cannot false-trip a cap. (Unlike
  budgets there are no caller-supplied convention keys, so it replaces the
  whole bid scan.)
- **A declared key that is present but unreadable makes the gate deny.** `inf`,
  `nan`, a bool, a non-numeric string, or a nested object under your declared
  key ⇒ the cap cannot be verified, so the call is refused rather than waved
  through, through the same fail-closed choke point the built-in scan uses. An
  *absent* key — or `null` / a blank string — simply means "no bid proposed".
- **A malformed declaration is rejected whole**, never half-applied, and
  undeclared tools keep today's behavior byte-identical.

A bid nested inside a request `body` is declared by path, with the same
syntax and the same rules as a budget (see *Nested arguments* above):
`"cpc_bid": "body.bid.cpc_micros"`, or a list of alternative paths.

##### When a declaration cannot express your rule

A declaration names where your tool carries a figure — a top-level key or,
for a nested budget or bid, a path (see *Nested arguments* above). Declare
by path first: a native passthrough tool that takes the platform's raw
request body declares `"daily": "body.daily_budget"` and needs no gate of
its own. Two shapes remain outside what a declaration can express (#417):

- **The budget is derived.** Your mapper computes a figure the caller never
  typed (say `monthly = daily × multiplier`) and sends it to the platform.
  It is not an argument at all, so no key or path can name it — and it is
  real spend, so a cap must reach it.
- **The rule is not a cap on a figure.** A write can lift spend without
  naming an amount — say, an update that clears a campaign's spending limit.
  A declaration reads a cleared (`null`) value as "no budget proposed", so no
  cap fires; refusing that write is a rule of its own.

For these, register a gate on the `mureo.policy_gates` entry-point. For a
derived figure it **normalizes and delegates**: project your budget onto the
canonical keys mureo already reads, and hand the decision straight back to
`StrategyPolicyGate`. Your gate supplies **keys, not a policy** — cap
comparison, `STRATEGY.md` parsing, the TTL cache and the fail-closed rules
keep a single owner, so upstream fixes to guardrail semantics reach your
platform without you touching anything.

```python
# mureo_acme_ads/policy.py
import logging
from typing import Any

from mureo.core.policy import PolicyDecision

logger = logging.getLogger(__name__)

# The key mureo's built-in scan reads. Normalise to the operator's currency
# units, so a refusal quotes figures they recognise.
_CANONICAL_PERIOD = "lifetime_budget"


def normalize_budget_arguments(
    tool_name: str, arguments: dict[str, Any]
) -> dict[str, float]:
    """Project this call's proposed budgets onto the keys mureo reads.

    Pure; never mutates ``arguments``. Returns ``{}`` when the call proposes
    no budget (a read, a bid change, a partial update that leaves the budget
    alone) so the gate abstains rather than inventing a figure to judge.
    """
    if tool_name != "acme_ads_update_campaign":
        return {}
    daily = arguments.get("daily_budget")
    multiplier = arguments.get("pacing_multiplier")
    for value in (daily, multiplier):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return {}
    # The mapper sends the platform a period budget the caller never typed.
    return {_CANONICAL_PERIOD: float(daily) * float(multiplier)}


class AcmeBudgetPolicyGate:
    """Conforms to ``mureo.core.policy.PolicyGate``. Holds no state."""

    def evaluate(self, tool_name: str, arguments: dict[str, Any]) -> PolicyDecision:
        normalized: dict[str, float] = {}
        try:
            normalized = normalize_budget_arguments(tool_name, arguments)
            if not normalized:
                return PolicyDecision(allowed=True)
            from mureo.policy.strategy_gate import StrategyPolicyGate

            return StrategyPolicyGate().evaluate(
                tool_name, {**arguments, **normalized}
            )
        except Exception:  # the gate ABI is fail-open — but never in silence
            logger.warning(
                "budget guardrail could not be evaluated for '%s'; allowing the "
                "call. The STRATEGY.md cap(s) covering %s are NOT enforced here.",
                tool_name,
                ", ".join(sorted(normalized)) or "(none resolved)",
                exc_info=True,
            )
            return PolicyDecision(allowed=True)
```

```toml
[project.entry-points."mureo.policy_gates"]
acme_budget = "mureo_acme_ads.policy:AcmeBudgetPolicyGate"
```

Rules for a gate of this kind:

- **Supply keys, never a cap comparison.** Do not re-implement cap
  comparison or its refusal messages. The moment your gate compares a figure
  against a cap itself, mureo's guardrail semantics are forked and upstream
  fixes stop reaching you. A rule that is not a cap (refusing a write that
  clears a limit) is the one thing such a gate decides on its own.
- **Pure and fast.** It runs on *every* tool call. No network, no
  credential access — so a cap needing a figure your tool does not carry
  and you cannot compute offline (`max_daily_budget_increase_pct` wants the
  campaign's *current* budget; `max_total_daily_budget` wants an
  account-wide projection) is simply out of reach. Say so in your docs
  rather than fetching it.
- **Never raise.** The ABI treats a raising gate as broken and abstains
  anyway; raising *deliberately* would block every mutation on your
  platform — an outage dressed up as a guardrail. Log the caps that went
  unenforced, and allow.
- **Cover every path to the same spend.** If two tools reach one budget
  (an ergonomic wrapper and its native twin), normalize both. A refusal
  names the cap it hit, so an agent refused on one tool will otherwise
  retry through the other and commit the identical body.
- **Do not also declare the figure you inject.** A declaration replaces the
  built-in scan for the proposed budgets, which would switch off the very
  keys a normalize-and-delegate gate injects. Pick one mechanism per tool,
  and pin the choice with a test. A gate that only refuses a non-cap write
  injects nothing, so it sits alongside a declaration.
- **Your module is imported once; your class is constructed per call.**
  mureo enumerates and `load()`s the entry point on the first dispatch and
  memoizes the class (#633), so module-level work happens once — but
  `__init__` runs on every tool call and instance attributes never survive
  it. Keep `__init__` empty; put any cross-call cache on a class attribute.
  Installing or uninstalling your package while a server runs does not
  change the gate set until restart, exactly as it does not change the tool
  set.

**Structural strategy parity (mutating tools).** A mutating plugin
call gets the same *structural* strategy handling as a built-in write:
the agent must confirm it with the user and gate it against
`STRATEGY.md` (Operation Mode / Goals) before running it, the call is
audited, promoted to `action_log`, given an observation window for
automatic outcome review, and may record a rollback hint — **the same
channel built-ins use**.

What is **not** generically possible (and is not claimed): mureo's
platform-specific analytics (anomaly detection, `result_indicator`
CV-mismatch, RSA-asset audit, rule-based scoring). Those are
hand-written per built-in; matching their
depth for your platform requires authoring platform-specific skill
logic — mureo cannot synthesise it for an unknown platform. Executable
rollback requires a declared or captured reversal (see above).

---

## 4. Capabilities

Defined in `mureo.core.providers.capabilities.Capability`. The enum
values are snake_case strings forming a stable ABI — they appear
verbatim in skill frontmatter and in `entry.capabilities` introspection.

### The 13 Phase 1 capabilities

| Value | Meaning |
|---|---|
| `read_campaigns` | List / read campaign metadata. |
| `read_performance` | Day-grain performance reporting. |
| `read_keywords` | List keywords on a campaign. |
| `read_search_terms` | Read search-term reports (actual user queries). |
| `read_audiences` | List / read audience metadata. |
| `read_extensions` | List ad extensions. |
| `write_budget` | Set daily / lifetime budget on a campaign. |
| `write_bid` | Set bidding parameters. |
| `write_creative` | Create / update ads and creatives. |
| `write_keywords` | Add / pause keywords. |
| `write_audiences` | Create / remove audiences. |
| `write_extensions` | Add / remove ad extensions. |
| `write_campaign_status` | Pause / resume / remove campaigns and ads (covers deletion). |

Add the enum members to your `capabilities` frozenset for the
operations your adapter actually supports:

```python
from mureo.core.providers import Capability

capabilities: frozenset[Capability] = frozenset(
    {
        Capability.READ_CAMPAIGNS,
        Capability.READ_PERFORMANCE,
        Capability.WRITE_BUDGET,
        Capability.WRITE_CAMPAIGN_STATUS,
    }
)
```

### Implementing a Protocol vs declaring a Capability

These are independent decisions:

| Combination | Effect |
|---|---|
| Implement `CampaignProvider` AND declare `WRITE_BUDGET` | Skills needing `write_budget` can run; `create_campaign` is callable. |
| Implement `CampaignProvider` but DON'T declare `WRITE_BUDGET` | Skills needing `write_budget` see your provider as `unavailable`. |
| Don't implement `CampaignProvider` but declare `WRITE_BUDGET` | The matcher will say "executable" but calls fail at runtime — **do not do this**. |

Rule: only declare a capability if your adapter actually implements
the corresponding methods. The matcher trusts your declared set; it
does not introspect method bodies.

### Capability ↔ method mapping

| Capability | Methods it gates |
|---|---|
| `READ_CAMPAIGNS` | `list_campaigns`, `get_campaign`, `list_ads`, `get_ad` |
| `READ_PERFORMANCE` | `daily_report` |
| `READ_KEYWORDS` | `list_keywords` |
| `READ_SEARCH_TERMS` | `search_terms` |
| `READ_AUDIENCES` | `list_audiences`, `get_audience` |
| `READ_EXTENSIONS` | `list_extensions` |
| `WRITE_BUDGET` | `create_campaign`, `update_campaign` (budget field) |
| `WRITE_CREATIVE` | `create_ad`, `update_ad` |
| `WRITE_KEYWORDS` | `add_keywords`, `set_keyword_status` |
| `WRITE_AUDIENCES` | `create_audience`, `set_audience_status` |
| `WRITE_EXTENSIONS` | `add_extension`, `set_extension_status` |
| `WRITE_CAMPAIGN_STATUS` | `set_ad_status`, plus campaign-level status writes; covers `REMOVED` (delete-via-status) |
| `WRITE_BID` | Reserved for bid-strategy mutations; surfaces in Phase 2. |

### Parsing capability tokens (for skill frontmatter or config files)

```python
from mureo.core.providers import parse_capability, parse_capabilities

parse_capability("read_campaigns")
# -> Capability.READ_CAMPAIGNS

parse_capabilities(["read_campaigns", "write_budget"])
# -> frozenset({Capability.READ_CAMPAIGNS, Capability.WRITE_BUDGET})

parse_capability("read_campaign")
# -> ValueError: unknown capability: 'read_campaign'. Did you mean: read_campaigns, write_campaign_status? ...
```

Both helpers raise `ValueError` with close-match suggestions on
unknown tokens, so config-file errors surface with actionable
messages.

---

## 5. Models: frozen dataclasses and enums

Defined in `mureo.core.providers.models`. Every entity is
`@dataclass(frozen=True)`; every enum is a `StrEnum` (with a 3.10
backport shim). Collection fields use `tuple[T, ...]`, never
`list[T]`, so adapters cannot accidentally hand a mutable container
across the Protocol boundary.

### Read-side entities

These are what providers **return**:

| Dataclass | Used by |
|---|---|
| `Campaign` | `list_campaigns`, `get_campaign`, `create_campaign`, `update_campaign` |
| `Ad` | `list_ads`, `get_ad`, `create_ad`, `update_ad`, `set_ad_status` |
| `Keyword` | `list_keywords`, `add_keywords`, `set_keyword_status` |
| `SearchTerm` | `search_terms` |
| `Audience` | `list_audiences`, `get_audience`, `create_audience`, `set_audience_status` |
| `Extension` | `list_extensions`, `add_extension`, `set_extension_status` |
| `DailyReportRow` | `daily_report` |

### Write-side DTOs

These are what providers **accept**:

| Dataclass | Used by |
|---|---|
| `CampaignFilters` | `list_campaigns` (optional filter argument; all fields optional) |
| `CreateCampaignRequest` / `UpdateCampaignRequest` | campaign mutation |
| `CreateAdRequest` / `UpdateAdRequest` | ad mutation |
| `KeywordSpec` | `add_keywords` (immutable creation spec) |
| `CreateAudienceRequest` | `create_audience` |
| `ExtensionRequest` | `add_extension` |

### Enums

| Enum | Members | Notes |
|---|---|---|
| `CampaignStatus` | `ENABLED`, `PAUSED`, `REMOVED` | `REMOVED` is the delete signal. |
| `AdStatus` | `ENABLED`, `PAUSED`, `REMOVED` | Same convention. |
| `KeywordStatus` | `ENABLED`, `PAUSED`, `REMOVED` | Same convention. |
| `AudienceStatus` | `ENABLED`, `REMOVED` | No `PAUSED` (audiences cannot be paused). |
| `ExtensionStatus` | `ENABLED`, `PAUSED`, `REMOVED` | Same convention. |
| `ExtensionKind` | `SITELINK`, `CALLOUT`, `CONVERSION` | Type-safe dispatch in `list_extensions` / `add_extension`. |
| `KeywordMatchType` | `EXACT`, `PHRASE`, `BROAD` | |
| `BidStrategy` | `MANUAL_CPC`, `TARGET_CPA`, `MAXIMIZE_CONVERSIONS`, `NOT_APPLICABLE` | `NOT_APPLICABLE` is for a platform that does not select delivery by a bid — report it instead of the closest-looking auction member. `None` still means *unknown / not fetched*, which is a different statement; read-side only (adapters reject it on a create/update request). |

### Currency and date conventions

- **Money**: integer "micros" (1/1,000,000 of the account currency)
  on every monetary field (`daily_budget_micros`, `cost_micros`,
  `cpc_bid_micros`). If your platform uses cents or full units, your
  adapter is responsible for converting at its boundary. A future
  `Money(amount_minor: int, currency: str)` abstraction may replace
  raw `_micros` fields in Phase 2; the change will be additive.
- **Dates**: `datetime.date` (day-grain in the account's timezone) on
  every reporting / scheduling field. No `int` epoch seconds at the
  Protocol boundary.
- **Reporting windows in MCP tool arguments**: a plugin tool that takes
  a reporting window names the argument `period` and accepts an
  explicit range as `YYYY-MM-DD..YYYY-MM-DD` (both endpoints
  inclusive), the spelling the built-in Google Ads and Meta Ads tools
  share.

### Constructing entities

```python
from datetime import date

from mureo.core.providers import (
    Campaign,
    CampaignStatus,
    DailyReportRow,
)

campaign = Campaign(
    id="123",
    account_id="987",
    name="Holiday Sale 2026",
    status=CampaignStatus.ENABLED,
    daily_budget_micros=50_000_000,  # 50 units of account currency
)

row = DailyReportRow(
    date=date(2026, 5, 14),
    impressions=12_345,
    clicks=678,
    cost_micros=4_500_000,
    conversions=12.5,
)
```

Because every dataclass is frozen, mutating fields raises
`dataclasses.FrozenInstanceError` — use `dataclasses.replace(...)` to
produce a modified copy.

---

## 6. Skill matching

> **Not for platform semantics.** Skills are matched on their
> `description` and read on demand, so a skill is never guaranteed to be
> in play while a routine report is written. If what you need to say is
> "this is how my platform works, do not assume otherwise", register a
> `PlatformModel` (Section 3), which is rendered on the always-on route;
> to say when one of your own tools should be considered, declare an
> always-on tool note (`guidance`, Section 3). Skills are
> for what to *do*, not for what is *true*.

mureo ships built-in skills (in
`mureo/_data/skills/<skill>/SKILL.md`) and supports third-party
skills via the `mureo.skills` entry-points group. Each skill is a
markdown file with YAML frontmatter declaring what it does and which
capabilities it needs.

### SKILL.md frontmatter

```yaml
---
name: my-skill
description: "Run analysis X on the connected ad accounts. Use when the user asks for ..."
capabilities:
  required:
    - read_campaigns
    - read_performance
  advisory_mode:
    - read_campaigns
metadata:
  version: "0.1.0"
---

# My Skill

(prose body — agent reads this as the skill prompt)
```

Frontmatter keys consumed by the parser:

- `name` (required) — matches `^_?[a-z][a-z0-9_-]*$`. Hyphens and a
  single leading underscore are allowed (skill names differ from
  provider names; see [ABI-stability.md](./ABI-stability.md) for the
  rationale).
- `description` (required) — non-empty string.
- `capabilities.required` — list of capability tokens needed for full
  execution. Empty / absent means the skill is universally executable.
- `capabilities.advisory_mode` — list of capability tokens that are
  sufficient for advisory (read-only) execution. Must be a subset of
  `required`.

Any other top-level keys (e.g. `metadata`) are preserved in
`SkillEntry.extra` for forward compatibility.

### Three-bucket classification

`mureo.core.skills.match_skills(skills, provider)` returns a
`SkillMatch` with three sorted tuples:

| Bucket | Condition |
|---|---|
| `executable` | `skill.required_capabilities <= provider.capabilities` (or skill declares no requirements). |
| `advisory_only` | Skill is NOT executable AND `skill.advisory_mode_capabilities` is non-empty AND it is a subset of provider capabilities. |
| `unavailable` | Otherwise. |

The inverse query (`providers_for_skill(skill, registry)`) returns a
`ProviderMatch` with the same three buckets, but enumerating
providers instead of skills.

### Worked example

```python
from mureo.core.providers import (
    Capability,
    discover_providers,
    get_provider,
)
from mureo.core.skills import discover_skills, match_skills

discover_providers()
discover_skills()

provider = get_provider("acme_ads")
skills = discover_skills()
match = match_skills(skills, provider)

print("Executable:", [s.name for s in match.executable])
print("Advisory:  ", [s.name for s in match.advisory_only])
print("Unavail.:  ", [s.name for s in match.unavailable])
```

### Skill name vs provider name regex (do not confuse them)

| Identifier | Regex | Example |
|---|---|---|
| Provider `name` | `^[a-z][a-z0-9_]*$` | `acme_ads` |
| Skill `name`    | `^_?[a-z][a-z0-9_-]*$` | `_mureo-shared`, `daily-check` |

The skill regex is deliberately looser because the in-tree skills
already use hyphens and a single leading underscore (`_mureo-shared`,
`daily-check`, `weekly-report`). Provider names map to Python tool
prefixes and must remain snake_case identifiers.

---

## 7. Distribution patterns

mureo discovers providers via Python's standard entry-points
mechanism, so any installation channel pip supports is automatically
supported here. Four common patterns:

### 7.1 Public PyPI

The simplest path. Publish your plugin to PyPI; users install with:

```bash
pip install mureo-acme-ads
```

After installation, mureo picks up the `mureo.providers` entry point
automatically on the next `discover_providers()` call. No mureo
config change is required.

### 7.2 Private package index

For closed-source platforms or enterprise deployments. Host your
package on a private PyPI / GitHub Packages / AWS CodeArtifact /
Artifactory / etc., then:

```bash
pip install --index-url https://pypi.example.com/simple/ mureo-acme-ads
# or:
pip install --extra-index-url https://pypi.example.com/simple/ mureo-acme-ads
```

The plugin still goes through the same entry-points group; mureo
does not distinguish public-PyPI plugins from private-index plugins
at discovery time. `ProviderEntry.source_distribution` will be the
PEP 503 normalized name of the package (`mureo-acme-ads`) regardless
of where it came from.

### 7.3 Direct from Git

For pre-release plugins, monorepos, or forks:

```bash
pip install git+https://github.com/your-org/mureo-acme-ads.git@v0.1.0
pip install git+ssh://git@github.com/your-org/mureo-acme-ads.git@main
pip install git+https://github.com/your-org/mureo-acme-ads.git@<commit-sha>
```

Pinning to a tag or commit SHA is the recommended pattern — `@main`
can drift unexpectedly.

### 7.4 Vendored wheel / local path

For air-gapped environments or hermetic builds:

```bash
# Build once
pip wheel mureo-acme-ads -w ./wheels

# Install from the local wheel
pip install ./wheels/mureo_acme_ads-0.1.0-py3-none-any.whl
# or editable from source:
pip install -e ./path/to/mureo-acme-ads
```

This is also the recommended pattern during development — `pip
install -e .` gives you live re-loads without re-publishing.

### Choosing a pattern

| Constraint | Recommended pattern |
|---|---|
| Open-source plugin, widest reach | Public PyPI (7.1) |
| Closed-source, internal-only | Private index (7.2) |
| Pre-release, multiple stakeholders | Git URL pinned to commit SHA (7.3) |
| Air-gapped / regulated environment | Vendored wheel (7.4) |
| Active development | Editable install (`pip install -e .`) |

All four patterns share the same entry-points contract — your
`pyproject.toml` does not change.

---

## 8. Entry-points registration

mureo iterates the entry-points group named **`mureo.providers`** at
discovery time. The group name is a fixed ABI constant
(`mureo.core.providers.registry.PROVIDERS_ENTRY_POINT_GROUP`).

### Basic registration

```toml
[project.entry-points."mureo.providers"]
acme_ads = "mureo_acme_ads.adapter:AcmeAdsAdapter"
```

The key (`acme_ads`) is what mureo passes to `Registry._load_entry_point`
as `ep.name`. The value is a standard Python entry-point target
(`<module>:<attribute>`). The attribute must resolve to a **class**,
not an instance — mureo defers instantiation so plugin `__init__`
side effects (network, FS, credential loading) do not run during
discovery.

The entry-point key should match the class's `name` class attribute.
mureo trusts the class attribute (not the entry-point key) when
populating `ProviderEntry.name`, but mismatches are confusing for
operators reading discovery logs. A mismatch also changes the
`<provider>` half of the canonical platform key (Section 14).

### Registering multiple providers from one package

A single package can ship multiple providers. Use unique entry-point
keys and ensure each class has a unique `name` attribute:

```toml
[project.entry-points."mureo.providers"]
acme_ads = "mureo_acme.adapters:AcmeAdsAdapter"
acme_search = "mureo_acme.adapters:AcmeSearchAdapter"
```

### First-wins on duplicate names

If two packages register a provider class with the same `name`, the
**first registered wins** and mureo emits a `RegistryWarning` for
the loser. This is a security property: a malicious package
installed after a legitimate one cannot silently take over its
slot. To detect duplicates in CI:

```python
import warnings

from mureo.core.providers import RegistryWarning, discover_providers

warnings.filterwarnings("error", category=RegistryWarning)
discover_providers()  # raises on first duplicate / malformed plugin
```

### Programmatic registration (tests, embedded use)

For tests and embedded scenarios you can also register a class in
process without going through entry points:

```python
from mureo.core.providers import register_provider_class

entry = register_provider_class(MyAdapter, source_distribution="my-package")
```

`register_provider_class` raises on validation failure (it is the
strict counterpart to entry-points discovery, which warns + skips).
Use it for fast feedback during development.

---

## 9. Shipping skills with your plugin

If your plugin wants to ship its own `SKILL.md` files (for workflows
specific to your platform), register a directory under the
`mureo.skills` entry-points group.

### `pyproject.toml`

```toml
[project.entry-points."mureo.skills"]
mureo-acme-ads = "mureo_acme_ads.skills:SKILLS_DIR"

[tool.hatch.build.targets.wheel]
packages = ["mureo_acme_ads"]
```

### `mureo_acme_ads/skills/__init__.py`

```python
"""Directory locator for mureo.skills entry-point."""

from pathlib import Path

SKILLS_DIR: Path = Path(__file__).resolve().parent
```

### Directory layout

```
mureo_acme_ads/skills/
├── __init__.py
├── acme-budget-rebalance/
│   └── SKILL.md
└── acme-creative-audit/
    └── SKILL.md
```

Each `SKILL.md` file is parsed by `mureo.core.skills.parse_skill_md`.
The discovery walker:

- recursively scans up to 4 directory levels deep,
- accepts at most 64 `SKILL.md` files per entry-point root,
- rejects files larger than 64 KiB,
- enforces UTF-8 strict decoding,
- uses `yaml.safe_load` only (never `yaml.load`),
- refuses symlinks that escape the entry-point root.

A malformed `SKILL.md` is skipped with a `SkillDiscoveryWarning`;
the rest of the plugin's skills still load.

### First-wins on duplicate skill names

Like providers, skill discovery is first-wins. A built-in skill
named `daily-check` cannot be silently replaced by a third-party
plugin. The shadow attempt emits a `SkillDiscoveryWarning`. Pick
plugin-prefixed skill names (e.g. `acme-budget-rebalance`) to avoid
collisions.

### Native slash skills (`mureo.native_skills`)

The `mureo.skills` group above is for **context** skills — discovered
and matched at runtime; they are never copied to `~/.claude/skills` and
so do **not** appear as a `/slash` command. If you want your plugin to
ship a **native slash skill** — a `/<name>` workflow the operator runs
explicitly — register the directory under the separate
**`mureo.native_skills`** group instead. The group name is a fixed ABI
constant (`mureo.core.providers.registry.NATIVE_SKILLS_ENTRY_POINT_GROUP`).

```toml
[project.entry-points."mureo.native_skills"]
mureo-acme-ads = "mureo_acme_ads.native_skills:SKILLS_DIR"
```

The value is a module-level `Path` pointing at a directory of
`<skill>/SKILL.md` subdirs (same shape and locator pattern as the
`mureo.skills` example above). mureo **deploys** those subdirs alongside
its own bundle into `~/.claude/skills` **and** `~/.codex/skills` during
setup (`mureo setup claude-code` / `codex`, `mureo configure`) and
re-deploys them on `mureo upgrade`.

Guarantees (`mureo.cli.native_skills`):

- **Built-in-first** — a native skill whose directory name collides with a
  mureo bundle skill is skipped; a plugin can never shadow a core `/slash`.
- **First-wins between plugins** — the earliest contributor of a given
  skill name wins; later duplicates are skipped with a
  `NativeSkillDeployWarning`. Prefix your skill names (`acme-…`) to avoid
  collisions with the bundle and with other plugins.
- **Fault isolation** — a broken entry point (load error, non-directory
  value, missing dir, escaping symlink) is warned and skipped; the rest
  still deploy, and setup/upgrade never fail because of a plugin.
- **Plugin-owned removal** — `remove_native_skills` only removes names the
  *currently installed* plugins contribute (minus any bundle collision), so
  it never touches the bundle or user-authored skills.

Choose the group by intent: `mureo.skills` for platform-bound *context*
the agent consults, `mureo.native_skills` for operator-invoked `/slash`
workflows.

---

## 10. Security considerations

### Plugin-side responsibilities

Your plugin runs inside the mureo process. The mureo project treats
plugins as a known trust boundary but still expects basic hygiene:

1. **Never hardcode secrets.** Load credentials from environment
   variables, a credentials file under `~/.mureo/`, or a system
   secret store. mureo itself loads `~/.mureo/credentials.json` for
   built-in adapters; reuse that path or pick a clearly-namespaced
   alternative (`~/.mureo/<plugin>.json`).
2. **Validate inputs at adapter boundaries.** Your adapter receives
   user-controlled values via DTOs (campaign IDs, keyword text,
   URLs). Validate them before interpolating into platform-specific
   query languages — see `_validate_campaign_id` in
   `mureo/adapters/google_ads/adapter.py` for the digits-only
   GAQL-safety pattern.
3. **Do not perform I/O at import time.** mureo discovery loads
   your top-level module via `ep.load()` and then calls validation
   on the class object. Module import should be cheap. Defer
   credential loading, network calls, and FS scans to
   first-method-call time (an MCP-exposed provider is constructed
   while the server imports; see Section 3).
4. **Bound external calls.** Use timeouts on every HTTP call,
   bounded retries with jitter, and rate limits matching the
   platform's quota.
5. **Never trust third-party data as code.** If your adapter
   consumes user-supplied YAML/JSON/HTML, use `safe_load` /
   parameterized parsers — never `eval`, `exec`, or `yaml.load`.
6. **Log securely.** Do not log access tokens, refresh tokens,
   developer tokens, or PII. Mask secrets even in debug logs.

### What mureo does on your behalf

1. **Per-plugin fault isolation.** A broken `ep.load()` or a
   malformed class is caught by a per-entry try/except and surfaced
   as a `RegistryWarning`. One bad plugin cannot break discovery of
   the others.
2. **Class validation before registration.** Bad `name` / bad
   `capabilities` / wrong types are rejected with a clear error
   message embedding the class's `__qualname__`.
3. **Deferred instantiation.** mureo registers your class object,
   not an instance. Your `__init__` side effects do not run during
   discovery.
4. **First-wins on duplicate names.** A late-arriving malicious
   plugin cannot shadow an earlier legitimate one.
5. **Source-distribution tracking.** Every `ProviderEntry` records
   the PEP 503 normalized package name in `source_distribution`, so
   operators can identify which package supplied each provider.
   Treat the value as untrusted display data — do not interpolate
   it into shell / SQL / log-injection-sensitive sinks downstream.
6. **Strict-mode escape hatch.** Setting
   `warnings.filterwarnings("error", category=RegistryWarning)` (or
   the same for `SkillDiscoveryWarning`) turns the first malformed
   plugin into a startup failure — useful in CI and in
   security-conscious deployments.

### What mureo does NOT do (Phase 1)

- **No code signing / signature verification.** Plugin authenticity
  is the user's responsibility — they install you via pip, the same
  trust model as any pip package.
- **No sandboxing.** Your code runs with the same OS privileges as
  mureo itself. Operate accordingly.
- **No automatic secret redaction.** If your plugin logs secrets,
  they appear in mureo's logs verbatim.

---

## 11. End-to-end example

A complete plugin skeleton is reproduced below. It implements one
domain Protocol, ships one skill, and is ready to publish.

### Repository layout

```
mureo-acme-ads/
├── pyproject.toml
├── README.md
├── LICENSE
├── mureo_acme_ads/
│   ├── __init__.py
│   ├── adapter.py
│   ├── client.py
│   ├── mappers.py
│   └── skills/
│       ├── __init__.py
│       └── acme-budget-audit/
│           └── SKILL.md
└── tests/
    ├── test_adapter_protocol.py
    └── test_discovery.py
```

### `pyproject.toml`

```toml
[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[project]
name = "mureo-acme-ads"
version = "0.1.0"
description = "ACME Ads provider and skills for mureo"
requires-python = ">=3.10"
license = "Apache-2.0"
authors = [{name = "Your Name"}]
dependencies = [
    "mureo>=0.8,<1",
    "httpx>=0.27,<1",
]

[project.optional-dependencies]
dev = [
    "pytest>=7.4,<9",
    "mypy>=1.8,<2",
    "ruff>=0.3,<1",
]

[project.entry-points."mureo.providers"]
acme_ads = "mureo_acme_ads.adapter:AcmeAdsAdapter"

[project.entry-points."mureo.skills"]
mureo-acme-ads = "mureo_acme_ads.skills:SKILLS_DIR"

[tool.hatch.build.targets.wheel]
packages = ["mureo_acme_ads"]
```

### `mureo_acme_ads/adapter.py`

```python
"""ACME Ads adapter — CampaignProvider implementation."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from datetime import date
from typing import TypeVar

from mureo.core.providers import (
    Ad,
    AdStatus,
    Campaign,
    CampaignFilters,
    Capability,
    CreateAdRequest,
    CreateCampaignRequest,
    DailyReportRow,
    UpdateAdRequest,
    UpdateCampaignRequest,
)

from mureo_acme_ads.client import AcmeAdsClient
from mureo_acme_ads.mappers import to_ad, to_campaign, to_daily_row

_T = TypeVar("_T")


class AcmeAdsAdapter:
    """ACME Ads CampaignProvider with deferred async bridge."""

    name: str = "acme_ads"
    display_name: str = "ACME Ads"
    capabilities: frozenset[Capability] = frozenset(
        {
            Capability.READ_CAMPAIGNS,
            Capability.READ_PERFORMANCE,
            Capability.WRITE_BUDGET,
            Capability.WRITE_CREATIVE,
            Capability.WRITE_CAMPAIGN_STATUS,
        }
    )

    def __init__(self, client: AcmeAdsClient) -> None:
        self._client = client

    @staticmethod
    def _run(coro: Awaitable[_T]) -> _T:
        return asyncio.run(coro)

    def list_campaigns(
        self, filters: CampaignFilters | None = None
    ) -> tuple[Campaign, ...]:
        raw = self._run(self._client.list_campaigns(filters))
        return tuple(to_campaign(r) for r in raw)

    def get_campaign(self, campaign_id: str) -> Campaign:
        raw = self._run(self._client.get_campaign(campaign_id))
        return to_campaign(raw)

    # ... remaining methods elided for brevity; same shape.
    def create_campaign(self, request: CreateCampaignRequest) -> Campaign:
        raise NotImplementedError

    def update_campaign(
        self, campaign_id: str, request: UpdateCampaignRequest
    ) -> Campaign:
        raise NotImplementedError

    def list_ads(self, campaign_id: str) -> tuple[Ad, ...]:
        raw = self._run(self._client.list_ads(campaign_id))
        return tuple(to_ad(r) for r in raw)

    def get_ad(self, campaign_id: str, ad_id: str) -> Ad:
        raise NotImplementedError

    def create_ad(self, campaign_id: str, request: CreateAdRequest) -> Ad:
        raise NotImplementedError

    def update_ad(
        self, campaign_id: str, ad_id: str, request: UpdateAdRequest
    ) -> Ad:
        raise NotImplementedError

    def set_ad_status(
        self, campaign_id: str, ad_id: str, status: AdStatus
    ) -> Ad:
        raise NotImplementedError

    def daily_report(
        self, campaign_id: str, start_date: date, end_date: date
    ) -> tuple[DailyReportRow, ...]:
        raw = self._run(
            self._client.daily_report(campaign_id, start_date, end_date)
        )
        return tuple(to_daily_row(r) for r in raw)
```

### `mureo_acme_ads/skills/acme-budget-audit/SKILL.md`

```yaml
---
name: acme-budget-audit
description: "Audit ACME Ads campaigns for over-budget waste. Use when the user asks for an ACME budget review or efficiency check."
capabilities:
  required:
    - read_campaigns
    - read_performance
  advisory_mode:
    - read_campaigns
metadata:
  version: "0.1.0"
---

# ACME Budget Audit

(skill body)
```

### `tests/test_adapter_protocol.py`

```python
"""Verify adapter satisfies the Protocol structurally."""

from mureo.core.providers import (
    BaseProvider,
    CampaignProvider,
    validate_provider,
)

from mureo_acme_ads.adapter import AcmeAdsAdapter


def test_satisfies_base_provider() -> None:
    # Class-level isinstance against the runtime-checkable Protocol.
    assert isinstance(AcmeAdsAdapter, type)
    validate_provider(AcmeAdsAdapter)  # raises on contract failure


def test_satisfies_campaign_provider() -> None:
    # Instance-level structural check.
    client = ...  # mock
    adapter = AcmeAdsAdapter(client)
    assert isinstance(adapter, CampaignProvider)
    assert isinstance(adapter, BaseProvider)
```

---

## 12. Troubleshooting

### My plugin is not discovered

1. Confirm `pip show mureo-acme-ads` lists your package as installed.
2. Confirm the entry-points group is exactly `mureo.providers`:
   ```bash
   python -c "from importlib.metadata import entry_points; print(list(entry_points(group='mureo.providers')))"
   ```
3. Enable strict mode and run discovery to see why it was skipped:
   ```python
   import warnings
   from mureo.core.providers import RegistryWarning, discover_providers
   warnings.filterwarnings("error", category=RegistryWarning)
   discover_providers(refresh=True)
   ```
4. Common causes: `name` does not match `^[a-z][a-z0-9_]*$`,
   `capabilities` is a plain `set` instead of `frozenset`,
   `display_name` is empty, top-level import in your module raises.

### My skill is loaded but the matcher says `unavailable`

1. Check the provider's declared `capabilities`:
   ```python
   from mureo.core.providers import get_provider
   print(sorted(str(c) for c in get_provider("acme_ads").capabilities))
   ```
2. Check the skill's declared requirements:
   ```python
   from mureo.core.skills import discover_skills
   for s in discover_skills():
       if s.name == "my-skill":
           print(sorted(str(c) for c in s.required_capabilities))
   ```
3. The skill is `executable` only if the provider's set is a
   superset of the skill's required set.

### Discovery is slow / floods warnings

A hostile environment (many malformed plugins) can produce many
`RegistryWarning` entries. In production sinks, rate-limit at the
log layer or enable strict mode so the first malformed plugin is a
hard failure. Phase 2 may add in-module rate limiting; see
`mureo/core/providers/registry.py` module docstring.

### How do I clear the discovery cache (tests)?

```python
from mureo.core.providers import clear_registry
from mureo.core.skills import clear_skills_cache

clear_registry()
clear_skills_cache()
```

Both wipe the in-process cache; the next `discover_*` call
re-iterates entry points.

---

## 13. Web extensions

Configure-UI extensions let a plugin add tabs / API routes to the
`mureo configure` wizard without each surface having to know about the
plugin. The mechanism mirrors §3 (provider Protocols) and §8 (entry-points
registration): you implement a small `WebExtension` Protocol, register
it under a dedicated entry-point group, and the configure server picks
it up at startup.

### When to use a web extension

- Setup UI for an alternate backend the user must configure
  (Vault / cloud secret manager credentials, custom state store
  connection strings).
- A connection-test or diagnostic panel that operators run from the
  same wizard they use for the built-in setup.
- Any custom data source / panel that benefits from being reachable
  inside `mureo configure` rather than via a separate CLI.

The mechanism only covers the configure wizard. For MCP tools see §3
(provider Protocols); for slash-command skills see §9.

### `WebExtension` Protocol

```python
# my_plugin/web_extension.py
from typing import Any

from mureo.web.extensions import (
    RouteContribution,
    StaticAsset,
    ViewContribution,
)


def _ping(_request: Any, payload: dict[str, Any]) -> None:
    from mureo.web._helpers import send_json
    send_json(_request, {"echo": payload})


class MyExtension:
    name = "acme-vault"
    display_name = "Acme Vault setup"

    def routes(self) -> tuple[RouteContribution, ...]:
        return (
            RouteContribution(method="GET", subpath="/ping", handler=_ping),
        )

    def view(self) -> ViewContribution | None:
        return ViewContribution(
            html_fragment=(
                '<section><h2>Acme Vault</h2>'
                '<button id="acme-vault-ping">Ping</button></section>'
            ),
            scripts=(
                StaticAsset(
                    filename="acme-vault.js",
                    content_type="application/javascript",
                    body=(
                        b"document.getElementById('acme-vault-ping')"
                        b".addEventListener('click', () =>"
                        b" fetch('/api/ext/acme-vault/ping?x=1')"
                        b".then(r => r.json()).then(console.log));"
                    ),
                ),
            ),
        )
```

### Localising the nav-tab label

`display_name` is the fallback label and is always required. To follow
the same convention as the built-in nav tabs (Setup / Demo / BYOD /
Danger Zone — translated via `data-i18n` keys in `i18n.json`), declare
an optional `display_name_i18n` class attribute keyed by BCP-47
language code:

```python
class MyExtension:
    name = "acme-vault"
    display_name = "Acme Vault setup"          # fallback for any locale
    display_name_i18n = {                       # optional, per-locale labels
        "en": "Acme Vault",
        "ja": "Acme Vault 設定",
    }
    # ...routes() / view() unchanged
```

Lookup priority on the renderer side: `display_name_i18n[active_locale]`
→ `display_name_i18n["en"]` → `display_name`. Operators who toggle the
configure-UI locale see your tab name update without a page reload —
the renderer listens for `mureo:locale_changed`. Extensions that do
not declare `display_name_i18n` keep the legacy behaviour: a single
string shown verbatim in every locale.

The attribute is **optional**: it is read via `getattr` so the
`WebExtension` Protocol itself stays unchanged and pre-feature
extensions continue to load without modification. The value must be a
`Mapping[str, str]` — anything else (a list of pairs, a key of type
`int`, a value of type `int`, etc.) is a packaging bug and the
extension is skipped at discovery with a `WebExtensionWarning`.

Currently the configure-UI ships an `en` / `ja` locale toggle; if you
add labels for other BCP-47 codes they are stored and surfaced via
`/api/extensions` but never selected by the built-in UI today. The
contract is forward-compatible — if mureo grows more locales later,
your existing entries Just Work.

Empty-string values (`{"ja": ""}`) are treated as missing — the
renderer's `i18n[locale] || i18n.en || display_name` chain skips
falsy entries and falls through to the next candidate. If you want
to ship an intentionally blank label, render an explicit zero-width
character (e.g. `"​"`) instead of `""`.

### Taking over built-in surfaces (full-surface plugins)

Most extensions *add* a tab next to the built-in ones. A plugin that
supplies a complete alternative operator experience — its own setup
flow, credential model, and dashboard — can additionally declare two
optional class attributes (both read via `getattr`; pre-feature
extensions keep loading unchanged):

```python
class MyExtension:
    name = "acme-suite"
    display_name = "Acme Suite"
    # Hide the built-in tabs this plugin supersedes. Valid keys:
    # "setup", "demo", "byod", "danger".
    hidden_builtin_tabs = ("setup", "demo")
    # Skip the built-in landing; the operator lands on this
    # extension's view directly. Requires a non-None view().
    replaces_landing = True
    # ...routes() / view() unchanged
```

Validation discipline (mirrors `display_name_i18n`):

- **Type-level problems are packaging bugs** — a non-tuple
  `hidden_builtin_tabs`, a non-`str` element, or a non-`bool`
  `replaces_landing` skips the whole extension at discovery with a
  `WebExtensionWarning`.
- **Value-level problems are soft** — an unknown tab key is dropped
  with a warning (the extension survives); `replaces_landing=True`
  without a `view()` is downgraded to `False` with a warning (there
  would be nowhere for the operator to land).
- **At most one landing owner** — when several installed extensions
  set `replaces_landing=True`, the first-discovered one wins and the
  rest are downgraded with a warning (mirrors the duplicate-name
  discipline).

Renderer behaviour: hidden tabs disappear from the dashboard nav and
their panes are never shown; if a hidden tab would have been the
default selection (Setup), the landing-owning extension's tab — or,
absent one, the first extension tab — is selected instead. A headless
extension that hides tabs without shipping any view falls back to the
first still-visible built-in tab, so the pane is never orphaned; if
you hide Setup you should normally ship a `view()` for the operator
to land on. With `replaces_landing`, the built-in landing is skipped
on first load and the operator is taken straight to the dashboard
with your view active. Both attributes ride `/api/extensions` as
`hidden_builtin_tabs` (list) and `replaces_landing` (bool) — always
present, no existence check needed client-side.

### Dashboard cards (contributing to built-in groups)

Sometimes a plugin's setting belongs *next to* an existing built-in
card rather than on a tab of its own — e.g. a companion write-side
setting rendered beside the built-in "External advisor MCP" card. For
that, declare the optional `dashboard_cards()` method (read via
`getattr`; pre-feature extensions keep loading unchanged):

```python
from mureo.web.extensions import DashboardCard, StaticAsset

class MyExtension:
    name = "acme-advisor"
    display_name = "Acme Advisor"

    def routes(self):
        ...  # the card's form posts to your /api/ext/<name>/ routes

    def view(self):
        return None  # cards do NOT require a view/tab

    def dashboard_cards(self) -> tuple[DashboardCard, ...]:
        return (
            DashboardCard(
                group="advanced",  # must be in BUILTIN_CARD_GROUPS
                html_fragment=(
                    '<section class="dashboard-section" data-acme-advisor>'
                    "<h2>Acme advisor</h2>"
                    "</section>"
                ),
                scripts=(
                    StaticAsset(
                        filename="acme-card.js",
                        content_type="application/javascript",
                        body=_CARD_JS,
                    ),
                ),
            ),
        )
```

Contract:

- `group` must be one of `BUILTIN_CARD_GROUPS` (`"advanced"` for an
  operator setting beside a built-in settings card, or `"reports"` for a
  reporting action beside the built-in report cards) — a fixed allowlist,
  mirroring the `hidden_builtin_tabs` discipline, so plugins never couple
  to arbitrary internals of the app layout. An unknown group raises at
  `DashboardCard` construction and skips the extension. A card in a group
  a given mureo does not yet accept (e.g. `"reports"` before this release)
  raises `ValueError`, so version-gate a new-group card on the mureo
  release that added it.
- The fragment obeys the same sanitisation as `view()` — no inline
  `<script>` / `<style>` / `on*=` / `javascript:`; ship behaviour and
  styling as `StaticAsset` `scripts` / `styles`, served from
  `GET /static/ext/<name>/<filename>` alongside your view assets.
  Keep asset filenames unique across your extension (view + cards
  share one URL namespace; a duplicate filename shadows the other).
- In the Reports tab the host draws the card frame (since 0.34.0); a
  card should be a `<section class="dashboard-section">` with an `<h2>`
  title and must not draw its own outer box (on older hosts such a
  card simply renders without a frame). In the Advanced tab cards
  follow the hairline-separated `.dashboard-section` look.
- Unlike a view, cards are injected **eagerly** when extension
  discovery renders (a built-in tab has no per-plugin click hook), so
  card scripts must be idempotent and cheap to load.
- `order` (an `int`, default `0`) places the card within its group:
  cards sit in ascending `order` after every built-in card, and cards
  with equal `order` keep discovery order, so a card that belongs at the
  bottom of its group (e.g. a destructive restore action after the
  ordinary settings) declares a large value such as
  `DashboardCard(group="advanced", html_fragment=..., order=100)`.
- `dashboard_cards()` is called exactly once during discovery, like
  `view()`. A non-callable attribute, non-tuple return, or foreign
  element skips the whole extension with a `WebExtensionWarning`.
- The index payload carries the cards as `dashboard_cards` (always
  present, `[]` when none): one
  `{group, html_fragment, scripts, styles, order}` object per card.

### `pyproject.toml`

```toml
[project.entry-points."mureo.web_extensions"]
acme-vault = "my_plugin.web_extension:MyExtension"
```

The entry-point value can resolve to either:

- the **class** (instantiated zero-arg by the loader; the example
  above), or
- a **callable** that returns an instance.

Discovery happens once at `ConfigureWizard` construction; if your
plugin is installed (`pip install`) and your entry-point resolves
cleanly, the extension appears as an extra tab in the dashboard the
next time the user runs `mureo configure`.

### URL surface

| URL | Notes |
|---|---|
| `GET /api/extensions` | Index consumed by the front-end renderer. |
| `GET /api/ext/<name>/<subpath>` | Your GET routes. Payload is the flattened query string. |
| `POST /api/ext/<name>/<subpath>` | Your POST routes. Body is the parsed JSON object. CSRF + Host gate already applied. |
| `GET /static/ext/<name>/<filename>` | Your `StaticAsset` bodies, served verbatim with the Content-Type you declared. |

Subpaths and filenames are regex-validated at both registration and
dispatch (`NAME_PATTERN` / `SUBPATH_PATTERN` / `FILENAME_PATTERN` in
`mureo.web.extensions`): the dispatcher refuses subpaths containing
`..`, double-slash, trailing slash, `?`, or `#`, and filenames
containing directory separators or starting with a dot. Real query
strings appear AFTER the URL path and are handled by the dispatcher's
`flatten_query` helper in `mureo.web._helpers` (first-value-wins).

### Security model

Every response inherits the configure-UI Content-Security-Policy
(`default-src 'none'; script-src 'self'; style-src 'self'`). Your
extension UI MUST therefore ship its JavaScript and CSS via
`StaticAsset` (served from `/static/ext/<name>/<file>`, same origin as
the CSP allows) and MUST NOT embed inline `<script>` / `<style>` /
`on*=` event handlers / `javascript:` URLs in `html_fragment`.
Discovery rejects html fragments that include any of these patterns
so the failure surfaces explicitly instead of producing a silently
inert UI under the CSP.

CSRF protection applies automatically to your POST routes: the
dispatcher runs the same Host-header + CSRF check the built-in routes
use before calling your handler, so you do not need to add any token
plumbing.

Handler exceptions are caught by the dispatcher and surfaced as a
generic `500 {"error": "extension_handler_error"}` JSON envelope; the
exception `repr` is logged server-side only (it may contain secrets
the handler touched). Your handler MUST NOT raise after starting to
write the response — the dispatcher cannot retroactively suppress a
partial response that has already shipped bytes to the wire.

### Failure contract

Every JSON route of the configure web API answers a failure the same way,
the built-in `/api/*` routes and the dispatcher's own answers for your
`/api/ext/<name>/*` routes alike (#864). The configure UI reads every POST
response through one helper, `MUREO.postOutcome` in `app.js`, so an
extension route that answers the same way is read the same way.

- **Failure**: an HTTP 4xx or 5xx status with the body
  `{"error": "<code>"}`, plus an optional `"detail"` and optional context
  keys.
  - `error` is a snake_case code (`^[a-z][a-z0-9_]*$`), for example
    `unknown_provider`, `file_path_not_xlsx` or `internal_error`.
  - `detail` is a short code or an exception class name
    (`^[A-Za-z_][A-Za-z0-9_]*$`: `install_returncode_2`, `OSError`). It is
    never a file path, a sentence, an exception message or a platform's
    reply: the full error, scrubbed of secrets, stays in the server log.
  - The context keys in use are `region` (Amazon routes), `field`
    (`/api/strategy/guardrails`), `account_id`
    (`/api/credentials/meta/token`) and `steps` (the multi-step routes,
    below). A context key never replaces `error` or `detail`.
- **Status**: `400` means the request was refused: bad, missing or unknown
  input, including an unknown id in the body (`unknown_provider` is always
  400 on a POST body). `409` means refused because of local state, and only
  where a route already uses it (`credentials_file_corrupt`,
  `not_authenticated`). `500` means the action was attempted and failed
  (`internal_error` with the exception class name in `detail`,
  `install_failed`, `installer_missing` with the executable name in `detail`
  (`pipx`), `upgrade_failed`, `update_check_failed`,
  `picker_failed`, `demo_init_failed`, `bundle_import_failed`,
  `byod_remove_failed`, `basic_setup_failed`, `basic_clear_failed`,
  `extension_handler_error`). `403` (CSRF / Host),
  `413` (body too large) and `502` (an upstream platform failed) keep their
  meaning. `404` means an unknown path, including an unknown id that is
  part of the path (`/api/oauth/<provider>/...`,
  `/api/credentials/plugins/<provider>/...`): the route itself does not
  exist, so it answers like any other unknown path.
- **Success**: HTTP 200 with the route's own body. The setup, provider,
  demo and BYOD action routes answer `{"status": <status>, "detail"?}`,
  where the status is one of `ACTION_STATUSES` in
  `mureo.web.action_result` (`ok`, `noop`, `manual_required`, `skipped`,
  `needs_credentials`, `manual`, `not_connected`, `unverifiable`); a few
  routes have statuses of their own (`cancelled` from the file pickers,
  `checking` from `/api/updates` while a check runs). No route sends
  `"status": "error"` as the status of a 200 body.
- **Multi-step routes** (`/api/setup/basic`, `/api/setup/basic/clear`):
  the body reports each step under its own key (`mureo_mcp`, `auth_hook`,
  `skills`; clear-all adds `providers`, one step per provider id), and a
  step that failed reads `{"status": "error", "error": "<code>",
  "detail"?}`. When every step failed — at least one is `error` and none
  is anything but `error` or `skipped` — the route answers 500
  `basic_setup_failed` / `basic_clear_failed` with those step entries
  under `steps`, and no `detail`. Otherwise, including when only some
  steps failed, it answers 200 with the step entries as the body. Either
  way the UI reads the failed steps with `MUREO.stepFailures` (`app.js`)
  and names each with `MUREO.stepFailureText`.
- The OAuth status routes (`/api/oauth/<provider>/status`,
  `/api/credentials/plugins/<provider>/oauth/status`) answer 200 with the
  flow's state, whose `error` key is that state (`null` while nothing
  went wrong), not a failure of the request.

In Python, `send_error_json(handler, status, code, *, detail=None,
extra=None)` in `mureo.web._helpers` writes a failure body; an extension
handler that refuses a request can call it with the request handler it
was given. The built-in actions return
`mureo.web.action_result.ActionResult`: `ActionResult.refused(code)` is a
400, `ActionResult.failed(code, detail)` a 500, and `send_result` sends
either, or the 200 body of a success. A success body that carries
`"status": "error"` is a programming error: `send_result` raises instead
of sending it, and the success result types refuse that status when they
are built. A multi-step route builds each step with `ActionResult.as_dict()`
and sends the whole with `send_steps(handler, envelope, failure_code)`,
which applies the every-step-failed rule above (`every_step_failed`).

### Lazy loading

The configure UI fetches `/api/extensions` once when the dashboard
opens and renders one tab per extension. The `html_fragment` and
`scripts` / `styles` of any specific extension are only injected into
the DOM the first time the user clicks that extension's tab. Operators
who never visit your tab pay zero extra page weight; once visited,
your assets persist for the rest of the configure session.

### Debugging discovery

- `pip show <your-dist>` confirms the install.
- `importlib.metadata.entry_points(group="mureo.web_extensions")` lists
  the registered entry points in the running interpreter.
- `MUREO_LOG_LEVEL=DEBUG mureo configure` surfaces
  `WebExtensionWarning` messages explaining why an entry point was
  skipped (bad name, broken `ep.load()`, `routes()` / `view()`
  exception, duplicate name shadowed by an earlier registration).

Strict-mode deployments can convert warnings into hard failures with:

```python
import warnings
from mureo.web.extensions import WebExtensionWarning

warnings.filterwarnings("error", category=WebExtensionWarning)
```

### Programmatic registration (tests)

```python
from mureo.web.extensions import reset_web_extensions

# clear the process-wide cache so the next discover_web_extensions()
# call re-iterates entry points (which your test fixtures might have
# monkeypatched).
reset_web_extensions()
```

---

## 14. Shipping analytics with your plugin

> Status: Issue #120 Phase 1/2. Audience: plugin authors who want to
> give their platform the same deep-analytics treatment mureo applies
> to its built-in google_ads / meta_ads adapters — anomaly detection,
> performance diagnosis, creative audit, budget efficiency. Skills
> consume the contract uniformly; built-ins and plugins look identical
> to a workflow.

### Why this is opt-in (and why mureo cannot auto-derive it)

An external integration — a plugin or an official MCP — exposes only
tool names, input schemas, free-text descriptions, and opaque result
blobs. mureo cannot synthesize platform-specific heuristics from that
surface: metric semantics, entity relationships, conversion taxonomy,
billing/delivery model, and failure modes are platform-specific
domain knowledge. Auto-generated analytics would fabricate plausible-
but-wrong analysis and violate mureo's trustworthiness principle.

Therefore: analytics modules are **hand-authored** per platform. A
plugin that does not ship one is fully supported — skills detect the
absence and emit `analytics_not_available_for_<platform>` rather than
guessing.

### The `AnalyticsModule` Protocol

A plugin ships **one class** with these members (see
`mureo/analytics/protocol.py` for the runtime-checked Protocol):

| Member | Required | Purpose |
|--------|----------|---------|
| `platform: str` (class attribute) | yes | **Registry name** — the stable identifier this module registers itself under, conventionally your provider's `name`. It is **not** the STATE.json platform key; see *Canonical platform key* below. |
| `capabilities() -> frozenset[AnalyticsCapability]` | yes | Which of the four methods this module actually supports. |
| `async detect_anomalies(account_id, *, window_days=7) -> tuple[Anomaly, ...]` | when capability advertised | Anomaly detection over the trailing window. MUST gate by sample size. |
| `async diagnose_performance(account_id, *, scope) -> PerformanceDiagnosis` | when capability advertised | Headline + findings + structured metrics. |
| `async audit_creative(account_id) -> CreativeAudit` | when capability advertised | RSA / image / video / copy audit. |
| `async analyze_budget_efficiency(account_id) -> BudgetEfficiency` | when capability advertised | Per-campaign efficiency score + reallocation suggestion. |

Unsupported methods MUST raise `NotImplementedError` (the registry
does not stub them). Skills consult `capabilities()` and skip the call
when the capability is absent, so the exception is a defensive
fallback for misbehaving callers, not the primary signalling channel.

### `pyproject.toml` — entry point

```toml
[project.entry-points."mureo.analytics"]
acme_ads = "mureo_acme_ads.analytics:AcmeAdsAnalyticsModule"
```

### Optional extension: `DeliveryCollapseModule` (#546)

Delivery collapse — a campaign still set to serve whose impressions have
gone to zero — is detected by shared core code; a platform only has to
supply day-grain delivery. Opt in by implementing a **second** Protocol
alongside `AnalyticsModule`:

```python
from mureo.analysis.delivery_collapse import delivery_series_from_rows
from mureo.analytics import (
    AnalyticsCapability,
    DeliveryCollapseModule,
    DeliveryCollapseReport,
)
from mureo.analysis.delivery_collapse import detect_delivery_collapses


class AcmeAdsAnalyticsModule:
    platform = "acme_ads"

    def capabilities(self):
        return frozenset({AnalyticsCapability.DETECT_DELIVERY_COLLAPSE})

    async def detect_delivery_collapse(
        self, account_id, *, history_days=60, thresholds=None, as_of=None
    ) -> DeliveryCollapseReport:
        rows = await self._daily_delivery(account_id, days=history_days)
        series = delivery_series_from_rows(rows, platform=self.platform)
        return DeliveryCollapseReport(
            platform=self.platform,
            account_id=account_id,
            status="ok",
            evaluated_campaigns=len(series),
            signals=detect_delivery_collapses(
                series, thresholds=thresholds, as_of=as_of
            ),
        )
```

Each row is `{campaign_id, campaign_name, status, end_date, date,
impressions, clicks, cost}`; `status` is your platform's own spelling
(mureo recognises `ENABLED` / `ACTIVE` / `ENABLE` / `RUNNING` /
`SERVING` / `DELIVERING` / `ELIGIBLE` as "should be serving"). Do not
write your own threshold logic — `detect_delivery_collapses` already
handles the weekday-aware baseline, the partial-day exclusion and the
operator's `## Guardrails` overrides, and its false-positive behaviour is
what makes the detector usable unattended.

**`status` is not decoration.** If you cannot produce day-grain
delivery, return `status="data_unavailable"` with a `detail`, and
`status="no_credentials"` when credentials are missing. Returning
`status="ok"` with an empty `signals` tuple means *checked, everything is
healthy* — using it for "could not check" is a false all-clear on an
account that may be entirely dead.

`AnalyticsModule` is `runtime_checkable`, so this method is deliberately
NOT a member of it: adding one would break `isinstance` for every
existing four-method module. See `docs/ABI-stability.md` §Analytics.

### `pyproject.toml` — entry point (continued)

`mureo.analytics` is independent of `mureo.providers`: a package may
ship a provider only, an analytics module only, or both. The two
groups have separate discovery paths and separate fault isolation.

### Canonical platform key (Issues #481, #537)

Your plugin platform has exactly **one** key that mureo joins on:
`plugin:<distribution>:<provider>`, built from your **pip distribution
name** and the **entry-point name** that platform is registered under
(`mureo-acme-ads` + `acme_ads` → `plugin:mureo-acme-ads:acme_ads`). It is
the STATE.json `platforms` key, the `platform` value on promoted
`action_log` entries, the key the reporting dashboard resolves a display
label from, and the `platform` field `mureo_analytics_modules_list`
reports — so a skill holding a STATE.json key finds your analytics.

**Why both halves.** One distribution may ship several platforms:
`mureo-lineyahoo-bridge` registers `yahoo_ads` and
`yahoo_ads_display`. Keyed on the distribution alone (the original #481
form) both collapse onto one key, so a writer files two
platforms' spend under one entry — one platform's numbers recorded as
another's — and the key cannot be resolved back to which platform it
meant.

**The shape never depends on how many platforms you happen to ship.** A
single-platform distribution gets the same two-part key as a
two-platform one. Deriving the shape from that count would silently
change your first platform's key the day you add a second, breaking
joins for data already written under it.

`:` is safe as the separator, but not because both halves are forbidden
from containing one. The **distribution** half always comes from your
installed package metadata, and a pip distribution name is ASCII letters,
digits, `-`, `_` and `.` only (PEP 503 / PEP 508), so it can never forge
a separator. The **provider** half is validated only on the
`mureo.providers` path (`^[a-z][a-z0-9_]*$`); an entry-point *name* may
legally contain `:` — `importlib.metadata` splits each line of
`entry_points.txt` on the first `=` only — and an `AnalyticsModule`'s
`platform` is not pattern-checked at all. What makes that safe is that
mureo splits on the **first** `:` after the prefix: the distribution is
always unambiguous, and a colon-bearing provider round-trips verbatim
rather than being truncated. Use a plain snake_case name anyway — it is
what the two entry-point groups have to agree on.

**Name your provider and your analytics module identically.** Your
analytics module's `platform` attribute is its **registry name**, and it
is the `<provider>` half of the key. If your distribution ships both a
`mureo.providers` provider and a `mureo.analytics` module for the same
platform, both entry points must use the same name — otherwise the
dispatch path and the analytics listing build two different keys for one
platform. `mureo_analytics_modules_list` still reports the registry name
separately as `registry_name` (with `source_distribution` alongside);
neither is a key on its own, and nothing persists them.

The `plugin:` namespace is **reserved**: a module whose `platform`
starts with `plugin:` is refused at registration (with an
`AnalyticsModuleWarning`) and never reaches the registry, because such a
name could shadow another distribution's canonical key. Use a plain
registry name — `acme_ads`, not `plugin:mureo-acme-ads`.

Shipping several analytics modules from one distribution is fine — each
gets its own key. mureo logs a warning naming those keys, because the
legacy short form (below) cannot name one of them.

You do not build the key yourself: mureo builds it from the distribution
and entry-point name that shipped the plugin. If you write STATE.json
through mureo's tools, use the `platform` value
`mureo_analytics_modules_list` reported, verbatim — mixing identifiers is
exactly the silent join failure this convention prevents. See
`mureo/core/platform_keys.py`.

#### The legacy `plugin:<distribution>` form

The #481 key **stays valid on read** everywhere: `mureo_analytics_run`
accepts it, the write guards accept it, and the dashboard labels it
exactly as before. For a distribution that provides a single platform the
two forms denote the same platform, so state already written under the
short form keeps joining.

For a distribution that provides several, the short form is genuinely
ambiguous — it names a package, not a platform. `mureo_analytics_run`
resolves it to the alphabetically-first registry name (unchanged from
#481) and logs a warning naming the unambiguous keys.

**mureo performs no migration.** It does not merge, drop or rewrite an
operator's state entries — the two halves of a duplicate typically hold
different partial figures, so repairing one is the operator's call.
Writing an account under the new key when it is already held under the
legacy key is refused by the #534 write guard, and a document that
already carries both surfaces as a `duplicate_account` conflict on the
Reports card. Neither form is deprecated on read.

### Minimal example

```python
# mureo_acme_ads/analytics.py
from mureo.analytics import (
    AnalyticsCapability,
    Anomaly,
    AnomalySeverity,
    BudgetEfficiency,
    CreativeAudit,
    PerformanceDiagnosis,
    PerformanceScope,
)


class AcmeAdsAnalyticsModule:
    platform = "acme_ads"

    _SUPPORTED = frozenset({AnalyticsCapability.DETECT_ANOMALIES})

    def capabilities(self) -> frozenset[AnalyticsCapability]:
        return self._SUPPORTED

    async def detect_anomalies(
        self, account_id: str, *, window_days: int = 7,
    ) -> tuple[Anomaly, ...]:
        # Hand-authored heuristics over your platform's API live here.
        # MUST gate alerts by sample size — a single bad day is noise.
        return ()

    async def diagnose_performance(
        self, account_id: str, *, scope: PerformanceScope,
    ) -> PerformanceDiagnosis:
        raise NotImplementedError

    async def audit_creative(self, account_id: str) -> CreativeAudit:
        raise NotImplementedError

    async def analyze_budget_efficiency(
        self, account_id: str,
    ) -> BudgetEfficiency:
        raise NotImplementedError
```

### Discovery + fault isolation

`mureo.analytics.registry.discover_analytics_modules()` iterates the
`mureo.analytics` entry-point group, instantiates each class with no
arguments, validates it against the Protocol, and registers it. Any
exception during load, construction, attribute access, or Protocol
validation is contained and reported as an
`AnalyticsModuleWarning` — discovery never raises.

Built-ins register before discovery runs and therefore cannot be
shadowed by a plugin. Two plugins claiming the same `platform` →
first-discovered wins (second is dropped with a warning).

### Skill consumption surface

Skills look up modules via the MCP tool
`mureo_analytics_modules_list`, which returns one entry per registered
platform with its advertised capabilities and source distribution.
Skills must respect that result: if a platform is not in the list, or
its module does not advertise the needed capability, skills emit
`analytics_not_available_for_<platform>` instead of inventing
heuristics.

Skills then **run** an advertised capability via the MCP tool
`mureo_analytics_run` (Issue #440), passing `platform`, `capability`, and
`account_id` (plus `window_days` for `detect_anomalies` or `scope` for
`diagnose_performance`; `detect_delivery_collapse` takes neither — it
uses its own multi-week history window, because a same-weekday baseline
needs weeks of daily data, and 7 days would make it unusable). The dispatcher looks up your module, invokes the
method credential-lazily, and returns `status: ok` with a JSON-serialized
`result` — or a structured non-`ok` status the skill reports without failing:

- `no_analytics_module` — no module registered for that platform.
- `capability_not_available` — module registered but does not advertise it
  (includes an `available_capabilities` list).
- `error` — your method raised (or returned something unserializable); the
  shared failure envelope with `error: "module_failed"`, plus `error_type`
  and `detail`. It is isolated here, never crashing the workflow.

This is the **only** path skills use to run your analysis. You do not — and
must not — ship a separate MCP tool to expose it (see below): implement the
`AnalyticsModule` methods and `mureo_analytics_run` drives them.

### What you do NOT need to do

- Register the module on the registry yourself — entry-points
  discovery does it on first use.
- Reimplement anomaly thresholds — feel free to delegate to
  `mureo.analysis.anomaly_detector` (it is a pure function and ABI-
  stable; the built-in adapters do exactly this).
- Ship a separate MCP tool — the registry surface is mureo's, not
  yours; you only ship the `AnalyticsModule` class.

---

## 15. Multi-tenant backend authoring

> Status: store-capability family as of 0.10.43 (#196, #198, #207,
> #375, #411, #511). Audience: teams embedding mureo in a multi-tenant
> host — an agency backend, a SaaS control plane — that supplies its
> own credential storage instead of `~/.mureo/credentials.json`.

The provider / skill / web-extension surfaces above extend what mureo
can talk to. This section is about replacing where mureo keeps its own
state: the `RuntimeContext` entry point swaps the file-backed default
stores for yours, and a family of optional attributes on your
`SecretStore` tells mureo how to behave in a deployment where one
operator identity serves many client accounts.

Everything here is opt-in behind a single switch — the
`mureo.runtime_context_factory` entry-point group. Every resolver in
the family checks entry-point **presence** before consulting the store,
so an installation with no factory registered keeps single-backend OSS
behaviour byte-identically; none of the capabilities below is ever
read.

### The `RuntimeContext` entry point

`mureo.core.runtime_context.RuntimeContext` is a frozen dataclass
bundling four pluggable backends, a workspace identifier and any
free-text notices the runtime wants the agent to read:

| Field | Protocol | File-backed default |
|---|---|---|
| `secret_store` | `mureo.core.secret_store.SecretStore` | `FilesystemSecretStore` — `~/.mureo/credentials.json` |
| `state_store` | `mureo.core.state_store.StateStore` | `FilesystemStateStore` (`mureo.context.state_store`; also exported by `mureo.core`) — CWD-relative `STATE.json` / `STRATEGY.md` |
| `knowledge_store` | `mureo.core.knowledge_store.KnowledgeStore` | `FilesystemKnowledgeStore` — the `/learn` knowledge file |
| `throttle_store` | `mureo.core.throttle_store.ThrottleStore` | `ProcessLocalThrottleStore` |
| `workspace_id` | `str` | `DEFAULT_WORKSPACE_ID` (`"default"`) |
| `notices` | `tuple[str, ...]` | `()` — free-text warnings the read tools echo to the agent; never persisted |

`workspace_id` is opaque to mureo — any non-empty, non-whitespace
string works; an empty or whitespace-only value is rejected at
construction time. `notices` must be a **tuple** of non-blank strings
(a list is rejected — the context is frozen, and a mutable member
would defeat that); the two context read tools echo it in their
response envelope, so leave it empty unless the runtime has something
the agent must see. Raise a notice **only** for a condition under which
the agent should NOT proceed on this workspace: workspace-bound skills
(`/daily-check`) read a notice as a stop signal and end the run on it
rather than continue. Register a **zero-arg callable returning a
`RuntimeContext`** under the entry-point group:

```toml
[project.entry-points."mureo.runtime_context_factory"]
acme = "mureo_acme_backend.context:build_runtime_context"
```

`get_runtime_context()` resolves once per process and caches:

- **0 entry points** → `default_runtime_context()` (the file-backed
  defaults above).
- **1 entry point** → your factory is loaded and called; the result
  must be a `RuntimeContext`.
- **more than one** → `RuntimeContextFactoryError`. Unlike providers
  and skills there is **no first-wins**: the context is a process
  singleton, and a packaging mistake should be loud, not silently
  resolved.

A factory that raises, or returns the wrong type, raises
`RuntimeContextFactoryError` on **every** call — only a successfully
constructed context is cached, so a broken factory stays visible until
fixed rather than being masked by a silent fall-back to the defaults.
`reset_runtime_context()` clears the cache; it is intended for tests.

### How the store capabilities are read

Each capability is an **optional attribute** on your `SecretStore`.
There is no extra Protocol to implement — declaring the attribute is
the opt-in, and every resolver reads it defensively via `getattr`. The
consequence cuts both ways:

- A store shipped before a capability existed keeps loading unchanged.
- A **mistyped declaration is not an error**. Each resolver validates
  the value's shape and, when it cannot trust it, collapses to that
  capability's default — for most of the family the *permissive*
  single-tenant behaviour, meaning your typo silently switches the
  feature off. The account allow-lists are the deliberate exception:
  on a multi-account backend an absent or unusable allow-list fails
  **closed** (see below). mureo emits no warning either way — test
  your declarations.

The `SecretStore` base contract itself is three methods: `load(key)`
returns the stored dict, or `{}` for unknown keys (it must not raise
on missing keys); `save(key, value)` overwrites; `delete(key)` is
idempotent. Keys are platform names (`"google_ads"`, `"meta_ads"`, …).

| Attribute | Type | Resolver (`mureo.core.runtime_context`) | Consulted by |
|---|---|---|---|
| `credentials_write_path` | `Path` | `runtime_credentials_path` | Configure-UI credential writers (#196) |
| `multi_account_auth` | `bool` | `runtime_multi_account_auth`, `runtime_account_env_fallback_allowed` | `mureo configure` OAuth flow (#198); ChatGPT Ads and Amazon Ads credential loaders (#1057) |
| `ui_plugin_credential_fields` | `Mapping[str, Collection[str]]` | `runtime_ui_plugin_credential_fields` | Dashboard "Connection credentials" section (#207) |
| `search_console_sites` | `Collection[str]` | `runtime_search_console_sites` | Search Console MCP handlers (#375) |
| `meta_account_ids` | `Collection[str]` | `runtime_meta_account_ids` | Meta Ads MCP handlers (#411) |
| `google_ads_customer_ids` | `Collection[str]` | `runtime_google_ads_customer_ids` | Google Ads MCP handlers (#411) |
| `amazon_token_saver` | `Callable[[str, str \| None], None]` | `runtime_amazon_token_saver` | Amazon bridge token refresh (#511) |

#### `credentials_write_path: Path` — where configure-UI writes land

The configure-UI credential write functions are path-based, while the
MCP runtime reads through the pluggable store. Without this capability
the two can split-brain (#194): a non-default backend reads from one
place while the UI writes to another. `runtime_credentials_path(default=None)`
takes the caller's fallback location as an optional `default`; omitted or
`None`, it falls back to `mureo.core.secret_store.default_credentials_path()`
(`~/.mureo/credentials.json`, resolved on each call). It resolves, in order:

1. No factory registered → the fallback, unchanged.
2. Store declares `credentials_write_path` as a `Path` → that path.
3. Store *is* the built-in `FilesystemSecretStore` → its `path`
   (back-compat; the concrete default store never declares the
   attribute).
4. Otherwise → the fallback.

Declare it when your store is filesystem-backed but not literally a
`FilesystemSecretStore` — e.g. a composite that layers a per-tenant
override file over a shared base — so the credential writers (#512
routes all of them through this resolver) target the file your reads
actually honour. Omit it for a non-filesystem backend: a `Path` cannot
represent Vault or a database, so the path-based write helpers stay on
the host default — the honest ceiling of that API. A non-`Path`
declaration is ignored (step 2 falls through).

#### `multi_account_auth: bool` — operator-shared OAuth, N clients

Declare `multi_account_auth = True` when the store's credentials are
operator-shared across many client accounts — e.g. one Google OAuth
client (plus the optional legacy `developer_token`), one Meta app,
serving N clients whose `customer_id` / `account_id` arrive
per-request out of band. The `mureo configure` OAuth flow then
persists only the shared credentials and skips the per-account
picker (#198).

The value is honoured **only when it is exactly `True`** — `"yes"`,
`1`, and a non-empty list all resolve to `False`, because a mistyped
store must not silently suppress the picker. Note that this flag also
flips the account allow-lists into fail-closed mode (below) — the two
capabilities are designed as a pair.

The flag also turns off the environment-variable fallback of the
ChatGPT Ads (`CHATGPT_ADS_API_KEY`) and Amazon Ads (`AMAZON_ADS_*`)
credential loaders, resolved by
`runtime_account_env_fallback_allowed()` (the negation of
`runtime_multi_account_auth()`). Those variables name one ad account,
and every account your backend serves shares one process environment,
so an account without its own section must not read another account's
credentials (#1057): ChatGPT Ads then fails with `no_credentials`, and
Amazon Ads reports the platform as not configured. Store the section per
account instead.

The `GOOGLE_ADS_*` and `META_ADS_*` fallbacks stay on, and Search Console
reuses the Google credentials. On a multi-account backend those
credentials are the operator-shared ones by design, and the account a
call reaches is bound to your allow-lists (`google_ads_customer_ids`,
`meta_account_ids`, `search_console_sites`), which fail closed when
absent. A `GOOGLE_ADS_CUSTOMER_ID` default outside the client's list is
not used.

#### `ui_plugin_credential_fields` — scoping the dashboard credential form

A per-provider allow-list of the credential-field keys the configure
dashboard's "Connection credentials" section should render, e.g.
`{"yahoo_ads": {"client_id", "client_secret", "refresh_token"}}`. A
multi-account backend uses it to surface only operator-shared auth
fields and hide per-account ids that belong on its own per-client
form — without it, a stale shared `account_id` saved in the dashboard
can hijack every client's calls (the #202 incident that motivated
#207).

Consumers treat the resolved mapping as: provider present → render
only the listed keys (drop the card entirely when none remain);
provider absent → keep all fields, so an unknown future plugin stays
fully usable.

Normalization is strict but silent: a non-`Mapping` declaration
resolves to `None` (no scoping); non-`str` provider keys are skipped;
a value that is a `str` / `bytes` or not a `Collection` is skipped;
if nothing survives, the result is `None`. A mistype must never *hide*
fields the operator needs.

#### The account allow-lists — `search_console_sites`, `meta_account_ids`, `google_ads_customer_ids`

The Search Console / Meta Ads / Google Ads MCP tools take their
account argument (`site_url` / `account_id` / `customer_id`) as a free
caller argument, while a multi-account backend's shared OAuth can
reach **every** client's properties — nothing else stops one client's
workspace from querying a sibling's account. A multi-tenant backend
closes the gap by declaring, for the active client, the allow-list of
accounts each platform may touch; the platform handlers then enforce
the effective id against it (#375, #411).

All three share one resolution contract:

- **No factory registered** → `None` (standalone OSS, unrestricted).
- **A usable declaration** — any `Collection[str]` that is not itself
  a `str` / `bytes` → a `frozenset` of its non-blank string entries.
  Declaring the attribute opts *into* scoping, so an empty (or
  all-blank) collection is scoping ON with zero accounts — the
  handlers fail fast with "not configured for this client".
- **Absent or unusable, on a multi-account backend**
  (`multi_account_auth is True`) → an **empty `frozenset`, not
  `None`** — fail **closed**. A shared-OAuth backend that reaches many
  clients must scope these platforms; a forgotten or mistyped
  allow-list must not silently reopen the cross-client leak. This is
  the one place in the family where a mistype blocks instead of
  reverting to permissive.
- **Absent or unusable, on a single-account backend** → `None`
  (unrestricted — no shared-OAuth cross-client risk).

A bare `str` is "unusable", never a one-element allow-list — iterating
it would produce per-character entries. Handler-side comparison is
forgiving about formatting: Meta entries may be `act_`-prefixed or
bare numeric (compared prefix-insensitively); Google Ads entries may
carry hyphens or not (compared hyphen-insensitively).

#### `amazon_token_saver` — binding refreshed Amazon tokens to the tenant

The Amazon bridge mints and refreshes the short-lived LwA access token
itself (one exchange per dispatch) and must persist the result, or the
next call burns another exchange against a refresh token Amazon may
already have rotated. Its default writer targets the runtime-resolved
`credentials.json` (#512) — correct for a single-tenant install, wrong
for multi-tenant, where that file is the operator-shared base whose
reads strip the per-client token fields: refreshed tokens land where
nothing reads them back.

Declare `amazon_token_saver` — a callable taking
`(access_token, refresh_token)` where `refresh_token` may be `None` —
and the bridge persists every refresh through it, binding the tokens
to the **active tenant's** store (#511). Anything non-callable
resolves to `None` and the bridge falls back to its default writer: a
mistype must not break the refresh path.

### The `StateStore` client registry — Reports across many clients

The capabilities above hang off your `SecretStore`. One more family hangs
off your **`StateStore`**, and it is what turns the configure-UI's Reports
tab from a single-workspace view into a client index. All three are
optional and read defensively (`getattr` + `callable`), so a store that
declares none of them keeps the OSS single-workspace behaviour exactly.

| Method | Returns | Consulted by |
|---|---|---|
| `list_clients()` | `list[dict]` — one row per selectable client | `mureo.web.report_clients.list_report_clients` |
| `state_store_for_client(slug)` | the `StateStore` to read for that client | `mureo.web.report_clients.state_store_for_client` |
| `set_client_archived(slug, archived)` | `None` | `mureo.web.report_clients.set_report_client_archived` |

Each `list_clients()` row is normalized to
`{slug, name, active, archived}`:

- `slug` (required, non-empty) identifies the client everywhere else;
  a row without one is dropped.
- `name` defaults to the slug.
- `active` and `archived` default to `False`, and a non-bool value is
  coerced rather than raising — a backend that writes `"yes"` or `1` still
  renders. `list_clients()` raising, or returning a non-list, is treated
  as "no seam at all": a backend bug must not blank out the picker.

#### `archived` — a decision about the client, not a view preference

An archived client is off the Reports index and no summary is fetched for
it. That is the *visible* half; the half that matters is that **your**
digest / sync process must stop collecting that client's figures while the
flag is set. mureo cannot do that for you — it only records the decision
through `set_client_archived` and renders the consequence honestly: the
confirmation the operator sees says the figures are not collected while
archived and that un-archiving does not backfill the gap. Do not
re-interpret the flag as "hide from the list"; the wording in the UI would
then be a lie.

Un-archiving is reachable from the same screen (a disclosure listing the
archived clients), so an operator can always undo it without hand-editing
your registry.

#### No `set_client_archived`, no archive control

`GET /api/reports/clients` advertises the capability as `can_archive`, and
the dashboard renders the archive control **only** when it is `true` — not
rendered-and-disabled. An OSS-only single-workspace install has no client
registry to record the decision in, so it never shows the control at all
and is completely unaffected by this feature. A mistyped declaration (a
plain attribute rather than a method) reads as absent for the same reason
every other capability does: the value must be callable.

`POST /api/reports/clients/archive` relays `{slug, archived}` to your seam.
`archived` must be a real JSON boolean: a missing field or a non-bool is
refused with `400 {"error": "archived_required"}` and your seam is never
called. It is validated rather than coerced because it decides whether a
client's figures get collected at all — `bool("false")` is `True`, so
coercion would archive a client whose caller meant the opposite, and a
defaulted-to-`False` missing field would silently resume collection.
Reject a non-bool on your side too; the two halves of this contract must
agree about what `archived: "false"` means.

A seam that raises is logged server-side and answered with a plain
`400 {"error": "archive_failed"}` — your exception's message never reaches
the browser. A blank slug is `400 {"error": "slug_required"}`.

Card **order** on the index is deliberately *not* part of this seam. It is
per-operator and browser-local (`localStorage`): purely visual, and two
operators sharing one deployment reasonably want different orders, so it
is never imposed through the backend.

### Minimal example

```python
# mureo_acme_backend/context.py
"""Multi-tenant RuntimeContext for the Acme host."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from mureo.core.runtime_context import RuntimeContext, default_runtime_context


class AcmeSecretStore:
    """Tenant-scoped SecretStore over the host's own storage."""

    # Operator-shared OAuth serving N clients (#198). Also flips the
    # allow-lists below into fail-closed mode.
    multi_account_auth = True

    # The dashboard renders only shared auth fields for this provider;
    # per-account ids live on the host's own per-client forms (#207).
    ui_plugin_credential_fields = {
        # developer_token is optional (legacy) since Google's 2026-09-09 sunset
        "google_ads": {
            "client_id", "client_secret", "refresh_token", "developer_token",
        },
    }

    def __init__(self, tenant: AcmeTenant) -> None:
        self._tenant = tenant

    # Account allow-lists for the ACTIVE tenant (#375 / #411).
    @property
    def google_ads_customer_ids(self) -> frozenset[str]:
        return self._tenant.google_ads_customer_ids

    @property
    def meta_account_ids(self) -> frozenset[str]:
        return self._tenant.meta_account_ids

    @property
    def search_console_sites(self) -> frozenset[str]:
        return self._tenant.search_console_sites

    # Amazon LwA refresh persistence, bound to the tenant (#511).
    def amazon_token_saver(
        self, access_token: str, refresh_token: str | None
    ) -> None:
        self._tenant.save_amazon_tokens(access_token, refresh_token)

    # --- SecretStore base contract -----------------------------------
    def load(self, key: str) -> dict[str, Any]:
        return dict(self._tenant.credentials.get(key, {}))

    def save(self, key: str, value: dict[str, Any]) -> None:
        self._tenant.store_credentials(key, dict(value))

    def delete(self, key: str) -> None:
        self._tenant.drop_credentials(key)  # idempotent


def build_runtime_context() -> RuntimeContext:
    tenant = resolve_active_tenant()  # however your host decides this
    return replace(
        default_runtime_context(),
        secret_store=AcmeSecretStore(tenant),
        workspace_id=tenant.id,
        # Free-text warnings the context read tools echo to the agent (#767).
        notices=("launched outside a client workspace",),
    )
```

```toml
[project.entry-points."mureo.runtime_context_factory"]
acme = "mureo_acme_backend.context:build_runtime_context"
```

Two things worth noting:

- `dataclasses.replace` on the frozen context keeps the file-backed
  defaults for the state / knowledge / throttle stores while swapping
  only the pieces the host owns; construct `RuntimeContext(...)`
  directly to replace all four.
- **One process, one tenant.** `get_runtime_context()` caches for the
  process lifetime, matching mureo's "one directory = one session"
  model — a host serving many tenants concurrently isolates them per
  process. `reset_runtime_context()` exists for tests, not for
  mid-run tenant switching.

---

## Related documentation

- [ABI-stability.md](./ABI-stability.md) — what is breaking, what is
  not, deprecation policy.
- [architecture.md](./architecture.md) — overall mureo architecture
  (provider layer + workflow commands + skills + MCP server).
- [authentication.md](./authentication.md) — how mureo loads
  credentials for built-in adapters (reference for plugin
  credential loading).
- Built-in adapters in source — `mureo/adapters/google_ads/adapter.py`
  and `mureo/adapters/meta_ads/adapter.py` are reference
  implementations covering all four Protocols between them.
