"""Integration tests for the ``host="codex"`` branches of setup_actions.

Codex has full host parity with the Claude hosts: basic setup (MCP / hook /
skills), official-provider install/remove into ``~/.codex/config.toml``
(TOML), the native↔official disable toggle, status detection, and bulk
clear. The provider install subprocess (``run_install``) is stubbed so these
tests never touch the network or a real pipx/npm.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from mureo.web import setup_actions as sa
from mureo.web.status_collector import collect_status

if TYPE_CHECKING:
    from pathlib import Path


class _OkInstall:
    returncode = 0
    missing_executable = None


@pytest.fixture
def _stub_run_install(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "mureo.providers.installer.run_install",
        lambda spec, dry_run=False: _OkInstall(),
    )


@pytest.fixture
def home(tmp_path: Path) -> Path:
    (tmp_path / ".mureo").mkdir()
    return tmp_path


def _config(home: Path) -> Path:
    return home / ".codex" / "config.toml"


@pytest.mark.unit
def test_basic_setup_writes_codex_files(home: Path) -> None:
    assert sa.install_mureo_mcp(home=home, host="codex").status == "ok"
    assert sa.install_mureo_mcp(home=home, host="codex").status == "noop"
    assert "[mcp_servers.mureo]" in _config(home).read_text()

    assert sa.install_auth_hook(home=home, host="codex").status == "ok"
    hooks = home / ".codex" / "hooks.json"
    assert hooks.exists() and "mureo-credential-guard" in hooks.read_text()

    res = sa.install_workflow_skills(home=home, host="codex")
    assert res.status == "ok"
    assert (home / ".codex" / "skills").exists()
    # Skills land under ~/.codex, NOT the shared ~/.claude.
    assert not (home / ".claude" / "skills").exists()


@pytest.mark.unit
def test_install_provider_codex_writes_tagged_block(
    home: Path, _stub_run_install: None
) -> None:
    res = sa.install_provider("google-ads-official", home=home, host="codex")
    assert res.status == "ok"
    text = _config(home).read_text()
    assert "[mcp_servers.google-ads-official]" in text
    assert "# >>> mureo-mcp:google-ads-official >>>" in text
    # Idempotent re-install.
    assert sa.install_provider(
        "google-ads-official", home=home, host="codex"
    ).status == ("noop")


@pytest.mark.unit
def test_install_hosted_provider_is_manual_required(home: Path) -> None:
    res = sa.install_provider("meta-ads-official", home=home, host="codex")
    assert res.status == "manual_required"
    # Nothing written for a hosted provider.
    assert (
        not _config(home).exists()
        or "meta-ads-official" not in _config(home).read_text()
    )


@pytest.mark.unit
def test_native_toggle_guard_and_apply(home: Path, _stub_run_install: None) -> None:
    # Guard: cannot prefer official before the provider is installed.
    refused = sa.set_native_preference("google_ads", True, home=home, host="codex")
    assert (refused.code, refused.http_status) == ("provider_not_installed", 400)
    sa.install_mureo_mcp(home=home, host="codex")
    sa.install_provider("google-ads-official", home=home, host="codex")
    # Now allowed → disable env set in the TOML mureo block.
    assert (
        sa.set_native_preference("google_ads", True, home=home, host="codex").status
        == "ok"
    )
    disable = collect_status("codex", home=home).as_dict()["mureo_disable"]
    assert disable["google_ads"] is True
    # Restore native — always allowed.
    assert (
        sa.set_native_preference("google_ads", False, home=home, host="codex").status
        == "ok"
    )
    disable = collect_status("codex", home=home).as_dict()["mureo_disable"]
    assert disable["google_ads"] is False


@pytest.mark.unit
def test_backfill_disables_provider_installed_before_mcp(
    home: Path, _stub_run_install: None
) -> None:
    # Provider registered FIRST (no mureo block yet) ...
    sa.install_provider("google-ads-official", home=home, host="codex")
    # ... then the mureo MCP — backfill must set the disable env.
    sa.install_mureo_mcp(home=home, host="codex")
    disable = collect_status("codex", home=home).as_dict()["mureo_disable"]
    assert disable["google_ads"] is True


@pytest.mark.unit
def test_status_detects_codex_installed_providers(
    home: Path, _stub_run_install: None
) -> None:
    sa.install_mureo_mcp(home=home, host="codex")
    sa.install_provider("google-ads-official", home=home, host="codex")
    installed = sa._installed_official_providers(home, host="codex")
    assert "google-ads-official" in installed


@pytest.mark.unit
def test_remove_provider_and_clear_all(home: Path, _stub_run_install: None) -> None:
    sa.install_mureo_mcp(home=home, host="codex")
    sa.install_auth_hook(home=home, host="codex")
    sa.install_provider("google-ads-official", home=home, host="codex")

    assert sa.remove_provider(
        "google-ads-official", home=home, host="codex"
    ).status == ("ok")
    assert sa.remove_provider(
        "google-ads-official", home=home, host="codex"
    ).status == ("noop")

    # Re-install then bulk clear removes the mureo block + hook + provider.
    sa.install_provider("google-ads-official", home=home, host="codex")
    env = sa.clear_all_setup(home=home, host="codex")
    assert env["mureo_mcp"]["status"] == "ok"
    assert env["auth_hook"]["status"] == "ok"
    assert "google-ads-official" in env["providers"]
    text = _config(home).read_text() if _config(home).exists() else ""
    assert "mcp_servers" not in text  # everything mureo-managed is gone


@pytest.mark.unit
def test_remove_mureo_mcp_and_auth_hook_codex(home: Path) -> None:
    sa.install_mureo_mcp(home=home, host="codex")
    sa.install_auth_hook(home=home, host="codex")
    assert sa.remove_mureo_mcp(home=home, host="codex").status == "ok"
    assert sa.remove_mureo_mcp(home=home, host="codex").status == "noop"
    assert sa.remove_auth_hook(home=home, host="codex").status == "ok"
    assert sa.remove_auth_hook(home=home, host="codex").status == "noop"


@pytest.mark.unit
def test_clear_all_removes_codex_skills_not_claude(home: Path) -> None:
    """Regression: clear_all must forward host=codex to the skills remover so
    it targets ~/.codex/skills, not the shared ~/.claude/skills."""
    sa.install_workflow_skills(home=home, host="codex")
    codex_skills = home / ".codex" / "skills"
    assert any(codex_skills.iterdir())  # something installed

    sa.clear_all_setup(home=home, host="codex")
    # The codex skill dirs the bundle owns are gone.
    from mureo.cli._skill_paths import get_data_path

    bundled = {p.name for p in get_data_path("skills").iterdir() if p.is_dir()}
    remaining = (
        {p.name for p in codex_skills.iterdir()} if codex_skills.exists() else set()
    )
    assert not (bundled & remaining)


def _listing_by_cli(monkeypatch: pytest.MonkeyPatch, codex_stdout: str) -> None:
    """``claude mcp list`` reports Meta connected, ``codex mcp list --json``
    answers ``codex_stdout``; a guard reading the wrong host's listing
    would therefore see the opposite answer."""
    from types import SimpleNamespace

    claude_stdout = "claude.ai MetaAds: https://mcp.facebook.com/ads - ✓ Connected\n"

    def fake_run(argv: list[str], **_: object) -> SimpleNamespace:
        stdout = codex_stdout if argv[0].endswith("codex") else claude_stdout
        return SimpleNamespace(returncode=0, stdout=stdout, stderr="")

    monkeypatch.setattr(
        "mureo.providers.config_writer.shutil.which",
        lambda name: f"/usr/bin/{name}",
    )
    monkeypatch.setattr("mureo.providers.config_writer.subprocess.run", fake_run)


@pytest.mark.unit
def test_meta_official_refused_when_codex_listing_has_no_meta(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On Codex the switch reads Codex's own listing, the same one the
    dashboard row reads, so a Meta connector visible only to Claude Code
    does not let the native tools step aside in the Codex config."""
    sa.install_mureo_mcp(home=home, host="codex")
    _listing_by_cli(monkeypatch, "[]")

    refused = sa.set_native_preference("meta_ads", True, home=home, host="codex")

    assert refused.status == "error"
    assert (refused.code, refused.http_status) == ("connector_not_connected", 400)
    disable = collect_status("codex", home=home).as_dict()["mureo_disable"]
    assert disable["meta_ads"] is False
    assert "MUREO_DISABLE_META_ADS" not in _config(home).read_text()


