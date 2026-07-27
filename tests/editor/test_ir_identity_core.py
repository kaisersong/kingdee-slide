import pytest

from kingdee_slide.errors import ContractError
from kingdee_slide import ir


Component = ir.Component
KingdeeDeck = ir.KingdeeDeck
Slide = ir.Slide
SourceTrace = ir.SourceTrace


def validate_structured_identity(deck: KingdeeDeck) -> None:
    ir.validate_structured_identity(deck)


def structured_deck(*, first_item_id: str = "metric-revenue", second_item_id: str = "metric-margin"):
    component = Component(
        kind="metrics",
        id="component-kpis",
        data={
            "items": [
                {"id": first_item_id, "label": "同名指标", "value": "100"},
                {"id": second_item_id, "label": "同名指标", "value": "50"},
            ]
        },
    )
    return KingdeeDeck(
        deck_id="quarterly-review",
        scenario="standard",
        metadata={"title": "季度复盘"},
        slides=(
            Slide(
                id="slide-performance",
                semantic_key="performance-summary",
                role="content",
                title="增长来自聚焦",
                components=(component,),
            ),
        ),
    )


def test_ir_round_trip_preserves_slide_component_and_item_ids():
    deck = structured_deck()

    restored = KingdeeDeck.from_dict(deck.to_dict())

    assert restored.slides[0].id == "slide-performance"
    assert restored.slides[0].semantic_key == "performance-summary"
    assert restored.slides[0].components[0].id == "component-kpis"
    assert restored.slides[0].components[0].data["items"][0]["id"] == "metric-revenue"
    validate_structured_identity(restored)


def test_duplicate_item_id_is_rejected_even_when_labels_differ():
    deck = structured_deck(first_item_id="metric-shared", second_item_id="metric-shared")
    deck.slides[0].components[0].data["items"][1]["label"] = "不同显示标签"

    with pytest.raises(ContractError, match="duplicate identity: metric-shared"):
        validate_structured_identity(deck)


def test_duplicate_labels_do_not_change_existing_item_ids():
    deck = structured_deck()

    validate_structured_identity(deck)
    assert [item["id"] for item in deck.slides[0].components[0].data["items"]] == [
        "metric-revenue",
        "metric-margin",
    ]


@pytest.mark.parametrize(
    ("kind", "data", "source_refs"),
    [
        ("bullet-list", {"items": [{"text": "要点"}]}, ()),
        ("info-cards", {"items": [{"title": "卡片", "text": "说明"}]}, ()),
        ("metrics", {"items": [{"label": "指标", "value": "100"}]}, ()),
        (
            "bar-chart",
            {"items": [{"label": "甲", "value": 1}, {"label": "乙", "value": 2}]},
            ("source-001",),
        ),
        (
            "donut-chart",
            {"items": [{"label": "甲", "value": 1}, {"label": "乙", "value": 2}]},
            ("source-001",),
        ),
        ("process", {"steps": [{"title": "步骤", "text": "说明"}]}, ()),
        ("timeline", {"items": [{"title": "节点", "text": "说明"}]}, ()),
        ("comparison", {"items": [{"title": "对比项", "text": "说明"}]}, ()),
        ("matrix", {"items": [{"title": "矩阵项", "text": "说明"}]}, ()),
        (
            "icon-grid",
            {"items": [{"icon": "artificial-intelligence", "title": "人工智能"}]},
            (),
        ),
        (
            "icon-feature-list",
            {
                "items": [
                    {"icon": "artificial-intelligence", "title": "人工智能", "text": "说明"}
                ]
            },
            (),
        ),
    ],
)
def test_structured_validator_requires_item_ids_for_all_dict_item_collections(
    kind: str, data: dict[str, object], source_refs: tuple[str, ...]
):
    component = Component(
        kind=kind,
        id=f"component-{kind}",
        data=data,
        source_refs=source_refs,
    )
    deck = KingdeeDeck(
        deck_id="identity-coverage",
        scenario="standard",
        metadata={"title": "身份覆盖"},
        slides=(
            Slide(
                id="slide-identity-coverage",
                semantic_key="identity-coverage",
                role="content",
                title="身份覆盖",
                components=(component,),
            ),
        ),
        source_trace=(
            SourceTrace(id="source-001", field_path="data", source_excerpt="来源"),
        )
        if source_refs
        else (),
    )

    with pytest.raises(ContractError, match="missing identity"):
        validate_structured_identity(deck)


