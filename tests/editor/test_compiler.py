from __future__ import annotations

import copy
import base64
import hashlib
import importlib
import json
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from kingdee_slide.errors import ContractError
from kingdee_slide.fragmentation import fragment_partitions_digest
from kingdee_slide.ir import Component
from kingdee_slide.media import canonical_bundle_id
from kingdee_slide.scenarios.meeting_report import (
    MEETING_REPORT_SCENARIO,
    normalize_meeting,
    plan_meeting,
)
from kingdee_slide.scenarios.standard import STANDARD_SCENARIO
from kingdee_slide.scenarios.standard.normalize import normalize_standard
from kingdee_slide.scenarios.standard.plan import plan_standard
from kingdee_slide.validation.ir import validate_deck_or_raise


ROOT = Path(__file__).resolve().parents[2]


def _compiler():
    return importlib.import_module("kingdee_slide.editor.compiler")


def _bindings():
    return importlib.import_module("kingdee_slide.editor.bindings")


def _validated_standard():
    raw = yaml.safe_load(
        (ROOT / "tests/fixtures/standard-identity-v1.yaml").read_text(encoding="utf-8")
    )
    model = normalize_standard(raw)
    return validate_deck_or_raise(
        plan_standard(model),
        scenario=STANDARD_SCENARIO,
        model=model,
    )


def _validated_meeting():
    raw = json.loads(
        (ROOT / "tests/fixtures/meeting-identity-v1.json").read_text(encoding="utf-8")
    )
    model = normalize_meeting(raw)
    return validate_deck_or_raise(
        plan_meeting(model),
        scenario=MEETING_REPORT_SCENARIO,
        model=model,
    )


@pytest.mark.parametrize("factory", [_validated_standard, _validated_meeting])
def test_compile_editor_doc_round_trips_identity_sources_and_fragments(factory):
    compiler = _compiler()
    validated = factory()

    doc = compiler.compile_editor_doc(validated, runtime_version="1.0.0")
    rebuilt = compiler.editor_doc_to_deck(doc)

    original = validated.deck
    assert rebuilt.deck_id == original.deck_id
    assert rebuilt.scenario == original.scenario
    assert rebuilt.slides == original.slides
    assert rebuilt.source_trace == original.source_trace
    assert rebuilt.identity_version == original.identity_version
    assert rebuilt.fragment_partitions == original.fragment_partitions
    assert rebuilt.metadata["brand_profile"] == original.metadata["brand_profile"]
    assert doc["sources"]
    assert doc["fragmentPartitions"]["version"] == 1
    assert doc["fragmentPartitions"]["policyRef"] == {
        "id": validated.deck.fragment_partitions.policy_ref.id,
        "digest": validated.deck.fragment_partitions.policy_ref.digest,
    }
    assert (
        fragment_partitions_digest(
            compiler.editor_doc_to_fragment_partitions(doc["fragmentPartitions"])
        )
        == fragment_partitions_digest(validated.deck.fragment_partitions)
    )
    assert doc["documentHash"].startswith("sha256:")
    assert doc["staticSnapshotHash"].startswith("sha256:")
    assert doc["integrityHash"].startswith("sha256:")


def test_fragment_wire_is_closed_camel_case_and_rejects_aliases():
    compiler = _compiler()
    validated = _validated_standard()
    wire = compiler.fragment_partitions_to_editor_doc(validated.deck)
    record = wire["families"][0]

    assert {
        "stage",
        "familyKind",
        "baseSlideId",
        "baseComponentId",
        "operations",
        "roundNumber",
        "parentSignatureDigest",
        "inputMemberIds",
        "partitions",
        "fragments",
        "signatureDigest",
    } == set(record)

    bad = copy.deepcopy(wire)
    bad["families"][0]["base_slide_id"] = bad["families"][0].pop("baseSlideId")
    with pytest.raises(ContractError, match="unknown|missing|closed|field"):
        compiler.editor_doc_to_fragment_partitions(bad)


