from __future__ import annotations

import base64
import binascii
import re
from collections import Counter
from pathlib import Path
from urllib.parse import unquote_to_bytes

from bs4 import BeautifulSoup

from kingdee_slide.ir import KingdeeDeck
from kingdee_slide.errors import ContractError
from kingdee_slide.media import (
    is_canonical_media_reference,
    is_safe_caption_data_url,
    is_safe_image_data_url,
    parse_manifest_reference,
)
from kingdee_slide.validation.structure import (
    deck_structure,
    html_structure,
    structure_sha256,
)

from .issues import Issue, ValidationReport


LOCAL_PATH_RE = re.compile(r"/(?:Users|home)/[^\s<'\"]+")
UNRESOLVED_RE = re.compile(r"\b(?:undefined|null|\[object Object\])\b", re.IGNORECASE)
CSS_URL_RE = re.compile(r"url\(\s*(['\"]?)(.*?)\1\s*\)", re.IGNORECASE)
CSS_IMPORT_RE = re.compile(r"@import\s+(?:url\()?\s*['\"]?([^'\")\s;]+)", re.IGNORECASE)
DATA_URI_RE = re.compile(r"data:[^\"'\s)]+", re.IGNORECASE)
ARTIFACT_PAYLOAD_WARNING_BYTES = 3 * 1024 * 1024
DUPLICATE_INLINE_WARNING_BYTES = 128 * 1024


class _StructuredIntegrityFailure(Exception):
    def __init__(self, report: ValidationReport) -> None:
        super().__init__("structured integrity reconciliation failed")
        self.report = report


def _unsafe_image_source(value: str) -> bool:
    normalized = value.strip()
    return bool(normalized) and not (
        is_safe_image_data_url(normalized)
        or is_canonical_media_reference(normalized, role="image")
    )


def _external_reference(value: str) -> bool:
    normalized = value.strip().lower()
    return bool(normalized) and not normalized.startswith(("data:", "#"))


def _decoded_data_uri_size(value: str) -> int:
    try:
        header, payload = value.split(",", 1)
    except ValueError:
        return 0
    try:
        if header.lower().endswith(";base64"):
            return len(base64.b64decode(payload, validate=True))
        return len(unquote_to_bytes(payload))
    except (ValueError, binascii.Error):
        return 0


def has_structured_contract_residue(soup: BeautifulSoup) -> bool:
    """True if `soup` carries any structured-editor contract marker.

    Used both to flag a legacy-declared artifact that still contains
    structured residue (tampering/incomplete downgrade), and to decide
    whether a marker-less artifact still needs full structured validation
    rather than being treated as trivially valid legacy HTML.
    """
    return bool(
        soup.select(
            "#kingdee-doc, [data-kd-static-root], [data-kd-fallback-root], "
            "[data-kd-editor-root], [data-kd-binding], [data-kd-policy], "
            "[data-kd-derived-from], [data-kd-locked], "
            "[data-kd-asset-id], [data-component-id]"
        )
    ) or bool(
        soup.body
        and any(
            soup.body.has_attr(name)
            for name in (
                "data-document-sha256",
                "data-static-snapshot-sha256",
                "data-integrity-sha256",
                "data-runtime-version",
            )
        )
    )


