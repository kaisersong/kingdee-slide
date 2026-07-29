#!/usr/bin/env python3
"""Task 7: controlled single-file save / Agent optimistic-CAS patch CLI.

Two things this script deliberately refuses to do, both on purpose:

1. It never writes an HTML file for a document that has any sidecar
   asset (assets[].sidecar is true), any manifestRef, or any non-inline
   (non `data:`) asset URL. Those documents can only be patched into an
   EditPatchEnvelope JSON file -- the full sidecar package rebuild is
   Task 8A's job, not this script's.
2. For a genuine single-file (fully inline) document, it only ever
   writes the output back to the exact same directory and file name as
   the input. Cross-directory output and renamed output are both
   rejected before any file is written, matching the plan's "not an
   in-place, re-certified overwrite claim vs. a rename/copy tool"
   distinction for the single-file save transaction.

Usage:
    edit_document.py INPUT.html --patch PATCH.json --output OUTPUT

PATCH.json shape:
    {
      "expectedDocumentHash": "sha256:...",
      "operations": [{"op": "replace", "binding": "...", "value": ...}, ...]
    }
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kingdee_slide.editor.parser import parse_structured_html  # noqa: E402
from kingdee_slide.editor.patch import apply_patch_operations  # noqa: E402
from kingdee_slide.errors import ContractError, StaleDocumentError  # noqa: E402
from kingdee_slide.renderer.html import render_structured_html_for_doc  # noqa: E402


class RejectedError(Exception):
    """Raised for a request this script refuses outright; no file is
    written and no partial output is produced."""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Apply an Agent optimistic-CAS patch to a structured Kingdee "
            "HTML artifact and write a controlled single-file save, or an "
            "EditPatchEnvelope for documents with sidecar/non-inline media."
        )
    )
    parser.add_argument("input", help="Path to the structured HTML artifact")
    parser.add_argument(
        "--patch",
        required=True,
        help="Path to a JSON file with expectedDocumentHash + operations",
    )
    parser.add_argument("--output", required=True, help="Output file path")
    return parser


def _has_sidecar_or_non_inline_media(doc: dict[str, Any]) -> bool:
    return any(
        asset.get("sidecar")
        or asset.get("manifestRef") is not None
        or not str(asset.get("url", "")).startswith("data:")
        for asset in doc.get("assets", [])
    )


def _load_patch_payload(patch_path: Path) -> tuple[str, Sequence[dict[str, Any]]]:
    try:
        raw = json.loads(patch_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RejectedError(f"cannot read patch file: {exc}") from exc
    if not isinstance(raw, dict):
        raise RejectedError("patch file must contain a JSON object")
    expected_hash = raw.get("expectedDocumentHash")
    operations = raw.get("operations")
    if not isinstance(expected_hash, str) or not expected_hash:
        raise RejectedError("patch file must set expectedDocumentHash")
    if not isinstance(operations, list) or not operations:
        raise RejectedError("patch file must set a non-empty operations array")
    return expected_hash, operations


def _build_edit_patch_envelope(
    *,
    original_doc: dict[str, Any],
    artifact_hash: str,
    operations: Sequence[dict[str, Any]],
    updated_doc: dict[str, Any],
) -> dict[str, Any]:
    sidecar_asset = next(
        (
            asset
            for asset in original_doc.get("assets", [])
            if asset.get("sidecar")
        ),
        None,
    )
    return {
        "format": "kingdee-slide-edit-patch",
        "schemaVersion": 1,
        "documentId": original_doc["documentId"],
        "baseDocumentHash": original_doc["documentHash"],
        "baseStaticSnapshotHash": original_doc["staticSnapshotHash"],
        "baseArtifactHash": artifact_hash,
        "baseRevision": original_doc["revision"],
        "baseBundleId": sidecar_asset.get("bundleId") if sidecar_asset else None,
        "baseManifestHash": None,
        "baseBasename": "",
        "operations": list(operations),
        "expectedResultDocumentHash": updated_doc["documentHash"],
    }


def _render_single_file_html(updated_doc: dict[str, Any]) -> str:
    return render_structured_html_for_doc(updated_doc)


def run(
    input_path: Path,
    patch_path: Path,
    output_path: Path,
) -> tuple[int, str]:
    try:
        html_text = input_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        return 1, f"error: cannot read input: {exc}"

    try:
        parsed = parse_structured_html(html_text)
    except ContractError as exc:
        return 1, f"error: input is not a valid structured artifact: {exc}"

    doc = parsed["document"]
    sidecar = _has_sidecar_or_non_inline_media(doc)

    try:
        if sidecar and output_path.suffix.lower() == ".html":
            raise RejectedError(
                "document has sidecar/non-inline media: cannot write HTML "
                "output; use a non-.html --output for an EditPatchEnvelope "
                "(full sidecar package rebuild is Task 8A's job)"
            )
        if not sidecar:
            same_directory = (
                output_path.resolve().parent == input_path.resolve().parent
            )
            same_name = output_path.name == input_path.name
            if not (same_directory and same_name):
                raise RejectedError(
                    "single-file save must write to the exact same "
                    "directory and file name as the input; this is a "
                    "controlled save, not a copy/rename tool"
                )

        expected_hash, operations = _load_patch_payload(patch_path)
        try:
            updated_doc = apply_patch_operations(
                doc, operations, expected_document_hash=expected_hash
            )
        except StaleDocumentError as exc:
            return 2, f"stale_document: {exc}"

        if sidecar:
            envelope = _build_edit_patch_envelope(
                original_doc=doc,
                artifact_hash=parsed["artifactHash"],
                operations=operations,
                updated_doc=updated_doc,
            )
            output_path.write_text(
                json.dumps(envelope, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            return 0, f"wrote EditPatchEnvelope: {output_path}"

        new_html = _render_single_file_html(updated_doc)
        # Self-check: the file we are about to write must itself parse
        # and reconcile cleanly before it is ever committed to disk.
        parse_structured_html(new_html)
        output_path.write_text(new_html, encoding="utf-8")
        return 0, f"wrote structured HTML: {output_path}"
    except RejectedError as exc:
        return 1, f"error: {exc}"
    except ContractError as exc:
        return 1, f"error: {exc}"


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    exit_code, message = run(
        Path(args.input), Path(args.patch), Path(args.output)
    )
    stream = sys.stderr if exit_code else sys.stdout
    print(message, file=stream)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
