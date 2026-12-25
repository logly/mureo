"""i18n key-presence guard for the Desktop Connectors instruction note.

A remote MCP (hosted_http, e.g. meta-ads-official) cannot be wired into
Claude Desktop via the config file: Desktop rejects the native http
shape and the mcp-remote bridge fails on Meta's no-DCR OAuth server. The
dashboard surfaces a one-time instruction (key
``dashboard.provider_desktop_connectors_note``) telling the user to add
it via Settings → Connectors. There is NO JS test harness in the repo,
so the EN/JA parity of the key is asserted here against the bundled
``mureo/_data/web/i18n.json`` content directly. ``@pytest.mark.unit``.
"""

from __future__ import annotations

import json
import re
from importlib import resources
from typing import Any

import pytest

_NEW_KEY = "dashboard.provider_desktop_connectors_note"
# Existing key — present today; used as a structural sanity anchor so a
# failure clearly isolates the NEW key rather than a path/shape problem.
_EXISTING_KEY = "dashboard.provider_hosted_oauth_note"


def _load_i18n() -> dict[str, Any]:
    ref = resources.files("mureo") / "_data" / "web" / "i18n.json"
    with resources.as_file(ref) as path:
        return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.unit
class TestI18nNodeNoteKeyParity:
    def test_i18n_json_has_en_and_ja_blocks(self) -> None:
        """Structural anchor: the bundled i18n has both locale blocks and
        the pre-existing hosted-oauth note (isolates the new-key failure)."""
        data = _load_i18n()
        assert "en" in data and isinstance(data["en"], dict)
        assert "ja" in data and isinstance(data["ja"], dict)
        assert _EXISTING_KEY in data["en"]
        assert _EXISTING_KEY in data["ja"]

    def test_node_note_present_in_english(self) -> None:
        """RED: ``dashboard.provider_desktop_node_note`` not yet in EN."""
        data = _load_i18n()
        en = data["en"]
        assert _NEW_KEY in en, f"{_NEW_KEY} missing from i18n.json 'en'"
        value = en[_NEW_KEY]
        assert isinstance(value, str)
        assert value.strip() != ""
        assert value != _NEW_KEY  # not an untranslated placeholder

    def test_node_note_present_in_japanese(self) -> None:
        """RED: ``dashboard.provider_desktop_node_note`` not yet in JA."""
        data = _load_i18n()
        ja = data["ja"]
        assert _NEW_KEY in ja, f"{_NEW_KEY} missing from i18n.json 'ja'"
        value = ja[_NEW_KEY]
        assert isinstance(value, str)
        assert value.strip() != ""
        assert value != _NEW_KEY

    def test_node_note_en_and_ja_are_distinct_translations(self) -> None:
        """The JA value must not be a copy of the EN value (real
        localization, mirrors the existing oauth-note convention)."""
        data = _load_i18n()
        assert data["en"][_NEW_KEY] != data["ja"][_NEW_KEY]


@pytest.mark.unit
class TestConfirmHostFixKeysParity:
    """EN/JA parity for the keys added by the host-confirm desync fix
    (no JS test harness — assert against bundled i18n.json directly)."""

    _KEYS = (
        "connector.finalize_unverifiable",
        "connector.finalize_affirm",
        "connector.finalize_affirming",
        "connector.finalize_manual",
        "wizard.host.sync_failed",
    )

    def test_keys_present_and_nonempty_in_both_locales(self) -> None:
        data = _load_i18n()
        for locale in ("en", "ja"):
            block = data[locale]
            for key in self._KEYS:
                assert key in block, f"{key} missing from i18n.json '{locale}'"
                assert (
                    isinstance(block[key], str) and block[key].strip()
                ), f"{key} empty in '{locale}'"

    def test_manual_message_no_longer_dead_ends(self) -> None:
        """The reworded manual copy must point at the affirm action,
        not just say 'can't auto-detect'."""
        data = _load_i18n()
        assert "verified" in data["en"]["connector.finalize_manual"].lower()
        assert "確認" in data["ja"]["connector.finalize_manual"]


