"""Native OS file/dir picker for the localhost configure-UI.

Browsers cannot hand a server-side absolute path to the backend, but the
configure UI is a single-user localhost tool (server == user machine), so
the server process can pop a native OS dialog and return the chosen
absolute path.

OS-aware strategy
-----------------
* **macOS** (``sys.platform == "darwin"``): a Tk dialog launched from the
  server's child process does not GUI-activate, so the dialog never comes
  to the foreground (the Browse button appears dead). Instead we shell out
  to ``osascript`` (a macOS built-in) and use AppleScript's native
  ``choose folder`` / ``choose file`` Finder dialogs, which correctly come
  to the front. User cancel -> osascript exits ``-128`` with
  ``User canceled`` on stderr -> mapped to ``status="cancelled"``.
* **Windows / other** (``sys.platform != "darwin"``): the original
  short-lived ``sys.executable -c <const tkinter script>`` subprocess
  path, which works on Windows.

Either path degrades gracefully: a missing/erroring native tool
(``osascript`` absent, tkinter unavailable, timeout, nonzero exit) yields
``ActionResult.failed("picker_failed", <reason>)`` (HTTP 500, #864) so the
server stays up and the UI falls back to manual path entry; the picker
NEVER raises.

Security
--------
The subprocess argv is always a FIXED list, ``shell=False``, with a
``timeout``.

* Non-darwin: ``[sys.executable, *safe_path_flags(), "-c", _SCRIPT, mode,
  title, *patterns]``.
  The client-supplied ``title``/``patterns`` reach the child ONLY as
  discrete trailing argv elements (read via ``sys.argv`` in the child)
  and are never shell-interpolated into ``_SCRIPT``.
* darwin: the AppleScript body is one of the module-level CONSTANTS with
  a baked-in prompt, selected by the server-side session locale (en/ja,
  #228). The client ``title`` is **ignored** and the file-type list is
  the hardcoded ``{"xlsx", "xlsm"}`` set — nothing client-supplied is
  ever concatenated/interpolated into the AppleScript, so a hostile
  title cannot execute AppleScript or shell.

The returned path is convenience only — callers still run it through the
existing ``_validate_target`` / ``_validate_xlsx_path`` validators
(defense in depth).
"""

from __future__ import annotations

import subprocess  # noqa: S404 - fixed argv, shell=False, see module docstring
import sys
from dataclasses import dataclass
from typing import Any, Final

from mureo.launch_args import safe_path_flags
from mureo.web.action_result import ActionResult, refuse_error_status

_TIMEOUT_SECONDS = 300

#: The ``error`` code of a picker that could not run or exited non-zero.
_PICKER_FAILED: Final = "picker_failed"

_TKINTER_UNAVAILABLE = "tkinter_unavailable"

# macOS AppleScript: user cancel maps to error number -128 ("User
# canceled."). We treat that as a cancel, not an error.
_OSASCRIPT = "osascript"
_MACOS_CANCEL_CODE = "-128"
_MACOS_CANCEL_TEXT = "User canceled"

# Baked-in prompts, one constant per supported configure-UI locale
# (#228): NO client value is ever interpolated (zero AppleScript / shell
# injection surface) — the catalog is keyed by the SERVER-side session
# locale, never by anything in the request body. Hardcoded xlsx/xlsm
# type list for file mode. ``en`` is the fallback for unknown locales.
_MACOS_DIR_SCRIPTS: dict[str, str] = {
    "en": 'POSIX path of (choose folder with prompt "Select a folder")',
    "ja": 'POSIX path of (choose folder with prompt "フォルダを選択してください")',
}
_MACOS_FILE_SCRIPTS: dict[str, str] = {
    "en": (
        'POSIX path of (choose file with prompt "Select a file" '
        'of type {"xlsx", "xlsm"})'
    ),
    "ja": (
        'POSIX path of (choose file with prompt "ファイルを選択してください" '
        'of type {"xlsx", "xlsm"})'
    ),
}

# Module-level CONSTANT (non-darwin path). Read mode/title/patterns from
# sys.argv only; nothing is ever interpolated into this string. The empty
# sys.path entries (the server's working directory under ``-c``) go before
# any import that is not built in: Python 3.10 has no ``-P`` (see
# mureo.launch_args).
_SCRIPT = r"""
import sys

sys.path[:] = [p for p in sys.path if p]

try:
    import tkinter as tk
    from tkinter import filedialog
except Exception:
    sys.stderr.write("tkinter_unavailable")
    raise SystemExit(3)

mode = sys.argv[1] if len(sys.argv) > 1 else "dir"
title = sys.argv[2] if len(sys.argv) > 2 else ""
patterns = sys.argv[3:]

root = tk.Tk()
root.withdraw()
root.attributes("-topmost", True)

if mode == "file":
    if patterns:
        filetypes = [("Excel", " ".join(patterns)), ("All files", "*.*")]
    else:
        filetypes = [("All files", "*.*")]
    chosen = filedialog.askopenfilename(title=title, filetypes=filetypes)
else:
    chosen = filedialog.askdirectory(title=title)

root.destroy()
sys.stdout.write(chosen or "")
raise SystemExit(0)
"""


