import pytest

import kingdee_slide.brand.contract as contract
from kingdee_slide.errors import ContractError


def test_group_brand_is_the_default_without_rewriting_v1_compatibility():
    assert contract.KINGDEE_BRAND is contract.KINGDEE_STANDARD_V1
    assert contract.DEFAULT_BRAND is contract.GROUP_STANDARD_2024
    assert contract.resolve_brand(None) is contract.GROUP_STANDARD_2024
    assert contract.resolve_brand("group-standard-2024") is contract.GROUP_STANDARD_2024
    assert contract.resolve_brand("kingdee-standard-v1") is contract.KINGDEE_STANDARD_V1


def test_unknown_brand_profile_is_fatal():
    with pytest.raises(ContractError, match="unknown brand profile"):
        contract.resolve_brand("not-a-profile")


def test_group_contract_exposes_evidenced_brand_tokens_and_gradients():
    brand = contract.GROUP_STANDARD_2024

    assert brand.colors["blue"] == "#1771EB"
    assert brand.colors["compat_blue"] == "#2A71EC"
    assert brand.colors["cyan"] == "#00CBFF"
    assert brand.colors["purple"] == "#AF6EFF"
    assert brand.gradients
    assert all(brand.color_sources[token] for token in brand.colors)


def test_group_contract_has_closed_type_roles_and_source_geometry():
    brand = contract.GROUP_STANDARD_2024

    assert brand.type_roles == {
        "cover-title": 64,
        "page-title": 32,
        "subtitle": 21,
        "body": 24,
        "heading": 24,
        "label": 18,
        "caption": 16,
        "legal": 13,
        "footer": 12,
    }
    assert brand.geometry["title_left"] == 42
    assert brand.geometry["title_top"] == 22
    assert brand.geometry["content_left"] == 42
    assert brand.geometry["content_right"] == 42
    assert brand.geometry["content_top"] == 144
    assert brand.geometry["content_bottom"] == 62


def test_group_contract_declares_surfaces_assets_classification_and_legal_notice():
    brand = contract.GROUP_STANDARD_2024

    assert brand.role_surfaces["cover"] == "dark"
    assert brand.role_surfaces["content"] == "light"
    assert brand.role_surfaces["legal"] == "dark"
    assert brand.assets["cover"] == "group-cover"
    assert brand.assets["agenda"] == "group-agenda"
    assert brand.assets["section"] == "group-section"
    assert brand.assets["closing"] == "group-closing"
    assert brand.classification_labels["04-internal"] == "④ 内部公开 请勿外传"
    assert brand.classification_labels["public"] == ""
    assert brand.legal_notice["version"]
    assert brand.legal_notice["confidential_claim"]
    assert brand.legal_notice["public_notice"]


def test_group_content_allows_sourced_bar_chart_component():
    assert "bar-chart" in contract.DEFAULT_BRAND.allowed_components["content"]


def test_group_content_allows_sourced_donut_chart_component():
    assert "donut-chart" in contract.DEFAULT_BRAND.allowed_components["content"]


def test_v1_contract_retains_legacy_type_and_geometry_values():
    brand = contract.KINGDEE_STANDARD_V1

    assert brand.type_scale["body_min"] == 18
    assert brand.type_roles["body"] == 18
    assert brand.geometry["content_left"] == 68
    assert brand.geometry["content_top"] == 178
