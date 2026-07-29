"""Task 7: parse a saved/downloaded structured HTML artifact back into a
validated EditorDoc + StaticSnapshot pair.

This is the read half of the controlled single-file save round trip: it
is the one place that turns raw HTML bytes -- which may come from a
browser's save-as download, from disk, or from an Agent's own prior
write -- into data any downstream tool (Agent patch, CLI revalidation)
may trust. It never repairs or "best-effort" tolerates a tampered
document; every check reuses the same authority the renderer and the
browser runtime are already held to (kingdee_slide.editor.reconcile),
rather than re-implementing a parallel, possibly weaker, copy of it.
"""

from __future__ import annotations

import hashlib

from bs4 import BeautifulSoup

from kingdee_slide.errors import ContractError

from .policy import resolve_editor_policy
from .reconcile import (
    _validate_dom_envelope,
    reconcile_editor_doc_and_dom,
    snapshot_from_html,
)
from .schema import _decode_editor_doc_json, validate_editor_doc
from .types import EditorDoc, ParsedStructuredDocument, StaticSnapshot


def _artifact_hash(html_text: str) -> str:
    """Hash of the exact file bytes, independent of EditorDoc/StaticSnapshot
    canonicalization. This is the outermost integrity layer: it changes
    the instant a single byte of the artifact changes, including bytes
    that carry no contract meaning at all (whitespace, comments, CSS)."""

    return "sha256:" + hashlib.sha256(html_text.encode("utf-8")).hexdigest()


def _embedded_editor_doc(soup: BeautifulSoup) -> EditorDoc:
    doc_script = soup.select_one("script#kingdee-doc")
    if doc_script is None:
        raise ContractError("structured artifact is missing script#kingdee-doc")
    raw_text = doc_script.string
    if raw_text is None:
        raw_text = doc_script.get_text()
    return validate_editor_doc(_decode_editor_doc_json(raw_text.encode("utf-8")))


def parse_structured_html(html_text: str) -> ParsedStructuredDocument:
    """Parse a structured-mode HTML artifact into its EditorDoc and
    StaticSnapshot, rejecting anything that does not pass the exact same
    envelope/reconciliation checks the renderer and browser runtime are
    held to.

    Raises ContractError (or a subclass) if the artifact is not a
    well-formed, untampered structured document: duplicate/reserved IDs,
    unknown data-kd-* attributes, live-DOM tamper of locked/derived
    content, an embedded EditorDoc that fails schema validation or does
    not match the DOM, or a policy authority mismatch.
    """

    if not isinstance(html_text, str):
        raise ContractError("parse_structured_html requires HTML text")

    soup = BeautifulSoup(html_text, "html.parser")
    # Envelope checks first, with no expected_doc yet: this rejects
    # structurally malformed/tampered markup (duplicate ids, unknown
    # data-kd-* attributes, reserved-root violations, contenteditable
    # residue) before we even trust there is a real EditorDoc to read.
    _validate_dom_envelope(soup)

    doc = _embedded_editor_doc(soup)
    policy = resolve_editor_policy(doc)

    report = reconcile_editor_doc_and_dom(doc, html_text, policy)
    if not report.ok:
        first = report.issues[0]
        raise ContractError(
            f"structured artifact failed reconciliation: {first.code}: {first.message}"
        )

    snapshot: StaticSnapshot = snapshot_from_html(html_text)
    parsed: ParsedStructuredDocument = {
        "document": doc,
        "snapshot": snapshot,
        "artifactHash": _artifact_hash(html_text),
    }
    return parsed


__all__ = ["parse_structured_html"]
