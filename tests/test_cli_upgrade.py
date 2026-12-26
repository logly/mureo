"""Tests for ``mureo upgrade`` — pipx venv-aware bulk upgrade command.

Implements the contract described in issue #177:

- ``mureo upgrade``           → upgrade ``mureo`` itself
- ``mureo upgrade <pkg>``     → upgrade a specific package in the same venv
- ``mureo upgrade --all``     → upgrade ``mureo`` + every installed ``mureo-*``
- ``mureo upgrade --dry-run`` → print the pip command without invoking it

The unit-of-isolation is ``mureo.cli.upgrade_cmd``:

* ``sys.executable`` is the source of truth for the target venv.
* ``importlib.metadata.distributions()`` is used to discover ``mureo-*``
  packages (PEP 503 canonicalised name match — exact ``mureo`` or
  ``mureo-<rest>``; prefix squatters such as ``mureology`` must be
  excluded).
* Package names are validated with a PEP 503 regex and pip is always
  invoked with a ``--`` sentinel so that operator-supplied input cannot
  be parsed as a pip option / VCS URL / PEP 508 marker.
* If ``python -m pip --version`` exits non-zero with ``No module named
  pip`` on stderr we bootstrap with ``ensurepip`` once and retry; any
  other failure is surfaced verbatim.
* pip itself is upgraded before the packages (#910); a failed self-upgrade
  is reported on stderr and the package upgrade still runs.
* pip's exit code is propagated as the CLI exit code.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock

import pytest
from typer.testing import CliRunner

# Captured at import time — before the autouse ``_no_real_post_upgrade``
# fixture replaces the module attribute — so the wiring test can exercise
# the real function.
from mureo.cli.upgrade_cmd import (  # noqa: N812 — deliberate constant casing
    _post_upgrade_refresh as _REAL_POST_UPGRADE_REFRESH,
)
from tests.credential_guard_support import pre_tool_use

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path


@dataclass(frozen=True)
class _FakeDist:
    """Stand-in for ``importlib.metadata.Distribution`` used by tests."""

    name: str

    @property
    def metadata(self) -> dict[str, str]:
        return {"Name": self.name}


def _is_package_install(cmd: list[str]) -> bool:
    """True for the package ``pip install``, not the pip self-upgrade (#910).

    Only the package install carries the ``--`` sentinel before its targets.
    """
    return "install" in cmd and "--" in cmd


def _runner() -> CliRunner:
    return CliRunner()


def _app() -> Any:
    from mureo.cli.main import app

    return app


@pytest.fixture
def fake_distributions(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Patch ``importlib.metadata.distributions`` used by upgrade_cmd."""

    state: dict[str, list[_FakeDist]] = {"dists": []}

    def _set(names: Iterable[str]) -> None:
        state["dists"] = [_FakeDist(name=n) for n in names]

    def _distributions() -> list[_FakeDist]:
        return state["dists"]

    monkeypatch.setattr(
        "mureo.installed_packages.metadata.distributions", _distributions
    )
    return _set


@pytest.fixture
def fake_pip(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Patch ``subprocess.run`` inside upgrade_cmd.

    Default behaviour: ``pip --version`` is healthy, ``pip install`` exits 0.
    Tests override ``return_value`` or ``side_effect`` to drive scenarios.
    """

    def _default(
        cmd: list[str], *_: Any, **__: Any
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, returncode=0, stdout="", stderr="")

    mock = MagicMock(side_effect=_default)
    monkeypatch.setattr("mureo.cli.upgrade_cmd.subprocess.run", mock)
    return mock


# ---------------------------------------------------------------------------
# Default invocation — upgrade mureo itself
# ---------------------------------------------------------------------------


def test_upgrade_default_upgrades_mureo_self(fake_pip: MagicMock) -> None:
    result = _runner().invoke(_app(), ["upgrade"])

    assert result.exit_code == 0, result.stderr
    install_calls = [
        c for c in fake_pip.call_args_list if _is_package_install(c.args[0])
    ]
    assert len(install_calls) == 1
    cmd = install_calls[0].args[0]
    assert cmd[:3] == [sys.executable, "-m", "pip"]
    assert "install" in cmd
    assert "--upgrade" in cmd
    # Sentinel guard must precede every target.
    assert "--" in cmd
    assert cmd[-1] == "mureo"


def test_pip_version_probe_captures_as_utf8(fake_pip: MagicMock) -> None:
    """The ``pip --version`` availability probe must decode output as UTF-8,
    not the locale codec (cp932 on a Japanese Windows) — otherwise capturing
    pip's output raises UnicodeDecodeError and ``mureo upgrade`` dies there."""
    _runner().invoke(_app(), ["upgrade"])

    version_calls = [c for c in fake_pip.call_args_list if c.args[0][-1] == "--version"]
    assert version_calls, "expected a `pip --version` probe"
    assert version_calls[0].kwargs["encoding"] == "utf-8"
    assert version_calls[0].kwargs["errors"] == "replace"


def test_every_pip_subprocess_forces_utf8_child_stdio(fake_pip: MagicMock) -> None:
    """Every pip / ensurepip subprocess must pass an ``env`` that forces the
    CHILD to encode its stdio as UTF-8 — on a Japanese Windows pip otherwise
    crashes encoding non-cp932 output (e.g. U+00B7) before we read it. Guards
    all of `_pip_is_available`, `_run_pip_install`, and `_bootstrap_pip`."""
    _runner().invoke(_app(), ["upgrade", "--all"])

    assert fake_pip.call_args_list, "expected at least one pip subprocess"
    for call in fake_pip.call_args_list:
        env = call.kwargs.get("env")
        assert env is not None, f"pip call missing env: {call.args[0]}"
        assert env["PYTHONIOENCODING"] == "utf-8:replace"
        assert env["PYTHONUTF8"] == "1"


# ---------------------------------------------------------------------------
# Explicit package + version pin
# ---------------------------------------------------------------------------


def test_upgrade_named_package_with_version(fake_pip: MagicMock) -> None:
    result = _runner().invoke(_app(), ["upgrade", "mureo-acme-bridge==1.2.3"])

    assert result.exit_code == 0, result.stderr
    install_cmd = [
        c.args[0] for c in fake_pip.call_args_list if _is_package_install(c.args[0])
    ][0]
    assert install_cmd[-1] == "mureo-acme-bridge==1.2.3"
    assert install_cmd[install_cmd.index("--") + 1 :] == ["mureo-acme-bridge==1.2.3"]


# ---------------------------------------------------------------------------
# --all discovery
# ---------------------------------------------------------------------------


def test_upgrade_all_discovers_mureo_and_mureo_prefixed(
    fake_pip: MagicMock, fake_distributions: Any
) -> None:
    fake_distributions(
        [
            "mureo",
            "Mureo-Acme-Bridge",  # case + separator variants must normalise
            "mureo_lineyahoo_bridge",
            "mureology",  # squatter — must NOT be picked up
            "mureoextras",  # squatter — must NOT be picked up
            "unrelated-pkg",
        ]
    )

    result = _runner().invoke(_app(), ["upgrade", "--all"])

    assert result.exit_code == 0, result.stderr
    install_cmd = [
        c.args[0] for c in fake_pip.call_args_list if _is_package_install(c.args[0])
    ][0]
    targets = install_cmd[install_cmd.index("--") + 1 :]
    assert set(targets) == {
        "mureo",
        "mureo-acme-bridge",
        "mureo-lineyahoo-bridge",
    }
    # mureo itself must always be present and ideally first for readability.
    assert "mureo" in targets


def test_upgrade_all_invokes_pip_once_for_atomic_resolution(
    fake_pip: MagicMock, fake_distributions: Any
) -> None:
    fake_distributions(["mureo", "mureo-a", "mureo-b", "mureo-c"])

    _runner().invoke(_app(), ["upgrade", "--all"])

    install_calls = [
        c for c in fake_pip.call_args_list if _is_package_install(c.args[0])
    ]
    assert (
        len(install_calls) == 1
    ), "pip must be called once so resolver sees the full set"


# ---------------------------------------------------------------------------
# Argument injection guards
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "hostile",
    [
        "-r/etc/passwd",
        "--index-url=http://attacker/",
        "pkg @ git+https://attacker/x.git",
        "pkg; python_version<'3.0'",
        "pkg[extras]",
        "../mureo",
        "",
        "mureo plus space",
    ],
)
def test_upgrade_rejects_hostile_package_specs(
    fake_pip: MagicMock, hostile: str
) -> None:
    result = _runner().invoke(_app(), ["upgrade", hostile])

    assert result.exit_code != 0
    install_calls = [c for c in fake_pip.call_args_list if "install" in c.args[0]]
    assert install_calls == [], "pip must not be invoked for hostile input"


# ---------------------------------------------------------------------------
# --dry-run prints the command and does not invoke pip install
# ---------------------------------------------------------------------------


def test_upgrade_dry_run_does_not_invoke_pip_install(fake_pip: MagicMock) -> None:
    result = _runner().invoke(_app(), ["upgrade", "--dry-run"])

    assert result.exit_code == 0, result.stderr
    install_calls = [c for c in fake_pip.call_args_list if "install" in c.args[0]]
    assert install_calls == []
    assert "pip" in result.stdout
    assert "install" in result.stdout
    assert "--upgrade" in result.stdout
    assert "mureo" in result.stdout


# ---------------------------------------------------------------------------
# ensurepip fallback — only when pip is missing
# ---------------------------------------------------------------------------


def test_upgrade_bootstraps_pip_when_missing(fake_pip: MagicMock) -> None:
    calls: list[list[str]] = []
    state = {"bootstrapped": False}

    def _side_effect(
        cmd: list[str], *_: Any, **__: Any
    ) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        if cmd[-2:] == ["pip", "--version"]:
            if state["bootstrapped"]:
                return subprocess.CompletedProcess(
                    cmd, returncode=0, stdout="pip 24.0", stderr=""
                )
            return subprocess.CompletedProcess(
                cmd, returncode=1, stdout="", stderr="No module named pip\n"
            )
        if "ensurepip" in cmd:
            state["bootstrapped"] = True
            return subprocess.CompletedProcess(cmd, returncode=0, stdout="", stderr="")
        return subprocess.CompletedProcess(cmd, returncode=0, stdout="", stderr="")

    fake_pip.side_effect = _side_effect

    result = _runner().invoke(_app(), ["upgrade"])

    assert result.exit_code == 0, result.stderr
    # ensurepip must be invoked exactly once before pip install proceeds.
    ensurepip_calls = [c for c in calls if "ensurepip" in c]
    assert len(ensurepip_calls) == 1
    assert ensurepip_calls[0] == [sys.executable, "-m", "ensurepip", "--upgrade"]
    # pip install must still run after the bootstrap, with the original target.
    install_cmds = [c for c in calls if _is_package_install(c)]
    assert len(install_cmds) == 1
    assert install_cmds[0][-1] == "mureo"
    assert "--upgrade" in install_cmds[0]


def test_upgrade_does_not_bootstrap_on_other_pip_errors(fake_pip: MagicMock) -> None:
    calls: list[list[str]] = []

    def _side_effect(
        cmd: list[str], *_: Any, **__: Any
    ) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        if cmd[-2:] == ["pip", "--version"]:
            return subprocess.CompletedProcess(
                cmd,
                returncode=1,
                stdout="",
                stderr="PermissionError: [Errno 13] Permission denied\n",
            )
        return subprocess.CompletedProcess(cmd, returncode=0, stdout="", stderr="")

    fake_pip.side_effect = _side_effect

    result = _runner().invoke(_app(), ["upgrade"])

    assert result.exit_code != 0
    ensurepip_calls = [c for c in calls if "ensurepip" in c]
    assert ensurepip_calls == []


# ---------------------------------------------------------------------------
# pip exit code propagation
# ---------------------------------------------------------------------------


def test_upgrade_propagates_pip_exit_code(fake_pip: MagicMock) -> None:
    def _side_effect(
        cmd: list[str], *_: Any, **__: Any
    ) -> subprocess.CompletedProcess[str]:
        if _is_package_install(cmd):
            return subprocess.CompletedProcess(
                cmd, returncode=42, stdout="", stderr="boom"
            )
        return subprocess.CompletedProcess(cmd, returncode=0, stdout="", stderr="")

    fake_pip.side_effect = _side_effect

    result = _runner().invoke(_app(), ["upgrade"])

    assert result.exit_code == 42


# ---------------------------------------------------------------------------
# pip self-upgrade before the packages (#910)
# ---------------------------------------------------------------------------


_SELF_UPGRADE_CMD = [sys.executable, "-m", "pip", "install", "--upgrade", "pip"]


def test_dry_run_prints_pip_self_upgrade_before_install(fake_pip: MagicMock) -> None:
    result = _runner().invoke(_app(), ["upgrade", "--dry-run"])

    assert result.exit_code == 0, result.stderr
    assert fake_pip.call_args_list == []
    lines = result.stdout.splitlines()
    assert lines == [
        shlex.join(_SELF_UPGRADE_CMD),
        shlex.join(
            [sys.executable, "-m", "pip", "install", "--upgrade", "--", "mureo"]
        ),
    ]


def test_upgrade_self_upgrades_pip_before_installing_packages(
    fake_pip: MagicMock,
) -> None:
    result = _runner().invoke(_app(), ["upgrade"])

    assert result.exit_code == 0, result.stderr
    install_cmds = [
        c.args[0] for c in fake_pip.call_args_list if "install" in c.args[0]
    ]
    assert install_cmds == [
        _SELF_UPGRADE_CMD,
        [sys.executable, "-m", "pip", "install", "--upgrade", "--", "mureo"],
    ]


def test_failed_pip_self_upgrade_warns_and_still_installs(
    fake_pip: MagicMock,
) -> None:
    def _side_effect(
        cmd: list[str], *_: Any, **__: Any
    ) -> subprocess.CompletedProcess[str]:
        if cmd == _SELF_UPGRADE_CMD:
            return subprocess.CompletedProcess(cmd, returncode=1, stdout="", stderr="")
        if _is_package_install(cmd):
            return subprocess.CompletedProcess(cmd, returncode=3, stdout="", stderr="")
        return subprocess.CompletedProcess(cmd, returncode=0, stdout="", stderr="")

    fake_pip.side_effect = _side_effect

    result = _runner().invoke(_app(), ["upgrade"])

    assert (
        "pip self-upgrade failed with exit code 1; "
        "continuing with the installed pip." in result.stderr
    )
    assert [
        c.args[0] for c in fake_pip.call_args_list if _is_package_install(c.args[0])
    ]
    # The CLI exit code is the package install's, not the self-upgrade's.
    assert result.exit_code == 3


def test_pip_self_upgrade_oserror_warns_and_still_installs(
    fake_pip: MagicMock,
) -> None:
    def _side_effect(
        cmd: list[str], *_: Any, **__: Any
    ) -> subprocess.CompletedProcess[str]:
        if cmd == _SELF_UPGRADE_CMD:
            raise OSError("no such executable")
        if _is_package_install(cmd):
            return subprocess.CompletedProcess(cmd, returncode=3, stdout="", stderr="")
        return subprocess.CompletedProcess(cmd, returncode=0, stdout="", stderr="")

    fake_pip.side_effect = _side_effect

    result = _runner().invoke(_app(), ["upgrade"])

    assert (
        "pip self-upgrade failed with OSError; "
        "continuing with the installed pip." in result.stderr
    )
    assert [
        c.args[0] for c in fake_pip.call_args_list if _is_package_install(c.args[0])
    ]
    # The CLI exit code is the package install's.
    assert result.exit_code == 3


# ---------------------------------------------------------------------------
# Conflicting flags
# ---------------------------------------------------------------------------


def test_upgrade_rejects_all_with_explicit_packages(fake_pip: MagicMock) -> None:
    result = _runner().invoke(_app(), ["upgrade", "--all", "mureo-foo"])

    assert result.exit_code != 0
    install_calls = [c for c in fake_pip.call_args_list if "install" in c.args[0]]
    assert install_calls == []


# ---------------------------------------------------------------------------
# Belt-and-braces: --all always includes mureo even if dist metadata hides it
# ---------------------------------------------------------------------------


def test_upgrade_all_always_includes_mureo_self(
    fake_pip: MagicMock, fake_distributions: Any
) -> None:
    # Simulate an editable / source checkout where mureo's own dist-info
    # is not visible to importlib.metadata.
    fake_distributions(["mureo-foo"])

    result = _runner().invoke(_app(), ["upgrade", "--all"])

    assert result.exit_code == 0, result.stderr
    install_cmd = [
        c.args[0] for c in fake_pip.call_args_list if _is_package_install(c.args[0])
    ][0]
    targets = install_cmd[install_cmd.index("--") + 1 :]
    assert targets[0] == "mureo"
    assert "mureo-foo" in targets


def test_upgrade_all_dedups_case_and_separator_variants(
    fake_pip: MagicMock, fake_distributions: Any
) -> None:
    fake_distributions(["mureo-foo", "mureo_foo", "Mureo.Foo"])

    result = _runner().invoke(_app(), ["upgrade", "--all"])

    assert result.exit_code == 0, result.stderr
    install_cmd = [
        c.args[0] for c in fake_pip.call_args_list if _is_package_install(c.args[0])
    ][0]
    targets = install_cmd[install_cmd.index("--") + 1 :]
    # mureo (belt-and-braces) + exactly one mureo-foo, no duplicates.
    assert targets.count("mureo-foo") == 1
    assert sorted(targets) == ["mureo", "mureo-foo"]


# ---------------------------------------------------------------------------
# Dry-run still validates hostile input
# ---------------------------------------------------------------------------


def test_upgrade_dry_run_still_rejects_hostile_input(fake_pip: MagicMock) -> None:
    result = _runner().invoke(_app(), ["upgrade", "--dry-run", "-r/etc/passwd"])

    assert result.exit_code != 0


def test_upgrade_rejects_double_equals(fake_pip: MagicMock) -> None:
    result = _runner().invoke(_app(), ["upgrade", "mureo==1.0==2.0"])

    assert result.exit_code != 0
    install_calls = [c for c in fake_pip.call_args_list if "install" in c.args[0]]
    assert install_calls == []


# ---------------------------------------------------------------------------
# sys.executable invariant: every captured cmd targets the running python
# ---------------------------------------------------------------------------


def test_upgrade_always_targets_sys_executable(fake_pip: MagicMock) -> None:
    _runner().invoke(_app(), ["upgrade"])

    for call in fake_pip.call_args_list:
        cmd = call.args[0]
        assert (
            cmd[0] == sys.executable
        ), f"command must start with sys.executable, got {cmd!r}"


# ---------------------------------------------------------------------------
# ensurepip succeeds but pip is still broken → clean error, no install attempt
# ---------------------------------------------------------------------------


def test_upgrade_aborts_if_pip_still_missing_after_bootstrap(
    fake_pip: MagicMock,
) -> None:
    calls: list[list[str]] = []

    def _side_effect(
        cmd: list[str], *_: Any, **__: Any
    ) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        if cmd[-2:] == ["pip", "--version"]:
            return subprocess.CompletedProcess(
                cmd, returncode=1, stdout="", stderr="No module named pip\n"
            )
        if "ensurepip" in cmd:
            return subprocess.CompletedProcess(cmd, returncode=0, stdout="", stderr="")
        return subprocess.CompletedProcess(cmd, returncode=0, stdout="", stderr="")

    fake_pip.side_effect = _side_effect

    result = _runner().invoke(_app(), ["upgrade"])

    assert result.exit_code != 0
    install_calls = [c for c in calls if "install" in c and "ensurepip" not in c]
    assert (
        install_calls == []
    ), "must not attempt `pip install` if pip is still broken post-bootstrap"


def test_upgrade_propagates_ensurepip_failure(fake_pip: MagicMock) -> None:
    def _side_effect(
        cmd: list[str], *_: Any, **__: Any
    ) -> subprocess.CompletedProcess[str]:
        if cmd[-2:] == ["pip", "--version"]:
            return subprocess.CompletedProcess(
                cmd, returncode=1, stdout="", stderr="No module named pip\n"
            )
        if "ensurepip" in cmd:
            return subprocess.CompletedProcess(
                cmd, returncode=7, stdout="", stderr="boom"
            )
        return subprocess.CompletedProcess(cmd, returncode=0, stdout="", stderr="")

    fake_pip.side_effect = _side_effect

    result = _runner().invoke(_app(), ["upgrade"])

    assert result.exit_code == 7


# ---------------------------------------------------------------------------
# Post-upgrade refresh — re-deploy skills + restart the always-on service so a
# successful `mureo upgrade` actually takes effect (Part 2).
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _no_real_post_upgrade(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Neutralise the real post-upgrade refresh by default.

    Every successful-upgrade test would otherwise run the REAL refresh —
    copying skills into the developer's `~/.claude/skills` and querying /
    restarting a real OS service. Patch it to a mock; the wiring tests assert
    against this mock, and the helper tests exercise the inner functions in
    isolation.
    """
    mock = MagicMock()
    monkeypatch.setattr("mureo.cli.upgrade_cmd._post_upgrade_refresh", mock)
    return mock


def test_successful_upgrade_runs_post_upgrade_refresh(
    fake_pip: MagicMock, _no_real_post_upgrade: MagicMock
) -> None:
    result = _runner().invoke(_app(), ["upgrade"])
    assert result.exit_code == 0, result.stderr
    _no_real_post_upgrade.assert_called_once()


def test_no_refresh_flag_skips_post_upgrade_refresh(
    fake_pip: MagicMock, _no_real_post_upgrade: MagicMock
) -> None:
    result = _runner().invoke(_app(), ["upgrade", "--no-refresh"])
    assert result.exit_code == 0, result.stderr
    _no_real_post_upgrade.assert_not_called()


def test_dry_run_skips_post_upgrade_refresh(
    fake_pip: MagicMock, _no_real_post_upgrade: MagicMock
) -> None:
    result = _runner().invoke(_app(), ["upgrade", "--dry-run"])
    assert result.exit_code == 0, result.stderr
    _no_real_post_upgrade.assert_not_called()


def test_failed_upgrade_skips_post_upgrade_refresh(
    fake_pip: MagicMock, _no_real_post_upgrade: MagicMock
) -> None:
    """A non-zero pip install aborts before the refresh — never refresh on a
    failed upgrade."""

    def _fail(cmd: list[str], *_: Any, **__: Any) -> subprocess.CompletedProcess[str]:
        rc = 1 if _is_package_install(cmd) else 0
        return subprocess.CompletedProcess(cmd, returncode=rc, stdout="", stderr="x")

    fake_pip.side_effect = _fail
    result = _runner().invoke(_app(), ["upgrade"])
    assert result.exit_code != 0
    _no_real_post_upgrade.assert_not_called()


def test_refresh_deployed_skills_noop_when_no_skills_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """No `~/.claude/skills` → never force-install skills on upgrade."""
    from mureo.cli import upgrade_cmd

    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    install = MagicMock()
    monkeypatch.setattr("mureo.cli.upgrade_cmd.install_skills", install)
    upgrade_cmd._refresh_deployed_skills()
    install.assert_not_called()


def test_refresh_deployed_skills_recopies_when_dir_exists(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An existing skills dir → re-copy the bundled skills (refresh format)."""
    from mureo.cli import upgrade_cmd

    skills = tmp_path / ".claude" / "skills"
    skills.mkdir(parents=True)
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    install = MagicMock(return_value=(5, skills))
    monkeypatch.setattr("mureo.cli.upgrade_cmd.install_skills", install)
    upgrade_cmd._refresh_deployed_skills()
    install.assert_called_once()


_STALE_GUARD_SETTINGS = {
    "hooks": {
        "PreToolUse": [
            {
                "matcher": "Read",
                "hooks": [
                    {
                        "type": "command",
                        "command": (
                            'python3 -c "import sys; sys.exit(1)"'
                            " # [mureo-credential-guard]"
                        ),
                    }
                ],
            }
        ]
    }
}


def test_refresh_credential_guard_upgrades_stale_claude_hooks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Tagged hooks in ~/.claude/settings.json are upgraded on `mureo upgrade`
    — the #393 sys.exit(1) form never blocked and must not survive an
    upgrade (issue #398)."""
    import json

    from mureo.cli import upgrade_cmd

    settings = tmp_path / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps(_STALE_GUARD_SETTINGS), encoding="utf-8")
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)

    upgrade_cmd._refresh_credential_guard()

    text = settings.read_text(encoding="utf-8")
    assert "[mureo-credential-guard]" in text
    assert "sys.exit(1)" not in text
    assert "permissionDecision" in text
    assert "Refreshed credential-guard hooks" in capsys.readouterr().out


def test_refresh_credential_guard_upgrades_stale_codex_hooks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A pre-#393 ~/.codex/hooks.json (tagged hooks only in the top-level
    list Codex never loads) gains the current guard in the nested
    ``hooks.PreToolUse`` list on upgrade; the stranded top-level list is
    left exactly as it was."""
    import json

    from mureo.cli import upgrade_cmd

    stale_top_level = _STALE_GUARD_SETTINGS["hooks"]["PreToolUse"]
    hooks_file = tmp_path / ".codex" / "hooks.json"
    hooks_file.parent.mkdir(parents=True)
    hooks_file.write_text(
        json.dumps({"PreToolUse": stale_top_level}),
        encoding="utf-8",
    )
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)

    upgrade_cmd._refresh_credential_guard()

    data = json.loads(hooks_file.read_text(encoding="utf-8"))
    # The stranded top-level list is untouched (inert: Codex never loads it).
    assert json.dumps(data["PreToolUse"]) == json.dumps(stale_top_level)
    # The nested list Codex loads now carries the current guard.
    nested = json.dumps(data["hooks"]["PreToolUse"])
    assert nested.count("[mureo-credential-guard]") == 2
    assert "permissionDecision" in nested
    assert "sys.exit(1)" not in nested


def test_refresh_credential_guard_respects_removal_after_stranded_upgrade(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Once the nested list exists, a stranded pre-#393 top-level list no
    longer counts as "installed": after the user removes the guard (nested
    list emptied), a later upgrade must not reinstall it."""
    import json

    from mureo.cli import upgrade_cmd
    from mureo.cli.setup_codex import remove_codex_credential_guard

    stale_top_level = _STALE_GUARD_SETTINGS["hooks"]["PreToolUse"]
    hooks_file = tmp_path / ".codex" / "hooks.json"
    hooks_file.parent.mkdir(parents=True)
    hooks_file.write_text(json.dumps({"PreToolUse": stale_top_level}), "utf-8")
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)

    upgrade_cmd._refresh_credential_guard()
    data = json.loads(hooks_file.read_text(encoding="utf-8"))
    assert json.dumps(data["hooks"]["PreToolUse"]).count("[mureo-credential-guard]")

    assert remove_codex_credential_guard() == hooks_file
    after_remove = hooks_file.read_text(encoding="utf-8")
    assert json.loads(after_remove)["hooks"]["PreToolUse"] == []

    upgrade_cmd._refresh_credential_guard()

    assert hooks_file.read_text(encoding="utf-8") == after_remove
    data = json.loads(after_remove)
    assert data["hooks"]["PreToolUse"] == []
    assert json.dumps(data["PreToolUse"]) == json.dumps(stale_top_level)


