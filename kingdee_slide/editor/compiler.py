from __future__ import annotations

import base64
import binascii
import copy
import hashlib
import re
import unicodedata
from collections.abc import Iterable, Mapping
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import unquote_to_bytes
from urllib.parse import quote

from kingdee_slide.brand.contract import brand_contract_digest, resolve_brand
from kingdee_slide.errors import ContractError
from kingdee_slide.fragmentation import (
    FragmentPartitions as IRFragmentPartitions,
)
from kingdee_slide.ir import (
    Component,
    KingdeeDeck,
    Slide,
    SourceTrace,
    validate_structured_identity,
)
from kingdee_slide.media import (
    BUNDLE_RE,
    IMAGE_TYPES,
    INLINE_IMAGE_MAX_BYTES,
    MEDIA_SCHEMA_VERSION,
    ROLE_DIRECTORIES,
    VIDEO_TYPES,
    canonical_bundle_id,
)
from kingdee_slide.validation.ir import ValidatedDeck
from kingdee_slide.validation.structure import effective_layout

from .bindings import bindings_for_doc
from .hashes import document_hash, integrity_hash, static_snapshot_hash
from .policy import load_editor_policy_registry
from .schema import validate_editor_doc
from .types import (
    AssetRecord,
    EditorDoc,
    EditorFragmentPartitions,
    EditorPolicy,
    EditorProvenance,
    SourceRecord,
    StaticSnapshot,
)


_METADATA_FIELDS = (
    "title",
    "subtitle",
    "speaker",
    "department",
    "meeting_group",
    "edition",
    "date_location",
    "year",
    "classification",
    "_classification_source",
)
_SOURCE_KEYS = frozenset(
    {
        "id",
        "fieldPath",
        "sourceExcerpt",
        "transform",
        "legacyTransform",
        "verified",
        "qualifiers",
        "missing",
    }
)
_FRAGMENT_KEYS = frozenset(
    {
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
    }
)
_MAPPING_KEYS = frozenset(
    {"ordinal", "slideId", "semanticKey", "componentId", "memberIds"}
)


