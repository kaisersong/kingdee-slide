from __future__ import annotations

import base64
import binascii
import copy
import hashlib
import io
import json
import os
import re
import stat
import unicodedata
import warnings
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Mapping
from urllib.parse import quote, unquote_to_bytes, urlsplit

from bs4 import BeautifulSoup
from PIL import Image, UnidentifiedImageError

from kingdee_slide.brand.icons import validate_svg_bytes
from kingdee_slide.errors import ContractError
from kingdee_slide.validation.issues import Issue, ValidationReport


INLINE_IMAGE_MAX_BYTES = 512 * 1024
INLINE_CAPTION_MAX_BYTES = 1024 * 1024
MAX_DECODED_IMAGE_DATA_BYTES = 64 * 1024 * 1024
MEDIA_SCHEMA_VERSION = "1.0"
BUNDLE_RE = re.compile(r"b-[0-9a-f]{12}")
DIGEST_RE = re.compile(r"[0-9a-f]{64}")

IMAGE_TYPES = {
    ".png": ("image/png", "PNG"),
    ".jpg": ("image/jpeg", "JPEG"),
    ".jpeg": ("image/jpeg", "JPEG"),
    ".webp": ("image/webp", "WEBP"),
    ".gif": ("image/gif", "GIF"),
    ".svg": ("image/svg+xml", "SVG"),
}
MIME_EXTENSIONS = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/svg+xml": ".svg",
}
VIDEO_TYPES = {
    ".mp4": "video/mp4",
    ".webm": "video/webm",
}
ROLE_DIRECTORIES = {
    "image": "images",
    "video": "videos",
    "poster": "posters",
}
DIRECTORY_ROLES = {value: key for key, value in ROLE_DIRECTORIES.items()}


def _nfc(value: str) -> str:
    return unicodedata.normalize("NFC", value)