@dataclass(frozen=True)
class PickResult:
    """Frozen JSON-projectable result of a picker that ran: ``ok`` / ``cancelled``."""

    status: str
    path: str | None
    detail: str | None = None

    def __post_init__(self) -> None:
        refuse_error_status(self, self.status)

    def as_dict(self) -> dict[str, Any]:
        body: dict[str, Any] = {"status": self.status}
        if self.path is not None:
            body["path"] = self.path
        if self.detail is not None:
            body["detail"] = self.detail
        return body


def _is_macos() -> bool:
    return sys.platform == "darwin"


def _invoke(argv: list[str]) -> subprocess.CompletedProcess[str] | ActionResult:
    """Run ``argv`` (fixed list, shell=False, timeout); on any spawn
    failure return the failed ``ActionResult`` instead."""
    try:
        return subprocess.run(  # noqa: S603 - fixed argv, shell=False
            argv,
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_SECONDS,
            shell=False,
        )
    except FileNotFoundError:
        return ActionResult.failed(_PICKER_FAILED, "interpreter_missing")
    except subprocess.TimeoutExpired:
        return ActionResult.failed(_PICKER_FAILED, "timeout")
    except Exception as exc:  # noqa: BLE001 — any picker fault is picker_failed
        return ActionResult.failed(_PICKER_FAILED, type(exc).__name__)


def _run(argv: list[str]) -> PickResult | ActionResult:
    """Non-darwin (tkinter) outcome mapping. Never raises."""
    outcome = _invoke(argv)
    if isinstance(outcome, ActionResult):
        return outcome
    completed = outcome

    if completed.returncode != 0:
        stderr = (completed.stderr or "").strip()
        detail = _TKINTER_UNAVAILABLE if _TKINTER_UNAVAILABLE in stderr else "failed"
        return ActionResult.failed(_PICKER_FAILED, detail)

    chosen = (completed.stdout or "").strip()
    if not chosen:
        return PickResult(status="cancelled", path=None, detail=None)
    return PickResult(status="ok", path=chosen, detail=None)


def _run_macos(applescript: str) -> PickResult | ActionResult:
    """darwin osascript outcome mapping. ``applescript`` is always a
    module CONSTANT (no client interpolation). Never raises."""
    outcome = _invoke([_OSASCRIPT, "-e", applescript])
    if isinstance(outcome, ActionResult):
        return outcome
    completed = outcome

    if completed.returncode != 0:
        stderr = (completed.stderr or "").strip()
        if _MACOS_CANCEL_CODE in stderr or _MACOS_CANCEL_TEXT in stderr:
            return PickResult(status="cancelled", path=None, detail=None)
        return ActionResult.failed(_PICKER_FAILED, "failed")

    chosen = (completed.stdout or "").strip()
    if not chosen:
        return PickResult(status="cancelled", path=None, detail=None)
    return PickResult(status="ok", path=chosen, detail=None)


def pick_directory(title: str, *, locale: str = "en") -> PickResult | ActionResult:
    """Open a native folder picker; return the chosen absolute path.

    ``locale`` selects the baked-in macOS prompt (#228) and must come
    from the server-side session, never the request body; unknown
    values fall back to ``en``. Non-darwin ignores it (the localized
    client ``title`` is shown instead).
    """
    if _is_macos():
        return _run_macos(_MACOS_DIR_SCRIPTS.get(locale, _MACOS_DIR_SCRIPTS["en"]))
    return _run([sys.executable, *safe_path_flags(), "-c", _SCRIPT, "dir", title])


def pick_file(
    title: str, patterns: tuple[str, ...], *, locale: str = "en"
) -> PickResult | ActionResult:
    """Open a native file picker filtered by ``patterns`` (e.g. xlsx).

    ``locale`` behaves exactly as in :func:`pick_directory`.
    """
    if _is_macos():
        return _run_macos(_MACOS_FILE_SCRIPTS.get(locale, _MACOS_FILE_SCRIPTS["en"]))
    return _run(
        [sys.executable, *safe_path_flags(), "-c", _SCRIPT, "file", title, *patterns]
    )