def _closed(value: Any, keys: frozenset[str], path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ContractError(f"{path} must be an object")
    missing = keys - set(value)
    unknown = set(value) - keys
    if missing:
        raise ContractError(f"{path} missing field: {sorted(missing)[0]}")
    if unknown:
        raise ContractError(f"{path} unknown field: {sorted(unknown)[0]}")
    return value


def assert_structured_component_admission(
    component_kinds: Iterable[str],
) -> None:
    for kind in component_kinds:
        if kind == "simple-table":
            raise ContractError(
                "structured_simple_table_unsupported: simple-table is not "
                "admitted by EditorDoc v1"
            )


def source_trace_to_editor_doc(trace: SourceTrace) -> SourceRecord:
    if type(trace) is not SourceTrace:
        raise ContractError("source trace compiler requires exact SourceTrace")
    return {
        "id": trace.id,
        "fieldPath": trace.field_path,
        "sourceExcerpt": trace.source_excerpt,
        "transform": trace.transform,
        "legacyTransform": trace.legacy_transform,
        "verified": trace.verified,
        "qualifiers": list(trace.qualifiers),
        "missing": trace.missing,
    }


def editor_doc_to_source_trace(record: SourceRecord) -> SourceTrace:
    value = _closed(record, _SOURCE_KEYS, "source")
    if type(value["verified"]) is not bool or type(value["missing"]) is not bool:
        raise ContractError("source verified/missing must be exact booleans")
    qualifiers = value["qualifiers"]
    if not isinstance(qualifiers, list) or any(
        type(item) is not str for item in qualifiers
    ):
        raise ContractError("source qualifiers must be an array of strings")
    return SourceTrace(
        id=value["id"],
        field_path=value["fieldPath"],
        source_excerpt=value["sourceExcerpt"],
        transform=value["transform"],
        legacy_transform=value["legacyTransform"],
        verified=value["verified"],
        qualifiers=tuple(qualifiers),
        missing=value["missing"],
    )


def fragment_partitions_to_editor_doc(
    deck: KingdeeDeck,
) -> EditorFragmentPartitions:
    if type(deck) is not KingdeeDeck:
        raise ContractError("fragment compiler requires exact KingdeeDeck")
    value = deck.fragment_partitions
    if not isinstance(value, IRFragmentPartitions):
        raise ContractError("identity-v1 deck requires fragmentPartitions")
    value.__post_init__()
    return {
        "version": value.version,
        "policyRef": {
            "id": value.policy_ref.id,
            "digest": value.policy_ref.digest,
        },
        "families": [
            {
                "stage": record.stage,
                "familyKind": record.family_kind,
                "baseSlideId": record.base_slide_id,
                "baseComponentId": record.base_component_id,
                "operations": list(record.operations),
                "roundNumber": record.round_number,
                "parentSignatureDigest": record.parent_signature_digest,
                "inputMemberIds": list(record.input_member_ids),
                "partitions": [list(partition) for partition in record.partitions],
                "fragments": [
                    {
                        "ordinal": fragment.ordinal,
                        "slideId": fragment.slide_id,
                        "semanticKey": fragment.semantic_key,
                        "componentId": fragment.component_id,
                        "memberIds": list(fragment.member_ids),
                    }
                    for fragment in record.fragments
                ],
                "signatureDigest": record.signature_digest,
            }
            for record in value.families
        ],
    }


def editor_doc_to_fragment_partitions(
    value: EditorFragmentPartitions,
) -> IRFragmentPartitions:
    root = _closed(
        value,
        frozenset({"version", "policyRef", "families"}),
        "fragmentPartitions",
    )
    policy = _closed(
        root["policyRef"],
        frozenset({"id", "digest"}),
        "fragmentPartitions.policyRef",
    )
    families = root["families"]
    if not isinstance(families, list):
        raise ContractError("fragmentPartitions.families must be an array")
    ir_families: list[dict[str, Any]] = []
    for record_index, raw_record in enumerate(families):
        path = f"fragmentPartitions.families[{record_index}]"
        record = _closed(raw_record, _FRAGMENT_KEYS, path)
        fragments = record["fragments"]
        if not isinstance(fragments, list):
            raise ContractError(f"{path}.fragments must be an array")
        ir_fragments: list[dict[str, Any]] = []
        for fragment_index, raw_fragment in enumerate(fragments):
            fragment = _closed(
                raw_fragment,
                _MAPPING_KEYS,
                f"{path}.fragments[{fragment_index}]",
            )
            ir_fragments.append(
                {
                    "ordinal": fragment["ordinal"],
                    "slide_id": fragment["slideId"],
                    "semantic_key": fragment["semanticKey"],
                    "component_id": fragment["componentId"],
                    "member_ids": fragment["memberIds"],
                }
            )
        ir_families.append(
            {
                "stage": record["stage"],
                "family_kind": record["familyKind"],
                "base_slide_id": record["baseSlideId"],
                "base_component_id": record["baseComponentId"],
                "operations": record["operations"],
                "round_number": record["roundNumber"],
                "parent_signature_digest": record["parentSignatureDigest"],
                "input_member_ids": record["inputMemberIds"],
                "partitions": record["partitions"],
                "fragments": ir_fragments,
                "signature_digest": record["signatureDigest"],
            }
        )
    return IRFragmentPartitions.from_ir_dict(
        {
            "version": root["version"],
            "policy_ref": {"id": policy["id"], "digest": policy["digest"]},
            "families": ir_families,
        }
    )


def _policy_for(
    *,
    runtime_version: str,
    brand_profile: str,
    scenario: str,
) -> EditorPolicy:
    digest = brand_contract_digest(brand_profile)
    matches = [
        entry
        for entry in load_editor_policy_registry()["entries"]
        if entry["schemaVersion"] == 1
        and entry["policyVersion"] == 1
        and entry["runtimeVersion"] == runtime_version
        and entry["brandProfile"] == brand_profile
        and entry["brandContractDigest"] == digest
        and entry["scenario"] == scenario
    ]
    if len(matches) != 1:
        raise ContractError(
            "unsupported schema/policy/runtime/brand/scenario tuple"
        )
    return copy.deepcopy(matches[0])


def _decode_data_url(value: str) -> bytes:
    try:
        header, payload = value.split(",", 1)
        if ";base64" in header.lower():
            return base64.b64decode(payload, validate=True)
        return unquote_to_bytes(payload)
    except (ValueError, binascii.Error) as exc:
        raise ContractError("invalid inline asset data URL") from exc


def _asset_id(kind: str, digest: str) -> str:
    return f"asset-{kind}-{digest[7:19]}"


def _inline_asset(url: str, kind: str) -> AssetRecord:
    payload = _decode_data_url(url)
    digest = "sha256:" + hashlib.sha256(payload).hexdigest()
    return {
        "id": _asset_id(kind, digest),
        "kind": kind,
        "url": url,
        "contentHash": digest,
        "sizeBytes": len(payload),
        "bundleId": None,
        "manifestRef": None,
        "sidecar": False,
    }


def _sidecar_assets(deck: KingdeeDeck) -> dict[tuple[str, str], AssetRecord]:
    raw = deck.metadata.get("_editor_media_manifest")
    if raw is None:
        if any(
            key in deck.metadata
            for key in ("media_manifest", "media_bundle_id", "media_deck_file")
        ):
            raise ContractError(
                "sidecar media metadata requires _editor_media_manifest authority"
            )
        return {}
    root = _closed(
        raw,
        frozenset(
            {
                "schema_version",
                "deck_file",
                "inline_image_max_bytes",
                "assets",
                "bundle_id",
            }
        ),
        "_editor_media_manifest",
    )
    if (
        type(root["schema_version"]) is not type(MEDIA_SCHEMA_VERSION)
        or root["schema_version"] != MEDIA_SCHEMA_VERSION
    ):
        raise ContractError("_editor_media_manifest schema_version mismatch")
    if (
        type(root["inline_image_max_bytes"]) is not int
        or root["inline_image_max_bytes"] != INLINE_IMAGE_MAX_BYTES
    ):
        raise ContractError("_editor_media_manifest inline threshold mismatch")
    if not isinstance(root["assets"], list):
        raise ContractError("_editor_media_manifest assets must be an array")
    if (
        type(root["bundle_id"]) is not str
        or not BUNDLE_RE.fullmatch(root["bundle_id"])
        or type(root["deck_file"]) is not str
        or PurePosixPath(root["deck_file"]).name != root["deck_file"]
    ):
        raise ContractError("_editor_media_manifest root metadata is invalid")
    bundle_id = deck.metadata.get("media_bundle_id")
    manifest_ref = deck.metadata.get("media_manifest")
    deck_file = deck.metadata.get("media_deck_file")
    if (
        not isinstance(bundle_id, str)
        or not isinstance(manifest_ref, str)
        or not isinstance(deck_file, str)
    ):
        raise ContractError("sidecar media metadata is incomplete")
    if root["bundle_id"] != bundle_id or root["deck_file"] != deck_file:
        raise ContractError("_editor_media_manifest root metadata mismatch")
    sidecar_name = quote(
        f"{PurePosixPath(deck_file).stem}.assets",
        safe=".-_",
    )
    expected_manifest = f"./{sidecar_name}/{bundle_id}/media-manifest.json"
    if manifest_ref != expected_manifest:
        raise ContractError("sidecar manifest reference does not match package root")
    result: dict[tuple[str, str], AssetRecord] = {}
    manifest_base = manifest_ref.rsplit("/", 1)[0]
    seen_paths: set[str] = set()
    seen_role_hashes: set[tuple[str, str]] = set()
    for index, raw_entry in enumerate(root["assets"]):
        entry = _closed(
            raw_entry,
            frozenset(
                {
                    "role",
                    "path",
                    "mime_type",
                    "byte_size",
                    "sha256",
                    "source_name",
                }
            ),
            f"_editor_media_manifest.assets[{index}]",
        )
        role = entry["role"]
        if type(role) is not str or role not in ROLE_DIRECTORIES:
            raise ContractError(f"unknown sidecar asset role: {role}")
        relative_path = entry["path"]
        if not isinstance(relative_path, str) or not relative_path:
            raise ContractError("sidecar manifest path must be text")
        relative = PurePosixPath(relative_path)
        if (
            relative.is_absolute()
            or ".." in relative.parts
            or "." in relative.parts
            or len(relative.parts) != 2
            or relative.parts[0] != ROLE_DIRECTORIES[role]
        ):
            raise ContractError("sidecar manifest path is not canonical for role")
        if relative_path in seen_paths:
            raise ContractError("duplicate sidecar manifest path")
        seen_paths.add(relative_path)
        url = f"{manifest_base}/{relative_path}"
        raw_digest = entry["sha256"]
        if not isinstance(raw_digest, str) or not re.fullmatch(
            r"[0-9a-f]{64}",
            raw_digest,
        ):
            raise ContractError("sidecar manifest sha256 must be 64 lowercase hex")
        if relative.stem != raw_digest:
            raise ContractError(
                "sidecar manifest filename does not match content digest"
            )
        if (role, raw_digest) in seen_role_hashes:
            raise ContractError("duplicate sidecar role/hash identity")
        seen_role_hashes.add((role, raw_digest))
        mime_type = entry["mime_type"]
        extension = relative.suffix
        if extension != extension.lower():
            raise ContractError(
                "sidecar manifest extension is not canonical lowercase"
            )
        expected_mime = (
            IMAGE_TYPES.get(extension, ("", ""))[0]
            if role in {"image", "poster"}
            else VIDEO_TYPES.get(extension, "")
        )
        source_name = entry["source_name"]
        if (
            type(entry["byte_size"]) is not int
            or entry["byte_size"] < 0
            or type(mime_type) is not str
            or mime_type != expected_mime
            or type(source_name) is not str
            or not source_name
            or PurePosixPath(source_name).name != source_name
            or "\\" in source_name
            or "\x00" in source_name
            or unicodedata.normalize("NFC", source_name) != source_name
        ):
            raise ContractError("sidecar manifest asset metadata is invalid")
        digest = f"sha256:{raw_digest}"
        kind = "image" if role == "image" else "poster" if role == "poster" else "video"
        result[(url, kind)] = {
            "id": _asset_id(role, digest),
            "kind": kind,
            "url": url,
            "contentHash": digest,
            "sizeBytes": entry["byte_size"],
            "bundleId": bundle_id,
            "manifestRef": manifest_ref,
            "sidecar": True,
        }
    core = {
        key: copy.deepcopy(root[key])
        for key in (
            "schema_version",
            "deck_file",
            "inline_image_max_bytes",
            "assets",
        )
    }
    if canonical_bundle_id(core) != bundle_id:
        raise ContractError("sidecar media bundle id is not canonical")
    return result


def _component_to_editor(
    component: Component,
    policy: EditorPolicy,
    assets: dict[tuple[str, str], AssetRecord],
) -> dict[str, Any]:
    data = copy.deepcopy(component.data)

    def register(url: str, kind: str) -> str:
        key = (url, kind)
        if key not in assets:
            if not url.startswith("data:"):
                raise ContractError(
                    "sidecar asset is missing _editor_media_manifest authority"
                )
            assets[key] = _inline_asset(url, kind)
        return assets[key]["id"]

    if component.kind == "image" and "src" in data:
        data["assetId"] = register(str(data.pop("src")), "image")
    if component.kind == "video":
        data["assetId"] = register(str(data.pop("src")), "video")
        if data.get("poster"):
            data["posterAssetId"] = register(str(data.pop("poster")), "poster")
        if data.get("captions"):
            data["captionsAssetId"] = register(str(data.pop("captions")), "captions")
    return {
        "id": component.id,
        "type": component.kind,
        "binding": component.id,
        "policyRef": policy["componentPolicyRefs"][component.kind],
        "data": data,
        "sourceRefs": list(component.source_refs),
    }


def _snapshot_decorations(
    doc: EditorDoc,
    slide_index: int,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    slide = doc["slides"][slide_index]
    metadata = doc["metadata"]
    brand = resolve_brand(doc["brandProfile"])
    derived: list[dict[str, Any]] = []
    locked = [{"key": "notes", "text": slide["notes"]}]

    if slide["role"] == "cover":
        fields = (
            ("date_location",)
            if doc["scenario"] == "meeting-report"
            else ()
        )
        if doc["scenario"] == "meeting-report":
            year = str(metadata.get("year") or "").strip()
            if re.fullmatch(r"(?:19|20)\d{2}", year):
                fields += ("year",)
            fields += ("meeting_group", "edition", "speaker", "department")
        else:
            fields += (
                "speaker",
                "department",
                "meeting_group",
                "edition",
                "date_location",
            )
        for field in fields:
            value = str(metadata.get(field) or "")
            if value:
                locked.append({"key": f"cover-{field}", "text": value})
        classification = brand.classification_labels.get(
            str(metadata.get("classification") or "04-internal"),
            "",
        )
        if classification:
            locked.append(
                {"key": "cover-classification", "text": classification}
            )

    if slide["role"] == "agenda":
        locked.append({"key": "agenda-kicker", "text": "AGENDA"})
        subtitle = slide["subtitle"]
        items = (
            [
                item.strip()
                for item in str(subtitle["value"])
                .replace("\r\n", "\n")
                .replace("\r", "\n")
                .split("\n")
                if item.strip()
            ]
            if subtitle is not None
            else []
        )
        for ordinal, _item in enumerate(items, start=1):
            derived.append(
                {
                    "path": f"derived.agenda.{slide_index + 1:02d}.{ordinal:02d}",
                    "derivedFrom": subtitle["binding"],
                    "value": f"{ordinal:02d}",
                }
            )
    elif slide["role"] == "section":
        ordinal = sum(
            candidate["role"] == "section"
            for candidate in doc["slides"][: slide_index + 1]
        )
        derived.append(
            {
                "path": f"derived.section.{slide_index + 1:02d}",
                "derivedFrom": slide["title"]["binding"],
                "value": f"SECTION {ordinal:02d}",
            }
        )

    if slide["role"] == "legal":
        classification_key = str(
            metadata.get("classification") or "04-internal"
        )
        internal = classification_key != "public"
        legal_text = (
            f'{brand.legal_notice["confidential_claim"]} '
            f'{brand.classification_labels.get(classification_key, "")}'
            if internal
            else brand.legal_notice["public_notice"]
        )
        locked.extend(
            (
                {"key": "legal-copy", "text": legal_text},
                {
                    "key": "legal-version",
                    "text": brand.legal_notice["version"],
                },
            )
        )

    if slide["role"] != "cover":
        classification = brand.classification_labels.get(
            str(metadata.get("classification") or "04-internal"),
            "",
        )
        total = len(doc["slides"])
        page = slide_index + 1
        right = (
            f"{classification} · {page:02d} / {total:02d}"
            if classification
            else f"{page:02d} / {total:02d}"
        )
        locked.extend(
            (
                {
                    "key": "footer-copyright",
                    "text": brand.legal_notice["copyright"],
                },
                {"key": "footer-page", "text": right},
            )
        )
    return derived, locked


def _base_static_snapshot_for_doc(doc: EditorDoc) -> StaticSnapshot:
    all_bindings = {binding["path"]: binding for binding in bindings_for_doc(doc)}
    brand = resolve_brand(doc["brandProfile"])
    slides: list[dict[str, Any]] = []
    for slide_index, slide in enumerate(doc["slides"]):
        owned_paths = [slide["title"]["binding"]]
        if slide["subtitle"] is not None:
            owned_paths.append(slide["subtitle"]["binding"])
        for component_index, component in enumerate(slide["components"]):
            from .source_map import iter_component_leaf_bindings

            owned_paths.extend(
                binding
                for binding, _ in iter_component_leaf_bindings(
                    component["data"],
                    component_binding=component["binding"],
                    path=(
                        f"$.slides[{slide_index}].components"
                        f"[{component_index}].data"
                    ),
                )
            )
        slide_bindings = [
            copy.deepcopy(all_bindings[path])
            for path in owned_paths
        ]
        attributes = [
            {"path": slide["id"], "name": "id", "value": slide["id"]},
            {
                "path": slide["id"],
                "name": "data-role",
                "value": slide["role"],
            },
            {
                "path": slide["id"],
                "name": "data-layout",
                "value": slide["layout"],
            },
            {
                "path": slide["id"],
                "name": "data-surface",
                "value": brand.role_surfaces[slide["role"]],
            },
        ]
        for component in slide["components"]:
            attributes.extend(
                [
                    {
                        "path": component["id"],
                        "name": "data-component-id",
                        "value": component["id"],
                    },
                    {
                        "path": component["id"],
                        "name": "data-component-role",
                        "value": component["type"],
                    },
                ]
            )
        derived, locked = _snapshot_decorations(doc, slide_index)
        slides.append(
            {
                "id": slide["id"],
                "role": slide["role"],
                "layout": slide["layout"],
                "components": [
                    {"id": component["id"], "type": component["type"]}
                    for component in slide["components"]
                ],
                "bindings": slide_bindings,
                "derived": derived,
                "locked": locked,
                "attributes": attributes,
            }
        )
    return {"contractVersion": 1, "slides": slides}


def _projection_deck(doc: EditorDoc) -> KingdeeDeck:
    assets = {asset["id"]: asset for asset in doc["assets"]}
    metadata = copy.deepcopy(doc["metadata"])
    metadata["brand_profile"] = doc["brandProfile"]
    return KingdeeDeck(
        deck_id=doc["documentId"],
        scenario=doc["scenario"],
        metadata=metadata,
        slides=tuple(
            Slide(
                id=slide["id"],
                role=slide["role"],
                title=slide["title"]["value"],
                subtitle=(
                    slide["subtitle"]["value"]
                    if slide["subtitle"] is not None
                    else ""
                ),
                layout=(
                    slide["layout"] if slide["role"] == "content" else ""
                ),
                components=tuple(
                    Component(
                        id=restored.id,
                        kind=restored.kind,
                        data=restored.data,
                        source_refs=(),
                    )
                    for component in slide["components"]
                    for restored in (_restore_component(component, assets),)
                ),
                notes=slide["notes"],
                source_refs=(),
                semantic_key=slide["semanticKey"],
            )
            for slide in doc["slides"]
        ),
        source_trace=(),
    )


def _projection_html(doc: EditorDoc) -> str:
    from kingdee_slide.renderer.layouts import RENDERERS

    class ProjectionAssets:
        @staticmethod
        def data_url(_key: str) -> str:
            return "data:,structured-projection"

        @staticmethod
        def icon_urls(_icon_id: str, _variant: str) -> tuple[str, str]:
            value = "data:,structured-projection-icon"
            return value, value

    deck = _projection_deck(doc)
    brand = resolve_brand(doc["brandProfile"])
    total = len(deck.slides)
    assets = ProjectionAssets()
    slides = "".join(
        RENDERERS[slide.role](
            slide,
            deck,
            assets,
            brand,
            index,
            total,
        )
        for index, slide in enumerate(deck.slides, start=1)
    )
    return (
        '<!doctype html><html><body><main class="deck-viewport" '
        'aria-label="Kingdee presentation"><div class="deck-stage">'
        f"{slides}</div></main></body></html>"
    )


def static_snapshot_for_doc(doc: EditorDoc) -> StaticSnapshot:
    from .reconcile import render_structured_shell, snapshot_from_html

    base = _base_static_snapshot_for_doc(doc)
    projected = render_structured_shell(
        _projection_html(doc),
        doc,
        snapshot=base,
    )
    return snapshot_from_html(projected)


def _fragment_reconciles(doc: EditorDoc, partitions: IRFragmentPartitions) -> None:
    slides = {slide["id"]: slide for slide in doc["slides"]}
    component_owners = {
        component["id"]: (slide, component)
        for slide in doc["slides"]
        for component in slide["components"]
    }
    mapped_slides: set[str] = set()
    mapped_components: set[str] = set()
    for record in partitions.families:
        for fragment in record.fragments:
            slide = slides.get(fragment.slide_id)
            if slide is None or slide["semanticKey"] != fragment.semantic_key:
                raise ContractError("fragment slide mapping does not match EditorDoc")
            if fragment.slide_id in mapped_slides:
                raise ContractError("fragment slide mapping is duplicated")
            mapped_slides.add(fragment.slide_id)
            if record.family_kind == "multi-component":
                actual_members = tuple(
                    component["id"] for component in slide["components"]
                )
            else:
                if fragment.component_id is None:
                    raise ContractError(
                        "single-collection fragment requires component mapping"
                    )
                owner = component_owners.get(fragment.component_id)
                if owner is None or owner[0]["id"] != fragment.slide_id:
                    raise ContractError(
                        "fragment component mapping does not match EditorDoc"
                    )
                if fragment.component_id in mapped_components:
                    raise ContractError("fragment component mapping is duplicated")
                mapped_components.add(fragment.component_id)
                data = owner[1]["data"]
                collection = data.get("steps", data.get("items"))
                if not isinstance(collection, list):
                    raise ContractError(
                        "fragment component collection does not match EditorDoc"
                    )
                actual_members = tuple(
                    item.get("id") if isinstance(item, Mapping) else None
                    for item in collection
                )
            if actual_members != fragment.member_ids:
                raise ContractError(
                    "fragment member mapping does not match EditorDoc"
                )
    derived_slide_ids = {
        slide_id
        for slide_id in slides
        if ".part-" in slide_id or ".retry-" in slide_id
    }
    if not derived_slide_ids.issubset(mapped_slides):
        raise ContractError("derived slide is missing fragment authority")


def compile_editor_doc(
    validated: ValidatedDeck,
    *,
    runtime_version: str,
) -> EditorDoc:
    if type(validated) is not ValidatedDeck:
        raise ContractError("compile_editor_doc requires exact ValidatedDeck")
    deck = validated.deck
    validate_structured_identity(deck)
    assert_structured_component_admission(
        component.kind
        for slide in deck.slides
        for component in slide.components
    )
    brand_profile = str(deck.metadata.get("brand_profile") or "")
    policy = _policy_for(
        runtime_version=runtime_version,
        brand_profile=brand_profile,
        scenario=deck.scenario,
    )
    assets = _sidecar_assets(deck)
    slides = [
        {
            "id": slide.id,
            "semanticKey": slide.semantic_key,
            "role": slide.role,
            "layout": effective_layout(slide),
            "title": {
                "value": slide.title,
                "binding": f"{slide.id}.title",
                "policyRef": policy["slideTextPolicyRefs"][slide.role]["title"],
            },
            "subtitle": (
                {
                    "value": slide.subtitle,
                    "binding": f"{slide.id}.subtitle",
                    "policyRef": policy["slideTextPolicyRefs"][slide.role][
                        "subtitle"
                    ],
                }
                if slide.subtitle
                else None
            ),
            "components": [
                _component_to_editor(component, policy, assets)
                for component in slide.components
            ],
            "notes": slide.notes,
            "sourceRefs": list(slide.source_refs),
        }
        for slide in deck.slides
    ]
    referenced_asset_ids = {
        value
        for slide in slides
        for component in slide["components"]
        for key, value in component["data"].items()
        if key in {"assetId", "posterAssetId", "captionsAssetId"}
        and isinstance(value, str)
    }
    declared_asset_ids = {asset["id"] for asset in assets.values()}
    if referenced_asset_ids != declared_asset_ids:
        missing = referenced_asset_ids - declared_asset_ids
        extra = declared_asset_ids - referenced_asset_ids
        detail = sorted(missing or extra)[0] if missing or extra else "<unknown>"
        raise ContractError(
            f"asset manifest/component references are not exact: {detail}"
        )
    source_verified = bool(deck.source_trace) and all(
        trace.verified and not trace.missing for trace in deck.source_trace
    )
    state = "verified" if source_verified else "validation-required"
    status = "verified" if source_verified else "unverified"
    provenance: EditorProvenance = {
        "state": state,
        "browserCheck": None,
        "generatedAt": None,
        "generatedBy": "kingdee-slide",
        "lastVerifiedAt": None,
        "lastVerifiedDocumentHash": None,
        "lastVerifiedArtifactHash": None,
        "editedAt": None,
        "editCount": 0,
        "changedBindings": [],
    }
    metadata = {
        key: copy.deepcopy(deck.metadata[key])
        for key in _METADATA_FIELDS
        if key in deck.metadata
    }
    metadata.setdefault("title", str(deck.metadata.get("title") or deck.deck_id))
    metadata.setdefault("classification", "04-internal")
    metadata.setdefault("_classification_source", "default")
    doc: EditorDoc = {
        "format": "kingdee-slide",
        "schemaVersion": 1,
        "documentId": deck.deck_id,
        "revision": 0,
        "documentHash": "sha256:" + "0" * 64,
        "staticSnapshotHash": "sha256:" + "0" * 64,
        "integrityHash": "sha256:" + "0" * 64,
        "runtimeVersion": runtime_version,
        "policyVersion": policy["policyVersion"],
        "brandContractDigest": policy["brandContractDigest"],
        "brandProfile": brand_profile,
        "scenario": deck.scenario,
        "metadata": metadata,
        "policyRef": copy.deepcopy(policy["policyRef"]),
        "provenance": provenance,
        "fragmentPartitions": fragment_partitions_to_editor_doc(deck),
        "sources": [
            source_trace_to_editor_doc(trace) for trace in deck.source_trace
        ],
        "slides": slides,
        "assets": list(assets.values()),
        "extensions": {},
    }
    doc["documentHash"] = document_hash(doc)
    snapshot = static_snapshot_for_doc(doc)
    doc["staticSnapshotHash"] = static_snapshot_hash(snapshot)
    if source_verified:
        doc["provenance"]["lastVerifiedDocumentHash"] = doc["documentHash"]
    doc["integrityHash"] = integrity_hash(
        document_hash_value=doc["documentHash"],
        snapshot_hash_value=doc["staticSnapshotHash"],
        editor_state=state,
        source_trace_status=status,
        policy_version=doc["policyVersion"],
        runtime_version=runtime_version,
        brand_contract_digest=doc["brandContractDigest"],
        provenance=doc["provenance"],
    )
    validated_doc = validate_editor_doc(doc)
    partitions = editor_doc_to_fragment_partitions(
        validated_doc["fragmentPartitions"]
    )
    _fragment_reconciles(validated_doc, partitions)
    return validated_doc


def _restore_component(
    component: Mapping[str, Any],
    assets: Mapping[str, Mapping[str, Any]],
) -> Component:
    data = copy.deepcopy(component["data"])

    def url(field: str, expected_kind: str) -> str:
        asset_id = data.pop(field)
        asset = assets.get(asset_id)
        if asset is None or asset["kind"] != expected_kind:
            raise ContractError(f"invalid asset mapping: {asset_id}")
        return str(asset["url"])

    if component["type"] == "image" and "assetId" in data:
        data["src"] = url("assetId", "image")
    if component["type"] == "video":
        data["src"] = url("assetId", "video")
        if "posterAssetId" in data:
            data["poster"] = url("posterAssetId", "poster")
        if "captionsAssetId" in data:
            data["captions"] = url("captionsAssetId", "captions")
    return Component(
        id=component["id"],
        kind=component["type"],
        data=data,
        source_refs=tuple(component["sourceRefs"]),
    )


def editor_doc_to_deck(doc: EditorDoc) -> KingdeeDeck:
    validated = validate_editor_doc(doc)
    partitions = editor_doc_to_fragment_partitions(
        validated["fragmentPartitions"]
    )
    _fragment_reconciles(validated, partitions)
    assert_structured_component_admission(
        component["type"]
        for slide in validated["slides"]
        for component in slide["components"]
    )
    assets = {asset["id"]: asset for asset in validated["assets"]}
    metadata = copy.deepcopy(validated["metadata"])
    metadata["brand_profile"] = validated["brandProfile"]
    sidecar_assets = [asset for asset in assets.values() if asset["sidecar"]]
    if sidecar_assets:
        bundle_ids = {asset["bundleId"] for asset in sidecar_assets}
        manifests = {asset["manifestRef"] for asset in sidecar_assets}
        if len(bundle_ids) != 1 or len(manifests) != 1:
            raise ContractError("sidecar bundle/manifest mapping is ambiguous")
        manifest = next(iter(manifests))
        metadata["media_bundle_id"] = next(iter(bundle_ids))
        metadata["media_manifest"] = manifest
        if isinstance(manifest, str):
            parts = PurePosixPath(manifest).parts
            sidecar = next(
                (part for part in parts if part.endswith(".assets")),
                "",
            )
            if sidecar:
                metadata["media_deck_file"] = (
                    f"{sidecar.removesuffix('.assets')}.html"
                )
    slides = tuple(
        Slide(
            id=slide["id"],
            role=slide["role"],
            title=slide["title"]["value"],
            subtitle=slide["subtitle"]["value"] if slide["subtitle"] else "",
            layout=slide["layout"] if slide["role"] == "content" else "",
            components=tuple(
                _restore_component(component, assets)
                for component in slide["components"]
            ),
            notes=slide["notes"],
            source_refs=tuple(slide["sourceRefs"]),
            semantic_key=slide["semanticKey"],
        )
        for slide in validated["slides"]
    )
    deck = KingdeeDeck(
        deck_id=validated["documentId"],
        scenario=validated["scenario"],
        metadata=metadata,
        slides=slides,
        source_trace=tuple(
            editor_doc_to_source_trace(source)
            for source in validated["sources"]
        ),
        schema_version="1.0",
        identity_version=1,
        fragment_partitions=partitions,
    )
    validate_structured_identity(deck)
    return deck


__all__ = [
    "assert_structured_component_admission",
    "compile_editor_doc",
    "editor_doc_to_deck",
    "editor_doc_to_fragment_partitions",
    "editor_doc_to_source_trace",
    "fragment_partitions_to_editor_doc",
    "source_trace_to_editor_doc",
    "static_snapshot_for_doc",
]