def validate_html_text(
    html_text: str,
    expected_deck: KingdeeDeck | None = None,
    *,
    package_root: Path | None = None,
) -> ValidationReport:
    soup = BeautifulSoup(html_text, "html.parser")
    issues: list[Issue] = []
    artifact_kind = (
        str(soup.body.get("data-kingdee-artifact", ""))
        if soup.body is not None
        else ""
    )
    structured_residue = has_structured_contract_residue(soup)
    if artifact_kind != "structured" and structured_residue:
        issues.append(
            Issue(
                "structured_contract_invalid",
                "legacy artifact declaration contains structured contract residue",
            )
        )
    structured_doc = None
    if artifact_kind == "structured":
        try:
            from kingdee_slide.editor.compiler import editor_doc_to_deck
            from kingdee_slide.editor.hashes import (
                document_hash,
                integrity_hash,
                static_snapshot_hash,
            )
            from kingdee_slide.editor.reconcile import (
                assert_snapshot_matches_doc,
                reconcile_editor_doc_and_dom,
                snapshot_from_html,
            )
            from kingdee_slide.editor.assets import reconcile_assets
            from kingdee_slide.editor.policy import resolve_editor_policy
            from kingdee_slide.editor.schema import (
                _decode_editor_doc_json,
                validate_editor_doc,
            )
            from kingdee_slide.validation.structure import (
                structured_structure_sha256,
            )

            doc_scripts = soup.select('script#kingdee-doc[type="application/json"]')
            if len(doc_scripts) != 1:
                raise ContractError(
                    "structured artifact requires exactly one #kingdee-doc script"
                )
            raw_doc = (doc_scripts[0].string or doc_scripts[0].get_text()).encode(
                "utf-8"
            )
            structured_doc = validate_editor_doc(_decode_editor_doc_json(raw_doc))
            editor_doc_to_deck(structured_doc)
            reconciliation = reconcile_editor_doc_and_dom(
                structured_doc,
                html_text,
                resolve_editor_policy(structured_doc),
            )
            if not reconciliation.ok:
                raise _StructuredIntegrityFailure(reconciliation)
            asset_reconciliation = reconcile_assets(
                structured_doc,
                html_text,
                package_root=package_root,
            )
            if not asset_reconciliation.ok:
                raise _StructuredIntegrityFailure(asset_reconciliation)
            static_roots = soup.select("[data-kd-static-root]")
            if (
                len(static_roots) != 1
                or str(static_roots[0].get("id", "")) != "kingdee-static"
                or str(static_roots[0].get("data-kd-static-root", "")) != "true"
            ):
                raise ContractError(
                    "structured artifact requires one canonical static root"
                )
            actual_document_hash = document_hash(structured_doc)
            if actual_document_hash != structured_doc["documentHash"]:
                raise ContractError("structured documentHash mismatch")
            snapshot = snapshot_from_html(html_text)
            if static_snapshot_hash(snapshot) != structured_doc["staticSnapshotHash"]:
                raise ContractError("structured staticSnapshotHash mismatch")
            assert_snapshot_matches_doc(
                html_text,
                structured_doc,
                actual=snapshot,
            )
            trace_status = (
                "verified"
                if structured_doc["provenance"]["state"]
                in {"verified", "verified-after-edit"}
                else "unverified"
            )
            actual_integrity = integrity_hash(
                document_hash_value=structured_doc["documentHash"],
                snapshot_hash_value=structured_doc["staticSnapshotHash"],
                editor_state=structured_doc["provenance"]["state"],
                source_trace_status=trace_status,
                policy_version=structured_doc["policyVersion"],
                runtime_version=structured_doc["runtimeVersion"],
                brand_contract_digest=structured_doc["brandContractDigest"],
                provenance=structured_doc["provenance"],
            )
            if actual_integrity != structured_doc["integrityHash"]:
                raise ContractError("structured integrityHash mismatch")
            body_hashes = {
                "data-document-sha256": structured_doc["documentHash"],
                "data-static-snapshot-sha256": structured_doc["staticSnapshotHash"],
                "data-integrity-sha256": structured_doc["integrityHash"],
                "data-structure-sha256": structured_structure_sha256(structured_doc),
            }
            for name, expected in body_hashes.items():
                if str(soup.body.get(name, "")) != expected:
                    raise ContractError(f"structured body hash mismatch: {name}")
            body_tuple = {
                "data-kingdee-artifact": "structured",
                "data-kingdee-artifact-version": str(
                    structured_doc["schemaVersion"]
                ),
                "data-runtime-version": structured_doc["runtimeVersion"],
                "data-policy-version": str(structured_doc["policyVersion"]),
                "data-brand-contract": structured_doc["brandProfile"],
                "data-scenario": structured_doc["scenario"],
                "data-deck-id": structured_doc["documentId"],
                "data-editor-state": structured_doc["provenance"]["state"],
                "data-source-trace-status": trace_status,
            }
            for name, expected in body_tuple.items():
                if str(soup.body.get(name, "")) != expected:
                    raise ContractError(
                        f"structured body authority mismatch: {name}"
                    )
        except _StructuredIntegrityFailure as exc:
            issues.extend(exc.report.issues)
        except (
            ContractError,
            KeyError,
            TypeError,
            ValueError,
            RecursionError,
        ) as exc:
            issues.append(
                Issue(
                    "structured_contract_invalid",
                    f"structured artifact contract failed: {exc}",
                )
            )
    encoded_size = len(html_text.encode("utf-8"))
    if encoded_size > ARTIFACT_PAYLOAD_WARNING_BYTES:
        issues.append(
            Issue(
                "artifact_payload_large",
                (
                    f"HTML payload is {encoded_size} bytes; "
                    f"warning threshold is {ARTIFACT_PAYLOAD_WARNING_BYTES}"
                ),
                "warning",
                details={"encoded_html_bytes": encoded_size},
            )
        )
    data_uris = DATA_URI_RE.findall(html_text)
    counts = Counter(data_uris)
    duplicate_bytes = sum(
        (count - 1) * _decoded_data_uri_size(uri)
        for uri, count in counts.items()
        if count > 1
    )
    if duplicate_bytes > DUPLICATE_INLINE_WARNING_BYTES:
        unique_bytes = sum(_decoded_data_uri_size(uri) for uri in counts)
        total_bytes = sum(
            count * _decoded_data_uri_size(uri)
            for uri, count in counts.items()
        )
        issues.append(
            Issue(
                "duplicate_inline_asset",
                (
                    f"duplicate inline payload wastes {duplicate_bytes} decoded bytes"
                ),
                "warning",
                details={
                    "data_uri_count": len(data_uris),
                    "unique_data_uri_count": len(counts),
                    "decoded_bytes_total": total_bytes,
                    "unique_decoded_bytes": unique_bytes,
                    "duplicated_bytes": duplicate_bytes,
                },
            )
        )
    if len(soup.find_all("html")) != 1:
        issues.append(Issue("html_document_count", "exactly one html document is required"))

    for element in soup.select(
        "script[src], link[href], iframe[src], audio[src], embed[src], object[data], base[href]"
    ):
        value = element.get("src") or element.get("href") or element.get("data") or ""
        if _external_reference(str(value)):
            issues.append(Issue("external_dependency", f"external dependency: {value}"))

    for image in soup.select("img[src]"):
        src = str(image.get("src", ""))
        if _unsafe_image_source(src):
            issues.append(Issue("unsafe_image_source", f"unsafe image source: {src}"))

    for video in soup.select("video"):
        src = str(video.get("src", ""))
        if src and not is_canonical_media_reference(src, role="video"):
            issues.append(Issue("unsafe_media_source", f"unsafe video source: {src}"))
        poster = str(video.get("poster", ""))
        if poster and not (
            is_safe_image_data_url(poster)
            or is_canonical_media_reference(poster, role="poster")
        ):
            issues.append(Issue("unsafe_media_source", f"unsafe video poster: {poster}"))
    for source in soup.select("video source[src]"):
        src = str(source.get("src", ""))
        if not is_canonical_media_reference(src, role="video"):
            issues.append(Issue("unsafe_media_source", f"unsafe video source: {src}"))
    for source in soup.select("source[src]"):
        if source.find_parent("video") is not None:
            continue
        src = str(source.get("src", ""))
        if _external_reference(src):
            issues.append(Issue("external_dependency", f"external source: {src}"))
    for track in soup.select("track[src]"):
        src = str(track.get("src", ""))
        if not is_safe_caption_data_url(src):
            issues.append(Issue("unsafe_media_source", f"unsafe caption source: {src}"))

    for element in soup.select("[srcset]"):
        srcset = str(element.get("srcset", "")).strip()
        if not (element.name == "source" and is_safe_image_data_url(srcset)):
            issues.append(Issue("external_dependency", f"external srcset: {srcset}"))

    for meta in soup.select("meta[http-equiv]"):
        if str(meta.get("http-equiv", "")).strip().lower() == "refresh":
            issues.append(Issue("external_dependency", "meta refresh is forbidden"))

    if soup.body and soup.body.has_attr("data-media-manifest"):
        manifest = str(soup.body.get("data-media-manifest", ""))
        try:
            parse_manifest_reference(manifest)
        except ValueError:
            issues.append(
                Issue("unsafe_media_source", f"unsafe media manifest source: {manifest}")
            )

    css_values = [style.get_text() for style in soup.find_all("style")]
    css_values.extend(
        str(element.get("style", ""))
        for element in soup.select("[style]")
    )
    for css in css_values:
        references = [match.group(2) for match in CSS_URL_RE.finditer(css)]
        references.extend(match.group(1) for match in CSS_IMPORT_RE.finditer(css))
        for reference in references:
            if _external_reference(reference):
                issues.append(
                    Issue("external_dependency", f"external CSS dependency: {reference}")
                )

    text_content = "\n".join(soup.stripped_strings)
    if UNRESOLVED_RE.search(text_content):
        issues.append(Issue("unresolved_value", "unresolved value in visible HTML"))

    searchable_values = [text_content, *css_values]
    for element in soup.find_all(True):
        searchable_values.extend(
            str(value)
            for key, value in element.attrs.items()
            if key != "src" and isinstance(value, str)
        )
    if any(LOCAL_PATH_RE.search(value) for value in searchable_values):
        issues.append(Issue("absolute_local_path", "absolute local path in HTML"))

    slides = soup.select("section.slide")
    if slides:
        if str(slides[0].get("data-role", "")) != "cover":
            issues.append(Issue("cover_role_identity", "first slide must retain cover role"))
        roles = [str(slide.get("data-role", "")) for slide in slides]
        legal_indexes = [index for index, role in enumerate(roles) if role == "legal"]
        if len(legal_indexes) > 1:
            issues.append(Issue("legal_duplicate", "artifact may contain at most one legal page"))
        if legal_indexes:
            legal_index = legal_indexes[0]
            if legal_index != len(slides) - 1:
                issues.append(Issue("legal_not_terminal", "legal page must be final"))
            if legal_index == 0 or roles[legal_index - 1] != "closing":
                issues.append(Issue("legal_previous_role", "legal page must follow closing"))
        elif roles[-1] != "closing":
            issues.append(Issue("closing_role_identity", "last slide must retain closing role"))
        if any(not slide.has_attr("data-notes") for slide in slides):
            issues.append(Issue("notes_missing", "every slide must include data-notes"))
        if artifact_kind != "structured":
            script_text = "\n".join(
                script.get_text() for script in soup.find_all("script")
            )
            for marker in (
                "class SlidePresentation",
                "class PresentMode",
                "function saveFile",
            ):
                if marker not in script_text:
                    issues.append(
                        Issue(
                            "runtime_marker_missing",
                            f"missing runtime marker: {marker}",
                        )
                    )

            declared_digest = (
                str(soup.body.get("data-structure-sha256", ""))
                if soup.body
                else ""
            )
            actual_digest = structure_sha256(html_structure(slides))
            if not declared_digest:
                issues.append(
                    Issue(
                        "structure_digest_missing",
                        "artifact structure digest is missing",
                    )
                )
            elif declared_digest != actual_digest:
                issues.append(
                    Issue(
                        "structure_digest_mismatch",
                        "artifact structure digest does not match slides",
                    )
                )

    if expected_deck is not None:
        expected_ids = [slide.id for slide in expected_deck.slides]
        actual_ids = [str(slide.get("id", "")) for slide in slides]
        if len(actual_ids) != len(expected_ids):
            issues.append(Issue("slide_count_mismatch", "rendered slide count differs from IR"))
        if actual_ids != expected_ids:
            issues.append(Issue("slide_id_mismatch", "rendered slide IDs differ from IR"))
        expected_structure = deck_structure(expected_deck)
        actual_structure = html_structure(slides)
        if [item["role"] for item in actual_structure] != [
            item["role"] for item in expected_structure
        ]:
            issues.append(Issue("slide_role_mismatch", "rendered slide roles differ from IR"))
        if [item["layout"] for item in actual_structure] != [
            item["layout"] for item in expected_structure
        ]:
            issues.append(Issue("slide_layout_mismatch", "rendered slide layouts differ from IR"))
        if [item["component_roles"] for item in actual_structure] != [
            item["component_roles"] for item in expected_structure
        ]:
            issues.append(
                Issue("component_role_mismatch", "rendered component roles differ from IR")
            )

    return ValidationReport(tuple(issues))
