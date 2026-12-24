"""Brace expansion in the first reading set is spent a word at a time.

A brace group is part of one word, so the strings a command's groups make are
the strings each word makes, side by side.  Enumerating the whole command at
once multiplied the groups of different words together, so nine ordinary
groups anywhere in a command — nine lines of a python here-document, nine
arguments — ran out of budget although no word held more than one.  These
tests pin both halves of expanding a word at a time: the product is gone, and
nothing a rule used to see in the whole-command candidates is lost.

How these tests run the hook payloads is described in
``tests/test_credential_guard.py``; the helpers they share are in
``tests/credential_guard_support.py``.
"""

from __future__ import annotations

import importlib
import itertools
import json
import os
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from tests.credential_guard_product import POSIX_SHELL, build_home, reads_marker
from tests.credential_guard_support import (
    _bash_guard_command,
    _refusal_category,
    needs_shell,
)
from tests.hook_guard_runner import BASH, run_guard_in_shell

needs_posix_shell = pytest.mark.skipif(
    not POSIX_SHELL,
    reason="executes the command and asserts a real shell reaches the file",
)

# Children's CPU is read through ``resource``, which only POSIX has.
_RESOURCE = importlib.import_module("resource") if os.name == "posix" else None

_GWS_LINE = 'gws("drafts","list",json.dumps({"userId":"me","maxResults":100}))'


def _python_heredoc(lines: list[str], quoted: bool = True) -> str:
    delimiter = "'EOF'" if quoted else "EOF"
    return "python3 <<" + delimiter + "\n" + "\n".join(lines) + "\nEOF"


def _fillers(count: int) -> list[str]:
    """``count`` distinct words, each holding one two-way group."""
    return [f"k{i}{{a,b}}" for i in range(count)]


def _category(command: str, home: Path) -> str | None:
    proc = run_guard_in_shell(_bash_guard_command(), {"command": command}, home)
    assert proc.returncode == 0, proc.stderr
    return _refusal_category(proc)


@needs_shell
@pytest.mark.unit
class TestGroupsInDifferentWordsDoNotMultiply:
    """Groups in separate words are allowed however many there are."""

    @pytest.mark.parametrize(
        "command",
        [
            _python_heredoc([_GWS_LINE] * 9),
            _python_heredoc([_GWS_LINE] * 40),
            _python_heredoc([_GWS_LINE.replace("100", str(i)) for i in range(9)]),
            _python_heredoc([_GWS_LINE] * 9, quoted=False),
            _python_heredoc([f'd{i} = {{"a":{i},"b":{i}}}' for i in range(9)]),
            _python_heredoc([f'd{i} = {{"a":{i},"b":{i}}}' for i in range(200)]),
            "cat > data.json <<'EOF'\n"
            + "\n".join(f'{{"id":{i},"name":"item{i}"}}' for i in range(50))
            + "\nEOF",
            "echo " + " ".join(_fillers(9)),
            "mkdir -p " + " ".join(f"d{i}/{{lib,bin}}" for i in range(12)),
        ],
    )
    def test_is_allowed(self, fake_home: Path, command: str) -> None:
        assert _category(command, fake_home) is None, command


def _around(word: str, fillers: list[str], where: str) -> list[str]:
    if where == "first":
        return [word, *fillers]
    if where == "last":
        return [*fillers, word]
    half = len(fillers) // 2
    return [*fillers[:half], word, *fillers[half:]]


# (the word that reaches the file, the refusal it gives). Rules 1 and 2 are
# arguments of `cat`, among the fillers; rules 3 and 4 are the pattern of a
# tree search, which takes one argument, so the fillers go into an `echo`
# before and after it.
_IN_ARGUMENTS = [
    ("~/.mure{o,x}/credentials.json", "directory"),
    ("~/.{mure?,x}/credentials.json", "directory"),
]
_IN_A_SEARCH = [
    ("-path {'*mureo*',} -name credentials.json", "directory"),
    ("-name {credentials.json,}", "filename"),
]


