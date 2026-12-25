"""The supported Python versions agree everywhere they are stated.

The trove classifiers in ``pyproject.toml`` and the ``test`` job matrix in
``.github/workflows/ci.yml`` must list the same versions: a version that is
declared but never tested, or tested but never declared, is the drift this
file catches. The quickstart smoke matrices in
``.github/workflows/quickstart-smoke.yml`` run a subset and must keep both
ends of that range, and the documents that tell a reader which Python to
install must state the same range.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml
from packaging.specifiers import SpecifierSet

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = REPO_ROOT / "pyproject.toml"
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"
SMOKE_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "quickstart-smoke.yml"
CLASSIFIER_PREFIX = "Programming Language :: Python :: "
SMOKE_JOBS = ("from-checkout", "from-pypi")
VERSION_RANGE_DOCS = (
    "README.md",
    "README.ja.md",
    "docs/getting-started.md",
    "docs/getting-started.ja.md",
    "CONTRIBUTING.md",
    "docs/ABI-stability.md",
)
# "3.10–3.14", "3.10 to 3.14" and the Japanese "3.10〜3.14".
RANGE_SEPARATORS = ("–", "to", "〜")


def _version_key(version: str) -> tuple[int, int]:
    major, minor = version.split(".")
    return int(major), int(minor)


def _project() -> dict[str, Any]:
    data = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    project: dict[str, Any] = data["project"]
    return project


def _declared_versions() -> list[str]:
    """Return the ``3.X`` classifier versions, sorted numerically."""
    versions = {
        classifier.removeprefix(CLASSIFIER_PREFIX)
        for classifier in _project()["classifiers"]
        if classifier.startswith(CLASSIFIER_PREFIX)
    }
    minors = [v for v in versions if v.count(".") == 1]
    assert minors, "pyproject.toml declares no Python 3.X classifier"
    return sorted(minors, key=_version_key)


def _matrix_versions(workflow: Path, job: str) -> list[str]:
    """Return a job's ``python-version`` matrix, insisting on strings.

    A bare ``3.10`` in YAML loads as the float ``3.1``, so a non-string
    entry is reported rather than silently compared.
    """
    data = yaml.safe_load(workflow.read_text(encoding="utf-8"))
    try:
        values = data["jobs"][job]["strategy"]["matrix"]["python-version"]
    except (KeyError, TypeError) as exc:
        raise AssertionError(
            f"{workflow.name} job {job!r} has no strategy.matrix.python-version"
        ) from exc
    assert isinstance(values, list), (
        f"{workflow.name} job {job!r}: python-version must be a literal list, "
        f"got {values!r}"
    )
    non_strings = [v for v in values if not isinstance(v, str)]
    assert not non_strings, (
        f"{workflow.name} job {job!r}: python-version entries must be quoted "
        f"strings, got {non_strings!r}"
    )
    return list(values)


def test_declared_and_tested_versions_are_the_same_set() -> None:
    declared = set(_declared_versions())
    tested = set(_matrix_versions(CI_WORKFLOW, "test"))
    assert declared == tested, (
        f"declared only: {sorted(declared - tested, key=_version_key)}; "
        f"tested only: {sorted(tested - declared, key=_version_key)}"
    )


def test_requires_python_floor_is_the_lowest_declared_version() -> None:
    """``requires-python`` admits the lowest declared minor and not the one below."""
    spec = SpecifierSet(_project()["requires-python"])
    lowest = _declared_versions()[0]
    major, minor = _version_key(lowest)
    below = f"{major}.{minor - 1}"
    assert spec.contains(lowest), f"{spec} excludes declared floor {lowest}"
    assert not spec.contains(below), f"{spec} admits undeclared {below}"


@pytest.mark.parametrize("job", SMOKE_JOBS)
def test_quickstart_smoke_covers_the_lowest_and_highest_declared_versions(
    job: str,
) -> None:
    declared = _declared_versions()
    smoked = _matrix_versions(SMOKE_WORKFLOW, job)
    missing = [v for v in (declared[0], declared[-1]) if v not in smoked]
    assert not missing, f"quickstart smoke job {job!r} skips {missing}"


@pytest.mark.parametrize("doc", VERSION_RANGE_DOCS)
def test_docs_state_the_declared_version_range(doc: str) -> None:
    """Each document gives the range as ``<lowest> <separator> <highest>``.

    The default download on python.org can be newer than the versions the
    dependencies install on, so a bare "3.10+" sends readers to a Python
    on which ``pip install mureo`` fails. The range is matched as a whole:
    the highest version appearing somewhere else in the file (a dependency
    pin, a URL) does not count.
    """
    declared = _declared_versions()
    lowest, highest = declared[0], declared[-1]
    separators = "|".join(re.escape(sep) for sep in RANGE_SEPARATORS)
    stated_range = re.compile(
        rf"(?<![\d.]){re.escape(lowest)}\s*(?:{separators})\s*"
        rf"{re.escape(highest)}(?!\d)"
    )
    text = (REPO_ROOT / doc).read_text(encoding="utf-8")
    assert stated_range.search(
        text
    ), f"{doc} does not state the supported range {lowest}–{highest}"