@pytest.mark.unit
class TestPluginOAuthCallbackKeysParity:
    """EN/JA parity for the #216/#217 plugin-OAuth card keys: the operator
    callback-URL label + hint, the read-only target status, and the two
    specific bind/validation error strings (no JS harness — asserted
    against bundled i18n.json directly)."""

    _KEYS = (
        "dashboard.plugin_oauth_callback_label",
        "dashboard.plugin_oauth_callback_hint",
        "dashboard.plugin_oauth_target_unset",
        "dashboard.plugin_oauth_callback_invalid",
        "dashboard.plugin_oauth_port_unavailable",
    )

    def test_keys_present_and_nonempty_in_both_locales(self) -> None:
        data = _load_i18n()
        for locale in ("en", "ja"):
            block = data[locale]
            for key in self._KEYS:
                assert key in block, f"{key} missing from i18n.json '{locale}'"
                assert (
                    isinstance(block[key], str) and block[key].strip()
                ), f"{key} empty in '{locale}'"

    def test_keys_are_distinct_translations(self) -> None:
        data = _load_i18n()
        for key in self._KEYS:
            assert data["en"][key] != data["ja"][key], f"{key} not localized"


@pytest.mark.unit
class TestTikTokHostedNoteKeysParity:
    """EN/JA parity for the TikTok hosted-provider dashboard setup notes
    (Claude Code / Desktop; on Codex the row is the Connect control, whose
    keys are below). TikTok is a ``hosted_http`` provider like Meta but
    supports OAuth dynamic client registration, so it carries its own note
    set distinct from Meta's (asserted against the bundled i18n.json
    directly)."""

    _KEYS = (
        "dashboard.provider_tiktok_oauth_note",
        "dashboard.provider_tiktok_desktop_note",
    )

    def test_keys_present_and_nonempty_in_both_locales(self) -> None:
        data = _load_i18n()
        for locale in ("en", "ja"):
            block = data[locale]
            for key in self._KEYS:
                assert key in block, f"{key} missing from i18n.json '{locale}'"
                assert (
                    isinstance(block[key], str) and block[key].strip()
                ), f"{key} empty in '{locale}'"

    def test_keys_are_distinct_translations(self) -> None:
        data = _load_i18n()
        for key in self._KEYS:
            assert data["en"][key] != data["ja"][key], f"{key} not localized"


@pytest.mark.unit
class TestTikTokWizardKeysParity:
    """EN/JA presence for the TikTok wizard keys: the platforms checkbox
    label, the providers_install slot banner, and the completed-screen
    pending reminder. The label + banner are proper nouns ("TikTok Ads",
    identical in both locales like the other platform labels), so only the
    prose reminder is asserted to be a distinct translation."""

    _PRESENCE_KEYS = (
        "wizard.platforms.tiktok_ads",
        "wizard.provider_banner.tiktok_ads",
        "wizard.completed.pending_tiktok",
        "wizard.completed.pending_tiktok_codex",
    )

    def test_keys_present_and_nonempty_in_both_locales(self) -> None:
        data = _load_i18n()
        for locale in ("en", "ja"):
            block = data[locale]
            for key in self._PRESENCE_KEYS:
                assert key in block, f"{key} missing from i18n.json '{locale}'"
                assert (
                    isinstance(block[key], str) and block[key].strip()
                ), f"{key} empty in '{locale}'"

    def test_prose_reminder_is_distinct_translation(self) -> None:
        data = _load_i18n()
        for key in (
            "wizard.completed.pending_tiktok",
            "wizard.completed.pending_tiktok_codex",
        ):
            assert data["en"][key] != data["ja"][key], f"{key} not localized"

    def test_codex_reminder_points_at_the_connect_button(self) -> None:
        """On Codex the Setup tab's Connect button registers TikTok and opens
        the sign-in, so the reminder names that button in its own wording
        and gives no terminal command."""
        data = _load_i18n()
        for locale in ("en", "ja"):
            text = data[locale]["wizard.completed.pending_tiktok_codex"]
            button = data[locale]["connector.tiktok_codex_button"]
            assert button in text, locale
            assert "codex mcp" not in text, locale
            assert "/mcp" not in text, locale


