from __future__ import annotations

import importlib

import pytest

from kingdee_slide.errors import ContractError
from kingdee_slide import ir


def _fragmentation():
    try:
        return importlib.import_module("kingdee_slide.fragmentation")
    except ModuleNotFoundError as exc:
        if exc.name == "kingdee_slide.fragmentation":
            raise AssertionError(
                "TASK_1B0_FRAGMENTATION_INTERFACE_MISSING"
            ) from None
        raise


def _empty_partitions():
    api = _fragmentation()
    return api.FragmentPartitions(
        version=1,
        policy_ref=api.load_fragmentation_policy().policy_ref,
        families=(),
    )


def _v1_deck(**overrides):
    values = {
        "deck_id": "quarterly-review",
        "scenario": "standard",
        "metadata": {"title": "季度复盘"},
        "slides": (
            ir.Slide(
                id="slide-performance",
                semantic_key="performance-summary",
                role="content",
                title="增长来自聚焦",
                components=(
                    ir.Component(
                        kind="statement",
                        id="component-summary",
                        data={"text": "聚焦高质量增长"},
                        source_refs=("source-growth",),
                    ),
                ),
                source_refs=("source-growth",),
            ),
        ),
        "source_trace": (
            ir.SourceTrace(
                id="source-growth",
                field_path="sections[0].summary",
                source_excerpt="聚焦高质量增长",
            ),
        ),
        "identity_version": 1,
        "fragment_partitions": _empty_partitions(),
    }
    values.update(overrides)
    return ir.KingdeeDeck(**values)


def test_parse_identity_capability_distinguishes_absent_from_closed_v1():
    assert ir.parse_identity_capability({}) is None
    assert ir.parse_identity_capability({"identity": {"version": 1}}) == 1


@pytest.mark.parametrize(
    "identity",
    [None, [], "v1", {}, {"version": 0}, {"version": 2}, {"version": True}, {"version": 1, "extra": 1}],
)
def test_parse_identity_capability_rejects_every_present_non_v1_shape(identity):
    with pytest.raises(ContractError, match=r"\$\.identity|identity"):
        ir.parse_identity_capability({"identity": identity})


def test_parse_identity_capability_rejects_mixed_type_unknown_keys_with_path():
    with pytest.raises(ContractError, match=r"\$\.identity"):
        ir.parse_identity_capability(
            {"identity": {"version": 1, 1: "integer-key", "future": "text-key"}}
        )


@pytest.mark.parametrize("legacy_transform", [42, {}, object()])
def test_source_trace_constructor_rejects_non_string_legacy_transform(legacy_transform):
    with pytest.raises(ContractError, match="legacy_transform"):
        ir.SourceTrace(
            id="source-legacy-transform",
            field_path="metadata.title",
            source_excerpt="来源",
            legacy_transform=legacy_transform,
        )


@pytest.mark.parametrize("legacy_transform", [42, {}, object()])
def test_source_trace_from_dict_rejects_non_string_legacy_transform(legacy_transform):
    with pytest.raises(ContractError, match="legacy_transform"):
        ir.SourceTrace.from_dict(
            {
                "id": "source-legacy-transform",
                "field_path": "metadata.title",
                "source_excerpt": "来源",
                "legacy_transform": legacy_transform,
            }
        )


def test_kingdee_deck_identity_version_legacy_and_v1_round_trip_are_exact():
    legacy = ir.KingdeeDeck(
        deck_id="legacy",
        scenario="standard",
        metadata={},
        slides=(ir.Slide(id="slide-legacy", role="cover", title="旧稿"),),
    )
    legacy_wire = legacy.to_dict()
    assert "identity_version" not in legacy_wire
    assert "fragment_partitions" not in legacy_wire
    assert ir.KingdeeDeck.from_dict(legacy_wire) == legacy

    structured = _v1_deck()
    structured_wire = structured.to_dict()
    assert structured_wire["identity_version"] == 1
    assert structured_wire["fragment_partitions"] == structured.fragment_partitions.to_ir_dict()
    assert ir.KingdeeDeck.from_dict(structured_wire) == structured


@pytest.mark.parametrize(
    "kwargs",
    [
        {"identity_version": 0, "fragment_partitions": None},
        {"identity_version": 2, "fragment_partitions": None},
        {"identity_version": True, "fragment_partitions": None},
        {"identity_version": 1, "fragment_partitions": None},
        {"identity_version": None, "fragment_partitions": "present"},
    ],
)
def test_kingdee_deck_identity_and_fragment_envelope_invariant_is_bidirectional(kwargs):
    base = {
        "deck_id": "invalid",
        "scenario": "standard",
        "metadata": {},
        "slides": (ir.Slide(id="slide-invalid", role="cover", title="Invalid"),),
    }
    with pytest.raises(ContractError, match="identity_version|fragment_partitions"):
        ir.KingdeeDeck(**base, **kwargs)


