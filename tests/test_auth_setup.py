"""Tests for the Google Ads OAuth flow and setup wizard.

The callback server and its state check, account listing, the setup flow,
credential saving, MCP config and credential-guard installation, and
account selection.
"""

from __future__ import annotations

import dataclasses
import http.client
import json
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mureo import credential_guard
from mureo.auth import GoogleAdsCredentials
from mureo.core.ga4_adc import ADC_SUFFIX
from mureo.core.runtime_context import (
    default_runtime_context,
    reset_runtime_context,
)
from mureo.launch_args import LEGACY_MCP_SERVER_ARGS, mcp_server_args
from tests.test_auth_setup_meta import _route_get

if TYPE_CHECKING:
    from collections.abc import Iterator

# Windows test shim: `simple_term_menu` imports Unix-only `termios` and
# raises NotImplementedError at import on Windows, so even
# `patch("simple_term_menu.TerminalMenu", ...)` cannot resolve its
# target there. These tests exercise the arrow-menu and the
# numeric-input *fallback*; on a real Windows runtime the fallback is
# what executes (production's widened `except (ImportError,
# NotImplementedError)`), so installing a minimal stub here only lets
# the existing patch-based tests run on Windows — it does NOT fake
# product behaviour (production never sees this stub on real Windows;
# it genuinely has no simple_term_menu and falls back).
if sys.platform == "win32":  # pragma: no cover - Windows CI only
    import types as _types

    try:  # real package present? (won't be on Windows, but be safe)
        import simple_term_menu as _stm_real  # noqa: F401
    except (ImportError, NotImplementedError):
        _stm_stub = _types.ModuleType("simple_term_menu")

        class _StubTerminalMenu:  # patched per-test; never truly used
            def __init__(self, *a: object, **k: object) -> None: ...

            def show(self) -> None:
                return None

        _stm_stub.TerminalMenu = _StubTerminalMenu  # type: ignore[attr-defined]
        sys.modules["simple_term_menu"] = _stm_stub


# ---------------------------------------------------------------------------
# 1. The local server receives the callback (kept for Meta Ads)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_oauth_callback_server() -> None:
    """The local HTTP server receives the OAuth callback."""
    from mureo.auth_setup import OAuthCallbackServer

    server = OAuthCallbackServer(port=0)  # auto-select a free port
    actual_port = server.server.server_address[1]

    # Start the server in the background.
    server_thread = threading.Thread(target=server.wait_for_callback, daemon=True)
    server_thread.start()

    # Send the callback request.
    time.sleep(0.1)  # wait for the server to start
    conn = http.client.HTTPConnection("localhost", actual_port)
    conn.request("GET", "/callback?code=test-auth-code-123")
    response = conn.getresponse()
    conn.close()

    assert response.status == 200
    assert server.authorization_code == "test-auth-code-123"


@pytest.mark.unit
def test_oauth_callback_server_error() -> None:
    """When the OAuth callback returns an error parameter."""
    from mureo.auth_setup import OAuthCallbackServer

    server = OAuthCallbackServer(port=0)
    actual_port = server.server.server_address[1]

    server_thread = threading.Thread(target=server.wait_for_callback, daemon=True)
    server_thread.start()

    time.sleep(0.1)
    conn = http.client.HTTPConnection("localhost", actual_port)
    conn.request("GET", "/callback?error=access_denied")
    response = conn.getresponse()
    conn.close()

    assert response.status == 200
    assert server.authorization_code is None
    assert server.error == "access_denied"


# ---------------------------------------------------------------------------
# 4. credentials.json — new save
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_save_credentials_new(tmp_path: Path) -> None:
    """A new credentials.json is saved correctly."""
    from mureo.auth_setup import save_credentials

    cred_path = tmp_path / "credentials.json"

    google_creds = GoogleAdsCredentials(
        developer_token="dev-tok",
        client_id="cid",
        client_secret="csec",
        refresh_token="rtok",
        login_customer_id="1234567890",
    )

    save_credentials(
        path=cred_path,
        google=google_creds,
        customer_id="1234567890",
    )

    assert cred_path.exists()
    data = json.loads(cred_path.read_text(encoding="utf-8"))
    assert data["google_ads"]["developer_token"] == "dev-tok"
    assert data["google_ads"]["client_id"] == "cid"
    assert data["google_ads"]["client_secret"] == "csec"
    assert data["google_ads"]["refresh_token"] == "rtok"
    assert data["google_ads"]["login_customer_id"] == "1234567890"


# ---------------------------------------------------------------------------
# 5. credentials.json — merge save with existing data
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_save_credentials_merge(tmp_path: Path) -> None:
    """Existing credentials.json is merged and saved."""
    from mureo.auth_setup import save_credentials

    cred_path = tmp_path / "credentials.json"

    # Pre-save existing Meta Ads credentials.
    existing = {
        "meta_ads": {
            "access_token": "existing-meta-token",
            "app_id": "existing-app-id",
        }
    }
    cred_path.write_text(json.dumps(existing), encoding="utf-8")

    # Add Google Ads credentials.
    google_creds = GoogleAdsCredentials(
        developer_token="dev-tok",
        client_id="cid",
        client_secret="csec",
        refresh_token="rtok",
    )

    save_credentials(path=cred_path, google=google_creds)

    data = json.loads(cred_path.read_text(encoding="utf-8"))
    # Google Ads is added.
    assert data["google_ads"]["developer_token"] == "dev-tok"
    # Meta Ads is preserved.
    assert data["meta_ads"]["access_token"] == "existing-meta-token"


# ---------------------------------------------------------------------------
# 6. Create the directory if it does not exist
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_save_credentials_creates_directory(tmp_path: Path) -> None:
    """The ~/.mureo/ directory is auto-created when it does not exist."""
    from mureo.auth_setup import save_credentials

    nested_path = tmp_path / "nonexistent" / "dir" / "credentials.json"

    google_creds = GoogleAdsCredentials(
        developer_token="dev-tok",
        client_id="cid",
        client_secret="csec",
        refresh_token="rtok",
    )

    save_credentials(path=nested_path, google=google_creds)

    assert nested_path.exists()
    data = json.loads(nested_path.read_text(encoding="utf-8"))
    assert data["google_ads"]["developer_token"] == "dev-tok"


# ---------------------------------------------------------------------------
# 6b. credentials.json — fail closed on a malformed existing file (#276)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_save_credentials_malformed_raises_and_preserves(tmp_path: Path) -> None:
    """A corrupt credentials.json must NOT be silently reset to ``{}``.

    The old code did ``existing = {}`` on JSONDecodeError, so the next save
    erased every other provider's auth. It now refuses (ConfigWriteError) and
    leaves the corrupt file untouched for the user to repair.
    """
    from mureo.auth_setup import save_credentials
    from mureo.providers.config_writer import ConfigWriteError

    cred_path = tmp_path / "credentials.json"
    corrupt = '{"meta_ads": {"access_token": "keep-me"},,,'
    cred_path.write_text(corrupt, encoding="utf-8")

    google_creds = GoogleAdsCredentials(
        developer_token="dev-tok",
        client_id="cid",
        client_secret="csec",
        refresh_token="rtok",
    )

    with pytest.raises(ConfigWriteError):
        save_credentials(path=cred_path, google=google_creds)

    assert cred_path.read_text(encoding="utf-8") == corrupt


@pytest.mark.unit
def test_save_credentials_backs_up_before_overwrite(tmp_path: Path) -> None:
    """A ``.bak`` of the prior good file is kept before the merge write."""
    from mureo.auth_setup import save_credentials

    cred_path = tmp_path / "credentials.json"
    cred_path.write_text(
        json.dumps({"meta_ads": {"access_token": "existing-meta-token"}}),
        encoding="utf-8",
    )

    google_creds = GoogleAdsCredentials(
        developer_token="dev-tok",
        client_id="cid",
        client_secret="csec",
        refresh_token="rtok",
    )
    save_credentials(path=cred_path, google=google_creds)

    data = json.loads(cred_path.read_text(encoding="utf-8"))
    assert data["google_ads"]["developer_token"] == "dev-tok"
    assert data["meta_ads"]["access_token"] == "existing-meta-token"

    backup = tmp_path / "credentials.json.bak"
    assert backup.exists()
    assert json.loads(backup.read_text(encoding="utf-8")) == {
        "meta_ads": {"access_token": "existing-meta-token"}
    }


# ---------------------------------------------------------------------------
# 7. List accounts (API mocked)
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.asyncio
async def test_list_accessible_accounts() -> None:
    """Can list accessible accounts via the Google Ads API."""
    from mureo.auth_setup import list_accessible_accounts

    creds = GoogleAdsCredentials(
        developer_token="dev-tok",
        client_id="cid",
        client_secret="csec",
        refresh_token="rtok",
    )

    # Mock direct calls into the Google Ads SDK.
    mock_ga_client = MagicMock()

    # CustomerService (used for listing accounts).
    mock_customer_service = MagicMock()
    mock_response = MagicMock()
    mock_response.resource_names = [
        "customers/1234567890",
        "customers/9876543210",
    ]
    mock_customer_service.list_accessible_customers.return_value = mock_response

    # GoogleAdsService (used for fetching account names).
    # Both are non-manager accounts.
    mock_ga_service = MagicMock()
    mock_row_1 = MagicMock()
    mock_row_1.customer.descriptive_name = "テストアカウント1"
    mock_row_1.customer.manager = False
    mock_row_2 = MagicMock()
    mock_row_2.customer.descriptive_name = "テストアカウント2"
    mock_row_2.customer.manager = False
    mock_ga_service.search.side_effect = [[mock_row_1], [mock_row_2]]

    def _get_service(name: str) -> MagicMock:
        if name == "CustomerService":
            return mock_customer_service
        return mock_ga_service

    mock_ga_client.get_service.side_effect = _get_service

    with patch(
        "google.ads.googleads.client.GoogleAdsClient", return_value=mock_ga_client
    ):
        accounts = await list_accessible_accounts(creds)

    assert len(accounts) == 2
    assert accounts[0]["id"] == "1234567890"
    assert accounts[0]["name"] == "テストアカウント1"
    assert accounts[0]["is_manager"] is False
    assert accounts[0]["parent_id"] is None
    assert accounts[1]["id"] == "9876543210"
    assert accounts[1]["name"] == "テストアカウント2"
    assert accounts[1]["is_manager"] is False
    assert accounts[1]["parent_id"] is None


