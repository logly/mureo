"""A provider module may import ``mureo.mcp`` submodules at module level (#1064).

Provider discovery runs while ``mureo.mcp.server`` is being imported. When
importing the ``mureo.mcp`` package (or any submodule of it) also imported the
server, a provider whose module imported, say, ``mureo.mcp.tool_checks`` at
module level was loaded by discovery while it was still half-initialised, and
the registry dropped it for the whole process — unless the server happened to
be imported first. These tests install a throwaway provider distribution and
run every import order in a fresh interpreter, because inside the shared
pytest process another test has usually imported the server already, which
hides the difference.
"""

from __future__ import annotations

import json
import pathlib

import pytest

import mureo.mcp
from mureo.core.providers.registry import PROVIDERS_ENTRY_POINT_GROUP
from tests._measurement_child import install_fake_dist, run_in_fresh_interpreter

pytestmark = pytest.mark.unit

_PROBE_MODULE = "plug_importorder"
_PROBE_TOOL = "plug_importorder_ping"

#: The module-level ``mureo.mcp`` imports a provider author may write.
_PROBE_IMPORTS = {
    "tool_checks_name": "from mureo.mcp.tool_checks import writes_to_platform",
    "package_check": "from mureo.mcp import check_tool_call",
    "credential_source": "import mureo.mcp.credential_source",
    "package_submodule": "from mureo.mcp import tools_google_ads",
}

_PROBE_SOURCE = '''"""Throwaway provider importing a mureo.mcp module at module level."""

from typing import Any

{import_line}
from mureo.core.providers.capabilities import Capability


class Provider:
    name = "plug_importorder"
    display_name = "plug_importorder"
    capabilities = frozenset({{Capability.READ_CAMPAIGNS}})

    def mcp_tools(self):
        from mcp.types import Tool, ToolAnnotations

        return (
            Tool(
                name="plug_importorder_ping",
                description="ping",
                inputSchema={{"type": "object", "properties": {{}}}},
                annotations=ToolAnnotations(readOnlyHint=True),
            ),
        )

    async def handle_mcp_tool(self, name: str, arguments: dict[str, Any]) -> list[Any]:
        from mcp.types import TextContent

        return [TextContent(type="text", text="pong")]
'''

#: Child: import in the order named by ``argv[1]`` while recording every
#: warning, then report what the server and the checks say about the probe
#: tool and which recorded warnings name the probe. Recorded, not raised: an
#: unrelated broken provider in the environment must not fail this test.
_ORDER_CHILD = f"""
import json
import sys
import warnings

with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    order = sys.argv[1]
    if order == "provider_first":
        import {_PROBE_MODULE}
    elif order == "discover_first":
        from mureo.core.providers.registry import default_registry

        default_registry.discover()
    import mureo.mcp.server as server
from mureo.mcp._plugin_tables import _PLUGIN_DISPATCH
from mureo.mcp.tool_checks import writes_to_platform

tool = {_PROBE_TOOL!r}
listed = tool in {{t.name for t in server._ALL_TOOLS}}
print(json.dumps({{
    "plugin_names": tool in server._PLUGIN_NAMES,
    "dispatchable": tool in _PLUGIN_DISPATCH,
    "listed": listed,
    "writes_to_platform": writes_to_platform(tool) if listed else None,
    "probe_warnings": [
        str(w.message) for w in caught if {_PROBE_MODULE!r} in str(w.message)
    ],
}}))
"""

_ORDERS = ("server_first", "provider_first", "discover_first")


@pytest.fixture(scope="module", params=sorted(_PROBE_IMPORTS))
def probe_path(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> str:
    """A provider distribution whose module makes one ``mureo.mcp`` import."""
    source = _PROBE_SOURCE.format(import_line=_PROBE_IMPORTS[request.param])
    return install_fake_dist(
        tmp_path_factory.mktemp(f"probe_{request.param}"),
        module=_PROBE_MODULE,
        source=source,
        group=PROVIDERS_ENTRY_POINT_GROUP,
        target=f"{_PROBE_MODULE}:Provider",
    )


@pytest.mark.parametrize("order", _ORDERS)
def test_provider_importing_mcp_is_served_in_every_order(
    probe_path: str, order: str
) -> None:
    proc = run_in_fresh_interpreter(_ORDER_CHILD, order, extra_path=(probe_path,))
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout) == {
        "plugin_names": True,
        "dispatchable": True,
        "listed": True,
        "writes_to_platform": False,
        "probe_warnings": [],
    }


#: Child: import ``argv[1]`` and nothing else, then say whether it loaded the
#: server.
_LOADS_SERVER_CHILD = """
import importlib
import sys

importlib.import_module(sys.argv[1])
print("mureo.mcp.server" in sys.modules)
"""


@pytest.mark.parametrize(
    "module", ["mureo.mcp", "mureo.mcp.tool_checks", "mureo.mcp.credential_source"]
)
def test_package_and_submodule_do_not_load_the_server(module: str) -> None:
    proc = run_in_fresh_interpreter(_LOADS_SERVER_CHILD, module)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "False"


