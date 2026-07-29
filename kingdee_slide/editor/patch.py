"""Task 7: Agent-facing optimistic-concurrency patch application.

apply_patch_operations is the programmatic (non-browser) counterpart to
the Task 6B browser write transaction: an Agent supplies a small batch of
`{"op": "replace", "binding": ..., "value": ...}` operations plus the
`documentHash` it last read (`expected_document_hash`), and either gets
back a new, fully re-hashed EditorDoc, or a StaleDocumentError if some
other writer's change landed first. It never mutates its input and never
returns a half-applied document: every operation is validated against
the full Phase 1A eligibility set before *any* value is written, and the
hash triple is only ever recomputed once, at the very end, from a single
internal working copy.
"""

from __future__ import annotations

import copy
import unicodedata
from collections.abc import Mapping, Sequence
from typing import Any

from kingdee_slide.canonical_json import canonical_json_bytes
from kingdee_slide.errors import ContractError, StaleDocumentError

from .bindings import parse_binding, phase1a_bindings_for_doc
from .compiler import static_snapshot_for_doc
from .hashes import document_hash, integrity_hash, static_snapshot_hash
from .policy import resolve_editor_policy
from .schema import validate_editor_doc
from .types import EditorDoc, JsonValue, PatchOperation


def _canonical_sha256(value: JsonValue) -> str:
    import hashlib

    return "sha256:" + hashlib.sha256(
        canonical_json_bytes({"value": value})
    ).hexdigest()


