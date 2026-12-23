"""CLI (Typer) tests — auth and setup commands."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from typer.testing import CliRunner

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

runner = CliRunner()


@pytest.fixture()
def _no_creds():
    """Simulate no credentials configured."""
    with (
        patch("mureo.cli.auth_cmd.load_google_ads_credentials", return_value=None),
        patch("mureo.cli.auth_cmd.load_meta_ads_credentials", return_value=None),
        patch("mureo.cli.auth_cmd.load_amazon_ads_credentials", return_value=None),
    ):
        yield


# ---------------------------------------------------------------------------
# 1. App instance tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestAppExists:
    def test_app_exists(self):
        from mureo.cli.main import app

        assert app is not None

    def test_auth_subcommand_registered(self):
        from mureo.cli.main import app

        group_names = [
            g.typer_instance.info.name
            for g in app.registered_groups
            if g.typer_instance
        ]
        assert "auth" in group_names

    def test_setup_subcommand_registered(self):
        from mureo.cli.main import app

        group_names = [
            g.typer_instance.info.name
            for g in app.registered_groups
            if g.typer_instance
        ]
        assert "setup" in group_names

    def test_no_google_ads_subcommand(self):
        """Ad operation CLIs have been removed."""
        from mureo.cli.main import app

        group_names = [
            g.typer_instance.info.name
            for g in app.registered_groups
            if g.typer_instance
        ]
        assert "google-ads" not in group_names
        assert "meta-ads" not in group_names


# ---------------------------------------------------------------------------
# 2. --help tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestHelpOutput:
    def test_main_help(self):
        from mureo.cli.main import app

        result = runner.invoke(app, ["--help"])
        assert result.exit_code == 0
        assert "auth" in result.output
        assert "setup" in result.output

    def test_auth_help(self):
        from mureo.cli.main import app

        result = runner.invoke(app, ["auth", "--help"])
        assert result.exit_code == 0
        assert "status" in result.output

    def test_setup_help(self):
        from mureo.cli.main import app

        result = runner.invoke(app, ["setup", "--help"])
        assert result.exit_code == 0
        assert "claude-code" in result.output
        assert "cursor" in result.output


# ---------------------------------------------------------------------------
# 3. auth command tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestAuthCommands:
    def test_auth_status_no_creds(self, _no_creds):
        from mureo.cli.main import app

        result = runner.invoke(app, ["auth", "status"])
        assert result.exit_code == 0
        assert "Google Ads" in result.output
        assert "Meta Ads" in result.output

    def test_auth_status_states_it_covers_only_builtin_credentials(self, _no_creds):
        """An account a plugin's own tool family reaches never shows up in
        these lines, so the output says so instead of reading as "not
        connected"."""
        from mureo.cli._credential_scope import AUTH_STATUS_SCOPE
        from mureo.cli.main import app

        result = runner.invoke(app, ["auth", "status"])
        assert result.exit_code == 0
        lines = result.output.splitlines()
        assert lines[-1] == AUTH_STATUS_SCOPE
        assert lines[-2] == ""

    def test_auth_status_scope_line_is_ascii(self):
        from mureo.cli._credential_scope import AUTH_STATUS_SCOPE

        assert AUTH_STATUS_SCOPE.isascii()

    def test_auth_status_prints_on_a_cp932_console(self):
        """Every line ``auth status`` can print must encode on a cp932
        console; a typographic dash there raises UnicodeEncodeError."""
        from mureo.auth import (
            AmazonAdsCredentials,
            GoogleAdsCredentials,
            MetaAdsCredentials,
        )
        from mureo.cli.main import app

        google = GoogleAdsCredentials(
            developer_token="d",
            client_id="c",
            client_secret="s",
            refresh_token="r",
            customer_id="1111111111",
            login_customer_id="2222222222",
        )
        meta = MetaAdsCredentials(
            access_token="tok", account_id="act_1", token_expires_at="2027-01-01"
        )
        # Access token only: the shape line with the most punctuation.
        amazon = AmazonAdsCredentials(client_id="c", access_token="a")
        cp932 = CliRunner(charset="cp932")
        for creds in ((google, meta, amazon), (None, None, None)):
            with (
                patch(
                    "mureo.cli.auth_cmd.load_google_ads_credentials",
                    return_value=creds[0],
                ),
                patch(
                    "mureo.cli.auth_cmd.load_meta_ads_credentials",
                    return_value=creds[1],
                ),
                patch(
                    "mureo.cli.auth_cmd.load_amazon_ads_credentials",
                    return_value=creds[2],
                ),
            ):
                result = cp932.invoke(app, ["auth", "status"])
            assert result.exit_code == 0, repr(result.exception)
            assert result.output.isascii()

    def test_auth_status_with_google_creds(self):
        from mureo.auth import GoogleAdsCredentials
        from mureo.cli.main import app

        creds = GoogleAdsCredentials(
            developer_token="dev-token",
            client_id="client-id",
            client_secret="client-secret",
            refresh_token="refresh-token",
        )
        with (
            patch(
                "mureo.cli.auth_cmd.load_google_ads_credentials",
                return_value=creds,
            ),
            patch(
                "mureo.cli.auth_cmd.load_meta_ads_credentials",
                return_value=None,
            ),
            patch(
                "mureo.cli.auth_cmd.load_amazon_ads_credentials",
                return_value=None,
            ),
        ):
            result = runner.invoke(app, ["auth", "status"])
            assert result.exit_code == 0

    def _meta_status_output(self, **kwargs):
        from mureo.auth import MetaAdsCredentials
        from mureo.cli.main import app

        creds = MetaAdsCredentials(access_token="tok", account_id="act_1", **kwargs)
        with (
            patch("mureo.cli.auth_cmd.load_google_ads_credentials", return_value=None),
            patch("mureo.cli.auth_cmd.load_meta_ads_credentials", return_value=creds),
            patch("mureo.cli.auth_cmd.load_amazon_ads_credentials", return_value=None),
        ):
            result = runner.invoke(app, ["auth", "status"])
        assert result.exit_code == 0
        return result.output

    def test_auth_status_says_a_permanent_meta_token_does_not_expire(self):
        """#740: Meta reports a token issued without an expiry as permanent,
        and mureo never renews one. The status line says so rather than
        leaving the operator to assume a 60-day countdown."""

        output = self._meta_status_output(token_never_expires=True)
        assert "Meta Ads: Authenticated (account_id: act_1)" in output
        assert "(token does not expire)" in output

    def test_auth_status_shows_the_meta_token_expiry_date(self):
        output = self._meta_status_output(token_expires_at="2026-11-01T00:00:00+00:00")
        assert "(expires 2026-11-01)" in output

    def test_auth_status_prefers_the_permanent_verdict_over_a_stale_date(self):
        output = self._meta_status_output(
            token_expires_at="2026-11-01T00:00:00+00:00",
            token_never_expires=True,
        )
        assert "(token does not expire)" in output
        assert "2026-11-01" not in output

    def test_auth_status_says_nothing_about_an_unknown_meta_expiry(self):
        """No date and no verdict is not a fact to report — mureo simply
        never learned when this token dies."""

        output = self._meta_status_output()
        assert "expire" not in output.split("Amazon Ads")[0].split("Meta Ads")[1]

    def test_auth_check_google_no_creds(self, _no_creds):
        from mureo.cli.main import app

        result = runner.invoke(app, ["auth", "check-google"])
        assert result.exit_code == 1

    def test_auth_check_google_with_creds(self):
        from mureo.auth import GoogleAdsCredentials
        from mureo.cli.main import app

        creds = GoogleAdsCredentials(
            developer_token="dev-token",
            client_id="client-id",
            client_secret="client-secret",
            refresh_token="refresh-token",
        )
        with patch(
            "mureo.cli.auth_cmd.load_google_ads_credentials",
            return_value=creds,
        ):
            result = runner.invoke(app, ["auth", "check-google"])
            assert result.exit_code == 0
            assert "developer_token" in result.output

    def test_auth_check_google_without_developer_token(self):
        """#751: a credential with no developer token reports null, not a
        mask of the empty string."""
        from mureo.auth import GoogleAdsCredentials
        from mureo.cli.main import app

        creds = GoogleAdsCredentials(
            client_id="client-id",
            client_secret="client-secret",
            refresh_token="refresh-token",
        )
        with patch(
            "mureo.cli.auth_cmd.load_google_ads_credentials",
            return_value=creds,
        ):
            result = runner.invoke(app, ["auth", "check-google"])
            assert result.exit_code == 0
            assert json.loads(result.output)["developer_token"] is None

    def test_auth_check_meta_no_creds(self, _no_creds):
        from mureo.cli.main import app

        result = runner.invoke(app, ["auth", "check-meta"])
        assert result.exit_code == 1

    def test_auth_check_meta_with_creds(self):
        from mureo.auth import MetaAdsCredentials
        from mureo.cli.main import app

        creds = MetaAdsCredentials(
            access_token="test-access-token",
            app_id="app-id",
            app_secret="app-secret",
        )
        with patch(
            "mureo.cli.auth_cmd.load_meta_ads_credentials",
            return_value=creds,
        ):
            result = runner.invoke(app, ["auth", "check-meta"])
            assert result.exit_code == 0
            assert "access_token" in result.output


