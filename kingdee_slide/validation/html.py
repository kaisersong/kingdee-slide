from __future__ import annotations

import re

from bs4 import BeautifulSoup

from kingdee_slide.ir import KingdeeDeck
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


def _unsafe_image_source(value: str) -> bool:
    normalized = value.strip().lower()
    return bool(normalized) and not normalized.startswith("data:image/")


def _external_reference(value: str) -> bool:
    normalized = value.strip().lower()
    return bool(normalized) and not normalized.startswith(("data:", "#"))


def validate_html_text(
    html_text: str,
    expected_deck: KingdeeDeck | None = None,
) -> ValidationReport:
    soup = BeautifulSoup(html_text, "html.parser")
    issues: list[Issue] = []
    if len(soup.find_all("html")) != 1:
        issues.append(Issue("html_document_count", "exactly one html document is required"))

    for element in soup.select(
        "script[src], link[href], iframe[src], video[src], audio[src], source[src], embed[src], object[data]"
    ):
        value = element.get("src") or element.get("href") or element.get("data") or ""
        if _external_reference(str(value)):
            issues.append(Issue("external_dependency", f"external dependency: {value}"))

    for image in soup.select("img[src]"):
        src = str(image.get("src", ""))
        if _unsafe_image_source(src):
            issues.append(Issue("unsafe_image_source", f"unsafe image source: {src}"))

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
        if str(slides[-1].get("data-role", "")) != "closing":
            issues.append(Issue("closing_role_identity", "last slide must retain closing role"))
        if any(not slide.has_attr("data-notes") for slide in slides):
            issues.append(Issue("notes_missing", "every slide must include data-notes"))
        script_text = "\n".join(script.get_text() for script in soup.find_all("script"))
        for marker in ("class SlidePresentation", "class PresentMode", "function saveFile"):
            if marker not in script_text:
                issues.append(Issue("runtime_marker_missing", f"missing runtime marker: {marker}"))

        declared_digest = str(soup.body.get("data-structure-sha256", "")) if soup.body else ""
        actual_digest = structure_sha256(html_structure(slides))
        if not declared_digest:
            issues.append(Issue("structure_digest_missing", "artifact structure digest is missing"))
        elif declared_digest != actual_digest:
            issues.append(
                Issue("structure_digest_mismatch", "artifact structure digest does not match slides")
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