def _normalize_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {_nfc(str(key)): _normalize_json(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_normalize_json(item) for item in value]
    if isinstance(value, tuple):
        return [_normalize_json(item) for item in value]
    if isinstance(value, str):
        return _nfc(value).replace("\\", "/")
    return value


def canonical_manifest_bytes(core: Mapping[str, Any]) -> bytes:
    return json.dumps(
        _normalize_json(core),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def canonical_bundle_id(core: Mapping[str, Any]) -> str:
    return "b-" + hashlib.sha256(canonical_manifest_bytes(core)).hexdigest()[:12]


def validate_canonical_media_manifest(
    value: Mapping[str, Any],
    *,
    sidecar_name: str | None = None,
) -> dict[str, Any]:
    root_fields = {
        "schema_version",
        "deck_file",
        "inline_image_max_bytes",
        "assets",
        "bundle_id",
    }
    entry_fields = {
        "role",
        "path",
        "mime_type",
        "byte_size",
        "sha256",
        "source_name",
    }
    if not isinstance(value, Mapping) or set(value) != root_fields:
        raise ContractError("sidecar media manifest must be closed")
    deck_file = value["deck_file"]
    if (
        type(value["schema_version"]) is not str
        or value["schema_version"] != MEDIA_SCHEMA_VERSION
        or type(value["inline_image_max_bytes"]) is not int
        or value["inline_image_max_bytes"] != INLINE_IMAGE_MAX_BYTES
        or type(deck_file) is not str
        or not deck_file
        or PurePosixPath(deck_file).name != deck_file
        or "\\" in deck_file
        or "\x00" in deck_file
        or _nfc(deck_file) != deck_file
        or type(value["bundle_id"]) is not str
        or not BUNDLE_RE.fullmatch(value["bundle_id"])
        or not isinstance(value["assets"], list)
    ):
        raise ContractError("sidecar media manifest root is invalid")
    expected_sidecar = quote(
        f"{PurePosixPath(deck_file).stem}.assets",
        safe=".-_",
    )
    if sidecar_name is not None and sidecar_name != expected_sidecar:
        raise ContractError("sidecar media manifest deck_file mismatch")

    seen_paths: set[str] = set()
    seen_role_hashes: set[tuple[str, str]] = set()
    for raw_entry in value["assets"]:
        if not isinstance(raw_entry, Mapping) or set(raw_entry) != entry_fields:
            raise ContractError("sidecar media manifest entry must be closed")
        role = raw_entry["role"]
        relative_path = raw_entry["path"]
        if type(role) is not str or role not in ROLE_DIRECTORIES:
            raise ContractError("sidecar media manifest role is invalid")
        if type(relative_path) is not str or not relative_path:
            raise ContractError("sidecar media manifest path is invalid")
        relative = PurePosixPath(relative_path)
        if (
            relative.is_absolute()
            or ".." in relative.parts
            or "." in relative.parts
            or len(relative.parts) != 2
            or relative.parts[0] != ROLE_DIRECTORIES[role]
            or relative.as_posix() != relative_path
        ):
            raise ContractError("sidecar media manifest path is not canonical")
        digest = raw_entry["sha256"]
        if type(digest) is not str or not DIGEST_RE.fullmatch(digest):
            raise ContractError("sidecar media manifest digest is invalid")
        if relative.stem != digest:
            raise ContractError(
                "sidecar media manifest filename does not match digest"
            )
        extension = relative.suffix
        if extension != extension.lower():
            raise ContractError(
                "sidecar media manifest extension is not canonical"
            )
        expected_mime = (
            IMAGE_TYPES.get(extension, ("", ""))[0]
            if role in {"image", "poster"}
            else VIDEO_TYPES.get(extension, "")
        )
        source_name = raw_entry["source_name"]
        if (
            type(raw_entry["mime_type"]) is not str
            or not expected_mime
            or raw_entry["mime_type"] != expected_mime
            or type(raw_entry["byte_size"]) is not int
            or raw_entry["byte_size"] < 0
            or type(source_name) is not str
            or not source_name
            or PurePosixPath(source_name).name != source_name
            or "/" in source_name
            or "\\" in source_name
            or "\x00" in source_name
            or _nfc(source_name) != source_name
        ):
            raise ContractError("sidecar media manifest metadata is invalid")
        if relative_path in seen_paths or (role, digest) in seen_role_hashes:
            raise ContractError("duplicate sidecar media manifest identity")
        seen_paths.add(relative_path)
        seen_role_hashes.add((role, digest))

    core = {
        key: value[key]
        for key in (
            "schema_version",
            "deck_file",
            "inline_image_max_bytes",
            "assets",
        )
    }
    if canonical_bundle_id(core) != value["bundle_id"]:
        raise ContractError("sidecar media manifest bundle id is not canonical")
    return dict(value)


def load_canonical_media_manifest(
    path: Path,
    *,
    sidecar_name: str | None = None,
) -> dict[str, Any]:
    def object_pairs(
        pairs: list[tuple[str, Any]],
    ) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, item in pairs:
            if key in result:
                raise ContractError(
                    f"duplicate sidecar media manifest JSON key: {key}"
                )
            result[key] = item
        return result

    try:
        decoded = json.loads(
            path.read_text(encoding="utf-8"),
            object_pairs_hook=object_pairs,
            parse_constant=lambda value: (_ for _ in ()).throw(
                ContractError(
                    f"invalid sidecar media manifest JSON constant: {value}"
                )
            ),
        )
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ContractError("sidecar media manifest is invalid") from exc
    if not isinstance(decoded, Mapping):
        raise ContractError("sidecar media manifest must be an object")
    return validate_canonical_media_manifest(
        decoded,
        sidecar_name=sidecar_name,
    )


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _strict_segment(value: str) -> str:
    if not value or "%2f" in value.lower() or "%5c" in value.lower():
        raise ValueError("encoded path separator is forbidden")
    try:
        decoded = unquote_to_bytes(value).decode("utf-8", errors="strict")
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError("invalid UTF-8 path segment") from exc
    if decoded in {".", ".."} or "\x00" in decoded or "/" in decoded or "\\" in decoded:
        raise ValueError("unsafe path segment")
    if decoded != _nfc(decoded):
        raise ValueError("path segment must use NFC")
    if quote(decoded, safe=".-_") != value:
        raise ValueError("path segment is not canonically encoded")
    return decoded


@dataclass(frozen=True)
class MediaReference:
    sidecar_name: str
    bundle_id: str
    directory: str
    filename: str

    @property
    def bundle_relative_path(self) -> str:
        return f"{self.directory}/{self.filename}"


def parse_media_reference(value: str) -> MediaReference:
    split = urlsplit(str(value))
    if split.scheme or split.netloc or split.query or split.fragment:
        raise ValueError("media URL must be a plain relative path")
    if not split.path.startswith("./") or "\\" in split.path:
        raise ValueError("media URL must start with ./")
    parts = split.path.split("/")
    if len(parts) != 5 or parts[0] != ".":
        raise ValueError("media URL has an invalid path shape")
    sidecar = _strict_segment(parts[1])
    bundle_id = _strict_segment(parts[2])
    directory = _strict_segment(parts[3])
    filename = _strict_segment(parts[4])
    if not sidecar.endswith(".assets") or sidecar == ".assets":
        raise ValueError("media URL has an invalid sidecar name")
    if not BUNDLE_RE.fullmatch(bundle_id):
        raise ValueError("media URL has an invalid bundle id")
    role = DIRECTORY_ROLES.get(directory)
    if role is None:
        raise ValueError("media URL has an invalid media directory")
    stem, extension = os.path.splitext(filename)
    if not DIGEST_RE.fullmatch(stem):
        raise ValueError("media URL has an invalid content digest")
    allowed_extensions = {
        "image": set(IMAGE_TYPES),
        "poster": set(IMAGE_TYPES),
        "video": set(VIDEO_TYPES),
    }[role]
    if extension.lower() not in allowed_extensions:
        raise ValueError("media URL has an invalid extension")
    return MediaReference(sidecar, bundle_id, directory, filename)


def parse_manifest_reference(value: str) -> tuple[str, str]:
    split = urlsplit(str(value))
    if split.scheme or split.netloc or split.query or split.fragment:
        raise ValueError("manifest URL must be a plain relative path")
    parts = split.path.split("/")
    if len(parts) != 4 or parts[0] != "." or parts[3] != "media-manifest.json":
        raise ValueError("manifest URL has an invalid path shape")
    sidecar = _strict_segment(parts[1])
    bundle_id = _strict_segment(parts[2])
    if not sidecar.endswith(".assets") or not BUNDLE_RE.fullmatch(bundle_id):
        raise ValueError("manifest URL is not canonical")
    return sidecar, bundle_id


def is_canonical_media_reference(value: str, *, role: str | None = None) -> bool:
    try:
        reference = parse_media_reference(value)
    except ValueError:
        return False
    return role is None or DIRECTORY_ROLES[reference.directory] == role


def _data_url(mime_type: str, payload: bytes) -> str:
    return f"data:{mime_type};base64,{base64.b64encode(payload).decode('ascii')}"


def _decode_data_image(value: str) -> tuple[bytes, str, str]:
    match = re.fullmatch(r"data:([^;,]+);base64,([A-Za-z0-9+/=]+)", value)
    if match is None or match.group(1).lower() not in MIME_EXTENSIONS:
        raise ContractError("unsupported or malformed image data URL")
    mime_type = match.group(1).lower()
    if len(match.group(2)) > 4 * ((MAX_DECODED_IMAGE_DATA_BYTES + 2) // 3):
        raise ContractError("image data URL exceeds the 64 MiB decoded safety limit")
    try:
        payload = base64.b64decode(match.group(2), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ContractError("malformed image base64 payload") from exc
    extension = MIME_EXTENSIONS[mime_type]
    if len(payload) > MAX_DECODED_IMAGE_DATA_BYTES:
        raise ContractError("image data URL exceeds the 64 MiB decoded safety limit")
    _validate_image_bytes(payload, extension, mime_type)
    return payload, mime_type, extension


def is_safe_image_data_url(value: str) -> bool:
    try:
        _decode_data_image(str(value))
    except ContractError:
        return False
    return True


def _validate_image_bytes(payload: bytes, extension: str, mime_type: str) -> None:
    if extension == ".svg":
        report = validate_svg_bytes(payload)
        if not report.ok:
            raise ContractError("unsafe SVG media: " + ", ".join(report.codes))
        return
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(payload)) as image:
                image.verify()
                actual_format = str(image.format or "").upper()
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise ContractError("image dimensions exceed the safety limit") from exc
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ContractError("invalid image media") from exc
    expected_format = IMAGE_TYPES[extension][1]
    if actual_format != expected_format or IMAGE_TYPES[extension][0] != mime_type:
        raise ContractError("image extension, MIME, and content do not match")


def _validate_image_path(path: Path) -> tuple[str, str]:
    extension = path.suffix.lower()
    if extension not in IMAGE_TYPES:
        raise ContractError(f"unsupported image format: {extension or '<missing>'}")
    mime_type = IMAGE_TYPES[extension][0]
    if extension == ".svg":
        _validate_image_bytes(path.read_bytes(), extension, mime_type)
    else:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(path) as image:
                    image.verify()
                    actual_format = str(image.format or "").upper()
        except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
            raise ContractError("image dimensions exceed the safety limit") from exc
        except (UnidentifiedImageError, OSError, ValueError) as exc:
            raise ContractError("invalid image media") from exc
        if actual_format != IMAGE_TYPES[extension][1]:
            raise ContractError("image extension, MIME, and content do not match")
    return mime_type, ".jpg" if extension == ".jpeg" else extension


def _validate_video_path(path: Path) -> tuple[str, str]:
    extension = path.suffix.lower()
    if extension not in VIDEO_TYPES:
        raise ContractError(f"unsupported video format: {extension or '<missing>'}")
    with path.open("rb") as handle:
        header = handle.read(64)
    if extension == ".mp4" and (len(header) < 12 or header[4:8] != b"ftyp"):
        raise ContractError("invalid MP4 container signature")
    if extension == ".webm" and not header.startswith(b"\x1aE\xdf\xa3"):
        raise ContractError("invalid WebM container signature")
    return VIDEO_TYPES[extension], extension


def _validate_caption_bytes(payload: bytes) -> None:
    if len(payload) > INLINE_CAPTION_MAX_BYTES:
        raise ContractError("captions exceed the 1 MiB inline safety limit")
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ContractError("captions must be UTF-8 WebVTT") from exc
    if not text.lstrip("\ufeff").startswith("WEBVTT"):
        raise ContractError("captions must start with WEBVTT")
    if "-->" not in text:
        raise ContractError("captions must contain at least one WebVTT caption cue")


def _validate_caption_path(path: Path) -> bytes:
    if path.suffix.lower() != ".vtt":
        raise ContractError("captions must use the .vtt extension")
    try:
        payload = path.read_bytes()
    except OSError as exc:
        raise ContractError("cannot read WebVTT captions") from exc
    _validate_caption_bytes(payload)
    return payload


def is_safe_caption_data_url(value: str) -> bool:
    match = re.fullmatch(r"data:text/vtt;base64,([A-Za-z0-9+/=]+)", str(value))
    if match is None:
        return False
    try:
        payload = base64.b64decode(match.group(1), validate=True)
        _validate_caption_bytes(payload)
    except (binascii.Error, ValueError, ContractError):
        return False
    return True


def _resolve_source(value: object, source_root: Path, target_sidecar: Path) -> Path:
    text = str(value or "").strip()
    if not text or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", text) or text.startswith("//"):
        raise ContractError("media source must be a local media path")
    source = Path(text).expanduser()
    if not source.is_absolute():
        source = source_root / source
    try:
        if source.is_symlink():
            raise ContractError("media source cannot be a symlink")
        mode = source.stat().st_mode
    except FileNotFoundError as exc:
        raise ContractError(f"media source not found: {text}") from exc
    if not stat.S_ISREG(mode):
        raise ContractError("media source must be a regular file")
    resolved = source.resolve()
    sidecar = target_sidecar.resolve(strict=False)
    if resolved == sidecar or sidecar in resolved.parents:
        raise ContractError("media source cannot be inside target sidecar")
    return resolved


@dataclass(frozen=True)
class MediaAsset:
    role: str
    path: str
    mime_type: str
    byte_size: int
    sha256: str
    source_name: str
    source_path: Path | None = None
    payload: bytes | None = None

    def manifest_entry(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "path": self.path,
            "mime_type": self.mime_type,
            "byte_size": self.byte_size,
            "sha256": self.sha256,
            "source_name": self.source_name,
        }


@dataclass(frozen=True)
class MediaBundlePlan:
    deck_file: str
    sidecar_name: str
    bundle_id: str
    assets: tuple[MediaAsset, ...]

    @property
    def manifest_core(self) -> dict[str, Any]:
        return {
            "schema_version": MEDIA_SCHEMA_VERSION,
            "deck_file": self.deck_file,
            "inline_image_max_bytes": INLINE_IMAGE_MAX_BYTES,
            "assets": [asset.manifest_entry() for asset in self.assets],
        }

    @property
    def manifest_payload(self) -> dict[str, Any]:
        return {**self.manifest_core, "bundle_id": self.bundle_id}

    @property
    def manifest_url(self) -> str:
        sidecar = quote(_nfc(self.sidecar_name), safe=".-_")
        return f"./{sidecar}/{self.bundle_id}/media-manifest.json"

    def media_url(self, asset: MediaAsset) -> str:
        sidecar = quote(_nfc(self.sidecar_name), safe=".-_")
        return f"./{sidecar}/{self.bundle_id}/{asset.path}"

    def materialize(self, root: str | Path) -> Path:
        stage_root = Path(root)
        sidecar = stage_root / self.sidecar_name
        if sidecar.is_symlink() or (sidecar.exists() and not sidecar.is_dir()):
            raise ContractError("target sidecar must be a normal directory")
        bundle = sidecar / self.bundle_id
        if bundle.exists() or bundle.is_symlink():
            raise ContractError("staging media bundle already exists")
        bundle.mkdir(parents=True)
        for asset in self.assets:
            target = bundle / PurePosixPath(asset.path)
            target.parent.mkdir(parents=True, exist_ok=True)
            if asset.payload is not None:
                target.write_bytes(asset.payload)
            elif asset.source_path is not None:
                with asset.source_path.open("rb") as source, target.open("wb") as destination:
                    for chunk in iter(lambda: source.read(1024 * 1024), b""):
                        destination.write(chunk)
            else:
                raise ContractError(f"media asset has no source: {asset.path}")
            if target.stat().st_size != asset.byte_size or _hash_file(target) != asset.sha256:
                raise ContractError(f"media source changed during packaging: {asset.source_name}")
        manifest = json.dumps(
            self.manifest_payload,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
        ).encode("utf-8") + b"\n"
        (bundle / "media-manifest.json").write_bytes(manifest)
        return bundle


@dataclass(frozen=True)
class PreparedMediaInput:
    payload: dict[str, Any]
    bundle: MediaBundlePlan | None


class _MediaBuilder:
    def __init__(self, source_root: Path, output_root: Path, output_name: str) -> None:
        self.source_root = source_root.resolve()
        self.output_name = _nfc(output_name)
        self.sidecar_name = f"{Path(output_name).stem}.assets"
        self.target_sidecar = output_root.resolve() / self.sidecar_name
        self.assets: dict[str, MediaAsset] = {}
        self.pending: list[tuple[dict[str, Any], str, MediaAsset]] = []

    def _asset(
        self,
        *,
        role: str,
        mime_type: str,
        extension: str,
        source_name: str,
        source_path: Path | None = None,
        payload: bytes | None = None,
    ) -> MediaAsset:
        if payload is None and source_path is None:
            raise ContractError("media asset source is required")
        byte_size = len(payload) if payload is not None else source_path.stat().st_size
        digest = hashlib.sha256(payload).hexdigest() if payload is not None else _hash_file(source_path)
        directory = ROLE_DIRECTORIES[role]
        relative = f"{directory}/{digest}{extension}"
        asset = MediaAsset(
            role=role,
            path=relative,
            mime_type=mime_type,
            byte_size=byte_size,
            sha256=digest,
            source_name=_nfc(Path(source_name).name),
            source_path=source_path,
            payload=payload,
        )
        self.assets.setdefault(relative, asset)
        return self.assets[relative]

    def image(self, data: dict[str, Any], *, source_key: str, target_key: str, role: str) -> None:
        value = str(data.pop(source_key, ""))
        if source_key == "src":
            payload, mime_type, extension = _decode_data_image(value)
            source_path = None
            source_name = f"inline{extension}"
        else:
            source_path = _resolve_source(value, self.source_root, self.target_sidecar)
            mime_type, extension = _validate_image_path(source_path)
            payload = source_path.read_bytes() if source_path.stat().st_size <= INLINE_IMAGE_MAX_BYTES else None
            source_name = source_path.name
        byte_size = len(payload) if payload is not None else source_path.stat().st_size
        if byte_size <= INLINE_IMAGE_MAX_BYTES:
            if payload is None:
                payload = source_path.read_bytes()
            data[target_key] = _data_url(mime_type, payload)
            return
        asset = self._asset(
            role=role,
            mime_type=mime_type,
            extension=extension,
            source_name=source_name,
            source_path=source_path,
            payload=payload,
        )
        self.pending.append((data, target_key, asset))

    def video(self, data: dict[str, Any]) -> None:
        source = _resolve_source(data.pop("file", ""), self.source_root, self.target_sidecar)
        mime_type, extension = _validate_video_path(source)
        asset = self._asset(
            role="video",
            mime_type=mime_type,
            extension=extension,
            source_name=source.name,
            source_path=source,
        )
        self.pending.append((data, "src", asset))
        if "poster_file" in data:
            self.image(data, source_key="poster_file", target_key="poster", role="poster")
        if "captions_file" in data:
            caption = _resolve_source(
                data.pop("captions_file"), self.source_root, self.target_sidecar
            )
            caption_payload = _validate_caption_path(caption)
            data["captions"] = _data_url("text/vtt", caption_payload)

    def finish(self, payload: dict[str, Any]) -> PreparedMediaInput:
        if not self.assets:
            return PreparedMediaInput(payload, None)
        assets = tuple(sorted(self.assets.values(), key=lambda asset: asset.path))
        core = {
            "schema_version": MEDIA_SCHEMA_VERSION,
            "deck_file": self.output_name,
            "inline_image_max_bytes": INLINE_IMAGE_MAX_BYTES,
            "assets": [asset.manifest_entry() for asset in assets],
        }
        bundle = MediaBundlePlan(
            deck_file=self.output_name,
            sidecar_name=self.sidecar_name,
            bundle_id=canonical_bundle_id(core),
            assets=assets,
        )
        for data, key, asset in self.pending:
            data[key] = bundle.media_url(asset)
        metadata = payload.setdefault("metadata", {})
        if not isinstance(metadata, dict):
            raise ContractError("metadata must be an object")
        metadata["media_manifest"] = bundle.manifest_url
        metadata["media_bundle_id"] = bundle.bundle_id
        metadata["media_deck_file"] = self.output_name
        return PreparedMediaInput(payload, bundle)


def prepare_media_input(
    raw: Mapping[str, Any],
    *,
    source_root: str | Path,
    output_root: str | Path | None = None,
    output_name: str,
) -> PreparedMediaInput:
    payload = copy.deepcopy(dict(raw))
    source_path = Path(source_root)
    builder = _MediaBuilder(
        source_path,
        Path(output_root) if output_root is not None else source_path,
        output_name,
    )

    def visit(value: Any) -> None:
        if isinstance(value, dict):
            kind = value.get("kind")
            data = value.get("data")
            if kind in {"image", "video"} and isinstance(data, dict):
                if kind == "image":
                    sources = [key for key in ("asset", "src", "file") if str(data.get(key, "")).strip()]
                    if len(sources) != 1:
                        raise ContractError("image input requires exactly one of asset, src, or file")
                    if sources[0] != "asset":
                        builder.image(data, source_key=sources[0], target_key="src", role="image")
                else:
                    if "file" not in data or any(key in data for key in ("src", "poster", "captions")):
                        raise ContractError("video input requires file and unresolved optional media")
                    builder.video(data)
                return
            for nested in value.values():
                visit(nested)
        elif isinstance(value, list):
            for nested in value:
                visit(nested)

    visit(payload)
    return builder.finish(payload)


def _reference_path(artifact: Path, reference: MediaReference) -> Path:
    return artifact.parent / reference.sidecar_name / reference.bundle_id / reference.directory / reference.filename


def _media_urls(soup: BeautifulSoup) -> tuple[str, ...]:
    values: list[str] = []
    for element, attribute in (
        ("img[src]", "src"),
        ("video[src]", "src"),
        ("video[poster]", "poster"),
        ("video source[src]", "src"),
        ("track[src]", "src"),
    ):
        for node in soup.select(element):
            value = str(node.get(attribute, ""))
            if value and not value.lower().startswith("data:"):
                values.append(value)
    return tuple(dict.fromkeys(values))


def validate_media_package(
    artifact_path: str | Path,
    html_text: str,
) -> ValidationReport:
    artifact = Path(artifact_path)
    soup = BeautifulSoup(html_text, "html.parser")
    body = soup.body
    manifest_url = str(body.get("data-media-manifest", "")) if body else ""
    urls = _media_urls(soup)
    issues: list[Issue] = []
    if not manifest_url:
        if urls:
            issues.append(Issue("media_manifest_missing", "sidecar media requires a manifest"))
        return ValidationReport(tuple(issues))
    try:
        sidecar_name, bundle_id = parse_manifest_reference(manifest_url)
    except ValueError as exc:
        return ValidationReport((Issue("media_manifest_source", str(exc)),))
    expected_sidecar = f"{artifact.stem}.assets"
    if sidecar_name != expected_sidecar:
        issues.append(
            Issue("media_sidecar_mismatch", f"expected {expected_sidecar}, got {sidecar_name}")
        )
    bundle = artifact.parent / sidecar_name / bundle_id
    manifest_path = bundle / "media-manifest.json"
    for path in (artifact.parent / sidecar_name, bundle, manifest_path):
        if path.is_symlink():
            issues.append(Issue("media_symlink", f"media path is a symlink: {path.name}"))
    if not manifest_path.is_file() or manifest_path.is_symlink():
        issues.append(Issue("media_manifest_missing", "media manifest file is missing"))
        return ValidationReport(tuple(issues))
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        issues.append(Issue("media_manifest_invalid", f"invalid media manifest: {exc}"))
        return ValidationReport(tuple(issues))
    if not isinstance(manifest, dict):
        return ValidationReport((Issue("media_manifest_invalid", "media manifest must be an object"),))
    if manifest.get("schema_version") != MEDIA_SCHEMA_VERSION:
        issues.append(Issue("media_schema_version", "unsupported media manifest schema version"))
    if manifest.get("inline_image_max_bytes") != INLINE_IMAGE_MAX_BYTES:
        issues.append(Issue("media_inline_threshold", "media manifest inline threshold mismatch"))
    core = {key: value for key, value in manifest.items() if key != "bundle_id"}
    if manifest.get("bundle_id") != bundle_id or canonical_bundle_id(core) != bundle_id:
        issues.append(Issue("media_bundle_id_mismatch", "media bundle id is not canonical"))
    if manifest.get("deck_file") != artifact.name:
        issues.append(Issue("media_deck_file_mismatch", "manifest deck filename does not match"))
    raw_assets = manifest.get("assets")
    if not isinstance(raw_assets, list):
        issues.append(Issue("media_manifest_invalid", "manifest assets must be an array"))
        return ValidationReport(tuple(issues))

    references: list[MediaReference] = []
    for url in urls:
        try:
            reference = parse_media_reference(url)
        except ValueError as exc:
            issues.append(Issue("unsafe_media_source", f"unsafe media source: {url}: {exc}"))
            continue
        if reference.sidecar_name != sidecar_name or reference.bundle_id != bundle_id:
            issues.append(Issue("media_reference_bundle_mismatch", f"media reference leaves bundle: {url}"))
        references.append(reference)
    reference_paths = {reference.bundle_relative_path for reference in references}
    manifest_paths = {
        str(asset.get("path", "")) for asset in raw_assets if isinstance(asset, Mapping)
    }
    if len(manifest_paths) != len(raw_assets):
        issues.append(Issue("media_manifest_duplicate", "manifest asset paths must be unique"))
    if reference_paths != manifest_paths:
        issues.append(Issue("media_reference_set_mismatch", "HTML and manifest media sets differ"))

    actual_files: set[str] = set()
    actual_directories: set[str] = set()
    if bundle.is_dir() and not bundle.is_symlink():
        for root, directories, files in os.walk(bundle, followlinks=False):
            root_path = Path(root)
            for name in tuple(directories):
                candidate = root_path / name
                if candidate.is_symlink():
                    issues.append(Issue("media_symlink", f"media directory is a symlink: {name}"))
                    directories.remove(name)
                else:
                    actual_directories.add(candidate.relative_to(bundle).as_posix())
            for name in files:
                candidate = root_path / name
                relative = candidate.relative_to(bundle).as_posix()
                if candidate.is_symlink():
                    issues.append(Issue("media_symlink", f"media file is a symlink: {relative}"))
                elif candidate.is_file():
                    actual_files.add(relative)
                else:
                    issues.append(Issue("media_not_regular", f"media path is not regular: {relative}"))
    expected_files = {"media-manifest.json", *manifest_paths}
    if actual_files != expected_files:
        issues.append(Issue("media_bundle_extra_file", "bundle files differ from the manifest"))
    expected_directories = {
        PurePosixPath(path).parts[0]
        for path in manifest_paths
        if len(PurePosixPath(path).parts) == 2
    }
    if actual_directories != expected_directories:
        issues.append(
            Issue("media_bundle_extra_directory", "bundle directories differ from the manifest")
        )

    for raw_asset in raw_assets:
        if not isinstance(raw_asset, Mapping):
            issues.append(Issue("media_manifest_invalid", "media asset entry must be an object"))
            continue
        relative = str(raw_asset.get("path", ""))
        pure = PurePosixPath(relative)
        if pure.is_absolute() or ".." in pure.parts or len(pure.parts) != 2:
            issues.append(Issue("media_manifest_path", f"unsafe manifest path: {relative}"))
            continue
        path = bundle / pure
        if path.is_symlink():
            continue
        if not path.is_file():
            issues.append(Issue("media_file_missing", f"media file is missing: {relative}"))
            continue
        try:
            expected_size = int(raw_asset.get("byte_size", -1))
        except (TypeError, ValueError):
            expected_size = -1
        if path.stat().st_size != expected_size:
            issues.append(Issue("media_size_mismatch", f"media size mismatch: {relative}"))
        if _hash_file(path) != str(raw_asset.get("sha256", "")):
            issues.append(Issue("media_digest_mismatch", f"media digest mismatch: {relative}"))
        role = str(raw_asset.get("role", ""))
        if ROLE_DIRECTORIES.get(role) != pure.parts[0]:
            issues.append(Issue("media_role_mismatch", f"media role mismatch: {relative}"))
        extension = pure.suffix.lower()
        if role in {"image", "poster"}:
            expected_mime = IMAGE_TYPES.get(extension, ("", ""))[0]
        elif role == "video":
            expected_mime = VIDEO_TYPES.get(extension, "")
        else:
            expected_mime = ""
        if not expected_mime or str(raw_asset.get("mime_type", "")) != expected_mime:
            issues.append(Issue("media_mime_mismatch", f"media MIME mismatch: {relative}"))
        declared_digest = str(raw_asset.get("sha256", ""))
        if not DIGEST_RE.fullmatch(declared_digest) or pure.stem != declared_digest:
            issues.append(
                Issue("media_filename_digest", f"media filename does not match digest: {relative}")
            )
        source_name = str(raw_asset.get("source_name", ""))
        if (
            not source_name
            or source_name != Path(source_name).name
            or source_name != _nfc(source_name)
            or "/" in source_name
            or "\\" in source_name
        ):
            issues.append(
                Issue("media_source_name", f"unsafe media source name metadata: {relative}")
            )
    return ValidationReport(tuple(issues))


def media_evidence(artifact_path: str | Path, html_text: str) -> dict[str, Any] | None:
    artifact = Path(artifact_path)
    soup = BeautifulSoup(html_text, "html.parser")
    body = soup.body
    manifest_url = str(body.get("data-media-manifest", "")) if body else ""
    if not manifest_url:
        return None
    evidence: dict[str, Any] = {
        "bundle_id": "",
        "manifest_sha256": "",
        "assets": [],
        "final_verified": False,
    }
    try:
        sidecar_name, bundle_id = parse_manifest_reference(manifest_url)
        evidence["bundle_id"] = bundle_id
        manifest_path = artifact.parent / sidecar_name / bundle_id / "media-manifest.json"
        manifest_bytes = manifest_path.read_bytes()
        evidence["manifest_sha256"] = hashlib.sha256(manifest_bytes).hexdigest()
        manifest = json.loads(manifest_bytes)
        if isinstance(manifest, Mapping) and isinstance(manifest.get("assets"), list):
            evidence["assets"] = [
                str(asset.get("path", ""))
                for asset in manifest["assets"]
                if isinstance(asset, Mapping)
            ]
    except (OSError, UnicodeError, ValueError, json.JSONDecodeError):
        evidence["evidence_status"] = "unavailable"
        return evidence
    evidence["final_verified"] = validate_media_package(artifact, html_text).ok
    return {
        **evidence,
        "evidence_status": "verified" if evidence["final_verified"] else "invalid",
    }


__all__ = [
    "INLINE_CAPTION_MAX_BYTES",
    "INLINE_IMAGE_MAX_BYTES",
    "MAX_DECODED_IMAGE_DATA_BYTES",
    "MediaAsset",
    "MediaBundlePlan",
    "PreparedMediaInput",
    "canonical_bundle_id",
    "is_canonical_media_reference",
    "is_safe_caption_data_url",
    "is_safe_image_data_url",
    "media_evidence",
    "parse_manifest_reference",
    "parse_media_reference",
    "prepare_media_input",
    "validate_media_package",
]
