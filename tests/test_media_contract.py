from __future__ import annotations

import base64
import json
import os
import re
from pathlib import Path

import pytest
from PIL import Image

from kingdee_slide.errors import ContractError
from kingdee_slide.media import (
    INLINE_IMAGE_MAX_BYTES,
    canonical_bundle_id,
    prepare_media_input,
    validate_media_package,
)


def _raw_component(kind: str, data: dict[str, object]) -> dict[str, object]:
    return {
        "metadata": {"title": "媒体契约"},
        "sections": [
            {
                "title": "演示",
                "slides": [
                    {
                        "title": "媒体可离线播放",
                        "components": [{"kind": kind, "data": data}],
                    }
                ],
            }
        ],
    }


def _png(path: Path, *, large: bool = False) -> bytes:
    if large:
        payload = os.urandom(1024 * 1024 * 3)
        image = Image.frombytes("RGB", (1024, 1024), payload)
    else:
        image = Image.new("RGB", (24, 24), "#1771EB")
    image.save(path, format="PNG")
    return path.read_bytes()


def _fake_mp4(path: Path) -> bytes:
    payload = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2mp41" + b"media"
    path.write_bytes(payload)
    return payload


def test_inline_threshold_is_inclusive_and_fixed():
    assert INLINE_IMAGE_MAX_BYTES == 512 * 1024


def test_canonical_bundle_id_has_a_cross_platform_golden_vector():
    digest = "a" * 64
    core = {
        "schema_version": "1.0",
        "deck_file": "经营 汇报.html",
        "inline_image_max_bytes": INLINE_IMAGE_MAX_BYTES,
        "assets": [
            {
                "role": "image",
                "path": f"images/{digest}.png",
                "mime_type": "image/png",
                "byte_size": 3,
                "sha256": digest,
                "source_name": "图.png",
            }
        ],
    }

    assert canonical_bundle_id(core) == "b-34c00bf52b7b"
    reordered = {key: core[key] for key in reversed(tuple(core))}
    assert canonical_bundle_id(reordered) == "b-34c00bf52b7b"


def test_small_image_is_inlined_without_a_sidecar(tmp_path: Path):
    image = tmp_path / "小图.png"
    payload = _png(image)
    assert len(payload) <= INLINE_IMAGE_MAX_BYTES

    prepared = prepare_media_input(
        _raw_component("image", {"file": image.name, "alt": "小图"}),
        source_root=tmp_path,
        output_name="经营 汇报.html",
    )

    data = prepared.payload["sections"][0]["slides"][0]["components"][0]["data"]
    assert data["src"].startswith("data:image/png;base64,")
    assert "file" not in data
    assert prepared.bundle is None


def test_large_image_uses_unicode_safe_hashed_sidecar(tmp_path: Path):
    image = tmp_path / "大图.png"
    payload = _png(image, large=True)
    assert len(payload) > INLINE_IMAGE_MAX_BYTES

    prepared = prepare_media_input(
        _raw_component("image", {"file": image.name, "alt": "大图"}),
        source_root=tmp_path,
        output_name="经营 汇报.html",
    )
    data = prepared.payload["sections"][0]["slides"][0]["components"][0]["data"]

    assert prepared.bundle is not None
    assert re.fullmatch(
        r"\./%E7%BB%8F%E8%90%A5%20%E6%B1%87%E6%8A%A5\.assets/"
        r"b-[0-9a-f]{12}/images/[0-9a-f]{64}\.png",
        data["src"],
    )
    assert str(tmp_path) not in json.dumps(prepared.payload, ensure_ascii=False)

    stage = tmp_path / "stage"
    bundle_path = prepared.bundle.materialize(stage)
    manifest = json.loads((bundle_path / "media-manifest.json").read_text("utf-8"))
    assert manifest["bundle_id"] == prepared.bundle.bundle_id
    assert manifest["assets"][0]["byte_size"] == len(payload)
    assert (bundle_path / manifest["assets"][0]["path"]).read_bytes() == payload


def test_large_preinlined_data_url_is_externalized(tmp_path: Path):
    image = tmp_path / "large.png"
    payload = _png(image, large=True)
    source = "data:image/png;base64," + base64.b64encode(payload).decode("ascii")

    prepared = prepare_media_input(
        _raw_component("image", {"src": source, "alt": "大图"}),
        source_root=tmp_path,
        output_name="deck.html",
    )
    data = prepared.payload["sections"][0]["slides"][0]["components"][0]["data"]

    assert prepared.bundle is not None
    assert data["src"].startswith("./deck.assets/b-")
    assert not data["src"].startswith("data:")


def test_video_poster_and_caption_are_packaged_by_role(tmp_path: Path):
    video = tmp_path / "演示.mp4"
    _fake_mp4(video)
    poster = tmp_path / "海报.png"
    _png(poster)
    captions = tmp_path / "演示.zh-CN.vtt"
    captions.write_text("WEBVTT\n\n00:00.000 --> 00:01.000\n演示\n", encoding="utf-8")

    prepared = prepare_media_input(
        _raw_component(
            "video",
            {
                "file": video.name,
                "poster_file": poster.name,
                "captions_file": captions.name,
                "alt": "产品演示",
                "caption": "离线播放",
            },
        ),
        source_root=tmp_path,
        output_name="产品演示.html",
    )
    data = prepared.payload["sections"][0]["slides"][0]["components"][0]["data"]

    assert data["src"].endswith(".mp4")
    assert data["poster"].startswith("data:image/png;base64,")
    assert data["captions"].startswith("data:text/vtt;base64,")
    assert not {"file", "poster_file", "captions_file"}.intersection(data)
    assert prepared.bundle is not None
    assert {asset.role for asset in prepared.bundle.assets} == {"video"}