def test_v1_fragment_policy_ref_must_match_package_authority():
    api = _fragmentation()
    with pytest.raises(ContractError, match="policy|digest|authority"):
        api.FragmentPartitions(
            version=1,
            policy_ref=api.FragmentPolicyRef(
                id="kingdee-fragmentation-policy-v1",
                digest="sha256:" + ("f" * 64),
            ),
            families=(),
        )


def test_validate_structured_identity_includes_source_trace_in_global_collision_domain():
    deck = _v1_deck(
        source_trace=(
            ir.SourceTrace(
                id="component-summary",
                field_path="sections[0].summary",
                source_excerpt="重复",
            ),
        ),
        slides=(
            ir.Slide(
                id="slide-performance",
                semantic_key="performance-summary",
                role="content",
                title="增长",
                components=(
                    ir.Component(
                        kind="statement",
                        id="component-summary",
                        data={"text": "增长"},
                        source_refs=("component-summary",),
                    ),
                ),
                source_refs=("component-summary",),
            ),
        ),
    )

    with pytest.raises(ContractError) as error:
        ir.validate_structured_identity(deck)
    message = str(error.value)
    assert "duplicate identity: component-summary" in message
    assert "source_trace[0].id" in message
    assert "slides[0].components[0].id" in message


@pytest.mark.parametrize(
    "seed",
    [
        "",
        "A",
        "bad/id",
        "a" * 33,
        "sys.cover",
        "sem.slide-a",
        "cmp.owner.role",
        "slide.part-02",
        "slide.retry-r01-p02",
    ],
)
def test_user_identity_seed_rejects_invalid_length_and_reserved_namespace(seed: str):
    with pytest.raises(ContractError, match="seed|reserved|identity|length"):
        _fragmentation().validate_user_identity_seed(seed, "$.slides[0].id")


def test_user_identity_seed_accepts_32_char_boundary_without_affecting_legacy_ids():
    seed = "a" * 32
    assert _fragmentation().validate_user_identity_seed(seed, "$.id") == seed
    legacy = ir.Slide(id="a" * 64, role="content", title="legacy")
    assert legacy.id == "a" * 64


@pytest.mark.parametrize(
    ("operation", "round_number", "base_length", "expected_suffix"),
    [
        ("density-slide", None, 52, ".part-99"),
        ("density-component", None, 56, ".part-99"),
        ("retry-slide", 3, 46, ".retry-r03-p99"),
        ("retry-component", 3, 50, ".retry-r03-p99"),
    ],
)
def test_derive_continuation_identity_accepts_exact_capacity_boundaries(
    operation: str, round_number: int | None, base_length: int, expected_suffix: str
):
    derived = _fragmentation().derive_continuation_identity(
        "a" * base_length,
        operation=operation,
        ordinal=99,
        round_number=round_number,
        owner_path="$.owner.id",
    )
    assert derived == ("a" * base_length) + expected_suffix
    assert len(derived) <= 64
    if operation.endswith("slide"):
        assert len("sem." + derived) <= 64


@pytest.mark.parametrize(
    ("operation", "round_number", "base_length"),
    [
        ("density-slide", None, 53),
        ("density-component", None, 57),
        ("retry-slide", 3, 47),
        ("retry-component", 3, 51),
    ],
)
def test_derive_continuation_identity_rejects_one_over_capacity_with_owner_path(
    operation: str, round_number: int | None, base_length: int
):
    base = "a" * base_length
    with pytest.raises(ContractError) as error:
        _fragmentation().derive_continuation_identity(
            base,
            operation=operation,
            ordinal=2,
            round_number=round_number,
            owner_path="$.topics[0].id",
        )
    assert base in str(error.value)
    assert "$.topics[0].id" in str(error.value)


@pytest.mark.parametrize(
    ("operation", "ordinal", "round_number"),
    [
        ("unknown", 2, None),
        ("density-slide", 0, None),
        ("density-slide", -1, None),
        ("density-slide", 100, None),
        ("density-slide", True, None),
        ("density-slide", 2, 1),
        ("retry-slide", 2, None),
        ("retry-slide", 2, 0),
        ("retry-slide", 2, -1),
        ("retry-slide", 2, 4),
        ("retry-slide", 2, True),
    ],
)
def test_derive_continuation_identity_rejects_closed_operation_round_and_ordinal_domain(
    operation: str, ordinal: int, round_number: int | None
):
    with pytest.raises(ContractError, match="operation|ordinal|round"):
        _fragmentation().derive_continuation_identity(
            "slide-a",
            operation=operation,
            ordinal=ordinal,
            round_number=round_number,
        )


@pytest.mark.parametrize("base", ["slide-a.part-02", "slide-a.retry-r01-p02"])
def test_derive_continuation_identity_rejects_derived_base_reentry(base: str):
    with pytest.raises(ContractError, match="derived|base|re-entry"):
        _fragmentation().derive_continuation_identity(
            base,
            operation="density-slide",
            ordinal=2,
            round_number=None,
        )
