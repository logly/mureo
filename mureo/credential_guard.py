"""Shared PreToolUse credential-guard hook templates (#393).

Single source of truth for the guard hooks installed into Claude Code's
``~/.claude/settings.json`` and Codex's ``~/.codex/hooks.json``.  The two
installers previously carried copy-pasted templates, which is how the
non-blocking ``sys.exit(1)`` bug shipped to both hosts.

Blocking contract (identical for Claude Code and Codex): a PreToolUse hook
blocks by printing ``{"hookSpecificOutput": {"permissionDecision": "deny",
...}}`` to stdout and exiting 0, or by exiting 2 with the reason on stderr.
Any other non-zero exit — including 1 — is a *non-blocking* hook error and
the tool call proceeds.  The deny-JSON form is used here because an
interpreter crash (exit 1) can never be mistaken for an intentional block.

Two guards are installed:

* Path guard (``Read|Edit|Write|Grep|Glob|NotebookEdit``): denies when
  *either* the realpath-resolved target (``os.path.realpath`` after
  ``expanduser``) *or* the logical target (``os.path.abspath`` after
  ``expanduser``, no symlink resolution) lands inside ``~/.mureo``. The
  realpath check closes the outside-in evasion (a link outside the dir that
  resolves into it); the logical check closes the inside-out evasion (a
  ``~/.mureo/credentials.json`` that is itself a symlink pointing OUT — its
  realpath escapes the dir, but the requested path is still under it). Both
  cover every file in the directory, not just ``credentials.json``.
* Bash guard: normalizes the command *once* into the text a shell would
  read after quoting, line continuations and expansions are resolved, and
  applies four rules to it.  Any one of them denies.  Rules 1 and 2 read
  the directory name, rules 3 and 4 the two things a search that never
  spells the directory does write down.

  "Once" means one pass producing *sets* of readings — the command with its
  expansions taken out of its structure, the body of each expansion, and
  then every string brace expansion makes of those, read both the way this
  shell reads a quoted metacharacter and the way the next shell along does
  — and every rule runs against every reading it is entitled to.  What is
  forbidden is a rule that owns a string of its own; see bash_guard.

  How each step works, and why, is written down beside the code that does
  it: rules 1 to 4 and the single-reading principle in
  :mod:`mureo._credential_guard.bash_guard`, the quoting fold in
  :mod:`~mureo._credential_guard.quoting`, expansion spans and the second
  set of readings in :mod:`~mureo._credential_guard.spans`, and brace
  expansion and its budget in :mod:`~mureo._credential_guard.braces`.
  What follows here is what all of them add up to: what the guard refuses
  that it need not, what it does not cover, and how both are checked.

  Deliberate over-blocks, all in the safe direction:

  - anything unquoted that really does glob dotfiles: ``ls .*``, ``ls -d
    .??*``, ``rm -rf .[!.]*`` all reach ``~/.mureo`` from ``$HOME`` and
    all deny;
  - a component holding an expansion is unknown text, so ``ls .$X`` and
    ``cat .$(cmd)`` deny.  An arithmetic expansion is not treated any
    differently, so ``echo .$((1+1))`` and ``cat ~/.mure$((0))?/x`` deny
    too, though neither can reach the directory;
  - a format string that builds ``<something>.<something>`` is the shape
    of ``printf '%s.mureo/…' ~/``, and nothing in the text distinguishes
    them, so ``printf '%s.%s' a b`` denies.  ``%``-heavy everyday commands
    (``date +%Y-%m-%d``, ``git log --format=%h``, ``awk '{printf "%.2f",
    $1}'``, ``grep '100%'``, a commit message reading ``30% faster``) do
    not: the shape it refuses is a ``%`` template building ``x.y``;
  - brace structure the expansion budget could not resolve: in the first
    reading set, a single word holding more than sixteen groups, an inert
    span nested past the passes the mapping is given, or a word whose
    strings exceed the byte budget, and a word that needs expanding after
    the words before it have spent the command's work total; and in a
    quoted string or a
    here-document body the second set reads, a group it cannot enumerate,
    or an indivisible run of comma-bearing groups with no space anywhere
    between them — eleven or more two-way ones, a single group of more than
    1,024 alternatives, three or more letter ranges, or group-bearing words
    whose candidates pass the string total — a run a shell re-reading the
    string would multiply too — or a word reached after the work total.
    Both sets spend a bounded budget per word, so groups in different words
    do not multiply, and a work total counted over every pass of every
    occurrence of every word; the second set also counts the strings of the
    words that hold a group, and splits on the inner shell's own words, and it
    keeps whole a group whose space sits in a group nested in it, which bash
    would split;
  - an expansion whose body *ends* on a prefix of the directory's name,
    which is what reading the result as text of unknown extent costs.  A
    bare ``.`` is such a prefix, so ``echo $(ls .)`` denies although what it
    produces is a listing.  The expansion's result is not in the text, and a
    guard that cannot tell has to answer on the deny side; the bound on the
    cost is that the body has to end there — ``echo $(ls -a)``, ``echo
    $(basename a.txt)``, ``cd $(dirname a/b.txt)`` and ``diff <(sort a)
    <(sort b)`` are all allowed;
  - a dot-leading word with a bracket the guard does not read as a
    plain list of characters: ``ls .mure[o`` and an unquoted ``jq .[]``
    deny although bash takes both brackets literally, and so do a
    negation, a range of letters or a slice written straight after a
    dot (``ls *.[a-z]``, ``cp *.[!o] dir``, ``echo ${f%.[^.]*}``, ``case
    $x in .[^.]*)``, ``jq .[1:3]``).  From such a bracket on, the word
    is read as ``*``, because a class bash does close there can hold
    text the guard's reading of the word stops at, take its ``]`` from
    an expansion, or have been written in the other letter case.  A
    whole class listing letters, digits, ``_``, ``.`` and ranges of
    digits is read exactly, so ``jq .[0].name``, ``ls *.[ch]``, ``rm
    *.[0-9]`` and ``cat .git[hi]gnore`` are allowed, as are the jq
    filters and the ``case`` pattern in quotes;
  - brace structure whose contents did not resolve: a ``{...}`` the shell
    would expand whose contents hold both a separator and an expansion
    (``echo {a, $(date)}``, ``echo {a, $x}``), or a separator of the second
    kind.  Bash expands neither, so nothing real is refused by the first
    half; the second half costs a comma-bearing group written around text
    in another language, measured with the here-document bullet below.
    Such a span lies across words, so it is read with every string a word
    makes side by side, which also refuses one whose ``..`` and ``*/``
    come from two different strings of the same word (``echo {a
    {.,*}{.,/}}``) — text nobody types, and nothing bash makes of it
    reaches the directory.
    Both are the price of failing closed on contents the guard cannot
    account for rather than ignoring them, and both say so in their own
    reason rather than borrowing the budget's;
  - structure the span fold could not pair up: ``cat ~/x$(``, an unclosed
    backtick, and an unquoted ``{`` with no ``}`` after it (``echo a{b``,
    which bash does print).  The last is the price of refusing a brace group
    left open around an expansion, where the group's closing brace is the
    one the expansion took: the two are the same shape, and the guard cannot
    tell them apart without deciding the extent it just failed to decide.  A
    *closing* brace with nothing to close is not refused — ``echo a}b`` is
    allowed — because a stray closer hides nothing;
  - after an unquoted ``<<``, whatever a quote used to neutralise is live.
    An unmatched ``(`` or ``{`` in a body is structure the span fold cannot
    pair up, so ``print("{")`` and ``print("(")`` as the body of a python
    here-document are refused on the unresolved-structure ground above;
    and a quoted pattern written after a body is read as a pattern, so
    ``ls '.*'``, ``sed 's/.*//'`` and ``find . -name '.*'`` deny on the
    line after a terminator although the bullet above allows all three on
    their own.  A body holding a comma-bearing brace group around a call
    (``d = {"n": len([1, 2])}``) was on this list until a body's
    punctuation stopped being read as a command line's; it is an everyday
    script, and refusing it was the kind of cost that teaches people to turn
    a guard off.  What is left is the price of reading a body the way bash
    reads it, and the alternative, resolving quoting inside a body, is not
    something bash does, and a guard that has to agree with bash about where
    the shell text is cannot do it either.  Within the latch a refusal from
    rules 1 to 3 cannot claim the reference is live, because the guard has
    read text without resolving quoting and does not know; it says that
    instead of claiming the command can reach the directory;
  - a command longer than 64 KB, which is refused unread (see below);
  - sequence syntax this does not recognise — a three-part ``{a..z..2}``,
    an endpoint that is neither an integer nor a single letter — which is
    refused rather than reasoned about.  Bash expands a sequence only for
    those two endpoint kinds, so ``{-..0}`` is not a sequence at all and
    stays literal; the refusal costs nothing real.  Sequences that *are*
    recognised are read exactly, so ``echo {1..100}``, ``for i in
    {1..5}``, ``printf '%s' {A..Z}`` and ``touch file{1..20}.log`` are
    allowed — every one of them denied until the endpoints were consulted,
    which is the kind of over-block that teaches people to turn a guard
    off.

  Brace expansion itself used to be on this list — ``mv .{foo,bar}`` and
  ``rm .{a,b,c}`` denied although neither can name the directory.
  Expanding the alternatives exactly, rather than folding them to a
  placeholder, removed those: each alternative is judged on its own, and
  both are allowed.  That is the shape of the right fix for the remaining
  entries — compute what the shell would produce instead of approximating
  it — and where that is impossible, refuse rather than approximate.

  The coarse approximations that are left: an expansion's *text*
  (unknowable, so ``*`` in the command reading and a trailing wildcard on the
  body's), an expansion's *extent* (unknowable, so ``/``), and a ``%``
  template's result.  Two more — an unrecognised sequence group and a group
  with absurdly many alternatives — still take a coarse reading in the first
  reading set rather than being enumerated: a recognised sequence takes
  ``*`` alone, since neither an integer nor a letter can be a leading dot,
  and the other forms take both ``*`` and ``.*``.  The second reading set
  enumerates both of these where it can — a comma list whole, a letter range
  as a superset of the characters bash makes of it, an integer sequence as
  one endpoint — and refuses what it cannot.

  What the guard does not cover — measured, not assumed, and pinned by
  ``test_known_open_bypasses``:

  - the shell's own options.  ``shopt -s dotglob; cat ~/*/x`` reads the
    file; the command text says nothing about whether ``dotglob`` is set,
    and it can have been set in an earlier call on the same persistent
    shell or in the user's rc file.  Denying every ``*`` instead is not an
    option;
  - anything whose text the command does not contain: a name taken from a
    variable set elsewhere (``cat ~/$P/x``), or one written in a notation
    that has to be decoded first (``cat ~/$'\\x2emureo'/x``).  Every rule
    can only read what is written down.  Where the text *is* written down
    the guard does see it, which is why ``P=.mure?; cat ~/$P/x`` denies —
    and why a name an expansion assembles out of text its own body spells
    out is now decided, since a body's reading ends in a wildcard.  That
    narrows this entry rather than closing it: a body that spells none of
    the name is still a body with nothing in it to read;
  - extended globs (``.mure@(o|x)``), which bash parses only with
    ``extglob`` set, and which ``fnmatch`` does not implement;
  - patterns for *sibling* names (``~/.mur*_backup``): rule 2 asks only
    whether a pattern matches ``.mureo`` itself, whereas rule 1 does deny
    literal siblings such as ``~/.mureo_backup``;
  - ``config.json`` reached by a filename search, for the reason given
    with rule 4: the name is too common to deny;
  - a symlink into the directory under a name that mentions neither the
    directory nor a protected filename (``cat ~/notes/backup.json`` where
    that path is a link to the credentials file).  The *path* guard
    resolves symlinks in both directions and closes this; the Bash guard
    never touches the filesystem, so it cannot.  The two guards protect
    the same directory with different reach, and this is where they
    differ.

  The first two are not closable by inspecting command text, and no
  further rule should be added pretending otherwise.

  What is actually checked, and where — every number below is produced by
  committed code, not by a measurement someone once took:

  - ``tests/credential_guard_product.py`` builds a product of {how the
    parent directory is supplied: literal, ``$HOME``, ``"$HOME"``,
    ``$VAR``, ``"$VAR"``, ``${VAR}``, ``$VAR$EMPTY``, ``$1``, ``$(cmd)``,
    backtick} x {how the name is broken: not at all, continuation, two
    continuations, single-quote split, single-quoted character,
    double-quote split, double-quoted character, escaped character, class,
    wildcard, brace here, brace tail, brace whole, sequence, star} x {what
    the breaking form contains: plain, an alternative with its own dot,
    with two, a backup-looking name, a nested group, a metacharacter, a
    leading dot, a substitution, a substitution holding a space, a
    backtick substitution, an arithmetic expansion} x {how deeply it
    nests: 0, 1, 2, 3, 5, 8, 9, 11, 14, 20} x {where}.  3098 members.
    ``MUREO_RUN_EXHAUSTIVE_TESTS=1 pytest -m slow`` runs all of them,
    executing each in a throwaway ``HOME`` to confirm it really does read
    the marker file and then asking the guard: all 3098 read it, all 3098
    deny.  The default run checks an evenly-strided sample of 135, so
    every commit defends the property even without the slow pass;
  - the nesting cliff has its own table: every depth from 1 to 20 with
    two, three and five alternatives per level, 60 cells, run by default.
    Each asserts that the command really reads the marker file *and* that
    the guard denies it.  Against the commit before the refusal rule the
    deeper cells were allowed while bash read the file, the cliff falling
    at depth 11 for two alternatives per level and earlier for more;
  - the resource bounds have their own tests: expansion bombs up to
    multi-megabyte commands must still answer, and the 64 KB boundary must
    refuse on one side and not the other.

  Older figures that once appeared here — a random single-character fuzz —
  are gone rather than restated, because nothing in the repository
  reproduces them.  A number in a docstring with no committed artifact is
  a claim about the past, not a property of the code; if a measurement is
  worth quoting it is worth committing the thing that produces it.

  Each round of bugs here has been a product of axes the generator only
  walked the margins of.  It emitted continuations and it emitted
  substitutions, but never a continuation *inside* a substituted parent.
  Then it emitted brace groups, but every alternative was inert filler, so
  a group holding an unrelated dot could not be produced.  Then it had a
  "nested group" filler at one fixed depth, so 1510 members all sat at
  depth two or less and the cliff at eleven was invisible.  Each time the
  missing dimension was one level *inside* the last one added.

  Take the pattern rather than the instances: a form the generator cannot
  produce is a form nothing here has checked, and that applies to the
  insides of forms, to how deeply they nest, and to combinations of them,
  not only to the list of features.  Before trusting a number in this
  docstring, look at whether the generator can express the shape it claims
  to cover — and prefer a rule that fails closed on what it cannot resolve
  over a measurement that says the gap is not reachable.

Both comparisons are case-folded: macOS and Windows filesystems are
case-insensitive by default, so ``~/.MUREO/credentials.json`` opens the
real file.  On case-sensitive filesystems this can only over-block (a
genuinely distinct ``~/.MUREO`` directory), never under-block — the right
direction for a guard.

Both payloads fail closed.  A hook that exits non-zero for any reason
other than the documented block is a *non-blocking* error and the tool
call proceeds, so an exception escaping the payload is a bypass, not a
crash: ``sys.excepthook`` is set to print the deny JSON and exit 0.  This
was not academic — malformed stdin made both payloads exit 1 and let the
call through, as did a path with an embedded NUL, which makes
``os.path.realpath`` raise.

Failing closed is about time as well as exceptions.  ``sys.excepthook``
catches what Python raises; it cannot catch the host killing a hook that
overruns, and that process exits non-zero *without* printing the deny
JSON — which is precisely the non-blocking case where the tool call
proceeds.  A guard that is merely slow is a guard that is bypassed, and a
4 MB command of nested brace groups used to take it there: no answer in
45 seconds, 1.95 GB resident.  These bounds keep that shut, all of them
cheap: the command is refused unread above 64 KB; expansion is budgeted on
normalized bytes per word, and over the command on the work every pass did
(its bytes and a fixed cost per string) rather than on how many candidates
are left, and a word stops at the pass that spends what is left of that
total; a pass that has to revert stops the loop instead of letting the
remaining passes recompute and discard the same expansion; and a pattern
ending in brackets nothing closes is answered without matching it, because
matching looks for each one's closer and a long run of them made that
quadratic.  Multi-megabyte bombs now answer in about a fifth of a second,
and the shapes found to cost the most at 64 KB in a few seconds.  Nothing
legitimate comes near 64 KB;
if that ever stops being true, raise the bound deliberately rather than
letting the work grow to fit.

Which interpreter runs the payloads depends on the host and the operating
system.  On macOS and Linux both hosts get a line that names the interpreter
mureo itself runs under and falls back to ``python3`` on PATH only when that
interpreter is gone.  On Windows Claude Code starts that interpreter
directly, with no shell, and Codex gets a PowerShell line naming it.  The
portable line, which runs whatever ``python3`` the host finds on PATH, is
written only when mureo cannot tell which interpreter it runs under (see
:func:`_guard_hook` for why each form has its shape).  Only the Claude Code
hooks carry ``"onFailure": "block"``, which makes the host block a call when
the hook cannot start or times out; the Codex hooks do not, because Codex
records the user's trust against a hook's definition and its releases differ
in whether they read the key, and the lines naming the interpreter block
through exit 2 instead.  The
Windows portable line does not either, as ``python3`` is often not a command
there.  In the fallback and
the portable case the interpreter need not be the one mureo was installed
with, and the Bash payload needs **Python 3.8 or
newer** for ``itertools.accumulate(...,
initial=...)``; on anything older it raises, which fails closed — it
denies every Bash call rather than letting any through, so the symptom is
loud and safe rather than silent.  Keep it that way: a rewrite of the fold
that avoids ``initial=`` is fine, one that swallows the error is not.

WHAT THIS GUARD IS.  It is a deterrent against an agent reading the
credentials by accident or on a careless instruction — the cases that
actually happen.  It is not a security boundary and cannot be made into
one.  The agent runs as the user who owns the file, so it can read it
through any construction the text does not reveal: a variable, a
substitution, an encoding, a helper script, a language runtime.  The
earlier claim here that "real safety comes from filesystem permissions"
was wrong in the same direction: permissions do not stop a process running
as the owner either.  What actually limits the damage is not keeping
long-lived credentials where an autonomous agent runs, scoping and
rotating them, and the audit trail — not this hook.  Judge changes to it
by whether they make the common accident less likely without blocking real
work, and do not describe it as more than that.

NOTE: the python payloads run inside double quotes on a shell command line
(``python3 -ISc "..."``), so they must not contain double quotes, ``$``,
backticks, backslashes, newlines, or ``!`` — the last because a shell with
history expansion enabled rewrites ``!`` sequences inside double quotes.
Every one of those characters is also *data* the Bash guard needs, since
they are exactly the characters a shell treats as special, so each arrives
by ``chr()``: 33 ``!``, 34 ``"``, 36 ``$``, 39 ``'``, 92 backslash, 96
backtick.  ``tests/test_credential_guard.py`` enforces the prohibition, and
``TestGuardThroughARealShell`` runs the generated command through a real
bash so the wrapper's own quoting is exercised rather than assumed.
"""