# ---------------------------------------------------------------------------
# 3b. Amazon Ads parity in the auth surfaces
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestAuthAmazonCommands:
    """``auth status`` / ``auth check-amazon`` parity with Google + Meta.

    Amazon has two usable shapes: a stored access token, or the LwA
    refresh-token + client-secret pair mureo mints one from on first use.
    The operator needs to see WHICH one is configured, because only the
    second survives token expiry unattended. Like ``check-google`` /
    ``check-meta`` this is a local read — no network call.
    """

    def _amazon(self, **kwargs):
        from mureo.auth import AmazonAdsCredentials

        base = {"client_id": "amzn1.app.cid", "access_token": "Atza|tok"}
        base.update(kwargs)
        return AmazonAdsCredentials(**base)

    def test_auth_status_lists_amazon_when_unconfigured(self, _no_creds):
        from mureo.cli.main import app

        result = runner.invoke(app, ["auth", "status"])
        assert result.exit_code == 0
        assert "Amazon Ads: Not authenticated" in result.output

    def test_auth_status_shows_region_and_access_token_shape(self):
        from mureo.cli.main import app

        with (
            patch("mureo.cli.auth_cmd.load_google_ads_credentials", return_value=None),
            patch("mureo.cli.auth_cmd.load_meta_ads_credentials", return_value=None),
            patch(
                "mureo.cli.auth_cmd.load_amazon_ads_credentials",
                return_value=self._amazon(region="eu"),
            ),
        ):
            result = runner.invoke(app, ["auth", "status"])
        assert result.exit_code == 0
        assert "Amazon Ads: Authenticated" in result.output
        assert "region: eu" in result.output
        assert "access token" in result.output

    def test_auth_status_shows_refresh_pair_shape(self):
        from mureo.cli.main import app

        with (
            patch("mureo.cli.auth_cmd.load_google_ads_credentials", return_value=None),
            patch("mureo.cli.auth_cmd.load_meta_ads_credentials", return_value=None),
            patch(
                "mureo.cli.auth_cmd.load_amazon_ads_credentials",
                return_value=self._amazon(
                    access_token="",
                    refresh_token="Atzr|refresh",
                    client_secret="shh",
                ),
            ),
        ):
            result = runner.invoke(app, ["auth", "status"])
        assert result.exit_code == 0
        assert "refresh token" in result.output

    def test_check_amazon_no_creds_exits_1(self, _no_creds):
        from mureo.cli.main import app

        result = runner.invoke(app, ["auth", "check-amazon"])
        assert result.exit_code == 1
        assert "Amazon Ads credentials not found" in result.output

    def test_check_amazon_masks_secrets_and_reports_next_step(self):
        from mureo.cli.main import app

        with patch(
            "mureo.cli.auth_cmd.load_amazon_ads_credentials",
            return_value=self._amazon(
                access_token="Atza|super-secret-1234",
                refresh_token="Atzr|refresh-token-9876",
                client_secret="client-secret-5555",
                region="fe",
            ),
        ):
            result = runner.invoke(app, ["auth", "check-amazon"])

        assert result.exit_code == 0
        payload = json.loads(result.output)
        assert payload["client_id"] == "amzn1.app.cid"
        assert payload["region"] == "fe"
        assert payload["access_token"].endswith("1234")
        assert "super-secret" not in result.output
        assert "refresh-token" not in result.output
        assert "client-secret-5555" not in result.output
        # Points at the step that actually makes the tools appear.
        assert "refresh-manifest" in payload["next_step"]

    def test_check_amazon_makes_no_network_call(self):
        """Mirrors check-google / check-meta depth exactly: a local read."""
        from mureo.cli.main import app

        with (
            patch(
                "mureo.cli.auth_cmd.load_amazon_ads_credentials",
                return_value=self._amazon(),
            ),
            patch("mureo.amazon_ads.manifest.generate_manifest") as generate,
        ):
            result = runner.invoke(app, ["auth", "check-amazon"])

        assert result.exit_code == 0
        generate.assert_not_called()


