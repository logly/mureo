"""Session-wide fixtures for the whole test suite."""

from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from tests._measurement_child import StandaloneSweep

if TYPE_CHECKING:
    from collections.abc import Iterator

    from mureo.web.server import ConfigureWizard


@pytest.fixture(autouse=True)
def _restore_mureo_package_logger():
    """Undo any ``mureo`` package-logger configuration a test performed (#581).

    ``mureo configure`` installs a rotating file handler plus a stderr
    handler on the ``mureo`` logger and raises that logger's level. Any
    test that reaches the configure entry point would otherwise leak both
    into every later test: the file handler keeps writing to a deleted
    ``tmp_path`` and the level silently filters records other tests assert
    on. Autouse in the root ``conftest.py`` so no test has to remember.
    """
    package_logger = logging.getLogger("mureo")
    handlers = list(package_logger.handlers)
    level = package_logger.level
    yield
    for handler in list(package_logger.handlers):
        if handler not in handlers:
            package_logger.removeHandler(handler)
            handler.close()
    package_logger.setLevel(level)


@pytest.fixture(autouse=True)
def _reset_duplicate_account_warn_latch():
    """Clear the process-wide duplicate-account warn-once latch (#534).

    ``mureo.context.platform_guards`` suppresses a repeat warning for a
    ``(state file, duplicate group)`` pair it has already reported. That is
    correct in production and a test-isolation hazard here: ANY test that
    writes a duplicated document — several do so incidentally, e.g. while
    proving that an already-duplicated document stays writable — arms the
    latch, and a later test asserting on the warning would then see nothing,
    with the outcome depending on collection order.

    Autouse and defined in the root ``conftest.py`` on purpose: a per-class
    fixture only protects the class that remembers to add one, which is
    exactly the failure mode this replaces.
    """
    from mureo.context import platform_guards

    platform_guards._DUPLICATE_ACCOUNT_WARNED.clear()
    yield
    platform_guards._DUPLICATE_ACCOUNT_WARNED.clear()


@pytest.fixture(autouse=True)
def _isolate_credential_writes(monkeypatch, tmp_path_factory):
    """Keep every test's credential writes inside a throwaway home (#739).

    The two ``path``-less credential writers — ``refresh_meta_token_if_needed``
    and ``save_amazon_access_token`` — resolve their destination through
    ``mureo.core.runtime_context.runtime_credentials_path``. That resolver has
    two ways of reaching a real file:

    - the fallback is ``mureo.core.secret_store.default_credentials_path()``
      (``~/.mureo/credentials.json``), i.e. the contributor's OWN
      credentials; and
    - when ANY ``mureo.runtime_context_factory`` entry point is installed in
      the interpreter running the suite, the fallback is ignored entirely and
      the write lands wherever that plugin's ``SecretStore`` points — which on
      an operator machine is the shared credentials file. ``pip install -e .``
      of a host distribution alongside mureo is enough to arm this.

    Tests that never meant to write anything real were doing exactly that: a
    mocked Graph 200 makes the refresh succeed, and the save that follows is
    not mocked. Because ``get_runtime_context`` caches the resolved context
    process-wide, a later ``HOME`` patch could not undo it either.

    So: point ``HOME`` (POSIX ``Path.home()``) and ``USERPROFILE`` (Windows
    ``Path.home()``; CI runs test-windows) at a fresh temp dir, make the
    factory group look empty, and drop the cached context on both sides of the
    test. Autouse in the root ``conftest.py`` for the same reason as the
    fixtures above: a per-module opt-in only protects the modules that
    remember, which is the failure mode this replaces.

    Tests that deliberately install a fake factory keep working — they patch
    the same ``entry_points`` attribute later in the stack, so their stub wins
    for the duration of the test and unwinds before this fixture restores the
    original.
    """
    from mureo.core import runtime_context
    from mureo.core.runtime_context import (
        RUNTIME_CONTEXT_FACTORY_ENTRY_POINT_GROUP,
    )

    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    # ``MUREO_BYOD_DIR`` outranks HOME in ``byod_data_dir``: a developer's own
    # value would route BYOD checks to a real manifest.
    monkeypatch.delenv("MUREO_BYOD_DIR", raising=False)

    real_entry_points = runtime_context.entry_points

    def _entry_points_without_factories(*args, **kwargs):
        """Hide installed factories; every other group is passed through."""
        if kwargs.get("group") == RUNTIME_CONTEXT_FACTORY_ENTRY_POINT_GROUP:
            return []
        return real_entry_points(*args, **kwargs)

    monkeypatch.setattr(
        runtime_context, "entry_points", _entry_points_without_factories
    )

    runtime_context.reset_runtime_context()
    yield
    runtime_context.reset_runtime_context()


@pytest.fixture(autouse=True)
def _no_bundled_codex_binary(monkeypatch):
    """Hide the Codex executable a desktop app bundles from every test.

    ``mureo.providers.config_writer._codex_bin`` falls back to the copy of
    ``codex`` inside the macOS desktop app when none is on PATH. A developer
    machine with that app installed would otherwise hand a test whose fake
    PATH is empty a real executable — and a test that expects "no CLI"
    would run the real one against the real ``~/.codex``. Autouse in the
    root ``conftest.py`` for the same reason as the fixtures above; a test
    of the lookup itself patches the candidates with paths under
    ``tmp_path``.
    """
    from mureo.providers import config_writer

    monkeypatch.setattr(config_writer, "_codex_app_binaries", lambda: ())


