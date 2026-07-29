from __future__ import annotations

from typing import Any, Literal, NotRequired, TypeAlias, TypedDict


JsonScalar: TypeAlias = str | int | float | bool | None
JsonValue: TypeAlias = JsonScalar | list["JsonValue"] | dict[str, "JsonValue"]
EditorState: TypeAlias = Literal[
    "verified",
    "validation-required",
    "verified-after-edit",
    "integrity-error",
]
SourceTraceStatus: TypeAlias = Literal["verified", "unverified"]


class SourceRecord(TypedDict):
    id: str
    fieldPath: str
    sourceExcerpt: str
    transform: Literal["copy", "dedupe", "merge", "summarize"]
    legacyTransform: str | None
    verified: bool
    qualifiers: list[str]
    missing: bool


class AssetRecord(TypedDict):
    id: str
    kind: Literal["image", "video", "audio", "poster", "captions"]
    url: str
    contentHash: str
    sizeBytes: int
    bundleId: str | None
    manifestRef: str | None
    sidecar: bool


class ChangedBinding(TypedDict):
    binding: str
    beforeHash: str
    afterHash: str


class EditorProvenance(TypedDict):
    state: EditorState
    browserCheck: Literal["pass", "warning", "error"] | None
    generatedAt: str | None
    generatedBy: str | None
    lastVerifiedAt: str | None
    lastVerifiedDocumentHash: str | None
    lastVerifiedArtifactHash: str | None
    editedAt: str | None
    editCount: int
    changedBindings: list[ChangedBinding]


class PolicyReference(TypedDict):
    id: str
    digest: str


class BoundText(TypedDict):
    value: str
    binding: str
    policyRef: str


class EditorComponent(TypedDict):
    id: str
    type: str
    binding: str
    policyRef: str
    data: dict[str, JsonValue]
    sourceRefs: list[str]


class EditorSlide(TypedDict):
    id: str
    semanticKey: str
    role: str
    layout: str
    title: BoundText
    subtitle: BoundText | None
    components: list[EditorComponent]
    notes: str
    sourceRefs: list[str]


class EditorFragmentMapping(TypedDict):
    ordinal: int
    slideId: str
    semanticKey: str
    componentId: str | None
    memberIds: list[str]


class EditorFragmentFamily(TypedDict):
    stage: Literal["source-density", "layout-retry"]
    familyKind: Literal["multi-component", "single-collection"]
    baseSlideId: str
    baseComponentId: str | None
    operations: list[
        Literal[
            "density-slide",
            "density-component",
            "retry-slide",
            "retry-component",
        ]
    ]
    roundNumber: int | None
    parentSignatureDigest: str | None
    inputMemberIds: list[str]
    partitions: list[list[str]]
    fragments: list[EditorFragmentMapping]
    signatureDigest: str


class EditorFragmentPartitions(TypedDict):
    version: Literal[1]
    policyRef: PolicyReference
    families: list[EditorFragmentFamily]


class EditorDoc(TypedDict):
    format: Literal["kingdee-slide"]
    schemaVersion: Literal[1]
    documentId: str
    revision: int
    documentHash: str
    staticSnapshotHash: str
    integrityHash: str
    runtimeVersion: str
    policyVersion: int
    brandContractDigest: str
    brandProfile: str
    scenario: Literal["standard", "meeting-report"]
    metadata: dict[str, JsonValue]
    policyRef: PolicyReference
    provenance: EditorProvenance
    fragmentPartitions: EditorFragmentPartitions
    sources: list[SourceRecord]
    slides: list[EditorSlide]
    assets: list[AssetRecord]
    extensions: dict[str, JsonValue]


class SnapshotComponent(TypedDict):
    id: str
    type: str


class SnapshotBinding(TypedDict):
    path: str
    policyRef: str
    value: JsonValue


class SnapshotDerived(TypedDict):
    path: str
    derivedFrom: str
    value: JsonValue


class SnapshotLocked(TypedDict):
    key: str
    text: str


class SnapshotAttribute(TypedDict):
    path: str
    name: str
    value: str


class SnapshotSlide(TypedDict):
    id: str
    role: str
    layout: str
    components: list[SnapshotComponent]
    bindings: list[SnapshotBinding]
    derived: list[SnapshotDerived]
    locked: list[SnapshotLocked]
    attributes: list[SnapshotAttribute]


class StaticSnapshot(TypedDict):
    contractVersion: Literal[1]
    slides: list[SnapshotSlide]


class EditorPolicy(TypedDict):
    schemaVersion: int
    policyVersion: int
    runtimeVersion: str
    brandProfile: str
    brandContractDigest: str
    scenario: str
    snapshotContractDigest: str
    policyRef: PolicyReference
    permissionLevels: list[str]
    allowedComponentTypes: list[str]
    allowedPolicyRefs: list[str]
    componentPolicyRefs: dict[str, str]
    slideTextPolicyRefs: dict[str, dict[str, str]]
    policyRules: dict[str, dict[str, str]]
    entryDigest: str


class Binding(TypedDict):
    path: str
    policyRef: NotRequired[str]
    value: NotRequired[JsonValue]


class PatchOperation(TypedDict):
    op: Literal["replace"]
    binding: str
    value: JsonValue
    beforeHash: NotRequired[str]


class EditPatchEnvelope(TypedDict):
    format: Literal["kingdee-slide-edit-patch"]
    schemaVersion: Literal[1]
    documentId: str
    baseDocumentHash: str
    baseStaticSnapshotHash: str
    baseArtifactHash: str
    baseRevision: int
    baseBundleId: str | None
    baseManifestHash: str | None
    baseBasename: str
    operations: list[PatchOperation]
    expectedResultDocumentHash: str | None


class ParsedStructuredDocument(TypedDict):
    document: EditorDoc
    snapshot: StaticSnapshot
    artifactHash: NotRequired[str]


class SourceReconciliationItem(TypedDict):
    binding: str
    outcome: Literal["matched", "missing", "mismatched", "ambiguous"]
    sourceRefs: list[str]
    sourceRecords: NotRequired[list[SourceRecord]]


class SourceReconciliationReport(TypedDict):
    scenario: str
    items: list[SourceReconciliationItem]
    allMatched: bool


class RevalidationResult(TypedDict):
    outcome: Literal[
        "verified_after_edit",
        "layout_checked_source_pending",
        "failed",
    ]
    report: NotRequired[dict[str, Any]]


__all__ = [
    "AssetRecord",
    "Binding",
    "EditPatchEnvelope",
    "EditorDoc",
    "EditorFragmentPartitions",
    "EditorPolicy",
    "EditorProvenance",
    "EditorState",
    "ParsedStructuredDocument",
    "PatchOperation",
    "RevalidationResult",
    "SourceReconciliationItem",
    "SourceReconciliationReport",
    "SourceRecord",
    "SourceTraceStatus",
    "StaticSnapshot",
]