def test_source_trace_wire_round_trip_is_exact_and_closed():
    compiler = _compiler()
    trace = _validated_standard().deck.source_trace[0]
    wire = compiler.source_trace_to_editor_doc(trace)

    assert compiler.editor_doc_to_source_trace(wire) == trace
    bad = dict(wire)
    bad["field_path"] = bad.pop("fieldPath")
    with pytest.raises(ContractError, match="unknown|missing|closed|field"):
        compiler.editor_doc_to_source_trace(bad)


def test_binding_parser_and_enumerator_use_unique_business_order():
    bindings = _bindings()
    doc = _compiler().compile_editor_doc(
        _validated_standard(),
        runtime_version="1.0.0",
    )

    assert bindings.parse_binding("slide-metrics.title") == {
        "path": "slide-metrics.title"
    }
    values = bindings.bindings_for_doc(doc)
    paths = [binding["path"] for binding in values]
    assert paths == list(dict.fromkeys(paths))
    assert paths[0].endswith(".title")

    with pytest.raises(ContractError, match="binding"):
        bindings.parse_binding(" bad binding ")


def test_editor_doc_to_deck_never_calls_planner_retry_or_split(monkeypatch):
    compiler = _compiler()
    doc = compiler.compile_editor_doc(
        _validated_standard(),
        runtime_version="1.0.0",
    )

    def forbidden(*_args, **_kwargs):
        raise AssertionError("round trip called a planner/retry/split path")

    for module_name, names in {
        "kingdee_slide.scenarios.standard.plan": ("plan_standard",),
        "kingdee_slide.scenarios.meeting_report": ("plan_meeting",),
        "kingdee_slide.pipeline": (
            "_retry_layout",
            "_split_slide",
            "_split_single_component_slide",
        ),
    }.items():
        module = importlib.import_module(module_name)
        for name in names:
            monkeypatch.setattr(module, name, forbidden)

    assert compiler.editor_doc_to_deck(doc).deck_id == doc["documentId"]


def test_structured_component_admission_has_stable_simple_table_code():
    with pytest.raises(
        ContractError,
        match="structured_simple_table_unsupported",
    ):
        _compiler().assert_structured_component_admission(["simple-table"])


@pytest.mark.parametrize(
    "mutate",
    [
        lambda manifest, _metadata: manifest.__setitem__("unknown", True),
        lambda manifest, _metadata: manifest["assets"][0].__setitem__(
            "role", "unknown"
        ),
        lambda manifest, _metadata: manifest["assets"][0].__setitem__(
            "role", []
        ),
        lambda manifest, _metadata: manifest["assets"][0].__setitem__(
            "path", []
        ),
        lambda manifest, _metadata: manifest["assets"][0].__setitem__(
            "mime_type", []
        ),
        lambda manifest, _metadata: manifest["assets"][0].__setitem__(
            "byte_size", True
        ),
        lambda manifest, _metadata: manifest["assets"][0].__setitem__(
            "sha256", []
        ),
        lambda manifest, _metadata: manifest["assets"][0].__setitem__(
            "source_name", []
        ),
        lambda manifest, _metadata: manifest.__setitem__("bundle_id", []),
        lambda manifest, _metadata: manifest.__setitem__("deck_file", []),
        lambda manifest, _metadata: manifest.__setitem__(
            "schema_version", []
        ),
        lambda manifest, _metadata: manifest.__setitem__(
            "inline_image_max_bytes", True
        ),
        lambda _manifest, metadata: metadata.__setitem__(
            "media_bundle_id", "b-bbbbbbbbbbbb"
        ),
        lambda _manifest, _metadata: None,
    ],
)
def test_compile_rejects_forged_private_media_manifest_authority(mutate):
    base = _validated_standard()
    digest = "a" * 64
    manifest_core = {
        "schema_version": "1.0",
        "deck_file": "deck.html",
        "inline_image_max_bytes": 512 * 1024,
        "assets": [
            {
                "role": "video",
                "path": f"videos/{digest}.mp4",
                "mime_type": "video/mp4",
                "byte_size": 24,
                "sha256": digest,
                "source_name": "forged.mp4",
            }
        ],
    }
    bundle_id = canonical_bundle_id(manifest_core)
    manifest = {**manifest_core, "bundle_id": bundle_id}
    metadata = {
        **base.deck.metadata,
        "media_manifest": f"./deck.assets/{bundle_id}/media-manifest.json",
        "media_bundle_id": bundle_id,
        "media_deck_file": "deck.html",
        "_editor_media_manifest": manifest,
    }
    mutate(manifest, metadata)
    forged_deck = replace(base.deck, metadata=metadata)
    forged = validate_deck_or_raise(
        forged_deck,
        scenario=STANDARD_SCENARIO,
        model=None,
    )

    with pytest.raises(
        ContractError,
        match="manifest|sidecar|asset|authority|metadata|unknown",
    ):
        _compiler().compile_editor_doc(forged, runtime_version="1.0.0")


