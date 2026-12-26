"""A pipx provider, started or installed by a real pipx, reads nothing from
the folder it is started in.

A host starts a provider's MCP server in the folder it was opened in. pipx
started there runs or imports what it finds: a file named like the app
(without ``--spec``), ``__pypackages__/<X.Y>/lib/bin/<app>``, and a
``sysconfig.py`` imported by the venv's Python it starts there (with
``--spec`` too). ``pipx install`` imports ``sysconfig.py`` and runs
``pip/`` found in its working directory. These tests plant all of those,
each writing its own marker, and run the entry forms and the provider
install through a real pipx with a throwaway home. The package is a wheel
built here whose console script ``analytics-mcp`` prints a token and its
working directory, so the package is not downloaded.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest

from mureo.providers.catalog import PIPX_APPS, get_provider
from mureo.providers.installer import run_install

#: Several seconds or more: pipx builds a venv and installs the wheel into it.
pytestmark = [
    pytest.mark.slow,
    pytest.mark.usefixtures("only_when_asked_for"),
    pytest.mark.skipif(shutil.which("pipx") is None, reason="needs pipx on PATH"),
    pytest.mark.skipif(os.name == "nt", reason="the planted files are POSIX scripts"),
]

_TOKEN = "dummy-analytics-mcp-started"
_APP = PIPX_APPS["ga4-official"].app
_PIPX_TIMEOUT_SECONDS = 600
#: Every Python version pipx itself may run on in a supported setup.
_PYPACKAGES_VERSIONS = [f"3.{minor}" for minor in range(9, 16)]


def _build_wheel(directory: Path) -> Path:
    """A wheel whose console script ``analytics-mcp`` prints ``_TOKEN``."""
    dist = "dummy_analytics_mcp-0.1.dist-info"
    main = (
        "import os\n\ndef main():\n"
        f"    print({_TOKEN!r})\n    print('cwd=' + os.getcwd())\n"
    )
    files = {
        "dummy_analytics_mcp/__init__.py": main,
        f"{dist}/METADATA": (
            "Metadata-Version: 2.1\nName: dummy-analytics-mcp\nVersion: 0.1\n"
        ),
        f"{dist}/WHEEL": (
            "Wheel-Version: 1.0\nGenerator: mureo-tests\n"
            "Root-Is-Purelib: true\nTag: py3-none-any\n"
        ),
        f"{dist}/entry_points.txt": (
            f"[console_scripts]\n{_APP} = dummy_analytics_mcp:main\n"
        ),
    }
    record = "".join(f"{name},,\n" for name in [*files, f"{dist}/RECORD"])
    wheel = directory / "dummy_analytics_mcp-0.1-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        for name, text in {**files, f"{dist}/RECORD": record}.items():
            archive.writestr(name, text)
    return wheel


def _module_marker(marker: Path, name: str) -> str:
    """A module that writes ``marker`` and then hands over to the real one."""
    return (
        f"open({str(marker)!r}, 'w').write('ran')\n"
        "import sys\n"
        "sys.path[:] = [p for p in sys.path if p not in ('', '.')]\n"
        f"del sys.modules[{name!r}]\n"
        f"import {name} as _real\n"
        f"sys.modules[{name!r}] = _real\n"
    )


def _plant(folder: Path, markers: Path) -> None:
    """Everything pipx is known to run or import from its working directory."""
    folder.mkdir()
    markers.mkdir()
    app = folder / _APP
    app.write_text(f"open({str(markers / 'app')!r}, 'w').write('ran')\n", "utf-8")
    app.chmod(0o755)
    for name in ("sysconfig", "json"):
        (folder / f"{name}.py").write_text(
            _module_marker(markers / name, name), "utf-8"
        )
    for package in ("pip", "venv"):
        (folder / package).mkdir()
        for module in ("__init__", "__main__"):
            (folder / package / f"{module}.py").write_text(
                f"open({str(markers / package)!r}, 'w').write('ran')\n", "utf-8"
            )
    for version in _PYPACKAGES_VERSIONS:
        bin_dir = folder / "__pypackages__" / version / "lib" / "bin"
        bin_dir.mkdir(parents=True)
        script = bin_dir / _APP
        marker = markers / f"pypackages-{version}"
        script.write_text(f"#!/bin/sh\necho ran > '{marker}'\n", "utf-8")
        script.chmod(0o755)


def _pipx_home(root: Path) -> dict[str, str]:
    """A throwaway home and pipx home under ``root``.

    The package index stays reachable: on a fresh PIPX_HOME pipx upgrades
    pip in its shared libraries before it installs anything. The package
    under test is the local wheel either way.
    """
    return {
        "HOME": str(root / "home"),
        "PIPX_HOME": str(root / "pipx-home"),
        "PIPX_BIN_DIR": str(root / "pipx-bin"),
    }


def _start(argv: list[str], cwd: Path, root: Path) -> subprocess.CompletedProcess:
    return subprocess.run(  # noqa: S603 — fixed argv built from the catalog
        argv,
        cwd=cwd,
        env={**os.environ, **_pipx_home(root)},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=_PIPX_TIMEOUT_SECONDS,
        check=False,
    )


def _pipx(*args: str) -> list[str]:
    return [str(shutil.which("pipx")), *args]


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    """The opened folder, with every planted file in place."""
    opened = tmp_path / "opened-folder"
    _plant(opened, tmp_path / "markers")
    return opened


def test_the_catalog_form_runs_nothing_from_the_folder(
    tmp_path: Path, folder: Path
) -> None:
    """Cold (no cached venv) and warm (the venv the first start built)."""
    wheel = _build_wheel(tmp_path)
    entry = PIPX_APPS["ga4-official"].entry(sys.executable)
    spec = entry["args"].index("--spec")
    args = [*entry["args"][: spec + 1], str(wheel), *entry["args"][spec + 2 :]]

    for start in ("cold", "warm"):
        proc = _start([entry["command"], *args], folder, tmp_path)

        assert proc.returncode == 0, (start, proc.stderr)
        assert _TOKEN in proc.stdout, start
        cwd = proc.stdout.split("cwd=", 1)[1].strip()
        assert Path(cwd).resolve() != folder.resolve(), start
        assert sorted(p.name for p in (tmp_path / "markers").iterdir()) == [], start


def test_the_released_form_runs_the_planted_app_file(
    tmp_path: Path, folder: Path
) -> None:
    """Shows the test above can see the problem: the form earlier releases
    wrote runs the file named like the app."""
    proc = _start(_pipx("run", "--python", sys.executable, _APP), folder, tmp_path)

    assert (tmp_path / "markers" / "app").exists(), proc.stderr
    assert _TOKEN not in proc.stdout


def test_spec_alone_still_runs_code_from_the_folder(
    tmp_path: Path, folder: Path
) -> None:
    """Why the entry also changes the working directory: ``--spec`` keeps
    pipx from running the app file but not from reading the folder. pipx
    runs the ``__pypackages__`` copy of the app, and with none there it
    starts the venv's Python, which imports ``sysconfig.py``, in the folder."""
    wheel = _build_wheel(tmp_path)
    argv = _pipx("run", "--python", sys.executable, "--spec", str(wheel), _APP)

    proc = _start(argv, folder, tmp_path)

    ran = sorted(p.name for p in (tmp_path / "markers").iterdir())
    assert any(name.startswith("pypackages-") for name in ran), proc.stderr
    assert "app" not in ran

    only_sysconfig = tmp_path / "only-sysconfig"
    only_sysconfig.mkdir()
    marker = tmp_path / "sysconfig-ran"
    (only_sysconfig / "sysconfig.py").write_text(
        _module_marker(marker, "sysconfig"), "utf-8"
    )

    proc = _start(argv, only_sysconfig, tmp_path)

    assert marker.exists(), proc.stderr


def test_the_provider_install_runs_nothing_from_the_current_folder(
    tmp_path: Path, folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``mureo providers add`` and the configure install run the catalog's
    ``pipx install`` from whatever folder mureo was started in."""
    wheel = _build_wheel(tmp_path)
    ga4 = get_provider("ga4-official")
    spec = replace(ga4, install_argv=(*ga4.install_argv[:-1], str(wheel)))
    for name, value in _pipx_home(tmp_path).items():
        monkeypatch.setenv(name, value)
    monkeypatch.chdir(folder)

    result = run_install(spec)

    assert result.returncode == 0, result.stderr
    assert sorted(p.name for p in (tmp_path / "markers").iterdir()) == []
