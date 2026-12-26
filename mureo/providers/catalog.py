"""Catalog of official Phase 1 MCP providers.

Each entry describes:
- how to install the underlying package (``install_argv`` — list-form only,
  first element constrained to the ``{pipx, npm}`` allow-list enforced by
  ``mureo.providers.installer.run_install``; hosted entries use an empty
  tuple and skip the subprocess path entirely);
- the ``mcpServers.<id>`` payload written into ``~/.claude/settings.json``
  (for ``hosted_http`` entries this is the Claude Code ``{"type": "http",
  "url": "..."}`` shape; for local-install entries it is the
  ``{"command": "...", "args": [...]}`` shape, which for pipx providers
  :func:`mureo.providers.pipx_launch.pipx_run_entry` builds);
- which credential env vars the user must set for the server to function
  (hosted entries use interactive browser OAuth on first connect, so this
  is the empty tuple);
- whether this provider overlaps with a platform that mureo also serves
  natively (drives the coexistence warning surfaced by the CLI).

The catalog is intentionally baked into source — values are not user-supplied
in Phase 1, which keeps subprocess argv safe by construction.
"""

from __future__ import annotations

import sys
import types
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from mureo.providers.pipx_launch import PYTHON, PipxApp

if TYPE_CHECKING:
    from collections.abc import Mapping

# Absolute interpreter running `mureo configure` (the env where mureo IS
# installed and known-working). pipx-based official providers pin their
# venv to THIS Python rather than letting pipx pick the newest one on
# PATH: the upstream `google-ads-mcp` dep chain (aiofile -> a newer
# importlib_metadata) raises `KeyError: 'Author'` and crashes on import
# under Python >= 3.11, so an unpinned `pipx run` registers but then
# "✗ Failed to connect". Same philosophy as the mureo MCP `sys.executable`
# fix. Captured at import time (stable for the configure process).
_PIPX_PYTHON = sys.executable

_GOOGLE_ADS_SPEC = "git+https://github.com/googleads/google-ads-mcp.git"

#: How each pipx provider is started (see :mod:`mureo.providers.pipx_launch`)
#: and the ``args`` every earlier release registered it with under
#: ``command`` ``pipx``: one form, unchanged since the
#: catalog was added.
_GOOGLE_ADS_APP = PipxApp(
    spec=_GOOGLE_ADS_SPEC,
    app="google-ads-mcp",
    released=(
        ("run", "--python", PYTHON, "--spec", _GOOGLE_ADS_SPEC, "google-ads-mcp"),
    ),
)
_GA4_APP = PipxApp(
    spec="analytics-mcp",
    app="analytics-mcp",
    released=(("run", "--python", PYTHON, "analytics-mcp"),),
)

InstallKind = Literal["pipx", "npm", "hosted_http"]
CoexistsPlatform = Literal["google_ads", "meta_ads", "ga4"]


def _freeze_config(payload: dict[str, Any]) -> Mapping[str, Any]:
    """Wrap a dict in ``MappingProxyType`` so catalog entries are read-only.

    Only the top-level dict is frozen — nested lists are converted to tuples
    so the entire payload is immutable by interface, foreclosing mutation as
    a vector for catalog tampering.
    """

    def _freeze_value(value: Any) -> Any:
        if isinstance(value, list):
            return tuple(_freeze_value(v) for v in value)
        if isinstance(value, dict):
            return types.MappingProxyType(
                {k: _freeze_value(v) for k, v in value.items()}
            )
        return value

    return types.MappingProxyType({k: _freeze_value(v) for k, v in payload.items()})