#: Child: each check before and after the server is imported.
_CHECKS_CHILD = """
import json

from mureo.mcp import check_tool_call, in_ops_history_scope, writes_to_platform

tool = "google_ads_campaigns_list"
calls = {
    "writes_to_platform": lambda: writes_to_platform(tool),
    "in_ops_history_scope": lambda: in_ops_history_scope(tool),
    "check_tool_call": lambda: check_tool_call(tool, {}),
}
before = {}
for label, call in calls.items():
    try:
        call()
    except RuntimeError as exc:
        before[label] = str(exc)
    else:
        before[label] = None

import mureo.mcp.server  # noqa: E402,F401

after = {label: call() for label, call in calls.items()}
print(json.dumps({"before": before, "after": after}))
"""


def test_checks_raise_until_the_server_is_loaded() -> None:
    proc = run_in_fresh_interpreter(_CHECKS_CHILD)
    assert proc.returncode == 0, proc.stderr
    report = json.loads(proc.stdout)
    for label, message in report["before"].items():
        assert message is not None, label
        assert message.startswith("mureo.mcp.server has not been loaded"), message
        assert "import mureo.mcp.server" in message, message
    assert report["after"] == {
        "writes_to_platform": False,
        "in_ops_history_scope": False,
        "check_tool_call": None,
    }


_HANDLERS_CHILD = """
import sys

from mureo.mcp import handle_call_tool, handle_list_tools, main
import mureo.mcp.server as server

assert handle_call_tool is server.handle_call_tool
assert handle_list_tools is server.handle_list_tools
assert main is server.main
print("ok")
"""


def test_handler_names_load_the_server() -> None:
    proc = run_in_fresh_interpreter(_HANDLERS_CHILD)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "ok"


def test_package_surface_is_unchanged() -> None:
    assert mureo.mcp.__all__ == [
        "check_tool_call",
        "handle_call_tool",
        "handle_list_tools",
        "in_ops_history_scope",
        "main",
        "writes_to_platform",
    ]
    assert set(mureo.mcp.__all__) <= set(dir(mureo.mcp))
    assert "server" in dir(mureo.mcp)
    with pytest.raises(AttributeError):
        _ = mureo.mcp.check_tool_cal


# ---------------------------------------------------------------------------
# Entry paths outside the server that import a ``mureo.mcp`` submodule. None
# of them reads a table the server fills, so none needs the server loaded.
# ---------------------------------------------------------------------------

#: Child: ``mureo journal`` (plain read and ``--verify``) against ``argv[1]``.
_JOURNAL_CHILD = """
import json
import sys

from typer.testing import CliRunner

from mureo.cli.main import app

path = sys.argv[1]
runner = CliRunner()
shown = runner.invoke(app, ["journal", "--path", path, "--json"])
verified = runner.invoke(app, ["journal", "--path", path, "--verify", "--json"])
print(json.dumps({
    "shown": shown.exit_code,
    "verified": verified.exit_code,
    "tools": [json.loads(line)["tool"] for line in shown.output.splitlines()],
    "server": "mureo.mcp.server" in sys.modules,
}))
"""

#: Child: append one chained journal record, as the journal hook does.
_JOURNAL_WRITER_CHILD = """
import sys
from pathlib import Path

from mureo.mcp.journal_chain import chain_append

chain_append(
    Path(sys.argv[1]),
    {"ts": "2026-12-08T00:00:00+00:00", "tool": "google_ads_campaigns_list"},
)
"""


def test_journal_command_reads_without_the_server(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "JOURNAL.jsonl"
    writer = run_in_fresh_interpreter(_JOURNAL_WRITER_CHILD, str(path))
    assert writer.returncode == 0, writer.stderr
    proc = run_in_fresh_interpreter(_JOURNAL_CHILD, str(path))
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout) == {
        "shown": 0,
        "verified": 0,
        "tools": ["google_ads_campaigns_list"],
        "server": False,
    }


#: Child: the configure server's Amazon manifest failure path, which reads the
#: plugin-audit cap.
_WEB_MANIFEST_CHILD = """
import json
import sys
from pathlib import Path
from unittest import mock

import mureo.web.handlers as handlers


async def _refused(*args, **kwargs):
    raise RuntimeError("upstream refused")


with mock.patch.object(handlers.amazon_manifest, "generate_manifest", _refused):
    written, detail = handlers._generate_amazon_manifest(
        object(), Path(sys.argv[1]) / "credentials.json"
    )
print(json.dumps({
    "written": written,
    "detail": detail,
    "server": "mureo.mcp.server" in sys.modules,
}))
"""


def test_web_manifest_failure_path_runs_without_the_server(
    tmp_path: pathlib.Path,
) -> None:
    proc = run_in_fresh_interpreter(_WEB_MANIFEST_CHILD, str(tmp_path))
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout) == {
        "written": None,
        "detail": "RuntimeError",
        "server": False,
    }