@pytest.mark.unit
class TestTikTokCodexConnectKeysParity:
    """EN/JA presence and distinct translations for the Connect control of
    TikTok on Codex (``mureo/_data/web/hosted_connect.js``), and the retired
    terminal-command note staying gone."""

    _KEYS = (
        "connector.tiktok_codex_idle",
        "connector.tiktok_codex_button",
        "connector.tiktok_codex_started",
        "connector.tiktok_codex_again",
        "connector.tiktok_codex_connected",
        "connector.tiktok_codex_manual",
        "connector.tiktok_codex_conflict",
        "connector.tiktok_codex_disabled",
        "connector.tiktok_codex_timeout",
    )

    def test_keys_present_and_distinct_in_both_locales(self) -> None:
        data = _load_i18n()
        for key in self._KEYS:
            for locale in ("en", "ja"):
                value = data[locale].get(key)
                assert isinstance(value, str) and value.strip(), (locale, key)
            assert data["en"][key] != data["ja"][key], f"{key} not localized"

    def test_the_fallback_steps_name_the_server_and_its_transport(self) -> None:
        data = _load_i18n()
        for locale in ("en", "ja"):
            text = data[locale]["connector.tiktok_codex_manual"]
            assert "tiktok-ads" in text, locale
            assert "Streamable HTTP" in text, locale

    def test_the_terminal_command_note_is_gone(self) -> None:
        data = _load_i18n()
        for locale in ("en", "ja"):
            assert "dashboard.provider_tiktok_codex_note" not in data[locale]


@pytest.mark.unit
class TestAdvancedAdvisorKeysParity:
    """EN/JA parity for the Advanced → External advisor MCP card keys: the
    nav label + section/card titles, the form field labels + transport
    options, the security note, and the toast/confirm/error strings (no JS
    harness — asserted against bundled i18n.json directly)."""

    # Distinct EN/JA strings — ``dashboard.advisors_url_label`` ("URL") is
    # intentionally NOT here: "URL" is a universal term with the same form
    # in both locales, so the distinctness assertion would falsely fail.
    _KEYS = (
        "dashboard.nav_advanced",
        "dashboard.advanced_title",
        "dashboard.advisors_title",
        "dashboard.advisors_desc",
        "dashboard.advisors_security_note",
        "dashboard.advisors_add_summary",
        "dashboard.advisors_name_label",
        "dashboard.advisors_tool_label",
        "dashboard.advisors_transport_label",
        "dashboard.advisors_transport_stdio",
        "dashboard.advisors_transport_sse",
        "dashboard.advisors_transport_http",
        "dashboard.advisors_command_label",
        "dashboard.advisors_args_label",
        "dashboard.advisors_env_label",
        "dashboard.advisors_headers_label",
        "dashboard.advisors_add_button",
        "dashboard.advisors_empty",
        "dashboard.advisors_remove",
        "dashboard.advisors_confirm_remove",
        "dashboard.advisors_added",
        "dashboard.advisors_removed",
        "dashboard.advisors_add_failed",
        "dashboard.advisors_remove_failed",
        "dashboard.advisors_name_required",
        "dashboard.advisors_err_duplicate_name",
        "dashboard.advisors_err_invalid",
    )

    def test_keys_present_and_nonempty_in_both_locales(self) -> None:
        data = _load_i18n()
        for locale in ("en", "ja"):
            block = data[locale]
            for key in self._KEYS:
                assert key in block, f"{key} missing from i18n.json '{locale}'"
                assert (
                    isinstance(block[key], str) and block[key].strip()
                ), f"{key} empty in '{locale}'"

    def test_url_label_present_in_both_locales(self) -> None:
        """The URL label is exempt from the distinctness check (universal
        term) but must still exist + be non-empty in both locales."""
        data = _load_i18n()
        for locale in ("en", "ja"):
            value = data[locale].get("dashboard.advisors_url_label")
            assert isinstance(value, str) and value.strip()

    def test_keys_are_distinct_translations(self) -> None:
        data = _load_i18n()
        for key in self._KEYS:
            assert data["en"][key] != data["ja"][key], f"{key} not localized"


@pytest.mark.unit
class TestBasicSetupInstallKeysParity:
    """EN/JA parity for the basic-setup per-row (re)install button keys:
    the not-installed "Install" and installed "Reinstall" labels plus the
    install-failure toast (no JS harness — asserted against the bundled
    i18n.json directly)."""

    _KEYS = (
        "dashboard.basic_install",
        "dashboard.basic_reinstall",
        "dashboard.install_failed",
    )

    def test_keys_present_and_nonempty_in_both_locales(self) -> None:
        data = _load_i18n()
        for locale in ("en", "ja"):
            block = data[locale]
            for key in self._KEYS:
                assert key in block, f"{key} missing from i18n.json '{locale}'"
                assert (
                    isinstance(block[key], str) and block[key].strip()
                ), f"{key} empty in '{locale}'"

    def test_keys_are_distinct_translations(self) -> None:
        data = _load_i18n()
        for key in self._KEYS:
            assert data["en"][key] != data["ja"][key], f"{key} not localized"


