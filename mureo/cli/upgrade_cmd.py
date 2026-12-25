"""`mureo upgrade` — pipx venv-aware bulk upgrade for mureo + its plugins.

Solves the UX gap documented in issue #177: when mureo is installed via
``pipx install mureo`` and third-party packages are added via
``pipx inject`` / ``pip install`` into the same venv (typically through
the ``mureo.providers`` / ``mureo.policy_gates`` entry-point groups),
neither ``pipx upgrade mureo`` (only upgrades the primary) nor
``pipx upgrade <plugin>`` (the plugin has no same-named venv) gives the
operator a single, memorable command for keeping the whole stack fresh.

Design contract
---------------

- The target venv is the one running this CLI, so ``sys.executable`` is
  authoritative — independent of ``cwd``, ``PATH``, and ``PYTHONPATH``.
  Every pip / ensurepip command runs through
  ``mureo.pip_env.run_pip_subprocess``, which starts it in an empty
  directory so nothing in the operator's working directory is imported.
- ``--all`` discovers same-venv packages via
  ``importlib.metadata.distributions()``, PEP 503 normalises each name,
  and accepts only ``mureo`` exact match or ``mureo-<rest>``. This
  excludes prefix squatters such as ``mureology`` or ``mureoextras``.
- Operator-supplied package specs are validated with a strict PEP 503
  regex (optionally followed by a single ``==<version>`` pin) before
  being passed to pip. ``--``  is then inserted as a sentinel so pip's
  option parser cannot reinterpret a hostile target as a flag.
- ``python -m pip --version`` is probed first. Only the specific failure
  mode "No module named pip" triggers an ``ensurepip --upgrade``
  bootstrap; every other pip failure is surfaced verbatim so we do not
  silently bypass permission / network errors.
- pip itself is upgraded (``python -m pip install --upgrade pip``) before
  the package targets are resolved: pip < 26.2.2 always reads its own
  vendored certifi, so an outdated pip resolves the upgrade over a trust
  store that may still carry a compromised root. A failed self-upgrade is
  reported on stderr and the package upgrade still runs.
- pip's stdout / stderr is streamed straight through to the terminal
  (no capture) so progress and error context reach the operator.
- pip's exit code is propagated as the CLI exit code, enabling
  automation scripts to retry / branch on the result.
- After a successful install the credential-guard hooks and the MCP
  registrations an earlier release wrote are rewritten by a new interpreter
  (``sys.executable -c``): this process still holds the modules it imported
  before pip replaced them, so it would write the previous release's.
"""

from __future__ import annotations

import json
import re
import shlex
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Any

import typer

from mureo.auth_setup import install_credential_guard
from mureo.cli.mcp_registration_refresh import report_mcp_registration_refresh
from mureo.cli.native_skills import install_native_skills
from mureo.cli.service_cmd import _resolve_backend
from mureo.cli.setup_cmd import install_skills
from mureo.cli.setup_codex import install_codex_credential_guard
from mureo.cli.skill_status import (
    SKILLS_CURRENT,
    SKILLS_STALE,
    detect_workflow_skills,
)
from mureo.credential_guard import is_guard_entry
from mureo.installed_packages import canonicalise, discover_all_mureo_packages
from mureo.launch_args import safe_path_flags
from mureo.pip_env import (
    pip_install_cmd,
    pip_self_upgrade_cmd,
    run_pip_subprocess,
)
from mureo.web.service import SERVICE_PORT

upgrade_app = typer.Typer(
    name="upgrade",
    help=(
        "Upgrade mureo and its plugins in the current pipx venv. "
        "Use `--all` to upgrade every installed `mureo-*` together."
    ),
    invoke_without_command=True,
)

