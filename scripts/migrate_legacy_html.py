from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import tempfile
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from bs4 import BeautifulSoup, Tag

from kingdee_slide.brand.classification import (
    CLASSIFICATIONS,
    LEGACY_CLASSIFICATION_ALIASES,
)
from kingdee_slide.brand.contract import BRAND_PROFILES
from kingdee_slide.errors import ContractError


LegacyKind = Literal[
    "structured-reserved",
    "legacy-v1-verified",
    "legacy-v1-recognized-ineligible",
    "legacy-v0-compatible",
    "malformed-kingdee",
    "ordinary",
]
_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_YEAR_TITLE_RE = re.compile(
    r"^(?P<year>[0-9]{4})(?:年(?!度)|[./·-]|[ \t]+)"
    r"[ \t]*(?P<title>\S(?:.*\S)?)$"
)
_STRUCTURED_IDS = frozenset(
    {"kingdee-doc", "kingdee-static-fallback", "kingdee-editor-root"}
)
_STRUCTURED_BODY_HASHES = frozenset(
    {"data-document-hash", "data-static-snapshot-hash", "data-integrity-hash"}
)
_COVER_FIELDS = frozenset(
    {
        "title",
        "subtitle",
        "speaker",
        "department",
        "meeting_group",
        "edition",
        "date_location",
        "classification",
        "confidentiality",
    }
)
_REPORT_KEYS = frozenset(
    {
        "code",
        "kind",
        "field",
        "selector",
        "count",
        "digest",
        "copies",
        "inputSha256",
        "outputSha256",
        "confirmationOption",
        "confirmed",
        "executedAt",
    }
)


@dataclass(frozen=True)
class LegacyMigrationResult:
    ok: bool
    html: str | None
    report: tuple[dict[str, Any], ...]


def _normalized_text(value: str) -> str:
    return unicodedata.normalize(
        "NFC",
        value.replace("\r\n", "\n").replace("\r", "\n"),
    )


def _text_digest(value: str) -> str:
    return "sha256:" + hashlib.sha256(
        _normalized_text(value).encode("utf-8")
    ).hexdigest()


def _timestamp(value: datetime) -> str:
    if (
        not isinstance(value, datetime)
        or value.tzinfo is None
        or value.utcoffset() is None
    ):
        raise ContractError("executed_at must be an aware UTC datetime")
    normalized = value.astimezone(timezone.utc)
    if normalized.microsecond:
        raise ContractError("executed_at must have whole-second precision")
    return normalized.strftime("%Y-%m-%dT%H:%M:%SZ")


def _report_item(**values: Any) -> dict[str, Any]:
    unknown = set(values) - _REPORT_KEYS
    if unknown:
        raise AssertionError(f"migration report key is not closed: {sorted(unknown)}")
    return values


def _result(
    *,
    ok: bool,
    html: str | None = None,
    report: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
) -> LegacyMigrationResult:
    return LegacyMigrationResult(ok=ok, html=html, report=tuple(report))


def _soup(html: str) -> BeautifulSoup:
    if not isinstance(html, str):
        raise TypeError("legacy HTML must be text")
    return BeautifulSoup(html, "html.parser")


def _has_structured_marker(soup: BeautifulSoup) -> bool:
    if soup.find(id=lambda value: value in _STRUCTURED_IDS) is not None:
        return True
    if soup.select_one('script[type="application/kingdee-slide+json"]') is not None:
        return True
    for node in soup.find_all(True):
        if any(str(name).startswith("data-kd-") for name in node.attrs):
            return True
    body = soup.body
    return bool(body and any(name in body.attrs for name in _STRUCTURED_BODY_HASHES))


def _sentinel_state(soup: BeautifulSoup) -> tuple[bool, bool]:
    body = soup.body
    preset = bool(body and body.get("data-preset") == "Kingdee")
    viewports = soup.select('.deck-viewport[aria-label="Kingdee presentation"]')
    return preset, len(viewports) == 1


