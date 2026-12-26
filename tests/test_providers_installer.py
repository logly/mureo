"""Unit tests for ``mureo.providers.installer``.

Covers ``run_install`` (list-form argv, no shell=True, dry-run skip,
returncode propagation, allow-list enforcement) and ``InstallResult``
immutability.

External calls are mocked at ``mureo.providers.installer.subprocess.run``;
tests that reach the spawn also stub ``resolve_executable`` (via the
``_resolved_on_path`` fixture), since a CI runner has no ``pipx``.
"""

from __future__ import annotations

import dataclasses
import os
import subprocess
import sys
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from mureo.providers import installer


@pytest.fixture
def _resolved_on_path(monkeypatch: pytest.MonkeyPatch) -> None:
    """Resolve every executable to ``/usr/bin/<name>``."""
    monkeypatch.setattr(
        installer, "resolve_executable", lambda name: "/usr/bin/" + name
    )


def _make_spec(
    *,
    spec_id: str = "google-ads-official",
    install_kind: str = "pipx",
    install_argv: tuple[str, ...] | None = None,
) -> Any:
    """Build a real ``ProviderSpec`` instance for installer tests.

    Importing on call keeps a broken ``mureo.providers.catalog`` an
    ``ImportError`` inside each test rather than an error at collection
    time.
    """
    from mureo.providers.catalog import ProviderSpec

    if install_argv is None:
        install_argv = ("pipx", "run", "google-ads-mcp")

    return ProviderSpec(
        id=spec_id,
        display_name=spec_id,
        install_kind=install_kind,  # type: ignore[arg-type]
        install_argv=install_argv,
        mcp_server_config={"command": "echo", "args": []},
        required_env=(),
        notes="",
        coexists_with_mureo_platform=None,
    )


@pytest.mark.unit
@pytest.mark.usefixtures("_resolved_on_path")
def test_run_install_passes_argv_list_form() -> None:
    """``subprocess.run`` is invoked with exact list-form argv."""
    from mureo.providers.installer import run_install

    argv: tuple[str, ...] = (
        "pipx",
        "run",
        "--spec",
        "git+https://example.com/x",
        "google-ads-mcp",
    )
    spec = _make_spec(install_argv=argv)

    with patch("mureo.providers.installer.subprocess.run") as mock_run:
        mock_run.return_value = subprocess.CompletedProcess(
            args=list(argv), returncode=0, stdout="", stderr=""
        )
        run_install(spec)

    assert mock_run.call_count == 1
    call_args, call_kwargs = mock_run.call_args
    # First positional is the argv list; or it may have been passed as
    # the first kwarg. Either way the value must equal ``argv``.
    passed_argv = call_args[0] if call_args else call_kwargs.get("args")
    assert passed_argv == ["/usr/bin/pipx", *argv[1:]]


@pytest.mark.unit
@pytest.mark.usefixtures("_resolved_on_path")
def test_run_install_never_uses_shell_true() -> None:
    """Regression guard: ``shell`` kwarg must be absent or ``False``."""
    from mureo.providers.installer import run_install

    spec = _make_spec()
    with patch("mureo.providers.installer.subprocess.run") as mock_run:
        mock_run.return_value = subprocess.CompletedProcess(
            args=spec.install_argv, returncode=0, stdout="", stderr=""
        )
        run_install(spec)

    _, kwargs = mock_run.call_args
    assert kwargs.get("shell", False) is False


@pytest.mark.unit
def test_run_install_dry_run_skips_subprocess() -> None:
    """``dry_run=True`` returns an ``InstallResult`` without invoking subprocess."""
    from mureo.providers.installer import run_install

    spec = _make_spec(install_argv=("pipx", "run", "google-ads-mcp"))

    with patch("mureo.providers.installer.subprocess.run") as mock_run:
        result = run_install(spec, dry_run=True)

    mock_run.assert_not_called()
    assert result.argv == list(spec.install_argv)


@pytest.mark.unit
@pytest.mark.usefixtures("_resolved_on_path")
def test_run_install_returns_returncode_stdout_stderr() -> None:
    """Subprocess outputs propagate into the ``InstallResult``."""
    from mureo.providers.installer import run_install

    spec = _make_spec()
    with patch("mureo.providers.installer.subprocess.run") as mock_run:
        mock_run.return_value = subprocess.CompletedProcess(
            args=spec.install_argv, returncode=0, stdout="ok", stderr=""
        )
        result = run_install(spec)

    assert result.returncode == 0
    assert result.stdout == "ok"
    assert result.stderr == ""