@pytest.mark.unit
def test_meta_official_guard_probes_the_running_host(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sa.install_mureo_mcp(home=home, host="codex")
    seen: list[tuple[str, str]] = []

    def probe(spec: object, host: str = "claude-code") -> bool:
        seen.append((getattr(spec, "id", ""), host))
        return False

    monkeypatch.setattr(
        "mureo.providers.config_writer.is_hosted_provider_connected", probe
    )
    sa.set_native_preference("meta_ads", True, home=home, host="codex")

    assert seen == [("meta-ads-official", "codex")]


# What ``codex mcp add`` leaves behind: every begin marker is gone and the
# mureo and provider blocks are plain tables (Codex CLI 0.160.0).
_REWRITTEN_BY_CODEX = """\
# user comment at top
model = "gpt-5"

[mcp_servers.mureo]
command = "/usr/bin/true"
args = ["-m", "mureo.mcp"]

[mcp_servers.mureo.env]
MUREO_DISABLE_META_ADS = "1"

[mcp_servers.google-ads-official]
command = "/usr/bin/true"
args = ["x"]

[mcp_servers.probe-stdio]
command = "/usr/bin/true"
# <<< mureo-mcp:google-ads-official <<<
"""


@pytest.mark.unit
def test_status_and_toggle_after_codex_rewrite(home: Path) -> None:
    cfg = _config(home)
    cfg.parent.mkdir(parents=True)
    cfg.write_text(_REWRITTEN_BY_CODEX, encoding="utf-8")

    snap = collect_status("codex", home=home).as_dict()
    assert snap["providers_installed"]["mureo"] is True
    assert snap["providers_installed"]["google-ads-official"] is True
    assert "probe-stdio" not in snap["providers_installed"]
    assert snap["mureo_disable"]["meta_ads"] is True
    assert "google-ads-official" in sa._installed_official_providers(home, host="codex")

    assert (
        sa.set_native_preference("google_ads", True, home=home, host="codex").status
        == "ok"
    )
    disable = collect_status("codex", home=home).as_dict()["mureo_disable"]
    assert disable == {"google_ads": True, "meta_ads": True, "ga4": False}
    meta = 'MUREO_DISABLE_META_ADS = "1"\n'
    assert cfg.read_text(encoding="utf-8") == _REWRITTEN_BY_CODEX.replace(
        meta, meta + 'MUREO_DISABLE_GOOGLE_ADS = "1"\n'
    )


@pytest.mark.unit
def test_remove_provider_after_codex_rewrite(home: Path) -> None:
    cfg = _config(home)
    cfg.parent.mkdir(parents=True)
    cfg.write_text(_REWRITTEN_BY_CODEX, encoding="utf-8")

    assert sa.remove_provider(
        "google-ads-official", home=home, host="codex"
    ).status == ("ok")
    provider = '[mcp_servers.google-ads-official]\ncommand = "/usr/bin/true"\n'
    expected = _REWRITTEN_BY_CODEX.replace(provider + 'args = ["x"]\n\n', "")
    expected = expected.replace("# <<< mureo-mcp:google-ads-official <<<\n", "")
    assert cfg.read_text(encoding="utf-8") == expected


# An untagged table these writers cannot edit without losing a line: its
# ``args`` array spans several lines.
_NOT_PLAIN = """\
[mcp_servers.mureo]
command = "/usr/bin/true"
args = [
  "-m",
  "mureo.mcp",
]

[mcp_servers.mureo.env]
MUREO_DISABLE_GOOGLE_ADS = "1"

[mcp_servers.google-ads-official]
command = "/usr/bin/true"
args = [
  "x",
]
"""


@pytest.mark.unit
def test_toggle_refusal_is_a_failed_internal_error(home: Path) -> None:
    cfg = _config(home)
    cfg.parent.mkdir(parents=True)
    cfg.write_text(_NOT_PLAIN, encoding="utf-8")

    res = sa.set_native_preference("google_ads", False, home=home, host="codex")
    assert (res.status, res.code, res.detail, res.http_status) == (
        "error",
        "internal_error",
        "CodexConfigConflictError",
        500,
    )
    assert cfg.read_text(encoding="utf-8") == _NOT_PLAIN


@pytest.mark.unit
def test_remove_refusal_is_a_failed_internal_error(home: Path) -> None:
    cfg = _config(home)
    cfg.parent.mkdir(parents=True)
    cfg.write_text(_NOT_PLAIN, encoding="utf-8")

    res = sa.remove_provider("google-ads-official", home=home, host="codex")
    assert (res.status, res.code, res.detail, res.http_status) == (
        "error",
        "internal_error",
        "CodexConfigConflictError",
        500,
    )
    assert cfg.read_text(encoding="utf-8") == _NOT_PLAIN
