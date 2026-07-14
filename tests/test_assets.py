import json
from pathlib import Path

import pytest

from kingdee_slide.brand.assets import AssetManifestError, load_asset_manifest


ROOT = Path(__file__).resolve().parents[1]


def test_brand_manifest_files_exist_and_match_sha256():
    manifest = load_asset_manifest(ROOT / "assets/brand/manifest.json")
    assert manifest.verify_all().ok
    assert ".DS_Store" not in manifest.files
    assert not any(name.endswith(".zip") for name in manifest.files)


def test_meeting_assets_are_separate_from_brand_assets():
    brand = load_asset_manifest(ROOT / "assets/brand/manifest.json")
    meeting = load_asset_manifest(
        ROOT / "assets/scenarios/meeting-report/2026-midyear/manifest.json"
    )
    assert "meeting-cover" not in brand.assets
    assert "meeting-cover" in meeting.assets


def test_every_asset_declares_license_and_distribution_scope():
    manifest = load_asset_manifest(ROOT / "assets/brand/manifest.json")
    for asset in manifest.assets.values():
        assert asset.license
        assert asset.distribution_scope in {"public", "internal", "local-only"}
        assert asset.source_evidence


def test_publication_rejects_unknown_or_internal_assets():
    manifest = load_asset_manifest(ROOT / "assets/brand/manifest.json")
    report = manifest.validate_distribution("public")
    assert "asset_not_publicly_distributable" in report.codes


def test_asset_data_url_is_offline_and_typed():
    manifest = load_asset_manifest(ROOT / "assets/brand/manifest.json")
    data_url = manifest.data_url("kingdee-blue")
    assert data_url.startswith("data:image/png;base64,")
    assert "http" not in data_url


def test_manifest_rejects_parent_path_traversal(tmp_path):
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "version": 1,
                "assets": {
                    "bad": {
                        "file": "../bad.png",
                        "sha256": "0" * 64,
                        "source": "test",
                        "roles": ["content"],
                        "usage": "test",
                        "license": "unknown",
                        "distribution_scope": "internal",
                        "source_evidence": "test",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(AssetManifestError, match="unsafe asset path"):
        load_asset_manifest(manifest_path)