@pytest.mark.unit
class TestAboutRestartKeysParity:
    """EN/JA parity for the About-tab "Restart configure" control keys: the
    button label, its description, the in-progress status, and the failure
    toast (no JS harness — asserted against the bundled i18n.json directly)."""

    _KEYS = (
        "dashboard.about_restart_button",
        "dashboard.about_restart_desc",
        "dashboard.about_restarting",
        "dashboard.about_restart_failed",
    )

    def test_keys_present_and_nonempty_in_both_locales(self) -> None:
        data = _load_i18n()
        for locale in ("en", "ja"):
            block = data[locale]
            for key in self._KEYS:
                assert key in block, f"{key} missing from i18n.json '{locale}'"
                assert (
                    isinstance(block[key], str) and block[key].strip()
                ), f"{key} empty in '{locale}'"

    def test_keys_are_distinct_translations(self) -> None:
        data = _load_i18n()
        for key in self._KEYS:
            assert data["en"][key] != data["ja"][key], f"{key} not localized"


@pytest.mark.unit
class TestCreativeStudioDashboardKeysParity:
    """EN/JA parity for the Setup → Creative Studio image-provider key
    section: the section title + description, the per-provider hint prose,
    the Save button, and the key-input placeholder (no JS harness — asserted
    against the bundled i18n.json directly).

    The three provider *labels* ("OpenAI (gpt-image)", "Google Gemini",
    "fal.ai") are proper nouns identical in both locales — the same exemption
    the Reports suite makes for the KPI acronyms and the advisor URL label —
    so they are presence-only, not distinctness-checked.
    """

    _KEYS = (
        "dashboard.creative_studio_title",
        "dashboard.creative_studio_desc",
        "dashboard.creative_studio_openai_hint",
        "dashboard.creative_studio_gemini_hint",
        "dashboard.creative_studio_fal_hint",
        "dashboard.creative_studio_save",
        "dashboard.creative_studio_key_placeholder",
    )

    # Proper-noun provider labels — present + non-empty in both locales, but
    # exempt from the distinctness check.
    _UNIVERSAL_KEYS = (
        "dashboard.creative_studio_openai_label",
        "dashboard.creative_studio_gemini_label",
        "dashboard.creative_studio_fal_label",
    )

    def test_keys_present_and_nonempty_in_both_locales(self) -> None:
        data = _load_i18n()
        for locale in ("en", "ja"):
            block = data[locale]
            for key in self._KEYS + self._UNIVERSAL_KEYS:
                assert key in block, f"{key} missing from i18n.json '{locale}'"
                assert (
                    isinstance(block[key], str) and block[key].strip()
                ), f"{key} empty in '{locale}'"

    def test_keys_are_distinct_translations(self) -> None:
        data = _load_i18n()
        for key in self._KEYS:
            assert data["en"][key] != data["ja"][key], f"{key} not localized"


@pytest.mark.unit
class TestReportsDashboardKeysParity:
    """EN/JA parity for the read-only Reports dashboard keys: the nav label,
    section title, freshness, KPI labels, the no-metrics/empty states, the
    recent-actions title, and the relative-age strings (no JS harness —
    asserted against the bundled i18n.json directly)."""

    # Distinct EN/JA strings. ``dashboard.reports_kpi_cpa`` ("CPA") and
    # ``dashboard.reports_kpi_ctr`` ("CTR") are intentionally NOT here:
    # they are universal acronyms with the same form in both locales (the
    # same exemption the Advanced-advisor suite makes for "URL"), so the
    # distinctness assertion would falsely fail.
    _KEYS = (
        "dashboard.nav_reports",
        "dashboard.reports_title",
        "dashboard.reports_period_yesterday",
        "dashboard.reports_period_last_7_days",
        "dashboard.reports_period_last_30_days",
        "dashboard.reports_synced",
        "dashboard.reports_kpi_spend",
        "dashboard.reports_kpi_conversions",
        "dashboard.reports_kpi_clicks",
        "dashboard.reports_kpi_impressions",
        "dashboard.reports_flag_cpa_over_target",
        "dashboard.reports_flag_cpa_under_target",
        "dashboard.reports_flag_cv_below_target",
        "dashboard.reports_flag_cv_above_target",
        "dashboard.reports_flag_operation_mode_mismatch",
        "dashboard.reports_flag_low_cvr",
        "dashboard.reports_flag_low_cvr_lp",
        "dashboard.reports_flag_tracking_suspect",
        "dashboard.reports_flag_zero_conversions",
        "dashboard.reports_flag_budget_overspend",
        "dashboard.reports_flag_spend_spike",
        "dashboard.reports_flag_sc_no_property",
        "dashboard.reports_no_metrics",
        "dashboard.reports_campaign_count",
        "dashboard.reports_back",
        "dashboard.reports_generated",
        "dashboard.reports_actions_title",
        "dashboard.reports_observation_due",
        "dashboard.reports_empty",
        "dashboard.reports_empty_hint",
        "dashboard.reports_age_just_now",
        "dashboard.reports_age_minutes",
        "dashboard.reports_age_hours",
        "dashboard.reports_age_days",
    )

    # Universal acronym KPI labels — present + non-empty in both locales,
    # but exempt from the distinctness check.
    _UNIVERSAL_KEYS = (
        "dashboard.reports_kpi_cpa",
        "dashboard.reports_kpi_ctr",
    )

    def test_keys_present_and_nonempty_in_both_locales(self) -> None:
        data = _load_i18n()
        for locale in ("en", "ja"):
            block = data[locale]
            for key in self._KEYS + self._UNIVERSAL_KEYS:
                assert key in block, f"{key} missing from i18n.json '{locale}'"
                assert (
                    isinstance(block[key], str) and block[key].strip()
                ), f"{key} empty in '{locale}'"

    def test_keys_are_distinct_translations(self) -> None:
        data = _load_i18n()
        for key in self._KEYS:
            assert data["en"][key] != data["ja"][key], f"{key} not localized"