@pytest.fixture
def fake_home(tmp_path: Path) -> Path:
    """A home directory with a populated ``~/.mureo``, for the credential guard.

    Shared by the credential-guard test modules; a module that needs a
    different home defines its own ``fake_home``, which takes precedence.
    """
    from tests.credential_guard_support import make_fake_home

    return make_fake_home(tmp_path)


@pytest.fixture
def wizard(tmp_path: Path) -> Iterator[ConfigureWizard]:
    """A ``ConfigureWizard`` served on 127.0.0.1:0 from ``tmp_path / "home"``.

    Shared by the configure web server tests (#864); talk to it through
    ``tests.web_support``. To patch something before the wizard boots, put
    the patch in its own fixture and request that fixture *before*
    ``wizard`` — pytest sets fixtures up in argument order::

        @pytest.fixture
        def wizard(_two_plugins: None, wizard: ConfigureWizard) -> ConfigureWizard:
            return wizard

    overrides ``wizard`` for a whole module; a module with several variants
    names each one instead (``def wizard_no_extensions(_no_entries, wizard)``).
    ``ConfigureWizard`` is imported here rather than at module level so that
    loading this conftest does not load the web server for every test.
    """
    from mureo.web.server import ConfigureWizard

    home = tmp_path / "home"
    (home / ".claude" / "commands").mkdir(parents=True)
    (home / ".mureo").mkdir()
    wiz = ConfigureWizard(home=home)
    thread = threading.Thread(target=wiz.serve, daemon=True)
    thread.start()
    wiz.wait_until_ready(timeout=5.0)
    try:
        yield wiz
    finally:
        wiz.shutdown()
        thread.join(timeout=2.0)


@pytest.fixture
def builtin_platform_tool_names() -> None:
    """Publish the built-in platform tool names, as ``mureo.mcp.server`` does.

    ``mureo.policy.learning_reset`` never imports ``mureo.mcp`` (#863): the
    server publishes the names at load, and an unpublished read raises. A test
    that drives the learning-reset classification without the server asks for
    this fixture, which publishes from the same three ``TOOLS`` lists — never
    a copy of them. Imported here rather than at module level so that loading
    this conftest does not load the MCP server for every test.
    """
    from mureo.mcp.tools_google_ads import TOOLS as GOOGLE_ADS_TOOLS
    from mureo.mcp.tools_meta_ads import TOOLS as META_ADS_TOOLS
    from mureo.mcp.tools_search_console import TOOLS as SEARCH_CONSOLE_TOOLS
    from mureo.policy.learning_reset import set_builtin_platform_tool_names

    set_builtin_platform_tool_names(
        tool.name
        for family in (GOOGLE_ADS_TOOLS, META_ADS_TOOLS, SEARCH_CONSOLE_TOOLS)
        for tool in family
    )


#: Opt-in switch for the exhaustive lanes (``pytest.mark.slow``). An
#: environment variable rather than an inspection of ``-m``: the lanes used to
#: ask whether ``"slow" in markexpr``, which is true of ``-m "not slow"`` as
#: well, so the condition did not actually mean what it was read as. Marker and
#: switch are both required, so a plain ``pytest`` run skips these and a
#: deliberate run has to say so twice. Documented in CONTRIBUTING.md and run by
#: the ``test-slow`` CI job.
EXHAUSTIVE_TESTS_ENV = "MUREO_RUN_EXHAUSTIVE_TESTS"

#: The one value that turns the exhaustive lanes on.
EXHAUSTIVE_TESTS_ON = "1"


def pytest_configure(config: pytest.Config) -> None:
    """Refuse a value of the switch that is neither unset nor ``"1"``.

    A misspelt value (``true``, ``yes``) would otherwise skip every exhaustive
    test and exit 0: the ``test-slow`` CI job green and empty, which is the
    failure the job exists to prevent.
    """
    raw = os.environ.get(EXHAUSTIVE_TESTS_ENV)
    if raw not in (None, EXHAUSTIVE_TESTS_ON):
        raise pytest.UsageError(
            f"{EXHAUSTIVE_TESTS_ENV}={raw!r}: only "
            f"{EXHAUSTIVE_TESTS_ON!r} enables the exhaustive lanes"
        )


@pytest.fixture
def only_when_asked_for():
    """Skip unless the exhaustive lanes were asked for by name.

    Expressed as a skip rather than a global ``addopts`` filter: a marker that
    silently disappears from the default run is how a suite ends up with checks
    nobody has executed in months, so the skip is visible in the run's summary.
    """
    if os.environ.get(EXHAUSTIVE_TESTS_ENV) != EXHAUSTIVE_TESTS_ON:
        pytest.skip(f"exhaustive; run with: {EXHAUSTIVE_TESTS_ENV}=1 pytest -m slow")


@pytest.fixture(scope="session")
def standalone_sweep() -> StandaloneSweep:
    """One sweeper for the session, so every standalone-import lane shares its
    children (``test_platform_submodule_imports.py``, ``test_import_graph.py``)."""
    return StandaloneSweep()