@dataclass(frozen=True)
class ProviderSpec:
    """Immutable description of an official MCP provider.

    Fields:
        id: stable identifier used as the ``mcpServers`` key and CLI argument.
        display_name: human label shown in ``mureo providers list``.
        install_kind: package-manager family — ``pipx``, ``npm``, or
            ``hosted_http``. Hosted entries skip the subprocess path
            entirely (``install_argv`` is empty); their
            ``mcp_server_config`` is written directly into the host's
            settings file and the MCP client handles auth on first
            connect (typically OAuth in a browser).
        install_argv: exact argv tuple passed to ``subprocess.run`` (list-form
            only — never a shell string). First element must be in the
            installer allow-list. Empty tuple for ``hosted_http`` entries
            (no subprocess invoked). Tuple instead of list so the catalog
            is immutable by interface, not only by attribute reassignment.
        mcp_server_config: payload written to ``mcpServers[id]`` in the
            host config file (Claude Code's ``settings.json``). Typed as
            ``Mapping`` (a read-only ``MappingProxyType`` in practice) so
            callers cannot mutate a shared catalog payload in place.
        required_env: tuple of environment variable names the user must
            populate before the official server functions. ALL must resolve
            to a stored value for mureo to treat the provider as
            credentialed (and only then step its native tools aside). Never
            logged or printed with values.
        notes: short human note rendered alongside ``list``; may mention
            authentication caveats.
        coexists_with_mureo_platform: when non-None, the platform has a
            ``MUREO_DISABLE_<PLATFORM>`` flag that the CLI manages and a
            coexistence note; whether mureo registers native tools for it is
            answered by ``mureo.providers.coexistence.has_native_tools``.
        optional_env: tuple of environment variable names that are injected
            into the upstream server's env block WHEN present, but are NOT
            required to consider the provider credentialed (e.g. an MCC
            login-customer-id). Defaults to the empty tuple.
    """

    id: str
    display_name: str
    install_kind: InstallKind
    install_argv: tuple[str, ...]
    mcp_server_config: Mapping[str, Any]
    required_env: tuple[str, ...]
    notes: str
    coexists_with_mureo_platform: CoexistsPlatform | None
    optional_env: tuple[str, ...] = ()


