from __future__ import annotations

from typing import TYPE_CHECKING, Any, Mapping

from kingdee_slide.errors import ContractError

if TYPE_CHECKING:
    from kingdee_slide.validation.issues import ValidationReport


CLASSIFICATIONS = frozenset(
    {
        "01-top-secret",
        "02-confidential",
        "03-secret",
        "04-internal",
        "public",
    }
)
LEGACY_CLASSIFICATION_ALIASES = {
    "内部资料": "04-internal",
    "内部": "04-internal",
    "内部公开": "04-internal",
    "④ 内部公开 请勿外传": "04-internal",
    "④内部公开 请勿外传": "04-internal",
    "④ 内部公开请勿外传": "04-internal",
}


def normalize_classification(
    metadata: Mapping[str, Any],
) -> tuple[dict[str, Any], ValidationReport]:
    from kingdee_slide.validation.issues import Issue, ValidationReport

    normalized = dict(metadata)
    structured = str(normalized.get("classification") or "").strip()
    legacy = str(normalized.get("confidentiality") or "").strip()

    if structured and structured not in CLASSIFICATIONS:
        raise ContractError(f"unknown classification: {structured}")
    legacy_value = ""
    if legacy:
        try:
            legacy_value = LEGACY_CLASSIFICATION_ALIASES[legacy]
        except KeyError as exc:
            raise ContractError(f"unknown confidentiality: {legacy}") from exc
    if structured and legacy_value and structured != legacy_value:
        raise ContractError(
            f"classification conflicts with confidentiality: {structured} != {legacy_value}"
        )

    issues: tuple[Issue, ...] = ()
    if structured:
        value = structured
        source = "explicit"
    elif legacy_value:
        value = legacy_value
        source = "legacy"
    else:
        value = "04-internal"
        source = "default"
        issues = (
            Issue(
                "classification_defaulted",
                "classification missing; defaulted to 04-internal for compatibility",
                "warning",
            ),
        )

    normalized["classification"] = value
    normalized["_classification_source"] = source
    normalized.pop("confidentiality", None)
    return normalized, ValidationReport(issues)


__all__ = [
    "CLASSIFICATIONS",
    "LEGACY_CLASSIFICATION_ALIASES",
    "normalize_classification",
]