def test_compile_rejects_noncanonical_builder_manifest_drift():
    base = _validated_standard()
    path_digest = "a" * 64
    declared_digest = "b" * 64
    bundle_id = "b-aaaaaaaaaaaa"
    media_url = f"./deck.assets/{bundle_id}/videos/{path_digest}.mp4"
    slides = list(base.deck.slides)
    slide_index = next(
        index for index, slide in enumerate(slides) if slide.id == "slide-actions"
    )
    slide = slides[slide_index]
    components = list(slide.components)
    components[0] = Component(
        id=components[0].id,
        kind="video",
        data={"src": media_url, "alt": "产品演示"},
        source_refs=components[0].source_refs,
    )
    slides[slide_index] = replace(slide, components=tuple(components))
    manifest = {
        "schema_version": "1.0",
        "deck_file": "deck.html",
        "inline_image_max_bytes": 512 * 1024,
        "assets": [
            {
                "role": "video",
                "path": f"videos/{path_digest}.mp4",
                "mime_type": "video/webm",
                "byte_size": 24,
                "sha256": declared_digest,
                "source_name": "../forged.mp4",
            }
        ],
        "bundle_id": bundle_id,
    }
    validated = validate_deck_or_raise(
        replace(
            base.deck,
            slides=tuple(slides),
            metadata={
                **base.deck.metadata,
                "media_manifest": (
                    f"./deck.assets/{bundle_id}/media-manifest.json"
                ),
                "media_bundle_id": bundle_id,
                "media_deck_file": "deck.html",
                "_editor_media_manifest": manifest,
            },
        ),
        scenario=STANDARD_SCENARIO,
        model=None,
    )

    with pytest.raises(
        ContractError,
        match="canonical|bundle|manifest|digest|MIME|source",
    ):
        _compiler().compile_editor_doc(
            validated,
            runtime_version="1.0.0",
        )


@pytest.mark.parametrize("drift", ["uppercase-extension", "nul-source-name"])
def test_compile_rejects_sidecar_values_not_emitted_by_builder(drift):
    base = _validated_standard()
    digest = "a" * 64
    extension = "MP4" if drift == "uppercase-extension" else "mp4"
    source_name = "demo\x00.mp4" if drift == "nul-source-name" else "demo.mp4"
    manifest_core = {
        "schema_version": "1.0",
        "deck_file": "deck.html",
        "inline_image_max_bytes": 512 * 1024,
        "assets": [
            {
                "role": "video",
                "path": f"videos/{digest}.{extension}",
                "mime_type": "video/mp4",
                "byte_size": 24,
                "sha256": digest,
                "source_name": source_name,
            }
        ],
    }
    bundle_id = canonical_bundle_id(manifest_core)
    media_url = f"./deck.assets/{bundle_id}/videos/{digest}.{extension}"
    slides = list(base.deck.slides)
    slide_index = next(
        index for index, slide in enumerate(slides) if slide.id == "slide-actions"
    )
    slide = slides[slide_index]
    components = list(slide.components)
    components[0] = Component(
        id=components[0].id,
        kind="video",
        data={"src": media_url, "alt": "产品演示"},
        source_refs=components[0].source_refs,
    )
    slides[slide_index] = replace(slide, components=tuple(components))
    validated = validate_deck_or_raise(
        replace(
            base.deck,
            slides=tuple(slides),
            metadata={
                **base.deck.metadata,
                "media_manifest": (
                    f"./deck.assets/{bundle_id}/media-manifest.json"
                ),
                "media_bundle_id": bundle_id,
                "media_deck_file": "deck.html",
                "_editor_media_manifest": {
                    **manifest_core,
                    "bundle_id": bundle_id,
                },
            },
        ),
        scenario=STANDARD_SCENARIO,
        model=None,
    )

    with pytest.raises(ContractError, match="canonical|extension|manifest"):
        _compiler().compile_editor_doc(
            validated,
            runtime_version="1.0.0",
        )


