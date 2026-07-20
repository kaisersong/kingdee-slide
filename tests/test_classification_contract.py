import pytest

from kingdee_slide.errors import ContractError


def _normalize(metadata):
    try:
        from kingdee_slide.brand.classification import normalize_classification
    except ModuleNotFoundError:
        pytest.fail("classification contract module is missing")
    return normalize_classification(metadata)


@pytest.mark.parametrize(
    "legacy",
    ("内部资料", "内部", "④ 内部公开 请勿外传"),
)
def test_known_legacy_confidentiality_aliases_migrate_to_internal(legacy):
    metadata, report = _normalize({"confidentiality": legacy})

    assert metadata["classification"] == "04-internal"
    assert metadata["_classification_source"] == "legacy"
    assert report.ok
    assert "classification_defaulted" not in report.codes


def test_missing_classification_defaults_to_internal_with_auditable_warning():
    metadata, report = _normalize({})

    assert metadata["classification"] == "04-internal"
    assert metadata["_classification_source"] == "default"
    assert "classification_defaulted" in report.codes
    assert report.ok


@pytest.mark.parametrize(
    "classification",
    ("public", "01-top-secret", "02-confidential", "03-secret", "04-internal"),
)
def test_explicit_classifications_are_preserved(classification):
    metadata, report = _normalize({"classification": classification})

    assert metadata["classification"] == classification
    assert metadata["_classification_source"] == "explicit"
    assert report.ok


def test_conflicting_structured_and_legacy_classification_is_fatal():
    with pytest.raises(ContractError, match="classification conflicts"):
        _normalize(
            {
                "classification": "public",
                "confidentiality": "内部资料",
            }
        )


def test_unknown_legacy_classification_is_fatal():
    with pytest.raises(ContractError, match="unknown confidentiality"):
        _normalize({"confidentiality": "仅供合作伙伴"})