def test_refresh_credential_guard_never_force_installs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """No tagged hook → the guard was deliberately removed (or never
    installed); an upgrade must not (re)install it."""
    import json

    from mureo.cli import upgrade_cmd

    settings = tmp_path / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True)
    original = json.dumps({"hooks": {"PreToolUse": []}})
    settings.write_text(original, encoding="utf-8")
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)

    upgrade_cmd._refresh_credential_guard()

    assert settings.read_text(encoding="utf-8") == original
    assert not (tmp_path / ".codex").exists()


def test_refresh_credential_guard_never_force_installs_codex(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An untagged ~/.codex/hooks.json is left untouched too."""
    import json

    from mureo.cli import upgrade_cmd

    hooks_file = tmp_path / ".codex" / "hooks.json"
    hooks_file.parent.mkdir(parents=True)
    original = json.dumps({"hooks": {"PreToolUse": []}})
    hooks_file.write_text(original, encoding="utf-8")
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)

    upgrade_cmd._refresh_credential_guard()

    assert hooks_file.read_text(encoding="utf-8") == original


def test_refresh_credential_guard_ignores_tag_outside_hook_entries(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The tag literal appearing outside a real hook entry (e.g. a stray
    note key) must not trigger a (re)install — "installed" means an actual
    tagged PreToolUse entry, matching credential_guard.is_guard_entry."""
    import json

    from mureo.cli import upgrade_cmd

    settings = tmp_path / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True)
    original = json.dumps(
        {
            "note": "removed [mureo-credential-guard] on purpose",
            "hooks": {"PreToolUse": []},
        }
    )
    settings.write_text(original, encoding="utf-8")
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)

    upgrade_cmd._refresh_credential_guard()

    assert settings.read_text(encoding="utf-8") == original


