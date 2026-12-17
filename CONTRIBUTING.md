# Contributing Guide

Thank you for your interest in contributing to mureo. This guide covers the development setup, coding standards, and PR workflow.

## Development Setup

### Prerequisites

- Python 3.10 to 3.14 (the versions the `test` job in CI runs)
- Git
- Node.js 20 or later (`node:test` was experimental before 20) — **only**
  to run the browser-asset tests
  (`node --test tests/js/*.test.js`). mureo ships no JavaScript
  dependencies, there is no `package.json` and no build step; Node is used
  purely as a test runner for the configure UI's browser assets
  (`tests/js/`). Skip it if you are not touching the
  configure UI — CI runs it either way.

### Clone and Install

```bash
git clone https://github.com/logly/mureo.git
cd mureo

# Install with dev tools
pip install -e ".[dev]"
```

### Verify Installation

```bash
# Run the test suite
pytest tests/ -v

# Check types
mypy mureo/

# Check linting
ruff check .
```

## Running Tests

### Full Test Suite

```bash
pytest tests/ -v
```

Run the suite in a clean virtualenv that has mureo and its `[dev]` extra and
nothing else. The root `tests/conftest.py` points the home directory at a
throwaway temp dir and hides any installed `mureo.runtime_context_factory`
entry point for the duration of every test, so a test that exercises a
credentials writer can never reach your real `~/.mureo/credentials.json` — nor
a plugin's shared credential store, which the write-path resolver would
otherwise prefer (#739). Keeping the venv clean keeps whatever else is
installed out of the results as well.

### With Coverage

```bash
pytest --cov=mureo --cov-report=term-missing
```

**Minimum coverage: 80%.** The CI pipeline will fail if coverage drops below this threshold (configured in `pyproject.toml`). Coverage must stay at or above 80%.

### Test Markers

Tests are categorized with pytest markers:

```bash
# Unit tests only
pytest -m unit

# Integration tests only
pytest -m integration
```

### MCP Server Startup Budget

`tests/test_mcp_startup_budget.py` pins what `import mureo.mcp.server` costs,
because an MCP client gives the server a fixed window to answer `initialize`
(30,000 ms by default in Claude Code) and a server that misses it contributes
no tools at all (#807). Two kinds of check live there:

- **Deterministic**, and the one that matters: no platform SDK, API client or
  transport stack may be asked for on mureo's own import path. It does not
  depend on how fast the machine is. A `sys.meta_path` finder records which
  module first asked for each forbidden module, and the test fails if any of
  them is mureo's — so what a third-party plugin imports for itself is charged
  to the plugin, and the check keeps its teeth in an environment that has
  plugins installed. One case is set up rather than waited for: a synthetic
  `mureo.runtime_context_factory` plugin, which is the configuration #807 was
  reported from and which CI would otherwise never exercise.
- A **CPU backstop**, for a new heavy dependency the module-name check cannot
  name. The child reports `time.process_time` and the parent compares it to a
  6 s ceiling, against an achieved cost of roughly 1.1 s. Not wall clock: the
  same import measured 7–9 s warm and 19 s cold on a loaded machine while its
  CPU time stayed inside a tenth of a second, which made the old wall-clock
  version a load meter.

```bash
# Raise the CPU ceiling for a slow machine or a loaded CI runner.
MUREO_MCP_IMPORT_BUDGET_SECONDS=20 pytest tests/test_mcp_startup_budget.py
```

Raise it for a slow machine, never to accept a regression: if the import got
slower, `python -X importtime -c 'import mureo.mcp.server'` names what was
added.

`tests/test_mcp_tool_validators.py` is the other half of #807: each tool's
`inputSchema` validator is compiled on that tool's first call, and these tests
hold the guarantee that deferring it does not weaken — a tool is still
validated on the call that compiles it, and an unusable schema still costs one
tool its validation and nothing else.

`tests/test_platform_submodule_imports.py` imports each submodule of
`mureo.google_ads` / `mureo.meta_ads` **first**, in a child interpreter of its
own, so the lazy `__init__` cannot hide an import cycle that only a single-file
`pytest` run would hit.

### Exhaustive (`slow`) lanes

A few checks are real but cost minutes of child interpreters: the exhaustive
submodule sweep above, the whole-product credential-guard enumeration, the
plugin strict-mode startup, and the per-package submodule-attribute sweep. They
are marked `slow` AND gated on an environment variable, so a plain `pytest`
skips them visibly (as skips in the summary, not as a silent deselect) and
running them has to be asked for by name:

```bash
MUREO_RUN_EXHAUSTIVE_TESTS=1 pytest -m slow
```

The `test-slow` CI job runs exactly that on one Python version. `pytest -m slow`
without the variable is a no-op by design — the marker alone says which tests
they are, the variable says you meant it.

One of them is left out of that job: `tests/test_credential_guard_product.py`,
the whole-product credential-guard enumeration, measured 1 h 56 m on a developer
machine (against 77 s for all the others together), which no per-PR job can
carry. The `credential-guard-sweep.yml` workflow runs it nightly instead, and can
be started by hand from the Actions tab (`workflow_dispatch`) — do that after
changing the guard rather than waiting for the night. A sweep that fails, times
out or is cancelled opens an issue labelled `guard-sweep`, or comments on the one
already open, with the job status (`failure` or `cancelled`) and a link to the
run; the run's `sweep.log` artifact holds the full output. To run it locally:

```bash
MUREO_RUN_EXHAUSTIVE_TESTS=1 pytest tests/test_credential_guard_product.py -m slow
```

### Browser Assets

The configure UI in `mureo/_data/web/` ships as plain `<script>`-loaded
files — no bundler, no module system, no build step. Most of it is guarded
by the `tests/test_web_assets_*.py` pins, which grep the shipped asset for
the names, strings and selectors a feature depends on.

Grepping cannot catch an inverted condition, so the DOM-free parts of the
Reports dashboard live in their own assets and are executed by Node's
built-in test runner:

```bash
node --test tests/js/*.test.js
```

| Asset | Global | What is in it |
| --- | --- | --- |
| `reports_logic.js` | `MUREO_REPORTS_LOGIC` | KPI withholding, freshness aggregation, conflict routing |
| `reports_format.js` | `MUREO_REPORTS_FORMAT` | Flag labels and severities, param detail, numbers, period labels |
| `reports_order.js` | `MUREO_REPORTS_ORDER` | The Reports index card order and how it is persisted |
| `reports_sparkline.js` | `MUREO_REPORTS_SPARKLINE` | Seven days of one metric as a line, with missing days left as gaps |
| `reports_display.js` | `MUREO_REPORTS_DISPLAY` | The detail view's reading of `summary.display` |
| `reports_chart.js` | `MUREO_REPORTS_CHART` | The daily chart, with points placed by date |
| `reports_triage.js` | `MUREO_REPORTS_TRIAGE` | The multi-client triage layer: which clients need attention, and the ranking |
| `reports_overview.js` | `MUREO_REPORTS_OVERVIEW` | Which view the Reports section shows, the portfolio figures, the daily feed |
| `reports_hero.js` | `MUREO_REPORTS_HERO` | The list screen's band: how many clients are fine and how many are not |
| `reports_index.js` | `MUREO_REPORTS_INDEX` | The list screen's model, composed once per render |
| `outcome_text.js` | `MUREO_OUTCOME_TEXT` | An outcome evaluation in words: verdict, reason, a row's role and note |

No install step: no `package.json`, no dependencies, no lockfile. Each
module publishes exactly one global for the browser and carries an inert
`module.exports` tail so Node can require the exact bytes the browser is
served. A new module needs three things: an entry in `_STATIC_ALLOWLIST`
(`mureo/web/static_assets.py`), a `<script>` tag ahead of `dashboard.js` in
`app.html`, and a row in the table at the top of
`tests/js/browser_contract.test.js` — which then asserts the same shipping
contract for it as for every other module.

When you add DOM-free logic to the configure UI, put it in one of these and
test it; rendering stays in `dashboard.js` and stays pinned statically.

### Test Framework

- **pytest** with **pytest-asyncio** (async tests auto-detected)
- **pytest-mock** for mocking
- All API calls must be mocked in tests -- no live API calls in CI

### Writing Tests

Most tests live directly in `tests/`, one `test_*.py` file per module or feature; `core`, `adapters`, `analytics`, `creative_studio` and `web` have their own `tests/<pkg>/` directory:

```
mureo/google_ads/client.py  →  tests/test_google_ads_client.py
mureo/context/strategy.py   →  tests/test_strategy.py
```

Example test:

```python
import pytest
from mureo.context import parse_strategy, StrategyEntry

@pytest.mark.unit
def test_parse_strategy_persona():
    text = "# Strategy\n\n## Persona\nB2B SaaS buyers.\n"
    entries = parse_strategy(text)
    assert len(entries) == 1
    assert entries[0].context_type == "persona"
    assert "B2B" in entries[0].content
```

## Coding Standards

### PEP 8

Follow [PEP 8](https://peps.python.org/pep-0008/) conventions. Formatting is enforced automatically.

### Type Annotations

**Required on all function signatures.** mureo uses `mypy --strict`.

```python
# Good
def get_campaign(doc: StateDocument, campaign_id: str) -> CampaignSnapshot | None:
    ...

# Bad (missing annotations)
def get_campaign(doc, campaign_id):
    ...
```

Use `from __future__ import annotations` at the top of every module for PEP 604 union syntax (`X | Y`).

### Frozen Dataclasses

All data models must use `frozen=True`:

```python
from dataclasses import dataclass

@dataclass(frozen=True)
class MyModel:
    name: str
    value: int
```

For fields containing mutable types (`dict`, `list`), use defensive copies in `__post_init__` or convert to immutable types (`tuple` instead of `list`).

### Immutability

Never mutate existing objects. Create new instances instead:

```python
# Good
new_entries = [*entries, new_entry]

# Bad
entries.append(new_entry)
```

### File Size

- Target: 200-400 lines per file
- Maximum: 800 lines
- If a file grows beyond this, extract logic into separate modules (see the Mixin pattern used in `google_ads/` and `meta_ads/`)

### Formatting and Linting

```bash
# Format code
black .

# Fix auto-fixable lint issues
ruff check --fix .

# Type check
mypy mureo/
```

Configuration is in `pyproject.toml`:

- **black**: line-length 88, target Python 3.10
- **ruff**: select rules E, F, I, N, W, UP, B, A, SIM, TCH, PLC0415, BLE
- **mypy**: strict mode

### Error Handling

- Handle errors explicitly. Never silently swallow exceptions.
- API client methods should raise `RuntimeError` with user-facing messages.
- Log technical details with the `logging` module, not `print()`.

### Consistency

Shape drifts before logic breaks. Keep the shape the codebase already has (see also **Consistency Rules** in `AGENTS.md`):

- **Failures have one shape per boundary.** MCP tool handlers fail through `mureo/mcp/_helpers.py` (`api_error_handler`, the `API error:` envelope, the `auth_error` result, `_json_result`, the `refused` / `error` envelope of `_failure_result`), read back by `failure_of` in `mureo/core/tool_failure.py` together with the policy-gate and exclusion-guardrail refusal texts (the reader, re-exported by `_helpers`; the writer stays in `_helpers` because it builds MCP `TextContent`); web handlers fail through `send_error_json`. Never add a new error shape, status word or `{"error": ...}` variant — extend the existing helper in one place instead, and keep `failure_of` (which `is_error_result` and the journal read) in step with it.
- **Search before you write a helper.** Look for one with the same purpose, not only the same name, and diff the bodies. If one exists, reuse it.
- **Do not add a function-local import to break an import cycle.** Fix the dependency direction. If an import inside a function is unavoidable, comment why on the import itself.
- **One name per concept.** Reuse the existing parameter and field names (`period`, `customer_id`, `account_id`, `platform`, …).
- **Broad excepts need a reason.** `except Exception` carries a `noqa: BLE001` with the reason, or narrows the type.
- **Update the docs in the same PR** — `docs/architecture.md`, skill files, `CHANGELOG.md` — whenever the change touches what they describe. `tests/test_doc_*.py` compare the docs' reference tables with the code: tool names and their required parameters, CLI commands, STATE.json field names, workflow skills, and throttle defaults (rate, burst, hourly cap). A change to any of these fails the suite until the matching doc edit is in the same change.
- **Say why, not how the change came about.** Comments, docstrings, docs and `CHANGELOG.md` entries explain the reason for the code's shape. They do not record who asked for, decided, approved or rejected a change, review findings or their labels, workflow roles or phases, or internal documents and plan labels. Cite a public issue or PR number instead. `python scripts/check_comment_provenance.py` enforces this in CI.

Reviewers check the diff for a new helper, a new failure shape, a new lazy import or a new name, and ask for a justification before approving.

### No Hardcoded Secrets

Never commit credentials, API keys, or tokens. Use environment variables or `~/.mureo/credentials.json`.

### Repository Language

The repository is English: code comments, docstrings, docs, skills, tests, commit messages, issues and PRs. Japanese belongs in two places only — the `*.ja.md` translations (`README.ja.md`, `docs/*.ja.md`) and string literals that are Japanese data, such as ad-text samples, the Japanese column headers a report parser matches on, a validator's character classes, or the `ja` entries of a per-locale label table. When a markdown line outside a code fence has to carry Japanese on purpose (a language-switch link, a literal UI string, an example of operator input), end that line with `<!-- ja-literal -->` and give the English meaning beside it. Test identifiers are English too: a `test_` function or `Test` class name with a non-ASCII character fails the checker (#818); other identifiers are not checked. The one exemption is the `description:` key in a `SKILL.md` frontmatter: it carries the Japanese trigger phrases a skill fires on when an operator asks in Japanese, and `tests/test_skill_ja_triggers.py` requires them (#396). `python scripts/check_english_only.py` enforces this in CI (Python comments, docstrings, attribute docstrings and test names, markdown prose outside CommonMark code fences, CSS/HTML comments under `mureo/`, and JavaScript comments under `mureo/` and `tests/js/` — `/* */` blocks and `//` comments that start a line; a `//` comment after code on the same line is not checked, so keep those English yourself); `--list` prints the files it scans. A fence indented four or more spaces (for example inside a nested list item) is not recognised as a fence; mark such a line `<!-- ja-literal -->` or outdent the fence. A file it cannot check is reported on stderr: a tracked path missing from the working tree is skipped, and a file that cannot be read, a file that is not UTF-8 or a Python file that does not parse fails the check.

## Pull Request Guidelines

### Before Submitting

1. **Tests pass**: `pytest tests/ -v`
2. **Coverage >= 80%**: `pytest --cov=mureo --cov-report=term-missing`
3. **Types pass**: `mypy mureo/ --ignore-missing-imports`
4. **Lint passes**: `ruff check .`
5. **Formatted**: `black --check .`
6. **Browser assets pass** (only if you touched `mureo/_data/web/`):
   `node --test tests/js/*.test.js`
7. **English-only and comment provenance checks pass**:
   `python scripts/check_english_only.py && python scripts/check_comment_provenance.py`

### PR Structure

- **Title**: concise summary under 70 characters
- **Description**: explain *what* and *why*, not just *how*
- **Test plan**: describe how the change was tested

### Commit Messages

Follow [Conventional Commits](https://www.conventionalcommits.org/):

```
feat: add device performance analysis tool
fix: handle empty campaign list in state parser
refactor: extract keyword validation to shared helper
test: add coverage for Meta Ads rate limit retry
docs: update MCP server setup instructions
```

### Adding a New Tool

When adding a new MCP tool:

1. **Client method**: Add the async method to the appropriate Mixin in `mureo/google_ads/` or `mureo/meta_ads/`.
2. **Tool definition**: Add a `Tool` object to the matching `mureo/mcp/_tools_google_ads_*.py` or `_tools_meta_ads_*.py` sub-module.
3. **Handler**: Add a handler function and register it in the `_HANDLERS` dict.
4. **Tests**: Add unit tests for both the client method and the handler.
5. **Documentation**: Update `docs/mcp-server.md` with the new tool.

### Adding a New CLI Command

1. Add a Typer sub-app in `mureo/cli/<name>_cmd.py` and register it with `app.add_typer` in `mureo/cli/main.py`.
2. Ad-platform operations belong in MCP tools, not the CLI.
3. Add tests.
4. Update `docs/cli.md`.

## Project Structure

```
mureo/
├── mureo/               # Source package
│   ├── __init__.py
│   ├── auth.py
│   ├── google_ads/
│   ├── meta_ads/
│   ├── analysis/
│   ├── context/
│   ├── cli/
│   └── mcp/
├── tests/               # Test suite (pytest)
│   └── js/              # Browser-asset tests (node --test, no deps)
├── docs/                # Documentation
├── pyproject.toml       # Project configuration
└── README.md
```

## Questions?

Open an issue on GitHub for questions, bug reports, or feature requests.