CATALOG: tuple[ProviderSpec, ...] = (
    ProviderSpec(
        id="google-ads-official",
        display_name="Google Ads (official MCP)",
        install_kind="pipx",
        install_argv=(
            "pipx",
            "install",
            "--python",
            _PIPX_PYTHON,
            _GOOGLE_ADS_SPEC,
        ),
        mcp_server_config=_freeze_config(_GOOGLE_ADS_APP.entry(_PIPX_PYTHON)),
        required_env=("GOOGLE_APPLICATION_CREDENTIALS",),
        optional_env=(
            "GOOGLE_ADS_LOGIN_CUSTOMER_ID",
            "GOOGLE_ADS_DEVELOPER_TOKEN",
        ),
        notes=(
            "Installs the official Google Ads MCP from "
            "github.com/googleads/google-ads-mcp via pipx. The upstream "
            "authenticates via Application Default Credentials (ADC): set "
            "`GOOGLE_APPLICATION_CREDENTIALS` to a Google Ads service-account "
            "JSON (or run `gcloud auth application-default login`). It does "
            "NOT read the Client-Library client_id/secret/refresh_token. "
            "Optional `GOOGLE_ADS_LOGIN_CUSTOMER_ID` for MCC access and "
            "optional `GOOGLE_ADS_DEVELOPER_TOKEN` (legacy — Google stopped "
            "issuing them 2026-09); a FastMCP OAuth proxy is also supported "
            "upstream but not wired by mureo."
        ),
        coexists_with_mureo_platform="google_ads",
    ),
    ProviderSpec(
        id="meta-ads-official",
        display_name="Meta Ads (official hosted MCP)",
        install_kind="hosted_http",
        # Hosted endpoint — no local install step. Meta delivers its official
        # Ads MCP as a hosted HTTP service at `https://mcp.facebook.com/ads`
        # (announced 2026-04-29 as "Meta Ads AI Connectors"; verified
        # 2026-05-12 via live HTTP probe — endpoint returns HTTP 401 with
        # `WWW-Authenticate: Bearer resource_metadata=...oauth-protected-
        # resource/ads`, the standard MCP HTTP-transport OAuth handshake).
        install_argv=(),
        mcp_server_config=_freeze_config(
            {
                "type": "http",
                "url": "https://mcp.facebook.com/ads",
            }
        ),
        # Auth is interactive browser-OAuth via Meta Business Login on first
        # connect — no env vars need to be pre-populated. The user picks
        # which Business Manager / ad account(s) to authorize during the
        # OAuth consent flow.
        required_env=(),
        notes=(
            "Meta's official hosted MCP at `https://mcp.facebook.com/ads` "
            "(announced 2026-04-29 as Meta Ads AI Connectors). It does "
            "NOT support OAuth dynamic client registration, so it cannot "
            "be authenticated as a Claude Code user-scope server "
            "(`/mcp` fails: redirect_uris not registered) — mureo does "
            "not register it locally. Add it as a Claude.ai account "
            "connector instead (claude.ai → Settings → Connectors → Add "
            "custom connector → the URL above); Anthropic brokers the "
            "Meta Business sign-in there and it then works account-wide "
            "in Claude Code and Claude Desktop. Public beta, free during "
            "the beta."
        ),
        coexists_with_mureo_platform="meta_ads",
    ),
    ProviderSpec(
        id="ga4-official",
        display_name="Google Analytics 4 (official MCP)",
        install_kind="pipx",
        install_argv=("pipx", "install", "--python", _PIPX_PYTHON, "analytics-mcp"),
        mcp_server_config=_freeze_config(_GA4_APP.entry(_PIPX_PYTHON)),
        required_env=(
            "GOOGLE_APPLICATION_CREDENTIALS",
            "GOOGLE_PROJECT_ID",
        ),
        # Bound to ``ga4.project_id`` by the alias entry in
        # ``mureo.providers.credential_env._SECTION_FIELD_OVERRIDES`` (#937);
        # the two must stay together or the name is silently not emitted.
        optional_env=("GOOGLE_CLOUD_PROJECT",),
        notes=(
            "Installs Google's official Analytics MCP (`analytics-mcp` on "
            "PyPI, repo github.com/googleanalytics/google-analytics-mcp) "
            "via pipx. Read-only access to GA4 Reporting and Admin APIs. "
            "The upstream authenticates via Application Default Credentials "
            "(ADC): set `GOOGLE_APPLICATION_CREDENTIALS` to any ADC "
            "credential file that can authenticate with the "
            "`https://www.googleapis.com/auth/analytics.readonly` scope — a "
            "service-account key, the `authorized_user` file written by "
            "`gcloud auth application-default login`, or an "
            "`external_account` configuration. `GOOGLE_CLOUD_PROJECT` (the "
            "name the upstream documents) is emitted from the same stored "
            "project id as `GOOGLE_PROJECT_ID`. The GA4 property id is "
            "passed per-request, not via env var."
        ),
        coexists_with_mureo_platform="ga4",
    ),
    ProviderSpec(
        id="tiktok-ads-official",
        display_name="TikTok Ads (official hosted MCP)",
        install_kind="hosted_http",
        # Hosted endpoint — no local install step. TikTok delivers its
        # official "TikTok for Business MCP Server" as a hosted HTTP service
        # (launched at TikTok World '26, 2026-05-13; docs at
        # business-api.tiktok.com/portal/docs/tiktok-ads-mcp-server/v1.3,
        # verified 2026-07-02). Two endpoints are published:
        # `tt-ads-mcp-flat` loads all ~400 tools at connect, while
        # `tt-ads-mcp-layer` (Progressive Disclosure) loads ~40 core tools
        # and surfaces the rest on demand. mureo defaults to the layered
        # endpoint to keep the exposed tool surface small.
        install_argv=(),
        mcp_server_config=_freeze_config(
            {
                "type": "http",
                "url": "https://business-api.tiktok.com/open_mcp/tt-ads-mcp-layer",
            }
        ),
        # Auth is interactive browser-OAuth via the user's TikTok for Business
        # account on first connect (sign in to TikTok Ads Manager, then
        # authorize) — no developer token or env vars are pre-populated.
        required_env=(),
        notes=(
            "TikTok's official hosted MCP (\"TikTok for Business MCP "
            "Server\", launched at TikTok World '26). mureo points at the "
            "Progressive Disclosure endpoint "
            "`business-api.tiktok.com/open_mcp/tt-ads-mcp-layer` (~40 core "
            "tools, the rest discovered on demand); the full-surface "
            "`tt-ads-mcp-flat` (~400 tools) is also published. Read-write "
            "across campaign management, reporting, catalogs, creatives, "
            "audiences, and Business Center. Auth is interactive browser "
            "OAuth via your TikTok for Business account on first connect "
            "(no developer token or env vars). Like other hosted providers, "
            "mureo does not register it locally — add it as a Claude.ai "
            "connector (mureo prints the steps). TikTok also documents "
            "direct registration as a remote HTTP MCP server, which "
            "advanced users can configure manually. On Codex, the Connect "
            "button of `mureo configure` has Codex register it as "
            "`tiktok-ads` and opens the browser sign-in (the same as "
            "`codex mcp add tiktok-ads --url "
            "https://business-api.tiktok.com/open_mcp/tt-ads-mcp-layer`). "
            "Public beta."
        ),
        coexists_with_mureo_platform=None,
    ),
)


def get_catalog() -> tuple[ProviderSpec, ...]:
    """Return the immutable Phase 1 catalog."""
    return CATALOG


def get_provider(provider_id: str) -> ProviderSpec:
    """Return the spec for ``provider_id``.

    Raises:
        KeyError: when no entry matches ``provider_id``.
    """
    for spec in CATALOG:
        if spec.id == provider_id:
            return spec
    raise KeyError(provider_id)


#: The pipx providers by catalog id, for rewriting the forms earlier
#: releases registered.
PIPX_APPS: Mapping[str, PipxApp] = types.MappingProxyType(
    {"google-ads-official": _GOOGLE_ADS_APP, "ga4-official": _GA4_APP}
)