from __future__ import annotations

import os
import shlex
import sys
from typing import Any

# The payloads are assembled in mureo._credential_guard, one module per
# step.  What callers and tests import is re-exported here: the payloads,
# the protected filenames, and the deny reasons callers refer to by name,
# with the check on them.  Nothing here uses the re-exports, hence the
# blanket per-import noqa.  The crash and empty-stdin reasons are built into
# the payloads and referred to by no caller, so they are not among the
# re-exports; tests that sweep every reason read the reasons module directly.
from mureo._credential_guard.bash_guard import (  # noqa: F401
    _BASH_GUARD_CODE,
    GUARDED_FILENAMES,
)
from mureo._credential_guard.path_guard import _PATH_GUARD_CODE
from mureo._credential_guard.reasons import (  # noqa: F401
    _BASH_REASON,
    _BUDGET_REASON,
    _FILENAME_REASON,
    _HEREDOC_REASON,
    _LAUNCH_REASON,
    _OVERSIZE_REASON,
    _PATH_REASON,
    _SAFE_REASON_CHARS,
    _SPAN_REASON,
    _UNRESOLVED_REASON,
    _deny_expr,
)

# Unique identifier used to detect (and upgrade/remove) mureo-installed hooks.
GUARD_TAG = "[mureo-credential-guard]"

