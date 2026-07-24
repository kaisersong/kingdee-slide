from kingdee_slide.brand.contract import KINGDEE_BRAND


def test_brand_contract_starts_with_microsoft_yahei():
    assert KINGDEE_BRAND.font_stack[:2] == ("Microsoft YaHei", "微软雅黑")


def test_cover_allowlist_contains_no_content_components():
    forbidden = {
        "metrics",
        "info-cards",
        "comparison",
        "process",
        "timeline",
        "matrix",
        "simple-table",
        "bullet-list",
        "statement",
    }
    assert forbidden.isdisjoint(KINGDEE_BRAND.allowed_components["cover"])


def test_standard_content_allows_sourced_bar_chart_component():
    assert "bar-chart" in KINGDEE_BRAND.allowed_components["content"]


def test_standard_content_allows_sourced_donut_chart_component():
    assert "donut-chart" in KINGDEE_BRAND.allowed_components["content"]


def test_cover_identity_slots_include_meeting_group_and_edition():
    assert {"meeting_group", "edition"}.issubset(KINGDEE_BRAND.cover_identity_fields)


def test_type_floors_keep_body_and_labels_at_eighteen_pixels():
    assert KINGDEE_BRAND.type_scale["body_min"] == 18
    assert KINGDEE_BRAND.type_scale["label_min"] == 18


def test_brand_contract_exposes_only_declared_color_tokens():
    assert KINGDEE_BRAND.colors["blue"] == "#2A71EC"
    assert KINGDEE_BRAND.colors["text"] == "#10223F"
    assert all(value.startswith("#") and len(value) == 7 for value in KINGDEE_BRAND.colors.values())