def _reaching_cases() -> list[tuple[str, str]]:
    cases = []
    for count in (9, 30):
        fillers = _fillers(count)
        for where in ("first", "middle", "last"):
            for reach, category in _IN_ARGUMENTS:
                words = _around(reach, fillers, where)
                cases.append(("cat " + " ".join(words), category))
            for reach, category in _IN_A_SEARCH:
                words = _around("|", fillers, where)
                cut = words.index("|")
                command = (
                    "echo "
                    + " ".join(words[:cut])
                    + "; find ~ "
                    + reach
                    + " -exec cat {} +; echo "
                    + " ".join(words[cut + 1 :])
                )
                cases.append((command, category))
    return cases


def _heredoc_cases() -> list[str]:
    reach = "cat ~/.mure{o,x}/credentials.json"
    lines = ["echo " + word for word in _fillers(12)]
    return [
        # The word that reaches is in the body, which a shell runs.
        "bash <<'EOF'\n" + "\n".join(_around(reach, lines, where)) + "\nEOF"
        for where in ("first", "middle", "last")
    ] + [
        # The word that reaches is before the body, which holds the groups.
        reach + " - <<'EOF'\n" + "\n".join(_fillers(12)) + "\nEOF",
        reach + " - <<EOF\n" + "\n".join(_fillers(12)) + "\nEOF",
    ]


@needs_shell
@pytest.mark.unit
class TestAWordThatReachesTheFileIsStillRefused:
    """Expanding a word at a time loses nothing a rule reads.

    Every rule asks about a run of characters inside one word: a group is
    never spread over a separator, and each rule reads a separator as the
    boundary that the start or the end of a word is.  So a word that reaches
    the protected directory is refused for that reason with any number of
    groups around it — where the whole-command product refused it on the
    budget instead.
    """

    @pytest.mark.parametrize(("command", "category"), _reaching_cases())
    def test_is_refused_for_its_rule(
        self, fake_home: Path, command: str, category: str
    ) -> None:
        assert _category(command, fake_home) == category, command

    @pytest.mark.parametrize("command", _heredoc_cases())
    def test_in_and_around_a_here_document(self, fake_home: Path, command: str) -> None:
        assert _category(command, fake_home) == "heredoc", command

    @needs_posix_shell
    @pytest.mark.parametrize(
        "command",
        [c for c, _ in _reaching_cases()] + _heredoc_cases(),
    )
    def test_the_command_really_reaches_the_file(
        self, tmp_path: Path, command: str
    ) -> None:
        home = build_home(tmp_path)
        assert reads_marker(command, home, BASH or "bash"), command


@needs_shell
@pytest.mark.unit
class TestContentsThatDidNotResolveAreStillRefused:
    """A ``{...}`` spread over a separator is judged on the whole command.

    Such a span is not a group and lies in more than one word, so a word at a
    time cannot see it; it is decided on each reading with the words'
    expansions put back in place.  Groups elsewhere in the command do not
    change that answer.
    """

    @pytest.mark.parametrize(
        "span",
        [
            "{a, $(date)}",
            "{a, $x}",
            "{a, `date`}",
            "{a;b,c}",
            "{a,b(c)}",
            # The span is seen only once the group inside it is expanded.
            "{{a,b}, $x}",
            "{x{a,b}, $x}",
            # The separator-and-expansion shape comes from one alternative
            # of the inner group, next to the text around the group.
            "{a, b*{d,/c}}",
            "{a, b*{/c,d}}",
        ],
    )
    @pytest.mark.parametrize("where", ["first", "middle", "last"])
    def test_is_refused_on_its_own_ground(
        self, fake_home: Path, span: str, where: str
    ) -> None:
        words = _around(span, _fillers(12), where)
        command = "echo " + " ".join(words)
        assert _category("echo " + span, fake_home) == "unresolved", span
        assert _category(command, fake_home) == "unresolved", command

    def test_halves_from_two_strings_of_one_word_are_refused(
        self, fake_home: Path
    ) -> None:
        """The over-block that reading a word's strings side by side costs.

        The span's `..` comes from one string the second word makes and its
        `*/` from another; no single string has both, so no whole-command
        candidate held them together, but the side-by-side reading does.  Bash
        makes ``{a`` and four words ending in ``}`` of it, which reach nothing.
        """
        assert _category("echo {a {.,*}{.,/}}", fake_home) == "unresolved"