@pytest.mark.unit
@pytest.mark.asyncio
async def test_list_accessible_accounts_traverses_mcc_children() -> None:
    """Can also enumerate child accounts under an MCC."""
    from mureo.auth_setup import list_accessible_accounts

    creds = GoogleAdsCredentials(
        developer_token="dev-tok",
        client_id="cid",
        client_secret="csec",
        refresh_token="rtok",
    )

    mock_ga_client = MagicMock()

    # listAccessibleCustomers returns only the MCC.
    mock_customer_service = MagicMock()
    mock_response = MagicMock()
    mock_response.resource_names = ["customers/1111111111"]
    mock_customer_service.list_accessible_customers.return_value = mock_response

    # 1st search: MCC info.
    mcc_row = MagicMock()
    mcc_row.customer.descriptive_name = "親MCC"
    mcc_row.customer.manager = True

    # 2nd search: the two child accounts under the MCC.
    child_row_1 = MagicMock()
    child_row_1.customer_client.id = 2222222222
    child_row_1.customer_client.descriptive_name = "子アカウントA"
    child_row_1.customer_client.manager = False
    child_row_2 = MagicMock()
    child_row_2.customer_client.id = 3333333333
    child_row_2.customer_client.descriptive_name = "子アカウントB"
    child_row_2.customer_client.manager = False

    mock_ga_service = MagicMock()
    mock_ga_service.search.side_effect = [
        [mcc_row],
        [child_row_1, child_row_2],
    ]

    def _get_service(name: str) -> MagicMock:
        if name == "CustomerService":
            return mock_customer_service
        return mock_ga_service

    mock_ga_client.get_service.side_effect = _get_service

    with patch(
        "google.ads.googleads.client.GoogleAdsClient", return_value=mock_ga_client
    ):
        accounts = await list_accessible_accounts(creds)

    assert len(accounts) == 3
    # Parent MCC
    assert accounts[0]["id"] == "1111111111"
    assert accounts[0]["name"] == "親MCC"
    assert accounts[0]["is_manager"] is True
    assert accounts[0]["parent_id"] is None
    # Child account A (parent_id = MCC).
    assert accounts[1]["id"] == "2222222222"
    assert accounts[1]["name"] == "子アカウントA"
    assert accounts[1]["is_manager"] is False
    assert accounts[1]["parent_id"] == "1111111111"
    # Child account B.
    assert accounts[2]["id"] == "3333333333"
    assert accounts[2]["name"] == "子アカウントB"
    assert accounts[2]["is_manager"] is False
    assert accounts[2]["parent_id"] == "1111111111"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_list_accessible_accounts_empty() -> None:
    """Returns an empty list when no accounts are accessible."""
    from mureo.auth_setup import list_accessible_accounts

    creds = GoogleAdsCredentials(
        developer_token="dev-tok",
        client_id="cid",
        client_secret="csec",
        refresh_token="rtok",
    )

    mock_ga_client = MagicMock()
    mock_customer_service = MagicMock()
    mock_response = MagicMock()
    mock_response.resource_names = []
    mock_customer_service.list_accessible_customers.return_value = mock_response
    mock_ga_client.get_service.return_value = mock_customer_service

    with patch(
        "google.ads.googleads.client.GoogleAdsClient", return_value=mock_ga_client
    ):
        accounts = await list_accessible_accounts(creds)

    assert accounts == []


@pytest.mark.unit
@pytest.mark.asyncio
async def test_list_accessible_accounts_raises_when_listing_fails() -> None:
    """A failed listing raises instead of returning ``[]`` (#746).

    ``[]`` is the legitimate "this login reaches no accounts" answer, so
    reusing it for "the call blew up" made an expired refresh token look
    like a brand-new Google account. The raised message names the failing
    exception CLASS only — a ``GoogleAdsException``'s ``str()`` prints the
    underlying grpc ``debug_error_string``, which carries the request
    metadata (developer token, authorization header).
    """
    from mureo.auth_setup import list_accessible_accounts
    from mureo.google_ads.accounts import GoogleAdsAccountListError

    class _SdkListingError(RuntimeError):
        pass

    creds = GoogleAdsCredentials(
        developer_token="dev-tok",
        client_id="cid",
        client_secret="csec",
        refresh_token="rtok",
    )

    mock_ga_client = MagicMock()
    mock_customer_service = MagicMock()
    mock_customer_service.list_accessible_customers.side_effect = _SdkListingError(
        "debug_error_string metadata developer-token-SECRET"
    )
    mock_ga_client.get_service.return_value = mock_customer_service

    with (
        patch(
            "google.ads.googleads.client.GoogleAdsClient", return_value=mock_ga_client
        ),
        pytest.raises(GoogleAdsAccountListError) as excinfo,
    ):
        await list_accessible_accounts(creds)

    message = str(excinfo.value)
    assert "_SdkListingError" in message
    assert "developer-token-SECRET" not in message
    # ``from None`` — the chained exception would print the same metadata.
    assert excinfo.value.__cause__ is None


@pytest.mark.unit
@pytest.mark.asyncio
async def test_list_accessible_accounts_reports_level_and_status() -> None:
    """Every row carries the hierarchy level and the account status (#746).

    ``level`` is 0 for a directly accessible account and the
    ``customer_client.level`` for a child; ``status`` is the enum's own
    name string, which is what tells an operator a SUSPENDED account apart
    from an identically named live one.
    """
    from mureo.auth_setup import list_accessible_accounts

    creds = GoogleAdsCredentials(
        developer_token="dev-tok",
        client_id="cid",
        client_secret="csec",
        refresh_token="rtok",
    )

    mock_ga_client = MagicMock()
    mock_customer_service = MagicMock()
    mock_response = MagicMock()
    mock_response.resource_names = ["customers/1111111111"]
    mock_customer_service.list_accessible_customers.return_value = mock_response

    mcc_row = MagicMock()
    mcc_row.customer.descriptive_name = "Parent MCC"
    mcc_row.customer.manager = True
    mcc_row.customer.status.name = "ENABLED"

    child_row = MagicMock()
    child_row.customer_client.id = 2222222222
    child_row.customer_client.descriptive_name = "Child A"
    child_row.customer_client.manager = False
    child_row.customer_client.level = 1
    child_row.customer_client.status.name = "ENABLED"

    mock_ga_service = MagicMock()
    mock_ga_service.search.side_effect = [[mcc_row], [child_row]]

    def _get_service(name: str) -> MagicMock:
        if name == "CustomerService":
            return mock_customer_service
        return mock_ga_service

    mock_ga_client.get_service.side_effect = _get_service

    with patch(
        "google.ads.googleads.client.GoogleAdsClient", return_value=mock_ga_client
    ):
        accounts = await list_accessible_accounts(creds)

    assert accounts[0]["id"] == "1111111111"
    assert accounts[0]["level"] == 0
    assert accounts[0]["status"] == "ENABLED"
    assert accounts[1]["id"] == "2222222222"
    assert accounts[1]["level"] == 1
    assert accounts[1]["status"] == "ENABLED"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_list_accessible_accounts_unnamed_account_reports_name_none() -> None:
    """An account with no descriptive name reports ``name: None`` (#746).

    The id used to be copied into ``name``, so an unnamed account rendered
    as if it were called after its own customer ID.
    """
    from mureo.auth_setup import list_accessible_accounts

    creds = GoogleAdsCredentials(
        developer_token="dev-tok",
        client_id="cid",
        client_secret="csec",
        refresh_token="rtok",
    )

    mock_ga_client = MagicMock()
    mock_customer_service = MagicMock()
    mock_response = MagicMock()
    mock_response.resource_names = ["customers/1234567890"]
    mock_customer_service.list_accessible_customers.return_value = mock_response

    row = MagicMock()
    row.customer.descriptive_name = ""
    row.customer.manager = False
    row.customer.status.name = "ENABLED"

    mock_ga_service = MagicMock()
    mock_ga_service.search.return_value = [row]

    def _get_service(name: str) -> MagicMock:
        if name == "CustomerService":
            return mock_customer_service
        return mock_ga_service

    mock_ga_client.get_service.side_effect = _get_service

    with patch(
        "google.ads.googleads.client.GoogleAdsClient", return_value=mock_ga_client
    ):
        accounts = await list_accessible_accounts(creds)

    assert accounts == [
        {
            "id": "1234567890",
            "name": None,
            "is_manager": False,
            "parent_id": None,
            "level": 0,
            "status": "ENABLED",
        }
    ]