# Accept either ``name`` or ``name==version``. Names are PEP 503 canonical
# form only (lowercase letters, digits, ``-``), and version uses the
# minimum subset that pip will accept without further interpretation
# (digits, dots, letters, ``+``, ``-``). Anything else — extras, markers,
# URLs, options — is refused at the boundary.
_PACKAGE_SPEC_RE = re.compile(
    r"^[a-z0-9]+(?:-[a-z0-9]+)*(?:==[A-Za-z0-9][A-Za-z0-9.+\-]*)?$"
)


def _validate_spec(spec: str) -> str:
    """Return the canonicalised spec, or raise ``typer.BadParameter``."""

    canonical = spec
    # Lowercase only the name portion; preserve version exactly.
    if "==" in spec:
        name_part, _, version_part = spec.partition("==")
        canonical = f"{canonicalise(name_part)}=={version_part}"
    else:
        canonical = canonicalise(spec)
    if not _PACKAGE_SPEC_RE.match(canonical):
        msg = (
            f"Refusing to upgrade {spec!r}: package spec must match "
            "PEP 503 name (optionally `==version`). URLs, extras, markers, "
            "and pip options are not accepted here."
        )
        raise typer.BadParameter(msg)
    return canonical


def _pip_is_available() -> tuple[bool, str]:
    """Return ``(ok, stderr)`` for ``python -m pip --version`` on this venv."""

    proc = run_pip_subprocess(
        [sys.executable, "-m", "pip", "--version"],
        capture_output=True,
        text=True,
        # UTF-8, not the locale codec (cp932 on a Japanese Windows), so
        # capturing pip's output never raises UnicodeDecodeError.
        encoding="utf-8",
        errors="replace",
    )
    return proc.returncode == 0, proc.stderr or ""


def _bootstrap_pip() -> int:
    """Run ``ensurepip --upgrade``; return its exit code."""

    proc = run_pip_subprocess([sys.executable, "-m", "ensurepip", "--upgrade"])
    return proc.returncode


def _ensure_pip_available() -> None:
    """Make sure ``python -m pip`` works; raise ``typer.Exit`` otherwise.

    Only "No module named pip" triggers an ``ensurepip`` bootstrap; every
    other failure is surfaced verbatim.
    """

    ok, stderr = _pip_is_available()
    if ok:
        return
    if "No module named pip" not in stderr:
        typer.echo(f"`python -m pip --version` failed:\n{stderr}", err=True)
        raise typer.Exit(code=1)
    typer.echo(
        "pip is not available in this venv — bootstrapping with ensurepip...",
        err=True,
    )
    rc = _bootstrap_pip()
    if rc != 0:
        typer.echo(
            f"ensurepip failed with exit code {rc}; aborting upgrade.",
            err=True,
        )
        raise typer.Exit(code=rc)
    # Verify the bootstrap actually wired pip in — broken site-packages /
    # stale ``__pycache__`` can leave the venv in a state where ensurepip
    # succeeds but ``import pip`` still fails.
    ok_after, stderr_after = _pip_is_available()
    if not ok_after:
        typer.echo(
            "ensurepip succeeded but `python -m pip --version` is "
            f"still failing:\n{stderr_after}",
            err=True,
        )
        raise typer.Exit(code=1)


def _run_pip_self_upgrade() -> int:
    """Invoke ``pip install --upgrade pip``; return exit code.

    pip < 26.2.2 always loads its vendored certifi, ignoring the OS trust
    store, so the pip that resolves the upgrade must itself be current
    before the mureo packages are resolved. In a pipx venv without pip,
    ``_ensure_pip_available`` has already installed it via ensurepip, and
    ``sys.executable -m pip`` resolves to that copy, so it is the one to
    upgrade. A failure (non-zero exit or ``OSError``) is reported on stderr
    and returns non-zero; the caller still runs the package upgrade.
    """

    try:
        rc = run_pip_subprocess(pip_self_upgrade_cmd()).returncode
        failure = f"exit code {rc}"
    except OSError as exc:
        rc = 1
        failure = type(exc).__name__
    if rc != 0:
        # Not fatal: the package upgrade still runs with the pip that is
        # already installed, so the operator is no worse off than before.
        typer.echo(
            f"pip self-upgrade failed with {failure}; "
            "continuing with the installed pip.",
            err=True,
        )
    return rc


