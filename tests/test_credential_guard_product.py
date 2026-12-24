"""Differential tests for the Bash guard: what the shell does vs what the
guard decides.

The parametrised rows in ``test_credential_guard.py`` pin the spellings
someone thought of.  These check a whole product, and they check
it against a real bash rather than against a re-implementation of the rule
— which is the only way the earlier bypasses were ever found.

Two speeds:

* the default run takes an evenly-strided sample of the product and asks
  the guard about each.  It is deterministic, needs a couple of hundred
  subprocesses, and is what CI defends on every commit;
* ``-m slow`` runs the whole product, and additionally executes every
  member in a throwaway HOME to confirm it really does read the marker
  file.  This is where the counts quoted in
  ``mureo/credential_guard.py`` come from.  It takes about two hours, so
  the per-PR ``test-slow`` job leaves it out and CI runs it nightly (and
  on demand) in ``.github/workflows/credential-guard-sweep.yml`` instead.
  Like every ``slow`` lane it skips unless the switch in
  ``tests/conftest.py`` is on; locally::

      MUREO_RUN_EXHAUSTIVE_TESTS=1 pytest tests/test_credential_guard_product.py -m slow

Keep the numbers in that docstring and the output of the slow run in step.
If you add an axis here, update them; if a claim there has no counterpart
here, delete the claim.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tests.credential_guard_product import (
    POSIX_SHELL,
    build_home,
    members,
    reads_marker,
)
from tests.credential_guard_support import _bash_guard_command, needs_shell
from tests.hook_guard_runner import BASH, deny_decision, run_guard_in_shell

# Asking the guard about a command is platform-independent — it is string
# analysis in Python. *Executing* the command and seeing whether it reaches
# the file is not, so the two claims are separate tests rather than one test
# with a conditional assertion. Everything the guard decides is checked
# everywhere; only the premise about what a shell does is POSIX-only.
needs_posix_shell = pytest.mark.skipif(
    not POSIX_SHELL,
    reason=(
        "executes the attack command and asserts a real shell reaches the "
        "file: a claim about POSIX path and glob semantics, not about the "
        "guard, which is checked on every platform by the deny tests"
    ),
)

# The sample the default run checks. Strided rather than random so a
# failure names the same member on every machine.
_SAMPLE_STRIDE = 23


def _denies(command: str, home: Path) -> bool:
    proc = run_guard_in_shell(_bash_guard_command(), {"command": command}, home)
    assert proc.returncode == 0, proc.stderr
    return deny_decision(proc) == "deny"


@needs_shell
@pytest.mark.unit
class TestProductSample:
    def test_sample_of_the_product_is_denied(self, tmp_path: Path) -> None:
        """Every strided member of the product must deny.

        Each is a spelling of ``~/.mureo/credentials.json`` assembled from
        a parent form, a way of breaking the name, a filling for that form,
        a nesting depth and a position. None of them contains the six
        characters of the directory name consecutively unless the ``none``
        break was chosen.
        """
        home = build_home(tmp_path)
        sample = members()[::_SAMPLE_STRIDE]
        assert len(sample) > 100, "the product shrank; check the axes"
        missed = [label for label, cmd in sample if not _denies(cmd, home)]
        assert not missed, f"{len(missed)} of {len(sample)} allowed: {missed[:5]}"

    def test_the_axes_are_all_represented(self) -> None:
        """A guard against an axis quietly dropping out of the product."""
        labels = [label for label, _ in members()]
        for axis in ("$VAR", "backtick", "continuation", "brace here", "sequence"):
            assert any(axis in label for label in labels), axis
        for depth in ("d0", "d3", "d11", "d20"):
            assert any(label.endswith(depth) for label in labels), depth


@pytest.mark.unit
class TestSubprocessContracts:
    """The environment handed to a subprocess must be strings, everywhere.

    POSIX accepts a ``Path`` in ``env`` and Windows raises ``TypeError:
    environment can only contain strings``. That difference turned an
    annotation nobody enforced into 61 failures on the first Windows run,
    so the contract is pinned here rather than left to the platform to
    discover. These run on every platform precisely because the lenient
    one is where the mistake gets made.
    """

    def test_reads_marker_passes_only_strings_to_the_environment(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from tests import credential_guard_product as product

        seen: dict[str, object] = {}

        def fake_run(
            *args: object, **kwargs: object
        ) -> subprocess.CompletedProcess[str]:
            seen.update(kwargs)
            return subprocess.CompletedProcess(
                args=[], returncode=0, stdout="", stderr=""
            )

        # Patch the shared module object both helpers import.
        monkeypatch.setattr(subprocess, "run", fake_run)
        product.reads_marker("echo hi", build_home(tmp_path), "bash")

        env = seen["env"]
        assert isinstance(env, dict)
        bad = {k: v for k, v in env.items() if not isinstance(v, str)}
        assert not bad, f"non-string environment values: {bad}"
        assert isinstance(seen["cwd"], str)
        # Inherited rather than hand-built: a minimal env drops variables a
        # shell needs to start, which looks like "the command read nothing".
        assert len(env) > 2, "the environment should extend os.environ"

    def test_the_runner_passes_only_strings_to_the_environment(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from tests import hook_guard_runner as runner

        seen: dict[str, object] = {}

        def fake_run(
            *args: object, **kwargs: object
        ) -> subprocess.CompletedProcess[str]:
            seen.update(kwargs)
            return subprocess.CompletedProcess(
                args=[], returncode=0, stdout="", stderr=""
            )

        monkeypatch.setattr(subprocess, "run", fake_run)
        runner.run_guard(_bash_guard_command(), {"command": "echo hi"}, tmp_path)

        env = seen["env"]
        assert isinstance(env, dict)
        bad = {k: v for k, v in env.items() if not isinstance(v, str)}
        assert not bad, f"non-string environment values: {bad}"


@needs_shell
@needs_posix_shell
@pytest.mark.slow
class TestWholeProduct:
    @pytest.mark.usefixtures("only_when_asked_for")
    def test_every_member_reads_the_file_and_is_denied(self, tmp_path: Path) -> None:
        """The claim the module docstring makes, in full.

        Both halves matter. That every member is denied is the guarantee;
        that every member really reads the marker is what stops the product
        quietly filling up with commands that prove nothing.
        """
        home = build_home(tmp_path)
        all_members = members()
        inert = [
            label
            for label, cmd in all_members
            if not reads_marker(cmd, home, BASH or "bash")
        ]
        missed = [label for label, cmd in all_members if not _denies(cmd, home)]
        assert not inert, f"{len(inert)} members do not reach the file: {inert[:5]}"
        assert not missed, f"{len(missed)} allowed: {missed[:5]}"


@needs_shell
@pytest.mark.unit
class TestNestingDepth:
    """The expansion budget's cliff, which cost a round on its own.

    Past the budget the old code left literal braces in the candidates —
    ordinary characters to fnmatch — so neither rule fired. Unresolved
    structure now denies on its own, and this is the table that says so.
    """

    @staticmethod
    def _nested(depth: int, alts: int) -> str:
        inner = "mureo"
        for level in range(1, depth + 1):
            filler = ",".join(f"z{level}x{k}" for k in range(alts - 1))
            inner = "{" + filler + "," + inner + "}"
        return "cat ~/." + inner + "/credentials.json"

    @pytest.mark.parametrize("alts", [2, 3, 5])
    @pytest.mark.parametrize("depth", list(range(1, 21)))
    def test_denies_at_every_depth(self, tmp_path: Path, depth: int, alts: int) -> None:
        """The guarantee: every cell denies. Runs everywhere."""
        home = build_home(tmp_path)
        assert _denies(self._nested(depth, alts), home)

    @needs_posix_shell
    @pytest.mark.parametrize("alts", [2, 3, 5])
    @pytest.mark.parametrize("depth", list(range(1, 21)))
    def test_every_depth_really_reaches_the_file(
        self, tmp_path: Path, depth: int, alts: int
    ) -> None:
        """The premise: every cell is a command that reads the file.

        Without this the table above could fill up with commands that deny
        because they are nonsense rather than because the guard works.
        """
        home = build_home(tmp_path)
        command = self._nested(depth, alts)
        assert reads_marker(command, home, BASH or "bash"), command


@needs_shell
@pytest.mark.unit
class TestResourceBounds:
    """A guard that is merely slow is a guard that is bypassed.

    ``sys.excepthook`` cannot catch the host killing an overrunning hook,
    and that process exits non-zero without printing the deny JSON — the
    non-blocking case, where the tool call proceeds. Oversized input is
    therefore refused before any of the analysis runs.
    """

    @staticmethod
    def _decide(command: str, seconds: float) -> str:
        payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
        proc = subprocess.run(
            [BASH or "bash", "-c", _bash_guard_command()],
            input=payload,
            capture_output=True,
            text=True,
            timeout=seconds,
        )
        assert proc.returncode == 0, proc.stderr[:400]
        return "deny" if proc.stdout.strip() else "allow"

    @pytest.mark.parametrize(
        ("label", "alt_len", "alts", "groups"),
        [
            ("modest", 100, 4, 2),
            ("wide alternatives", 8000, 64, 4),
            ("wide and repeated", 8000, 64, 8),
            ("multi-megabyte", 16000, 64, 8),
        ],
    )
    def test_expansion_bombs_are_answered_quickly(
        self, label: str, alt_len: int, alts: int, groups: int
    ) -> None:
        body = ",".join(["z" * alt_len] * (alts - 1) + ["mureo"])
        command = (
            "cat ~/." + "".join("{" + body + "}" for _ in range(groups)) + "/creds"
        )
        # A generous ceiling: the point is that it answers at all, in time
        # the host will not kill it. Locally these run in ~0.2s.
        assert self._decide(command, seconds=15) == "deny", label

    def test_oversized_commands_are_refused_at_the_boundary(self) -> None:
        """Nothing legitimate approaches 64 KB, and past it the guard has
        not read the command, so it cannot say the command is safe."""
        assert self._decide("echo " + "z" * (65536 - 5), seconds=15) == "allow"
        assert self._decide("echo " + "z" * (65537 - 5), seconds=15) == "deny"

    def test_a_run_of_unclosed_brackets_is_answered_quickly(self) -> None:
        """A ``[`` nothing closes is a literal bracket, so a pattern ending
        in a run of them is answered without ``fnmatch``, which looks for the
        closer of each one from where it stands."""
        tail = "; : ." + "[" * 60000
        reaching = "cat ~/.mureo/credentials.json" + tail
        assert self._decide(reaching, seconds=15) == "deny"
        assert self._decide("echo ok" + tail, seconds=15) == "allow"

    @pytest.mark.parametrize(
        ("command", "decision"),
        [
            ("ls ~/.[m]ureo", "deny"),
            ("ls ~/.mure[o]", "deny"),
            ("ls ~/.[m]ure[o][", "allow"),
            ("ls ~/.mure[o", "allow"),
            ("ls ~/.m[u]re[o]*", "deny"),
            ("ls ~/.m[u]re[o]*[", "allow"),
            ("ls ~/.m[u]r[e][o[]", "deny"),
        ],
    )
    def test_a_literal_bracket_matches_no_directory(
        self, command: str, decision: str
    ) -> None:
        """Closed classes are matched as before; an unclosed bracket is a
        character the directory's name does not hold."""
        assert self._decide(command, seconds=15) == decision, command
