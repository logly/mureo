"""Run mureo service install/uninstall as a standard (non-admin) user."""

import json
import subprocess
import sys

from mureo.web.service import windows


def run(argv):
    p = subprocess.run(argv, capture_output=True, text=True, errors="replace")
    return {"rc": p.returncode, "out": (p.stdout + p.stderr).strip()}


def main(out_path):
    r = {}
    r["user_id"] = windows.current_user_id()
    groups = run(["whoami", "/groups"])["out"]
    r["in_administrators"] = "S-1-5-32-544" in groups
    old = run(
        [
            "schtasks",
            "/Create",
            "/TN",
            "MureoOldStyle",
            "/TR",
            "cmd /c exit",
            "/SC",
            "ONLOGON",
            "/F",
        ]
    )
    r["old_style_create"] = old
    if old["rc"] == 0:
        run(["schtasks", "/Delete", "/TN", "MureoOldStyle", "/F"])
    inst = windows.install(port=7613)
    r["install"] = {"ok": inst.ok, "message": inst.message}
    r["query"] = run(["schtasks", "/Query", "/TN", windows.TASK_NAME, "/XML"])
    un = windows.uninstall()
    r["uninstall"] = {"ok": un.ok, "message": un.message}
    r["query_after"] = run(["schtasks", "/Query", "/TN", windows.TASK_NAME])
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(r, f, indent=2)


if __name__ == "__main__":
    main(sys.argv[1])