def _run_pip_install(targets: list[str]) -> int:
    """Invoke ``pip install --upgrade -- <targets>``; return exit code."""

    return run_pip_subprocess(pip_install_cmd(targets)).returncode


def _resolve_targets(packages: list[str], upgrade_all: bool) -> list[str]:
    """Compute the target list from CLI inputs."""

    if upgrade_all and packages:
        msg = "`--all` cannot be combined with explicit package names."
        raise typer.BadParameter(msg)
    if upgrade_all:
        targets = discover_all_mureo_packages()
        if "mureo" not in targets:
            # mureo itself must always be upgraded under --all even if its
            # dist metadata is hidden for some reason (e.g. editable installs
            # without dist-info, or a corrupted METADATA file). Belt-and-
            # braces — prepend without disturbing the sorted tail.
            targets = ["mureo", *targets]
        return targets
    if not packages:
        return ["mureo"]
    return [_validate_spec(p) for p in packages]


def _refresh_deployed_skills() -> None:
    """Re-copy the bundled skills into ``~/.claude/skills`` after an upgrade.

    A new mureo version ships new skill content, but the deployed copies under
    ``~/.claude/skills`` are only written by the setup wizard — an upgrade alone
    leaves them on the OLD format. Re-deploy here so ``mureo upgrade`` reliably
    refreshes the skills too. Only refresh when the user already has a skills
    directory, so an upgrade never force-installs skills someone deliberately
    removed. Best-effort: a failure is reported but never fails the upgrade.
    """
    dest = Path.home() / ".claude" / "skills"
    if not dest.exists():
        return
    try:
        count, where = install_skills()
        typer.echo(f"Refreshed {count} skills at {where}.")
    except Exception as exc:  # noqa: BLE001 — refresh is best-effort
        typer.echo(
            f"Skill refresh skipped ({type(exc).__name__}); "
            "re-run `mureo configure` to update skills.",
            err=True,
        )


def _refresh_native_skills() -> None:
    """Re-deploy plugin ``mureo.native_skills`` after an upgrade (#439).

    A plugin upgrade may ship new/changed native slash skills, but the
    deployed copies under ``~/.claude/skills`` / ``~/.codex/skills`` are only
    written at setup time — an upgrade alone leaves them stale. Re-deploy into
    whichever host skill dir already exists, so an upgrade never force-creates
    one the operator does not use. Symmetric across both hosts (unlike the
    bundle refresh, which only targets Claude today). Best-effort: a failure is
    reported but never fails the upgrade.
    """
    for dest in (
        Path.home() / ".claude" / "skills",
        Path.home() / ".codex" / "skills",
    ):
        if not dest.exists():
            continue
        try:
            count, where = install_native_skills(dest)
            if count:
                typer.echo(f"Refreshed {count} plugin native skills at {where}.")
        except Exception as exc:  # noqa: BLE001 — refresh is best-effort
            typer.echo(
                f"Plugin native-skill refresh skipped for {dest} "
                f"({type(exc).__name__}).",
                err=True,
            )