def _long_word(padding: int) -> str:
    """One word: ``padding`` letters and eight two-way groups, 256 strings."""
    return "p" * padding + "{a,b}" * 8


def _first_set_word(index: int) -> str:
    """A word of 64 strings of 1,218 bytes, which costs 160,000 in the first set.

    Each alternative holds a quoted space.  To this shell that space is text
    inside the word, so the group is a group; to a shell re-reading the
    string it splits the word, so the second set has no group here and the
    first set's total is the one that is spent.  Two passes run, the one that
    expands the group and the one that finds nothing left to expand, and each
    costs its bytes and 32 for each of its strings: 2 * (64 * 1,218 + 64 * 32).
    """
    alternatives = ",".join(f'"x y{j:02d}"' for j in range(64))
    return f"w{index:03d}" + "p" * 1209 + "{" + alternatives + "}"


def _first_set_command(count: int, tail: str = "") -> str:
    """``echo`` (36) and ``count`` words of 160,000: the 25th crosses 4,000,000."""
    words = [_first_set_word(i) for i in range(count)]
    return "echo " + " ".join(words + ([tail] if tail else []))


def _second_set_command(count: int, tail: str = "") -> str:
    """``count`` words of 64 strings of 10,000 bytes, in a string re-read.

    Each word costs 2 * (64 * 10,000 + 64 * 32) = 1,284,096 in the second
    set, after ``bash``, ``-c`` and ``echo`` (106), so the fourth crosses
    4,000,000; its 64 strings are far from the 4,096-string total.
    """
    alternatives = ",".join(f"a{j:02d}" for j in range(64))
    words = [f"v{i}" + "p" * 9995 + "{" + alternatives + "}" for i in range(count)]
    return "bash -c 'echo " + " ".join(words + ([tail] if tail else [])) + "'"


@needs_shell
@pytest.mark.unit
class TestABudgetPerWordAndATotal:
    """A word gets the budget the whole command had; the words share a total.

    One word may make 100,000 bytes over sixteen passes, at least what the
    whole command used to get (the same bytes over eight passes), so a
    command the old budget allowed is never refused by this one.  Every
    occurrence of every word then adds the work its passes did to a total of
    4,000,000 for its set.  The word that carries the total past it stops at
    the pass that does, which for a word of one group is the pass that
    finished it.  A later word that needs expanding is refused on the
    budget's own ground; one that does not is not.
    """

    def test_a_command_at_the_old_limit_is_allowed(self, fake_home: Path) -> None:
        # Eight groups in one word: the most the old eight passes expanded.
        assert _category("echo " + "{a,b}" * 8, fake_home) is None
        # 256 whole-command strings of 390 bytes, 99,840 in all: the old
        # budget's own edge.
        assert _category("echo " + _long_word(377), fake_home) is None

    def test_a_word_past_its_own_limit_is_refused(self, fake_home: Path) -> None:
        # 256 strings of 391 bytes is 100,096 bytes in the word alone.
        assert _category("echo " + _long_word(383), fake_home) == "budget"
        # Equal alternatives cost one string, so this is only passes: sixteen
        # groups take sixteen, and a seventeenth is past them.
        assert _category("echo " + "{a,a}" * 16, fake_home) is None
        assert _category("echo " + "{a,a}" * 17, fake_home) == "budget"

    def test_the_first_set_shares_a_work_total(self, fake_home: Path) -> None:
        # Twenty-four words leave the total at 3,840,036, under it; the
        # twenty-fifth carries it to 4,000,036 and still expands.
        assert _category(_first_set_command(24, "k{a,b}"), fake_home) is None
        assert _category(_first_set_command(25), fake_home) is None
        # Past the total a word that needs expanding is refused ...
        assert _category(_first_set_command(26), fake_home) == "budget"
        assert _category(_first_set_command(25, "k{a,b}"), fake_home) == "budget"
        # ... and one that is its own only string is not.
        assert _category(_first_set_command(25, "plain"), fake_home) is None

    def test_a_repeated_word_is_counted_each_time(self, fake_home: Path) -> None:
        word = _first_set_word(0)
        assert _category("echo " + " ".join([word] * 25), fake_home) is None
        assert _category("echo " + " ".join([word] * 26), fake_home) == "budget"

    def test_the_second_set_shares_a_work_total(self, fake_home: Path) -> None:
        # Three words leave 3,852,394, under the total; the fourth crosses it.
        assert _category(_second_set_command(3, "k{a,b}"), fake_home) is None
        assert _category(_second_set_command(4), fake_home) is None
        assert _category(_second_set_command(5), fake_home) == "budget"
        assert _category(_second_set_command(4, "k{a,b}"), fake_home) == "budget"
        assert _category(_second_set_command(4, "plain"), fake_home) is None

    @pytest.mark.parametrize(
        ("count", "category"), [(2048, None), (2049, None), (2050, "budget")]
    )
    @pytest.mark.parametrize("quoted", [True, False])
    def test_the_second_sets_string_total_is_where_it_was(
        self, fake_home: Path, count: int, category: str | None, quoted: bool
    ) -> None:
        # 2,048 words of two strings reach 4,096 and the next one still
        # expands, the same edge as before the work total.  An unquoted word
        # is read by both sets, and the second one's total is the lower here.
        words = " ".join(_fillers(count))
        command = f"bash -c 'echo {words}'" if quoted else f"echo {words}"
        assert _category(command, fake_home) == category