# How a hook command starts its interpreter.  A host runs a hook in the folder
# it was opened in, and ``-c`` puts that folder first on the import path, so a
# file there named like a module the payload imports, directly or indirectly
# (``json.py``, ``re.py``, ``fnmatch.py``, ``linecache.py``, ...; which ones
# depends on the Python version), would be imported in place of the standard
# library's, run its own code and could replace the guard's decision.  ``-I``
# keeps that folder, the user site-packages and the ``PYTHON*`` variables off
# the import path; ``-S`` skips the ``site`` module, so ``.pth`` files and
# ``sitecustomize`` in the interpreter's site-packages are not run either.
# The payloads import only the standard library, so they lose nothing.  The
# options share one group because the whole command line is held under a
# length budget.
_GUARD_INTERPRETER = "python3"
_GUARD_FLAGS = "-ISc"
GUARD_LAUNCH = f"{_GUARD_INTERPRETER} {_GUARD_FLAGS}"

# Whether this process runs on Windows, where the hosts do not hand a hook
# line to a POSIX shell.  A constant so tests can build either form on any
# platform.
_ON_WINDOWS = os.name == "nt"

# The hosts whose guard hooks are written here, by the names the configure
# UI uses for them.
HOST_CLAUDE_CODE = "claude-code"
HOST_CODEX = "codex"
_HOSTS = (HOST_CLAUDE_CODE, HOST_CODEX)

