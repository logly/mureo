"""``mureo.providers.hosted_signin``: start a hosted provider's sign-in on Codex.

Every subprocess here is a fake: ``codex mcp list --json`` is answered by a
patched ``subprocess.run`` and the sign-in process by a patched
``subprocess.Popen`` whose ``wait`` blocks on an event, so the grace period
and the watchdog run on real (tiny) timeouts without a real process.
"""

from __future__ import annotations

import atexit
import importlib
import json
import logging
import subprocess
import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest

from mureo.providers import catalog, config_writer, hosted_signin
from mureo.providers.catalog import ProviderSpec

_TIKTOK_URL = "https://business-api.tiktok.com/open_mcp/tt-ads-mcp-layer"
_CODEX = "/usr/bin/codex"


class FakeProc:
    """A sign-in process that runs until told to exit."""

    def __init__(self, argv: list[str], exit_code: int | None, **kwargs: Any) -> None:
        self.argv = argv
        self.kwargs = kwargs
        self.pid = 4242
        self.signals: list[str] = []
        self.exits_on_terminate = True
        self.returncode: int | None = None
        self._done = threading.Event()
        if exit_code is not None:
            self._exit(exit_code)

    def _exit(self, code: int) -> None:
        self.returncode = code
        self._done.set()

    def wait(self, timeout: float | None = None) -> int:
        if not self._done.wait(timeout):
            raise subprocess.TimeoutExpired(self.argv, timeout or 0)
        assert self.returncode is not None
        return self.returncode

    def poll(self) -> int | None:
        return self.returncode if self._done.is_set() else None

    def terminate(self) -> None:
        self.signals.append("terminate")
        if self.exits_on_terminate:
            self._exit(-15)

    def kill(self) -> None:
        self.signals.append("kill")
        self._exit(-9)


class Spawner:
    """Stands in for ``subprocess.Popen`` and records every process."""

    def __init__(self) -> None:
        self.procs: list[FakeProc] = []
        self.exit_codes: list[int | None] = []
        self.error: OSError | None = None

    def __call__(self, argv: list[str], **kwargs: Any) -> FakeProc:
        if self.error is not None:
            raise self.error
        code = self.exit_codes.pop(0) if self.exit_codes else None
        proc = FakeProc(list(argv), code, **kwargs)
        self.procs.append(proc)
        return proc


@pytest.fixture(autouse=True)
def _single_process_stop(monkeypatch: pytest.MonkeyPatch) -> None:
    """End sign-ins without the tree-ending command unless a test opts in.

    The fake processes carry a made-up pid; the tree-ending path hands a
    pid to ``taskkill``, which on a Windows machine would act on whatever
    real process holds it.
    """
    monkeypatch.setattr(hosted_signin, "_ends_tree", lambda: False)


@pytest.fixture
def spawner(monkeypatch: pytest.MonkeyPatch) -> Any:
    fake = Spawner()
    monkeypatch.setattr(hosted_signin.subprocess, "Popen", fake)
    monkeypatch.setattr(hosted_signin, "_SIGNIN_GRACE_S", 0.01)
    monkeypatch.setattr(hosted_signin, "_SIGNIN_TIMEOUT_S", 30.0)
    monkeypatch.setattr(hosted_signin, "_TERMINATE_WAIT_S", 0.05)
    yield fake
    hosted_signin.stop_all_signins()
    for proc in fake.procs:
        proc._exit(0)  # release any watchdog still waiting


def _listing(
    monkeypatch: pytest.MonkeyPatch,
    entries: Any,
    *,
    rc: int = 0,
    raw: str | None = None,
) -> list[list[str]]:
    calls: list[list[str]] = []
    monkeypatch.setattr(config_writer.shutil, "which", lambda _name: _CODEX)
    stdout = raw if raw is not None else json.dumps(entries)

    def fake_run(argv: list[str], **_: Any) -> SimpleNamespace:
        calls.append(list(argv))
        return SimpleNamespace(returncode=rc, stdout=stdout, stderr="")

    monkeypatch.setattr(config_writer.subprocess, "run", fake_run)
    return calls