def _comparison_deck(data: dict[str, object]) -> KingdeeDeck:
    return KingdeeDeck(
        deck_id="comparison-identity",
        scenario="standard",
        metadata={"title": "左右对照"},
        slides=(
            Slide(
                id="slide-comparison",
                semantic_key="sem.slide-comparison",
                role="content",
                title="左右对照",
                components=(
                    Component(
                        kind="comparison",
                        id="component-comparison",
                        data=data,
                    ),
                ),
            ),
        ),
    )


def test_structured_validator_accepts_comparison_left_right_without_item_collection():
    deck = _comparison_deck(
        {
            "left": {"title": "左侧", "text": "甲"},
            "right": {"title": "右侧", "text": "乙"},
        }
    )

    validate_structured_identity(deck)


@pytest.mark.parametrize("mutation", ["missing-left", "null-left", "remove-items"])
def test_structured_validator_revalidates_comparison_union_after_mutation(mutation):
    if mutation == "remove-items":
        deck = _comparison_deck(
            {"items": [{"id": "comparison-item", "title": "对比项", "text": "说明"}]}
        )
        deck.slides[0].components[0].data.pop("items")
    else:
        deck = _comparison_deck(
            {
                "left": {"title": "左侧", "text": "甲"},
                "right": {"title": "右侧", "text": "乙"},
            }
        )
        if mutation == "missing-left":
            deck.slides[0].components[0].data.pop("left")
        else:
            deck.slides[0].components[0].data["left"] = None

    with pytest.raises(ContractError, match=r"comparison|components\[0\]\.data"):
        validate_structured_identity(deck)


@pytest.mark.parametrize("kind", ["comparison", "metrics"])
def test_structured_validator_rejects_empty_present_identity_collection(kind):
    deck = (
        _comparison_deck(
            {"items": [{"id": "comparison-item", "title": "对比项", "text": "说明"}]}
        )
        if kind == "comparison"
        else structured_deck()
    )
    deck.slides[0].components[0].data["items"] = []

    with pytest.raises(ContractError, match=r"data\.items|non-empty"):
        validate_structured_identity(deck)


def test_structured_validator_rejects_non_mapping_component_data_with_path():
    deck = _comparison_deck(
        {
            "left": {"title": "左侧", "text": "甲"},
            "right": {"title": "右侧", "text": "乙"},
        }
    )
    object.__setattr__(deck.slides[0].components[0], "data", None)

    with pytest.raises(ContractError, match=r"components\[0\]\.data"):
        validate_structured_identity(deck)


@pytest.mark.parametrize(
    "data",
    [
        {"text": "结论", 1: "integer-key", "future": "text-key"},
        {
            "items": [
                {"text": "要点", 1: "integer-key", "future": "text-key"}
            ]
        },
        {
            "text": "结论",
            "emphasis": {1: "integer-key", "future": "text-key"},
        },
    ],
)
def test_component_rejects_mixed_type_unknown_mapping_keys_as_contract_error(data):
    kind = "bullet-list" if "items" in data else "statement"

    with pytest.raises(ContractError, match="unknown.*field|emphasis"):
        Component(kind=kind, data=data)


def test_comparison_item_identity_stays_in_global_collision_domain():
    deck = _comparison_deck(
        {
            "items": [
                {"id": "comparison-shared", "title": "对比一", "text": "甲"},
                {"id": "comparison-shared", "title": "对比二", "text": "乙"},
            ]
        }
    )

    with pytest.raises(ContractError, match="duplicate identity: comparison-shared"):
        validate_structured_identity(deck)


@pytest.mark.parametrize(
    ("identity", "message"),
    [
        ("", "missing identity"),
        ("Metric Revenue", "invalid identity"),
        ("metric/revenue", "invalid identity"),
        ("a" * 65, "invalid identity"),
    ],
)
def test_invalid_identity_is_rejected(identity: str, message: str):
    deck = structured_deck()
    deck.slides[0].components[0].data["items"][0]["id"] = identity

    with pytest.raises(ContractError, match=message):
        validate_structured_identity(deck)


def test_legacy_empty_component_and_semantic_identity_round_trip_but_structured_rejects():
    deck = KingdeeDeck(
        deck_id="legacy-review",
        scenario="standard",
        metadata={"title": "旧稿"},
        slides=(
            Slide(
                id="legacy-slide",
                role="content",
                title="旧稿内容",
                components=(
                    Component(
                        kind="metrics",
                        data={"items": [{"label": "营收", "value": "100"}]},
                    ),
                ),
            ),
        ),
    )

    assert KingdeeDeck.from_dict(deck.to_dict()) == deck
    with pytest.raises(ContractError, match="missing identity"):
        validate_structured_identity(deck)