def _core_is_valid(body: Tag, *, require_deck_hash: bool) -> bool:
    scenario = body.get("data-scenario")
    if scenario not in {"standard", "meeting-report"}:
        return False
    if not str(body.get("data-deck-id") or ""):
        return False
    if body.get("data-policy-version") != "1":
        return False
    if body.get("data-brand-contract") not in BRAND_PROFILES:
        return False
    if body.get("data-classification") not in CLASSIFICATIONS:
        return False
    if body.get("data-source-trace-coverage") not in {
        "complete",
        "partial",
        "missing",
    }:
        return False
    if body.get("data-source-fact-assurance") not in {
        "rendered-source",
        "primary-source-verified",
        "unverified",
    }:
        return False
    if not _HEX_RE.fullmatch(str(body.get("data-structure-sha256") or "")):
        return False
    deck_hash = body.get("data-deck-sha256")
    if require_deck_hash:
        return bool(_HEX_RE.fullmatch(str(deck_hash or "")))
    return deck_hash is None


def classify_legacy_html(html: str) -> LegacyKind:
    soup = _soup(html)
    if _has_structured_marker(soup):
        return "structured-reserved"
    body = soup.body
    if body is None:
        return "ordinary"

    artifact_nodes = soup.select("[data-kingdee-artifact]")
    version_nodes = soup.select("[data-kingdee-artifact-version]")
    state_nodes = soup.select("[data-editor-state]")
    artifact_present = bool(artifact_nodes)
    version_present = bool(version_nodes)
    preset, viewport = _sentinel_state(soup)
    if artifact_present or version_present:
        if (
            artifact_nodes != [body]
            or version_nodes != [body]
            or body.get("data-kingdee-artifact") != "legacy"
            or body.get("data-kingdee-artifact-version") != "1"
            or any(node is not body for node in state_nodes)
            or not preset
            or not viewport
        ):
            return "malformed-kingdee"
        editor_state = body.get("data-editor-state")
        source_status = body.get("data-source-trace-status")
        coverage = body.get("data-source-trace-coverage")
        assurance = body.get("data-source-fact-assurance")
        if (
            editor_state == "verified"
            and source_status == "verified"
            and coverage == "complete"
            and assurance in {"rendered-source", "primary-source-verified"}
            and _core_is_valid(body, require_deck_hash=True)
        ):
            return "legacy-v1-verified"
        if (
            editor_state
            in {
                "validation-required",
                "edited-unvalidated",
                "integrity-error",
            }
            and source_status == "unverified"
            and coverage in {"complete", "partial", "missing"}
            and assurance
            in {"rendered-source", "primary-source-verified", "unverified"}
            and _core_is_valid(body, require_deck_hash=False)
        ):
            return "legacy-v1-recognized-ineligible"
        return "malformed-kingdee"

    if preset or viewport:
        if not preset or not viewport or state_nodes:
            return "malformed-kingdee"
        if not _core_is_valid(body, require_deck_hash=True):
            return "malformed-kingdee"
        source_status = body.get("data-source-trace-status")
        if body.get("data-scenario") == "standard":
            valid_status = source_status in {"complete", "partial", "missing"}
        else:
            valid_status = source_status in {"verified", "unverified", "missing"}
        return "legacy-v0-compatible" if valid_status else "malformed-kingdee"
    return "ordinary"


def _failure(
    code: str,
    *,
    kind: str = "error",
    selector: str | None = None,
    count: int | None = None,
    field: str | None = None,
    executed_at: str,
) -> LegacyMigrationResult:
    values: dict[str, Any] = {"code": code, "kind": kind, "executedAt": executed_at}
    if selector is not None:
        values["selector"] = selector
    if count is not None:
        values["count"] = count
    if field is not None:
        values["field"] = field
    return _result(ok=False, report=[_report_item(**values)])


def _unique_nodes(
    root: Tag | BeautifulSoup,
    selector: str,
    *,
    executed_at: str,
) -> tuple[list[Tag] | None, LegacyMigrationResult | None]:
    nodes = root.select(selector)
    if len(nodes) > 1:
        return None, _failure(
            "duplicate-binding",
            selector=selector,
            count=len(nodes),
            executed_at=executed_at,
        )
    return nodes, None