# ---------------------------------------------------------------------------
# 8. Full setup flow (input / OAuth / API all mocked)
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.asyncio
async def test_setup_google_ads_flow(tmp_path: Path) -> None:
    """The complete Google Ads setup flow works correctly."""
    from mureo.auth_setup import OAuthResult, setup_google_ads

    cred_path = tmp_path / "credentials.json"

    # Mock user input.
    user_inputs = iter(
        [
            "test-developer-token",  # Developer Token
            "test-client-id.apps.googleusercontent.com",  # Client ID
            "test-client-secret",  # Client Secret
        ]
    )

    mock_accounts = [
        {
            "id": "1234567890",
            "name": "Account 1234567890",
            "is_manager": False,
            "parent_id": None,
        },
        {
            "id": "9876543210",
            "name": "Account 9876543210",
            "is_manager": False,
            "parent_id": None,
        },
    ]

    mock_oauth_result = OAuthResult(
        refresh_token="1//test-refresh-token",
        access_token="ya29.test-access-token",
    )

    with (
        patch("mureo.auth_setup.input_func", side_effect=user_inputs),
        patch("mureo.auth_setup._select_account", return_value="1234567890"),
        patch(
            "mureo.auth_setup.run_google_oauth",
            new_callable=AsyncMock,
            return_value=mock_oauth_result,
        ),
        patch(
            "mureo.google_ads.accounts.list_accessible_accounts",
            new_callable=AsyncMock,
            return_value=mock_accounts,
        ),
    ):
        result = await setup_google_ads(credentials_path=cred_path)

    assert result.developer_token == "test-developer-token"
    assert result.client_id == "test-client-id.apps.googleusercontent.com"
    assert result.client_secret == "test-client-secret"
    assert result.refresh_token == "1//test-refresh-token"
    assert result.login_customer_id == "1234567890"

    # The result should be saved into credentials.json.
    data = json.loads(cred_path.read_text(encoding="utf-8"))
    assert data["google_ads"]["developer_token"] == "test-developer-token"
    assert data["google_ads"]["login_customer_id"] == "1234567890"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_setup_google_ads_flow_no_accounts(tmp_path: Path) -> None:
    """credentials.json is still saved when no account is found."""
    from mureo.auth_setup import OAuthResult, setup_google_ads

    cred_path = tmp_path / "credentials.json"

    user_inputs = iter(
        [
            "test-developer-token",
            "test-client-id",
            "test-client-secret",
        ]
    )

    mock_oauth_result = OAuthResult(
        refresh_token="1//test-refresh-token",
        access_token="ya29.test-access-token",
    )

    with (
        patch("mureo.auth_setup.input_func", side_effect=user_inputs),
        patch(
            "mureo.auth_setup.run_google_oauth",
            new_callable=AsyncMock,
            return_value=mock_oauth_result,
        ),
        patch(
            "mureo.google_ads.accounts.list_accessible_accounts",
            new_callable=AsyncMock,
            return_value=[],
        ),
    ):
        result = await setup_google_ads(credentials_path=cred_path)

    assert result.developer_token == "test-developer-token"
    assert result.refresh_token == "1//test-refresh-token"
    assert result.login_customer_id is None

    data = json.loads(cred_path.read_text(encoding="utf-8"))
    assert data["google_ads"]["developer_token"] == "test-developer-token"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_setup_google_ads_flow_selects_mcc_child(tmp_path: Path) -> None:
    """When a child account under an MCC is selected, login_customer_id is the parent MCC."""
    from mureo.auth_setup import OAuthResult, setup_google_ads

    cred_path = tmp_path / "credentials.json"

    user_inputs = iter(
        [
            "test-developer-token",
            "test-client-id",
            "test-client-secret",
        ]
    )

    # MCC + 2 child accounts (children carry parent_id).
    mock_accounts = [
        {
            "id": "1111111111",
            "name": "親MCC",
            "is_manager": True,
            "parent_id": None,
        },
        {
            "id": "2222222222",
            "name": "子アカウントA",
            "is_manager": False,
            "parent_id": "1111111111",
        },
    ]

    mock_oauth_result = OAuthResult(
        refresh_token="1//test-refresh-token",
        access_token="ya29.test-access-token",
    )

    with (
        patch("mureo.auth_setup.input_func", side_effect=user_inputs),
        # Select child account A.
        patch("mureo.auth_setup._select_account", return_value="2222222222"),
        patch(
            "mureo.auth_setup.run_google_oauth",
            new_callable=AsyncMock,
            return_value=mock_oauth_result,
        ),
        patch(
            "mureo.google_ads.accounts.list_accessible_accounts",
            new_callable=AsyncMock,
            return_value=mock_accounts,
        ),
    ):
        result = await setup_google_ads(credentials_path=cred_path)

    # login_customer_id should be set to the parent MCC.
    assert result.login_customer_id == "1111111111"
    # customer_id should be set to the selected child account.
    assert result.customer_id == "2222222222"

    # Both should also be saved into credentials.json.
    data = json.loads(cred_path.read_text(encoding="utf-8"))
    assert data["google_ads"]["login_customer_id"] == "1111111111"
    assert data["google_ads"]["customer_id"] == "2222222222"


# ---------------------------------------------------------------------------
# 9. Full OAuth flow (InstalledAppFlow)
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.asyncio
async def test_run_google_oauth() -> None:
    """run_google_oauth runs OAuth via InstalledAppFlow."""
    from mureo.auth_setup import OAuthResult, run_google_oauth

    mock_credentials = MagicMock()
    mock_credentials.refresh_token = "1//mock-refresh"
    mock_credentials.token = "ya29.mock-access"

    mock_flow = MagicMock()
    mock_flow.run_local_server.return_value = mock_credentials

    with patch(
        # Source-module patch target: InstalledAppFlow is imported lazily
        # inside build_google_flow (#486), so it is never an attribute
        # of mureo.auth_setup.
        "google_auth_oauthlib.flow.InstalledAppFlow.from_client_config",
        return_value=mock_flow,
    ) as mock_from_config:
        result = await run_google_oauth(
            client_id="test-cid",
            client_secret="test-csec",
        )

    assert isinstance(result, OAuthResult)
    assert result.refresh_token == "1//mock-refresh"
    assert result.access_token == "ya29.mock-access"

    # InstalledAppFlow should be initialised with the correct client_config.
    mock_from_config.assert_called_once()
    call_args = mock_from_config.call_args
    client_config = call_args[0][0]
    assert client_config["installed"]["client_id"] == "test-cid"
    assert client_config["installed"]["client_secret"] == "test-csec"
    assert call_args[1]["scopes"] == [
        "https://www.googleapis.com/auth/adwords",
        "https://www.googleapis.com/auth/webmasters",
        "https://www.googleapis.com/auth/analytics.readonly",
    ]

    # run_local_server should be called with port=0 (auto-select) and prompt="consent".
    mock_flow.run_local_server.assert_called_once_with(port=0, prompt="consent")


@pytest.mark.unit
@pytest.mark.asyncio
async def test_run_google_oauth_no_refresh_token() -> None:
    """Raises an error when refresh_token cannot be obtained."""
    from mureo.auth_setup import run_google_oauth

    mock_credentials = MagicMock()
    mock_credentials.refresh_token = None
    mock_credentials.token = "ya29.mock-access"

    mock_flow = MagicMock()
    mock_flow.run_local_server.return_value = mock_credentials

    with (
        patch(
            # Source-module patch target: InstalledAppFlow is imported lazily
            # inside build_google_flow (#486), so it is never an attribute
            # of mureo.auth_setup.
            "google_auth_oauthlib.flow.InstalledAppFlow.from_client_config",
            return_value=mock_flow,
        ),
        pytest.raises(RuntimeError, match="Failed to obtain refresh_token"),
    ):
        await run_google_oauth(
            client_id="test-cid",
            client_secret="test-csec",
        )


# ---------------------------------------------------------------------------
# 10. save_credentials without login_customer_id
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_save_credentials_without_customer_id(tmp_path: Path) -> None:
    """credentials.json is saved correctly even without customer_id."""
    from mureo.auth_setup import save_credentials

    cred_path = tmp_path / "credentials.json"

    google_creds = GoogleAdsCredentials(
        developer_token="dev-tok",
        client_id="cid",
        client_secret="csec",
        refresh_token="rtok",
    )

    save_credentials(path=cred_path, google=google_creds)

    data = json.loads(cred_path.read_text(encoding="utf-8"))
    assert data["google_ads"]["developer_token"] == "dev-tok"
    assert data["google_ads"].get("login_customer_id") is None


# ---------------------------------------------------------------------------
# 11. File permissions (credentials.json is 0600)
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX 0o600; Windows perms are documented best-effort (NTFS ACL)",
)
def test_save_credentials_file_permissions(tmp_path: Path) -> None:
    """credentials.json is saved with 0600 permissions."""
    import stat

    from mureo.auth_setup import save_credentials

    cred_path = tmp_path / "credentials.json"

    google_creds = GoogleAdsCredentials(
        developer_token="dev-tok",
        client_id="cid",
        client_secret="csec",
        refresh_token="rtok",
    )

    save_credentials(path=cred_path, google=google_creds)

    file_mode = cred_path.stat().st_mode
    # owner read/write only
    assert stat.S_IMODE(file_mode) == 0o600


# ---------------------------------------------------------------------------
# 12. OAuth state parameter (CSRF protection) — Meta Ads callback server
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_oauth_callback_server_validates_state() -> None:
    """The callback server validates the state parameter correctly."""
    from mureo.auth_setup import OAuthCallbackServer

    server = OAuthCallbackServer(port=0, expected_state="correct-state")
    actual_port = server.server.server_address[1]

    server_thread = threading.Thread(target=server.wait_for_callback, daemon=True)
    server_thread.start()

    time.sleep(0.1)
    conn = http.client.HTTPConnection("localhost", actual_port)
    conn.request("GET", "/callback?code=test-code&state=correct-state")
    response = conn.getresponse()
    conn.close()

    assert response.status == 200
    assert server.authorization_code == "test-code"


@pytest.mark.unit
def test_oauth_state_mismatch() -> None:
    """An error is raised when the state parameter mismatches."""
    from mureo.auth_setup import OAuthCallbackServer

    server = OAuthCallbackServer(port=0, expected_state="correct-state")
    actual_port = server.server.server_address[1]

    server_thread = threading.Thread(target=server.wait_for_callback, daemon=True)
    server_thread.start()

    time.sleep(0.1)
    conn = http.client.HTTPConnection("localhost", actual_port)
    conn.request("GET", "/callback?code=test-code&state=wrong-state")
    response = conn.getresponse()
    conn.close()

    assert response.status == 403
    assert server.authorization_code is None
    assert server.error is not None
    assert "state" in server.error.lower()


@pytest.mark.unit
def test_oauth_state_missing_in_callback() -> None:
    """An error is raised when the callback has no state parameter."""
    from mureo.auth_setup import OAuthCallbackServer

    server = OAuthCallbackServer(port=0, expected_state="expected-state")
    actual_port = server.server.server_address[1]

    server_thread = threading.Thread(target=server.wait_for_callback, daemon=True)
    server_thread.start()

    time.sleep(0.1)
    conn = http.client.HTTPConnection("localhost", actual_port)
    conn.request("GET", "/callback?code=test-code")
    response = conn.getresponse()
    conn.close()

    assert response.status == 403
    assert server.authorization_code is None


