"""Security floors in ``pyproject.toml`` dependencies (#910).

certifi 2026.10.19 and grpcio 1.84.1 are the first releases whose trust
stores no longer carry the compromised ``emSign ECC Root CA - G3``. pip
leaves an already-satisfied dependency alone on ``--upgrade``, so only an
explicit floor makes ``mureo upgrade`` pull the fixed releases onto an
existing install. Losing either floor silently reopens that gap.

The file also pins other dependency ranges whose bounds carry a reason the
version numbers alone do not show.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
from packaging.requirements import Requirement

from mureo.google_ads._api_version import GOOGLE_ADS_API_VERSION

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parent.parent


def _requirement(name: str) -> Requirement:
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    matches = [
        Requirement(spec)
        for spec in data["project"]["dependencies"]
        if Requirement(spec).name == name
    ]
    assert len(matches) == 1, f"expected exactly one {name} dependency"
    return matches[0]


def test_certifi_floor_excludes_the_compromised_bundle() -> None:
    req = _requirement("certifi")
    assert ">=2026.10.19" in str(req.specifier)
    assert req.specifier.contains("2026.10.19")
    assert not req.specifier.contains("2026.10.5")


def test_grpcio_floor_excludes_the_compromised_roots() -> None:
    req = _requirement("grpcio")
    assert ">=1.84.1" in str(req.specifier)
    assert req.specifier.contains("1.84.1")
    assert not req.specifier.contains("1.84.0")
    # google-ads requires grpcio<2.0.0; the floor must not widen past it.
    assert not req.specifier.contains("2.0.0")


def test_google_ads_range_covers_every_release_line_that_ships_the_api_version() -> (
    None
):
    """The range spans the release lines that ship ``GOOGLE_ADS_API_VERSION``.

    The package speaks a single Google Ads API version, and every google-ads
    release line from 32 through 35 ships it. The range has to reach past a
    single line because the library sets an upper bound on Python per
    release: the newest Python is only installable with the newest line.
    """
    req = _requirement("google-ads")
    assert req.specifier.contains("32.0.0")
    assert req.specifier.contains("35.2.0")
    # A later 35.x release resolves without a new release of this package.
    assert req.specifier.contains("35.99.0")
    # A new major line can drop the API version; moving to it is a
    # deliberate migration, not something a resolver does on its own.
    assert not req.specifier.contains("36.0.0")
    assert not req.specifier.contains("31.4.0")


def test_installed_google_ads_ships_the_api_version() -> None:
    """A resolved release without the API version fails here, not at a call.

    The client is built with ``version=GOOGLE_ADS_API_VERSION``; a release
    that no longer ships it would otherwise surface only at the first API
    request.
    """
    module = f"google.ads.googleads.{GOOGLE_ADS_API_VERSION}.services"
    assert importlib.util.find_spec(module) is not None, module


def test_windows_installs_the_time_zone_database() -> None:
    """``zoneinfo`` has no database to read on Windows without ``tzdata``.

    ``mureo.chatgpt_ads`` resolves reporting periods in the ad account's IANA
    zone and falls back to UTC when the zone is unknown, so losing this
    dependency would not raise there: it would shift every period by the
    account's UTC offset.
    """
    req = _requirement("tzdata")
    assert req.marker is not None
    assert req.marker.evaluate({"sys_platform": "win32"})
    assert not req.marker.evaluate({"sys_platform": "linux"})
    assert not req.marker.evaluate({"sys_platform": "darwin"})