# Matchers are regexes over the tool name. PATH_TOOLS_MATCHER lists the
# Claude Code tools that receive a filesystem path; entries for tools a host
# does not expose (e.g. Codex has no Read tool) simply never fire.
PATH_TOOLS_MATCHER = "Read|Edit|Write|Grep|Glob|NotebookEdit"
BASH_MATCHER = "Bash"


# This builder makes the two shell-line forms of the hook; the forms written
# on Windows (a shell-free hook and a PowerShell line) are described at
# :func:`_guard_hook`.  All of them carry the same payload.  The portable form,
# ``python3 -ISc "<payload>" # tag``, runs whatever ``python3`` the host's PATH
# and working folder resolve to; when that cannot run the payload at all (no
# ``python3``, or a version-manager shim that fails for the folder the host was
# opened in) the line exits non-zero without a decision, which a host treats as
# a non-blocking error and lets the call through.  The own-interpreter form:
#
#   p=<interpreter>; [ -x "$p" ] || p=python3; "$p" -ISc "<payload>" ||
#   { echo <reason> >&2; exit 2; } # tag
#
# - names the interpreter mureo runs under, so what a host's working folder or
#   PATH resolves ``python3`` to no longer decides whether the guard runs;
# - falls back to ``python3`` on PATH when that interpreter's file is gone or
#   not executable (a venv removed or moved), so the hook that is still
#   installed keeps guarding.  The choice is made before the payload starts:
#   an interpreter that is there but fails is not retried with ``python3``,
#   because the line holds the payload once and is already long;
# - exits 2 with a reason on stderr when the interpreter it picked could not
#   run the payload:
#   both hosts block on exit 2, and any other failing exit lets the call
#   through.  An allowed call is never turned into a block this way: a
#   payload that reaches a decision, deny or allow, exits 0.
#
# The form is POSIX ``sh`` syntax, so it is only produced off Windows, where
# both hosts hand the line to a POSIX shell with ``-c``.  On Windows a host may
# hand a line to PowerShell, where it does not parse, so this builder returns
# the portable form there, which also has to fit the Windows command-line
# budget the tests pin.
def _guard_command(code: str, own_interpreter: bool) -> str:
    """The hook line running ``code``, in the form described above."""
    interpreter = sys.executable
    if not own_interpreter or _ON_WINDOWS or not interpreter:
        return f'{GUARD_LAUNCH} "{code}" # {GUARD_TAG}'
    return (
        f'p={shlex.quote(interpreter)}; [ -x "$p" ] || p={_GUARD_INTERPRETER}; '
        f'"$p" {_GUARD_FLAGS} "{code}" || '
        f"{{ echo {shlex.quote(_LAUNCH_REASON)} >&2; exit 2; }} # {GUARD_TAG}"
    )


