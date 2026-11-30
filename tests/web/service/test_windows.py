"""Windows Task Scheduler backend for ``mureo service`` (#241 Phase 2, #1075).

The Windows auto-start backend registers an on-logon Scheduled Task named
``MureoConfigure`` via ``schtasks`` so the headless configure daemon runs
at login. There is no unit file — installed-ness is queried with
``schtasks /Query``. These tests pin:

* ``task_definition_xml`` builds a task whose logon trigger and principal
  are the installing user (registrable without elevation), runs with least
  privilege, keeps running on battery and has no run-time limit;
* ``install`` runs ``schtasks /Create /TN MureoConfigure /XML <file> /F``
  (fixed argv, ``shell=False``, UTF-16 file removed afterwards) then
  ``schtasks /Run``, and fails when ``/Run`` fails;
* ``uninstall`` runs ``schtasks /Delete /TN MureoConfigure /F`` and is a
  clean no-op when the task does not exist;
* a failure on a task that already exists carries the hint for a task
  registered from an elevated shell;
* ``status`` reports installed (``/Query`` exit 0) and running (ping);
* graceful degradation — missing ``schtasks`` / nonzero create → structured
  error, never a traceback.

All ``subprocess`` calls are mocked, except one test that registers a
uniquely named task and runs only on the Windows CI runner.
"""

from __future__ import annotations

import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest

from mureo.web.service import windows

_NS_URI = "{http://schemas.microsoft.com/windows/2004/02/mit/task}"
_NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}


def _ok(stdout: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout, stderr="")


def _fail(stderr: str = "boom") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr=stderr)


def _parse(doc: str) -> ET.Element:
    # ElementTree rejects a ``str`` that carries an encoding declaration.
    return ET.fromstring(doc.encode("utf-16"))


@pytest.fixture
def home(tmp_path: Path) -> Path:
    h = tmp_path / "home"
    (h / ".mureo").mkdir(parents=True)
    return h


