"""Unit tests for ``mureo.providers.catalog``.

Pins the integrity of the Phase 1 catalog (Google Ads / Meta Ads / GA4 official
MCP servers) and ``ProviderSpec`` immutability.
"""

from __future__ import annotations

import dataclasses

import pytest


@pytest.mark.unit
def test_catalog_has_phase1_providers() -> None:
    """``CATALOG`` contains exactly the three Phase 1 ids.

    Search Console is intentionally absent (mureo's native MCP remains
    canonical for it). No Cursor- or Codex-only entries in Phase 1.
    """
    from mureo.providers.catalog import CATALOG

    ids = {spec.id for spec in CATALOG}
    assert ids == {
        "google-ads-official",
        "meta-ads-official",
        "ga4-official",
        "tiktok-ads-official",
    }


@pytest.mark.unit
def test_official_provider_id_lists_match_catalog() -> None:
    """The hardcoded ``OFFICIAL_PROVIDER_IDS`` tuples (``status_collector``
    and ``setup_actions``) must stay in sync with ``CATALOG`` — every
    catalog entry is an official provider. Guards against silent drift when
    a provider is added to only one of the three places."""
    from mureo.providers.catalog import CATALOG
    from mureo.web.setup_actions import _OFFICIAL_PROVIDER_IDS
    from mureo.web.status_collector import OFFICIAL_PROVIDER_IDS

    catalog_ids = {spec.id for spec in CATALOG}
    assert set(OFFICIAL_PROVIDER_IDS) == catalog_ids
    assert set(_OFFICIAL_PROVIDER_IDS) == catalog_ids


@pytest.mark.unit
def test_catalog_ids_unique() -> None:
    """Every ``spec.id`` is unique across ``CATALOG``."""
    from mureo.providers.catalog import CATALOG

    ids = [spec.id for spec in CATALOG]
    assert len(ids) == len(set(ids))


@pytest.mark.unit
def test_catalog_specs_are_frozen() -> None:
    """``ProviderSpec`` is a frozen dataclass; mutation raises."""
    from mureo.providers.catalog import CATALOG

    spec = CATALOG[0]
    with pytest.raises(dataclasses.FrozenInstanceError):
        spec.id = "tampered"  # type: ignore[misc]


@pytest.mark.unit
def test_install_argv_is_sequence_form() -> None:
    """Every spec uses tuple argv (no shell strings, no in-place mutation).

    The argv must be a tuple rather than a list so the catalog is immutable
    by interface — ``frozen=True`` on the dataclass blocks attribute
    reassignment but not in-place mutation of a contained list.

    Hosted entries (``install_kind="hosted_http"``) use an empty tuple
    because no subprocess install is invoked. Non-hosted entries must be
    non-empty (the installer would otherwise raise ``ValueError``).
    """
    from mureo.providers.catalog import CATALOG

    for spec in CATALOG:
        assert isinstance(spec.install_argv, tuple), spec.id
        for token in spec.install_argv:
            assert isinstance(token, str), spec.id
        if spec.install_kind != "hosted_http":
            assert len(spec.install_argv) >= 1, spec.id


@pytest.mark.unit
def test_install_argv_executable_in_allowlist() -> None:
    """First argv element must be in the ``{pipx, npm}`` allow-list.

    Defense against catalog tampering allowing arbitrary commands. Hosted
    entries (``install_kind="hosted_http"``) are exempt because they
    invoke no subprocess — their ``install_argv`` is empty by design.
    """
    from mureo.providers.catalog import CATALOG

    allowed = {"pipx", "npm"}
    for spec in CATALOG:
        if spec.install_kind == "hosted_http":
            # Empty argv is correct for hosted entries; allow-list does not
            # apply (no executable is ever invoked).
            assert spec.install_argv == (), spec.id
            continue
        assert spec.install_argv[0] in allowed, (
            f"{spec.id} install_argv[0]={spec.install_argv[0]!r} " f"not in {allowed}"
        )


@pytest.mark.unit
def test_get_provider_by_id() -> None:
    """``get_provider`` returns matching spec; unknown id raises ``KeyError``."""
    from mureo.providers.catalog import get_provider

    spec = get_provider("google-ads-official")
    assert spec.id == "google-ads-official"

    with pytest.raises(KeyError):
        get_provider("does-not-exist")


@pytest.mark.unit
def test_required_env_documents_credentials() -> None:
    """Required env vars are documented for every Phase 1 provider.

    Hosted entries (Meta Ads, ``install_kind="hosted_http"``) authenticate
    via interactive browser OAuth on first connect, so they correctly
    declare ``required_env=()`` — no env vars to pre-populate.
    """
    from mureo.providers.catalog import get_provider

    google = get_provider("google-ads-official")
    assert "GOOGLE_APPLICATION_CREDENTIALS" in google.required_env

    meta = get_provider("meta-ads-official")
    # Meta uses interactive OAuth — no pre-populated env vars expected.
    assert meta.required_env == ()

    ga4 = get_provider("ga4-official")
    assert len(ga4.required_env) >= 1

    tiktok = get_provider("tiktok-ads-official")
    # TikTok uses interactive OAuth — no pre-populated env vars expected.
    assert tiktok.required_env == ()