def test_refresh_credential_guard_noop_when_files_absent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from mureo.cli import upgrade_cmd

    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    upgrade_cmd._refresh_credential_guard()
    assert not (tmp_path / ".claude").exists()
    assert not (tmp_path / ".codex").exists()


def test_refresh_credential_guard_swallows_errors(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failing installer must never fail the upgrade (best-effort)."""
    import json

    from mureo.cli import upgrade_cmd

    settings = tmp_path / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps(_STALE_GUARD_SETTINGS), encoding="utf-8")
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)

    def _boom() -> None:
        raise RuntimeError("disk full")

    monkeypatch.setattr(
        "mureo.cli.credential_guard_refresh.install_credential_guard", _boom
    )
    # Must not raise.
    upgrade_cmd._refresh_credential_guard()
    assert "Credential-guard refresh skipped" in capsys.readouterr().err


_FOREIGN_HOOK = {
    "matcher": "Bash",
    "hooks": [{"type": "command", "command": "echo foreign-hook"}],
}

_IN_MEMORY_GUARD = {
    "matcher": "Read",
    "hooks": [
        {
            "type": "command",
            "command": 'python3 -c "pass" # in-memory [mureo-credential-guard]',
        }
    ],
}


def _seed_guarded_home() -> tuple[Path, Path]:
    """Write a stale tagged guard plus a foreign hook into both host configs.

    The home is the throwaway one the root conftest exports as ``HOME`` /
    ``USERPROFILE``, so a child interpreter resolves the same directory.
    """
    from pathlib import Path

    home = Path.home()
    assert str(home) == os.environ["HOME"] == os.environ["USERPROFILE"]
    stale = _STALE_GUARD_SETTINGS["hooks"]["PreToolUse"]
    seeded = {"hooks": {"PreToolUse": [_FOREIGN_HOOK, *stale]}}
    settings = home / ".claude" / "settings.json"
    hooks_file = home / ".codex" / "hooks.json"
    for config in (settings, hooks_file):
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps(seeded), encoding="utf-8")
    return settings, hooks_file


def test_refresh_credential_guard_writes_the_templates_on_disk(
    monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    """The process running ``mureo upgrade`` imported the guard templates
    before pip replaced the package, so its in-memory copy is the previous
    release's. The refresh must write the templates that are on disk now,
    keep foreign hooks, and say which files it refreshed."""
    from mureo import credential_guard
    from mureo.cli import upgrade_cmd

    on_disk = {
        "claude": credential_guard.guard_entries(
            host=credential_guard.HOST_CLAUDE_CODE
        ),
        "codex": credential_guard.guard_entries(host=credential_guard.HOST_CODEX),
    }
    monkeypatch.setattr(
        "mureo.credential_guard.guard_entries", lambda **_: [_IN_MEMORY_GUARD]
    )
    settings, hooks_file = _seed_guarded_home()

    upgrade_cmd._refresh_in_new_interpreter()

    captured = capfd.readouterr()
    for host, config in (("claude", settings), ("codex", hooks_file)):
        assert pre_tool_use(config) == [_FOREIGN_HOOK, *on_disk[host]]
        assert f"Refreshed credential-guard hooks at {config}." in captured.out
    assert "refresh skipped" not in captured.err


def test_refresh_in_new_interpreter_never_force_installs(
    capfd: pytest.CaptureFixture[str],
) -> None:
    """The new interpreter applies the same rule as the in-process refresh:
    a config with no tagged hook is left byte-for-byte as it was."""
    from pathlib import Path

    from mureo.cli import upgrade_cmd

    original = json.dumps({"hooks": {"PreToolUse": [_FOREIGN_HOOK]}})
    configs = [
        Path.home() / ".claude" / "settings.json",
        Path.home() / ".codex" / "hooks.json",
    ]
    for config in configs:
        config.parent.mkdir(parents=True)
        config.write_text(original, encoding="utf-8")

    upgrade_cmd._refresh_in_new_interpreter()

    captured = capfd.readouterr()
    for config in configs:
        assert config.read_text(encoding="utf-8") == original
    assert "Refreshed credential-guard hooks" not in captured.out
    assert "refresh skipped" not in captured.err


def test_refresh_credential_guard_ignores_modules_in_the_working_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`mureo upgrade` can be run from any directory, including one that
    holds a ``mureo`` package or a module named like a dependency. The
    interpreter that performs the refresh must not import from there —
    neither from its program nor during its own startup (Python 3.13+
    imports ``linecache`` before the first line of a ``-c`` program)."""
    from mureo import credential_guard
    from mureo.cli import upgrade_cmd

    cwd = tmp_path / "untrusted"
    marker = cwd / "imported.txt"
    planted = f"open({str(marker)!r}, 'a').close()\nraise SystemExit(3)\n"
    (cwd / "mureo" / "cli").mkdir(parents=True)
    for module in (
        cwd / "mureo" / "__init__.py",
        cwd / "mureo" / "cli" / "__init__.py",
        cwd / "mureo" / "cli" / "upgrade_cmd.py",
        cwd / "typer.py",
        cwd / "json.py",
        cwd / "linecache.py",
        cwd / "sitecustomize.py",
        cwd / "usercustomize.py",
    ):
        module.write_text(planted, encoding="utf-8")
    monkeypatch.chdir(cwd)
    settings, hooks_file = _seed_guarded_home()

    upgrade_cmd._refresh_in_new_interpreter()

    assert not marker.exists()
    assert pre_tool_use(settings) == [
        _FOREIGN_HOOK,
        *credential_guard.guard_entries(host=credential_guard.HOST_CLAUDE_CODE),
    ]
    assert pre_tool_use(hooks_file) == [
        _FOREIGN_HOOK,
        *credential_guard.guard_entries(host=credential_guard.HOST_CODEX),
    ]


def test_refresh_credential_guard_runs_this_venvs_interpreter(
    fake_pip: MagicMock,
) -> None:
    """The refresh is handed to ``sys.executable`` — the venv pip just
    upgraded — whatever ``python`` is first on ``PATH``, with ``-P`` on
    every Python that has it (3.11+)."""
    from mureo.cli import upgrade_cmd

    upgrade_cmd._refresh_in_new_interpreter()

    fake_pip.assert_called_once()
    cmd = fake_pip.call_args.args[0]
    assert cmd[0] == sys.executable
    assert ("-P" in cmd) == (sys.version_info >= (3, 11))


def test_refresh_credential_guard_reports_a_failed_interpreter(
    fake_pip: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    """A refresh interpreter that exits non-zero (e.g. the new package does
    not import) is reported and never fails the upgrade."""
    from mureo.cli import upgrade_cmd

    fake_pip.side_effect = lambda cmd, *_, **__: subprocess.CompletedProcess(
        cmd, returncode=1
    )

    upgrade_cmd._refresh_in_new_interpreter()

    err = capsys.readouterr().err
    assert "Credential-guard and MCP registration refresh skipped (exit code 1)" in err
    assert "mureo configure" in err


def test_refresh_credential_guard_reports_an_unstartable_interpreter(
    fake_pip: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    """An interpreter that cannot be started is reported the same way."""
    from mureo.cli import upgrade_cmd

    fake_pip.side_effect = PermissionError("not executable")

    upgrade_cmd._refresh_in_new_interpreter()

    err = capsys.readouterr().err
    assert (
        "Credential-guard and MCP registration refresh skipped (PermissionError)" in err
    )


def test_refresh_credential_guard_is_the_name_released_programs_call() -> None:
    """The upgrade command of 0.56.4 and 0.56.5 runs a program that imports
    ``_refresh_credential_guard`` in the new interpreter; it must keep
    existing and run every post-upgrade refresh of the installed state."""
    from mureo.cli import upgrade_cmd
    from mureo.cli.upgrade_cmd import _refresh_credential_guard

    assert _refresh_credential_guard is upgrade_cmd._refresh_installed_state
    assert "_refresh_credential_guard()" in upgrade_cmd._REFRESH_PROGRAM


#: Each post-upgrade refresh of ``upgrade_cmd`` and the label a test records.
_REFRESHES = {
    "report_credential_guard_refresh": "hooks",
    "report_mcp_registration_refresh": "mcp",
    "report_provider_registration_refresh": "providers",
}


def _record_refreshes(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    from mureo.cli import upgrade_cmd

    calls: list[str] = []
    for name, label in _REFRESHES.items():
        monkeypatch.setattr(upgrade_cmd, name, lambda label=label: calls.append(label))
    return calls


def test_refresh_credential_guard_runs_every_refresh(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mureo.cli import upgrade_cmd

    calls = _record_refreshes(monkeypatch)

    upgrade_cmd._refresh_credential_guard()

    assert calls == ["hooks", "mcp", "providers"]


@pytest.mark.parametrize("failing", list(_REFRESHES))
def test_a_failing_refresh_does_not_skip_the_others(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], failing: str
) -> None:
    from mureo.cli import upgrade_cmd

    def _boom() -> None:
        raise RuntimeError("disk full")

    calls = _record_refreshes(monkeypatch)
    monkeypatch.setattr(upgrade_cmd, failing, _boom)

    upgrade_cmd._refresh_installed_state()

    assert calls == [label for name, label in _REFRESHES.items() if name != failing]
    assert "Post-upgrade refresh step failed (RuntimeError)" in capsys.readouterr().err


def test_new_interpreter_rewrites_a_legacy_registration(
    capfd: pytest.CaptureFixture[str],
) -> None:
    """The end-to-end path: the program of the new interpreter rewrites a
    registration an earlier release wrote, keeping its other keys."""
    from pathlib import Path

    from mureo.cli import upgrade_cmd
    from mureo.launch_args import mcp_server_args

    manifest = (
        Path.home() / ".gemini" / "extensions" / "mureo" / "gemini-extension.json"
    )
    manifest.parent.mkdir(parents=True)
    entry = {"command": sys.executable, "args": ["-m", "mureo.mcp"], "env": {"A": "1"}}
    manifest.write_text(json.dumps({"mcpServers": {"mureo": entry}}), "utf-8")

    upgrade_cmd._refresh_in_new_interpreter()

    data = json.loads(manifest.read_text(encoding="utf-8"))
    assert data["mcpServers"]["mureo"] == {**entry, "args": mcp_server_args()}
    out = capfd.readouterr().out
    assert "Updated the mureo MCP registration for Gemini CLI." in out


def test_new_interpreter_rewrites_a_released_provider_registration(
    capfd: pytest.CaptureFixture[str],
) -> None:
    """The same path for a provider entry: the GA4 registration a release
    wrote gets this release's command and args, and nothing else changes."""
    from pathlib import Path

    from mureo.cli import upgrade_cmd
    from mureo.providers.pipx_launch import pipx_run_entry
    from mureo.web.desktop_mcp import resolve_desktop_config_path

    config = resolve_desktop_config_path(Path.home())
    config.parent.mkdir(parents=True)
    entry = {
        "command": "pipx",
        "args": ["run", "--python", "/opt/py/bin/python3", "analytics-mcp"],
        "env": {"GOOGLE_PROJECT_ID": "p"},
    }
    config.write_text(json.dumps({"mcpServers": {"ga4-official": entry}}), "utf-8")

    upgrade_cmd._refresh_in_new_interpreter()

    data = json.loads(config.read_text(encoding="utf-8"))
    assert data["mcpServers"]["ga4-official"] == {
        **entry,
        **pipx_run_entry("/opt/py/bin/python3", "analytics-mcp", "analytics-mcp"),
    }
    out = capfd.readouterr().out
    assert "Updated the ga4-official MCP registration for Claude Desktop." in out


def test_post_upgrade_refresh_includes_credential_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The wiring: _post_upgrade_refresh runs skills, guard, service, report.

    Uses ``_REAL_POST_UPGRADE_REFRESH`` (captured at module import) because
    the autouse ``_no_real_post_upgrade`` fixture replaces the module
    attribute with a mock for every test.
    """
    skills = MagicMock()
    guard = MagicMock()
    service = MagicMock()
    report = MagicMock()
    monkeypatch.setattr("mureo.cli.upgrade_cmd._refresh_deployed_skills", skills)
    monkeypatch.setattr("mureo.cli.upgrade_cmd._refresh_in_new_interpreter", guard)
    monkeypatch.setattr("mureo.cli.upgrade_cmd._restart_managed_service", service)
    monkeypatch.setattr("mureo.cli.upgrade_cmd._report_skill_freshness", report)

    _REAL_POST_UPGRADE_REFRESH()

    skills.assert_called_once()
    guard.assert_called_once()
    service.assert_called_once()
    report.assert_called_once()


def _deploy_skills(dest: Path, version: str) -> None:
    """Write every shipped skill into ``dest`` at ``version`` (#728)."""
    from mureo.cli.skill_status import _shipped_skill_versions

    dest.mkdir(parents=True, exist_ok=True)
    for name in _shipped_skill_versions():
        (dest / name).mkdir(parents=True, exist_ok=True)
        (dest / name / "SKILL.md").write_text(
            f"---\nname: x\nmetadata:\n  version: {version}\n---\n",
            encoding="utf-8",
        )


def test_report_skill_freshness_silent_without_a_skills_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """No skills dir → nothing was deployed, so there is nothing to date."""
    from mureo.cli import upgrade_cmd

    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    upgrade_cmd._report_skill_freshness()
    assert capsys.readouterr().out == ""


def test_report_skill_freshness_names_the_stale_set(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """#728 — the deployed copies are only rewritten by an install, so an
    upgrade must say when they were left behind, and how to fix it."""
    from mureo.cli import upgrade_cmd

    _deploy_skills(tmp_path / ".claude" / "skills", "0.10.39")
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)

    upgrade_cmd._report_skill_freshness()

    out = capsys.readouterr().out
    assert "Workflow skills: stale (0.10.39 installed," in out
    assert "run: mureo setup claude-code --skip-auth" in out


def test_report_skill_freshness_reports_the_codex_dir_too(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``_refresh_deployed_skills`` only rewrites ``~/.claude/skills``, so a
    Codex install is the one most likely to be carrying old copies."""
    from mureo.cli import upgrade_cmd

    _deploy_skills(tmp_path / ".codex" / "skills", "0.10.39")
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)

    upgrade_cmd._report_skill_freshness()

    assert "run: mureo setup codex --skip-auth" in capsys.readouterr().out


def test_report_skill_freshness_confirms_a_current_set(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from mureo.cli import upgrade_cmd
    from mureo.cli.skill_status import _shipped_skill_versions

    dest = tmp_path / ".claude" / "skills"
    dest.mkdir(parents=True)
    for name, version in _shipped_skill_versions().items():
        (dest / name).mkdir(parents=True)
        (dest / name / "SKILL.md").write_text(
            f"---\nname: x\nmetadata:\n  version: {version}\n---\n",
            encoding="utf-8",
        )
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)

    upgrade_cmd._report_skill_freshness()

    assert "Workflow skills: up to date" in capsys.readouterr().out


def test_report_skill_freshness_flags_an_incomplete_set(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A half-deployed set is the same remedy, said with the same line."""
    import shutil

    from mureo.cli import upgrade_cmd
    from mureo.cli.skill_status import _shipped_skill_versions

    dest = tmp_path / ".claude" / "skills"
    _deploy_skills(dest, "0.10.39")
    shutil.rmtree(dest / sorted(_shipped_skill_versions())[0])
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)

    upgrade_cmd._report_skill_freshness()

    out = capsys.readouterr().out
    assert "Workflow skills: incomplete" in out
    assert "run: mureo setup claude-code --skip-auth" in out


def test_report_skill_freshness_never_fails_the_upgrade(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Best-effort, like every other post-upgrade step — and, like them, it
    names the failure on stderr.

    A check that skipped in silence would be read as the "up to date" it did
    not say: the whole point of the line is that a stale set is invisible
    without it, so its absence must not look like good news.
    """
    from mureo.cli import upgrade_cmd

    _deploy_skills(tmp_path / ".claude" / "skills", "0.10.39")
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)

    def _boom(_dir: Path) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr("mureo.cli.upgrade_cmd.detect_workflow_skills", _boom)

    upgrade_cmd._report_skill_freshness()  # must not raise

    captured = capsys.readouterr()
    assert (
        "Workflow skills: could not check claude-code (RuntimeError)." in captured.err
    )
    assert captured.out == ""


def test_restart_managed_service_noop_when_not_installed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mureo.cli import upgrade_cmd

    backend = MagicMock()
    backend.status.return_value = MagicMock(installed=False)
    monkeypatch.setattr("mureo.cli.upgrade_cmd._resolve_backend", lambda: backend)
    upgrade_cmd._restart_managed_service()
    backend.restart.assert_not_called()


def test_restart_managed_service_restarts_when_installed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mureo.cli import upgrade_cmd

    backend = MagicMock()
    backend.status.return_value = MagicMock(installed=True)
    backend.restart.return_value = MagicMock(ok=True, message="restarted")
    monkeypatch.setattr("mureo.cli.upgrade_cmd._resolve_backend", lambda: backend)
    upgrade_cmd._restart_managed_service()
    backend.restart.assert_called_once()


def test_restart_managed_service_swallows_unsupported_platform(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unsupported platform / missing backend must never fail the upgrade."""
    from mureo.cli import upgrade_cmd

    def _boom() -> None:
        raise RuntimeError("unsupported platform")

    monkeypatch.setattr("mureo.cli.upgrade_cmd._resolve_backend", _boom)
    # Must not raise.
    upgrade_cmd._restart_managed_service()