def _entry(
    *,
    name: Any = "tiktok-ads",
    url: str = _TIKTOK_URL,
    enabled: bool = True,
    auth_status: str = "not_logged_in",
) -> dict[str, Any]:
    return {
        "name": name,
        "enabled": enabled,
        "transport": {"type": "streamable_http", "url": url},
        "auth_status": auth_status,
    }


def _tiktok() -> ProviderSpec:
    return catalog.get_provider("tiktok-ads-official")


def _start(spec: ProviderSpec | None = None, host: str = "codex") -> str:
    return hosted_signin.start_hosted_signin(spec or _tiktok(), host)


@pytest.mark.unit
class TestNotSupported:
    @pytest.mark.parametrize("host", ["claude-code", "claude-desktop", "vscode"])
    def test_other_hosts(
        self, monkeypatch: pytest.MonkeyPatch, spawner: Spawner, host: str
    ) -> None:
        calls = _listing(monkeypatch, [])

        assert _start(host=host) == "not_supported"
        assert calls == [] and spawner.procs == []

    def test_a_provider_without_dynamic_client_registration(
        self, monkeypatch: pytest.MonkeyPatch, spawner: Spawner
    ) -> None:
        calls = _listing(monkeypatch, [])

        assert _start(catalog.get_provider("meta-ads-official")) == "not_supported"
        assert calls == [] and spawner.procs == []

    def test_a_spec_with_no_url(
        self, monkeypatch: pytest.MonkeyPatch, spawner: Spawner
    ) -> None:
        calls = _listing(monkeypatch, [])
        spec = ProviderSpec(
            id="tiktok-ads-official",
            display_name="x",
            install_kind="hosted_http",
            install_argv=(),
            mcp_server_config={"type": "http"},
            required_env=(),
            notes="",
            coexists_with_mureo_platform=None,
        )

        assert _start(spec) == "not_supported"
        assert calls == [] and spawner.procs == []


@pytest.mark.unit
def test_no_cli_when_no_executable_is_found(
    monkeypatch: pytest.MonkeyPatch, spawner: Spawner
) -> None:
    monkeypatch.setattr(config_writer.shutil, "which", lambda _name: None)

    assert _start() == "no_cli"
    assert spawner.procs == []


@pytest.mark.unit
class TestListing:
    def test_reads_the_listing_with_the_list_timeout(
        self, monkeypatch: pytest.MonkeyPatch, spawner: Spawner
    ) -> None:
        seen: list[Any] = []
        monkeypatch.setattr(config_writer.shutil, "which", lambda _name: _CODEX)

        def fake_run(argv: list[str], **kwargs: Any) -> SimpleNamespace:
            seen.append((list(argv), kwargs.get("timeout")))
            return SimpleNamespace(returncode=0, stdout="[]", stderr="")

        monkeypatch.setattr(config_writer.subprocess, "run", fake_run)
        _start()

        assert seen == [([_CODEX, "mcp", "list", "--json"], 15)]

    @pytest.mark.parametrize(
        ("rc", "raw"),
        [(1, "[]"), (0, "not json"), (0, '{"servers": []}')],
        ids=["nonzero", "not-json", "not-a-list"],
    )
    def test_failed_when_unreadable(
        self, monkeypatch: pytest.MonkeyPatch, spawner: Spawner, rc: int, raw: str
    ) -> None:
        _listing(monkeypatch, None, rc=rc, raw=raw)

        assert _start() == "failed"
        assert spawner.procs == []

    def test_failed_when_the_listing_times_out(
        self, monkeypatch: pytest.MonkeyPatch, spawner: Spawner
    ) -> None:
        monkeypatch.setattr(config_writer.shutil, "which", lambda _name: _CODEX)

        def fake_run(argv: list[str], **_: Any) -> Any:
            raise subprocess.TimeoutExpired(argv, 15)

        monkeypatch.setattr(config_writer.subprocess, "run", fake_run)

        assert _start() == "failed"
        assert spawner.procs == []

    def test_already_connected_spawns_nothing(
        self, monkeypatch: pytest.MonkeyPatch, spawner: Spawner
    ) -> None:
        _listing(monkeypatch, [_entry(auth_status="o_auth")])

        assert _start() == "already_connected"
        assert spawner.procs == []