# ---------------------------------------------------------------------------
# 13. XSS prevention (HTML escaping)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_xss_prevention() -> None:
    """The callback server's HTML output is properly escaped."""
    from mureo.auth_setup import OAuthCallbackServer

    server = OAuthCallbackServer(port=0)
    actual_port = server.server.server_address[1]

    server_thread = threading.Thread(target=server.wait_for_callback, daemon=True)
    server_thread.start()

    time.sleep(0.1)
    conn = http.client.HTTPConnection("localhost", actual_port)
    # An error parameter simulating an XSS attack.
    conn.request(
        "GET",
        "/callback?error=%3Cscript%3Ealert(1)%3C/script%3E",
    )
    response = conn.getresponse()
    body = response.read().decode("utf-8")
    conn.close()

    # The <script> tag should be escaped.
    assert "<script>" not in body
    assert "&lt;script&gt;" in body


# ---------------------------------------------------------------------------
# 14. InstalledAppFlow.run_local_server raises an exception
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.asyncio
async def test_run_google_oauth_flow_exception() -> None:
    """When InstalledAppFlow.run_local_server() raises, the exception propagates."""
    from mureo.auth_setup import run_google_oauth

    mock_flow = MagicMock()
    mock_flow.run_local_server.side_effect = Exception("Cannot open browser")

    with (
        patch(
            # Source-module patch target: InstalledAppFlow is imported lazily
            # inside build_google_flow (#486), so it is never an attribute
            # of mureo.auth_setup.
            "google_auth_oauthlib.flow.InstalledAppFlow.from_client_config",
            return_value=mock_flow,
        ),
        pytest.raises(Exception, match="Cannot open browser"),
    ):
        await run_google_oauth(
            client_id="test-cid",
            client_secret="test-csec",
        )


# ---------------------------------------------------------------------------
# Tests for MCP-config placement
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_install_mcp_config_global_via_claude_cli(tmp_path: Path) -> None:
    """Global scope delegates to ``claude mcp add-json --scope user``.

    Claude Code reads user-scope MCP servers from ``~/.claude.json``
    (managed by the ``claude`` CLI), NOT from ``~/.claude/settings.json``
    — so the installer must shell out to the CLI, not edit settings.json.
    """
    from types import SimpleNamespace

    from mureo.auth_setup import install_mcp_config

    calls: list[list[str]] = []

    def fake_run(argv: list[str], **_: object) -> SimpleNamespace:
        calls.append(argv)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    with (
        patch("mureo.auth_setup.shutil.which", return_value="/usr/bin/claude"),
        patch("mureo.auth_setup.subprocess.run", side_effect=fake_run),
        patch("mureo.auth_setup.Path.home", return_value=tmp_path),
    ):
        result = install_mcp_config(scope="global")

    assert result == tmp_path / ".claude.json"
    # Self-heal: a stale/wrong entry is removed before re-adding.
    assert calls[0][1:3] == ["mcp", "remove"]
    add = calls[1]
    assert add[1:4] == ["mcp", "add-json", "mureo"]
    assert add[add.index("--scope") + 1] == "user"
    payload = json.loads(add[4])
    assert payload["type"] == "stdio"
    # Absolute interpreter (sys.executable), not bare "python" — Claude
    # Code spawns MCP servers with a minimal PATH that lacks pyenv/venv
    # shims, so bare "python" would not have mureo installed.
    assert payload["command"] == sys.executable
    assert payload["args"] == mcp_server_args()
    assert tuple(payload["args"]) != LEGACY_MCP_SERVER_ARGS


@pytest.mark.unit
def test_install_mcp_config_global_cli_failure_raises(tmp_path: Path) -> None:
    """A present-but-failing ``claude`` CLI surfaces loudly (no silent
    misconfiguration)."""
    from types import SimpleNamespace

    from mureo.auth_setup import install_mcp_config

    def fake_run(argv: list[str], **_: object) -> SimpleNamespace:
        rc = 0 if "remove" in argv else 2
        return SimpleNamespace(returncode=rc, stdout="", stderr="boom")

    with (
        patch("mureo.auth_setup.shutil.which", return_value="/usr/bin/claude"),
        patch("mureo.auth_setup.subprocess.run", side_effect=fake_run),
        patch("mureo.auth_setup.Path.home", return_value=tmp_path),
        pytest.raises(RuntimeError, match="add-json failed"),
    ):
        install_mcp_config(scope="global")


@pytest.mark.unit
def test_install_mcp_config_global_fallback_no_cli(tmp_path: Path) -> None:
    """No ``claude`` binary → atomic merge into ``~/.claude.json`` root
    ``mcpServers``, preserving unrelated keys."""
    from mureo.auth_setup import install_mcp_config

    claude_json = tmp_path / ".claude.json"
    claude_json.write_text(
        json.dumps({"numStartups": 3, "mcpServers": {"figma": {"type": "http"}}}),
        encoding="utf-8",
    )

    with (
        patch("mureo.auth_setup.shutil.which", return_value=None),
        patch("mureo.auth_setup.Path.home", return_value=tmp_path),
    ):
        result = install_mcp_config(scope="global")

    assert result == claude_json
    payload = json.loads(claude_json.read_text(encoding="utf-8"))
    assert payload["numStartups"] == 3  # unrelated key preserved
    assert "figma" in payload["mcpServers"]  # other server preserved
    assert payload["mcpServers"]["mureo"]["type"] == "stdio"
    assert payload["mcpServers"]["mureo"]["command"] == sys.executable
    assert payload["mcpServers"]["mureo"]["args"] == mcp_server_args()
    assert tuple(payload["mcpServers"]["mureo"]["args"]) != LEGACY_MCP_SERVER_ARGS


@pytest.mark.unit
def test_install_mcp_config_project(tmp_path: Path) -> None:
    """Project-level MCP config is created correctly."""
    from mureo.auth_setup import install_mcp_config

    with patch("mureo.auth_setup.Path.cwd", return_value=tmp_path):
        result = install_mcp_config(scope="project")

    assert result is not None
    assert result.name == ".mcp.json"
    settings = json.loads(result.read_text(encoding="utf-8"))
    assert "mureo" in settings["mcpServers"]


@pytest.mark.unit
def test_install_mcp_config_project_already_exists(tmp_path: Path) -> None:
    """Project scope skips when mureo is already in ``.mcp.json``."""
    from mureo.auth_setup import install_mcp_config

    mcp_json = tmp_path / ".mcp.json"
    mcp_json.write_text(
        json.dumps({"mcpServers": {"mureo": {"command": "python", "args": ["-m"]}}}),
        encoding="utf-8",
    )

    with patch("mureo.auth_setup.Path.cwd", return_value=tmp_path):
        result = install_mcp_config(scope="project")

    assert result is None  # skip


@pytest.mark.unit
def test_install_mcp_config_project_merges_existing(tmp_path: Path) -> None:
    """Project scope merges into an existing ``.mcp.json``."""
    from mureo.auth_setup import install_mcp_config

    mcp_json = tmp_path / ".mcp.json"
    mcp_json.write_text(
        json.dumps(
            {"mcpServers": {"other-tool": {"command": "node", "args": ["s.js"]}}}
        ),
        encoding="utf-8",
    )

    with patch("mureo.auth_setup.Path.cwd", return_value=tmp_path):
        result = install_mcp_config(scope="project")

    assert result is not None
    settings = json.loads(result.read_text(encoding="utf-8"))
    assert "other-tool" in settings["mcpServers"]  # preserved
    assert "mureo" in settings["mcpServers"]  # added
    assert settings["mcpServers"]["mureo"]["type"] == "stdio"


# ---------------------------------------------------------------------------
# install_credential_guard tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_install_credential_guard_new(tmp_path: Path) -> None:
    """Credential guard hooks are added to empty settings."""
    from mureo.auth_setup import install_credential_guard

    claude_dir = tmp_path / ".claude"
    claude_dir.mkdir()
    settings_path = claude_dir / "settings.json"
    settings_path.write_text("{}")

    with patch("mureo.auth_setup.Path.home", return_value=tmp_path):
        result = install_credential_guard()

    assert result is not None
    settings = json.loads(result.read_text(encoding="utf-8"))
    pre_tool_use = settings["hooks"]["PreToolUse"]
    assert len(pre_tool_use) == 2
    assert pre_tool_use[0]["matcher"] == "Read|Edit|Write|Grep|Glob|NotebookEdit"
    assert pre_tool_use[1]["matcher"] == "Bash"
    assert credential_guard.is_guard_hook(pre_tool_use[0]["hooks"][0])


@pytest.mark.unit
def test_install_credential_guard_preserves_existing_hooks(tmp_path: Path) -> None:
    """Existing hooks are preserved when adding credential guard."""
    from mureo.auth_setup import install_credential_guard

    claude_dir = tmp_path / ".claude"
    claude_dir.mkdir()
    settings_path = claude_dir / "settings.json"
    existing = {
        "hooks": {
            "Stop": [
                {"matcher": "", "hooks": [{"type": "command", "command": "echo done"}]}
            ],
            "PreToolUse": [
                {
                    "matcher": "Write",
                    "hooks": [{"type": "command", "command": "echo check"}],
                }
            ],
        },
        "someOtherSetting": True,
    }
    settings_path.write_text(json.dumps(existing))

    with patch("mureo.auth_setup.Path.home", return_value=tmp_path):
        result = install_credential_guard()

    assert result is not None
    settings = json.loads(result.read_text(encoding="utf-8"))
    # Existing hooks preserved
    assert "Stop" in settings["hooks"]
    assert settings["someOtherSetting"] is True
    # Existing PreToolUse hook preserved + 2 mureo hooks appended
    pre_tool_use = settings["hooks"]["PreToolUse"]
    assert len(pre_tool_use) == 3
    assert pre_tool_use[0]["matcher"] == "Write"  # original
    assert (
        pre_tool_use[1]["matcher"] == "Read|Edit|Write|Grep|Glob|NotebookEdit"
    )  # mureo
    assert pre_tool_use[2]["matcher"] == "Bash"  # mureo