def _report_skill_freshness() -> None:
    """Say which mureo the deployed workflow skills are actually from (#728).

    The refresh above only rewrites ``~/.claude/skills``, and only when it
    already exists — a Codex install, or an upgrade done with plain
    ``pip install -U mureo`` instead of this command, leaves the deployed
    copies exactly where they were. Nothing then said so: the copies keep
    working, wrongly, against tools that moved on, and the dashboard's basic
    setup row read ✓ for a 0.10.39 skill on a 0.17 install.

    So every host skills directory that exists gets one line naming its state.
    The fix is the ordinary install, minus the OAuth it does not need:
    ``mureo setup <host> --skip-auth``. Best-effort like its neighbours —
    a report can never fail an upgrade that already landed.
    """
    hosts: tuple[tuple[str, Path], ...] = (
        ("claude-code", Path.home() / ".claude" / "skills"),
        ("codex", Path.home() / ".codex" / "skills"),
    )
    for host, dest in hosts:
        if not dest.exists():
            continue
        try:
            status = detect_workflow_skills(dest)
        except Exception as exc:  # noqa: BLE001 — never fails the upgrade
            # Named, not swallowed: a silent skip here is indistinguishable
            # from an up-to-date set, which is the very confusion this report
            # exists to end.
            typer.echo(
                f"Workflow skills: could not check {host} ({type(exc).__name__}).",
                err=True,
            )
            continue
        fix = f"run: mureo setup {host} --skip-auth"
        if status.state == SKILLS_CURRENT:
            typer.echo(f"Workflow skills: up to date ({status.expected_version}).")
        elif status.state == SKILLS_STALE:
            installed = status.installed_version or "an unknown version"
            typer.echo(
                f"Workflow skills: stale ({installed} installed, "
                f"{status.expected_version} shipped) — {fix}"
            )
        else:
            typer.echo(f"Workflow skills: incomplete — {fix}")


def _restart_managed_service() -> None:
    """Restart the always-on configure daemon so it loads the new code.

    A long-running ``mureo service`` daemon keeps the pre-upgrade code in memory
    until restarted — the exact reason an upgrade can appear to have "no effect"
    (stale tools, old static assets). Restart it when one is installed; a no-op
    otherwise. Best-effort: never fails the upgrade.
    """
    try:
        backend = _resolve_backend()
    except Exception:  # noqa: BLE001 — unsupported platform / no backend; nothing to do
        return

    # Resolution succeeded → this platform HAS a service backend. A failure
    # past here is a genuine error worth a one-line hint (not a silent no-op),
    # but must still never fail the upgrade.
    try:
        if not backend.status(port=SERVICE_PORT).installed:
            return
        result = backend.restart(port=SERVICE_PORT)
    except Exception as exc:  # noqa: BLE001 — never fail the upgrade
        typer.echo(
            f"Could not auto-restart the mureo service ({type(exc).__name__}); "
            "run `mureo service restart` to finish applying the upgrade.",
            err=True,
        )
        return
    if result.ok:
        typer.echo("Restarted the mureo service so it runs the new version.")
    else:
        typer.echo(
            f"Could not auto-restart the mureo service: {result.message}. "
            "Run `mureo service restart` to finish applying the upgrade.",
            err=True,
        )


def _has_installed_guard(config: Path) -> bool:
    """True when ``config`` actually carries a tagged guard hook entry.

    Deliberately stricter than a whole-file substring search: the tag
    literal appearing anywhere else (a comment field, an unrelated key)
    must not count as "installed", because the refresh below would then
    re-append a guard the user deliberately removed. Checks the nested
    ``hooks.PreToolUse`` list (Claude settings.json / current Codex
    hooks.json). The top-level ``PreToolUse`` list a pre-#393 mureo wrote
    to Codex hooks.json counts only while the nested key has never been
    written: that is how such an install gets a working nested guard on
    upgrade, and once the nested list exists (even emptied by a remove)
    the stranded list no longer brings the guard back.
    Unreadable or malformed files count as "not installed" — the refresh
    then skips them instead of poking an installer at a file it would
    refuse anyway.
    """
    try:
        data = json.loads(config.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError, OSError):
        return False
    if not isinstance(data, dict):
        return False
    candidates: list[Any] = []
    hooks = data.get("hooks")
    if isinstance(hooks, dict) and isinstance(hooks.get("PreToolUse"), list):
        candidates.extend(hooks["PreToolUse"])
    nested_written = isinstance(hooks, dict) and "PreToolUse" in hooks
    if isinstance(data.get("PreToolUse"), list) and not nested_written:
        candidates.extend(data["PreToolUse"])
    return any(is_guard_entry(entry) for entry in candidates)