def test_compile_accepts_exact_sidecar_manifest_used_by_component():
    base = _validated_standard()
    digest = "a" * 64
    manifest_core = {
        "schema_version": "1.0",
        "deck_file": "deck.html",
        "inline_image_max_bytes": 512 * 1024,
        "assets": [
            {
                "role": "video",
                "path": f"videos/{digest}.mp4",
                "mime_type": "video/mp4",
                "byte_size": 24,
                "sha256": digest,
                "source_name": "demo.mp4",
            }
        ],
    }
    bundle_id = canonical_bundle_id(manifest_core)
    media_url = f"./deck.assets/{bundle_id}/videos/{digest}.mp4"
    slides = list(base.deck.slides)
    slide_index = next(
        index for index, slide in enumerate(slides) if slide.id == "slide-actions"
    )
    slide = slides[slide_index]
    components = list(slide.components)
    components[0] = Component(
        id=components[0].id,
        kind="video",
        data={"src": media_url, "alt": "产品演示"},
        source_refs=components[0].source_refs,
    )
    slides[slide_index] = replace(slide, components=tuple(components))
    manifest = {**manifest_core, "bundle_id": bundle_id}
    deck = replace(
        base.deck,
        slides=tuple(slides),
        metadata={
            **base.deck.metadata,
            "media_manifest": (
                f"./deck.assets/{bundle_id}/media-manifest.json"
            ),
            "media_bundle_id": bundle_id,
            "media_deck_file": "deck.html",
            "_editor_media_manifest": manifest,
        },
    )
    validated = validate_deck_or_raise(
        deck,
        scenario=STANDARD_SCENARIO,
        model=None,
    )

    doc = _compiler().compile_editor_doc(
        validated,
        runtime_version="1.0.0",
    )

    assert doc["assets"] == [
        {
            "id": "asset-video-aaaaaaaaaaaa",
            "kind": "video",
            "url": media_url,
            "contentHash": "sha256:" + digest,
            "sizeBytes": 24,
            "bundleId": bundle_id,
            "manifestRef": (
                f"./deck.assets/{bundle_id}/media-manifest.json"
            ),
            "sidecar": True,
        }
    ]


def test_compile_rejects_sidecar_component_without_private_handoff():
    base = _validated_standard()
    bundle_id = "b-aaaaaaaaaaaa"
    digest = "a" * 64
    media_url = f"./deck.assets/{bundle_id}/videos/{digest}.mp4"
    slides = list(base.deck.slides)
    slide_index = next(
        index for index, slide in enumerate(slides) if slide.id == "slide-actions"
    )
    slide = slides[slide_index]
    components = list(slide.components)
    components[0] = Component(
        id=components[0].id,
        kind="video",
        data={"src": media_url, "alt": "产品演示"},
        source_refs=components[0].source_refs,
    )
    slides[slide_index] = replace(slide, components=tuple(components))
    deck = replace(
        base.deck,
        slides=tuple(slides),
        metadata={
            **base.deck.metadata,
            "media_manifest": (
                f"./deck.assets/{bundle_id}/media-manifest.json"
            ),
            "media_bundle_id": bundle_id,
            "media_deck_file": "deck.html",
        },
    )
    validated = validate_deck_or_raise(
        deck,
        scenario=STANDARD_SCENARIO,
        model=None,
    )

    with pytest.raises(ContractError, match="private|handoff|authority"):
        _compiler().compile_editor_doc(
            validated,
            runtime_version="1.0.0",
        )