def _child_cpu() -> float:
    """CPU seconds the finished children of this process have used."""
    if _RESOURCE is None:
        return 0.0
    usage = _RESOURCE.getrusage(_RESOURCE.RUSAGE_CHILDREN)
    return float(usage.ru_utime + usage.ru_stime)


def _timed(command: str) -> tuple[str, float]:
    """The guard's answer to ``command``, and the CPU it spent on it.

    The ceiling is the one the other resource tests use: generous, because
    the point is that the hook answers before the host gives up on it.  CPU
    rather than elapsed time is what is bounded, so a busy machine does not
    decide the result.
    """
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    before = _child_cpu()
    proc = subprocess.run(
        [BASH or "bash", "-c", _bash_guard_command()],
        input=payload,
        capture_output=True,
        text=True,
        timeout=15,
    )
    spent = _child_cpu() - before
    assert proc.returncode == 0, proc.stderr[:400]
    return _refusal_category(proc) or "allow", spent


@needs_shell
@pytest.mark.unit
class TestALargeBodyIsAnsweredInTime:
    """Thousands of groups near the size limit still get an answer."""

    @staticmethod
    def _decide(line: str) -> str:
        body: list[str] = []
        size = 0
        while size < 60000:
            body.append(line.format(i=len(body)))
            size += len(body[-1]) + 1
        return _timed("python3 <<'EOF'\n" + "\n".join(body) + "\nEOF")[0]

    @pytest.mark.parametrize(
        "line",
        ['{{"a":{i},"b":{i}}}', 'x{i}={{"a":{i},"b":[{{"c":1,"d":2}}]}}'],
    )
    def test_answers(self, line: str) -> None:
        # About 4,000 group-bearing lines.  More than the second reading set's
        # total, which refuses on the budget; what is asserted is an answer.
        assert self._decide(line) in ("allow", "budget")

    def test_allows_two_thousand_groups(self) -> None:
        assert self._decide('d{i} = {{"a":{i},"b":"' + "x" * 12 + '"}}') == "allow"


_LETTERS = "abcdefghijklmnopqrstuvwxyz0123456789"


def _fit(prefix: str, words: list[str], suffix: str = "") -> str:
    """As many of ``words`` as fit a command of 65,000 characters."""
    out = prefix
    for word in words:
        if len(out) + len(word) + 1 + len(suffix) > 65000:
            break
        out += word + " "
    return out.rstrip() + suffix


def _fours(count: int) -> list[tuple[str, ...]]:
    return list(itertools.islice(itertools.combinations(_LETTERS, 4), count))


