"""Entry point to start the MCP server via python -m mureo.mcp.

The ``if __name__ == "__main__"`` guard is load-bearing, not decoration:
without it ``import mureo.mcp.__main__`` *starts the stdio server*, which
reads stdin to EOF and closes ``sys.stdout``. ``python -m mureo.mcp`` runs
this file as ``__main__``, so the documented launch path is unaffected.
Mirrors :mod:`mureo.__main__`.

:func:`run` is the same start as a call, for the Python 3.10 registration
(``-c``, see :mod:`mureo.launch_args`), which imports this module first.
"""

import asyncio

from mureo.mcp.server import main


def run() -> None:
    """Run the stdio MCP server until its input closes."""
    asyncio.run(main())


if __name__ == "__main__":
    run()
