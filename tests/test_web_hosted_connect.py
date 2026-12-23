"""The Connect action for a hosted provider and its route.

``connect_hosted_provider`` maps each ``HostedSigninOutcome`` of
``mureo.providers.hosted_signin.start_hosted_signin`` to the configure UI's
``ActionResult``; ``POST /api/providers/connect`` sends it. The sign-in
itself is faked throughout — no process is started.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest

from mureo.providers import hosted_signin
from mureo.web.action_result import ActionResult
from mureo.web.hosted_connect import connect_hosted_provider
from tests.web_support import post

if TYPE_CHECKING:
    from mureo.web.server import ConfigureWizard

_TIKTOK = "tiktok-ads-official"


def _fake_start(
    monkeypatch: pytest.MonkeyPatch, outcome: str, calls: list[Any] | None = None
) -> None:
    def fake(spec: Any, host: str) -> str:
        if calls is not None:
            calls.append((spec.id, host))
        return outcome

    monkeypatch.setattr(hosted_signin, "start_hosted_signin", fake)


@pytest.mark.unit
class TestConnectHostedProvider:
    @pytest.mark.parametrize(
        ("outcome", "expected"),
        [
            ("started", ActionResult(status="ok", detail=_TIKTOK)),
            (
                "already_connected",
                ActionResult(status="noop", detail="already_connected"),
            ),
            ("no_cli", ActionResult(status="manual", detail=_TIKTOK)),
            ("not_supported", ActionResult.refused("connect_not_supported")),
            ("name_conflict", ActionResult.refused("server_name_conflict")),
            ("server_disabled", ActionResult.refused("server_disabled")),
            ("failed", ActionResult.failed("signin_start_failed")),
        ],
    )
    def test_each_outcome_maps_to_its_result(
        self, monkeypatch: pytest.MonkeyPatch, outcome: str, expected: ActionResult
    ) -> None:
        _fake_start(monkeypatch, outcome)

        assert connect_hosted_provider(_TIKTOK, host="codex") == expected

    def test_host_and_spec_are_passed_through(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: list[Any] = []
        _fake_start(monkeypatch, "started", calls)

        connect_hosted_provider(_TIKTOK, host="codex")
        connect_hosted_provider(_TIKTOK)

        assert calls == [(_TIKTOK, "codex"), (_TIKTOK, "claude-code")]

    def test_unknown_provider_is_refused(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: list[Any] = []
        _fake_start(monkeypatch, "started", calls)

        result = connect_hosted_provider("no-such-provider", host="codex")

        assert result == ActionResult.refused("unknown_provider")
        assert calls == []

    def test_a_provider_that_is_not_hosted_is_refused(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: list[Any] = []
        _fake_start(monkeypatch, "started", calls)

        result = connect_hosted_provider("google-ads-official", host="codex")

        assert result == ActionResult.refused("not_hosted")
        assert calls == []

    def test_an_exception_is_an_internal_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def boom(spec: Any, host: str) -> str:
            raise RuntimeError("unexpected")

        monkeypatch.setattr(hosted_signin, "start_hosted_signin", boom)

        result = connect_hosted_provider(_TIKTOK, host="codex")

        assert result == ActionResult.failed("internal_error", "RuntimeError")


@pytest.mark.unit
class TestConnectRoute:
    ROUTE = "/api/providers/connect"

    def test_provider_id_is_required(self, wizard: ConfigureWizard) -> None:
        with patch("mureo.web.hosted_connect.connect_hosted_provider") as mock:
            status, body = post(wizard, self.ROUTE, {"host": "codex"})

        assert (status, body) == (400, {"error": "provider_id_required"})
        mock.assert_not_called()

    def test_starts_the_sign_in_for_the_payload_host(
        self, wizard: ConfigureWizard, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: list[Any] = []
        _fake_start(monkeypatch, "started", calls)

        status, body = post(
            wizard, self.ROUTE, {"provider_id": _TIKTOK, "host": "codex"}
        )

        assert (status, body) == (200, {"status": "ok", "detail": _TIKTOK})
        assert calls == [(_TIKTOK, "codex")]
        assert wizard.session.host == "codex"

    def test_a_name_conflict_is_a_400(
        self, wizard: ConfigureWizard, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _fake_start(monkeypatch, "name_conflict")

        status, body = post(
            wizard, self.ROUTE, {"provider_id": _TIKTOK, "host": "codex"}
        )

        assert (status, body) == (400, {"error": "server_name_conflict"})

    def test_absent_host_uses_the_session_host(
        self, wizard: ConfigureWizard, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: list[Any] = []
        _fake_start(monkeypatch, "not_supported", calls)

        status, _body = post(wizard, self.ROUTE, {"provider_id": _TIKTOK})

        assert status == 400
        assert calls == [(_TIKTOK, "claude-code")]
