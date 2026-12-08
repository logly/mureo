"""mureo MCP — Model Context Protocol server for Google Ads / Meta Ads.

Re-exports and submodules are resolved lazily (PEP 562,
:mod:`mureo._lazy_package`), in the shape of :mod:`mureo.meta_ads`. Importing
the server runs third-party provider discovery, and a provider module may
import a ``mureo.mcp`` submodule at its own module level (#1064). When this
file imported the server eagerly, such a provider was loaded by discovery
while it was still half-initialised and dropped for the whole process, unless
the server happened to be imported first.

So importing this package, or any submodule of it, no longer imports the
server. Only :mod:`mureo.mcp.server` itself, ``python -m mureo.mcp`` and the
three server names below (``handle_call_tool``, ``handle_list_tools``,
``main``) do. The three checks from :mod:`mureo.mcp.tool_checks` import
without the server and raise ``RuntimeError`` until it has been loaded: they
answer from what the dispatcher uses. ``dir()`` lists the public names and
the submodules, as an eager package would.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

# Public name -> module that defines it.
_LAZY_EXPORTS: dict[str, str] = {
    "check_tool_call": "mureo.mcp.tool_checks",
    "handle_call_tool": "mureo.mcp.server",
    "handle_list_tools": "mureo.mcp.server",
    "in_ops_history_scope": "mureo.mcp.tool_checks",
    "main": "mureo.mcp.server",
    "writes_to_platform": "mureo.mcp.tool_checks",
}

__all__ = [
    "check_tool_call",
    "handle_call_tool",
    "handle_list_tools",
    "in_ops_history_scope",
    "main",
    "writes_to_platform",
]

if TYPE_CHECKING:
    from mureo.mcp.server import handle_call_tool as handle_call_tool
    from mureo.mcp.server import handle_list_tools as handle_list_tools
    from mureo.mcp.server import main as main
    from mureo.mcp.tool_checks import check_tool_call as check_tool_call
    from mureo.mcp.tool_checks import in_ops_history_scope as in_ops_history_scope
    from mureo.mcp.tool_checks import writes_to_platform as writes_to_platform
else:
    from mureo._lazy_package import lazy_dir, lazy_getattr

    def __getattr__(name: str) -> object:
        return lazy_getattr(__name__, _LAZY_EXPORTS, name)

    def __dir__() -> list[str]:
        return lazy_dir(__path__, __all__, globals())
