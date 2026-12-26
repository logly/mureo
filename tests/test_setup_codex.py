"""Tests for ``mureo setup codex``.

Covers installation of MCP config, credential guard hook, slash-command
prompts, and skills for OpenAI Codex CLI. All filesystem operations are
redirected at ``tmp_path`` via monkeypatched ``Path.home()`` so tests
never touch the operator's real ``~/.codex``.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

from mureo.cli.setup_codex import (  # noqa: I001
    _MCP_CONFIG_BLOCK,
    install_codex_credential_guard,
    install_codex_mcp_config,
    install_codex_skills,
)
from mureo.launch_args import LEGACY_MCP_SERVER_ARGS, mcp_server_args
from mureo.web.codex_mcp import (
    is_codex_server_installed,
    remove_codex_mcp_block,
    set_mureo_disable_env_codex,
)


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Redirect ``Path.home()`` at ``tmp_path`` for each test."""
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    return tmp_path


class TestInstallCodexMcpConfig:
    """``[mcp_servers.mureo]`` is appended to ~/.codex/config.toml."""

    def test_creates_config_when_file_missing(self, home: Path) -> None:
        result = install_codex_mcp_config()
        assert result is not None
        config = home / ".codex" / "config.toml"
        assert config.exists()
        text = config.read_text(encoding="utf-8")
        assert "[mcp_servers.mureo]" in text
        # command must be the interpreter running mureo (sys.executable), not a
        # bare "python" that may be missing or lack mureo installed.
        assert f"command = {json.dumps(sys.executable)}" in text
        assert f"args = {json.dumps(mcp_server_args())}" in text

    def test_block_is_valid_toml_with_the_launch_args(self) -> None:
        """``json.dumps`` of the quote-free args is a TOML string array."""
        parsed = tomllib.loads(_MCP_CONFIG_BLOCK)
        server = parsed["mcp_servers"]["mureo"]
        assert server == {"command": sys.executable, "args": mcp_server_args()}
        assert tuple(server["args"]) != LEGACY_MCP_SERVER_ARGS

    def test_preserves_existing_content(self, home: Path) -> None:
        config = home / ".codex" / "config.toml"
        config.parent.mkdir(parents=True)
        config.write_text(
            '[mcp_servers.other]\ncommand = "other-server"\n',
            encoding="utf-8",
        )

        install_codex_mcp_config()

        text = config.read_text(encoding="utf-8")
        # Existing server survives
        assert "[mcp_servers.other]" in text
        assert 'command = "other-server"' in text
        # mureo appended
        assert "[mcp_servers.mureo]" in text

    def test_idempotent_skip_when_already_present(self, home: Path) -> None:
        install_codex_mcp_config()
        # Second call: detect tag, skip.
        result = install_codex_mcp_config()
        assert result is None
        # File contains exactly one mureo block
        text = (home / ".codex" / "config.toml").read_text(encoding="utf-8")
        assert text.count("[mcp_servers.mureo]") == 1

    def test_untagged_block_counts_as_installed(self, home: Path) -> None:
        """An existing [mcp_servers.mureo] without the tag marker is the
        mureo server already (Codex drops comments when it rewrites the
        file), so nothing is appended and no duplicate TOML key appears."""
        config = home / ".codex" / "config.toml"
        config.parent.mkdir(parents=True)
        text = (
            '# keep\n[mcp_servers.mureo]\ncommand = "legacy-mureo"\n\n'
            '[mcp_servers.mureo.env]\nMUREO_DISABLE_META_ADS = "1"\n'
        )
        config.write_text(text, encoding="utf-8")

        assert install_codex_mcp_config() is None
        assert config.read_text(encoding="utf-8") == text

    def test_header_with_trailing_comment_counts_as_installed(self, home: Path) -> None:
        config = home / ".codex" / "config.toml"
        config.parent.mkdir(parents=True)
        text = '[mcp_servers.mureo] # mine\ncommand = "x"\n'
        config.write_text(text, encoding="utf-8")

        assert install_codex_mcp_config() is None
        assert config.read_text(encoding="utf-8") == text

    @pytest.mark.parametrize(
        "existing",
        [
            '[mcp_servers.mureo.env]\nK = "v"\n',
            '[mcp_servers.mureo2]\ncommand = "x"\n',
            '# [mcp_servers.mureo]\n[mcp_servers.other]\ncommand = "x"\n',
            'notes = """\n[mcp_servers.mureo]\n"""\n',
            "# >>> [mureo-mcp-config] >>>\n# <<< [mureo-mcp-config] <<<\n",
        ],
    )
    def test_no_mureo_table_gets_the_block_appended(
        self, home: Path, existing: str
    ) -> None:
        """A sub-table, a longer id, a commented-out or quoted header, or tag
        lines left without their table do not register the server."""
        config = home / ".codex" / "config.toml"
        config.parent.mkdir(parents=True)
        config.write_text(existing, encoding="utf-8")

        assert install_codex_mcp_config() == config
        assert config.read_text(encoding="utf-8") == existing + _MCP_CONFIG_BLOCK

    @pytest.mark.parametrize(
        "existing",
        [
            '# """\n\n[mcp_servers.mureo]\ncommand = "x"\n',
            'x = "\'\'\'"\n\n[mcp_servers.mureo]\ncommand = "x"\n',
            'n = """\nit\'\'\'s\n"""\n\n[mcp_servers.mureo]\ncommand = "x"\n',
            'x = """a \\""" b"""\n\n[mcp_servers.mureo]\ncommand = "x"\n',
            '\ufeff[mcp_servers.mureo]\ncommand = "x"\n',
            '[mcp_servers."mureo"]\ncommand = "x"\n',
        ],
    )
    def test_existing_mureo_table_is_not_appended_again(
        self, home: Path, existing: str
    ) -> None:
        """A triple quote that leaves no string open, a BOM before the header,
        or a quoted id still name the registered server table."""
        config = home / ".codex" / "config.toml"
        config.parent.mkdir(parents=True)
        config.write_text(existing, encoding="utf-8")

        assert install_codex_mcp_config() is None
        assert config.read_text(encoding="utf-8") == existing

    def test_reinstalls_after_configure_toggled_and_removed_it(
        self, home: Path
    ) -> None:
        """``mureo configure`` edits the CLI's block as an untagged table and
        its removal leaves the CLI's tag lines; setup must register again."""
        config = home / ".codex" / "config.toml"
        assert install_codex_mcp_config() == config
        assert set_mureo_disable_env_codex(config, "MUREO_DISABLE_GA4") is True
        assert remove_codex_mcp_block(config) is True
        stale = "# >>> [mureo-mcp-config] >>>\n# <<< [mureo-mcp-config] <<<\n"
        assert config.read_text(encoding="utf-8") == stale

        assert install_codex_mcp_config() == config
        assert config.read_text(encoding="utf-8") == stale + _MCP_CONFIG_BLOCK
        assert is_codex_server_installed(config, "mureo") is True