@pytest.mark.unit
def test_install_credential_guard_skip_if_already_installed(tmp_path: Path) -> None:
    """Skip if mureo credential guard is already installed."""
    from mureo.auth_setup import install_credential_guard

    claude_dir = tmp_path / ".claude"
    claude_dir.mkdir()
    settings_path = claude_dir / "settings.json"

    # Install once
    settings_path.write_text("{}")
    with patch("mureo.auth_setup.Path.home", return_value=tmp_path):
        install_credential_guard()

    # Install again — should skip
    with patch("mureo.auth_setup.Path.home", return_value=tmp_path):
        result = install_credential_guard()

    assert result is None
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    # Still only 2 mureo hooks (no duplicates)
    assert len(settings["hooks"]["PreToolUse"]) == 2


@pytest.mark.unit
def test_install_credential_guard_upgrades_stale_hooks(tmp_path: Path) -> None:
    """Tagged hooks from an older mureo (non-blocking ``sys.exit(1)`` form)
    are replaced on re-install instead of being skipped (#393)."""
    from mureo.auth_setup import install_credential_guard

    claude_dir = tmp_path / ".claude"
    claude_dir.mkdir()
    settings_path = claude_dir / "settings.json"
    stale_cmd = 'python3 -c "import sys,json; sys.exit(1)" # [mureo-credential-guard]'
    settings_path.write_text(
        json.dumps(
            {
                "hooks": {
                    "PreToolUse": [
                        {
                            "matcher": "Write",
                            "hooks": [{"type": "command", "command": "echo check"}],
                        },
                        {
                            "matcher": "Read",
                            "hooks": [{"type": "command", "command": stale_cmd}],
                        },
                        {
                            "matcher": "Bash",
                            "hooks": [{"type": "command", "command": stale_cmd}],
                        },
                    ]
                }
            }
        )
    )

    with patch("mureo.auth_setup.Path.home", return_value=tmp_path):
        result = install_credential_guard()

    assert result is not None  # upgrade happened, not a skip
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    pre_tool_use = settings["hooks"]["PreToolUse"]
    # Foreign hook survives; the 2 stale mureo entries became 2 current ones.
    assert len(pre_tool_use) == 3
    assert pre_tool_use[0]["matcher"] == "Write"
    # The whole hook, so the payload is read whether it sits in ``command``
    # or, in the shell-free form, in ``args``.
    tagged = [
        json.dumps(h)
        for e in pre_tool_use
        for h in e["hooks"]
        if credential_guard.is_guard_hook(h)
    ]
    assert len(tagged) == 2
    assert all("sys.exit(1)" not in c for c in tagged)
    assert all("permissionDecision" in c for c in tagged)


@pytest.mark.unit
def test_install_credential_guard_replaces_the_non_isolated_launch(
    tmp_path: Path,
) -> None:
    """An entry with the current payload behind ``python3 -c`` is not current.

    That launch puts the host's working folder first on the import path, so
    the installer must rewrite it rather than count it as installed.
    """
    from mureo import credential_guard
    from mureo.auth_setup import install_credential_guard
    from tests.hook_guard_runner import previous_launch_command

    current = credential_guard.guard_entries(host=credential_guard.HOST_CLAUDE_CODE)
    previous = [
        {
            "matcher": entry["matcher"],
            "hooks": [
                {
                    "type": "command",
                    "command": previous_launch_command(entry["hooks"][0]["command"]),
                }
            ],
        }
        for entry in credential_guard.guard_entries()
    ]
    assert previous != current
    settings_path = tmp_path / ".claude" / "settings.json"
    settings_path.parent.mkdir()
    settings_path.write_text(json.dumps({"hooks": {"PreToolUse": previous}}))

    with patch("mureo.auth_setup.Path.home", return_value=tmp_path):
        result = install_credential_guard()

    assert result == settings_path
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    assert settings["hooks"]["PreToolUse"] == current


@pytest.mark.unit
def test_install_credential_guard_skip_on_corrupt_json(tmp_path: Path) -> None:
    """Skip gracefully if settings.json is corrupt."""
    from mureo.auth_setup import install_credential_guard

    claude_dir = tmp_path / ".claude"
    claude_dir.mkdir()
    settings_path = claude_dir / "settings.json"
    settings_path.write_text("{invalid json")

    with patch("mureo.auth_setup.Path.home", return_value=tmp_path):
        result = install_credential_guard()

    assert result is None  # skipped, not crashed
    # File is untouched
    assert settings_path.read_text() == "{invalid json"


# ---------------------------------------------------------------------------
# _select_account tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_select_account_fallback_valid_choice() -> None:
    """Selection by number input without simple-term-menu (lines 62-76)."""
    from mureo.auth_setup import _select_account

    accounts = [
        {"id": "111", "name": "Account A"},
        {"id": "222", "name": "Account B"},
    ]

    with (
        patch("simple_term_menu.TerminalMenu", side_effect=ImportError),
        patch("builtins.input", return_value="2"),
    ):
        result = _select_account(accounts)

    assert result == "222"


@pytest.mark.unit
def test_select_account_fallback_unnamed_account_prints_id_once() -> None:
    """An account with ``name: None`` is labelled by its id alone (#746).

    The lister no longer copies the id into ``name``, so the label must
    render the id once rather than the literal string ``None`` (or the id
    twice, as ``"1234567890 (1234567890)"``).
    """
    from mureo.auth_setup import _select_account

    accounts = [
        {"id": "111", "name": None},
        {"id": "222", "name": "Account B"},
    ]

    with (
        patch("simple_term_menu.TerminalMenu", side_effect=ImportError),
        patch("builtins.input", return_value="1"),
        patch("builtins.print") as mock_print,
    ):
        result = _select_account(accounts)

    assert result == "111"
    printed = "\n".join(
        str(call.args[0]) for call in mock_print.call_args_list if call.args
    )
    assert "None" not in printed
    assert "111 (111)" not in printed
    assert "111" in printed


@pytest.mark.unit
def test_select_account_fallback_invalid_choice() -> None:
    """Invalid number input without simple-term-menu (lines 75-76)."""
    from mureo.auth_setup import _select_account

    accounts = [
        {"id": "111", "name": "Account A"},
    ]

    with (
        patch("simple_term_menu.TerminalMenu", side_effect=ImportError),
        patch("builtins.input", return_value="999"),
    ):
        result = _select_account(accounts)

    assert result is None


@pytest.mark.unit
def test_select_account_fallback_non_numeric() -> None:
    """Non-numeric input without simple-term-menu (line 73)."""
    from mureo.auth_setup import _select_account

    accounts = [
        {"id": "111", "name": "Account A"},
    ]

    with (
        patch("simple_term_menu.TerminalMenu", side_effect=ImportError),
        patch("builtins.input", return_value="abc"),
    ):
        result = _select_account(accounts)

    assert result is None


@pytest.mark.unit
def test_select_account_terminal_menu_cancel() -> None:
    """Cancel from TerminalMenu (returns None) (lines 56-58)."""
    from mureo.auth_setup import _select_account

    accounts = [
        {"id": "111", "name": "Account A"},
    ]

    mock_menu = MagicMock()
    mock_menu.show.return_value = None  # cancel

    with patch("simple_term_menu.TerminalMenu", return_value=mock_menu):
        result = _select_account(accounts)

    assert result is None


@pytest.mark.unit
def test_select_account_with_custom_label_fn() -> None:
    """A custom label is used when label_fn is provided (lines 46-47)."""
    from mureo.auth_setup import _select_account

    accounts = [
        {"id": "111", "name": "Account A"},
    ]

    mock_menu = MagicMock()
    mock_menu.show.return_value = 0

    with patch("simple_term_menu.TerminalMenu", return_value=mock_menu) as MockTM:
        result = _select_account(accounts, label_fn=lambda a: f"Custom: {a['name']}")

    assert result == "111"
    # Verify the labels passed to TerminalMenu.
    call_args = MockTM.call_args
    assert call_args[0][0] == ["Custom: Account A"]


# ---------------------------------------------------------------------------
# setup_mcp_config tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_setup_mcp_config_fallback_global() -> None:
    """Choose Global via number input without simple-term-menu (lines 388-398)."""
    from mureo.auth_setup import setup_mcp_config

    with (
        patch("simple_term_menu.TerminalMenu", side_effect=ImportError),
        patch("mureo.auth_setup.input_func", return_value="1"),
        patch(
            "mureo.auth_setup.install_mcp_config", return_value=Path("/tmp/test")
        ) as mock_install,
    ):
        setup_mcp_config()

    mock_install.assert_called_once_with(scope="global")


@pytest.mark.unit
def test_setup_mcp_config_fallback_project() -> None:
    """Choose Project via number input without simple-term-menu."""
    from mureo.auth_setup import setup_mcp_config

    with (
        patch("simple_term_menu.TerminalMenu", side_effect=ImportError),
        patch("mureo.auth_setup.input_func", return_value="2"),
        patch(
            "mureo.auth_setup.install_mcp_config", return_value=Path("/tmp/test")
        ) as mock_install,
    ):
        setup_mcp_config()

    mock_install.assert_called_once_with(scope="project")


@pytest.mark.unit
def test_setup_mcp_config_fallback_skip() -> None:
    """Skip via number input without simple-term-menu (lines 395-396)."""
    from mureo.auth_setup import setup_mcp_config

    with (
        patch("simple_term_menu.TerminalMenu", side_effect=ImportError),
        patch("mureo.auth_setup.input_func", return_value="3"),
        patch("mureo.auth_setup.install_mcp_config") as mock_install,
    ):
        setup_mcp_config()

    mock_install.assert_not_called()


@pytest.mark.unit
def test_setup_mcp_config_fallback_default() -> None:
    """Empty input defaults to Global without simple-term-menu (line 394)."""
    from mureo.auth_setup import setup_mcp_config

    with (
        patch("simple_term_menu.TerminalMenu", side_effect=ImportError),
        patch("mureo.auth_setup.input_func", return_value=""),
        patch(
            "mureo.auth_setup.install_mcp_config", return_value=Path("/tmp/test")
        ) as mock_install,
    ):
        setup_mcp_config()

    mock_install.assert_called_once_with(scope="global")


@pytest.mark.unit
def test_setup_mcp_config_terminal_menu_skip() -> None:
    """Choose Skip from TerminalMenu (index=2) (line 383)."""
    from mureo.auth_setup import setup_mcp_config

    mock_menu = MagicMock()
    mock_menu.show.return_value = 2  # skip

    with (
        patch("simple_term_menu.TerminalMenu", return_value=mock_menu),
        patch("mureo.auth_setup.install_mcp_config") as mock_install,
    ):
        setup_mcp_config()

    mock_install.assert_not_called()