def path_guard_command(*, own_interpreter: bool = False) -> str:
    """The shell command for the path-based guard (Read/Edit/Write/Grep/Glob)."""
    return _guard_command(_PATH_GUARD_CODE, own_interpreter)


def bash_guard_command(*, own_interpreter: bool = False) -> str:
    """The shell command for the Bash command-text guard."""
    return _guard_command(_BASH_GUARD_CODE, own_interpreter)


# The characters PowerShell reads as a single quote: the ASCII one and the
# curly ones U+2018, U+2019, U+201A and U+201B.
_POWERSHELL_SINGLE_QUOTES = ("'", "\u2018", "\u2019", "\u201a", "\u201b")


def _powershell_quote(text: str) -> str:
    """``text`` as one PowerShell single-quoted string.

    Inside single quotes PowerShell takes every character literally except a
    single quote, and it counts U+2018, U+2019, U+201A and U+201B as single
    quotes too, so any of them would end the string early.  Each of the five
    is written twice, doubled with itself, which is how PowerShell's own
    escaping writes them and which reads back as the one character.
    """
    for quote in _POWERSHELL_SINGLE_QUOTES:
        text = text.replace(quote, quote * 2)
    return f"'{text}'"


# The PowerShell line Codex gets on Windows:
#
#   & '<interpreter>' -ISc "<payload>"; if ($LASTEXITCODE -ne 0)
#   { [Console]::Error.WriteLine('<reason>'); exit 2 } # tag
#
# - ``&`` runs the interpreter mureo runs under, named in single quotes;
# - the payload sits in double quotes, where PowerShell acts on ``"``, ``$``
#   and the backtick, none of which a payload holds (the same prohibition the
#   POSIX line needs), and on the curly quotes, which a payload cannot hold
#   because it is pure ASCII;
# - there is no fallback interpreter: when the named one is gone the call
#   fails, ``$LASTEXITCODE`` is not 0, and the line exits 2 with the reason,
#   which Codex reads as a block.  A payload that reaches a decision, deny or
#   allow, exits 0, so an allowed call is never turned into a block.
def _powershell_guard_command(code: str) -> str:
    """The PowerShell hook line running ``code`` with this interpreter."""
    return (
        f'& {_powershell_quote(sys.executable)} {_GUARD_FLAGS} "{code}"; '
        "if ($LASTEXITCODE -ne 0) { "
        f"[Console]::Error.WriteLine({_powershell_quote(_LAUNCH_REASON)}); "
        f"exit 2 }} # {GUARD_TAG}"
    )