_STALE_GUARD_CMD = (
    'python3 -c "import sys,json; sys.exit(1)" # [mureo-credential-guard]'
)


class TestInstallCodexCredentialGuard:
    """PreToolUse hook in ~/.codex/hooks.json blocks credential reads.

    Codex reads hooks from the nested ``{"hooks": {"PreToolUse": [...]}}``
    shape (same as Claude's settings.json), so that is where the install
    writes.
    """

    def test_creates_hooks_json_when_missing(self, home: Path) -> None:
        result = install_codex_credential_guard()
        assert result is not None
        hooks_file = home / ".codex" / "hooks.json"
        assert hooks_file.exists()
        data = json.loads(hooks_file.read_text(encoding="utf-8"))
        # Nested shape only — no top-level list is created.
        assert "PreToolUse" not in data
        pre = data["hooks"]["PreToolUse"]
        assert len(pre) >= 1
        matchers = [entry.get("matcher") for entry in pre]
        assert "Bash" in matchers
        flat = json.dumps(data)
        assert "[mureo-credential-guard]" in flat
        assert "sys.exit(1)" not in flat
        assert "permissionDecision" in flat

    def test_preserves_existing_hooks(self, home: Path) -> None:
        hooks_file = home / ".codex" / "hooks.json"
        hooks_file.parent.mkdir(parents=True)
        existing = {
            "hooks": {
                "PreToolUse": [
                    {
                        "matcher": "Bash",
                        "hooks": [
                            {"type": "command", "command": "echo 'existing guard'"}
                        ],
                    }
                ]
            }
        }
        hooks_file.write_text(json.dumps(existing), encoding="utf-8")

        install_codex_credential_guard()

        data = json.loads(hooks_file.read_text(encoding="utf-8"))
        flat = json.dumps(data)
        assert "existing guard" in flat
        assert "[mureo-credential-guard]" in flat

    def test_upgrades_stale_nested_entries(self, home: Path) -> None:
        """Tagged nested entries from an older mureo are replaced, not kept."""
        hooks_file = home / ".codex" / "hooks.json"
        hooks_file.parent.mkdir(parents=True)
        stale = {
            "matcher": "Read",
            "hooks": [{"type": "command", "command": _STALE_GUARD_CMD}],
        }
        hooks_file.write_text(
            json.dumps({"hooks": {"PreToolUse": [stale]}}), encoding="utf-8"
        )

        result = install_codex_credential_guard()

        assert result is not None
        data = json.loads(hooks_file.read_text(encoding="utf-8"))
        flat = json.dumps(data)
        assert "sys.exit(1)" not in flat
        assert "permissionDecision" in flat
        assert flat.count("[mureo-credential-guard]") == 2

    def test_replaces_the_non_isolated_launch(self, home: Path) -> None:
        """An entry with the current payload behind ``python3 -c`` is not
        current: that launch puts the host's working folder first on the
        import path."""
        from mureo import credential_guard
        from tests.hook_guard_runner import previous_launch_command

        current = credential_guard.guard_entries(host=credential_guard.HOST_CODEX)
        previous = [
            {
                "matcher": entry["matcher"],
                "hooks": [
                    {
                        "type": "command",
                        "command": previous_launch_command(
                            entry["hooks"][0]["command"]
                        ),
                    }
                ],
            }
            for entry in credential_guard.guard_entries()
        ]
        assert previous != current
        hooks_file = home / ".codex" / "hooks.json"
        hooks_file.parent.mkdir(parents=True)
        hooks_file.write_text(
            json.dumps({"hooks": {"PreToolUse": previous}}), encoding="utf-8"
        )

        assert install_codex_credential_guard() == hooks_file
        data = json.loads(hooks_file.read_text(encoding="utf-8"))
        assert data["hooks"]["PreToolUse"] == current

    @pytest.mark.skipif(
        sys.platform == "win32",
        reason=(
            "the Codex line on Windows is PowerShell; it is run through "
            "PowerShell in tests/test_credential_guard_windows.py"
        ),
    )
    def test_installed_guard_blocks_credential_read(self, home: Path) -> None:
        """The installed Codex commands share the blocking templates."""
        from tests.hook_guard_runner import deny_decision, run_guard

        install_codex_credential_guard()
        data = json.loads((home / ".codex" / "hooks.json").read_text(encoding="utf-8"))
        commands = [
            h["command"]
            for entry in data["hooks"]["PreToolUse"]
            for h in entry["hooks"]
        ]
        cred = str(home / ".mureo" / "credentials.json")
        decisions = [
            deny_decision(
                run_guard(cmd, {"file_path": cred, "command": f"cat {cred}"}, home)
            )
            for cmd in commands
        ]
        assert "deny" in decisions

    def test_idempotent_skip_when_already_installed(self, home: Path) -> None:
        install_codex_credential_guard()
        result = install_codex_credential_guard()
        assert result is None
        data = json.loads((home / ".codex" / "hooks.json").read_text(encoding="utf-8"))
        flat = json.dumps(data)
        # Two mureo entries (path tools + Bash) persist; no duplicates.
        assert flat.count("[mureo-credential-guard]") == 2

    def test_corrupt_hooks_json_returns_none_without_clobber(self, home: Path) -> None:
        """A corrupt hooks.json is not silently overwritten."""
        hooks_file = home / ".codex" / "hooks.json"
        hooks_file.parent.mkdir(parents=True)
        hooks_file.write_text("{not valid json", encoding="utf-8")

        result = install_codex_credential_guard()
        assert result is None
        # Corrupt content left intact for the operator to inspect.
        assert hooks_file.read_text(encoding="utf-8") == "{not valid json"

    def test_nested_pretooluse_wrong_type_refused(self, home: Path) -> None:
        """Nested hooks.PreToolUse must be a list; a dict is refused."""
        hooks_file = home / ".codex" / "hooks.json"
        hooks_file.parent.mkdir(parents=True)
        hooks_file.write_text(
            json.dumps({"hooks": {"PreToolUse": {"matcher": "Bash"}}}),
            encoding="utf-8",
        )

        result = install_codex_credential_guard()
        assert result is None

    def test_stranded_top_level_list_left_untouched(self, home: Path) -> None:
        """A top-level ``PreToolUse`` list written by a pre-#393 mureo is
        inert (Codex never loads it): install and remove both work only on
        the nested list and leave it exactly as it was."""
        from mureo.cli.setup_codex import remove_codex_credential_guard

        hooks_file = home / ".codex" / "hooks.json"
        hooks_file.parent.mkdir(parents=True)
        foreign = {
            "matcher": "Bash",
            "hooks": [{"type": "command", "command": "echo mine"}],
        }
        stale = {
            "matcher": "Read",
            "hooks": [{"type": "command", "command": _STALE_GUARD_CMD}],
        }
        hooks_file.write_text(
            json.dumps({"PreToolUse": [foreign, stale]}), encoding="utf-8"
        )

        assert install_codex_credential_guard() == hooks_file
        data = json.loads(hooks_file.read_text(encoding="utf-8"))
        assert data["PreToolUse"] == [foreign, stale]
        assert len(data["hooks"]["PreToolUse"]) == 2
        nested = json.dumps(data["hooks"]["PreToolUse"])
        assert nested.count("[mureo-credential-guard]") == 2
        # Already current: the stranded list does not make install rewrite.
        assert install_codex_credential_guard() is None

        assert remove_codex_credential_guard() == hooks_file
        data = json.loads(hooks_file.read_text(encoding="utf-8"))
        assert data["PreToolUse"] == [foreign, stale]
        assert data["hooks"]["PreToolUse"] == []

    def test_non_list_top_level_pretooluse_kept(self, home: Path) -> None:
        """A non-list top-level ``PreToolUse`` is not mureo's concern: the
        guard is installed in the nested list and the value is kept."""
        hooks_file = home / ".codex" / "hooks.json"
        hooks_file.parent.mkdir(parents=True)
        hooks_file.write_text(
            json.dumps({"PreToolUse": {"matcher": "Bash"}}), encoding="utf-8"
        )

        assert install_codex_credential_guard() == hooks_file
        data = json.loads(hooks_file.read_text(encoding="utf-8"))
        assert data["PreToolUse"] == {"matcher": "Bash"}
        nested = json.dumps(data["hooks"]["PreToolUse"])
        assert nested.count("[mureo-credential-guard]") == 2

    def test_hooks_wrong_type_refused(self, home: Path) -> None:
        """``hooks`` must be an object; a list is refused, file unchanged."""
        hooks_file = home / ".codex" / "hooks.json"
        hooks_file.parent.mkdir(parents=True)
        original = json.dumps({"hooks": []})
        hooks_file.write_text(original, encoding="utf-8")

        assert install_codex_credential_guard() is None
        assert hooks_file.read_text(encoding="utf-8") == original