def _collapsing() -> list[str]:
    """Words that grow to thousands of strings and deduplicate to a few."""
    out = []
    for combo in _fours(2000):
        inner = ("{" + ",".join(combo) + "}") * 3
        out.append("{" + inner + "," + inner + "{,}" * 4 + "}")
    return out


def _hidden(index: int) -> str:
    """A group behind nine inert levels, more than one mapping step takes."""
    return "{" * 10 + f"x{index}" + "}" * 9 + ",b}"


_PAIRS = "{a,b}{c,d}{e,f}{g,h}{i,j}{k,l}{m,n}{o,q}{r,s}{t,u}{v,x}"
_ALL = ",".join(_LETTERS)
_NEST = "{" * 128 + "x" + "}" * 128


def _wide(count: int) -> str:
    """One group of ``count`` distinct alternatives."""
    return "{" + ",".join(f"{i:x}" for i in range(count)) + "}"


# (what the command is, the command, whether it must be refused).
_EXPENSIVE = [
    ("collapsing", lambda: _fit("echo ", _collapsing()), False),
    (
        "collapsing after a protected path",
        lambda: _fit("cat ~/.mureo/credentials.json; echo ", _collapsing()),
        True,
    ),
    (
        "an outer group of equal inner ones, re-read",
        lambda: _fit(
            "bash -c 'echo ",
            ["{" + ",".join(["{" + ",".join(c) + "}"] * 5) + "}" for c in _fours(3000)],
            "'",
        ),
        False,
    ),
    ("hidden groups", lambda: _fit("echo ", [_hidden(i) for i in range(4000)]), False),
    (
        "hidden groups, re-read",
        lambda: _fit("bash -c 'echo ", [_hidden(i) for i in range(4000)], "'"),
        False,
    ),
    (
        "a large word repeated",
        lambda: _fit("echo ", ["w" + "p" * 20 + _PAIRS] * 2000),
        False,
    ),
    (
        "many short strings",
        lambda: _fit(
            "echo ", ["{" + _ALL + "}{" + _ALL + "}" + str(i) for i in range(2000)]
        ),
        False,
    ),
    # No group to speak of, only words: the cost of going through them must
    # stay linear in their number.
    (
        "tens of thousands of one-letter words",
        lambda: _fit("echo ", ["a"] * 40000, " x{1,2}"),
        False,
    ),
    (
        "tens of thousands of one-letter words, re-read",
        lambda: _fit("bash -c 'echo ", ["a"] * 40000, " x{1,2}'"),
        False,
    ),
    # Thousands of groups in one word, behind a nest deep enough to keep the
    # mapping at work on every pass: what a string costs must not grow with
    # the groups it still holds, and the word that carries the total past it
    # must stop there rather than run all its passes.
    (
        "thousands of groups in one word",
        lambda: "echo " + _wide(65) + "{,}" * 5000 + _NEST,
        True,
    ),
    (
        "such words up to the total, then one more",
        lambda: "echo "
        + " ".join(
            [_wide(8) + "{,}" * 4000 + _NEST] * 3 + [_wide(65) + "{,}" * 5000 + _NEST]
        ),
        True,
    ),
    (
        "a thousand strings that each keep their groups",
        lambda: "echo " + _wide(1024) + "{,}" * 235 + _NEST,
        True,
    ),
]


@needs_shell
@pytest.mark.unit
class TestTheWorkOfExpandingIsBounded:
    """The total counts the work every pass did, not only what was left.

    A word can make thousands of strings in one pass and deduplicate to four
    in the next, or keep its group behind inert spans until a later pass; a
    total of the strings it ends with would let a command of such words run
    for minutes.  CPU is bounded on POSIX, where children's usage can be read.
    """

    @pytest.mark.parametrize(
        ("build", "refused"),
        [pytest.param(build, refused, id=name) for name, build, refused in _EXPENSIVE],
    )
    def test_answers_within_the_bound(
        self, build: Callable[[], str], refused: bool
    ) -> None:
        answer, spent = _timed(build())
        assert answer != "allow" if refused else answer in ("allow", "budget")
        assert spent < 10, spent