# The hook dict written for each host, by operating system:
#
# - macOS and Linux, both hosts: the line :func:`_guard_command` builds naming
#   this interpreter, because Codex hands the line to a POSIX shell with ``-c``
#   just as Claude Code does.
# - Windows, Claude Code: the interpreter as ``command`` with the options, the
#   payload and the tag as ``args``, which the host starts directly.  No shell
#   is involved, so it does not matter whether the host would have used Git
#   Bash or PowerShell, and ``python3`` not being a command there no longer
#   matters.  The payloads ignore ``sys.argv``, so the trailing tag is inert;
#   it is there so :func:`is_guard_hook` can recognise the hook.
# - Windows, Codex: Codex has no shell-free form, and the line is PowerShell
#   because that is the shell Codex uses there.
#
# ``"onFailure": "block"`` makes the host block the call when the hook fails
# in a way the hook itself cannot report: it cannot start, or it times out.
# Only the Claude Code hooks carry it:
#
# - Codex records the user's trust against a hook's definition, and Codex
#   releases differ in whether they read this key.  A key that one release
#   drops and another reads would change the trusted definition when Codex
#   alone is updated, and the hook would stop running until trusted again.
#   The POSIX line and the PowerShell line already block through exit 2 when
#   the interpreter cannot run.
# - On Windows, the portable line (below) runs ``python3``, which is often not
#   a command there, so the key would block every guarded call.
#
# When this interpreter is unknown (an empty ``sys.executable``) there is
# nothing to name, so the portable line is written; ``_guard_command`` returns
# it off Windows too.  ``host=None`` is the portable line with no other key.
def _guard_hook(code: str, host: str | None) -> dict[str, Any]:
    """The inner hook dict running ``code`` for ``host``, as described above."""
    if host is None:
        return {"type": "command", "command": _guard_command(code, False)}
    if host not in _HOSTS:
        raise ValueError(f"unknown credential-guard host: {host!r}")
    if _ON_WINDOWS and sys.executable:
        if host == HOST_CODEX:
            return {"type": "command", "command": _powershell_guard_command(code)}
        return {
            "type": "command",
            "command": sys.executable,
            "args": [_GUARD_FLAGS, code, GUARD_TAG],
            "onFailure": "block",
        }
    hook = {"type": "command", "command": _guard_command(code, True)}
    if host == HOST_CLAUDE_CODE and not _ON_WINDOWS:
        return {**hook, "onFailure": "block"}
    return hook