def _normalize_text_value(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    return unicodedata.normalize(
        "NFC", value.replace("\r\n", "\n").replace("\r", "\n")
    )


def _find_slide_field_owner(
    doc: dict[str, Any], binding: str
) -> tuple[dict[str, Any], str] | None:
    if binding.startswith("metadata."):
        field = binding[len("metadata."):]
        return doc["metadata"], field
    for slide in doc["slides"]:
        title = slide["title"]
        if isinstance(title, Mapping) and title.get("binding") == binding:
            return title, "value"
        subtitle = slide["subtitle"]
        if isinstance(subtitle, Mapping) and subtitle.get("binding") == binding:
            return subtitle, "value"
    return None


def _find_component_leaf_owner(
    doc: dict[str, Any], binding: str
) -> tuple[dict[str, Any], str] | None:
    for slide in doc["slides"]:
        for component in slide["components"]:
            component_binding = component["binding"]
            if not binding.startswith(component_binding + "."):
                continue
            suffix = binding[len(component_binding) + 1 :]
            parts = suffix.split(".")
            data = component["data"]
            if parts[0] == "items" and len(parts) == 3:
                item_id, field = parts[1], parts[2]
                for item in data.get("items", []):
                    if isinstance(item, Mapping) and item.get("id") == item_id:
                        return item, field
                return None
            if len(parts) == 1 and parts[0] in data:
                return data, parts[0]
            return None
    return None


def _write_binding_value(doc: dict[str, Any], binding: str, value: Any) -> Any:
    """Locate the exact single field `binding` addresses inside `doc` and
    overwrite it in place, returning the field's prior value. Raises
    ContractError if `binding` does not resolve to exactly one existing
    field -- a patch operation must never silently no-op or fan out."""

    owner = _find_slide_field_owner(doc, binding) or _find_component_leaf_owner(
        doc, binding
    )
    if owner is None:
        raise ContractError(f"patch binding does not resolve: {binding}")
    container, field = owner
    # Most bindings' fields already exist in the container (eligibility
    # is already gated by phase1a_bindings_for_doc upstream); chart
    # items' `display` field is the one deliberate exception -- it may
    # be absent (computed-default display text), and writing it here
    # materializes an explicit override without ever touching the
    # item's raw numeric `value`.
    previous = container.get(field)
    container[field] = value
    return previous


def apply_patch_operations(
    doc: EditorDoc,
    operations: Sequence[PatchOperation],
    *,
    expected_document_hash: str,
) -> EditorDoc:
    if not isinstance(doc, Mapping):
        raise ContractError("apply_patch_operations requires an EditorDoc object")
    if not isinstance(expected_document_hash, str) or not expected_document_hash:
        raise ContractError("expected_document_hash must be a non-empty string")
    if not isinstance(operations, Sequence) or isinstance(operations, (str, bytes)):
        raise ContractError("operations must be a sequence of PatchOperation")
    if not operations:
        raise ContractError("apply_patch_operations requires at least one operation")

    validated_doc = validate_editor_doc(doc)
    current_hash = document_hash(validated_doc)
    if current_hash != expected_document_hash:
        raise StaleDocumentError(
            "stale_document: expected_document_hash does not match the "
            "current document; re-read the document and retry"
        )

    policy = resolve_editor_policy(validated_doc)
    eligible = frozenset(phase1a_bindings_for_doc(validated_doc, policy))

    normalized_ops: list[tuple[str, Any, str | None]] = []
    seen_bindings: set[str] = set()
    for index, operation in enumerate(operations):
        if not isinstance(operation, Mapping):
            raise ContractError(f"operations[{index}] must be an object")
        if operation.get("op") != "replace":
            raise ContractError(
                f"operations[{index}].op must be \"replace\""
            )
        binding = parse_binding(operation.get("binding", ""))["path"]
        if binding not in eligible:
            raise ContractError(
                f"operations[{index}].binding is not Phase 1A editable: {binding}"
            )
        if binding in seen_bindings:
            raise ContractError(
                f"operations[{index}].binding is patched more than once: {binding}"
            )
        seen_bindings.add(binding)
        value = _normalize_text_value(operation.get("value"))
        before_hash = operation.get("beforeHash")
        if before_hash is not None and not isinstance(before_hash, str):
            raise ContractError(f"operations[{index}].beforeHash must be text")
        normalized_ops.append((binding, value, before_hash))

    # Apply every operation to a private working copy only; on any
    # failure below, the caller's original `doc` and the working copy are
    # both discarded, so a rejected patch can never be half-applied.
    working = copy.deepcopy(dict(validated_doc))
    changed_bindings: list[dict[str, str]] = []
    for binding, value, before_hash in normalized_ops:
        previous = _write_binding_value(working, binding, value)
        previous_hash = _canonical_sha256(previous)
        if before_hash is not None and before_hash != previous_hash:
            raise StaleDocumentError(
                f"stale_document: beforeHash for {binding} no longer matches "
                "the current value; re-read the document and retry"
            )
        if previous != value:
            changed_bindings.append(
                {
                    "binding": binding,
                    "beforeHash": previous_hash,
                    "afterHash": _canonical_sha256(value),
                }
            )

    provenance = dict(working["provenance"])
    # provenance.changedBindings is the *current net diff from the last
    # verified baseline*, keyed by binding path (the schema forbids
    # duplicate binding entries) -- not a chronological edit log. A
    # binding edited twice keeps its original beforeHash and only its
    # afterHash advances; a binding edited back to its original baseline
    # value drops out of the list entirely. editCount is the separate,
    # cumulative count of operations that changed something, which does
    # not decrease even if a later patch nets a binding back to baseline.
    existing_by_binding = {
        item["binding"]: item for item in provenance.get("changedBindings", [])
    }
    for change in changed_bindings:
        binding = change["binding"]
        baseline_before_hash = existing_by_binding.get(binding, change)["beforeHash"]
        if change["afterHash"] == baseline_before_hash:
            existing_by_binding.pop(binding, None)
        else:
            existing_by_binding[binding] = {
                "binding": binding,
                "beforeHash": baseline_before_hash,
                "afterHash": change["afterHash"],
            }
    provenance["state"] = "validation-required"
    provenance["editCount"] = provenance.get("editCount", 0) + len(changed_bindings)
    provenance["changedBindings"] = list(existing_by_binding.values())
    working["provenance"] = provenance
    working["revision"] = working["revision"] + 1

    new_document_hash = document_hash(working)
    new_snapshot_hash = static_snapshot_hash(static_snapshot_for_doc(working))
    working["documentHash"] = new_document_hash
    working["staticSnapshotHash"] = new_snapshot_hash
    working["integrityHash"] = integrity_hash(
        document_hash_value=new_document_hash,
        snapshot_hash_value=new_snapshot_hash,
        editor_state="validation-required",
        source_trace_status="unverified",
        policy_version=working["policyVersion"],
        runtime_version=working["runtimeVersion"],
        brand_contract_digest=working["brandContractDigest"],
        provenance=provenance,
    )
    return validate_editor_doc(working)


__all__ = ["apply_patch_operations"]
