"""The id-binding tables cover every id-like argument of every Meta tool."""

from __future__ import annotations

import ast
import inspect

import pytest

from mureo.mcp.tools_meta_ads import TOOLS
from mureo.meta_ads import id_binding
from mureo.meta_ads.id_binding import (
    FORMAT_CHECKED_ID_ARGUMENTS,
    ID_ARGUMENTS,
    UNCHECKED_ID_ARGUMENTS,
)


def _is_id_like(name: str) -> bool:
    return name == "id" or name.endswith("_id") or name.endswith("_ids")


@pytest.mark.unit
def test_every_meta_id_argument_is_classified() -> None:
    unclassified = sorted(
        f"{tool.name}.{prop}"
        for tool in TOOLS
        for prop in (tool.inputSchema.get("properties") or {})
        if _is_id_like(prop)
        and prop not in ID_ARGUMENTS
        and prop not in UNCHECKED_ID_ARGUMENTS
    )
    assert unclassified == []


@pytest.mark.unit
def test_classifications_do_not_overlap() -> None:
    assert not set(ID_ARGUMENTS) & set(UNCHECKED_ID_ARGUMENTS)
    assert all(reason.strip() for reason in UNCHECKED_ID_ARGUMENTS.values())


@pytest.mark.unit
def test_format_checked_arguments_are_unchecked_ones() -> None:
    assert set(FORMAT_CHECKED_ID_ARGUMENTS) <= set(UNCHECKED_ID_ARGUMENTS)


@pytest.mark.unit
@pytest.mark.parametrize("name", ["page_id", "form_id", "video_id"])
def test_pages_forms_and_videos_are_confirmed(name: str) -> None:
    assert name in ID_ARGUMENTS
    assert name not in UNCHECKED_ID_ARGUMENTS
    assert name not in FORMAT_CHECKED_ID_ARGUMENTS


@pytest.mark.unit
def test_values_passed_to_the_platform_stay_format_checked() -> None:
    assert {
        "cover_video_id",
        "media_id",
        "post_id",
        "product_ids",
        "excluded_publisher_list_ids",
    } == FORMAT_CHECKED_ID_ARGUMENTS


@pytest.mark.unit
def test_confirmed_id_arguments_are_single_strings() -> None:
    """A confirmed id takes one value, so its schema must declare one string."""
    declared = {
        f"{tool.name}.{prop}": schema.get("type")
        for tool in TOOLS
        for prop, schema in (tool.inputSchema.get("properties") or {}).items()
        if prop in ID_ARGUMENTS
    }
    assert declared
    assert {key: t for key, t in declared.items() if t != "string"} == {}


@pytest.mark.unit
def test_module_does_not_import_mcp() -> None:
    tree = ast.parse(inspect.getsource(id_binding))
    names = [
        node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
    ] + [
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    ]
    assert not [n for n in names if n.startswith("mureo.mcp")]