@pytest.mark.unit
class TestWhichCommand:
    def test_adds_the_server_when_nothing_is_registered(
        self, monkeypatch: pytest.MonkeyPatch, spawner: Spawner
    ) -> None:
        _listing(monkeypatch, [])

        assert _start() == "started"
        (proc,) = spawner.procs
        assert proc.argv == [_CODEX, "mcp", "add", "tiktok-ads", "--url", _TIKTOK_URL]
        assert proc.kwargs == {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "shell": False,
        }

    def test_logs_in_to_an_enabled_entry_for_the_endpoint(
        self, monkeypatch: pytest.MonkeyPatch, spawner: Spawner
    ) -> None:
        _listing(monkeypatch, [_entry(name="my-tiktok")])

        assert _start() == "started"
        assert spawner.procs[0].argv == [_CODEX, "mcp", "login", "my-tiktok"]

    def test_a_disabled_entry_of_our_name_is_not_overwritten(
        self, monkeypatch: pytest.MonkeyPatch, spawner: Spawner
    ) -> None:
        # `codex mcp add` would replace it, switch it on and drop its settings.
        _listing(monkeypatch, [_entry(enabled=False)])

        assert _start() == "server_disabled"
        assert spawner.procs == []

    def test_a_disabled_entry_under_another_name_does_not_block_the_add(
        self, monkeypatch: pytest.MonkeyPatch, spawner: Spawner
    ) -> None:
        _listing(monkeypatch, [_entry(name="old-tiktok", enabled=False)])

        assert _start() == "started"
        assert spawner.procs[0].argv[2:4] == ["add", "tiktok-ads"]

    @pytest.mark.parametrize("name", [None, "", 7, "-x", "--help"])
    def test_an_unusable_entry_name_is_not_passed_to_login(
        self, monkeypatch: pytest.MonkeyPatch, spawner: Spawner, name: Any
    ) -> None:
        _listing(monkeypatch, [_entry(name=name)])

        assert _start() == "started"
        assert spawner.procs[0].argv[2:4] == ["add", "tiktok-ads"]

    @pytest.mark.parametrize(
        "entry",
        [
            _entry(url="https://example.com/other-mcp"),
            {"name": "tiktok-ads", "enabled": True, "transport": {"type": "stdio"}},
            _entry(url="https://example.com/other-mcp", enabled=False),
        ],
        ids=["other-url", "stdio", "other-url-disabled"],
    )
    def test_name_conflict_when_our_name_holds_another_server(
        self, monkeypatch: pytest.MonkeyPatch, spawner: Spawner, entry: Any
    ) -> None:
        _listing(monkeypatch, [entry])

        assert _start() == "name_conflict"
        assert spawner.procs == []

    def test_login_wins_over_a_name_conflict(
        self, monkeypatch: pytest.MonkeyPatch, spawner: Spawner
    ) -> None:
        _listing(
            monkeypatch,
            [_entry(url="https://example.com/other-mcp"), _entry(name="tt")],
        )

        assert _start() == "started"
        assert spawner.procs[0].argv[2:] == ["login", "tt"]