def _refresh_guard_hooks() -> None:
    """Upgrade previously installed credential-guard hooks after an upgrade.

    #393 shipped guard hooks whose ``sys.exit(1)`` never blocked anything.
    The installers are upgrade-aware, but they only run from setup — an
    upgrade alone leaves the stale hooks in ``~/.claude/settings.json`` /
    ``~/.codex/hooks.json`` forever (#398). Refresh here, but only on
    surfaces where a tagged hook already exists, so an upgrade never
    (re)installs the guard someone deliberately removed. Best-effort: a
    failure is reported but never fails the upgrade.

    Writes the guard templates this process has imported, so it has to run
    in an interpreter started after pip replaced the package;
    ``_refresh_in_new_interpreter`` starts one.
    """
    surfaces: list[tuple[Path, Callable[[], Path | None]]] = [
        (Path.home() / ".claude" / "settings.json", install_credential_guard),
        (Path.home() / ".codex" / "hooks.json", install_codex_credential_guard),
    ]
    for config, installer in surfaces:
        try:
            if not _has_installed_guard(config):
                continue
            if installer() is not None:
                typer.echo(f"Refreshed credential-guard hooks at {config}.")
        except Exception as exc:  # noqa: BLE001 — refresh is best-effort
            typer.echo(
                f"Credential-guard refresh skipped for {config} "
                f"({type(exc).__name__}); re-run `mureo configure` to update it.",
                err=True,
            )


def _refresh_installed_state() -> None:
    """Refresh the guard hooks and the MCP registrations; never raises.

    Like the guard hooks, the launch arguments of a registration come
    from the package pip just installed, so both run in the new
    interpreter. Each runs on its own, so a fault in one never skips the
    other.
    """
    for refresh in (_refresh_guard_hooks, report_mcp_registration_refresh):
        try:
            refresh()
        except Exception as exc:  # noqa: BLE001 — one refresh must not skip the other
            typer.echo(
                f"Post-upgrade refresh step failed ({type(exc).__name__}); "
                "re-run `mureo configure` to finish it.",
                err=True,
            )


# The upgrade command of 0.56.4 and 0.56.5 starts the new interpreter with a
# program that calls this name, so an upgrade from those releases refreshes
# both the guard hooks and the MCP registrations. ``_REFRESH_PROGRAM`` calls
# it too: an older release installed by the upgrade (a pinned downgrade)
# has this name but not ``_refresh_installed_state``.
_refresh_credential_guard = _refresh_installed_state


# The program ``_refresh_cmd`` hands to the new interpreter. The process of
# the release installed before the upgrade runs this text against the release
# installed after it (older or newer), so it calls the one name every release
# since the guard refresh has, with no argument. The ``sys.path`` lines are
# for Python 3.10; see ``_refresh_cmd``.
_REFRESH_PROGRAM = (
    "import sys\n"
    'if sys.path[:1] == [""]:\n'
    "    del sys.path[0]\n"
    "from mureo.cli.upgrade_cmd import _refresh_credential_guard\n"
    "_refresh_credential_guard()\n"
)


def _refresh_cmd() -> list[str]:
    """Return the command that runs the refresh in a new interpreter.

    ``mureo upgrade`` is run from whatever directory the operator is in, and
    ``-c`` puts that directory on ``sys.path`` as a leading ``""`` entry, so a
    ``mureo`` package or a module named like a dependency or a standard
    library module there would be imported. Keeping it off takes two forms:

    - Python 3.11+: ``-P``. Removing the entry from inside the program is too
      late there, because Python 3.13+ imports ``linecache`` after adding the
      entry and before the program's first line.
    - Python 3.10: no ``-P``; the interpreter imports nothing between adding
      the entry and running the program, so the program removes the entry
      before its first import that is not built in.

    ``-I`` is not used: it would also drop the user site-packages a
    ``pip install --user`` install lives in. ``sys.version_info`` describes
    the new interpreter too, since it is ``sys.executable``.
    """
    return [sys.executable, *safe_path_flags(), "-c", _REFRESH_PROGRAM]