@pytest.mark.unit
def test_setup_mcp_config_terminal_menu_cancel() -> None:
    """Cancel from TerminalMenu (None)."""
    from mureo.auth_setup import setup_mcp_config

    mock_menu = MagicMock()
    mock_menu.show.return_value = None

    with (
        patch("simple_term_menu.TerminalMenu", return_value=mock_menu),
        patch("mureo.auth_setup.install_mcp_config") as mock_install,
    ):
        setup_mcp_config()

    mock_install.assert_not_called()


@pytest.mark.unit
def test_setup_mcp_config_already_exists() -> None:
    """When MCP config already exists (lines 403-404)."""
    from mureo.auth_setup import setup_mcp_config

    mock_menu = MagicMock()
    mock_menu.show.return_value = 0  # global

    with (
        patch("simple_term_menu.TerminalMenu", return_value=mock_menu),
        patch("mureo.auth_setup.install_mcp_config", return_value=None) as mock_install,
    ):
        setup_mcp_config()

    mock_install.assert_called_once()


# ---------------------------------------------------------------------------
# Additional OAuthCallbackServer tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_oauth_callback_server_invalid_request() -> None:
    """A malformed request (no code, no error)."""
    from mureo.auth_setup import OAuthCallbackServer

    server = OAuthCallbackServer(port=0)
    actual_port = server.server.server_address[1]

    server_thread = threading.Thread(target=server.wait_for_callback, daemon=True)
    server_thread.start()

    time.sleep(0.1)
    conn = http.client.HTTPConnection("localhost", actual_port)
    conn.request("GET", "/callback?unexpected=value")
    response = conn.getresponse()
    conn.close()

    assert response.status == 400
    assert server.authorization_code is None
    assert server.error is None


@pytest.mark.unit
def test_oauth_callback_server_shutdown() -> None:
    """The shutdown method works correctly."""
    from mureo.auth_setup import OAuthCallbackServer

    server = OAuthCallbackServer(port=0)
    server.shutdown()  # should complete without raising


# ---------------------------------------------------------------------------
# save_credentials Meta Ads tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_save_credentials_meta_ads(tmp_path: Path) -> None:
    """Meta Ads credentials are saved correctly."""
    from mureo.auth import MetaAdsCredentials
    from mureo.auth_setup import save_credentials

    cred_path = tmp_path / "credentials.json"

    meta_creds = MetaAdsCredentials(
        access_token="meta-access-tok",
        app_id="app-123",
        app_secret="app-secret-456",
    )

    save_credentials(
        path=cred_path,
        meta=meta_creds,
        account_id="act_789",
    )

    data = json.loads(cred_path.read_text(encoding="utf-8"))
    assert data["meta_ads"]["access_token"] == "meta-access-tok"
    assert data["meta_ads"]["app_id"] == "app-123"
    assert data["meta_ads"]["app_secret"] == "app-secret-456"
    assert data["meta_ads"]["account_id"] == "act_789"


@pytest.mark.unit
def test_save_credentials_corrupted_existing(tmp_path: Path) -> None:
    """A corrupt credentials.json is NOT silently overwritten (#276).

    Previously this fell back to ``{}`` and wrote a fresh file, erasing any
    other provider's auth that the corruption merely made unreadable. It now
    fails closed so the user can repair (or delete) the file deliberately.
    """
    from mureo.auth_setup import save_credentials
    from mureo.providers.config_writer import ConfigWriteError

    cred_path = tmp_path / "credentials.json"
    cred_path.write_text("not valid json", encoding="utf-8")

    google_creds = GoogleAdsCredentials(
        developer_token="dev-tok",
        client_id="cid",
        client_secret="csec",
        refresh_token="rtok",
    )

    with pytest.raises(ConfigWriteError):
        save_credentials(path=cred_path, google=google_creds)

    assert cred_path.read_text(encoding="utf-8") == "not valid json"


# ---------------------------------------------------------------------------
# Meta Ads OAuth tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_generate_meta_auth_url() -> None:
    """The Meta OAuth authorization URL is generated correctly."""
    from mureo.auth_setup import _generate_meta_auth_url

    url = _generate_meta_auth_url(app_id="test-app-id", port=8888, state="abc123")

    assert "test-app-id" in url
    assert "localhost%3A8888" in url or "localhost:8888" in url
    assert "state=abc123" in url
    assert "ads_management" in url


@pytest.mark.unit
def test_meta_oauth_scopes_do_not_request_pages_manage_posts() -> None:
    """pages_manage_posts is NOT requested (#703).

    It existed for one call — uploading a Page photo to mint an Instant Form
    cover id — and Meta's App Review rejected it twice as unnecessary for core
    functionality. The cover is now chosen from photos the Page already has
    (meta_ads_pages_photos_list), which reads with pages_read_engagement +
    pages_show_list. Asking for a write scope the product no longer uses is
    what the review objected to, so the pin runs the other way now."""
    from mureo.meta_ads.accounts import META_OAUTH_SCOPES

    scopes = set(META_OAUTH_SCOPES.split(","))
    assert "pages_manage_posts" not in scopes
    # The reading scopes the replacement flow depends on must stay.
    assert "pages_read_engagement" in scopes
    assert "pages_show_list" in scopes
    assert "leads_retrieval" in scopes


@pytest.mark.unit
def test_generate_meta_auth_url_no_state() -> None:
    """When state=None, the state parameter is omitted."""
    from mureo.auth_setup import _generate_meta_auth_url

    url = _generate_meta_auth_url(app_id="test-app-id", port=8888, state=None)

    assert "state=" not in url


@pytest.mark.unit
@pytest.mark.asyncio
async def test_exchange_code_for_short_token() -> None:
    """Fetching a short-lived token."""
    from mureo.auth_setup import _exchange_code_for_short_token

    mock_response = MagicMock()
    mock_response.json.return_value = {"access_token": "short-lived-tok"}
    mock_response.raise_for_status = MagicMock()

    with patch("httpx.AsyncClient") as MockClient:
        instance = AsyncMock()
        instance.post = AsyncMock(return_value=mock_response)
        instance.__aenter__ = AsyncMock(return_value=instance)
        instance.__aexit__ = AsyncMock(return_value=False)
        MockClient.return_value = instance

        result = await _exchange_code_for_short_token(
            code="test-code",
            app_id="test-app",
            app_secret="test-secret",
            redirect_uri="http://localhost:8888/callback",
        )

    assert result == "short-lived-tok"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_exchange_code_for_short_token_error() -> None:
    """RuntimeError when short-lived token fetch fails."""
    from mureo.auth_setup import _exchange_code_for_short_token

    with patch("httpx.AsyncClient") as MockClient:
        instance = AsyncMock()
        instance.post = AsyncMock(side_effect=RuntimeError("connection error"))
        instance.__aenter__ = AsyncMock(return_value=instance)
        instance.__aexit__ = AsyncMock(return_value=False)
        MockClient.return_value = instance

        with pytest.raises(RuntimeError, match="Short-Lived Token"):
            await _exchange_code_for_short_token(
                code="test-code",
                app_id="test-app",
                app_secret="test-secret",
                redirect_uri="http://localhost:8888/callback",
            )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_exchange_short_for_long_token() -> None:
    """Converting to a long-lived token."""
    from mureo.auth_setup import MetaOAuthResult, _exchange_short_for_long_token

    mock_response = MagicMock()
    mock_response.json.return_value = {
        "access_token": "long-lived-tok",
        "expires_in": 5184000,
    }
    mock_response.raise_for_status = MagicMock()

    with patch("httpx.AsyncClient") as MockClient:
        instance = AsyncMock()
        instance.post = AsyncMock(return_value=mock_response)
        instance.__aenter__ = AsyncMock(return_value=instance)
        instance.__aexit__ = AsyncMock(return_value=False)
        MockClient.return_value = instance

        result = await _exchange_short_for_long_token(
            short_token="short-tok",
            app_id="test-app",
            app_secret="test-secret",
        )

    assert isinstance(result, MetaOAuthResult)
    assert result.access_token == "long-lived-tok"
    assert result.expires_in == 5184000


@pytest.mark.unit
@pytest.mark.asyncio
async def test_exchange_short_for_long_token_error() -> None:
    """RuntimeError when long-lived token conversion fails."""
    from mureo.auth_setup import _exchange_short_for_long_token

    with patch("httpx.AsyncClient") as MockClient:
        instance = AsyncMock()
        instance.post = AsyncMock(side_effect=RuntimeError("api error"))
        instance.__aenter__ = AsyncMock(return_value=instance)
        instance.__aexit__ = AsyncMock(return_value=False)
        MockClient.return_value = instance

        with pytest.raises(RuntimeError, match="Long-Lived Token"):
            await _exchange_short_for_long_token(
                short_token="short-tok",
                app_id="test-app",
                app_secret="test-secret",
            )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_list_meta_ad_accounts() -> None:
    """Fetching the Meta ad-account list."""
    from mureo.auth_setup import list_meta_ad_accounts

    mock_response = MagicMock()
    mock_response.json.return_value = {
        "data": [
            {"id": "act_111", "name": "Test Account", "account_status": 1},
        ]
    }
    mock_response.raise_for_status = MagicMock()

    with patch("httpx.AsyncClient") as MockClient:
        instance = AsyncMock()
        instance.get = _route_get({"/me/adaccounts": [mock_response]})
        instance.__aenter__ = AsyncMock(return_value=instance)
        instance.__aexit__ = AsyncMock(return_value=False)
        MockClient.return_value = instance

        accounts = await list_meta_ad_accounts("test-token")

    assert len(accounts) == 1
    assert accounts[0]["id"] == "act_111"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_list_meta_ad_accounts_error() -> None:
    """RuntimeError when fetching the Meta ad-account list fails."""
    from mureo.auth_setup import list_meta_ad_accounts

    with patch("httpx.AsyncClient") as MockClient:
        instance = AsyncMock()
        instance.get = AsyncMock(side_effect=RuntimeError("api error"))
        instance.__aenter__ = AsyncMock(return_value=instance)
        instance.__aexit__ = AsyncMock(return_value=False)
        MockClient.return_value = instance

        with pytest.raises(RuntimeError, match="Failed to retrieve ad account list"):
            await list_meta_ad_accounts("test-token")