@pytest.mark.unit
class TestBasicInstallToastKeys:
    """#400 — the dashboard (re)install buttons must toast every outcome.

    The success / noop toasts added to ``buildBasicInstallButton`` reference
    three new keys; EN/JA parity is asserted here (no JS test harness).
    """

    _KEYS = (
        "dashboard.install_done",
        "dashboard.install_already",
        "dashboard.install_unsupported_desktop",
    )

    def test_keys_present_and_nonempty_in_both_locales(self) -> None:
        data = _load_i18n()
        for locale in ("en", "ja"):
            block = data[locale]
            for key in self._KEYS:
                assert key in block, f"{key} missing from i18n.json '{locale}'"
                assert (
                    isinstance(block[key], str) and block[key].strip()
                ), f"{key} empty in '{locale}'"

    def test_keys_are_distinct_translations(self) -> None:
        data = _load_i18n()
        for key in self._KEYS:
            assert data["en"][key] != data["ja"][key], f"{key} not localized"


@pytest.mark.unit
class TestCreativeGalleryKeys:
    """#409 — the Creative Studio gallery tab's localized strings."""

    _KEYS = (
        "dashboard.nav_creative",
        "dashboard.creative_gallery_title",
        "dashboard.creative_gallery_empty",
        "dashboard.creative_gallery_hint",
    )

    def test_keys_present_and_nonempty_in_both_locales(self) -> None:
        data = _load_i18n()
        for locale in ("en", "ja"):
            block = data[locale]
            for key in self._KEYS:
                assert key in block, f"{key} missing from i18n.json '{locale}'"
                assert (
                    isinstance(block[key], str) and block[key].strip()
                ), f"{key} empty in '{locale}'"

    def test_keys_are_distinct_translations(self) -> None:
        data = _load_i18n()
        for key in self._KEYS:
            if key == "dashboard.nav_creative":
                # "Creative Studio" is a product name — identical is fine.
                continue
            assert data["en"][key] != data["ja"][key], f"{key} not localized"


@pytest.mark.unit
class TestMetaSystemUserTokenKeys:
    """#458 — the manual Meta system-user token card + localhost-OAuth hint.

    Every ``data-i18n`` key the card renders must exist and be a distinct
    translation in both locales, or the configure UI shows a bare key.
    """

    _KEYS = (
        "wizard.auth.meta_token_card_title",
        "wizard.auth.meta_token_card_intro",
        "wizard.auth.meta_token_label",
        "wizard.auth.meta_token_validate_button",
        "wizard.auth.meta_token_save_button",
        "wizard.auth.meta_token_account_label",
        "wizard.auth.meta_token_scopes_granted",
        "wizard.auth.meta_token_scopes_missing",
        "wizard.auth.meta_token_saved",
        "wizard.auth.meta_token_guide_1",
        "wizard.auth.meta_token_guide_2",
        "wizard.auth.meta_token_guide_3",
        "wizard.auth.meta_token_guide_4",
        "wizard.auth.meta_oauth_localhost_hint",
    )

    def test_keys_present_and_nonempty_in_both_locales(self) -> None:
        data = _load_i18n()
        for locale in ("en", "ja"):
            block = data[locale]
            for key in self._KEYS:
                assert key in block, f"{key} missing from i18n.json '{locale}'"
                assert (
                    isinstance(block[key], str) and block[key].strip()
                ), f"{key} empty in '{locale}'"

    def test_keys_are_distinct_translations(self) -> None:
        data = _load_i18n()
        for key in self._KEYS:
            assert data["en"][key] != data["ja"][key], f"{key} not localized"