def _refresh_in_new_interpreter() -> None:
    """Refresh hooks and MCP registrations with the code pip just installed.

    This process imported the guard templates and the launch arguments
    before pip replaced the package, so refreshing here would write the
    previous release's. A new interpreter of this venv imports the installed
    package instead and does the refresh; its messages go straight to the
    terminal. Best-effort: an interpreter that cannot be started or exits
    non-zero is reported but never fails the upgrade.
    """
    try:
        # The environment is inherited as is: the refresh resolves the same
        # home directory and prints to the same terminal as this process.
        rc = subprocess.run(
            _refresh_cmd(),
            stdin=subprocess.DEVNULL,
            check=False,
        ).returncode
        failure = f"exit code {rc}"
    except OSError as exc:
        rc = 1
        failure = type(exc).__name__
    if rc != 0:
        typer.echo(
            f"Credential-guard and MCP registration refresh skipped ({failure}); "
            "re-run `mureo configure` to update them.",
            err=True,
        )


def _post_upgrade_refresh() -> None:
    """Make a successful upgrade actually take effect.

    The deployed skills (bundle + plugin native), the installed
    credential-guard hooks, the MCP registrations, and any always-on daemon
    otherwise keep the pre-upgrade version: skills are not re-copied, stale
    hooks and launch arguments stay in the host configs, and the daemon holds
    old code in memory. Refresh all of them so
    ``mureo upgrade`` is a single, reliable step, then report on the one the
    refresh cannot always finish — the deployed skills of a host it does not
    write to (#728).
    """
    _refresh_deployed_skills()
    _refresh_native_skills()
    _refresh_in_new_interpreter()
    _restart_managed_service()
    _report_skill_freshness()


@upgrade_app.callback(invoke_without_command=True)
def upgrade(
    packages: list[str] | None = typer.Argument(  # noqa: B008
        None,
        metavar="[PACKAGE]...",
        help=(
            "Package(s) to upgrade in the mureo venv. Defaults to `mureo` "
            "itself. Each entry may be a bare name (`mureo-foo`) or a "
            "pinned spec (`mureo-foo==1.2.3`)."
        ),
    ),
    all_: bool = typer.Option(
        False,
        "--all",
        help=(
            "Upgrade mureo and every installed `mureo-<name>` plugin found "
            "in the current venv (sys.executable). Prefix squatters like "
            "`mureology` are not matched."
        ),
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Print the pip commands that would run; do not invoke pip.",
    ),
    no_refresh: bool = typer.Option(
        False,
        "--no-refresh",
        help=(
            "Skip the post-upgrade refresh (re-deploying skills, upgrading "
            "credential-guard hooks and MCP registrations, restarting the "
            "always-on service). By default a successful upgrade refreshes "
            "them all so the new version actually takes effect."
        ),
    ),
) -> None:
    """Upgrade mureo and/or its plugins in the active pipx venv."""

    targets = _resolve_targets(packages or [], all_)

    if dry_run:
        # shlex.join keeps the preview shell-safe and copy-pasteable —
        # ``sys.executable`` on macOS pipx installs typically contains
        # spaces (e.g. ``Library/Application Support/pipx/...``).
        typer.echo(shlex.join(pip_self_upgrade_cmd()))
        typer.echo(shlex.join(pip_install_cmd(targets)))
        return

    _ensure_pip_available()

    # A failed self-upgrade is reported inside and never stops the upgrade.
    _run_pip_self_upgrade()

    rc = _run_pip_install(targets)
    if rc != 0:
        raise typer.Exit(code=rc)

    # The upgrade landed. Make it actually take effect: refresh the deployed
    # skills (otherwise still the old format) and restart any always-on daemon
    # (otherwise still running old code). Best-effort; never fails the upgrade.
    if not no_refresh:
        _post_upgrade_refresh()
