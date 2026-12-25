"""BYOD integration tests — runtime / client / factory / CLI.

The bundle-import pipeline itself is unit-tested in
``tests/test_byod_bundle.py``. This file covers the surrounding
contracts:

  - manifest read/write resilience (missing / corrupt / wrong schema)
  - BYOD clients reading the CSVs produced by the bundle importer
  - Mutation guards on every BYOD client class
  - MCP factory routing (BYOD active → BYOD client; otherwise Live API)
  - CLI surface (``mureo byod import / status / remove / clear``)
  - No-outbound-network guarantee under BYOD-mode tool dispatch
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from typer.testing import CliRunner

if TYPE_CHECKING:
    from pathlib import Path


# ---------------------------------------------------------------------------
# xlsx fixture builder
# ---------------------------------------------------------------------------


def _make_workbook(tmp_path: Path, *, tabs: dict[str, list[list]]) -> Path:
    """Create an xlsx file at ``tmp_path/test.xlsx`` with the given tabs."""
    from openpyxl import Workbook

    wb = Workbook()
    default = wb.active
    wb.remove(default)
    for name, rows in tabs.items():
        sheet = wb.create_sheet(name)
        for row in rows:
            sheet.append(row)
    out = tmp_path / "test.xlsx"
    wb.save(out)
    return out


def _google_ads_tabs() -> dict[str, list[list]]:
    return {
        "campaigns": [
            ["day", "campaign", "impressions", "clicks", "cost", "conversions"],
            ["2026-04-01", "Brand Search", 1000, 50, 25.5, 3.0],
            ["2026-04-02", "Brand Search", 1100, 55, 28.0, 4.0],
            ["2026-04-01", "Generic Search", 2000, 80, 60.0, 5.0],
        ],
        "ad_groups": [
            [
                "day",
                "campaign",
                "ad_group",
                "impressions",
                "clicks",
                "cost",
                "conversions",
            ],
            ["2026-04-01", "Brand Search", "Exact match", 800, 40, 20.0, 2.0],
        ],
        "keywords": [
            [
                "keyword",
                "match_type",
                "quality_score",
                "campaign",
                "ad_group",
                "impressions",
                "clicks",
                "cost",
                "conversions",
            ],
            ["mureo", "EXACT", 8, "Brand Search", "Exact match", 800, 40, 20.0, 2.0],
        ],
        "search_terms": [
            [
                "search_term",
                "campaign",
                "ad_group",
                "impressions",
                "clicks",
                "cost",
                "conversions",
            ],
            ["mureo byod", "Brand Search", "Exact match", 100, 12, 5.5, 1.0],
            ["best ads tool", "Generic Search", "SaaS", 200, 5, 3.0, 0.0],
        ],
    }


# ---------------------------------------------------------------------------
# Fake-home fixture (redirects ~/.mureo/ to tmp_path)
# ---------------------------------------------------------------------------


@pytest.fixture()
def fake_home(tmp_path, monkeypatch):
    fh = tmp_path / "home"
    fh.mkdir()
    monkeypatch.setattr("pathlib.Path.home", lambda: fh)
    return fh


@pytest.fixture()
def google_ads_xlsx(tmp_path, fake_home):
    """Create a workbook with Google Ads tabs and return its path."""
    return _make_workbook(tmp_path, tabs=_google_ads_tabs())


# ---------------------------------------------------------------------------
# Runtime: manifest resilience
# ---------------------------------------------------------------------------


def test_runtime_handles_missing_manifest(fake_home):
    from mureo.byod.runtime import byod_has, read_manifest

    assert read_manifest() is None
    assert byod_has("google_ads") is False


def test_runtime_rejects_unknown_schema(fake_home):
    from mureo.byod.runtime import byod_data_dir, read_manifest

    byod_data_dir().mkdir(parents=True)
    (byod_data_dir() / "manifest.json").write_text(
        json.dumps({"schema_version": 999, "platforms": {}}),
        encoding="utf-8",
    )
    assert read_manifest() is None  # Unknown schema treated as inactive.


def test_runtime_rejects_corrupt_manifest(fake_home):
    from mureo.byod.runtime import byod_data_dir, read_manifest

    byod_data_dir().mkdir(parents=True)
    (byod_data_dir() / "manifest.json").write_text(
        "this is not valid json",
        encoding="utf-8",
    )
    assert read_manifest() is None


def test_byod_data_dir_returns_under_home(fake_home):
    from mureo.byod.runtime import byod_data_dir

    assert byod_data_dir() == fake_home / ".mureo" / "byod"


def test_stale_manifest_treated_as_inactive(google_ads_xlsx, fake_home):
    """Manifest references google_ads but the directory is missing on disk
    (e.g. user did `rm -rf ~/.mureo/byod/google_ads/` out of band) — the
    runtime must treat the platform as inactive rather than raising."""
    import shutil

    from mureo.byod.bundle import import_bundle
    from mureo.byod.runtime import byod_data_dir, byod_has, manifest_path

    import_bundle(google_ads_xlsx)
    assert byod_has("google_ads") is True

    shutil.rmtree(byod_data_dir() / "google_ads")
    assert manifest_path().exists()
    assert byod_has("google_ads") is False


# ---------------------------------------------------------------------------
# Bundle import → manifest contents
# ---------------------------------------------------------------------------


def test_bundle_import_writes_manifest(google_ads_xlsx, fake_home):
    from mureo.byod.bundle import import_bundle
    from mureo.byod.runtime import byod_data_dir, read_manifest

    import_bundle(google_ads_xlsx)

    manifest = read_manifest()
    assert manifest is not None
    assert "google_ads" in manifest["platforms"]
    entry = manifest["platforms"]["google_ads"]
    assert entry["source_format"] == "mureo_sheet_bundle_google_ads_v1"
    assert entry["rows"] >= 1
    assert entry["campaigns"] >= 1

    g_dir = byod_data_dir() / "google_ads"
    assert (g_dir / "campaigns.csv").exists()
    assert (g_dir / "metrics_daily.csv").exists()


def test_bundle_remove_platform(google_ads_xlsx, fake_home):
    from mureo.byod.bundle import import_bundle
    from mureo.byod.installer import remove_platform
    from mureo.byod.runtime import byod_data_dir, read_manifest

    import_bundle(google_ads_xlsx)
    assert (byod_data_dir() / "google_ads").exists()

    removed = remove_platform("google_ads")
    assert removed is True
    assert not (byod_data_dir() / "google_ads").exists()
    # With no platforms left, manifest is cleared entirely.
    assert read_manifest() is None


def test_bundle_clear_all(google_ads_xlsx, fake_home):
    from mureo.byod.bundle import import_bundle
    from mureo.byod.installer import clear_all
    from mureo.byod.runtime import byod_data_dir

    import_bundle(google_ads_xlsx)
    assert byod_data_dir().exists()

    cleared = clear_all()
    assert cleared is True
    assert not byod_data_dir().exists()


def test_bundle_dedupe_same_file(google_ads_xlsx, fake_home):
    """Re-importing the same xlsx with --replace overwrites cleanly."""
    from mureo.byod.bundle import import_bundle

    first = import_bundle(google_ads_xlsx)
    second = import_bundle(google_ads_xlsx, replace=True)
    assert (
        first["google_ads"]["source_file_sha256"]
        == second["google_ads"]["source_file_sha256"]
    )


# ---------------------------------------------------------------------------
# BYOD clients read the CSVs the bundle importer writes
# ---------------------------------------------------------------------------


def test_byod_google_ads_client_reads_bundle_csv(google_ads_xlsx, fake_home):
    import asyncio

    from mureo.byod.bundle import import_bundle
    from mureo.byod.clients import ByodGoogleAdsClient
    from mureo.byod.runtime import byod_data_dir

    import_bundle(google_ads_xlsx)
    client = ByodGoogleAdsClient(
        data_dir=byod_data_dir() / "google_ads",
        customer_id="byod",
    )
    campaigns = asyncio.run(client.list_campaigns())
    assert len(campaigns) >= 1
    blob = json.dumps(campaigns, default=str)
    assert "Brand Search" in blob


def test_byod_google_ads_client_gets_one_ad_group(google_ads_xlsx, fake_home):
    """get_ad_group returns the row list_ad_groups lists, or None."""
    import asyncio

    from mureo.byod.bundle import import_bundle
    from mureo.byod.clients import ByodGoogleAdsClient
    from mureo.byod.runtime import byod_data_dir

    import_bundle(google_ads_xlsx)
    client = ByodGoogleAdsClient(
        data_dir=byod_data_dir() / "google_ads",
        customer_id="byod",
    )
    listed = asyncio.run(client.list_ad_groups())
    assert listed
    first = listed[0]
    assert asyncio.run(client.get_ad_group(first["id"])) == first
    assert asyncio.run(client.get_ad_group("999999999")) is None


def test_byod_google_ads_client_round_trips_cost(google_ads_xlsx, fake_home):
    """Regression test for the cost-vs-cost_jpy schema-parity bug:
    the input xlsx has cost values 25.5 + 28.0 + 60.0 = 113.5; the
    client's get_performance_report MUST surface non-zero spend, not
    silently drop it because of a column-name mismatch."""
    import asyncio

    from mureo.byod.bundle import import_bundle
    from mureo.byod.clients import ByodGoogleAdsClient
    from mureo.byod.runtime import byod_data_dir

    import_bundle(google_ads_xlsx)
    client = ByodGoogleAdsClient(
        data_dir=byod_data_dir() / "google_ads",
        customer_id="byod",
    )
    # period spans the test fixture dates (2026-04-01 / 04-02); even
    # if the test runs in a different real-world month, "LAST_30_DAYS"
    # is computed off the system clock at test time. We therefore use
    # an explicit ALL_TIME-equivalent by giving a very wide period
    # supported by _period_to_range, falling back to a date range on
    # the metrics rows.
    report = asyncio.run(client.get_performance_report(period="LAST_30_DAYS"))
    # The report may be empty if the system clock is far past the
    # fixture dates. In that case we still verify the underlying
    # metric rows carry cost > 0 by reading the metrics CSV directly.
    if report:
        total_cost = sum(float(r["cost"]) for r in report)
        assert total_cost > 0, f"All BYOD cost reads as 0: {report}"
    else:
        # System clock is outside the LAST_30_DAYS window. Read the
        # CSV directly to assert the column was written correctly.
        import csv as _csv

        metrics_csv = byod_data_dir() / "google_ads" / "metrics_daily.csv"
        with metrics_csv.open(encoding="utf-8") as f:
            reader = _csv.DictReader(f)
            assert (
                "cost_jpy" in reader.fieldnames
            ), f"adapter wrote wrong column name; got {reader.fieldnames}"
            costs = [float(row["cost_jpy"] or 0) for row in reader]
        assert sum(costs) > 0, "metrics_daily.csv lost cost values"


def test_to_int_accepts_float_formatted_strings():
    """Regression: Google Ads Apps Script writes impressions / clicks as
    floats (e.g. ``"98.0"``). The strict ``int()`` parser raises on the
    dot, which used to make ``_to_int`` return the default 0 for every
    such row — silently zeroing CTR / CPC across the BYOD pipeline."""
    from mureo.byod.clients import _to_int

    assert _to_int("98.0") == 98
    assert _to_int("0.0") == 0
    assert _to_int("1.5") == 1  # Truncates toward zero like int(float()).
    # Pre-existing behaviour preserved.
    assert _to_int("98") == 98
    assert _to_int(98) == 98
    assert _to_int(98.0) == 98
    assert _to_int(None) == 0
    assert _to_int("abc") == 0
    assert _to_int("abc", default=42) == 42


def test_byod_google_ads_client_aggregates_float_metrics(tmp_path, fake_home):
    """End-to-end regression: a metrics_daily.csv whose impressions /
    clicks columns are float-formatted (as the Apps Script bundle
    emits — ``"98.0"`` / ``"4.0"``) must aggregate to non-zero
    impressions and clicks, and the report must surface a meaningful
    CTR / CPC. Previously every value collapsed to 0."""
    import asyncio
    from datetime import date, timedelta

    from mureo.byod.clients import ByodGoogleAdsClient

    data_dir = tmp_path / "ga_byod"
    data_dir.mkdir()
    (data_dir / "campaigns.csv").write_text(
        "campaign_id,name,status,daily_budget_jpy\ncamp_a,Brand Search,,\n",
        encoding="utf-8",
    )
    # BYOD windows anchor to the dataset's own latest row date
    # (_period_to_range(anchor=_max_date(rows))), never wall-clock, so a
    # fixed anchor keeps the row inside LAST_30_DAYS deterministically —
    # no date.today() read that could straddle a midnight boundary.
    anchor = date(2026, 6, 15)
    yesterday_iso = (anchor - timedelta(days=1)).isoformat()
    (data_dir / "metrics_daily.csv").write_text(
        "date,campaign_id,impressions,clicks,cost_jpy,conversions\n"
        f"{yesterday_iso},camp_a,98.0,4.0,8905.30,0.0\n",
        encoding="utf-8",
    )

    client = ByodGoogleAdsClient(data_dir=data_dir, customer_id="byod")
    report = asyncio.run(client.get_performance_report(period="LAST_30_DAYS"))
    assert len(report) == 1
    row = report[0]
    assert row["impressions"] == 98, f"impressions zeroed: {row}"
    assert row["clicks"] == 4, f"clicks zeroed: {row}"
    assert row["ctr"] > 0, f"CTR collapsed to 0: {row}"
    assert row["average_cpc"] > 0, f"avg CPC collapsed to 0: {row}"


def test_byod_client_search_terms_report(google_ads_xlsx, fake_home):
    """search_terms.csv → ByodGoogleAdsClient.get_search_terms_report.

    Regression for B-3: previously this method returned `[]` even when
    the bundle carried `search_terms` data. Now it must return one row
    per search_term in the input tab with computed CTR / CPC.
    """
    import asyncio

    from mureo.byod.bundle import import_bundle
    from mureo.byod.clients import ByodGoogleAdsClient
    from mureo.byod.runtime import byod_data_dir

    import_bundle(google_ads_xlsx)
    client = ByodGoogleAdsClient(
        data_dir=byod_data_dir() / "google_ads",
        customer_id="byod",
    )
    rows = asyncio.run(client.get_search_terms_report())
    assert len(rows) == 2
    terms = sorted(r["search_term"] for r in rows)
    assert terms == ["best ads tool", "mureo byod"]
    # Schema parity: metrics must be nested under `metrics` so
    # downstream consumers (_analysis_search_terms,
    # _analysis_performance) read `t["metrics"]["cost"]` correctly.
    mureo_row = next(r for r in rows if r["search_term"] == "mureo byod")
    assert "metrics" in mureo_row
    assert mureo_row["metrics"]["clicks"] == 12
    assert mureo_row["metrics"]["cost"] > 0
    assert mureo_row["metrics"]["ctr"] > 0
    assert mureo_row["average_cpc"] > 0


def test_byod_client_auction_insights_empty_when_not_exported(
    google_ads_xlsx, fake_home
):
    """auction_insights are not part of the BYOD Sheet bundle (Google
    Ads Scripts cannot reach them). The Byod client must therefore
    return an empty / no-data response — not crash — when the CSV is
    absent from ~/.mureo/byod/google_ads/."""
    import asyncio

    from mureo.byod.bundle import import_bundle
    from mureo.byod.clients import ByodGoogleAdsClient
    from mureo.byod.runtime import byod_data_dir

    import_bundle(google_ads_xlsx)
    client = ByodGoogleAdsClient(
        data_dir=byod_data_dir() / "google_ads",
        customer_id="byod",
    )
    campaigns = asyncio.run(client.list_campaigns())
    brand = next(c for c in campaigns if c.get("name") == "Brand Search")
    cid = brand["id"]

    insights = asyncio.run(client.get_auction_insights(campaign_id=cid))
    assert insights == []

    summary = asyncio.run(client.analyze_auction_insights(campaign_id=cid))
    assert summary["competitors"] == []
    assert "BYOD" in summary.get("note", "")


def test_byod_client_blocks_mutations(google_ads_xlsx, fake_home):
    import asyncio

    from mureo.byod.bundle import import_bundle
    from mureo.byod.clients import ByodGoogleAdsClient
    from mureo.byod.runtime import byod_data_dir

    import_bundle(google_ads_xlsx)
    client = ByodGoogleAdsClient(
        data_dir=byod_data_dir() / "google_ads",
        customer_id="byod",
    )
    # ``create_*`` matches a mutation prefix → __getattr__ returns the
    # async no-op stub. Awaiting it yields the read-only marker dict.
    result = asyncio.run(client.create_campaign(name="x"))
    assert isinstance(result, dict)
    assert result.get("status") == "skipped_in_byod_readonly"


def test_byod_clients_make_no_network_calls(google_ads_xlsx, fake_home, monkeypatch):
    """Patches HTTP libraries and asserts zero outbound calls during a
    representative BYOD client operation."""
    import asyncio
    import urllib.request

    import httpx

    from mureo.byod.bundle import import_bundle
    from mureo.byod.clients import ByodGoogleAdsClient
    from mureo.byod.runtime import byod_data_dir

    import_bundle(google_ads_xlsx)

    seen_calls: list[str] = []

    def _block(*args, **kwargs):  # noqa: ARG001
        seen_calls.append("net")
        raise AssertionError("BYOD client made a network call")

    monkeypatch.setattr(httpx.AsyncClient, "send", _block)
    monkeypatch.setattr(urllib.request, "urlopen", _block)

    client = ByodGoogleAdsClient(
        data_dir=byod_data_dir() / "google_ads",
        customer_id="byod",
    )
    asyncio.run(client.list_campaigns())

    assert seen_calls == []


# ---------------------------------------------------------------------------
# MCP factory routing
# ---------------------------------------------------------------------------


def test_factory_routes_imported_platform_to_byod(google_ads_xlsx, fake_home):
    from mureo.byod.bundle import import_bundle
    from mureo.byod.clients import ByodGoogleAdsClient
    from mureo.client_factory import get_google_ads_client

    import_bundle(google_ads_xlsx)
    client = get_google_ads_client(creds=None, customer_id="byod")
    assert isinstance(client, ByodGoogleAdsClient)


def test_factory_falls_back_to_real_when_not_imported(fake_home, monkeypatch):
    """When BYOD is not active, the factory must NOT return a Byod* client."""
    from mureo import client_factory
    from mureo.byod.clients import ByodGoogleAdsClient

    real_called = {}

    def _fake_real(creds, customer_id, throttler=None):  # noqa: ARG001
        real_called["yes"] = True
        return "REAL_CLIENT_SENTINEL"

    monkeypatch.setattr(
        "mureo.auth.create_google_ads_client", _fake_real, raising=False
    )

    result = client_factory.get_google_ads_client(creds=None, customer_id="byod")
    if result == "REAL_CLIENT_SENTINEL":
        assert real_called.get("yes") is True
    else:
        assert not isinstance(result, ByodGoogleAdsClient)


# ---------------------------------------------------------------------------
# CLI: mureo byod {import,status,remove,clear}
# ---------------------------------------------------------------------------


def test_cli_byod_status_no_data(fake_home):
    from mureo.cli.main import app

    runner = CliRunner()
    res = runner.invoke(app, ["byod", "status"])
    assert res.exit_code == 0, res.output
    assert "byod" in res.output.lower()


def test_cli_byod_status_no_data_states_the_builtin_file_scope(fake_home):
    """With nothing imported and no built-in credentials file, the line must
    not read as "this platform is not connected": a plugin-served or
    per-workspace account is invisible to this command."""
    from mureo.cli._credential_scope import BYOD_STATUS_SCOPE
    from mureo.cli.main import app

    res = CliRunner().invoke(app, ["byod", "status"])
    assert res.exit_code == 0, res.output
    assert "no built-in credentials file" in res.output
    assert "`mureo byod import <bundle.xlsx>` or `mureo auth setup`" in res.output
    assert BYOD_STATUS_SCOPE in res.output


def test_cli_byod_status_unconfigured_platform_states_the_scope_once(
    google_ads_xlsx, fake_home
):
    from mureo.cli._credential_scope import BYOD_STATUS_SCOPE
    from mureo.cli.main import app

    runner = CliRunner()
    assert runner.invoke(app, ["byod", "import", str(google_ads_xlsx)]).exit_code == 0
    res = runner.invoke(app, ["byod", "status"])
    assert res.exit_code == 0, res.output
    assert "not configured (no BYOD data, no built-in credentials file)" in res.output
    assert res.output.count(BYOD_STATUS_SCOPE) == 1


def test_cli_byod_status_scope_line_is_ascii():
    from mureo.cli._credential_scope import BYOD_STATUS_SCOPE

    assert BYOD_STATUS_SCOPE.isascii()


@pytest.mark.parametrize("creds_present", [False, True])
@pytest.mark.parametrize("imported", [False, True])
def test_cli_byod_status_prints_on_a_cp932_console(
    google_ads_xlsx, fake_home, monkeypatch, imported, creds_present
):
    """Every line ``byod status`` can print must encode on a cp932
    console; a typographic dash there raises UnicodeEncodeError."""
    from mureo.cli.main import app

    monkeypatch.setattr(
        "mureo.cli.byod_cmd._credentials_present", lambda: creds_present
    )
    if imported:
        assert (
            CliRunner().invoke(app, ["byod", "import", str(google_ads_xlsx)]).exit_code
            == 0
        )
    res = CliRunner(charset="cp932").invoke(app, ["byod", "status"])
    assert res.exit_code == 0, repr(res.exception)
    assert res.output.isascii()


def test_cli_byod_import_xlsx_and_status(google_ads_xlsx, fake_home):
    from mureo.cli.main import app

    runner = CliRunner()
    res = runner.invoke(app, ["byod", "import", str(google_ads_xlsx)])
    assert res.exit_code == 0, res.output
    assert "google_ads" in res.output

    res = runner.invoke(app, ["byod", "status"])
    assert res.exit_code == 0
    assert "BYOD" in res.output


def test_cli_byod_import_rejects_csv(tmp_path, fake_home):
    """CSV single-platform import was removed in B-2 — the CLI must
    refuse non-XLSX inputs with a clear message."""
    from mureo.cli.main import app

    csv_file = tmp_path / "fake.csv"
    csv_file.write_text("Campaign,Day,Impressions\n", encoding="utf-8")

    runner = CliRunner()
    res = runner.invoke(app, ["byod", "import", str(csv_file)])
    assert res.exit_code != 0
    assert "XLSX" in res.output or "xlsx" in res.output


def test_cli_byod_clear_yes(google_ads_xlsx, fake_home):
    from mureo.byod.bundle import import_bundle
    from mureo.byod.runtime import byod_data_dir
    from mureo.cli.main import app

    import_bundle(google_ads_xlsx)
    assert byod_data_dir().exists()

    runner = CliRunner()
    res = runner.invoke(app, ["byod", "clear", "--yes"])
    assert res.exit_code == 0
    assert not byod_data_dir().exists()


def test_cli_byod_remove_one_platform(google_ads_xlsx, fake_home):
    from mureo.byod.bundle import import_bundle
    from mureo.byod.runtime import byod_data_dir
    from mureo.cli.main import app

    import_bundle(google_ads_xlsx)
    assert (byod_data_dir() / "google_ads").exists()

    runner = CliRunner()
    res = runner.invoke(app, ["byod", "remove", "--google-ads"])
    assert res.exit_code == 0
    assert not (byod_data_dir() / "google_ads").exists()


def test_cli_byod_remove_requires_exactly_one_flag(fake_home):
    from mureo.cli.main import app

    runner = CliRunner()
    res = runner.invoke(app, ["byod", "remove"])
    assert res.exit_code != 0
    res = runner.invoke(app, ["byod", "remove", "--google-ads", "--meta-ads"])
    assert res.exit_code != 0


# ---------------------------------------------------------------------------
# Network isolation: the bundle import path itself does not phone home.
# ---------------------------------------------------------------------------


def test_bundle_import_makes_no_network_calls(google_ads_xlsx, fake_home, monkeypatch):
    import urllib.request

    import httpx

    seen: list[str] = []

    def _block(*args, **kwargs):  # noqa: ARG001
        seen.append("net")
        raise AssertionError("bundle import made a network call")

    monkeypatch.setattr(httpx.AsyncClient, "send", _block)
    monkeypatch.setattr(urllib.request, "urlopen", _block)

    from mureo.byod.bundle import import_bundle

    import_bundle(google_ads_xlsx)
    assert seen == []


# ---------------------------------------------------------------------------
# Phase 3 — ByodMetaAdsClient readers for new CSVs
# ---------------------------------------------------------------------------


def test_byod_meta_get_performance_report_exposes_result_indicator(tmp_path, fake_home):
    """ByodMetaAdsClient.get_performance_report must surface the Meta
    ``result_indicator`` value in its output dict so downstream skills
    (``/daily-check``) can detect CV-definition mismatches across
    campaigns — e.g. one campaign optimized for ``actions:link_click``
    looks like a high-CV-rate winner against a true lead-optimized
    sibling at ``actions:offsite_conversion.fb_pixel_lead``, which
    matters for budget-rebalance and goal-evaluation decisions.

    Previously the indicator was written to ``metrics_daily.csv`` but
    dropped on the way out of ``get_performance_report``, so the agent
    saw "Campaign A: 42 results, Campaign B: 3 results" with no signal
    that the units were incomparable.
    """
    import asyncio
    from datetime import date, timedelta

    from mureo.byod.clients import ByodMetaAdsClient

    data_dir = tmp_path / "meta_byod"
    data_dir.mkdir()
    (data_dir / "campaigns.csv").write_text(
        "campaign_id,name,status,objective,daily_budget_jpy\n"
        "camp_link,LinkClick CP,,,\n"
        "camp_lead,Lead CP,,,\n"
        "camp_none,No-Indicator CP,,,\n",
        encoding="utf-8",
    )
    # Fixed anchor: BYOD windows anchor to the data's latest row date,
    # not wall-clock, so this stays deterministic across a midnight boundary.
    anchor = date(2026, 6, 15)
    yesterday = (anchor - timedelta(days=1)).isoformat()
    (data_dir / "metrics_daily.csv").write_text(
        "date,campaign_id,impressions,clicks,cost_jpy,conversions,reach,frequency,"
        "result_indicator\n"
        f"{yesterday},camp_link,3500,42,2592,42,3000,1.17,actions:link_click\n"
        f"{yesterday},camp_lead,1900,3,2641,3,1700,1.12,"
        "actions:offsite_conversion.fb_pixel_lead\n"
        f"{yesterday},camp_none,11200,78,33848,0,9500,1.18,\n",
        encoding="utf-8",
    )

    client = ByodMetaAdsClient(data_dir=data_dir)
    rep = asyncio.run(client.get_performance_report(period="LAST_30_DAYS"))

    by_id = {r["campaign_id"]: r for r in rep}
    assert by_id["camp_link"]["result_indicator"] == "actions:link_click", by_id[
        "camp_link"
    ]
    assert (
        by_id["camp_lead"]["result_indicator"]
        == "actions:offsite_conversion.fb_pixel_lead"
    ), by_id["camp_lead"]
    # Campaign with empty indicator on every row → empty string in output
    # (not missing key — agents rely on the field always being present).
    assert by_id["camp_none"]["result_indicator"] == "", by_id["camp_none"]


def test_byod_meta_client_breakdown_report(tmp_path, fake_home):
    """ByodMetaAdsClient exposes the imported demographics CSV through
    get_breakdown_report, mirroring the Live API method shape.
    """
    import asyncio
    from datetime import date, timedelta

    from openpyxl import Workbook

    from mureo.byod.bundle import import_bundle
    from mureo.byod.clients import ByodMetaAdsClient
    from mureo.byod.runtime import byod_data_dir

    # BYOD period filters anchor to the data's own latest row date, not
    # wall-clock, so a fixed anchor keeps d1/d2 inside the window
    # deterministically (no midnight-straddling date.today() read).
    anchor = date(2026, 6, 15)
    d1 = (anchor - timedelta(days=1)).strftime("%Y-%m-%d")
    d2 = (anchor - timedelta(days=2)).strftime("%Y-%m-%d")

    wb = Workbook()
    default = wb.active
    wb.remove(default)
    sheet = wb.create_sheet("Sheet1")
    sheet.append(
        [
            "Day",
            "Campaign name",
            "Ad set name",
            "Ad name",
            "Age",
            "Impressions",
            "Reach",
            "Clicks (all)",
            "Amount spent (JPY)",
            "Results",
        ]
    )
    sheet.append([d1, "Brand", "Tokyo", "Video A", "All", 1000, 400, 50, "1500", 5])
    sheet.append([d2, "Brand", "Tokyo", "Video A", "All", 800, 320, 40, "1200", 3])
    sheet.append([d1, "Brand", "All", "All", "18-24", 600, 200, 30, "900", 2])
    src = tmp_path / "test.xlsx"
    wb.save(src)
    import_bundle(src)

    client = ByodMetaAdsClient(byod_data_dir() / "meta_ads")

    demo = asyncio.run(client.get_breakdown_report())
    assert any(r.get("dimension") == "age" and r.get("value") == "18-24" for r in demo)


# ---------------------------------------------------------------------------
# Stale platform-manifest entries (post-Phase-1 BYOD migration)
# ---------------------------------------------------------------------------


def test_remove_platform_accepts_legacy_manifest_entry(fake_home):
    """A manifest left behind by a pre-Phase-1 mureo build can list
    `google_analytics` / `search_console` even though those keys are
    no longer in SUPPORTED_PLATFORMS. ``remove_platform`` must clean
    them up so the user can drop the stale data with the CLI."""
    from mureo.byod.installer import remove_platform
    from mureo.byod.runtime import byod_data_dir, write_manifest

    legacy_dir = byod_data_dir() / "google_analytics"
    legacy_dir.mkdir(parents=True, exist_ok=True)
    (legacy_dir / "metrics_daily.csv").write_text("date\n2026-04-01\n")

    write_manifest(
        {
            "schema_version": 1,
            "imported_on": "2026-04-01T00:00:00+00:00",
            "platforms": {"google_analytics": {"rows": 1, "files": []}},
        }
    )

    assert remove_platform("google_analytics") is True
    assert not legacy_dir.exists()


def test_remove_platform_refuses_path_traversal_in_legacy_key(fake_home):
    """Defense in depth: a hand-edited / corrupt manifest with a
    platform key that escapes ~/.mureo/byod/ must be rejected, not
    silently passed to shutil.rmtree."""
    from mureo.byod.installer import BYODImportError, remove_platform
    from mureo.byod.runtime import write_manifest

    write_manifest(
        {
            "schema_version": 1,
            "imported_on": "2026-04-01T00:00:00+00:00",
            "platforms": {"../escape": {"rows": 1, "files": []}},
        }
    )

    with pytest.raises(BYODImportError, match="out-of-tree"):
        remove_platform("../escape")


def test_byod_status_warns_about_stale_manifest_entries(fake_home):
    """`mureo byod status` must surface unsupported-platform entries
    left over from a previous mureo version with a one-line cleanup
    hint. Without this warning users have no way to discover that
    ~/.mureo/byod/google_analytics/ still occupies disk space."""
    from mureo.byod.runtime import byod_data_dir, write_manifest
    from mureo.cli.main import app

    write_manifest(
        {
            "schema_version": 1,
            "imported_on": "2026-04-01T00:00:00+00:00",
            "platforms": {
                "search_console": {"rows": 5, "files": []},
            },
        }
    )
    (byod_data_dir() / "search_console").mkdir(parents=True, exist_ok=True)

    runner = CliRunner()
    res = runner.invoke(app, ["byod", "status"])
    assert res.exit_code == 0, res.output
    assert "Stale BYOD entries" in res.output
    assert "search_console" in res.output


# ---------------------------------------------------------------------------
# #468 item 5 — BYOD-served reads must be distinguishable from live reads
# ---------------------------------------------------------------------------


def _seed_meta_byod(fake_home, imported_at: str = "2026-07-01T09:00:00+09:00"):
    """Register a Meta BYOD import with one ad and return the data dir."""
    import csv
    import json

    from mureo.byod.runtime import byod_data_dir

    data_dir = byod_data_dir() / "meta_ads"
    data_dir.mkdir(parents=True)
    with (data_dir / "ads.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["ad_id", "ad_set_id", "name", "status"])
        w.writeheader()
        w.writerow(
            {"ad_id": "a1", "ad_set_id": "s1", "name": "Creative A", "status": "ACTIVE"}
        )
    with (data_dir / "campaigns.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(
            f,
            fieldnames=[
                "campaign_id",
                "name",
                "status",
                "objective",
                "daily_budget_jpy",
            ],
        )
        w.writeheader()
        w.writerow(
            {
                "campaign_id": "c1",
                "name": "Prospecting",
                "status": "ACTIVE",
                "objective": "OUTCOME_LEADS",
                "daily_budget_jpy": "5000",
            }
        )
    (byod_data_dir() / "manifest.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "platforms": {
                    "meta_ads": {"files": ["ads.csv"], "imported_at": imported_at}
                },
            }
        ),
        encoding="utf-8",
    )
    return data_dir


async def test_byod_ads_list_carries_freshness_marker(fake_home):
    """A CSV-backed read is a snapshot from import time, not the live account.

    Without a marker the agent cannot tell a months-old import from a live
    fetch, so it reasons about delivery status that may have changed since
    (#468 item 5).
    """
    import json

    from mureo.mcp import tools_meta_ads

    _seed_meta_byod(fake_home, imported_at="2026-07-01T09:00:00+09:00")

    result = await tools_meta_ads.handle_tool("meta_ads_ads_list", {})
    payload = json.loads(result[0].text)

    assert payload["source"] == "byod_import"
    assert payload["as_of"] == "2026-07-01T09:00:00+09:00"
    # Row data itself is untouched by the annotation.
    assert payload["data"][0]["id"] == "a1"
    assert payload["data"][0]["status"] == "ACTIVE"


async def test_byod_campaigns_list_carries_freshness_marker(fake_home):
    import json

    from mureo.mcp import tools_meta_ads

    _seed_meta_byod(fake_home)

    result = await tools_meta_ads.handle_tool("meta_ads_campaigns_list", {})
    payload = json.loads(result[0].text)

    assert payload["source"] == "byod_import"
    assert payload["data"][0]["id"] == "c1"


async def test_byod_marker_omits_as_of_when_manifest_lacks_it(fake_home):
    """A manifest without ``imported_at`` must not invent a timestamp — the
    source marker alone still tells the agent this is not live data."""
    import json

    from mureo.byod.runtime import byod_data_dir

    _seed_meta_byod(fake_home)
    (byod_data_dir() / "manifest.json").write_text(
        json.dumps(
            {"schema_version": 1, "platforms": {"meta_ads": {"files": ["ads.csv"]}}}
        ),
        encoding="utf-8",
    )

    from mureo.mcp import tools_meta_ads

    result = await tools_meta_ads.handle_tool("meta_ads_ads_list", {})
    payload = json.loads(result[0].text)

    assert payload["source"] == "byod_import"
    assert "as_of" not in payload


async def test_live_meta_ads_list_is_not_annotated(fake_home):
    """Live responses stay exactly as they were — absence of a marker means
    live, so no existing consumer or test shape changes."""
    import json
    from unittest.mock import AsyncMock, MagicMock, patch

    from mureo.mcp import tools_meta_ads

    client = MagicMock()
    client.list_ads = AsyncMock(return_value=[{"id": "a1", "status": "ACTIVE"}])
    creds = MagicMock(account_id="act_123")

    with (
        patch("mureo.client_factory.byod_has", return_value=False),
        patch("mureo.mcp._meta_ads_client.byod_has", return_value=False),
        patch("mureo.auth.load_meta_ads_credentials", return_value=creds),
        patch(
            "mureo.core.account_scope.runtime_meta_account_ids",
            return_value=frozenset({"act_123"}),
        ),
        patch(
            "mureo.auth.refresh_meta_token_if_needed",
            new=AsyncMock(return_value=creds),
        ),
        patch("mureo.mcp._meta_ads_client.register_client_for_cleanup"),
        patch("mureo.auth.create_meta_ads_client", return_value=client),
    ):
        result = await tools_meta_ads.handle_tool(
            "meta_ads_ads_list", {"account_id": "act_123"}
        )

    payload = json.loads(result[0].text)
    assert isinstance(payload, list)
    assert payload[0]["id"] == "a1"