def _cover_fields(
    soup: BeautifulSoup,
    *,
    scenario: str,
    executed_at: str,
) -> tuple[dict[str, Tag] | None, LegacyMigrationResult | None]:
    covers = soup.select('.slide[data-role="cover"]')
    if len(covers) != 1:
        return None, _failure(
            "cover-count",
            selector='.slide[data-role="cover"]',
            count=len(covers),
            executed_at=executed_at,
        )
    cover = covers[0]
    fields: dict[str, Tag] = {}
    allowed = set(_COVER_FIELDS)
    if scenario == "meeting-report":
        allowed.add("year")
    for node in cover.select("[data-cover-field]"):
        if node.find_parent(attrs={"data-cover-field": True}) is not None:
            return None, _failure(
                "nested-cover-field",
                selector="[data-cover-field] [data-cover-field]",
                executed_at=executed_at,
            )
        field = str(node.get("data-cover-field") or "")
        if field not in allowed:
            return None, _failure(
                "unknown-cover-field",
                field=field,
                selector="[data-cover-field]",
                executed_at=executed_at,
            )
        if field in fields:
            return None, _failure(
                "duplicate-cover-field",
                field=field,
                selector=f'[data-cover-field="{field}"]',
                count=2,
                executed_at=executed_at,
            )
        fields[field] = node
    return fields, None


def _cover_bindings_are_canonical(
    soup: BeautifulSoup,
    *,
    scenario: str,
    executed_at: str,
) -> LegacyMigrationResult | None:
    cover = soup.select_one('.slide[data-role="cover"]')
    if cover is None:
        return _failure(
            "cover-count",
            selector='.slide[data-role="cover"]',
            count=0,
            executed_at=executed_at,
        )
    classification_count = len(
        cover.select('[data-cover-field="classification"]')
    )
    confidentiality_count = len(
        cover.select('[data-cover-field="confidentiality"]')
    )
    year_count = len(cover.select('[data-cover-field="year"]'))
    expected_year_count = 1 if scenario == "meeting-report" else 0
    if (
        classification_count != 1
        or confidentiality_count != 0
        or year_count != expected_year_count
    ):
        return _failure(
            "cover-binding-output-invalid",
            selector="[data-cover-field]",
            executed_at=executed_at,
        )
    return None


def _classification_value(value: str) -> str | None:
    normalized = value.strip()
    if normalized in CLASSIFICATIONS:
        return normalized
    if normalized in LEGACY_CLASSIFICATION_ALIASES:
        return LEGACY_CLASSIFICATION_ALIASES[normalized]
    for brand in BRAND_PROFILES.values():
        for key, label in brand.classification_labels.items():
            if label and normalized == label:
                return key
    return None


def _normalize_classification_binding(
    soup: BeautifulSoup,
    fields: dict[str, Tag],
    *,
    executed_at: str,
) -> LegacyMigrationResult | None:
    body = soup.body
    assert body is not None
    declared = _classification_value(str(body.get("data-classification") or ""))
    canonical_node = fields.get("classification")
    legacy_node = fields.get("confidentiality")
    if canonical_node is None and legacy_node is None:
        return _failure(
            "classification-conflict",
            field="classification",
            executed_at=executed_at,
        )

    def bound_value(node: Tag | None) -> str | None:
        if node is None:
            return None
        text = node.get_text("", strip=False)
        if not text.strip() and declared == "public":
            return "public"
        return _classification_value(text)

    canonical = bound_value(canonical_node)
    legacy = bound_value(legacy_node)
    if declared is None or (
        canonical_node is not None and canonical is None
    ) or (
        legacy_node is not None and legacy is None
    ):
        return _failure(
            "classification-conflict",
            field="classification",
            executed_at=executed_at,
        )
    values = [value for value in (declared, canonical, legacy) if value is not None]
    if not values or len(set(values)) != 1:
        return _failure(
            "classification-conflict",
            field="classification",
            executed_at=executed_at,
        )
    value = values[0]
    if canonical_node is None:
        if legacy_node is None:
            return _failure(
                "classification-conflict",
                field="classification",
                executed_at=executed_at,
            )
        legacy_node["data-cover-field"] = "classification"
        canonical_node = legacy_node
    elif legacy_node is not None:
        legacy_node.decompose()
    canonical_node.string = BRAND_PROFILES[
        str(body["data-brand-contract"])
    ].classification_labels[value]
    body["data-classification"] = value
    return None


def _year_prefix(value: str) -> tuple[int, str] | None:
    normalized = _normalized_text(value)
    matches = re.findall(r"[0-9]{4}", normalized)
    if len(matches) > 1:
        raise ValueError("multiple-year")
    matched = _YEAR_TITLE_RE.fullmatch(normalized)
    if matched is None:
        if re.match(r"^[0-9]{1,3}年", normalized) or re.match(
            r"^[0-9]{4}",
            normalized,
        ):
            raise ValueError("malformed-year")
        return None
    title = matched.group("title")
    if title[0] in "./·-":
        raise ValueError("malformed-year")
    return int(matched.group("year")), title