@pytest.mark.unit
@pytest.mark.asyncio
async def test_run_meta_oauth() -> None:
    """Full Meta OAuth flow."""
    from mureo.auth_setup import MetaOAuthResult, run_meta_oauth

    with (
        patch("mureo.auth_setup.OAuthCallbackServer") as MockServer,
        patch("mureo.auth_setup.webbrowser.open"),
        patch(
            "mureo.auth_setup._exchange_code_for_short_token",
            new_callable=AsyncMock,
            return_value="short-token",
        ),
        patch(
            "mureo.auth_setup._exchange_short_for_long_token",
            new_callable=AsyncMock,
            return_value=MetaOAuthResult(
                access_token="long-lived-tok", expires_in=5184000
            ),
        ),
    ):
        server_instance = MockServer.return_value
        server_instance.server.server_address = ("localhost", 9999)
        server_instance.error = None
        server_instance.authorization_code = "test-auth-code"
        # wait_for_callback returns immediately.
        server_instance.wait_for_callback = MagicMock()

        result = await run_meta_oauth(
            app_id="test-app-id",
            app_secret="test-app-secret",
        )

    assert isinstance(result, MetaOAuthResult)
    assert result.access_token == "long-lived-tok"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_run_meta_oauth_error() -> None:
    """When the Meta OAuth flow returns an error."""
    from mureo.auth_setup import run_meta_oauth

    with (
        patch("mureo.auth_setup.OAuthCallbackServer") as MockServer,
        patch("mureo.auth_setup.webbrowser.open"),
    ):
        server_instance = MockServer.return_value
        server_instance.server.server_address = ("localhost", 9999)
        server_instance.error = "access_denied"
        server_instance.authorization_code = None
        server_instance.wait_for_callback = MagicMock()

        with pytest.raises(RuntimeError, match="access_denied"):
            await run_meta_oauth(
                app_id="test-app-id",
                app_secret="test-app-secret",
            )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_run_meta_oauth_timeout() -> None:
    """When the Meta OAuth flow times out."""
    from mureo.auth_setup import run_meta_oauth

    with (
        patch("mureo.auth_setup.OAuthCallbackServer") as MockServer,
        patch("mureo.auth_setup.webbrowser.open"),
    ):
        server_instance = MockServer.return_value
        server_instance.server.server_address = ("localhost", 9999)
        server_instance.error = None
        server_instance.authorization_code = None  # timeout
        server_instance.wait_for_callback = MagicMock()

        with pytest.raises(RuntimeError, match="Authentication timed out"):
            await run_meta_oauth(
                app_id="test-app-id",
                app_secret="test-app-secret",
            )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_setup_meta_ads_flow(tmp_path: Path) -> None:
    """The complete Meta Ads setup flow."""
    from mureo.auth_setup import MetaOAuthResult, setup_meta_ads

    cred_path = tmp_path / "credentials.json"

    user_inputs = iter(["test-app-id", "test-app-secret"])

    mock_oauth_result = MetaOAuthResult(
        access_token="long-lived-token",
        expires_in=5184000,
    )

    mock_accounts = [
        {"id": "act_111", "name": "Account 1", "account_status": 1},
        {"id": "act_222", "name": "Account 2", "account_status": 1},
    ]

    with (
        patch("mureo.auth_setup.input_func", side_effect=user_inputs),
        patch(
            "mureo.auth_setup.run_meta_oauth",
            new_callable=AsyncMock,
            return_value=mock_oauth_result,
        ),
        patch(
            "mureo.meta_ads.accounts.list_meta_ad_accounts",
            new_callable=AsyncMock,
            return_value=mock_accounts,
        ),
        patch("mureo.auth_setup._select_account", return_value="act_222"),
    ):
        result = await setup_meta_ads(credentials_path=cred_path)

    assert result.access_token == "long-lived-token"
    assert result.app_id == "test-app-id"

    data = json.loads(cred_path.read_text(encoding="utf-8"))
    assert data["meta_ads"]["access_token"] == "long-lived-token"
    assert data["meta_ads"]["account_id"] == "act_222"
    assert result.account_id == data["meta_ads"]["account_id"]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_setup_meta_ads_single_account(tmp_path: Path) -> None:
    """A single account is auto-selected."""
    from mureo.auth_setup import MetaOAuthResult, setup_meta_ads

    cred_path = tmp_path / "credentials.json"

    user_inputs = iter(["test-app-id", "test-app-secret"])

    mock_oauth_result = MetaOAuthResult(
        access_token="long-lived-token",
        expires_in=5184000,
    )

    mock_accounts = [
        {"id": "act_111", "name": "Single Account", "account_status": 1},
    ]

    with (
        patch("mureo.auth_setup.input_func", side_effect=user_inputs),
        patch(
            "mureo.auth_setup.run_meta_oauth",
            new_callable=AsyncMock,
            return_value=mock_oauth_result,
        ),
        patch(
            "mureo.meta_ads.accounts.list_meta_ad_accounts",
            new_callable=AsyncMock,
            return_value=mock_accounts,
        ),
    ):
        result = await setup_meta_ads(credentials_path=cred_path)

    data = json.loads(cred_path.read_text(encoding="utf-8"))
    assert data["meta_ads"]["account_id"] == "act_111"
    # The returned credentials must describe the same account that was
    # persisted: a caller that trusts the return value would otherwise target
    # a different (or no) ad account than the one on disk.
    assert result.access_token == "long-lived-token"
    assert result.app_id == "test-app-id"
    assert result.account_id == data["meta_ads"]["account_id"]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_setup_meta_ads_no_accounts(tmp_path: Path) -> None:
    """RuntimeError when no accounts are found."""
    from mureo.auth_setup import MetaOAuthResult, setup_meta_ads

    cred_path = tmp_path / "credentials.json"

    user_inputs = iter(["test-app-id", "test-app-secret"])

    mock_oauth_result = MetaOAuthResult(
        access_token="long-lived-token",
        expires_in=5184000,
    )

    with (
        patch("mureo.auth_setup.input_func", side_effect=user_inputs),
        patch(
            "mureo.auth_setup.run_meta_oauth",
            new_callable=AsyncMock,
            return_value=mock_oauth_result,
        ),
        patch(
            "mureo.meta_ads.accounts.list_meta_ad_accounts",
            new_callable=AsyncMock,
            return_value=[],
        ),
        pytest.raises(RuntimeError, match="No ad accounts found"),
    ):
        await setup_meta_ads(credentials_path=cred_path)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_setup_meta_ads_cancel_selection(tmp_path: Path) -> None:
    """When account selection is cancelled, the default account is used."""
    from mureo.auth_setup import MetaOAuthResult, setup_meta_ads

    cred_path = tmp_path / "credentials.json"

    user_inputs = iter(["test-app-id", "test-app-secret"])

    mock_oauth_result = MetaOAuthResult(
        access_token="long-lived-token",
        expires_in=5184000,
    )

    mock_accounts = [
        {"id": "act_111", "name": "Account 1", "account_status": 1},
        {"id": "act_222", "name": "Account 2", "account_status": 1},
    ]

    with (
        patch("mureo.auth_setup.input_func", side_effect=user_inputs),
        patch(
            "mureo.auth_setup.run_meta_oauth",
            new_callable=AsyncMock,
            return_value=mock_oauth_result,
        ),
        patch(
            "mureo.meta_ads.accounts.list_meta_ad_accounts",
            new_callable=AsyncMock,
            return_value=mock_accounts,
        ),
        patch("mureo.auth_setup._select_account", return_value=None),
    ):
        result = await setup_meta_ads(credentials_path=cred_path)

    data = json.loads(cred_path.read_text(encoding="utf-8"))
    # On cancel, the first account is the default.
    assert data["meta_ads"]["account_id"] == "act_111"
    assert result.access_token == "long-lived-token"
    assert result.account_id == data["meta_ads"]["account_id"]


@pytest.mark.unit
def test_default_credentials_path() -> None:
    """Resolve the default path."""
    from mureo.core.secret_store import default_credentials_path

    path = default_credentials_path()
    assert path.name == "credentials.json"
    assert ".mureo" in str(path)


# ---------------------------------------------------------------------------
# #510 — a ``path=None`` setup save must land where the runtime reads
#
# ``mureo.auth``'s loaders resolve through the active ``RuntimeContext``'s
# ``SecretStore``, so a writer defaulting to the legacy
# ``~/.mureo/credentials.json`` writes where nobody reads whenever a
# ``mureo.runtime_context_factory`` relocates that store — the interactive
# setup wizard's flavour of the same split-brain the token-refresh writers
# had. ``save_credentials`` now defaults through
# ``mureo.core.runtime_context.runtime_credentials_path``.
#
# Entry-point stubs and the fake stores mirror
# ``tests/test_web_credentials_runtime_alignment.py``.
# ---------------------------------------------------------------------------


class _FakeEP:
    def __init__(self, name: str, target: Any) -> None:
        self.name = name
        self._target = target

    def load(self) -> Any:
        return self._target


def _patch_entry_points(monkeypatch: pytest.MonkeyPatch, eps: list[_FakeEP]) -> None:
    """Stub ``mureo.core.runtime_context.entry_points`` for the
    runtime-context factory group."""

    def fake_entry_points(*, group: str) -> list[_FakeEP]:
        assert group == "mureo.runtime_context_factory"
        return eps

    monkeypatch.setattr("mureo.core.runtime_context.entry_points", fake_entry_points)


@pytest.fixture()
def _reset_runtime_ctx() -> Iterator[None]:
    """Each test starts and ends with a clean resolver cache so the
    process-wide singleton cannot bleed between tests."""
    reset_runtime_context()
    yield
    reset_runtime_context()