class TestInstallCodexSkills:
    """Skill directories are copied into ~/.codex/skills/.

    Phase 3 (PR #77) merged slash commands into skills, so the 10
    operational skills (daily-check, budget-rebalance, ...) and the
    foundation skills (_mureo-shared, _mureo-strategy, ...) are all
    installed by this single function.
    """

    def test_copies_skill_directories(self, home: Path) -> None:
        count, dest = install_codex_skills()
        assert dest == home / ".codex" / "skills"
        assert dest.exists()
        assert count >= 1
        # Operational skill (formerly a slash command)
        assert (dest / "daily-check" / "SKILL.md").exists()
        # Foundation skill (referenced as PREREQUISITE by operational ones)
        assert (dest / "_mureo-shared" / "SKILL.md").exists()

    def test_replaces_existing_skill(self, home: Path) -> None:
        dest = home / ".codex" / "skills" / "_mureo-shared"
        dest.mkdir(parents=True)
        (dest / "SKILL.md").write_text("stale", encoding="utf-8")

        install_codex_skills()

        updated = (dest / "SKILL.md").read_text(encoding="utf-8")
        assert updated != "stale"

    def test_replaces_symlink_without_touching_target(
        self, home: Path, tmp_path: Path
    ) -> None:
        """A symlink at the destination path is replaced with a real copy.

        A developer running `mureo setup codex` in their working clone
        may have symlinked ``~/.codex/skills/_mureo-shared`` at their
        repo's dev copy. ``shutil.rmtree`` refuses symlinks by design,
        so re-installing crashed with ``OSError``. The fix swaps the
        symlink for an ``unlink()`` and the external target stays safe.
        """
        external_target = tmp_path / "external_dev_skill"
        external_target.mkdir()
        (external_target / "SKILL.md").write_text("dev-link")
        (external_target / "keep.txt").write_text("keep")

        dest_parent = home / ".codex" / "skills"
        dest_parent.mkdir(parents=True)
        link = dest_parent / "_mureo-shared"
        link.symlink_to(external_target, target_is_directory=True)

        install_codex_skills()

        assert not link.is_symlink()
        assert link.is_dir()
        assert (link / "SKILL.md").exists()
        assert external_target.exists()
        assert (external_target / "keep.txt").read_text() == "keep"

    def test_replaces_symlinked_operational_skill(
        self, home: Path, tmp_path: Path
    ) -> None:
        """Symlink replacement works for the operational skills too \u2014
        ``onboard``, ``daily-check`` etc. behave the same as foundation
        skills under ``install_codex_skills``."""
        external = tmp_path / "external_onboard_skill"
        external.mkdir()
        (external / "SKILL.md").write_text("dev onboard body")

        dest_parent = home / ".codex" / "skills"
        dest_parent.mkdir(parents=True)
        link = dest_parent / "onboard"
        link.symlink_to(external, target_is_directory=True)

        install_codex_skills()

        assert not link.is_symlink()
        assert link.is_dir()
        assert (link / "SKILL.md").exists()
        assert external.exists()
        assert (external / "SKILL.md").read_text() == "dev onboard body"