def test_compile_maps_inline_image_hash_and_decoded_size_exactly():
    base = _validated_standard()
    payload = (
        ROOT
        / "assets/brand/group-standard-2024/icons/dark/light-analytics.png"
    ).read_bytes()
    source = (
        "data:image/png;base64,"
        + base64.b64encode(payload).decode("ascii")
    )
    slides = list(base.deck.slides)
    slide_index = next(
        index for index, slide in enumerate(slides) if slide.id == "slide-actions"
    )
    slide = slides[slide_index]
    components = list(slide.components)
    components[0] = Component(
        id=components[0].id,
        kind="image",
        data={"src": source, "alt": "内联图片"},
        source_refs=components[0].source_refs,
    )
    slides[slide_index] = replace(slide, components=tuple(components))
    validated = validate_deck_or_raise(
        replace(base.deck, slides=tuple(slides)),
        scenario=STANDARD_SCENARIO,
        model=None,
    )

    doc = _compiler().compile_editor_doc(
        validated,
        runtime_version="1.0.0",
    )

    assert doc["assets"] == [
        {
            "id": "asset-image-" + hashlib.sha256(payload).hexdigest()[:12],
            "kind": "image",
            "url": source,
            "contentHash": "sha256:" + hashlib.sha256(payload).hexdigest(),
            "sizeBytes": len(payload),
            "bundleId": None,
            "manifestRef": None,
            "sidecar": False,
        }
    ]


def test_compile_maps_video_poster_sidecars_and_inline_captions_exactly():
    base = _validated_standard()
    video_digest = "a" * 64
    poster_digest = "b" * 64
    manifest_core = {
        "schema_version": "1.0",
        "deck_file": "deck.html",
        "inline_image_max_bytes": 512 * 1024,
        "assets": [
            {
                "role": "video",
                "path": f"videos/{video_digest}.mp4",
                "mime_type": "video/mp4",
                "byte_size": 24,
                "sha256": video_digest,
                "source_name": "demo.mp4",
            },
            {
                "role": "poster",
                "path": f"posters/{poster_digest}.png",
                "mime_type": "image/png",
                "byte_size": 12,
                "sha256": poster_digest,
                "source_name": "poster.png",
            },
        ],
    }
    bundle_id = canonical_bundle_id(manifest_core)
    base_path = f"./deck.assets/{bundle_id}"
    video_url = f"{base_path}/videos/{video_digest}.mp4"
    poster_url = f"{base_path}/posters/{poster_digest}.png"
    captions = (
        "data:text/vtt;base64,"
        "V0VCVlRUCgowMDowMC4wMDAgLS0+IDAwOjAxLjAwMApDYXB0aW9uCg=="
    )
    slides = list(base.deck.slides)
    slide_index = next(
        index for index, slide in enumerate(slides) if slide.id == "slide-actions"
    )
    slide = slides[slide_index]
    components = list(slide.components)
    components[0] = Component(
        id=components[0].id,
        kind="video",
        data={
            "src": video_url,
            "poster": poster_url,
            "captions": captions,
            "alt": "产品演示",
        },
        source_refs=components[0].source_refs,
    )
    slides[slide_index] = replace(slide, components=tuple(components))
    manifest = {**manifest_core, "bundle_id": bundle_id}
    validated = validate_deck_or_raise(
        replace(
            base.deck,
            slides=tuple(slides),
            metadata={
                **base.deck.metadata,
                "media_manifest": (
                    f"./deck.assets/{bundle_id}/media-manifest.json"
                ),
                "media_bundle_id": bundle_id,
                "media_deck_file": "deck.html",
                "_editor_media_manifest": manifest,
            },
        ),
        scenario=STANDARD_SCENARIO,
        model=None,
    )

    doc = _compiler().compile_editor_doc(
        validated,
        runtime_version="1.0.0",
    )

    assert [(asset["kind"], asset["sidecar"]) for asset in doc["assets"]] == [
        ("video", True),
        ("poster", True),
        ("captions", False),
    ]