@pytest.mark.unit
@pytest.mark.usefixtures("_resolved_on_path")
def test_run_install_propagates_nonzero_returncode() -> None:
    """Non-zero returncode does not raise; CLI layer decides what to do."""
    from mureo.providers.installer import run_install

    spec = _make_spec()
    with patch("mureo.providers.installer.subprocess.run") as mock_run:
        mock_run.return_value = subprocess.CompletedProcess(
            args=spec.install_argv,
            returncode=1,
            stdout="",
            stderr="boom",
        )
        result = run_install(spec)

    assert result.returncode == 1
    assert result.stderr == "boom"


@pytest.mark.unit
def test_run_install_rejects_disallowed_executable() -> None:
    """A non-allow-listed executable raises ``ValueError`` before subprocess."""
    from mureo.providers.installer import run_install

    spec = _make_spec(install_argv=("curl", "https://evil.example.com"))

    with (
        patch("mureo.providers.installer.subprocess.run") as mock_run,
        pytest.raises(ValueError),
    ):
        run_install(spec)
    mock_run.assert_not_called()


@pytest.mark.unit
def test_install_result_is_frozen() -> None:
    """``InstallResult`` is a frozen dataclass; mutation raises."""
    from mureo.providers.installer import InstallResult

    result = InstallResult(
        returncode=0, stdout="ok", stderr="", argv=["pipx", "run", "x"]
    )
    with pytest.raises(dataclasses.FrozenInstanceError):
        result.returncode = 1  # type: ignore[misc]


@pytest.mark.unit
@pytest.mark.usefixtures("_resolved_on_path")
def test_run_install_does_not_pass_env_kwarg() -> None:
    """Subprocess inherits parent env (no ``env=`` kwarg, no credential leak)."""
    from mureo.providers.installer import run_install

    spec = _make_spec()
    with patch("mureo.providers.installer.subprocess.run") as mock_run:
        mock_run.return_value = subprocess.CompletedProcess(
            args=spec.install_argv, returncode=0, stdout="", stderr=""
        )
        run_install(spec)

    _, kwargs = mock_run.call_args
    assert "env" not in kwargs, (
        "subprocess.run was called with env=..., risking credential leakage "
        "if call args are ever logged. Inherit parent env instead."
    )


@pytest.mark.unit
@pytest.mark.usefixtures("_resolved_on_path")
def test_run_install_runs_in_the_installation_folder() -> None:
    """pipx starts Python in its working directory to build the venv and
    run pip, with that folder first on the import path; the operator's
    current folder is not where it should look."""
    spec = _make_spec()
    with patch("mureo.providers.installer.subprocess.run") as mock_run:
        mock_run.return_value = subprocess.CompletedProcess(
            args=spec.install_argv, returncode=0, stdout="", stderr=""
        )
        installer.run_install(spec)

    _, kwargs = mock_run.call_args
    assert kwargs["cwd"] == sys.prefix


@pytest.mark.unit
def test_run_install_hosted_http_returns_success_no_subprocess() -> None:
    """``hosted_http`` specs skip subprocess entirely with a success result.

    Hosted endpoints (e.g. Meta's official MCP at ``mcp.facebook.com/ads``)
    have no local install step. ``run_install`` must short-circuit before
    touching ``subprocess.run`` *and* before the allow-list check (which
    would otherwise reject the empty ``install_argv``).
    """
    from mureo.providers.installer import run_install

    spec = _make_spec(install_kind="hosted_http", install_argv=())

    with patch("mureo.providers.installer.subprocess.run") as mock_run:
        result = run_install(spec)

    mock_run.assert_not_called()
    assert result.returncode == 0
    assert result.argv == []
    # The synthetic stdout marks it as a hosted no-op so callers /
    # operators can tell the success was not a subprocess success.
    assert "hosted" in result.stdout.lower() or "no local" in result.stdout.lower()


