"""Static-content guards for the Codex trust note on the credential-guard row.

Codex runs a hook only after the user has trusted it in Codex (``/hooks``),
so the configure UI says so on the credential-guard row when the host is
Codex. ``tests/js/dashboard_setup_codex_trust.test.js`` drives the dashboard
rendering with a ``MUREO.t`` that answers with the key; the wording lives
here, in both locales, and so does the wizard's use of the key.
"""

from __future__ import annotations

import json
from importlib import resources
from pathlib import Path
from typing import Any

import pytest

_WEB = Path(__file__).resolve().parent.parent / "mureo" / "_data" / "web"
_KEY = "wizard.basic.auth_hook_codex_trust"


def _load_i18n() -> dict[str, Any]:
    ref = resources.files("mureo") / "_data" / "web" / "i18n.json"
    with resources.as_file(ref) as path:
        return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.unit
class TestCodexHookTrustNote:
    @pytest.mark.parametrize("locale", ["en", "ja"])
    def test_key_present_and_translated(self, locale: str) -> None:
        block = _load_i18n()[locale]
        assert _KEY in block, f"{_KEY} missing from i18n.json '{locale}'"
        value = block[_KEY]
        assert isinstance(value, str)
        assert value.strip() != ""
        assert "/hooks" in value

    def test_japanese_is_not_the_english_string(self) -> None:
        data = _load_i18n()
        assert data["ja"][_KEY] != data["en"][_KEY]

    @pytest.mark.parametrize(
        ("asset", "host_check"),
        [
            ("wizard.js", 'STATE.host === "codex"'),
            ("dashboard_setup.js", '=== "codex"'),
        ],
    )
    def test_both_setup_views_annotate_the_row_on_codex(
        self, asset: str, host_check: str
    ) -> None:
        source = (_WEB / asset).read_text(encoding="utf-8")
        assert host_check in source
        assert f'MUREO.t("{_KEY}")' in source
