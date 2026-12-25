"""Where ``mureo.providers.config_writer`` finds Codex's executable.

PATH comes first; when it has no ``codex``, the copy the macOS desktop app
bundles is used, so a machine with only the desktop app installed can still
read the connected state and start a sign-in. The root ``conftest.py`` hides
the real bundled candidates from every test; the tests here put their own
under ``tmp_path`` and never execute anything.
"""

from __future__ import annotations

import json
import stat
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from mureo.providers import config_writer
from mureo.providers.config_writer import (
    _codex_app_binaries as _real_codex_app_binaries,  # before the autouse patch
)

_TIKTOK_URL = "https://business-api.tiktok.com/open_mcp/tt-ads-mcp-layer"
_BUNDLED_PART = Path("ChatGPT.app/Contents/Resources/codex-cli/bin/codex")


def _executable(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def _candidates(monkeypatch: pytest.MonkeyPatch, *paths: Path) -> None:
    monkeypatch.setattr(config_writer, "_codex_app_binaries", lambda: tuple(paths))


def _no_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config_writer.shutil, "which", lambda _name: None)


@pytest.mark.unit
class TestCodexBin:
    def test_path_wins_over_the_bundled_copy(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        bundled = _executable(tmp_path / "app" / "codex")
        _candidates(monkeypatch, bundled)
        monkeypatch.setattr(config_writer.shutil, "which", lambda _n: "/usr/bin/codex")

        assert config_writer._codex_bin() == "/usr/bin/codex"

    def test_bundled_copy_is_used_when_path_has_none(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        bundled = _executable(tmp_path / "app" / "codex")
        _candidates(monkeypatch, tmp_path / "missing" / "codex", bundled)
        _no_path(monkeypatch)

        assert config_writer._codex_bin() == str(bundled)

    @pytest.mark.skipif(
        not hasattr(config_writer.os, "geteuid") or config_writer.os.geteuid() == 0,
        reason="the execute bit is not checked for root, nor on Windows",
    )
    def test_a_candidate_that_is_not_executable_is_skipped(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        plain = tmp_path / "plain" / "codex"
        plain.parent.mkdir(parents=True)
        plain.write_text("", encoding="utf-8")
        plain.chmod(0o644)
        bundled = _executable(tmp_path / "app" / "codex")
        _candidates(monkeypatch, plain, bundled)
        _no_path(monkeypatch)

        assert config_writer._codex_bin() == str(bundled)

    def test_a_directory_is_not_an_executable(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        folder = tmp_path / "dir" / "codex"
        folder.mkdir(parents=True)
        _candidates(monkeypatch, folder)
        _no_path(monkeypatch)

        assert config_writer._codex_bin() is None

    def test_none_when_neither_path_nor_a_bundled_copy(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _no_path(monkeypatch)

        assert config_writer._codex_bin() is None


@pytest.mark.unit
class TestCodexAppBinaries:
    def test_macos_looks_in_both_applications_folders(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setattr(config_writer.sys, "platform", "darwin")
        monkeypatch.setattr(config_writer.Path, "home", lambda: tmp_path)

        assert _real_codex_app_binaries() == (
            Path("/Applications") / _BUNDLED_PART,
            tmp_path / "Applications" / _BUNDLED_PART,
        )

    @pytest.mark.parametrize("platform", ["linux", "win32", "cygwin"])
    def test_no_candidates_elsewhere(
        self, monkeypatch: pytest.MonkeyPatch, platform: str
    ) -> None:
        monkeypatch.setattr(config_writer.sys, "platform", platform)

        assert _real_codex_app_binaries() == ()


@pytest.mark.unit
def test_connectivity_reads_the_listing_through_the_bundled_copy(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    bundled = _executable(tmp_path / "app" / "codex")
    _candidates(monkeypatch, bundled)
    _no_path(monkeypatch)
    seen: list[list[str]] = []
    listing = [
        {
            "name": "tiktok-ads",
            "enabled": True,
            "transport": {"type": "streamable_http", "url": _TIKTOK_URL},
            "auth_status": "o_auth",
        }
    ]

    def fake_run(argv: list[str], **_: Any) -> SimpleNamespace:
        seen.append(list(argv))
        return SimpleNamespace(returncode=0, stdout=json.dumps(listing), stderr="")

    monkeypatch.setattr(config_writer.subprocess, "run", fake_run)
    spec = SimpleNamespace(mcp_server_config={"type": "http", "url": _TIKTOK_URL})

    result = config_writer.hosted_provider_connectivity(spec, host="codex")  # type: ignore[arg-type]

    assert result == "connected"
    assert seen == [[str(bundled), "mcp", "list", "--json"]]