@pytest.mark.unit
class TestSpawn:
    def test_a_quick_nonzero_exit_is_failed(
        self, monkeypatch: pytest.MonkeyPatch, spawner: Spawner
    ) -> None:
        _listing(monkeypatch, [])
        spawner.exit_codes = [1]

        assert _start() == "failed"
        assert hosted_signin._running == {}

    def test_a_quick_zero_exit_is_started(
        self, monkeypatch: pytest.MonkeyPatch, spawner: Spawner
    ) -> None:
        _listing(monkeypatch, [])
        spawner.exit_codes = [0]

        assert _start() == "started"
        assert hosted_signin._running == {}

    def test_a_running_process_is_kept(
        self, monkeypatch: pytest.MonkeyPatch, spawner: Spawner
    ) -> None:
        _listing(monkeypatch, [])

        assert _start() == "started"
        assert hosted_signin._running == {"tiktok-ads-official": spawner.procs[0]}

    def test_oserror_is_failed_and_logged(
        self,
        monkeypatch: pytest.MonkeyPatch,
        spawner: Spawner,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        _listing(monkeypatch, [])
        spawner.error = PermissionError("denied")

        with caplog.at_level(logging.ERROR, logger="mureo.providers.hosted_signin"):
            assert _start() == "failed"
        assert any(record.exc_info for record in caplog.records)
        assert hosted_signin._running == {}

    def test_starting_again_ends_the_previous_process(
        self, monkeypatch: pytest.MonkeyPatch, spawner: Spawner
    ) -> None:
        _listing(monkeypatch, [])

        assert _start() == "started"
        assert _start() == "started"
        first, second = spawner.procs
        assert first.signals == ["terminate"]
        assert second.signals == []
        assert hosted_signin._running == {"tiktok-ads-official": second}

    def test_stop_all_ends_every_running_process(
        self, monkeypatch: pytest.MonkeyPatch, spawner: Spawner
    ) -> None:
        _listing(monkeypatch, [])
        _start()

        hosted_signin.stop_all_signins()

        assert spawner.procs[0].signals == ["terminate"]
        assert hosted_signin._running == {}

    def test_stop_all_is_the_exit_hook(self) -> None:
        calls: list[Any] = []
        original = atexit.register
        try:
            atexit.register = calls.append  # type: ignore[assignment]
            # Re-running the module body only re-registers the hook; the
            # function object it registers is the public one.
            module = importlib.reload(hosted_signin)
        finally:
            atexit.register = original  # type: ignore[assignment]
        assert calls == [module.stop_all_signins]

    def test_a_newer_start_within_the_grace_period_is_not_a_failure(
        self, monkeypatch: pytest.MonkeyPatch, spawner: Spawner
    ) -> None:
        _listing(monkeypatch, [])
        outcomes: list[str] = []
        pressed: list[bool] = []
        original = spawner.__call__

        def first_then_second(argv: list[str], **kwargs: Any) -> FakeProc:
            proc = original(argv, **kwargs)
            if len(spawner.procs) == 1:
                real_wait = proc.wait

                def wait(timeout: float | None = None) -> int:
                    # The user presses Connect again while this one is in
                    # its grace period: the newer start terminates it.
                    if not pressed:
                        pressed.append(True)
                        outcomes.append(_start())
                    return real_wait(timeout)

                proc.wait = wait  # type: ignore[method-assign]
            return proc

        monkeypatch.setattr(hosted_signin.subprocess, "Popen", first_then_second)

        assert _start() == "started"
        first, second = spawner.procs
        assert outcomes == ["started"]
        assert first.signals == ["terminate"]
        assert hosted_signin._running == {"tiktok-ads-official": second}


@pytest.mark.unit
@pytest.mark.parametrize(
    ("platform", "expected"), [("win32", True), ("linux", False), ("darwin", False)]
)
def test_only_windows_ends_the_tree(
    monkeypatch: pytest.MonkeyPatch, platform: str, expected: bool
) -> None:
    monkeypatch.undo()  # drop the autouse stand-in: this reads the real rule
    monkeypatch.setattr(hosted_signin.sys, "platform", platform)
    assert hosted_signin._ends_tree() is expected


@pytest.mark.unit
class TestStopOnWindows:
    """``codex`` on PATH can be ``codex.cmd``: the child is ``cmd.exe`` and
    ending it alone leaves the real process listening, so Windows ends the
    whole tree."""

    def _running_proc(self) -> FakeProc:
        return FakeProc(["codex"], None)

    def test_windows_ends_the_tree_with_taskkill(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        proc = self._running_proc()
        seen: list[Any] = []

        def fake_run(argv: list[str], **kwargs: Any) -> SimpleNamespace:
            seen.append((list(argv), kwargs))
            proc._exit(1)
            return SimpleNamespace(returncode=0)

        monkeypatch.setattr(hosted_signin, "_ends_tree", lambda: True)
        monkeypatch.setattr(hosted_signin.subprocess, "run", fake_run)
        monkeypatch.setattr(hosted_signin, "_TERMINATE_WAIT_S", 0.05)

        hosted_signin._stop(proc)  # type: ignore[arg-type]

        assert proc.signals == []
        ((argv, kwargs),) = seen
        assert argv == ["taskkill", "/T", "/F", "/PID", "4242"]
        assert kwargs["shell"] is False
        assert kwargs["check"] is False
        assert kwargs["timeout"] == 0.05
        assert kwargs["stdin"] is subprocess.DEVNULL
        assert kwargs["stdout"] is subprocess.DEVNULL
        assert kwargs["stderr"] is subprocess.DEVNULL

    @pytest.mark.parametrize(
        "error",
        [OSError("missing"), subprocess.TimeoutExpired(["taskkill"], 0.05)],
        ids=["oserror", "timeout"],
    )
    def test_a_failing_taskkill_is_logged_and_falls_back_to_kill(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
        error: Exception,
    ) -> None:
        proc = self._running_proc()

        def fake_run(argv: list[str], **_: Any) -> Any:
            raise error

        monkeypatch.setattr(hosted_signin, "_ends_tree", lambda: True)
        monkeypatch.setattr(hosted_signin.subprocess, "run", fake_run)
        monkeypatch.setattr(hosted_signin, "_TERMINATE_WAIT_S", 0.05)

        with caplog.at_level(logging.WARNING, logger="mureo.providers.hosted_signin"):
            hosted_signin._stop(proc)  # type: ignore[arg-type]

        assert proc.signals == ["kill"]
        assert any(type(error).__name__ in r.getMessage() for r in caplog.records)
        assert not any(r.exc_info for r in caplog.records)

    def test_posix_terminates_without_taskkill(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        proc = self._running_proc()

        def fake_run(argv: list[str], **_: Any) -> Any:
            raise AssertionError("taskkill must not run off Windows")

        monkeypatch.setattr(hosted_signin, "_ends_tree", lambda: False)
        monkeypatch.setattr(hosted_signin.subprocess, "run", fake_run)

        hosted_signin._stop(proc)  # type: ignore[arg-type]

        assert proc.signals == ["terminate"]


def _wait_until(predicate: Any, limit: float = 2.0) -> bool:
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


@pytest.mark.unit
class TestWatchdog:
    def test_an_overdue_sign_in_is_terminated(
        self, monkeypatch: pytest.MonkeyPatch, spawner: Spawner
    ) -> None:
        _listing(monkeypatch, [])
        monkeypatch.setattr(hosted_signin, "_SIGNIN_TIMEOUT_S", 0.05)

        assert _start() == "started"
        proc = spawner.procs[0]
        assert _wait_until(lambda: hosted_signin._running == {})
        assert proc.signals == ["terminate"]

    def test_a_process_that_ignores_terminate_is_killed(
        self, monkeypatch: pytest.MonkeyPatch, spawner: Spawner
    ) -> None:
        _listing(monkeypatch, [])
        monkeypatch.setattr(hosted_signin, "_SIGNIN_TIMEOUT_S", 0.05)
        original = spawner.__call__

        def stubborn(argv: list[str], **kwargs: Any) -> FakeProc:
            proc = original(argv, **kwargs)
            proc.exits_on_terminate = False
            return proc

        monkeypatch.setattr(hosted_signin.subprocess, "Popen", stubborn)

        assert _start() == "started"
        proc = spawner.procs[0]
        assert _wait_until(lambda: hosted_signin._running == {})
        assert proc.signals == ["terminate", "kill"]

    def test_a_finished_sign_in_is_forgotten(
        self, monkeypatch: pytest.MonkeyPatch, spawner: Spawner
    ) -> None:
        _listing(monkeypatch, [])

        assert _start() == "started"
        spawner.procs[0]._exit(0)

        assert _wait_until(lambda: hosted_signin._running == {})
        assert spawner.procs[0].signals == []