@pytest.mark.unit
class TestMetaConnectionMethodChooserKeys:
    """The Meta auth step's either/or connection-method chooser.

    Purely ADDITIVE to the #458 key set above — the token card's own keys
    keep their names because a downstream extension binds to the
    ``wizard.auth.meta_token_account`` prefix.
    """

    _KEYS = (
        "wizard.auth.meta_method_chooser_title",
        "wizard.auth.meta_method_chooser_subtitle",
        "wizard.auth.meta_method_recommended_badge",
        "wizard.auth.meta_method_token_title",
        "wizard.auth.meta_method_token_desc",
        "wizard.auth.meta_method_oauth_title",
        "wizard.auth.meta_method_oauth_desc",
    )

    def test_keys_present_and_nonempty_in_both_locales(self) -> None:
        data = _load_i18n()
        for locale in ("en", "ja"):
            block = data[locale]
            for key in self._KEYS:
                assert key in block, f"{key} missing from i18n.json '{locale}'"
                assert (
                    isinstance(block[key], str) and block[key].strip()
                ), f"{key} empty in '{locale}'"

    def test_keys_are_distinct_translations(self) -> None:
        data = _load_i18n()
        for key in self._KEYS:
            assert data["en"][key] != data["ja"][key], f"{key} not localized"

    def test_subtitle_states_only_one_path_is_needed(self) -> None:
        """The subline is the whole point of the restructure: the two paths
        are alternatives, not steps."""
        data = _load_i18n()
        key = "wizard.auth.meta_method_chooser_subtitle"
        assert "not need both" in data["en"][key]
        assert "どちらか一方" in data["ja"][key]


@pytest.mark.unit
def test_every_data_i18n_key_in_app_html_is_translated() -> None:
    """Every ``data-i18n`` hook in the markup resolves in BOTH locales.

    Nothing checked this, and #691 phase 2 proved what that costs: a new
    heading was added with ``data-i18n="dashboard.reports_tier_summary"`` and
    the catalog entry was not, so app.js found no string and left the English
    fallback baked into the HTML. In English that is invisible. In Japanese it
    is an English word in the middle of the page — and the whole point of the
    attribute is that the fallback is never what an operator reads.

    The list is derived from the markup rather than declared here, so a hook
    added tomorrow is covered without anybody remembering this test.
    """
    ref = resources.files("mureo") / "_data" / "web" / "app.html"
    with resources.as_file(ref) as path:
        html = path.read_text(encoding="utf-8")
    catalog = _load_i18n()
    keys = sorted(set(re.findall(r'data-i18n="([^"]+)"', html)))
    assert keys, "no data-i18n hooks found — the regex stopped matching"
    for locale in ("en", "ja"):
        missing = [k for k in keys if not catalog[locale].get(k)]
        assert not missing, f"{locale} has no string for: {missing}"


@pytest.mark.unit
class TestGoogleOauthReuseKeysParity:
    """#761 — the auth step's "Google is already authorized" note and the
    button that asks for a fresh authorization anyway.

    The note is no longer a dead end: skipping the Google slot is only
    acceptable if the operator can still force it back, so the button's
    label has to exist in both locales next to the note's own key.
    """

    _KEYS = (
        "auth_wizard.google.already_authenticated",
        "auth_wizard.google.reauthorize",
    )

    def test_keys_present_and_nonempty_in_both_locales(self) -> None:
        data = _load_i18n()
        for locale in ("en", "ja"):
            block = data[locale]
            for key in self._KEYS:
                assert key in block, f"{key} missing from i18n.json '{locale}'"
                assert (
                    isinstance(block[key], str) and block[key].strip()
                ), f"{key} empty in '{locale}'"

    def test_keys_are_distinct_translations(self) -> None:
        data = _load_i18n()
        for key in self._KEYS:
            assert data["en"][key] != data["ja"][key], f"{key} not localized"