@pytest.mark.unit
def test_tiktok_ads_is_hosted_layered_endpoint() -> None:
    """TikTok's official provider is a hosted HTTP MCP that mureo points at
    the Progressive Disclosure (layered) endpoint, authenticates via browser
    OAuth (no env vars), and does NOT overlap a mureo-native platform."""
    from mureo.providers.catalog import get_provider

    tiktok = get_provider("tiktok-ads-official")
    assert tiktok.install_kind == "hosted_http"
    assert tiktok.install_argv == ()
    assert tiktok.mcp_server_config["type"] == "http"
    assert (
        tiktok.mcp_server_config["url"]
        == "https://business-api.tiktok.com/open_mcp/tt-ads-mcp-layer"
    )
    # mureo has no native TikTok platform, so no coexistence toggle applies.
    assert tiktok.coexists_with_mureo_platform is None


@pytest.mark.unit
def test_google_ads_required_env_is_adc_not_client_library() -> None:
    """#102: ``google-ads-mcp`` authenticates via ADC, so the official
    provider requires a service-account path
    (``GOOGLE_APPLICATION_CREDENTIALS``) — NOT the Client-Library trio,
    which the upstream ignores. Declaring the trio as required made mureo
    wrongly treat a client-library-only user as 'credentialed'.

    #751: the developer token moved to ``optional_env`` — Google stopped
    issuing them on 2026-09-09 and the upstream README lists it as
    optional, so gating on it would misreport a credentialed user."""
    from mureo.providers.catalog import get_provider

    google = get_provider("google-ads-official")

    assert google.required_env == ("GOOGLE_APPLICATION_CREDENTIALS",)
    assert "GOOGLE_ADS_DEVELOPER_TOKEN" not in google.required_env
    # The Client-Library trio must NOT be required (upstream ignores it).
    assert "GOOGLE_ADS_CLIENT_ID" not in google.required_env
    assert "GOOGLE_ADS_CLIENT_SECRET" not in google.required_env
    assert "GOOGLE_ADS_REFRESH_TOKEN" not in google.required_env


@pytest.mark.unit
def test_provider_spec_has_optional_env_default_empty() -> None:
    """``ProviderSpec`` gains an ``optional_env`` tuple (emitted into the
    upstream env when present, but NOT gated on). It defaults to ``()`` so
    existing entries need no change."""
    from mureo.providers.catalog import get_provider

    meta = get_provider("meta-ads-official")
    assert meta.optional_env == ()

    ga4 = get_provider("ga4-official")
    # #937: the name the upstream README documents
    assert ga4.optional_env == ("GOOGLE_CLOUD_PROJECT",)


@pytest.mark.unit
def test_google_ads_optional_env_carries_login_customer_id() -> None:
    """The optional ``GOOGLE_ADS_LOGIN_CUSTOMER_ID`` (MCC login id) and the
    legacy ``GOOGLE_ADS_DEVELOPER_TOKEN`` (#751) are emitted into the
    upstream env when set, but neither is required to consider the
    provider credentialed."""
    from mureo.providers.catalog import get_provider

    google = get_provider("google-ads-official")
    assert google.optional_env == (
        "GOOGLE_ADS_LOGIN_CUSTOMER_ID",
        "GOOGLE_ADS_DEVELOPER_TOKEN",
    )


@pytest.mark.unit
def test_coexists_with_mureo_platform_correctly_set() -> None:
    """Every Phase 1 provider declares the mureo platform it overlaps with."""
    from mureo.providers.catalog import get_provider

    google = get_provider("google-ads-official")
    assert google.coexists_with_mureo_platform == "google_ads"

    meta = get_provider("meta-ads-official")
    assert meta.coexists_with_mureo_platform == "meta_ads"

    ga4 = get_provider("ga4-official")
    assert ga4.coexists_with_mureo_platform == "ga4"

    tiktok = get_provider("tiktok-ads-official")
    assert tiktok.coexists_with_mureo_platform is None


@pytest.mark.unit
def test_no_catalog_entry_starts_pipx_directly() -> None:
    """pipx reads the folder it is started in, and a host starts a server in
    the folder it was opened in, so no entry may have ``pipx`` as its
    command; a provider added later goes through ``pipx_run_entry``."""
    from mureo.providers.catalog import CATALOG

    for spec in CATALOG:
        assert spec.mcp_server_config.get("command") != "pipx", spec.id


@pytest.mark.unit
@pytest.mark.parametrize(
    ("provider_id", "spec", "app"),
    [
        (
            "google-ads-official",
            "git+https://github.com/googleads/google-ads-mcp.git",
            "google-ads-mcp",
        ),
        ("ga4-official", "analytics-mcp", "analytics-mcp"),
    ],
)
def test_pipx_providers_are_built_by_pipx_run_entry(
    provider_id: str, spec: str, app: str
) -> None:
    import json
    import sys

    from mureo.providers.catalog import PIPX_APPS, get_provider
    from mureo.providers.pipx_launch import pipx_run_entry

    config = get_provider(provider_id).mcp_server_config
    on_disk = json.loads(json.dumps(dict(config)))
    assert on_disk == pipx_run_entry(sys.executable, spec, app)
    assert on_disk == PIPX_APPS[provider_id].entry(sys.executable)


@pytest.mark.unit
def test_pipx_apps_cover_every_pipx_provider() -> None:
    from mureo.providers.catalog import CATALOG, PIPX_APPS

    assert set(PIPX_APPS) == {s.id for s in CATALOG if s.install_kind == "pipx"}