def test_caption_requires_at_least_one_webvtt_cue(tmp_path: Path):
    video = tmp_path / "demo.mp4"
    _fake_mp4(video)
    captions = tmp_path / "empty.vtt"
    captions.write_text("WEBVTT\n", encoding="utf-8")

    with pytest.raises(ContractError, match="caption cue"):
        prepare_media_input(
            _raw_component(
                "video",
                {"file": video.name, "captions_file": captions.name, "alt": "演示"},
            ),
            source_root=tmp_path,
            output_name="deck.html",
        )


@pytest.mark.parametrize(
    ("kind", "data", "message"),
    [
        ("image", {"file": "https://example.com/a.png"}, "local media path"),
        ("image", {"file": "missing.png"}, "media source not found"),
        ("video", {"file": "bad.mov"}, "unsupported video format"),
    ],
)
def test_media_sources_fail_closed(
    tmp_path: Path,
    kind: str,
    data: dict[str, object],
    message: str,
):
    if data.get("file") == "bad.mov":
        (tmp_path / "bad.mov").write_bytes(b"not-video")
    with pytest.raises(ContractError, match=message):
        prepare_media_input(
            _raw_component(kind, data),
            source_root=tmp_path,
            output_name="deck.html",
        )


def test_source_inside_target_sidecar_is_rejected(tmp_path: Path):
    sidecar = tmp_path / "deck.assets"
    sidecar.mkdir()
    image = sidecar / "source.png"
    _png(image)

    with pytest.raises(ContractError, match="inside target sidecar"):
        prepare_media_input(
            _raw_component("image", {"file": str(image), "alt": "危险来源"}),
            source_root=tmp_path,
            output_name="deck.html",
        )


def test_source_inside_output_sidecar_is_rejected_when_output_has_another_parent(
    tmp_path: Path,
):
    source_root = tmp_path / "source"
    output_root = tmp_path / "export"
    source_root.mkdir()
    sidecar = output_root / "deck.assets"
    sidecar.mkdir(parents=True)
    image = sidecar / "source.png"
    _png(image)

    with pytest.raises(ContractError, match="inside target sidecar"):
        prepare_media_input(
            _raw_component("image", {"file": str(image), "alt": "危险来源"}),
            source_root=source_root,
            output_root=output_root,
            output_name="deck.html",
        )


def test_package_validation_rejects_tamper_extra_file_and_symlink(tmp_path: Path):
    image = tmp_path / "large.png"
    _png(image, large=True)
    prepared = prepare_media_input(
        _raw_component("image", {"file": image.name, "alt": "大图"}),
        source_root=tmp_path,
        output_name="deck.html",
    )
    assert prepared.bundle is not None
    bundle = prepared.bundle.materialize(tmp_path)
    src = prepared.payload["sections"][0]["slides"][0]["components"][0]["data"]["src"]
    manifest_url = prepared.bundle.manifest_url
    html = (
        '<!doctype html><html><body '
        f'data-media-manifest="{manifest_url}"><img src="{src}" alt="大图"></body></html>'
    )
    artifact = tmp_path / "deck.html"
    artifact.write_text(html, encoding="utf-8")

    assert validate_media_package(artifact, html).ok

    empty_directory = bundle / "private"
    empty_directory.mkdir()
    assert "media_bundle_extra_directory" in validate_media_package(artifact, html).codes
    empty_directory.rmdir()

    extra = bundle / "private.txt"
    extra.write_text("hidden", encoding="utf-8")
    assert "media_bundle_extra_file" in validate_media_package(artifact, html).codes
    extra.unlink()

    media_file = next((bundle / "images").iterdir())
    original = media_file.read_bytes()
    media_file.write_bytes(original + b"tampered")
    assert "media_digest_mismatch" in validate_media_package(artifact, html).codes
    media_file.write_bytes(original)

    manifest_path = bundle / "media-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["schema_version"] = "2.0"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    assert "media_schema_version" in validate_media_package(artifact, html).codes
    manifest["schema_version"] = "1.0"
    manifest["inline_image_max_bytes"] = 1
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    assert "media_inline_threshold" in validate_media_package(artifact, html).codes
    manifest["inline_image_max_bytes"] = INLINE_IMAGE_MAX_BYTES
    manifest["assets"][0]["mime_type"] = "video/mp4"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    assert "media_mime_mismatch" in validate_media_package(artifact, html).codes
    manifest["assets"][0]["mime_type"] = "image/png"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    replacement = tmp_path / "replacement.png"
    replacement.write_bytes(original)
    media_file.unlink()
    media_file.symlink_to(replacement)
    assert "media_symlink" in validate_media_package(artifact, html).codes