def _pin_legacy_default(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point the legacy fallback at a tmp file so the real
    ``~/.mureo/credentials.json`` is never touched by these tests."""
    legacy = tmp_path / "legacy" / "credentials.json"
    monkeypatch.setattr(
        "mureo.core.runtime_context.default_credentials_path", lambda: legacy
    )
    return legacy


def _setup_google_creds() -> GoogleAdsCredentials:
    return GoogleAdsCredentials(
        developer_token="dev-tok",
        client_id="cid",
        client_secret="csec",
        refresh_token="rtok",
        login_customer_id="1234567890",
    )


@pytest.mark.unit
@pytest.mark.usefixtures("_reset_runtime_ctx")
def test_save_credentials_follows_declared_credentials_write_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A store advertising ``credentials_write_path`` steers the
    ``path=None`` save; the legacy default stays untouched."""
    from mureo.auth_setup import save_credentials

    legacy = _pin_legacy_default(monkeypatch, tmp_path)
    tenant = tmp_path / "tenant-a" / "credentials.json"

    class _LayeredSecretStore:
        """Filesystem-backed, but not a ``FilesystemSecretStore``."""

        credentials_write_path = tenant

        def load(self, key: str) -> dict[str, Any]:  # pragma: no cover
            return {}

        def save(self, key: str, value: dict[str, Any]) -> None:  # pragma: no cover
            return None

        def delete(self, key: str) -> None:  # pragma: no cover
            return None

    ctx = dataclasses.replace(
        default_runtime_context(), secret_store=_LayeredSecretStore()
    )
    _patch_entry_points(monkeypatch, [_FakeEP("tenant", lambda: ctx)])

    save_credentials(google=_setup_google_creds(), customer_id="1234567890")

    data = json.loads(tenant.read_text(encoding="utf-8"))
    assert data["google_ads"]["developer_token"] == "dev-tok"
    assert not legacy.exists()


@pytest.mark.unit
@pytest.mark.usefixtures("_reset_runtime_ctx")
def test_save_credentials_round_trips_through_the_runtime_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Save then load with ``path=None`` must see the same credentials —
    the wizard write and the runtime read agree on one location."""
    from mureo.auth import load_google_ads_credentials
    from mureo.auth_setup import save_credentials

    legacy = _pin_legacy_default(monkeypatch, tmp_path)
    tenant = tmp_path / "tenant-b" / "credentials.json"
    _patch_entry_points(
        monkeypatch,
        [_FakeEP("tenant", lambda: default_runtime_context(credentials_path=tenant))],
    )

    save_credentials(google=_setup_google_creds(), customer_id="1234567890")

    reloaded = load_google_ads_credentials()
    assert reloaded is not None
    assert reloaded.developer_token == "dev-tok"
    assert reloaded.customer_id == "1234567890"
    assert not legacy.exists()


@pytest.mark.unit
@pytest.mark.usefixtures("_reset_runtime_ctx")
def test_save_credentials_without_override_keeps_the_legacy_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No factory registered → single-backend installs keep writing
    ``~/.mureo/credentials.json`` exactly as before."""
    from mureo.auth_setup import save_credentials

    legacy = _pin_legacy_default(monkeypatch, tmp_path)
    _patch_entry_points(monkeypatch, [])

    save_credentials(google=_setup_google_creds(), customer_id="1234567890")

    data = json.loads(legacy.read_text(encoding="utf-8"))
    assert data["google_ads"]["developer_token"] == "dev-tok"


@pytest.mark.unit
@pytest.mark.usefixtures("_reset_runtime_ctx")
def test_save_credentials_explicit_path_wins_over_the_runtime_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The explicit-path branch is unchanged: a caller that names its own
    credentials file must not be redirected."""
    from mureo.auth_setup import save_credentials

    legacy = _pin_legacy_default(monkeypatch, tmp_path)
    tenant = tmp_path / "tenant-c" / "credentials.json"
    _patch_entry_points(
        monkeypatch,
        [_FakeEP("tenant", lambda: default_runtime_context(credentials_path=tenant))],
    )

    cred_path = tmp_path / "explicit" / "credentials.json"
    save_credentials(
        path=cred_path, google=_setup_google_creds(), customer_id="1234567890"
    )

    data = json.loads(cred_path.read_text(encoding="utf-8"))
    assert data["google_ads"]["developer_token"] == "dev-tok"
    assert not tenant.exists()
    assert not legacy.exists()


# ---------------------------------------------------------------------------
# Developer token optional in the terminal wizard (#751)
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.asyncio
async def test_setup_google_ads_flow_skips_developer_token(tmp_path: Path) -> None:
    """Pressing Enter at the Developer Token prompt is a valid answer.

    Google stopped issuing developer tokens on 2026-09-09, so the wizard
    must complete without one and must not write an empty key into the
    saved credentials.
    """
    from mureo.auth_setup import OAuthResult, setup_google_ads

    cred_path = tmp_path / "credentials.json"

    user_inputs = iter(
        [
            "",  # Developer Token — skipped
            "test-client-id.apps.googleusercontent.com",
            "test-client-secret",
        ]
    )

    mock_oauth_result = OAuthResult(
        refresh_token="1//test-refresh-token",
        access_token="ya29.test-access-token",
    )

    with (
        patch("mureo.auth_setup.input_func", side_effect=user_inputs),
        patch(
            "mureo.auth_setup.run_google_oauth",
            new_callable=AsyncMock,
            return_value=mock_oauth_result,
        ),
        patch(
            "mureo.google_ads.accounts.list_accessible_accounts",
            new_callable=AsyncMock,
            return_value=[],
        ),
    ):
        result = await setup_google_ads(credentials_path=cred_path)

    assert result.developer_token is None
    assert result.refresh_token == "1//test-refresh-token"

    data = json.loads(cred_path.read_text(encoding="utf-8"))
    assert "developer_token" not in data["google_ads"]
    assert data["google_ads"]["client_id"] == (
        "test-client-id.apps.googleusercontent.com"
    )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_setup_google_ads_flow_keeps_prior_developer_token(
    tmp_path: Path,
) -> None:
    """Re-running the wizard must not drop a legacy token already on disk.

    The operator who skips the (now optional) prompt is not asking for the
    harmless value they saved earlier to be deleted.
    """
    from mureo.auth_setup import OAuthResult, setup_google_ads

    cred_path = tmp_path / "credentials.json"
    cred_path.write_text(
        json.dumps(
            {
                "google_ads": {
                    "developer_token": "legacy-token",
                    "client_id": "old-cid",
                    "client_secret": "old-csec",
                    "refresh_token": "old-rtok",
                }
            }
        ),
        encoding="utf-8",
    )

    user_inputs = iter(["", "new-client-id", "new-client-secret"])

    mock_oauth_result = OAuthResult(
        refresh_token="1//new-refresh-token",
        access_token="ya29.new-access-token",
    )

    with (
        patch("mureo.auth_setup.input_func", side_effect=user_inputs),
        patch(
            "mureo.auth_setup.run_google_oauth",
            new_callable=AsyncMock,
            return_value=mock_oauth_result,
        ),
        patch(
            "mureo.google_ads.accounts.list_accessible_accounts",
            new_callable=AsyncMock,
            return_value=[],
        ),
    ):
        await setup_google_ads(credentials_path=cred_path)

    data = json.loads(cred_path.read_text(encoding="utf-8"))
    assert data["google_ads"]["developer_token"] == "legacy-token"
    assert data["google_ads"]["client_id"] == "new-client-id"


# ---------------------------------------------------------------------------
# GA4 credential file derived from the Google authorization (#938)
# ---------------------------------------------------------------------------

_GA4_CLIENT_ID = "123456789012-abc123.apps.googleusercontent.com"
_GA4_SCOPES = (
    "https://www.googleapis.com/auth/adwords",
    "https://www.googleapis.com/auth/analytics.readonly",
)


def _ga4_google_creds() -> GoogleAdsCredentials:
    return GoogleAdsCredentials(
        developer_token=None,
        client_id=_GA4_CLIENT_ID,
        client_secret="csec",
        refresh_token="rtok",
    )


@pytest.mark.unit
def test_save_credentials_with_the_analytics_scope_writes_the_ga4_section(
    tmp_path: Path,
) -> None:
    from mureo.auth_setup import save_credentials

    cred_path = tmp_path / "store" / "credentials.json"
    save_credentials(
        path=cred_path,
        google=_ga4_google_creds(),
        google_granted_scopes=_GA4_SCOPES,
    )

    adc = tmp_path / "store" / ("credentials" + ADC_SUFFIX)
    data = json.loads(cred_path.read_text(encoding="utf-8"))
    assert data["ga4"] == {
        "service_account_path": str(adc),
        "project_id": "123456789012",
    }
    adc_data = json.loads(adc.read_text(encoding="utf-8"))
    assert adc_data["type"] == "authorized_user"
    assert adc_data["refresh_token"] == "rtok"


@pytest.mark.unit
def test_save_credentials_without_granted_scopes_writes_nothing_for_ga4(
    tmp_path: Path,
) -> None:
    from mureo.auth_setup import save_credentials

    cred_path = tmp_path / "store" / "credentials.json"
    save_credentials(path=cred_path, google=_ga4_google_creds())

    data = json.loads(cred_path.read_text(encoding="utf-8"))
    assert "ga4" not in data
    assert not (tmp_path / "store" / ("credentials" + ADC_SUFFIX)).exists()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_setup_google_ads_passes_the_granted_scopes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from mureo.auth_setup import OAuthResult, setup_google_ads

    cred_path = tmp_path / "store" / "credentials.json"
    user_inputs = iter(["", _GA4_CLIENT_ID, "csec"])
    oauth_result = OAuthResult(
        refresh_token="1//rtok", access_token="ya29.a", granted_scopes=_GA4_SCOPES
    )

    with (
        patch("mureo.auth_setup.input_func", side_effect=user_inputs),
        patch(
            "mureo.auth_setup.run_google_oauth",
            new_callable=AsyncMock,
            return_value=oauth_result,
        ),
        patch(
            "mureo.google_ads.accounts.list_accessible_accounts",
            new_callable=AsyncMock,
            return_value=[],
        ),
    ):
        await setup_google_ads(credentials_path=cred_path)

    data = json.loads(cred_path.read_text(encoding="utf-8"))
    assert data["ga4"]["project_id"] == "123456789012"
    assert "mureo providers add ga4-official" in capsys.readouterr().out