@pytest.mark.unit
class TestGoogleAdsNeedsCredentialsCopyIsCurrent:
    """#756 — the official-Google-Ads install hint must not claim that a
    Developer Token is required.

    Since #751 the token is optional legacy: the only credential the
    official server actually needs is the service-account JSON path. The
    JA hint still names the token in a parenthetical that says it is no
    longer required, so the term itself is not banned — only the specific
    stale sentences the wizard used to render, per locale.
    """

    _KEYS = (
        "wizard.providers_install.needs_credentials.google_ads",
        "wizard.providers_install.still_needs_credentials",
    )

    _STALE_PHRASES = {
        "en": ("Developer Token is also required", "Developer Token was set"),
        "ja": ("Developer Token も必要", "Developer Token を設定したか"),
    }

    def test_stale_developer_token_requirement_copy_is_gone(self) -> None:
        data = _load_i18n()
        for locale, phrases in self._STALE_PHRASES.items():
            for key in self._KEYS:
                value = data[locale][key]
                for phrase in phrases:
                    assert phrase not in value, f"{locale}/{key} still says {phrase!r}"


@pytest.mark.unit
class TestReportsCoveredDateKeysParity:
    """EN/JA parity for the #798 coverage wordings.

    The card's freshness line used to state one fact — when the rollup was
    written — and an operator read it as "how old are these numbers". The two
    new strings state what the figures COVER beside it, in the fresh and the
    stale case; the three existing states (fresh / stale / unknown) keep their
    own strings for a rollup that states no coverage.
    """

    _KEYS = (
        "dashboard.reports_platform_covered_updated",
        "dashboard.reports_platform_covered_stale",
    )

    def test_keys_present_and_nonempty_in_both_locales(self) -> None:
        data = _load_i18n()
        for locale in ("en", "ja"):
            block = data[locale]
            for key in self._KEYS:
                assert key in block, f"{key} missing from i18n.json '{locale}'"
                assert (
                    isinstance(block[key], str) and block[key].strip()
                ), f"{key} empty in '{locale}'"

    def test_keys_are_distinct_translations(self) -> None:
        data = _load_i18n()
        for key in self._KEYS:
            assert data["en"][key] != data["ja"][key], key

    def test_both_placeholders_survive_in_both_locales(self) -> None:
        """Each string carries BOTH facts: ``{date}`` is what the figures
        cover and ``{ago}`` is when they were written. A locale that drops one
        blends the two back together, which is the defect."""
        data = _load_i18n()
        for locale in ("en", "ja"):
            for key in self._KEYS:
                value = data[locale][key]
                assert "{date}" in value, f"{locale}/{key} states no covered date"
                assert "{ago}" in value, f"{locale}/{key} states no update time"

    def test_the_stale_wording_says_so_in_words(self) -> None:
        """Never colour alone: the card turns the line red for a stale row,
        and the text has to carry the verdict on its own as well."""
        data = _load_i18n()
        stale = "dashboard.reports_platform_covered_stale"
        fresh = "dashboard.reports_platform_covered_updated"
        for locale in ("en", "ja"):
            assert data[locale][stale] != data[locale][fresh], locale
        assert "stale" in data["en"][stale].lower()
        assert "古い" in data["ja"][stale]


