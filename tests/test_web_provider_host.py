"""Host-aware unit tests for ``install_provider`` / ``remove_provider``.

Pins the ``host: str = "claude-code"`` + ``home: Path | None = None``
parameters added to ``mureo.web.setup_actions.install_provider`` /
``remove_provider``.

Behaviour matrix asserted:

- ``host="claude-code"`` (default, or explicit) → byte-for-byte the
  CURRENT behaviour: ``run_install`` then
  ``add_provider_and_disable_in_mureo`` (for CATALOG entries that overlap
  a mureo-native platform) / ``add_provider_to_claude_settings``; the
  Desktop writer is NOT
  called and ``claude_desktop_config.json`` is never created.
- ``host="claude-desktop"``:
  - hosted_http (meta-ads-official): ``run_install`` short-circuits
    (empty install_argv) — assert it is NOT a real subprocess; the
    ``{"type":"http","url":...}`` block lands in
    ``claude_desktop_config.json``; siblings + unrelated top-level
    keys preserved; ``add_provider_*`` (Code writers) NOT called.
  - pipx (google-ads-official): ``run_install(spec)`` STILL invoked
    (mocked, returncode 0); the ``{"command":"pipx","args":[...]}``
    block lands in the DESKTOP file, NOT ``settings.json``;
    ``add_provider_and_disable_in_mureo`` NOT called (Q2 decision).
  - non-zero ``run_install`` returncode → ``status="error"
    detail="install_returncode_<n>"``; NO config write performed.
- ``remove_provider(host="claude-desktop")`` is symmetric: pops only
  ``mcpServers[provider_id]``; idempotent (absent / missing file).
- ``~/.mureo/credentials.json`` is NEVER read/written/deleted on any
  path.
- signature: both gain ``host: str = "claude-code"`` and
  ``home: Path | None = None``.

All FS via ``tmp_path``; ``run_install`` / Code config writers mocked
(no real pipx/npm subprocess, no network). ``@pytest.mark.unit``.
"""

from __future__ import annotations

import inspect
import json
import platform
import sys
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from mureo.providers.catalog import get_provider
from mureo.providers.installer import InstallResult
from mureo.web.action_result import ActionResult
from mureo.web.setup_actions import install_provider, remove_provider

_META = "meta-ads-official"  # hosted_http
_GOOGLE = "google-ads-official"  # pipx
_META_BLOCK = {"type": "http", "url": "https://mcp.facebook.com/ads"}