def test_legacy_empty_identity_fields_are_omitted_from_serialized_shape():
    component = Component(kind="statement", data={"text": "旧稿结论"})
    slide = Slide(id="legacy-slide", role="content", title="旧稿内容", components=(component,))

    serialized = slide.to_dict()

    assert "semantic_key" not in serialized
    assert "id" not in serialized["components"][0]


def test_legacy_simple_table_round_trips_but_structured_identity_fails_closed():
    deck = KingdeeDeck(
        deck_id="legacy-table",
        scenario="standard",
        metadata={"title": "旧表格"},
        slides=(
            Slide(
                id="slide-table",
                semantic_key="table-summary",
                role="content",
                title="表格摘要",
                components=(
                    Component(
                        kind="simple-table",
                        id="component-table",
                        data={"columns": ["项目", "数值"], "rows": [["营收", "100"]]},
                    ),
                ),
            ),
        ),
    )

    assert KingdeeDeck.from_dict(deck.to_dict()) == deck
    with pytest.raises(ContractError, match="unsupported structured identity"):
        validate_structured_identity(deck)


@pytest.mark.parametrize("corrupted_items", [None, "not-a-collection", {}, ["not-a-mapping"]])
def test_corrupted_collection_shape_is_rejected_with_its_identity_path(corrupted_items):
    deck = structured_deck()
    deck.slides[0].components[0].data["items"] = corrupted_items

    with pytest.raises(ContractError, match=r"slides\[0\]\.components\[0\]\.data\.items"):
        validate_structured_identity(deck)


def test_cross_layer_identity_collision_reports_current_and_first_paths():
    deck = structured_deck()
    colliding_component = Component(
        kind="statement",
        id="slide-performance",
        data={"text": "跨层重复"},
    )
    deck = KingdeeDeck(
        deck_id=deck.deck_id,
        scenario=deck.scenario,
        metadata=deck.metadata,
        slides=(
            Slide(
                id=deck.slides[0].id,
                semantic_key=deck.slides[0].semantic_key,
                role=deck.slides[0].role,
                title=deck.slides[0].title,
                components=(*deck.slides[0].components, colliding_component),
            ),
        ),
    )

    with pytest.raises(ContractError) as error:
        validate_structured_identity(deck)

    assert "duplicate identity: slide-performance" in str(error.value)
    assert "slides[0].components[1].id" in str(error.value)
    assert "slides[0].id" in str(error.value)


def test_cross_slide_identity_collision_reports_current_and_first_paths():
    deck = structured_deck()
    second_slide = Slide(
        id="slide-forecast",
        semantic_key="forecast-summary",
        role="content",
        title="预测摘要",
        components=(
            Component(
                kind="metrics",
                id="component-forecast",
                data={
                    "items": [
                        {"id": "metric-revenue", "label": "营收预测", "value": "120"},
                    ]
                },
            ),
        ),
    )
    deck = KingdeeDeck(
        deck_id=deck.deck_id,
        scenario=deck.scenario,
        metadata=deck.metadata,
        slides=(*deck.slides, second_slide),
    )

    with pytest.raises(ContractError) as error:
        validate_structured_identity(deck)

    assert "duplicate identity: metric-revenue" in str(error.value)
    assert "slides[1].components[0].data.items[0].id" in str(error.value)
    assert "slides[0].components[0].data.items[0].id" in str(error.value)


def test_source_trace_collision_reports_current_and_first_paths():
    deck = structured_deck()
    deck = KingdeeDeck(
        deck_id=deck.deck_id,
        scenario=deck.scenario,
        metadata=deck.metadata,
        slides=(
            Slide(
                id=deck.slides[0].id,
                semantic_key=deck.slides[0].semantic_key,
                role=deck.slides[0].role,
                title=deck.slides[0].title,
                components=(
                    Component(
                        kind="metrics",
                        id=deck.slides[0].components[0].id,
                        data=deck.slides[0].components[0].data,
                        source_refs=("metric-revenue",),
                    ),
                ),
                source_refs=("metric-revenue",),
            ),
        ),
        source_trace=(
            SourceTrace(
                id="metric-revenue",
                field_path="metrics.revenue",
                source_excerpt="100",
            ),
        ),
    )

    with pytest.raises(ContractError) as error:
        validate_structured_identity(deck)

    assert "duplicate identity: metric-revenue" in str(error.value)
    assert "source_trace[0].id" in str(error.value)
    assert "slides[0].components[0].data.items[0].id" in str(error.value)
