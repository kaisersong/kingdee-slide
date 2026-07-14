from __future__ import annotations

import re

from bs4 import BeautifulSoup

from kingdee_slide.ir import KingdeeDeck

from .issues import Issue, ValidationReport


LOCAL_PATH_RE = re.compile(r"/(?:Users|home)/[^\s<'\"]+")
UNRESOLVED_RE = re.compile(r"\b(?:undefined|null|\[object Object\])\b", re.IGNORECASE)


def _unsafe_image_source(value: str) -> bool:
    normalized = value.strip().lower()
    return bool(normalized) and not normalized.startswith("data:image/")


def validate_html_text(
    html_text: str,
    expected_deck: KingdeeDeck | None = None,
) -> ValidationReport:
    soup = BeautifulSoup(html_text, "html.parser")
    issues: list[Issue] = []
    if len(soup.find_all("html")) != 1:
        issues.append(Issue("html_document_count", "exactly one html document is required"))

    for element in soup.select("script[src], link[href]"):
        value = element.get("src") or element.get("href") or ""
        if value and not str(value).startswith("data:"):
            issues.append(Issue("external_dependency", f"external dependency: {value}"))

    for image in soup.select("img[src]"):
        src = str(image.get("src", ""))
        if _unsafe_image_source(src):
            issues.append(Issue("unsafe_image_source", f"unsafe image source: {src}"))

    text_content = "\n".join(soup.stripped_strings)
    if UNRESOLVED_RE.search(text_content):
        issues.append(Issue("unresolved_value", "unresolved value in visible HTML"))

    searchable_values = [text_content]
    for element in soup.find_all(True):
        searchable_values.extend(
            str(value)
            for key, value in element.attrs.items()
            if key not in {"src", "style"} and isinstance(value, str)
        )
    if any(LOCAL_PATH_RE.search(value) for value in searchable_values):
        issues.append(Issue("absolute_local_path", "absolute local path in HTML"))

    slides = soup.select("section.slide")
    if slides:
        if any(not slide.has_attr("data-notes") for slide in slides):
            issues.append(Issue("notes_missing", "every slide must include data-notes"))
        script_text = "\n".join(script.get_text() for script in soup.find_all("script"))
        for marker in ("class SlidePresentation", "class PresentMode", "function saveFile"):
            if marker not in script_text:
                issues.append(Issue("runtime_marker_missing", f"missing runtime marker: {marker}"))

    if expected_deck is not None:
        expected_ids = [slide.id for slide in expected_deck.slides]
        actual_ids = [str(slide.get("id", "")) for slide in slides]
        if len(actual_ids) != len(expected_ids):
            issues.append(Issue("slide_count_mismatch", "rendered slide count differs from IR"))
        if actual_ids != expected_ids:
            issues.append(Issue("slide_id_mismatch", "rendered slide IDs differ from IR"))

    return ValidationReport(tuple(issues))