class TestRemoveCredentialGuard:
    """remove_codex_credential_guard — inverse of the install, tag-scoped."""

    def test_removes_only_tagged_entries(self, home: Path) -> None:
        from mureo.cli.setup_codex import (
            remove_codex_credential_guard,
        )

        hooks_file = home / ".codex" / "hooks.json"
        hooks_file.parent.mkdir(parents=True)
        # A user's own unrelated hook must survive.
        hooks_file.write_text(
            json.dumps(
                {
                    "hooks": {
                        "PreToolUse": [
                            {"matcher": "Read", "hooks": [{"command": "echo hi"}]}
                        ]
                    }
                }
            ),
            encoding="utf-8",
        )
        install_codex_credential_guard()
        removed = remove_codex_credential_guard()
        assert removed == hooks_file
        data = json.loads(hooks_file.read_text(encoding="utf-8"))
        remaining = [
            h.get("command", "")
            for e in data["hooks"]["PreToolUse"]
            for h in e.get("hooks", [])
        ]
        assert remaining == ["echo hi"]  # only the user's hook kept
        assert "mureo-credential-guard" not in json.dumps(data)

    def test_idempotent_when_absent(self, home: Path) -> None:
        from mureo.cli.setup_codex import remove_codex_credential_guard

        assert remove_codex_credential_guard() is None  # no file

    def test_honours_explicit_hooks_file_path(self, tmp_path: Path) -> None:
        """The home-aware override path is respected (configure-UI flow)."""
        from mureo.cli.setup_codex import remove_codex_credential_guard

        target = tmp_path / "custom" / "hooks.json"
        install_codex_credential_guard(target)
        assert target.exists()
        assert remove_codex_credential_guard(target) == target
        data = json.loads(target.read_text(encoding="utf-8"))
        assert data["hooks"]["PreToolUse"] == []
