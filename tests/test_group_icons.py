import json
from pathlib import Path

import pytest
from bs4 import BeautifulSoup

from kingdee_slide.errors import ContractError
from kingdee_slide.ir import Component, KingdeeDeck, Slide
from kingdee_slide.renderer.html import render_deck
from kingdee_slide.scenarios.standard import STANDARD_SCENARIO
from kingdee_slide.validation.ir import validate_deck_or_raise


ROOT = Path(__file__).resolve().parents[1]
ICON_ROOT = ROOT / "assets/brand/group-standard-2024"


def _catalog():
    try:
        from kingdee_slide.brand.icons import load_icon_catalog
    except ModuleNotFoundError:
        pytest.fail("group icon catalog module is missing")
    return load_icon_catalog(ICON_ROOT / "icon-manifest.json")


def test_group_icon_manifest_contains_exactly_72_semantic_icons_and_288_files():
    catalog = _catalog()

    assert len(catalog.icons) == 72
    assert len({icon.id for icon in catalog.icons.values()}) == 72
    assert sum(len(variant.files) for icon in catalog.icons.values() for variant in icon.variants.values()) == 288
    assert sum(path.suffix == ".svg" for path in catalog.files) == 144
    assert sum(path.suffix == ".png" for path in catalog.files) == 144
    assert catalog.verify_all().ok


def test_extracted_svg_assets_use_canonical_line_endings():
    for path in ICON_ROOT.glob("icons/*/*.svg"):
        payload = path.read_bytes()

        assert b"\r" not in payload
        assert all(line == line.rstrip(b" \t") for line in payload.splitlines())


def test_group_icon_labels_exclude_template_page_titles():
    payload = json.loads((ICON_ROOT / "icon-manifest.json").read_text(encoding="utf-8"))
    names = {entry["name_zh"].lower() for entry in payload["icons"]}

    assert not names.intersection({"基础iocn", "基础icon", "行业iocn", "行业icon"})
    assert {"人工智能", "云计算", "制造", "国防军工"}.issubset(names)


def test_group_icons_fail_closed_for_public_distribution_and_have_typed_data_urls():
    catalog = _catalog()
    icon = catalog.resolve("artificial-intelligence")

    assert "asset_not_publicly_distributable" in catalog.validate_distribution("public").codes
    assert icon.data_url("light", "svg").startswith("data:image/svg+xml;base64,")
    assert icon.data_url("light", "png").startswith("data:image/png;base64,")


def test_svg_safety_validator_rejects_scripts_events_external_urls_and_fonts():
    try:
        from kingdee_slide.brand.icons import validate_svg_bytes
    except ModuleNotFoundError:
        pytest.fail("group icon catalog module is missing")

    unsafe = (
        b'<svg xmlns="http://www.w3.org/2000/svg" onclick="alert(1)">'
        b'<script>alert(1)</script><image href="https://example.com/a.png"/>'
        b'<style>@font-face{src:url(https://example.com/a.woff)}</style></svg>'
    )
    report = validate_svg_bytes(unsafe)

    assert not report.ok
    assert {
        "svg_script",
        "svg_event_handler",
        "svg_external_url",
        "svg_external_font",
    }.issubset(report.codes)


@pytest.mark.parametrize(
    "external_reference",
    (
        '<use href="other.svg#shape"/>',
        '<image href="vbscript:msgbox(1)"/>',
        '<image href="ftp://example.com/icon.png"/>',
        '<style>.icon{fill:url(other.svg#paint)}</style>',
    ),
)
def test_svg_safety_validator_rejects_relative_and_non_http_external_references(
    external_reference,
):
    from kingdee_slide.brand.icons import validate_svg_bytes

    payload = (
        '<svg xmlns="http://www.w3.org/2000/svg">'
        f"{external_reference}</svg>"
    ).encode()

    report = validate_svg_bytes(payload)

    assert "svg_external_url" in report.codes


def test_icon_components_reject_unknown_ids_paragraphs_and_long_grid_titles():
    with pytest.raises(ContractError, match="unknown icon"):
        Component(
            kind="icon-grid",
            data={"items": [{"icon": "does-not-exist", "title": "未知"}]},
        )
    with pytest.raises(ContractError, match="icon-grid item"):
        Component(
            kind="icon-grid",
            data={
                "items": [
                    {
                        "icon": "artificial-intelligence",
                        "title": "人工智能",
                        "text": "不允许段落",
                    }
                ]
            },
        )
    with pytest.raises(ContractError, match="short title"):
        Component(
            kind="icon-grid",
            data={
                "items": [
                    {
                        "icon": "artificial-intelligence",
                        "title": "这是一个明显超过图标目录短标题限制的长段落标题",
                    }
                ]
            },
        )


def test_icon_components_render_offline_picture_and_choose_dark_variant():
    deck = KingdeeDeck(
        deck_id="icon-demo",
        scenario="standard",
        metadata={
            "title": "图标验收",
            "brand_profile": "group-standard-2024",
            "classification": "04-internal",
            "_classification_source": "explicit",
        },
        slides=(
            Slide(id="cover", role="cover", title="图标验收"),
            Slide(
                id="content",
                role="content",
                title="官方图标支撑语义表达",
                components=(
                    Component(
                        kind="icon-grid",
                        data={
                            "items": [
                                {
                                    "icon": "artificial-intelligence",
                                    "title": f"人工智能 {index}",
                                }
                                for index in range(1, 7)
                            ]
                        },
                    ),
                ),
            ),
            Slide(id="closing", role="closing", title="谢谢"),
        ),
    )
    html = render_deck(validate_deck_or_raise(deck, scenario=STANDARD_SCENARIO))
    soup = BeautifulSoup(html, "html.parser")
    picture = soup.select_one('[data-component-role="icon-grid"] picture')
    grid = soup.select_one('[data-component-role="icon-grid"] .icon-grid-list')

    assert picture.select_one('source[type="image/svg+xml"]')["srcset"].startswith(
        "data:image/svg+xml;base64,"
    )
    assert picture.select_one("img")["src"].startswith("data:image/png;base64,")
    assert "http" not in str(picture)
    assert picture["data-icon-variant"] == "light"
    assert grid["style"] == "--icon-columns: 3"
    assert "grid-template-columns: repeat(var(--icon-columns)" in soup.style.get_text()
    assert ".icon-picture { display: grid; width: 72px; height: 72px;" in soup.style.get_text()
