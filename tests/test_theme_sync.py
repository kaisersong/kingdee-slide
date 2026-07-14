from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from kingdee_slide.brand.assets import load_asset_manifest
from kingdee_slide.brand.contract import KINGDEE_BRAND
from kingdee_slide.theme_export import (
    DirtyTargetError,
    check_theme,
    compare_exported_theme_contract,
    sync_theme,
)


ROOT = Path(__file__).resolve().parents[1]


def test_theme_sync_writes_standard_brand_only(tmp_path):
    target = tmp_path / "themes/kingdee"
    sync_theme(target)

    assert (target / "reference.md").is_file()
    assert (target / "starter.html").is_file()
    assert (target / "assets/kingdee-blue.png").is_file()
    assert (target / ".kingdee-slide-export.json").is_file()
    assert "meeting-cover" not in (target / "reference.md").read_text(encoding="utf-8")
    assert not list(target.rglob("*meeting*"))
    assert check_theme(target).ok


def test_theme_check_detects_drift(tmp_path):
    target = tmp_path / "themes/kingdee"
    sync_theme(target)
    (target / "starter.html").write_text("drift", encoding="utf-8")

    report = check_theme(target)

    assert not report.ok
    assert "content_drift" in report.codes


def test_theme_check_detects_unmanaged_extra_files(tmp_path):
    target = tmp_path / "themes/kingdee"
    sync_theme(target)
    (target / "unexpected.html").write_text("extra", encoding="utf-8")

    assert "unexpected_extra_file" in check_theme(target).codes


def test_theme_sync_refuses_existing_dirty_target(tmp_path):
    target = tmp_path / "themes/kingdee"
    sync_theme(target)
    (target / "starter.html").write_text("user change", encoding="utf-8")

    with pytest.raises(DirtyTargetError, match="dirty target"):
        sync_theme(target)

    assert (target / "starter.html").read_text(encoding="utf-8") == "user change"


def test_theme_sync_refuses_unmanaged_existing_target(tmp_path):
    target = tmp_path / "themes/kingdee"
    target.mkdir(parents=True)
    (target / "reference.md").write_text("owner content", encoding="utf-8")

    with pytest.raises(DirtyTargetError, match="manifest"):
        sync_theme(target)

    assert (target / "reference.md").read_text(encoding="utf-8") == "owner content"


def test_clean_generated_target_can_be_refreshed_atomically(tmp_path):
    target = tmp_path / "themes/kingdee"
    sync_theme(target)
    before = (target / ".kingdee-slide-export.json").read_bytes()

    result = sync_theme(target)

    assert result.ok
    assert (target / ".kingdee-slide-export.json").read_bytes() == before
    assert not list(target.parent.glob(".kingdee.retired-*"))
    assert not list(target.parent.glob(".kingdee.staged-*"))


def test_theme_export_is_deterministic_and_assets_match_canonical_manifest(tmp_path):
    first = tmp_path / "first/kingdee"
    second = tmp_path / "second/kingdee"
    sync_theme(first)
    sync_theme(second)
    first_manifest = json.loads(
        (first / ".kingdee-slide-export.json").read_text(encoding="utf-8")
    )
    second_manifest = json.loads(
        (second / ".kingdee-slide-export.json").read_text(encoding="utf-8")
    )
    canonical = load_asset_manifest(ROOT / "assets/brand/manifest.json")

    assert first_manifest == second_manifest
    assert first_manifest["brand_contract"] == KINGDEE_BRAND.id
    assert {
        entry["path"] for entry in first_manifest["files"] if entry["path"].startswith("assets/")
    } == {f"assets/{Path(entry.file).name}" for entry in canonical.assets.values()}


def test_slide_creator_rendered_kingdee_tokens_match_canonical_contract(
    tmp_path, monkeypatch
):
    slide_creator = next(
        (
            parent / "slide-creator"
            for parent in ROOT.parents
            if (parent / "slide-creator/scripts/low_context.py").is_file()
        ),
        None,
    )
    if slide_creator is None:
        pytest.skip("local slide-creator integration checkout is unavailable")

    target = tmp_path / "themes/kingdee"
    sync_theme(target)
    scripts = slide_creator / "scripts"
    monkeypatch.syspath_prepend(str(scripts))
    for name in ("low_context", "preset_capabilities"):
        sys.modules.pop(name, None)
    import low_context
    import preset_capabilities

    monkeypatch.setattr(preset_capabilities, "THEMES_DIR", target.parent)
    monkeypatch.setattr(low_context, "THEMES_DIR", target.parent)
    monkeypatch.setattr(low_context, "_relative_to_root", lambda path: str(Path(path)))
    brief = json.loads(
        (slide_creator / "demos/mode-paths/auto-BRIEF.json").read_text(encoding="utf-8")
    )
    brief["style"]["preset"] = "Kingdee"

    html, _, _ = low_context.render_from_brief(brief)
    report = compare_exported_theme_contract(html, KINGDEE_BRAND)

    assert report.ok, report.to_dict()
    assert 'data-preset="Kingdee"' in html
    assert "data:image/" in html