def _normalize_meeting_year(
    soup: BeautifulSoup,
    fields: dict[str, Tag],
    *,
    executed_at: str,
) -> LegacyMigrationResult | None:
    candidates: list[int] = []
    title_remainder: str | None = None
    year_node = fields.get("year")
    if year_node is not None:
        value = _normalized_text(year_node.get_text("", strip=False))
        if not re.fullmatch(r"[0-9]{4}", value):
            return _failure("year-invalid", field="year", executed_at=executed_at)
        candidates.append(int(value))
    for field in ("date_location", "title"):
        node = fields.get(field)
        if node is None:
            continue
        value = _normalized_text(node.get_text("", strip=False))
        if not value.strip():
            return _failure(
                "year-invalid",
                field=field,
                executed_at=executed_at,
            )
        try:
            parsed = _year_prefix(value)
        except ValueError:
            return _failure(
                "year-invalid",
                field=field,
                executed_at=executed_at,
            )
        if parsed is None:
            continue
        candidates.append(parsed[0])
        if field == "title":
            title_remainder = parsed[1]
    if not candidates or any(not 1900 <= value <= 2099 for value in candidates):
        return _failure("year-invalid", field="year", executed_at=executed_at)
    if len(set(candidates)) != 1:
        return _failure("year-conflict", field="year", executed_at=executed_at)
    year = str(candidates[0])
    if year_node is None:
        title_node = fields.get("title")
        if title_node is None:
            return _failure("year-binding-missing", field="year", executed_at=executed_at)
        year_node = soup.new_tag("div")
        year_node["data-cover-field"] = "year"
        title_node.insert_before(year_node)
    year_node.string = year
    if title_remainder is not None:
        title_node = fields["title"]
        title_node.string = title_remainder
        cover = title_node.find_parent(attrs={"data-role": "cover"})
        if cover is not None:
            cover["data-slide-title"] = title_remainder
    return None