# ---------------------------------------------------------------------------
# 4. auth setup command tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestAuthSetupCommand:
    def test_auth_setup_google_only(self):
        from mureo.cli.main import app

        mock_setup_google = AsyncMock()
        mock_setup_mcp = MagicMock()

        with (
            patch("mureo.auth_setup.setup_google_ads", mock_setup_google),
            patch("mureo.auth_setup.setup_mcp_config", mock_setup_mcp),
        ):
            result = runner.invoke(app, ["auth", "setup"], input="y\nn\n")

        assert result.exit_code == 0
        mock_setup_google.assert_called_once()
        mock_setup_mcp.assert_called_once()

    def test_auth_setup_skip(self):
        from mureo.cli.main import app

        result = runner.invoke(app, ["auth", "setup"], input="n\nn\n")

        assert result.exit_code == 0
        assert "Setup skipped." in result.output

    def test_auth_setup_points_amazon_at_the_configure_ui(self):
        """Amazon has no terminal OAuth flow — the wizard must say where it
        IS configured instead of silently omitting the platform."""
        from mureo.cli.main import app

        result = runner.invoke(app, ["auth", "setup"], input="n\nn\n")

        assert "Amazon Ads" in result.output
        assert "mureo configure" in result.output


@pytest.mark.unit
class TestAuthUpgradeGoogle:
    """The re-authorization saves with the scopes Google granted, so a
    granted GA4 read-only scope fills the ``ga4`` section."""

    _ADS = "https://www.googleapis.com/auth/adwords"
    _GA4 = "https://www.googleapis.com/auth/analytics.readonly"

    def _upgrade(self, tmp_path, granted):
        from mureo.auth import GoogleAdsCredentials
        from mureo.auth_setup import OAuthResult
        from mureo.cli.main import app

        creds = GoogleAdsCredentials(
            developer_token=None,
            client_id="123456789012-abc.apps.googleusercontent.com",
            client_secret="client-secret",
            refresh_token="old-refresh",
        )
        store = tmp_path / "store" / "credentials.json"
        with (
            patch("mureo.cli.auth_cmd.load_google_ads_credentials", return_value=creds),
            patch("mureo.cli.auth_cmd.runtime_credentials_path", return_value=store),
            patch(
                "mureo.auth_setup.run_google_oauth",
                new_callable=AsyncMock,
                return_value=OAuthResult(
                    refresh_token="new-refresh",
                    access_token="access",
                    granted_scopes=granted,
                ),
            ),
        ):
            result = runner.invoke(app, ["auth", "upgrade-google"])
        assert result.exit_code == 0, result.output
        return result.output, json.loads(store.read_text(encoding="utf-8"))

    def test_granted_ga4_scope_fills_the_section(self, tmp_path):
        output, saved = self._upgrade(tmp_path, (self._ADS, self._GA4))

        assert saved["ga4"]["project_id"] == "123456789012"
        assert "GA4 (ga4-official) can use this authorization." in output

    def test_without_the_scope_nothing_is_said_about_ga4(self, tmp_path):
        output, saved = self._upgrade(tmp_path, (self._ADS,))

        assert "ga4" not in saved
        assert "ga4-official" not in output