def path_guard_entry(*, host: str | None = None) -> dict[str, Any]:
    """A fresh PreToolUse entry for the path guard, in ``host``'s form."""
    return {
        "matcher": PATH_TOOLS_MATCHER,
        "hooks": [_guard_hook(_PATH_GUARD_CODE, host)],
    }


def bash_guard_entry(*, host: str | None = None) -> dict[str, Any]:
    """A fresh PreToolUse entry for the Bash guard, in ``host``'s form."""
    return {
        "matcher": BASH_MATCHER,
        "hooks": [_guard_hook(_BASH_GUARD_CODE, host)],
    }


def guard_entries(*, host: str | None = None) -> list[dict[str, Any]]:
    """Fresh copies of both guard entries, in install order.

    Fresh so that callers merging them into parsed user config never alias
    dicts across two install targets.  ``host`` is :data:`HOST_CLAUDE_CODE`
    or :data:`HOST_CODEX` and selects that host's form on this operating
    system (see :func:`_guard_hook`); ``None`` is the portable form.  Any
    other value raises ``ValueError``.
    """
    return [path_guard_entry(host=host), bash_guard_entry(host=host)]


def is_guard_hook(hook: Any) -> bool:
    """True when ``hook`` (one inner hook dict) is mureo-tagged: the tag is in
    its ``command`` string or in one of its ``args`` strings.

    The shell-free form carries the tag in ``args`` only.  Any other field
    (``matcher`` and the like) is not looked at, and an ``args`` that is not a
    list, or an element of it that is not a string, carries no tag.
    """
    if not isinstance(hook, dict):
        return False
    command = hook.get("command")
    if isinstance(command, str) and GUARD_TAG in command:
        return True
    args = hook.get("args")
    return isinstance(args, list) and any(
        isinstance(arg, str) and GUARD_TAG in arg for arg in args
    )


def is_guard_entry(entry: Any) -> bool:
    """True when ``entry`` is a mureo-tagged PreToolUse entry.

    Detection is scoped to the inner hooks (:func:`is_guard_hook`) so a
    user's own entry whose matcher happens to contain the tag literal is
    never claimed.

    Matching is entry-level: installers drop the whole entry when any inner
    hook carries the tag. mureo only ever writes single-hook entries, so
    this is equivalent to the finer hook-level stripping that
    ``mureo.cli.settings_remove`` performs — it differs only on a
    hand-merged config where a user appended their own hook to a mureo
    entry.
    """
    if not isinstance(entry, dict):
        return False
    hooks = entry.get("hooks")
    if not isinstance(hooks, list):
        return False
    return any(is_guard_hook(hook) for hook in hooks)