def _closing_report(
    soup: BeautifulSoup,
    *,
    confirmed: bool,
    executed_at: str,
) -> tuple[list[dict[str, Any]] | None, LegacyMigrationResult | None]:
    closings = soup.select('.slide[data-role="closing"]')
    if len(closings) != 1:
        return None, _failure(
            "closing-count",
            selector='.slide[data-role="closing"]',
            count=len(closings),
            executed_at=executed_at,
        )
    closing = closings[0]
    if closing.select_one("[data-source-ref]") is not None:
        return None, _failure(
            "unknown-closing-structure",
            selector="[data-source-ref]",
            executed_at=executed_at,
        )

    for node in closing.find_all(True):
        classes = set(node.get("class", []))
        parent_classes = (
            set(node.parent.get("class", []))
            if isinstance(node.parent, Tag)
            else set()
        )
        attributes = set(node.attrs)
        known = (
            (
                node.name == "div"
                and classes == {"slide-shell"}
                and attributes == {"class"}
            )
            or (
                node.name == "img"
                and classes in ({"brand-logo"}, {"closing-wordmark"})
                and attributes == {"class", "src", "alt"}
                and not list(node.children)
            )
            or (
                node.name == "footer"
                and classes == {"page-footer"}
                and attributes == {"class"}
            )
            or (
                node.name == "span"
                and parent_classes == {"page-footer"}
                and attributes <= {"data-type-role"}
            )
            or (
                node.name == "div"
                and classes == {"closing-content"}
                and attributes == {"class"}
            )
            or (
                node.name == "h2"
                and "closing-title" in classes
                and classes <= {"closing-title", "editable"}
                and attributes <= {"class", "data-type-role"}
            )
            or (
                node.name == "p"
                and "closing-subtitle" in classes
                and classes <= {"closing-subtitle", "editable"}
                and attributes <= {"class", "data-type-role"}
            )
        )
        if not known:
            return None, _failure(
                "unknown-closing-structure",
                selector=".slide[data-role=closing] > *",
                executed_at=executed_at,
            )
    wrappers = closing.select(".closing-content")
    if len(wrappers) > 1:
        return None, _failure(
            "duplicate-binding",
            selector=".closing-content",
            count=len(wrappers),
            executed_at=executed_at,
        )
    if wrappers:
        wrapper = wrappers[0]
        if set(wrapper.attrs) != {"class"}:
            return None, _failure(
                "unknown-closing-structure",
                selector=".closing-content",
                executed_at=executed_at,
            )
        if any(
            str(text).strip()
            for text in wrapper.find_all(string=True, recursive=False)
        ):
            return None, _failure(
                "unknown-closing-structure",
                selector=".closing-content",
                executed_at=executed_at,
            )
        if any(
            not isinstance(child, Tag)
            or not set(child.get("class", []))
            & {"closing-title", "closing-subtitle"}
            for child in wrapper.children
            if not (isinstance(child, str) and not child.strip())
        ):
            return None, _failure(
                "unknown-closing-structure",
                selector=".closing-content",
                executed_at=executed_at,
            )
    for wordmark in closing.select(".closing-wordmark"):
        if (
            wordmark.name != "img"
            or set(wordmark.attrs) != {"class", "src", "alt"}
            or list(wordmark.children)
        ):
            return None, _failure(
                "unknown-closing-structure",
                selector=".closing-wordmark",
                executed_at=executed_at,
            )

    titles = closing.select(".closing-title")
    subtitles = closing.select(".closing-subtitle")
    if len(titles) > 1 or len(subtitles) > 1:
        return None, _failure(
            "duplicate-binding",
            selector=".closing-title,.closing-subtitle",
            count=max(len(titles), len(subtitles)),
            executed_at=executed_at,
        )
    if "data-slide-title" not in closing.attrs and not titles:
        return None, _failure(
            "closing-title-authority-missing",
            field="title",
            executed_at=executed_at,
        )
    attribute_title = _normalized_text(str(closing.get("data-slide-title") or ""))
    node_title = (
        _normalized_text(titles[0].get_text("", strip=False)) if titles else ""
    )
    if attribute_title and node_title and attribute_title != node_title:
        return None, _failure(
            "closing-copy-conflict",
            field="title",
            executed_at=executed_at,
        )
    title = attribute_title or node_title
    subtitle = (
        _normalized_text(subtitles[0].get_text("", strip=False))
        if subtitles
        else ""
    )
    notes = _normalized_text(str(closing.get("data-notes") or ""))
    copies = {
        "title": [
            token
            for token, present in (
                ("data-slide-title", bool(attribute_title)),
                ("closing-title", bool(node_title)),
            )
            if present
        ],
        "subtitle": ["closing-subtitle"] if subtitle else [],
        "notes": ["data-notes"] if notes else [],
    }
    report: list[dict[str, Any]] = []
    for field, value, baseline in (
        ("title", title, "谢谢"),
        ("subtitle", subtitle, ""),
        ("notes", notes, ""),
    ):
        if not value or value == baseline:
            continue
        report.append(
            _report_item(
                code="standard-closing-content-removal",
                kind="confirmation",
                field=field,
                digest=_text_digest(value),
                copies=copies[field],
                confirmationOption="--confirm-remove-standard-closing-content",
                confirmed=confirmed,
                executedAt=executed_at,
            )
        )
    if report and not confirmed:
        return None, _result(ok=False, report=report)

    closing["data-slide-title"] = "谢谢"
    closing["data-notes"] = ""
    for wrapper in closing.select(".closing-content"):
        wrapper.decompose()
    for node in closing.select(".closing-title,.closing-subtitle"):
        node.decompose()
    return report, None


