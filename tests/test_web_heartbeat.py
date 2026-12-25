"""The configure server's idle limit and ``POST /api/heartbeat``.

``mureo configure`` stops after ``--timeout-seconds`` without activity from
the page, not after that long since launch: an open page sends a heartbeat
every 30 seconds, and every POST that passes the Host, JSON and CSRF gates
counts as activity. A GET never does — any page in the browser can send one
to the loopback port, and it must not be able to keep the server running.

The wait loop is driven with a scripted idle reading, so no test waits for
a real limit.
"""

from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest

from mureo import __version__
from mureo.web import server
from mureo.web.server import ConfigureWizard
from tests.web_support import get_ok, post, post_ok

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path


class _ScriptedWizard:
    """The two members the wait loop reads, with idle readings given in
    advance; a reading past the end of the script fails the test."""

    def __init__(self, idle: Iterable[float]) -> None:
        self.stop_event = threading.Event()
        self._idle = iter(idle)
        self.reads = 0

    def idle_seconds(self) -> float:
        self.reads += 1
        return next(self._idle)


def _age(wizard: ConfigureWizard, seconds: float) -> None:
    """Move the wizard's last activity ``seconds`` into the past.

    A real sleep would be compared against the platform clock's resolution,
    which on Windows is coarser than a short sleep.
    """
    with wizard._activity_lock:
        wizard._last_activity -= seconds


@pytest.fixture
def fast_ticks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server, "_COOKED_REASSERT_SECONDS", 0.001)


@pytest.mark.unit
class TestIdleClock:
    def test_idle_time_grows_and_activity_resets_it(self, tmp_path: Path) -> None:
        wiz = ConfigureWizard(home=tmp_path)
        _age(wiz, 100.0)
        assert wiz.idle_seconds() >= 100.0
        wiz.note_activity()
        assert wiz.idle_seconds() < 100.0

    def test_a_new_wizard_counts_as_active(self, tmp_path: Path) -> None:
        assert ConfigureWizard(home=tmp_path).idle_seconds() < 1.0


@pytest.mark.unit
@pytest.mark.usefixtures("fast_ticks")
class TestWaitForStop:
    def test_stops_once_the_page_has_been_idle_for_the_limit(self) -> None:
        wiz = _ScriptedWizard([1.0, 5.0, 9.9, 10.0])
        with patch.object(server, "force_cooked_mode"):
            server._wait_for_stop(wiz, 10.0, None)  # type: ignore[arg-type]
        assert wiz.reads == 4

    def test_activity_pushes_the_stop_back(self) -> None:
        """Idle time falls back to zero after each activity, so a page in
        use keeps the server running well past the limit since launch."""
        wiz = _ScriptedWizard([9.0, 0.0, 9.0, 0.0, 9.0, 10.5])
        with patch.object(server, "force_cooked_mode"):
            server._wait_for_stop(wiz, 10.0, None)  # type: ignore[arg-type]
        assert wiz.reads == 6

    def test_a_stop_request_ends_the_wait_before_the_limit(self) -> None:
        wiz = _ScriptedWizard([0.0])
        wiz.stop_event.set()
        server._wait_for_stop(wiz, 10.0, None)  # type: ignore[arg-type]
        assert wiz.reads == 0

    def test_no_limit_never_stops_on_its_own(self) -> None:
        wiz = _ScriptedWizard([])
        with patch.object(server, "force_cooked_mode") as cooked:
            waiter = threading.Thread(
                target=server._wait_for_stop, args=(wiz, None, None), daemon=True
            )
            waiter.start()
            deadline = time.monotonic() + 5.0
            while cooked.call_count < 2 and time.monotonic() < deadline:
                time.sleep(0.01)
            assert waiter.is_alive()
            wiz.stop_event.set()
            waiter.join(timeout=1.0)
        assert not waiter.is_alive()
        assert wiz.reads == 0
        assert cooked.call_count >= 2

    def test_reasserts_cooked_mode_on_every_tick(self) -> None:
        wiz = _ScriptedWizard([0.0, 0.0, 0.0, 10.0])
        with patch.object(server, "force_cooked_mode") as cooked:
            server._wait_for_stop(wiz, 10.0, 7)  # type: ignore[arg-type]
        assert cooked.call_count == 3
        cooked.assert_called_with(7)


@pytest.mark.unit
class TestActivityIsAGatedPost:
    def test_a_valid_post_is_activity(self, wizard: ConfigureWizard) -> None:
        with patch.object(wizard, "note_activity") as noted:
            post_ok(wizard, "/api/heartbeat")
        noted.assert_called_once_with()

    def test_a_get_is_not_activity(self, wizard: ConfigureWizard) -> None:
        with patch.object(wizard, "note_activity") as noted:
            get_ok(wizard, "/api/ping")
            get_ok(wizard, "/api/csrf")
        noted.assert_not_called()

    def test_a_post_with_a_wrong_csrf_token_is_not_activity(
        self, wizard: ConfigureWizard
    ) -> None:
        with patch.object(wizard, "note_activity") as noted:
            status, body = post(wizard, "/api/heartbeat", csrf="not-the-token")
        assert (status, body) == (403, {"error": "csrf_invalid"})
        noted.assert_not_called()

    def test_a_post_with_a_bad_body_is_not_activity(
        self, wizard: ConfigureWizard
    ) -> None:
        with patch.object(wizard, "note_activity") as noted:
            status, _body = post(wizard, "/api/heartbeat", raw_body=b"{not json")
        assert status == 400
        noted.assert_not_called()

    def test_a_heartbeat_resets_the_idle_time(self, wizard: ConfigureWizard) -> None:
        _age(wizard, 100.0)
        post_ok(wizard, "/api/heartbeat")
        assert wizard.idle_seconds() < 100.0


@pytest.mark.unit
class TestHeartbeatRoute:
    def test_answers_ok_with_the_installed_version(
        self, wizard: ConfigureWizard
    ) -> None:
        assert post_ok(wizard, "/api/heartbeat") == {
            "status": "ok",
            "version": __version__,
        }

    def test_reports_the_same_version_as_ping(self, wizard: ConfigureWizard) -> None:
        ping = get_ok(wizard, "/api/ping")
        assert post_ok(wizard, "/api/heartbeat")["version"] == ping["version"]

    def test_the_body_is_ignored(self, wizard: ConfigureWizard) -> None:
        body = post_ok(wizard, "/api/heartbeat", {"anything": [1, 2]})
        assert body["status"] == "ok"