@pytest.mark.unit
class TestReportsStaleBasisKeysParity:
    """EN/JA parity for the #798 follow-up: every stale surface names the
    fact the verdict was taken on.

    The freshness line already named the covered day; the chip, the alert
    row, the restated-figures note and the detail view's withheld note still
    reasoned from the write time, so one card contradicted itself. Each gets
    a coverage variant beside the existing wording, which stays for a verdict
    taken on the write time. Placeholders are pinned per key: a locale that
    drops ``{date}`` puts the write-time claim back.
    """

    _PLACEHOLDERS: dict[str, tuple[str, ...]] = {
        "dashboard.reports_platform_covered_age_unknown": ("{date}",),
        "dashboard.reports_platform_covered_stale_age_unknown": ("{date}",),
        "dashboard.reports_triage_tag_stale_covered": ("{date}",),
        "dashboard.reports_triage_stale_covered": ("{date}",),
        "dashboard.reports_stale_figures_to": ("{date}", "{ago}", "{figures}"),
        "dashboard.reports_stale_figures_to_unknown": ("{date}", "{figures}"),
        "dashboard.reports_stale_kpis_withheld_covered": (),
    }

    def test_keys_present_and_nonempty_in_both_locales(self) -> None:
        data = _load_i18n()
        for locale in ("en", "ja"):
            block = data[locale]
            for key in self._PLACEHOLDERS:
                assert key in block, f"{key} missing from i18n.json '{locale}'"
                assert (
                    isinstance(block[key], str) and block[key].strip()
                ), f"{key} empty in '{locale}'"

    def test_keys_are_distinct_translations(self) -> None:
        data = _load_i18n()
        for key in self._PLACEHOLDERS:
            assert data["en"][key] != data["ja"][key], key

    def test_placeholders_survive_in_both_locales(self) -> None:
        data = _load_i18n()
        for locale in ("en", "ja"):
            for key, placeholders in self._PLACEHOLDERS.items():
                for placeholder in placeholders:
                    assert (
                        placeholder in data[locale][key]
                    ), f"{locale}/{key} lost {placeholder}"

    def test_the_stale_line_with_no_update_time_says_stale_in_words(self) -> None:
        data = _load_i18n()
        key = "dashboard.reports_platform_covered_stale_age_unknown"
        assert "stale" in data["en"][key].lower()
        assert "古い" in data["ja"][key]

    def test_the_existing_write_time_wordings_are_untouched(self) -> None:
        """The write-time case must read exactly as it did."""
        data = _load_i18n()
        assert data["en"]["dashboard.reports_stale_kpis_withheld"].startswith(
            "These figures were collected before the window shown"
        )
        assert (
            data["en"]["dashboard.reports_triage_tag_stale_aged"] == "Figures {ago} old"
        )
        assert (
            data["en"]["dashboard.reports_stale_last_collected"]
            == "Last collected {ago}: {figures}"
        )


@pytest.mark.unit
class TestPluginServedPlatformKeysParity:
    """A plugin credential provider standing in for a built-in platform:
    the Setup tab row's note, the wizard's Search Console choice and the
    auth step's "already configured" line. ``{provider}`` carries the
    provider's localized name, so a locale that drops it loses the name.
    """

    _PLACEHOLDERS: dict[str, tuple[str, ...]] = {
        "dashboard.native_via_plugin": ("{provider}",),
        "auth_wizard.plugin.already_configured": ("{provider}",),
        "wizard.provider_choice.search_console_native": (),
        "wizard.provider_choice.search_console.native_desc": (),
        "wizard.provider_choice.search_console_native_own": (),
        "wizard.provider_choice.search_console.native_own_desc": (),
    }

    def test_keys_present_and_nonempty_in_both_locales(self) -> None:
        data = _load_i18n()
        for locale in ("en", "ja"):
            block = data[locale]
            for key in self._PLACEHOLDERS:
                assert key in block, f"{key} missing from i18n.json '{locale}'"
                assert (
                    isinstance(block[key], str) and block[key].strip()
                ), f"{key} empty in '{locale}'"

    def test_keys_are_distinct_translations(self) -> None:
        data = _load_i18n()
        for key in self._PLACEHOLDERS:
            assert data["en"][key] != data["ja"][key], key

    def test_placeholders_survive_in_both_locales(self) -> None:
        data = _load_i18n()
        for locale in ("en", "ja"):
            for key, placeholders in self._PLACEHOLDERS.items():
                for placeholder in placeholders:
                    assert (
                        placeholder in data[locale][key]
                    ), f"{locale}/{key} lost {placeholder}"


@pytest.mark.unit
class TestConnectionNoticeKeysParity:
    """The notice shown when the configure server has stopped, has come back
    on a newer mureo, or has come back as it was
    (``mureo/_data/web/connection.js``)."""

    _KEYS = (
        "connection.stopped_title",
        "connection.stopped_body_before",
        "connection.stopped_body_after",
        "connection.updated",
        "connection.reload",
        "connection.reconnected",
        "connection.unreachable",
    )

    def test_keys_present_and_nonempty_in_both_locales(self) -> None:
        data = _load_i18n()
        for locale in ("en", "ja"):
            block = data[locale]
            for key in self._KEYS:
                assert key in block, f"{key} missing from i18n.json '{locale}'"
                assert (
                    isinstance(block[key], str) and block[key].strip()
                ), f"{key} empty in '{locale}'"

    def test_keys_are_distinct_translations(self) -> None:
        data = _load_i18n()
        for key in self._KEYS:
            assert data["en"][key] != data["ja"][key], f"{key} not localized"

    def test_no_markup_in_the_strings(self) -> None:
        """The command sits in its own ``<code>`` element between the two
        halves of the body, so no string carries markup."""
        data = _load_i18n()
        for locale in ("en", "ja"):
            for key in self._KEYS:
                assert "<" not in data[locale][key], f"{locale}/{key}"