@pytest.fixture(autouse=True)
def _isolate_credentials_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Point the credentials.json DEFAULT path at an isolated tmp file.

    ``install_provider`` defaults ``credentials_path=None``, which makes
    ``credential_env_for`` resolve the real ``~/.mureo/credentials.json``.
    Without this fixture, any test exercising the real config-write path
    for a pipx provider would pick up the developer's actual Google Ads
    credentials and leak them into assertions/output. Explicit
    ``credentials_path=`` arguments are preserved untouched.
    """
    iso = tmp_path / "_iso_credentials.json"
    monkeypatch.setattr(
        "mureo.providers.credential_env._resolve_credentials_path",
        lambda p: p if p is not None else iso,
    )


def _desktop_cfg(tmp_path: Path) -> Path:
    return (
        tmp_path
        / "Library"
        / "Application Support"
        / "Claude"
        / "claude_desktop_config.json"
    )


def _ok_install() -> InstallResult:
    return InstallResult(returncode=0, stdout="", stderr="", argv=[])


def _missing_install() -> InstallResult:
    """The result ``run_install`` reports when ``pipx`` is found nowhere."""
    return InstallResult(
        returncode=127,
        stdout="",
        stderr="pipx not found on PATH (/usr/bin:/bin)",
        argv=["pipx", "install", "google-ads-mcp"],
        missing_executable="pipx",
    )


def _google_creds(tmp_path: Path) -> Path:
    """Write a synthetic credentials.json with FULLY-credentialed Google Ads
    ADC config (#102) and return its path, so ``credential_env_for``
    resolves all of the provider's ``required_env`` and the native
    auto-disable gate fires.

    The upstream ``google-ads-mcp`` authenticates via ADC, so 'credentialed'
    means a service-account path (``GOOGLE_APPLICATION_CREDENTIALS``), NOT
    the Client-Library trio; the legacy developer token is optional. The
    path must resolve to a readable file — since #761 a dangling path is
    deliberately NOT credentialed — so a real one is written here."""
    creds = tmp_path / ".mureo" / "credentials.json"
    creds.parent.mkdir(parents=True, exist_ok=True)
    creds.write_text(
        json.dumps(
            {
                "google_ads": {
                    "developer_token": "DT",
                    "service_account_path": str(_sa_file(tmp_path)),
                }
            }
        ),
        "utf-8",
    )
    return creds


def _sa_file(tmp_path: Path) -> Path:
    """Create (once) and return a readable service-account JSON file."""
    sa_path = tmp_path / "ads-sa.json"
    if not sa_path.exists():
        sa_path.write_text('{"type": "service_account"}', "utf-8")
    return sa_path


def _unfreeze(value: Any) -> Any:
    """Recursively convert MappingProxyType/tuple catalog blocks to plain
    dict/list so equality + json round-trips match the on-disk shape."""
    if isinstance(value, Mapping):
        return {k: _unfreeze(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_unfreeze(v) for v in value]
    return value


def _seed_creds(tmp_path: Path) -> tuple[Path, bytes]:
    creds = tmp_path / ".mureo" / "credentials.json"
    creds.parent.mkdir(parents=True, exist_ok=True)
    creds.write_text('{"google_ads": {"developer_token": "X"}}', "utf-8")
    return creds, creds.read_bytes()


# ---------------------------------------------------------------------------
# Signature
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestProviderSignatures:
    def test_install_provider_accepts_host_and_home(self) -> None:
        """RED: ``install_provider`` has no ``host`` / ``home`` params yet."""
        params = inspect.signature(install_provider).parameters
        assert "host" in params
        assert "home" in params
        assert params["host"].default == "claude-code"
        assert params["home"].default is None

    def test_remove_provider_accepts_host_and_home(self) -> None:
        params = inspect.signature(remove_provider).parameters
        assert "host" in params
        assert "home" in params
        assert params["host"].default == "claude-code"
        assert params["home"].default is None


# ---------------------------------------------------------------------------
# Code host — byte-for-byte back-compat (regression guards)
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestInstallProviderCodeHostUnchanged:
    def test_default_host_runs_install_then_disable_in_mureo(
        self, tmp_path: Path
    ) -> None:
        """No ``host`` arg → today's path: ``run_install`` then
        ``add_provider_and_disable_in_mureo`` (the provider under test,
        google-ads-official, sets ``coexists_with_mureo_platform``).
        Desktop writer NOT called, Desktop config NOT created. Credentials
        are present, so native IS disabled (the #102 decision-C gate is
        satisfied)."""
        from mureo.web import setup_actions

        creds = _google_creds(tmp_path)
        cfg = _desktop_cfg(tmp_path)
        with (
            patch(
                "mureo.providers.installer.run_install",
                return_value=_ok_install(),
            ) as mock_run,
            patch(
                "mureo.providers.config_writer.add_provider_to_claude_settings"
            ) as mock_add,
            patch(
                "mureo.providers.mureo_env.add_provider_and_disable_in_mureo"
            ) as mock_disable,
            patch.object(
                setup_actions, "install_desktop_server_block", create=True
            ) as mock_desktop,
        ):
            result = setup_actions.install_provider(_GOOGLE, credentials_path=creds)

        assert result.status == "ok"
        assert result.detail == _GOOGLE
        mock_run.assert_called_once()
        mock_disable.assert_called_once()
        mock_add.assert_not_called()
        mock_desktop.assert_not_called()
        assert not cfg.exists()

    def test_explicit_code_host_identical_to_default(self, tmp_path: Path) -> None:
        """``host="claude-code"`` is identical to the default — Code
        writer invoked exactly as today, no Desktop file created. Credentials
        present, so native IS disabled."""
        from mureo.web import setup_actions

        creds = _google_creds(tmp_path)
        cfg = _desktop_cfg(tmp_path)
        with (
            patch(
                "mureo.providers.installer.run_install",
                return_value=_ok_install(),
            ),
            patch(
                "mureo.providers.mureo_env.add_provider_and_disable_in_mureo"
            ) as mock_disable,
        ):
            result = setup_actions.install_provider(
                _GOOGLE, host="claude-code", home=tmp_path, credentials_path=creds
            )

        assert result.status == "ok"
        mock_disable.assert_called_once()
        assert not cfg.exists()

    def test_code_host_install_returncode_nonzero_no_write(
        self, tmp_path: Path
    ) -> None:
        from mureo.web import setup_actions

        bad = InstallResult(returncode=2, stdout="", stderr="boom", argv=[])
        with (
            patch("mureo.providers.installer.run_install", return_value=bad),
            patch(
                "mureo.providers.mureo_env.add_provider_and_disable_in_mureo"
            ) as mock_disable,
        ):
            result = setup_actions.install_provider(_GOOGLE)

        assert result == ActionResult.failed("install_failed", "install_returncode_2")
        mock_disable.assert_not_called()

    def test_install_provider_reports_installer_missing(self) -> None:
        """A package manager found nowhere is named, not ``internal_error``."""
        with (
            patch(
                "mureo.providers.installer.run_install",
                return_value=_missing_install(),
            ),
            patch(
                "mureo.providers.mureo_env.add_provider_and_disable_in_mureo"
            ) as mock_disable,
        ):
            result = install_provider(_GOOGLE)

        assert result == ActionResult.failed("installer_missing", "pipx")
        mock_disable.assert_not_called()

    def test_spawned_exit_127_is_an_install_failure(self) -> None:
        """Only a lookup that found nothing is ``installer_missing``; a
        package manager that ran and exited 127 is an ordinary failure."""
        exited = InstallResult(
            returncode=127, stdout="", stderr="x", argv=["pipx", "install", "x"]
        )
        with patch("mureo.providers.installer.run_install", return_value=exited):
            result = install_provider(_GOOGLE)

        assert result == ActionResult.failed("install_failed", "install_returncode_127")

    def test_desktop_host_reports_installer_missing(self, tmp_path: Path) -> None:
        with (
            patch.object(platform, "system", return_value="Darwin"),
            patch(
                "mureo.providers.installer.run_install",
                return_value=_missing_install(),
            ),
        ):
            result = install_provider(_GOOGLE, host="claude-desktop", home=tmp_path)

        assert result == ActionResult.failed("installer_missing", "pipx")
        assert not _desktop_cfg(tmp_path).exists()

    def test_codex_host_reports_installer_missing(self, tmp_path: Path) -> None:
        with patch(
            "mureo.providers.installer.run_install",
            return_value=_missing_install(),
        ):
            result = install_provider(_GOOGLE, host="codex", home=tmp_path)

        assert result == ActionResult.failed("installer_missing", "pipx")
        assert not (tmp_path / ".codex" / "config.toml").exists()

    def test_unknown_provider_code_host_no_fs_write(self, tmp_path: Path) -> None:
        from mureo.web import setup_actions

        cfg = _desktop_cfg(tmp_path)
        result = setup_actions.install_provider("not-a-provider")

        assert result.status == "error"
        assert (result.code, result.http_status) == ("unknown_provider", 400)
        assert not cfg.exists()


# ---------------------------------------------------------------------------
# Credential env injection — the reported "registers but unusable" bug
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestInstallProviderInjectsCredentialEnv:
    def test_install_provider_accepts_credentials_path(self) -> None:
        params = inspect.signature(install_provider).parameters
        assert "credentials_path" in params
        assert params["credentials_path"].default is None

    def test_code_host_injects_adc_env_not_client_library_trio(
        self, tmp_path: Path
    ) -> None:
        """#102 plan B: the official Google Ads block is registered with the
        ADC env the upstream actually reads — dev token +
        GOOGLE_APPLICATION_CREDENTIALS (service-account path) + optional
        login customer id. The Client-Library trio (which the upstream
        ignores) is NEVER injected, even when present in credentials.json."""
        from mureo.web import setup_actions

        sa_path = _sa_file(tmp_path)
        creds = tmp_path / ".mureo" / "credentials.json"
        creds.parent.mkdir(parents=True, exist_ok=True)
        creds.write_text(
            json.dumps(
                {
                    "google_ads": {
                        "developer_token": "DT",
                        "service_account_path": str(sa_path),
                        "login_customer_id": "123",
                        "client_id": "CID",
                        "client_secret": "CS",
                        "refresh_token": "RT",
                    }
                }
            ),
            "utf-8",
        )

        with (
            patch(
                "mureo.providers.installer.run_install",
                return_value=_ok_install(),
            ),
            patch(
                "mureo.providers.mureo_env.add_provider_and_disable_in_mureo"
            ) as mock_disable,
        ):
            result = setup_actions.install_provider(_GOOGLE, credentials_path=creds)

        assert result.status == "ok"
        _, kwargs = mock_disable.call_args
        assert kwargs["extra_env"] == {
            "GOOGLE_ADS_DEVELOPER_TOKEN": "DT",
            "GOOGLE_APPLICATION_CREDENTIALS": str(sa_path),
            "GOOGLE_ADS_LOGIN_CUSTOMER_ID": "123",
        }

    def test_code_host_client_library_only_needs_credentials_no_disable(
        self, tmp_path: Path
    ) -> None:
        """#102 plan B (the gate-tightening bug fix): a user with the
        Client-Library trio + dev token but NO service-account path is NOT
        credentialed for the official server (which authenticates via ADC).
        Native must NOT be disabled (that would strand them — official can't
        authenticate AND native off); the result is ``needs_credentials`` and
        any stale MUREO_DISABLE is cleared. Only the dev token (the one
        upstream-read value present) is injected into the bare block."""
        from mureo.web import setup_actions

        creds = tmp_path / ".mureo" / "credentials.json"
        creds.parent.mkdir(parents=True, exist_ok=True)
        creds.write_text(
            '{"google_ads": {"developer_token": "DT", "client_id": "CID",'
            ' "client_secret": "CS", "refresh_token": "RT"}}',
            "utf-8",
        )

        with (
            patch(
                "mureo.providers.installer.run_install",
                return_value=_ok_install(),
            ),
            patch(
                "mureo.providers.config_writer.add_provider_to_claude_settings"
            ) as mock_add,
            patch(
                "mureo.providers.mureo_env.add_provider_and_disable_in_mureo"
            ) as mock_disable,
            patch("mureo.providers.mureo_env.unset_mureo_disable_env") as mock_unset,
        ):
            result = setup_actions.install_provider(_GOOGLE, credentials_path=creds)

        assert result.status == "needs_credentials"
        assert result.detail == _GOOGLE
        mock_disable.assert_not_called()
        # Bare block written WITH the partial (dev-token-only) env, native on.
        mock_add.assert_called_once()
        _, kwargs = mock_add.call_args
        assert kwargs["extra_env"] == {"GOOGLE_ADS_DEVELOPER_TOKEN": "DT"}
        mock_unset.assert_called_once_with("google_ads")

    def test_code_host_injects_ga4_env_from_credentials(self, tmp_path: Path) -> None:
        """ga4-official is registered WITH GOOGLE_APPLICATION_CREDENTIALS
        / GOOGLE_PROJECT_ID resolved from credentials.json, plus the
        optional third name GOOGLE_CLOUD_PROJECT (the name the upstream
        README documents) from the same project id (#937). This is the
        end-to-end contract the wizard's GA4 input step now feeds (it
        previously collected the values and discarded them)."""
        from mureo.web import setup_actions

        sa_path = _sa_file(tmp_path)
        creds = tmp_path / ".mureo" / "credentials.json"
        creds.parent.mkdir(parents=True, exist_ok=True)
        creds.write_text(
            json.dumps(
                {
                    "ga4": {
                        "service_account_path": str(sa_path),
                        "project_id": "proj-1",
                    }
                }
            ),
            "utf-8",
        )

        with (
            patch(
                "mureo.providers.installer.run_install",
                return_value=_ok_install(),
            ),
            patch(
                "mureo.providers.mureo_env.add_provider_and_disable_in_mureo"
            ) as mock_disable,
        ):
            result = setup_actions.install_provider(
                "ga4-official", credentials_path=creds
            )

        assert result.status == "ok"
        _, kwargs = mock_disable.call_args
        assert kwargs["extra_env"] == {
            "GOOGLE_APPLICATION_CREDENTIALS": str(sa_path),
            "GOOGLE_PROJECT_ID": "proj-1",
            "GOOGLE_CLOUD_PROJECT": "proj-1",
        }

    def test_code_host_hosted_meta_not_registered_manual_required(
        self, tmp_path: Path
    ) -> None:
        """Claude Code: Meta's hosted MCP has no dynamic client
        registration, so it CANNOT be `/mcp`-authenticated as a
        user-scope server. mureo does NOT register it locally — it
        returns ``manual_required`` (the UI shows the Claude.ai
        connector steps) and mureo-native Meta is NOT auto-disabled
        (nothing registered/verified — no-strand preserved)."""
        from mureo.web import setup_actions

        creds = tmp_path / ".mureo" / "credentials.json"
        creds.parent.mkdir(parents=True, exist_ok=True)
        creds.write_text('{"meta_ads": {"access_token": "T"}}', "utf-8")

        with (
            patch(
                "mureo.providers.installer.run_install",
                return_value=_ok_install(),
            ),
            patch(
                "mureo.providers.config_writer.add_provider_to_claude_settings",
                side_effect=AssertionError(
                    "must NOT register hosted MCP locally on Claude Code"
                ),
            ),
            patch(
                "mureo.providers.mureo_env.add_provider_and_disable_in_mureo",
                side_effect=AssertionError(
                    "must NOT auto-disable native for unregistered hosted"
                ),
            ),
        ):
            result = setup_actions.install_provider(_META, credentials_path=creds)

        assert result.status == "manual_required"
        assert result.detail == _META

    def test_code_host_no_credentials_does_not_disable_native(
        self, tmp_path: Path
    ) -> None:
        """No credentials.json yet → register the official provider but DO
        NOT disable mureo-native (#102 decision C). Disabling native for an
        un-credentialed official server (which reads ONLY env vars) would
        strand the user with zero working tools. The result signals
        ``needs_credentials`` so the UI can guide the user."""
        from mureo.web import setup_actions

        creds = tmp_path / ".mureo" / "credentials.json"  # never written

        with (
            patch(
                "mureo.providers.installer.run_install",
                return_value=_ok_install(),
            ),
            patch(
                "mureo.providers.config_writer.add_provider_to_claude_settings"
            ) as mock_add,
            patch(
                "mureo.providers.mureo_env.add_provider_and_disable_in_mureo"
            ) as mock_disable,
            patch("mureo.providers.mureo_env.unset_mureo_disable_env") as mock_unset,
        ):
            result = setup_actions.install_provider(_GOOGLE, credentials_path=creds)

        assert result.status == "needs_credentials"
        assert result.detail == _GOOGLE
        # Provider registered (bare block), native NOT disabled.
        mock_add.assert_called_once()
        mock_disable.assert_not_called()
        # Any stale MUREO_DISABLE from a prior credentialed install is cleared,
        # so a re-install without creds never leaves native off (#102 dec. C).
        mock_unset.assert_called_once_with("google_ads")


# ---------------------------------------------------------------------------
# is_credentialed — the native-disable gate (#102)
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestIsCredentialedGate:
    def test_all_required_present_is_credentialed(self, tmp_path: Path) -> None:
        from mureo.providers.credential_env import is_credentialed

        spec = get_provider(_GOOGLE)  # required: DEV_TOKEN + GAC
        assert is_credentialed(
            spec,
            {
                "GOOGLE_ADS_DEVELOPER_TOKEN": "DT",
                "GOOGLE_APPLICATION_CREDENTIALS": str(_sa_file(tmp_path)),
            },
        )

    def test_missing_one_required_is_not_credentialed(self) -> None:
        """The client-library-only case: dev token present but the ADC
        service-account path missing → NOT credentialed (the core fix)."""
        from mureo.providers.credential_env import is_credentialed

        spec = get_provider(_GOOGLE)
        assert not is_credentialed(spec, {"GOOGLE_ADS_DEVELOPER_TOKEN": "DT"})

    def test_optional_env_is_not_required(self, tmp_path: Path) -> None:
        """A missing OPTIONAL name does not block credentialing."""
        from mureo.providers.credential_env import is_credentialed

        spec = get_provider(_GOOGLE)
        # No GOOGLE_ADS_LOGIN_CUSTOMER_ID (optional) → still credentialed.
        assert is_credentialed(
            spec,
            {
                "GOOGLE_ADS_DEVELOPER_TOKEN": "DT",
                "GOOGLE_APPLICATION_CREDENTIALS": str(_sa_file(tmp_path)),
            },
        )

    def test_empty_required_env_is_not_vacuously_credentialed(self) -> None:
        """No-strand invariant: a (hypothetical) overlapping provider with
        NO declared required env must NOT be treated as credentialed — it
        could never authenticate from env alone, so native must stay on.
        Guards against ``all(())`` being vacuously True."""
        from mureo.providers.credential_env import is_credentialed

        spec = replace(get_provider(_GOOGLE), required_env=(), optional_env=())
        assert not is_credentialed(spec, {})
        assert not is_credentialed(spec, {"ANYTHING": "X"})


# ---------------------------------------------------------------------------
# Desktop host — install
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestInstallProviderDesktopHost:
    def test_hosted_http_returns_manual_required_writes_nothing(
        self, tmp_path: Path
    ) -> None:
        """meta-ads-official on Desktop: a remote MCP cannot be wired
        into Claude Desktop via the config file (Desktop rejects the
        native http shape; mcp-remote fails on Meta's no-DCR OAuth
        server). The only working path is the user adding it manually
        via Settings → Connectors. So the result is ``manual_required``
        and the config file is NEVER written/created; a pre-existing
        unrelated server and a top-level key are left byte-identical."""
        from mureo.web import setup_actions

        cfg = _desktop_cfg(tmp_path)
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(
            json.dumps(
                {
                    "mcpServers": {"other": {"command": "node"}},
                    "globalShortcut": "Cmd+Shift+Space",
                }
            ),
            encoding="utf-8",
        )
        before = cfg.read_bytes()

        with (
            patch.object(platform, "system", return_value="Darwin"),
            patch(
                "subprocess.run",
                side_effect=AssertionError("no subprocess on hosted_http"),
            ),
        ):
            result = setup_actions.install_provider(
                _META, host="claude-desktop", home=tmp_path
            )

        assert result.status == "manual_required"
        assert result.detail == _META
        assert cfg.read_bytes() == before

    def test_hosted_http_does_not_call_code_writers(self, tmp_path: Path) -> None:
        from mureo.web import setup_actions

        with (
            patch.object(platform, "system", return_value="Darwin"),
            patch(
                "mureo.providers.config_writer." "add_provider_to_claude_settings"
            ) as mock_add,
            patch(
                "mureo.providers.mureo_env.add_provider_and_disable_in_mureo"
            ) as mock_disable,
        ):
            setup_actions.install_provider(_META, host="claude-desktop", home=tmp_path)

        mock_add.assert_not_called()
        mock_disable.assert_not_called()

    def test_hosted_http_does_not_write_settings_json(self, tmp_path: Path) -> None:
        """The Code ``settings.json`` must NOT be created on the Desktop
        path (config goes only to the Desktop file)."""
        from mureo.web import setup_actions

        settings = tmp_path / ".claude" / "settings.json"
        with patch.object(platform, "system", return_value="Darwin"):
            setup_actions.install_provider(_META, host="claude-desktop", home=tmp_path)

        assert not settings.exists()

    def test_pipx_subprocess_still_runs_then_block_to_desktop(
        self, tmp_path: Path
    ) -> None:
        """google-ads-official on Desktop (Q1): ``run_install(spec)`` is
        STILL invoked (mocked, returncode 0); the catalog's stdio
        ``{"command","args"}`` block (pipx started through the interpreter)
        is written to ``claude_desktop_config.json`` (NOT settings.json)."""
        from mureo.web import setup_actions

        cfg = _desktop_cfg(tmp_path)
        with (
            patch.object(platform, "system", return_value="Darwin"),
            patch(
                "mureo.providers.installer.run_install",
                return_value=_ok_install(),
            ) as mock_run,
        ):
            result = setup_actions.install_provider(
                _GOOGLE, host="claude-desktop", home=tmp_path
            )

        assert result.status == "ok"
        mock_run.assert_called_once()
        payload = json.loads(cfg.read_text(encoding="utf-8"))
        assert payload["mcpServers"][_GOOGLE]["command"] == sys.executable
        assert payload["mcpServers"][_GOOGLE]["args"][3:5] == ["pipx", "run"]
        assert not (tmp_path / ".claude" / "settings.json").exists()

    def test_pipx_desktop_does_not_call_disable_in_mureo(self, tmp_path: Path) -> None:
        """Q2: on Desktop only the provider block is written — the
        Code-only ``add_provider_and_disable_in_mureo`` is NOT called."""
        from mureo.web import setup_actions

        with (
            patch.object(platform, "system", return_value="Darwin"),
            patch(
                "mureo.providers.installer.run_install",
                return_value=_ok_install(),
            ),
            patch(
                "mureo.providers.mureo_env.add_provider_and_disable_in_mureo"
            ) as mock_disable,
        ):
            setup_actions.install_provider(
                _GOOGLE, host="claude-desktop", home=tmp_path
            )

        mock_disable.assert_not_called()

    def test_pipx_returncode_nonzero_no_config_write(self, tmp_path: Path) -> None:
        """Subprocess first; on non-zero returncode NO config write is
        performed (mirrors Code ordering)."""
        from mureo.web import setup_actions

        cfg = _desktop_cfg(tmp_path)
        bad = InstallResult(returncode=3, stdout="", stderr="x", argv=[])
        with (
            patch.object(platform, "system", return_value="Darwin"),
            patch("mureo.providers.installer.run_install", return_value=bad),
        ):
            result = setup_actions.install_provider(
                _GOOGLE, host="claude-desktop", home=tmp_path
            )

        assert result == ActionResult.failed("install_failed", "install_returncode_3")
        assert not cfg.exists()

    def test_pipx_idempotent_re_add_no_rewrite(self, tmp_path: Path) -> None:
        """A pipx provider already present with an identical block →
        ``noop`` / file bytes unchanged (pipx is the only Desktop path
        that writes the config; hosted_http never does)."""
        from mureo.web import setup_actions

        spec = get_provider(_GOOGLE)
        cfg = _desktop_cfg(tmp_path)
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(
            json.dumps({"mcpServers": {_GOOGLE: dict(spec.mcp_server_config)}}),
            encoding="utf-8",
        )
        before = cfg.read_bytes()

        with (
            patch.object(platform, "system", return_value="Darwin"),
            patch(
                "mureo.providers.installer.run_install",
                return_value=_ok_install(),
            ),
        ):
            result = setup_actions.install_provider(
                _GOOGLE, host="claude-desktop", home=tmp_path
            )

        assert result.status == "noop"
        assert cfg.read_bytes() == before

    def test_corrupt_desktop_config_refused_not_overwritten(
        self, tmp_path: Path
    ) -> None:
        from mureo.web import setup_actions

        cfg = _desktop_cfg(tmp_path)
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text("{ not json", encoding="utf-8")
        before = cfg.read_bytes()

        with (
            patch.object(platform, "system", return_value="Darwin"),
            patch(
                "mureo.providers.installer.run_install",
                return_value=_ok_install(),
            ),
        ):
            result = setup_actions.install_provider(
                _GOOGLE, host="claude-desktop", home=tmp_path
            )

        assert result.status == "error"
        assert cfg.read_bytes() == before

    def test_unknown_provider_desktop_no_fs_write(self, tmp_path: Path) -> None:
        from mureo.web import setup_actions

        cfg = _desktop_cfg(tmp_path)
        with patch.object(platform, "system", return_value="Darwin"):
            result = setup_actions.install_provider(
                "not-a-provider", host="claude-desktop", home=tmp_path
            )

        assert result.status == "error"
        assert (result.code, result.http_status) == ("unknown_provider", 400)
        assert not cfg.exists()

    def test_credentials_json_never_touched(self, tmp_path: Path) -> None:
        from mureo.web import setup_actions

        creds, before = _seed_creds(tmp_path)
        with (
            patch.object(platform, "system", return_value="Darwin"),
            patch(
                "mureo.providers.installer.run_install",
                return_value=_ok_install(),
            ),
        ):
            setup_actions.install_provider(
                _GOOGLE, host="claude-desktop", home=tmp_path
            )

        assert creds.exists()
        assert creds.read_bytes() == before


# ---------------------------------------------------------------------------
# Desktop host — remove (symmetric)
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestRemoveProviderDesktopHost:
    def test_removes_only_that_id_preserving_siblings(self, tmp_path: Path) -> None:
        from mureo.web import setup_actions

        cfg = _desktop_cfg(tmp_path)
        cfg.parent.mkdir(parents=True, exist_ok=True)
        # Use a pipx provider — that is the path that still pops an
        # mcpServers block on Desktop (hosted_http remove instead
        # unsets MUREO_DISABLE_*, covered separately).
        cfg.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        _GOOGLE: {"command": "pipx"},
                        "mureo": {"command": "python"},
                    },
                    "theme": "dark",
                }
            ),
            encoding="utf-8",
        )

        with patch.object(platform, "system", return_value="Darwin"):
            result = setup_actions.remove_provider(
                _GOOGLE, host="claude-desktop", home=tmp_path
            )

        assert result.status == "ok"
        payload = json.loads(cfg.read_text(encoding="utf-8"))
        assert _GOOGLE not in payload["mcpServers"]
        assert payload["mcpServers"]["mureo"] == {"command": "python"}
        assert payload["theme"] == "dark"

    def test_absent_provider_is_noop_not_registered(self, tmp_path: Path) -> None:
        from mureo.web import setup_actions

        cfg = _desktop_cfg(tmp_path)
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(
            json.dumps({"mcpServers": {"mureo": {"command": "x"}}}),
            encoding="utf-8",
        )
        before = cfg.read_bytes()

        with patch.object(platform, "system", return_value="Darwin"):
            result = setup_actions.remove_provider(
                _META, host="claude-desktop", home=tmp_path
            )

        assert result.status == "noop"
        assert result.detail == "not_registered"
        assert cfg.read_bytes() == before

    def test_missing_config_file_is_noop_not_registered(self, tmp_path: Path) -> None:
        from mureo.web import setup_actions

        cfg = _desktop_cfg(tmp_path)
        with patch.object(platform, "system", return_value="Darwin"):
            result = setup_actions.remove_provider(
                _META, host="claude-desktop", home=tmp_path
            )

        assert result.status == "noop"
        assert result.detail == "not_registered"
        assert not cfg.exists()

    def test_remove_desktop_does_not_call_code_remover(self, tmp_path: Path) -> None:
        from mureo.web import setup_actions

        cfg = _desktop_cfg(tmp_path)
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(
            json.dumps({"mcpServers": {_META: _META_BLOCK}}),
            encoding="utf-8",
        )
        with (
            patch.object(platform, "system", return_value="Darwin"),
            patch(
                "mureo.providers.config_writer." "remove_provider_from_claude_settings"
            ) as mock_code_remove,
        ):
            setup_actions.remove_provider(_META, host="claude-desktop", home=tmp_path)

        mock_code_remove.assert_not_called()

    def test_remove_credentials_json_never_touched(self, tmp_path: Path) -> None:
        from mureo.web import setup_actions

        creds, before = _seed_creds(tmp_path)
        cfg = _desktop_cfg(tmp_path)
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(
            json.dumps({"mcpServers": {_META: _META_BLOCK}}),
            encoding="utf-8",
        )
        with patch.object(platform, "system", return_value="Darwin"):
            setup_actions.remove_provider(_META, host="claude-desktop", home=tmp_path)

        assert creds.read_bytes() == before

    def test_unknown_provider_desktop_remove_errors(self, tmp_path: Path) -> None:
        from mureo.web import setup_actions

        with patch.object(platform, "system", return_value="Darwin"):
            result = setup_actions.remove_provider(
                "not-a-provider", host="claude-desktop", home=tmp_path
            )

        assert result.status == "error"
        assert (result.code, result.http_status) == ("unknown_provider", 400)


@pytest.mark.unit
class TestRemoveProviderCodeHostUnchanged:
    def test_default_host_uses_code_remover(self, tmp_path: Path) -> None:
        """Regression guard: default host still delegates to
        ``remove_provider_from_claude_settings`` exactly as today."""
        from mureo.web import setup_actions

        with patch(
            "mureo.providers.config_writer." "remove_provider_from_claude_settings",
            return_value=MagicMock(changed=True),
        ) as mock_code_remove:
            result = setup_actions.remove_provider(_META)

        assert result.status == "ok"
        mock_code_remove.assert_called_once_with(_META)


# ---------------------------------------------------------------------------
# Integration-style (still unit, FS-mocked): writer/detector path agreement
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestStatusCollectorPathAgreement:
    def test_desktop_install_reflected_in_collect_status(self, tmp_path: Path) -> None:
        """After ``install_provider(host="claude-desktop")``,
        ``collect_status("claude-desktop", home=...)`` reports the
        provider installed — proves the writer and the (unmodified)
        detector resolve the SAME Desktop config path."""
        from mureo.web import setup_actions
        from mureo.web.status_collector import collect_status

        with (
            patch.object(platform, "system", return_value="Darwin"),
            patch(
                "mureo.providers.installer.run_install",
                return_value=_ok_install(),
            ),
        ):
            setup_actions.install_provider(
                _GOOGLE, host="claude-desktop", home=tmp_path
            )
            snapshot = collect_status("claude-desktop", home=tmp_path)

        assert snapshot.providers_installed.get(_GOOGLE) is True


# ---------------------------------------------------------------------------
# hosted_http on Claude Desktop = manual Connectors only
#
# A remote MCP cannot be wired into Claude Desktop via the config file:
# Desktop rejects the native {"type":"http","url":...} shape, and the
# mcp-remote stdio bridge fails on servers without OAuth Dynamic Client
# Registration (Meta's hosted Ads MCP returns
# "InvalidClientMetadataError: Dynamic registration is not available").
# The only working path is the user adding it via Claude Desktop →
# Settings → Connectors → Add custom connector. So hosted_http + Desktop
# returns ``manual_required`` and writes NOTHING. Code host is unchanged
# (native http block); pipx/npm Desktop is unchanged (their stdio block).
# ---------------------------------------------------------------------------


_META_HTTP_BLOCK = {"type": "http", "url": "https://mcp.facebook.com/ads"}


@pytest.mark.unit
class TestHostedHttpDesktopManualRequired:
    def test_hosted_http_desktop_returns_manual_required(self, tmp_path: Path) -> None:
        """meta-ads-official on Desktop: result is ``manual_required``
        (the user must add it via Settings → Connectors); NO subprocess,
        NO config file written or created."""
        from mureo.web import setup_actions

        cfg = _desktop_cfg(tmp_path)
        with (
            patch.object(platform, "system", return_value="Darwin"),
            patch(
                "subprocess.run",
                side_effect=AssertionError("no subprocess on hosted_http"),
            ),
        ):
            result = setup_actions.install_provider(
                _META, host="claude-desktop", home=tmp_path
            )

        assert result.status == "manual_required"
        assert result.detail == _META
        assert not cfg.exists()

    def test_hosted_http_desktop_no_mcp_remote_anywhere(self, tmp_path: Path) -> None:
        """Hard guard: the abandoned mcp-remote bridge must NEVER be
        written for a hosted_http provider on Desktop."""
        from mureo.web import setup_actions

        cfg = _desktop_cfg(tmp_path)
        with patch.object(platform, "system", return_value="Darwin"):
            setup_actions.install_provider(_META, host="claude-desktop", home=tmp_path)

        assert not cfg.exists()

    def test_code_host_hosted_http_not_registered_manual_required(
        self, tmp_path: Path
    ) -> None:
        """meta-ads-official on Claude Code: Meta's hosted MCP has no
        OAuth dynamic client registration, so `/mcp` → Authenticate
        fails ("redirect_uris are not registered for this client"). It
        therefore CANNOT be a usable user-scope server — mureo does NOT
        register it into ~/.claude.json. Status is ``manual_required``
        (the UI shows the Claude.ai connector steps); native is NOT
        auto-disabled (nothing registered/verified — no-strand)."""
        from mureo.web import setup_actions

        with (
            patch(
                "mureo.providers.installer.run_install",
                return_value=_ok_install(),
            ),
            patch(
                "mureo.providers.config_writer.add_provider_to_claude_settings",
                side_effect=AssertionError(
                    "must NOT register hosted MCP locally on Claude Code"
                ),
            ),
            patch(
                "mureo.providers.mureo_env.add_provider_and_disable_in_mureo",
                side_effect=AssertionError("no native auto-disable"),
            ),
        ):
            result = setup_actions.install_provider(
                _META, host="claude-code", home=tmp_path
            )

        assert result.status == "manual_required"
        assert result.detail == _META

    def test_pipx_provider_desktop_block_unchanged(self, tmp_path: Path) -> None:
        """pipx providers on Desktop keep their stdio
        ``{"command","args"}`` block (the manual-required short-circuit is
        gated on ``hosted_http`` only)."""
        from mureo.web import setup_actions

        expected = _unfreeze(get_provider(_GOOGLE).mcp_server_config)
        cfg = _desktop_cfg(tmp_path)
        with (
            patch.object(platform, "system", return_value="Darwin"),
            patch(
                "mureo.providers.installer.run_install",
                return_value=_ok_install(),
            ),
        ):
            setup_actions.install_provider(
                _GOOGLE, host="claude-desktop", home=tmp_path
            )

        block = json.loads(cfg.read_text(encoding="utf-8"))["mcpServers"][_GOOGLE]
        assert block == expected
        assert block["command"] == sys.executable
        assert "mcp-remote" not in json.dumps(block)

    def test_hosted_http_desktop_skips_subprocess(self, tmp_path: Path) -> None:
        """``run_install`` is NEVER invoked for the hosted provider on
        Desktop (short-circuited before the subprocess branch)."""
        from mureo.web import setup_actions

        with (
            patch.object(platform, "system", return_value="Darwin"),
            patch("mureo.providers.installer.run_install") as mock_run,
        ):
            setup_actions.install_provider(_META, host="claude-desktop", home=tmp_path)

        mock_run.assert_not_called()

    def test_remove_hosted_http_desktop_clean_tree_is_noop(
        self, tmp_path: Path
    ) -> None:
        """On Desktop the Meta MCP block is never written by mureo
        (manual Connectors), so removing it on a tree with no
        MUREO_DISABLE_META_ADS env is a noop not_registered. The
        env-unset behaviour when it IS set is covered by
        TestHostedHttpDesktopDisablesMureoTools."""
        from mureo.web import setup_actions

        cfg = _desktop_cfg(tmp_path)
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(
            json.dumps({"mcpServers": {"mureo": {"command": "python"}}}),
            encoding="utf-8",
        )
        with patch.object(platform, "system", return_value="Darwin"):
            removed = setup_actions.remove_provider(
                _META, host="claude-desktop", home=tmp_path
            )

        assert removed.status == "noop"
        assert removed.detail == "not_registered"

    def test_credentials_json_never_touched_install_and_remove(
        self, tmp_path: Path
    ) -> None:
        from mureo.web import setup_actions

        creds, before = _seed_creds(tmp_path)
        with patch.object(platform, "system", return_value="Darwin"):
            setup_actions.install_provider(_META, host="claude-desktop", home=tmp_path)
            setup_actions.remove_provider(_META, host="claude-desktop", home=tmp_path)

        assert creds.exists()
        assert creds.read_bytes() == before


# ---------------------------------------------------------------------------
# _desktop_block_for(spec) -> Mapping[str, Any]
#
# hosted_http never reaches this helper (short-circuited to
# manual_required). It returns the catalog block verbatim for the
# stdio-shaped pipx/npm specs that DO write the Desktop config.
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestHostedHttpDesktopDisablesMureoTools:
    """Official Meta on Desktop: the Meta MCP block is NOT written
    (manual Connectors), and mureo-native Meta is NOT auto-disabled —
    the official path only works once the user completes the manual
    Connectors setup, so disabling native first would strand them with
    zero Meta capability. Consistent with the Code/CLI hosted_http
    behaviour. ``remove`` still unsets a stale MUREO_DISABLE_<P> as a
    migration self-heal for users who installed under the old logic."""

    def _seed_mureo_block(self, tmp_path: Path, extra=None) -> Path:
        cfg = _desktop_cfg(tmp_path)
        cfg.parent.mkdir(parents=True, exist_ok=True)
        servers = {"mureo": {"command": "python", "args": ["-m", "mureo.mcp"]}}
        if extra:
            servers.update(extra)
        cfg.write_text(
            json.dumps({"mcpServers": servers, "theme": "dark"}),
            encoding="utf-8",
        )
        return cfg

    def test_install_does_not_disable_native_or_write_block(
        self, tmp_path: Path
    ) -> None:
        from mureo.web import setup_actions

        cfg = self._seed_mureo_block(tmp_path, extra={"other": {"command": "node"}})
        with patch.object(platform, "system", return_value="Darwin"):
            result = setup_actions.install_provider(
                _META, host="claude-desktop", home=tmp_path
            )

        assert result.status == "manual_required"
        payload = json.loads(cfg.read_text(encoding="utf-8"))
        # mureo-native Meta is NOT auto-disabled (the reported regression).
        assert "MUREO_DISABLE_META_ADS" not in payload["mcpServers"]["mureo"].get(
            "env", {}
        )
        # mureo block + other server + top-level key untouched.
        assert payload["mcpServers"]["mureo"]["command"] == "python"
        assert payload["mcpServers"]["mureo"]["args"] == ["-m", "mureo.mcp"]
        assert payload["mcpServers"]["other"] == {"command": "node"}
        assert payload["theme"] == "dark"
        # The Meta MCP block itself is NOT written (manual Connectors).
        assert _META not in payload["mcpServers"]

    def test_install_no_mureo_block_is_noop_still_manual_required(
        self, tmp_path: Path
    ) -> None:
        """No mureo block yet (basic setup skipped): disable-env is a
        best-effort no-op; the result is still manual_required and the
        file is not corrupted."""
        from mureo.web import setup_actions

        cfg = _desktop_cfg(tmp_path)
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
        with patch.object(platform, "system", return_value="Darwin"):
            result = setup_actions.install_provider(
                _META, host="claude-desktop", home=tmp_path
            )

        assert result.status == "manual_required"
        payload = json.loads(cfg.read_text(encoding="utf-8"))
        assert "mureo" not in payload["mcpServers"]

    def test_remove_self_heals_stale_disable_meta_env(self, tmp_path: Path) -> None:
        """Migration self-heal: a user who installed Meta-official under
        the OLD logic has MUREO_DISABLE_META_ADS=1 stuck on their mureo
        block (native stranded). ``remove`` must unset it and report
        ``ok`` so native Meta comes back."""
        from mureo.web import setup_actions

        cfg = self._seed_mureo_block(
            tmp_path,
            extra={
                "mureo": {
                    "command": "python",
                    "args": ["-m", "mureo.mcp"],
                    "env": {"MUREO_DISABLE_META_ADS": "1"},
                }
            },
        )
        with patch.object(platform, "system", return_value="Darwin"):
            removed = setup_actions.remove_provider(
                _META, host="claude-desktop", home=tmp_path
            )

        assert removed.status == "ok"
        payload = json.loads(cfg.read_text(encoding="utf-8"))
        env = payload["mcpServers"]["mureo"].get("env", {})
        assert "MUREO_DISABLE_META_ADS" not in env
        # mureo block otherwise intact.
        assert payload["mcpServers"]["mureo"]["command"] == "python"

    def test_remove_when_not_set_is_noop(self, tmp_path: Path) -> None:
        from mureo.web import setup_actions

        self._seed_mureo_block(tmp_path)
        with patch.object(platform, "system", return_value="Darwin"):
            removed = setup_actions.remove_provider(
                _META, host="claude-desktop", home=tmp_path
            )
        assert removed.status == "noop"
        assert removed.detail == "not_registered"

    def test_malformed_env_refused_not_overwritten(self, tmp_path: Path) -> None:
        """A truthy non-dict ``mcpServers.mureo.env`` is a corrupt
        config: set_mureo_disable_env_desktop must raise
        DesktopConfigCorruptError (not a bare ValueError) without
        rewriting the file. Surfaced via the install best-effort log;
        the user still gets manual_required and the file is intact."""
        from mureo.desktop_installer import DesktopConfigCorruptError
        from mureo.web import desktop_mcp, setup_actions

        cfg = _desktop_cfg(tmp_path)
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(
            json.dumps({"mcpServers": {"mureo": {"command": "python", "env": "x"}}}),
            encoding="utf-8",
        )
        before = cfg.read_bytes()

        with pytest.raises(DesktopConfigCorruptError):
            desktop_mcp.set_mureo_disable_env_desktop(cfg, "MUREO_DISABLE_META_ADS")
        assert cfg.read_bytes() == before

        # install still degrades gracefully to manual_required.
        with patch.object(platform, "system", return_value="Darwin"):
            result = setup_actions.install_provider(
                _META, host="claude-desktop", home=tmp_path
            )
        assert result.status == "manual_required"
        assert cfg.read_bytes() == before

    def test_credentials_json_never_touched(self, tmp_path: Path) -> None:
        from mureo.web import setup_actions

        self._seed_mureo_block(tmp_path)
        creds, before = _seed_creds(tmp_path)
        with patch.object(platform, "system", return_value="Darwin"):
            setup_actions.install_provider(_META, host="claude-desktop", home=tmp_path)
            setup_actions.remove_provider(_META, host="claude-desktop", home=tmp_path)
        assert creds.exists()
        assert creds.read_bytes() == before


@pytest.mark.unit
class TestDesktopBlockForHelper:
    def test_helper_exists(self) -> None:
        from mureo.web import setup_actions

        assert hasattr(setup_actions, "_desktop_block_for")

    def test_pipx_spec_returned_verbatim(self) -> None:
        from mureo.web import setup_actions

        spec = get_provider(_GOOGLE)
        expected = _unfreeze(spec.mcp_server_config)
        block = setup_actions._desktop_block_for(spec)
        assert _unfreeze(block) == expected

    def test_ga4_spec_returned_verbatim(self) -> None:
        from mureo.web import setup_actions

        spec = get_provider("ga4-official")
        expected = _unfreeze(spec.mcp_server_config)
        block = setup_actions._desktop_block_for(spec)
        assert _unfreeze(block) == expected


@pytest.mark.unit
class TestConfirmHostedProvider:
    """`confirm_hosted_provider` disables mureo-native tools ONLY after
    the official hosted connector is verified Connected (closes the
    post-setup coexistence gap without ever stranding the user)."""

    def _seed(self, tmp_path: Path, env=None) -> Path:
        cfg = tmp_path / ".claude.json"
        mureo = {"command": "python", "args": ["-m", "mureo.mcp"]}
        if env is not None:
            mureo["env"] = env
        cfg.write_text(json.dumps({"mcpServers": {"mureo": mureo}}), encoding="utf-8")
        return cfg

    def test_unknown_provider_errors(self, tmp_path: Path) -> None:
        from mureo.web import setup_actions

        r = setup_actions.confirm_hosted_provider("nope")
        assert r.status == "error"
        assert (r.code, r.http_status) == ("unknown_provider", 400)

    def test_non_hosted_rejected(self, tmp_path: Path) -> None:
        from mureo.web import setup_actions

        r = setup_actions.confirm_hosted_provider(_GOOGLE)
        assert r.status == "error"
        assert (r.code, r.http_status) == ("not_hosted", 400)

    def _conn(self, monkeypatch: pytest.MonkeyPatch, value: str) -> None:
        """Patch the tri-state connectivity probe (the new API)."""
        monkeypatch.setattr(
            "mureo.providers.config_writer.hosted_provider_connectivity",
            lambda spec: value,
        )

    def test_not_connected_does_not_disable(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mureo.web import setup_actions

        cfg = self._seed(tmp_path)
        monkeypatch.setattr("mureo.providers.config_writer.Path.home", lambda: tmp_path)
        self._conn(monkeypatch, "not_connected")
        r = setup_actions.confirm_hosted_provider(_META)
        assert r.status == "not_connected"
        payload = json.loads(cfg.read_text(encoding="utf-8"))
        assert "env" not in payload["mcpServers"]["mureo"]

    def test_unknown_without_affirm_is_unverifiable_not_disabled(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No Claude Code CLI / timeout ⇒ 'unverifiable', NOT
        'not_connected', and native stays on (no stranding)."""
        from mureo.web import setup_actions

        cfg = self._seed(tmp_path)
        monkeypatch.setattr("mureo.providers.config_writer.Path.home", lambda: tmp_path)
        self._conn(monkeypatch, "unknown")
        r = setup_actions.confirm_hosted_provider(_META)
        assert r.status == "unverifiable"
        assert r.detail == _META
        payload = json.loads(cfg.read_text(encoding="utf-8"))
        assert "env" not in payload["mcpServers"]["mureo"]

    def test_unknown_with_affirm_disables_native(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Explicit user affirmation substitutes for auto-verification
        on the unverifiable path (no-strand by deliberate consent)."""
        from mureo.web import setup_actions

        cfg = self._seed(tmp_path)
        monkeypatch.setattr("mureo.providers.config_writer.Path.home", lambda: tmp_path)
        self._conn(monkeypatch, "unknown")
        r = setup_actions.confirm_hosted_provider(_META, affirm=True)
        assert r.status == "ok"
        payload = json.loads(cfg.read_text(encoding="utf-8"))
        assert payload["mcpServers"]["mureo"]["env"]["MUREO_DISABLE_META_ADS"] == "1"

    def test_connected_disables_native(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mureo.web import setup_actions

        cfg = self._seed(tmp_path)
        monkeypatch.setattr("mureo.providers.config_writer.Path.home", lambda: tmp_path)
        self._conn(monkeypatch, "connected")
        r = setup_actions.confirm_hosted_provider(_META)
        assert r.status == "ok"
        payload = json.loads(cfg.read_text(encoding="utf-8"))
        assert payload["mcpServers"]["mureo"]["env"]["MUREO_DISABLE_META_ADS"] == "1"

    def test_connected_already_disabled_is_noop(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mureo.web import setup_actions

        self._seed(tmp_path, env={"MUREO_DISABLE_META_ADS": "1"})
        monkeypatch.setattr("mureo.providers.config_writer.Path.home", lambda: tmp_path)
        self._conn(monkeypatch, "connected")
        r = setup_actions.confirm_hosted_provider(_META)
        assert r.status == "noop"

    def test_connected_no_mureo_block_reports_setup_needed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mureo.web import setup_actions

        monkeypatch.setattr("mureo.providers.config_writer.Path.home", lambda: tmp_path)
        self._conn(monkeypatch, "connected")
        r = setup_actions.confirm_hosted_provider(_META)
        assert r.status == "error"
        assert (r.code, r.http_status) == ("no_mureo_block", 400)

    def test_desktop_host_without_affirm_is_manual(self, tmp_path: Path) -> None:
        from mureo.web import setup_actions

        r = setup_actions.confirm_hosted_provider(
            _META, host="claude-desktop", home=tmp_path
        )
        assert r.status == "manual"
        assert r.detail == _META

    def test_desktop_host_with_affirm_disables_native(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Desktop can't be auto-verified; an explicit affirmation
        applies the switch via the Desktop config writer."""
        from mureo.web import setup_actions

        calls: dict[str, object] = {}

        def fake_desktop(path: object, env_var: str) -> bool:
            calls["path"] = path
            calls["env_var"] = env_var
            return True

        monkeypatch.setattr(
            "mureo.web.setup_actions.set_mureo_disable_env_desktop", fake_desktop
        )
        r = setup_actions.confirm_hosted_provider(
            _META, host="claude-desktop", home=tmp_path, affirm=True
        )
        assert r.status == "ok"
        assert calls["env_var"] == "MUREO_DISABLE_META_ADS"


@pytest.mark.unit
class TestHostedProviderStatus:
    """`hosted_provider_status` reports the account-level Connector
    Connected state for hosted_http providers (mureo never registers
    them, so the file-parse status always says ✗ — this drives the
    dashboard's ✓ once the user finishes the browser Connector setup)."""

    def test_returns_connected_true(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from mureo.web import setup_actions

        monkeypatch.setattr(
            "mureo.providers.config_writer.is_hosted_provider_connected",
            lambda spec, host="claude-code": True,
        )
        assert setup_actions.hosted_provider_status() == {
            "meta-ads-official": True,
            "tiktok-ads-official": True,
        }

    def test_returns_connected_false(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from mureo.web import setup_actions

        monkeypatch.setattr(
            "mureo.providers.config_writer.is_hosted_provider_connected",
            lambda spec, host="claude-code": False,
        )
        assert setup_actions.hosted_provider_status() == {
            "meta-ads-official": False,
            "tiktok-ads-official": False,
        }

    def test_never_raises_returns_empty_on_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mureo.web import setup_actions

        def _boom() -> Any:
            raise RuntimeError("catalog blew up")

        monkeypatch.setattr("mureo.providers.catalog.get_catalog", _boom)
        assert setup_actions.hosted_provider_status() == {}

    @pytest.mark.parametrize(
        "host", ["claude-code", "claude-desktop", "codex"], ids=lambda h: h
    )
    def test_host_is_passed_to_the_probe(
        self, monkeypatch: pytest.MonkeyPatch, host: str
    ) -> None:
        from mureo.web import setup_actions

        seen: list[tuple[str, str]] = []

        def _probe(spec: Any, host: str = "claude-code") -> bool:
            seen.append((spec.id, host))
            return host == "codex" and spec.id == "tiktok-ads-official"

        monkeypatch.setattr(
            "mureo.providers.config_writer.is_hosted_provider_connected", _probe
        )
        result = setup_actions.hosted_provider_status(host)
        assert sorted(seen) == [
            ("meta-ads-official", host),
            ("tiktok-ads-official", host),
        ]
        assert result == {
            "meta-ads-official": False,
            "tiktok-ads-official": host == "codex",
        }

    def test_codex_reads_meta_false_when_codex_has_no_meta_entry(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """On Codex the probe is ``codex mcp list --json``: Meta is never
        registered there, so it reads ``False`` while TikTok can be ✓."""
        import json
        from types import SimpleNamespace

        from mureo.web import setup_actions

        listing = json.dumps(
            [
                {
                    "name": "tiktok-ads",
                    "enabled": True,
                    "transport": {
                        "type": "streamable_http",
                        "url": (
                            "https://business-api.tiktok.com/open_mcp/"
                            "tt-ads-mcp-layer"
                        ),
                    },
                    "auth_status": "o_auth",
                }
            ]
        )
        monkeypatch.setattr(
            "mureo.providers.config_writer.shutil.which",
            lambda name: f"/usr/bin/{name}",
        )
        monkeypatch.setattr(
            "mureo.providers.config_writer.subprocess.run",
            lambda argv, **_: SimpleNamespace(returncode=0, stdout=listing, stderr=""),
        )
        assert setup_actions.hosted_provider_status("codex") == {
            "meta-ads-official": False,
            "tiktok-ads-official": True,
        }
