"""Task 7 RED/GREEN tests for kingdee_slide.editor.patch.apply_patch_operations."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml

from kingdee_slide.editor.bindings import phase1a_bindings_for_doc
from kingdee_slide.editor.compiler import compile_editor_doc
from kingdee_slide.editor.hashes import document_hash
from kingdee_slide.editor.patch import apply_patch_operations
from kingdee_slide.editor.policy import resolve_editor_policy
from kingdee_slide.errors import ContractError, StaleDocumentError
from kingdee_slide.scenarios.standard import STANDARD_SCENARIO
from kingdee_slide.scenarios.standard.normalize import normalize_standard
from kingdee_slide.scenarios.standard.plan import plan_standard
from kingdee_slide.validation.ir import validate_deck_or_raise


ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests" / "fixtures" / "standard-identity-v1.yaml"


def _base_doc():
    raw = yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))
    model = normalize_standard(raw)
    validated = validate_deck_or_raise(
        plan_standard(model), scenario=STANDARD_SCENARIO, model=model
    )
    return compile_editor_doc(validated, runtime_version="1.0.0")


def test_replace_patch_touches_only_the_target_binding_value():
    doc = _base_doc()
    policy = resolve_editor_policy(doc)
    binding = phase1a_bindings_for_doc(doc, policy)[0]
    base_hash = document_hash(doc)

    updated = apply_patch_operations(
        doc,
        [{"op": "replace", "binding": binding, "value": "AGENT EDITED VALUE"}],
        expected_document_hash=base_hash,
    )

    # Original doc is untouched.
    assert document_hash(doc) == base_hash
    assert updated["provenance"]["state"] == "validation-required"
    assert updated["provenance"]["editCount"] == doc["provenance"]["editCount"] + 1
    assert len(updated["provenance"]["changedBindings"]) == 1
    assert updated["provenance"]["changedBindings"][-1]["binding"] == binding
    assert updated["revision"] == doc["revision"] + 1
    assert updated["documentHash"] != doc["documentHash"]

    # Only the requested field changed; everything else compares equal
    # once the one binding's value round-trips back.
    reverted = copy.deepcopy(updated)
    _revert_binding(reverted, binding, doc)
    assert document_hash(reverted) == base_hash


def _find_current_value(doc, binding):
    from kingdee_slide.editor.bindings import bindings_for_doc

    for entry in bindings_for_doc(doc):
        if entry["path"] == binding:
            return entry["value"]
    raise AssertionError(binding)


def _revert_binding(doc, binding, original_doc):
    original_value = _find_current_value(original_doc, binding)
    reverted = apply_patch_operations(
        doc,
        [{"op": "replace", "binding": binding, "value": original_value}],
        expected_document_hash=document_hash(doc),
    )
    doc.clear()
    doc.update(reverted)
    doc["provenance"] = original_doc["provenance"]
    doc["revision"] = original_doc["revision"]
    doc["documentHash"] = original_doc["documentHash"]
    doc["staticSnapshotHash"] = original_doc["staticSnapshotHash"]
    doc["integrityHash"] = original_doc["integrityHash"]


def test_two_agents_reading_same_hash_second_commit_is_stale_and_atomic():
    doc = _base_doc()
    policy = resolve_editor_policy(doc)
    bindings = phase1a_bindings_for_doc(doc, policy)
    binding_a, binding_b = bindings[0], bindings[1]
    base_hash = document_hash(doc)

    # Agent 1 reads at base_hash and commits first.
    after_agent1 = apply_patch_operations(
        doc,
        [{"op": "replace", "binding": binding_a, "value": "AGENT ONE"}],
        expected_document_hash=base_hash,
    )
    assert document_hash(after_agent1) != base_hash

    # Agent 2 also read at base_hash, but the store's current document is
    # now after_agent1 (hash has moved on). Agent 2's commit must be
    # rejected, and must not silently apply a half patch on top.
    with pytest.raises(StaleDocumentError):
        apply_patch_operations(
            after_agent1,
            [{"op": "replace", "binding": binding_b, "value": "AGENT TWO"}],
            expected_document_hash=base_hash,
        )
    # No partial mutation occurred: re-reading with the *correct* current
    # hash still works and only touches binding_b.
    current_hash = document_hash(after_agent1)
    after_agent2 = apply_patch_operations(
        after_agent1,
        [{"op": "replace", "binding": binding_b, "value": "AGENT TWO"}],
        expected_document_hash=current_hash,
    )
    assert after_agent2["provenance"]["editCount"] == after_agent1["provenance"]["editCount"] + 1


@pytest.mark.parametrize(
    "make_binding",
    [
        lambda doc: "sys." + doc["slides"][0]["id"].split(".")[-1] + ".notes",
        lambda doc: "extensions.unknown-field",
    ],
)
def test_patch_rejects_bindings_outside_phase1a_registry(make_binding):
    doc = _base_doc()
    binding = make_binding(doc)
    with pytest.raises(ContractError):
        apply_patch_operations(
            doc,
            [{"op": "replace", "binding": binding, "value": "should not apply"}],
            expected_document_hash=document_hash(doc),
        )


def test_patch_rejects_agenda_slide_binding_even_though_it_has_a_binding_path():
    doc = _base_doc()
    agenda = next(slide for slide in doc["slides"] if slide["role"] == "agenda")
    binding = agenda["title"]["binding"]
    with pytest.raises(ContractError):
        apply_patch_operations(
            doc,
            [{"op": "replace", "binding": binding, "value": "tampered agenda title"}],
            expected_document_hash=document_hash(doc),
        )


def test_patch_rejects_derived_field_binding():
    doc = _base_doc()
    # metrics/donut/bar-chart derived fields are never in the Phase 1A
    # registry; construct a binding path shaped like one and confirm the
    # eligibility gate -- not just a KeyError -- is what rejects it.
    with pytest.raises(ContractError):
        apply_patch_operations(
            doc,
            [
                {
                    "op": "replace",
                    "binding": "derived.some.made.up.path",
                    "value": "x",
                }
            ],
            expected_document_hash=document_hash(doc),
        )


def test_patch_rejects_operation_targeting_fragment_partitions():
    doc = _base_doc()
    with pytest.raises(ContractError):
        apply_patch_operations(
            doc,
            [
                {
                    "op": "replace",
                    "binding": "fragmentPartitions",
                    "value": {"version": 1, "policyRef": {}, "families": []},
                }
            ],
            expected_document_hash=document_hash(doc),
        )


def test_patch_result_rejects_tampered_fragment_partitions_via_schema_reconciliation():
    doc = _base_doc()
    policy = resolve_editor_policy(doc)
    binding = phase1a_bindings_for_doc(doc, policy)[0]
    updated = apply_patch_operations(
        doc,
        [{"op": "replace", "binding": binding, "value": "fine edit"}],
        expected_document_hash=document_hash(doc),
    )
    tampered = copy.deepcopy(updated)
    # Directly corrupt a fragment family's signature digest -- this must
    # never be something a patch (or a hand-edited file) can slip past
    # validate_editor_doc's existing _fragment_reconciles check.
    families = tampered["fragmentPartitions"]["families"]
    if families:
        families[0]["signatureDigest"] = "sha256:" + "0" * 64
        with pytest.raises(ContractError):
            apply_patch_operations(
                tampered,
                [{"op": "replace", "binding": binding, "value": "second edit"}],
                expected_document_hash=document_hash(tampered),
            )


def test_patch_preserves_unknown_extensions_field_across_save():
    doc = _base_doc()
    doc = copy.deepcopy(doc)
    doc["extensions"] = {"x.vendor.note": {"nested": ["value", 1, True, None]}}
    policy = resolve_editor_policy(doc)
    binding = phase1a_bindings_for_doc(doc, policy)[0]
    updated = apply_patch_operations(
        doc,
        [{"op": "replace", "binding": binding, "value": "edited with extensions"}],
        expected_document_hash=document_hash(doc),
    )
    assert updated["extensions"] == {
        "x.vendor.note": {"nested": ["value", 1, True, None]}
    }


def test_stale_expected_document_hash_is_rejected_before_any_write():
    doc = _base_doc()
    policy = resolve_editor_policy(doc)
    binding = phase1a_bindings_for_doc(doc, policy)[0]
    with pytest.raises(StaleDocumentError):
        apply_patch_operations(
            doc,
            [{"op": "replace", "binding": binding, "value": "irrelevant"}],
            expected_document_hash="sha256:" + "0" * 64,
        )
    # The rejected call must not have mutated the caller's doc at all.
    assert document_hash(doc) == document_hash(_base_doc())


def test_before_hash_mismatch_within_a_batch_rejects_the_whole_batch():
    doc = _base_doc()
    policy = resolve_editor_policy(doc)
    bindings = phase1a_bindings_for_doc(doc, policy)
    binding_a, binding_b = bindings[0], bindings[1]
    base_hash = document_hash(doc)

    with pytest.raises(StaleDocumentError):
        apply_patch_operations(
            doc,
            [
                {"op": "replace", "binding": binding_a, "value": "ok value"},
                {
                    "op": "replace",
                    "binding": binding_b,
                    "value": "second value",
                    "beforeHash": "sha256:" + "f" * 64,
                },
            ],
            expected_document_hash=base_hash,
        )
    # binding_a must not have been applied either -- the whole batch is
    # atomic, not applied operation-by-operation.
    assert document_hash(doc) == base_hash
