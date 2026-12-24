"""Rule 2 on bracket classes: what bash reads as a class, the guard refuses.

``fnmatch`` and bash disagree about brackets, and the path component the
rule examines can stop inside a class.  Every command in ``_REACHING`` is
one a real bash expands onto the protected directory; the guard has to
refuse each, and the premise is checked against a real shell so the list
cannot fill up with commands that deny because they are nonsense.

How these tests run the hook payloads is described in
``tests/test_credential_guard.py``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.credential_guard_product import POSIX_SHELL, build_home, reads_marker
from tests.credential_guard_support import _bash_guard_command, needs_shell
from tests.hook_guard_runner import BASH, deny_decision, run_guard_in_shell

needs_posix_shell = pytest.mark.skipif(
    not (POSIX_SHELL and BASH), reason="needs a POSIX bash to run the command"
)

_TAIL = "/credentials.json"

# Spellings of the directory's name that bash expands onto it.
_REACHING = [
    # Class syntax bash has and fnmatch does not.
    "~/.mure[^x]",
    "~/.[^.]*",
    "~/.mure[^]x]",
    "~/.mure[[:alpha:]]",
    "~/.[[:lower:]]ureo",
    "~/.mure[[=o=]]",
    "~/.mure[[.o.]]",
    # A negation in the other letter case.
    "~/.mure[!O]",
    "~/.[!MX]ureo",
    # A member the component stops at.
    "~/.m[u:]reo",
    "~/.m[:u]reo",
    "~/.m[u+]reo",
    "~/.m[@u]reo",
    "~/.m[u%]reo",
    "~/.m[~u]reo",
    "~/.m[u#]reo",
    "~/.m[u=]reo",
    '~/.m[u" "]reo',
    "~/.m[u\\ ]reo",
    '~/.m[u"]"]reo',
    "~/.m[u']']reo",
    "~/.[m:]ure[o]",
    "~/.[m]ure[o:]",
    # An expansion inside the class.
    "~/.m[$(echo u)]reo",
    "~/.m[`echo u`]reo",
    "~/.mure[$((0))o]",
    "~/.mure[o$nothing]",
    "~/.m[$'u']reo",
    '~/.m[$"u"]reo',
    # An expansion that supplies the closing bracket.
    "~/.m[$(echo u])*",
    "~/.m[`echo u]`*",
]

# The same, where an earlier assignment holds the text.
_REACHING_BY_VARIABLE = [
    "x=u; cat ~/.m[$x]reo" + _TAIL,
    "x=u; cat ~/.m[${x}]reo" + _TAIL,
    "x=u]; cat ~/.m[$x*" + _TAIL,
    "x=u]reo; cat ~/.m[$x" + _TAIL,
]

_ALL_REACHING = ["cat " + name + _TAIL for name in _REACHING] + _REACHING_BY_VARIABLE

# A range that starts on an uppercase letter holds every lowercase one
# where ranges follow code points, which depends on the shell's version
# and locale, so these are refused without being run.
_REACHING_BY_CODE_POINT = [
    "cat ~/.mur[F-z]o/credentials.json",
    "cat ~/.m[Z-z]reo/credentials.json",
]

# Refused although bash takes the bracket literally and reaches nothing:
# from a bracket the guard does not read as a plain list of characters,
# the rest of the component is unknown.
_OVER_BLOCKED = [
    "ls ~/.mure[o",
    "ls ~/.[m]ure[o][",
    "echo x .[y",
    "jq .[] data.json",
    "jq .[].name data.json",
    "jq .[1:3] data.json",
    "ls *.[a-z]",
    "cp *.[!o] /tmp/x",
    "ls ~/.[n-z]ureo",
    "ls ~/.[!m]ureo",
    "f=a.txt; echo ${f%.[^.]*}",
    "case $x in .[^.]*) echo dot;; esac",
]

# A whole class listing letters, digits, `_`, `.` and ranges of digits is
# read exactly, so these are decided by what they can match.
_ALLOWED = [
    "jq .[0] data.json",
    "jq .[0].name data.json",
    "jq .items[] data.json",
    "jq '.[]' data.json",
    "jq '.[] | .name' data.json",
    "ls *.[ch]",
    "rm -f *.[0-9]",
    "ls /usr/share/man/man1/*.[1-9]",
    "ls -d .[0-9]*",
    "echo ${v%.[0-9]*}",
    "jq '.[1:3]' data.json",
    "case $x in '.[^.]*') echo dot;; esac",
    "ls src/*.[ch]pp",
    "rm -f .[cz]shrc.bak",
    "cat .git[hi]gnore",
    "ls .env.[a-z]*",
    "ls .config/[a-z]*",
    "ls ~/.config/[^a]*",
    "ls ~/.[xyz]ureo",
    "ls ~/.mure[xy]",
    "tr -d [:space:] < notes.txt",
    "grep -E '^.[a-z]+' notes.txt",
    "sed -e 's/[.][^.]*//' notes.txt",
]

_DENIED_AS_BEFORE = [
    "ls ~/.[m]ureo",
    "ls ~/.mure[o]",
    "ls ~/.mure[n-p]",
    "ls ~/.mure[!x]",
    "ls ~/.m[u]re[o]*",
    "ls -d .[!.]*",
]


def _denies(command: str, home: Path) -> bool:
    proc = run_guard_in_shell(_bash_guard_command(), {"command": command}, home)
    assert proc.returncode == 0, proc.stderr
    return deny_decision(proc) == "deny"


@needs_shell
@pytest.mark.unit
class TestBracketClasses:
    @pytest.mark.parametrize("command", _ALL_REACHING)
    def test_denies_a_class_bash_expands_onto_the_directory(
        self, tmp_path: Path, command: str
    ) -> None:
        assert _denies(command, build_home(tmp_path)), command

    @needs_posix_shell
    @pytest.mark.parametrize("command", _ALL_REACHING)
    def test_each_of_them_really_reads_the_file(
        self, tmp_path: Path, command: str
    ) -> None:
        """The premise: a real bash prints the credentials file for each."""
        assert reads_marker(command, build_home(tmp_path), BASH or "bash"), command

    @pytest.mark.parametrize("command", _REACHING_BY_CODE_POINT)
    def test_denies_a_range_that_starts_on_an_uppercase_letter(
        self, tmp_path: Path, command: str
    ) -> None:
        assert _denies(command, build_home(tmp_path)), command

    @pytest.mark.parametrize("command", _DENIED_AS_BEFORE)
    def test_denies_a_plain_class_that_matches(
        self, tmp_path: Path, command: str
    ) -> None:
        assert _denies(command, build_home(tmp_path)), command

    @pytest.mark.parametrize("command", _OVER_BLOCKED)
    def test_refuses_a_bracket_it_cannot_read_as_a_plain_class(
        self, tmp_path: Path, command: str
    ) -> None:
        """Over-blocks, recorded as such: none of these reaches the directory."""
        assert _denies(command, build_home(tmp_path)), command

    @pytest.mark.parametrize("command", _ALLOWED)
    def test_allows_a_plain_class_that_cannot_match(
        self, tmp_path: Path, command: str
    ) -> None:
        assert not _denies(command, build_home(tmp_path)), command