def migrate_legacy_html_text(
    html: str,
    *,
    confirm_remove_standard_closing_content: bool = False,
    executed_at: datetime,
) -> LegacyMigrationResult:
    timestamp = _timestamp(executed_at)
    try:
        html.encode("utf-8")
    except UnicodeError:
        return _failure(
            "legacy-input-invalid",
            executed_at=timestamp,
        )
    kind = classify_legacy_html(html)
    if kind not in {"legacy-v1-verified", "legacy-v0-compatible"}:
        return _failure(
            "legacy-kind-not-migratable",
            kind=kind,
            executed_at=timestamp,
        )
    soup = _soup(html)
    body = soup.body
    assert body is not None
    scenario = str(body["data-scenario"])
    fields, failure = _cover_fields(
        soup,
        scenario=scenario,
        executed_at=timestamp,
    )
    if failure is not None:
        return failure
    assert fields is not None
    classification_failure = _normalize_classification_binding(
        soup,
        fields,
        executed_at=timestamp,
    )
    if classification_failure is not None:
        return classification_failure
    if scenario == "meeting-report":
        year_failure = _normalize_meeting_year(
            soup,
            fields,
            executed_at=timestamp,
        )
        if year_failure is not None:
            return year_failure
        closing_report: list[dict[str, Any]] = []
    else:
        closing_report, closing_failure = _closing_report(
            soup,
            confirmed=confirm_remove_standard_closing_content,
            executed_at=timestamp,
        )
        if closing_failure is not None:
            return closing_failure
        assert closing_report is not None
    cover_failure = _cover_bindings_are_canonical(
        soup,
        scenario=scenario,
        executed_at=timestamp,
    )
    if cover_failure is not None:
        return cover_failure

    body["data-kingdee-artifact"] = "legacy"
    body["data-kingdee-artifact-version"] = "1"
    body["data-editor-state"] = "validation-required"
    body["data-source-trace-status"] = "unverified"
    body["data-source-trace-coverage"] = "partial"
    body["data-source-fact-assurance"] = "unverified"
    body.attrs.pop("data-deck-sha256", None)
    output = str(soup)
    input_hash = hashlib.sha256(html.encode("utf-8")).hexdigest()
    output_hash = hashlib.sha256(output.encode("utf-8")).hexdigest()
    closing_report.append(
        _report_item(
            code="legacy-migration-complete",
            kind="result",
            inputSha256=input_hash,
            outputSha256=output_hash,
            confirmed=confirm_remove_standard_closing_content,
            executedAt=timestamp,
        )
    )
    return _result(ok=True, html=output, report=closing_report)


def migrate_legacy_file(
    input_path: Path,
    output_path: Path,
    *,
    html: str | None = None,
    confirm_remove_standard_closing_content: bool = False,
    executed_at: datetime,
) -> LegacyMigrationResult:
    if html is not None:
        source = html
    else:
        input_error = False
        try:
            source = Path(input_path).read_text(encoding="utf-8")
        except UnicodeError:
            return _failure(
                "legacy-input-invalid",
                executed_at=_timestamp(executed_at),
            )
        except OSError:
            input_error = True
            source = ""
        if input_error:
            raise OSError("legacy migration input read failed") from None
    result = migrate_legacy_html_text(
        source,
        confirm_remove_standard_closing_content=(
            confirm_remove_standard_closing_content
        ),
        executed_at=executed_at,
    )
    if not result.ok or result.html is None:
        return result
    target = Path(output_path)
    descriptor: int | None = None
    temporary_name: str | None = None
    output_error = False
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{target.name}.",
            suffix=".tmp",
            dir=target.parent,
        )
        handle = os.fdopen(descriptor, "w", encoding="utf-8", newline="\n")
        descriptor = None
        with handle:
            handle.write(result.html)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, target)
        temporary_name = None
    except OSError:
        output_error = True
    except BaseException:
        if descriptor is not None:
            try:
                os.close(descriptor)
            except OSError:
                pass
        if temporary_name is not None:
            try:
                os.unlink(temporary_name)
            except OSError:
                pass
        raise
    if output_error:
        if descriptor is not None:
            try:
                os.close(descriptor)
            except OSError:
                pass
        if temporary_name is not None:
            try:
                os.unlink(temporary_name)
            except OSError:
                pass
        raise OSError("legacy migration output write failed") from None
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Migrate verified Kingdee legacy HTML")
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--confirm-remove-standard-closing-content",
        action="store_true",
    )
    arguments = parser.parse_args(argv)
    executed_at = datetime.now(timezone.utc).replace(microsecond=0)
    try:
        result = migrate_legacy_file(
            arguments.input,
            arguments.output,
            confirm_remove_standard_closing_content=(
                arguments.confirm_remove_standard_closing_content
            ),
            executed_at=executed_at,
        )
    except OSError:
        result = _failure(
            "legacy-io-failed",
            executed_at=_timestamp(executed_at),
        )
    print(json.dumps(result.report, ensure_ascii=False, separators=(",", ":")))
    return 0 if result.ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