@pytest.mark.unit
def test_run_install_hosted_http_dry_run_also_skips_subprocess() -> None:
    """Hosted short-circuit applies regardless of ``dry_run`` value.

    Both real and dry-run invocations against a hosted entry return the
    same synthetic success — there is no work to dry-run-preview because
    no install step exists in the first place.
    """
    from mureo.providers.installer import run_install

    spec = _make_spec(install_kind="hosted_http", install_argv=())

    with patch("mureo.providers.installer.subprocess.run") as mock_run:
        result_real = run_install(spec, dry_run=False)
        result_dry = run_install(spec, dry_run=True)

    mock_run.assert_not_called()
    assert result_real.returncode == 0
    assert result_dry.returncode == 0
    assert result_real.argv == []
    assert result_dry.argv == []


@pytest.mark.unit
def test_run_install_reports_missing_executable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An executable found nowhere is a 127 result naming it, not a raise."""
    monkeypatch.setattr(installer, "resolve_executable", lambda name: None)
    spec = _make_spec()

    with patch("mureo.providers.installer.subprocess.run") as mock_run:
        result = installer.run_install(spec)

    mock_run.assert_not_called()
    assert result.returncode == 127
    assert result.returncode == installer.EXECUTABLE_MISSING_RETURNCODE
    assert result.stderr.startswith("pipx not found on PATH")
    assert result.argv == list(spec.install_argv)
    assert result.missing_executable == "pipx"


@pytest.mark.unit
@pytest.mark.usefixtures("_resolved_on_path")
def test_run_install_spawned_exit_127_is_not_a_missing_executable() -> None:
    """A package manager that runs and exits 127 is an ordinary failure."""
    spec = _make_spec()
    with patch("mureo.providers.installer.subprocess.run") as mock_run:
        mock_run.return_value = subprocess.CompletedProcess(
            args=[], returncode=127, stdout="", stderr="inner tool not found"
        )
        result = installer.run_install(spec)

    assert result.returncode == 127
    assert result.missing_executable is None


@pytest.mark.unit
def test_run_install_disallowed_executable_is_never_resolved() -> None:
    """The allow-list check runs before any PATH lookup."""
    spec = _make_spec(install_argv=("curl", "https://evil.example.com"))

    with (
        patch("mureo.providers.installer.resolve_executable") as mock_resolve,
        pytest.raises(ValueError),
    ):
        installer.run_install(spec)
    mock_resolve.assert_not_called()


@pytest.mark.unit
def test_resolve_executable_prefers_path() -> None:
    with patch(
        "mureo.providers.installer.shutil.which", return_value="/somewhere/pipx"
    ) as mock_which:
        assert installer.resolve_executable("pipx") == "/somewhere/pipx"

    mock_which.assert_called_once_with("pipx")


@pytest.mark.unit
def test_resolve_executable_falls_back_to_tool_dirs() -> None:
    with patch(
        "mureo.providers.installer.shutil.which",
        side_effect=[None, "/opt/homebrew/bin/pipx"],
    ) as mock_which:
        assert installer.resolve_executable("pipx") == "/opt/homebrew/bin/pipx"

    assert mock_which.call_count == 2
    fallback = mock_which.call_args_list[1].kwargs["path"].split(os.pathsep)
    assert "/opt/homebrew/bin" in fallback
    assert "/usr/local/bin" in fallback
    assert os.path.expanduser("~/.local/bin") in fallback


@pytest.mark.unit
def test_resolve_executable_returns_none_when_found_nowhere() -> None:
    with patch("mureo.providers.installer.shutil.which", return_value=None):
        assert installer.resolve_executable("pipx") is None


@pytest.mark.unit
def test_run_install_spawns_the_resolved_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The spawn uses the resolved path; the result keeps the catalog argv."""
    monkeypatch.setattr(
        installer, "resolve_executable", lambda name: "/opt/homebrew/bin/" + name
    )
    spec = _make_spec(install_argv=("pipx", "install", "google-ads-mcp"))

    with patch("mureo.providers.installer.subprocess.run") as mock_run:
        mock_run.return_value = subprocess.CompletedProcess(
            args=[], returncode=0, stdout="", stderr=""
        )
        result = installer.run_install(spec)

    passed_argv = mock_run.call_args.args[0]
    assert passed_argv == ["/opt/homebrew/bin/pipx", "install", "google-ads-mcp"]
    assert result.argv == ["pipx", "install", "google-ads-mcp"]


# Silence the unused-import warning when MagicMock is referenced for clarity.
_ = MagicMock