@pytest.fixture
def user_env(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setattr(windows, "current_user_id", lambda: "DOMAIN\\alice")
    return "DOMAIN\\alice"


def _find(root: ET.Element, path: str) -> ET.Element:
    """Return the element at ``path`` (``t:``-prefixed) or fail the test."""
    elem = root.find(path, _NS)
    assert elem is not None, path
    return elem


def _text(root: ET.Element, path: str) -> str | None:
    return _find(root, path).text


@pytest.mark.unit
class TestTaskDefinitionXml:
    def test_task_name_constant(self) -> None:
        assert windows.TASK_NAME == "MureoConfigure"

    def test_starts_with_utf16_declaration(self) -> None:
        doc = windows.task_definition_xml(user_id="DOMAIN\\alice")
        assert doc.startswith('<?xml version="1.0" encoding="UTF-16"?>')

    def test_logon_trigger_and_principal_are_the_given_user(self) -> None:
        root = _parse(windows.task_definition_xml(user_id="DOMAIN\\alice"))
        assert root.tag == f"{_NS_URI}Task"
        assert _text(root, "t:Triggers/t:LogonTrigger/t:UserId") == "DOMAIN\\alice"
        assert _text(root, "t:Triggers/t:LogonTrigger/t:Enabled") == "true"
        principal = _find(root, "t:Principals/t:Principal")
        assert principal.get("id") == "Author"
        assert _text(principal, "t:UserId") == "DOMAIN\\alice"
        assert _text(principal, "t:LogonType") == "InteractiveToken"
        assert _text(principal, "t:RunLevel") == "LeastPrivilege"

    def test_settings_keep_a_long_running_daemon_alive(self) -> None:
        root = _parse(windows.task_definition_xml(user_id="DOMAIN\\alice"))
        settings = _find(root, "t:Settings")
        assert _text(settings, "t:DisallowStartIfOnBatteries") == "false"
        assert _text(settings, "t:StopIfGoingOnBatteries") == "false"
        assert _text(settings, "t:ExecutionTimeLimit") == "PT0S"
        assert _text(settings, "t:MultipleInstancesPolicy") == "IgnoreNew"

    def test_action_runs_serve_with_current_interpreter(self) -> None:
        root = _parse(windows.task_definition_xml(user_id="DOMAIN\\alice"))
        actions = _find(root, "t:Actions")
        assert actions.get("Context") == "Author"
        assert _text(actions, "t:Exec/t:Command") == sys.executable
        assert (
            _text(actions, "t:Exec/t:Arguments")
            == "-m mureo configure --serve --port 7613"
        )

    def test_port_is_respected(self) -> None:
        root = _parse(windows.task_definition_xml(user_id="DOMAIN\\alice", port=9001))
        assert (
            _text(root, "t:Actions/t:Exec/t:Arguments")
            == "-m mureo configure --serve --port 9001"
        )

    def test_markup_characters_are_escaped(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        exe = "C:\\A&B <x>\\python.exe"
        monkeypatch.setattr(sys, "executable", exe)
        doc = windows.task_definition_xml(user_id="DOM&<AIN>\\al&ice")
        assert "A&amp;B &lt;x&gt;" in doc
        root = _parse(doc)
        assert _text(root, "t:Triggers/t:LogonTrigger/t:UserId") == "DOM&<AIN>\\al&ice"
        assert _text(root, "t:Principals/t:Principal/t:UserId") == "DOM&<AIN>\\al&ice"
        assert _text(root, "t:Actions/t:Exec/t:Command") == exe


@pytest.mark.unit
class TestCurrentUserId:
    @pytest.mark.skipif(sys.platform == "win32", reason="non-Windows behavior")
    def test_none_off_windows(self) -> None:
        assert windows.current_user_id() is None

    @pytest.mark.skipif(sys.platform != "win32", reason="reads the Windows token")
    def test_token_name_on_windows(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # The environment is not the source: a wrong USERNAME must not leak in.
        monkeypatch.setenv("USERNAME", "not-the-token-user")
        user_id = windows.current_user_id()
        assert user_id is not None
        domain, _, user = user_id.partition("\\")
        assert domain
        assert user
        assert user != "not-the-token-user"


@pytest.mark.unit
class TestInstall:
    def test_install_registers_xml_then_runs(self, home: Path, user_env: str) -> None:
        seen: dict[str, object] = {}

        def fake_run(argv: list[str]) -> subprocess.CompletedProcess[str]:
            if "/Create" in argv:
                path = Path(argv[argv.index("/XML") + 1])
                seen["path"] = path
                seen["exists"] = path.is_file()
                seen["raw"] = path.read_bytes()
            return _ok()

        with patch.object(windows, "_run", side_effect=fake_run) as mock_run:
            result = windows.install(home=home, port=7613)

        assert result.ok is True
        assert result.message == "task created"
        argvs = [c.args[0] for c in mock_run.call_args_list]
        path = seen["path"]
        assert isinstance(path, Path)
        assert argvs[0] == [
            "schtasks",
            "/Create",
            "/TN",
            windows.TASK_NAME,
            "/XML",
            str(path),
            "/F",
        ]
        assert argvs[1] == ["schtasks", "/Run", "/TN", windows.TASK_NAME]
        assert seen["exists"] is True
        raw = seen["raw"]
        assert isinstance(raw, bytes)
        assert raw[:2] in (b"\xff\xfe", b"\xfe\xff")
        expected = windows.task_definition_xml(user_id=user_env, port=7613)
        assert raw.decode("utf-16") == expected
        assert not path.exists()
        assert not path.parent.exists()

    def test_install_uses_no_shell(self, home: Path, user_env: str) -> None:
        with patch.object(windows.subprocess, "run", return_value=_ok()) as mock_run:
            result = windows.install(home=home, port=7613)
        assert result.ok is True
        flat = [tok for c in mock_run.call_args_list for tok in c.args[0]]
        assert "/SC" not in flat
        assert "/TR" not in flat
        for c in mock_run.call_args_list:
            assert c.kwargs.get("shell", False) is False

    def test_install_is_idempotent_with_force_flag(
        self, home: Path, user_env: str
    ) -> None:
        """``/F`` overwrites an existing task, so re-install is clean."""
        with patch.object(windows.subprocess, "run", return_value=_ok()):
            first = windows.install(home=home, port=7613)
            second = windows.install(home=home, port=7613)
        assert first.ok is True
        assert second.ok is True

    def test_install_reports_run_failure(self, home: Path, user_env: str) -> None:
        with patch.object(windows, "_run", side_effect=[_ok(), _fail(" no start ")]):
            result = windows.install(home=home, port=7613)
        assert result.ok is False
        assert result.message == "task created, but starting it failed: no start"

    def test_install_without_user_identity_never_calls_schtasks(
        self, home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(windows, "current_user_id", lambda: None)
        with patch.object(windows.subprocess, "run") as mock_run:
            result = windows.install(home=home, port=7613)
        assert result.ok is False
        assert "cannot determine the current Windows user" in result.message
        mock_run.assert_not_called()

    def test_create_failure_on_existing_task_appends_hint(
        self, home: Path, user_env: str
    ) -> None:
        # /Create fails, then /Query finds the task.
        with patch.object(windows, "_run", side_effect=[_fail("denied"), _ok()]):
            result = windows.install(home=home, port=7613)
        assert result.ok is False
        assert result.message == f"denied {windows.ELEVATED_TASK_HINT}"

    def test_create_failure_without_task_returns_raw_detail(
        self, home: Path, user_env: str
    ) -> None:
        # /Create fails, /Query does not find the task, no /Run.
        with patch.object(
            windows, "_run", side_effect=[_fail("bad xml"), _fail("absent")]
        ) as mock_run:
            result = windows.install(home=home, port=7613)
        assert result.ok is False
        assert result.message == "bad xml"
        flat = [tok for c in mock_run.call_args_list for tok in c.args[0]]
        assert "/Run" not in flat

    def test_install_handles_missing_schtasks(self, home: Path, user_env: str) -> None:
        with patch.object(
            windows.subprocess, "run", side_effect=FileNotFoundError("schtasks")
        ):
            result = windows.install(home=home, port=7613)
        assert result.ok is False
        assert result.message == "schtasks not found on PATH"


@pytest.mark.unit
class TestUninstall:
    def test_uninstall_deletes_task(self, home: Path) -> None:
        # /Query (exists) then /Delete.
        with patch.object(
            windows.subprocess, "run", side_effect=[_ok(), _ok()]
        ) as mock_run:
            result = windows.uninstall(home=home)
        assert result.ok is True
        flat = [tok for c in mock_run.call_args_list for tok in c.args[0]]
        assert "/Delete" in flat
        assert windows.TASK_NAME in flat

    def test_uninstall_delete_failure_appends_hint(self, home: Path) -> None:
        # schtasks error text is localized, so the hint is added for any
        # /Delete failure rather than matched on the message.
        with patch.object(
            windows.subprocess,
            "run",
            side_effect=[_ok(), _fail("ERROR: Access is denied.\n")],
        ):
            result = windows.uninstall(home=home)
        assert result.ok is False
        assert result.message == (
            f"ERROR: Access is denied. {windows.ELEVATED_TASK_HINT}"
        )

    def test_uninstall_not_installed_is_clean_noop(self, home: Path) -> None:
        # /Query returns nonzero — task absent → no /Delete.
        with patch.object(
            windows.subprocess, "run", return_value=_fail("not found")
        ) as mock_run:
            result = windows.uninstall(home=home)
        assert result.ok is True
        flat = [tok for c in mock_run.call_args_list for tok in c.args[0]]
        assert "/Delete" not in flat

    def test_uninstall_handles_missing_schtasks(self, home: Path) -> None:
        with patch.object(
            windows.subprocess, "run", side_effect=FileNotFoundError("schtasks")
        ):
            result = windows.uninstall(home=home)
        assert result.ok is False
        assert result.message


@pytest.mark.skipif(
    sys.platform != "win32" or not os.environ.get("CI"),
    reason="registers a real scheduled task; runs only on the Windows CI runner",
)
class TestRealScheduler:
    def test_registered_task_keeps_definition(self) -> None:
        user_id = windows.current_user_id()
        assert user_id is not None
        name = f"MureoConfigureTest-{uuid4().hex[:8]}"
        try:
            created = windows._register_task(
                name, windows.task_definition_xml(user_id=user_id)
            )
            assert created.returncode == 0, created.stderr or created.stdout
            query = subprocess.run(  # noqa: S603 — fixed argv, shell=False
                ["schtasks", "/Query", "/TN", name, "/XML"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            assert query.returncode == 0, query.stderr or query.stdout
            root = _parse(query.stdout.lstrip())
            assert _text(root, "t:Triggers/t:LogonTrigger/t:UserId")
            settings = _find(root, "t:Settings")
            assert _text(settings, "t:DisallowStartIfOnBatteries") == "false"
            assert _text(settings, "t:StopIfGoingOnBatteries") == "false"
            assert _text(settings, "t:ExecutionTimeLimit") == "PT0S"
        finally:
            subprocess.run(  # noqa: S603 — fixed argv, shell=False
                ["schtasks", "/Delete", "/TN", name, "/F"],
                capture_output=True,
                text=True,
                check=False,
            )


@pytest.mark.unit
class TestStatus:
    def test_status_installed_and_running(self, home: Path) -> None:
        with (
            patch.object(windows.subprocess, "run", return_value=_ok()),
            patch.object(windows, "probe_mureo_instance", return_value=True),
        ):
            result = windows.status(home=home, port=7613)
        assert result.installed is True
        assert result.running is True
        assert result.url == "http://127.0.0.1:7613/"

    def test_status_not_installed(self, home: Path) -> None:
        with (
            patch.object(windows.subprocess, "run", return_value=_fail("absent")),
            patch.object(windows, "probe_mureo_instance", return_value=False),
        ):
            result = windows.status(home=home, port=7613)
        assert result.installed is False
        assert result.running is False

    def test_status_missing_schtasks_reports_not_installed(self, home: Path) -> None:
        with (
            patch.object(windows.subprocess, "run", side_effect=FileNotFoundError("x")),
            patch.object(windows, "probe_mureo_instance", return_value=False),
        ):
            result = windows.status(home=home, port=7613)
        assert result.installed is False


@pytest.mark.unit
class TestRestart:
    """``restart`` ends the running task instance, then runs a fresh one."""

    def test_restart_ends_and_runs_task(self, home: Path) -> None:
        # query (found) → /End → /Run
        with patch.object(
            windows.subprocess, "run", side_effect=[_ok(), _ok(), _ok()]
        ) as mock_run:
            result = windows.restart(home=home, port=7613)
        assert result.ok
        assert result.message == "restarted"
        argvs = [c.args[0] for c in mock_run.call_args_list]
        assert any("/End" in a and windows.TASK_NAME in a for a in argvs)
        assert any("/Run" in a and windows.TASK_NAME in a for a in argvs)

    def test_restart_not_installed_is_clear_error(self, home: Path) -> None:
        with patch.object(windows.subprocess, "run", return_value=_fail("not found")):
            result = windows.restart(home=home, port=7613)
        assert not result.ok
        assert "not installed" in result.message

    def test_restart_reports_error_on_run_failure(self, home: Path) -> None:
        # query (found) → /End ok → /Run fails
        with patch.object(
            windows.subprocess, "run", side_effect=[_ok(), _ok(), _fail("denied")]
        ):
            result = windows.restart(home=home, port=7613)
        assert not result.ok
        assert "denied" in result.message

    def test_restart_ignores_end_failure(self, home: Path) -> None:
        # query (found) -> /End fails (task not running) -> /Run ok: still ok.
        with patch.object(
            windows.subprocess, "run", side_effect=[_ok(), _fail("not running"), _ok()]
        ):
            result = windows.restart(home=home, port=7613)
        assert result.ok
        assert result.message == "restarted"

    def test_restart_handles_missing_schtasks(self, home: Path) -> None:
        with patch.object(
            windows.subprocess, "run", side_effect=FileNotFoundError("schtasks")
        ):
            result = windows.restart(home=home, port=7613)
        assert not result.ok
        assert "schtasks not found" in result.message
