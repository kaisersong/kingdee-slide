from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Mapping


class AssetManifestError(ValueError):
    pass


@dataclass(frozen=True)
class AssetIssue:
    code: str
    message: str
    asset: str | None = None


@dataclass(frozen=True)
class AssetValidationReport:
    issues: tuple[AssetIssue, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.issues

    @property
    def codes(self) -> tuple[str, ...]:
        return tuple(issue.code for issue in self.issues)


@dataclass(frozen=True)
class AssetEntry:
    key: str
    file: str
    sha256: str
    source: str
    roles: tuple[str, ...]
    usage: str
    license: str
    distribution_scope: str
    source_evidence: str


class AssetManifest:
    def __init__(self, path: Path, version: int, assets: Mapping[str, AssetEntry]) -> None:
        self.path = path
        self.version = version
        self.assets = dict(assets)

    @property
    def files(self) -> tuple[str, ...]:
        return tuple(sorted(entry.file for entry in self.assets.values()))

    def resolve(self, key: str) -> Path:
        try:
            relative = self.assets[key].file
        except KeyError as exc:
            raise AssetManifestError(f"unknown asset: {key}") from exc
        return self.path.parent / relative

    def verify_all(self) -> AssetValidationReport:
        issues: list[AssetIssue] = []
        for key, entry in sorted(self.assets.items()):
            path = self.resolve(key)
            if not path.is_file():
                issues.append(AssetIssue("asset_missing", f"missing asset file: {entry.file}", key))
                continue
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if digest != entry.sha256:
                issues.append(
                    AssetIssue("asset_digest_mismatch", f"digest mismatch: {entry.file}", key)
                )
        return AssetValidationReport(tuple(issues))

    def validate_distribution(self, target: str) -> AssetValidationReport:
        if target != "public":
            return AssetValidationReport()
        issues = tuple(
            AssetIssue(
                "asset_not_publicly_distributable",
                f"{key} is {entry.distribution_scope} with license {entry.license}",
                key,
            )
            for key, entry in sorted(self.assets.items())
            if entry.distribution_scope != "public" or entry.license == "unknown"
        )
        return AssetValidationReport(issues)

    def data_url(self, key: str) -> str:
        path = self.resolve(key)
        mime, _ = mimetypes.guess_type(path.name)
        if not mime or not mime.startswith("image/"):
            raise AssetManifestError(f"asset is not a supported image: {path.name}")
        payload = base64.b64encode(path.read_bytes()).decode("ascii")
        return f"data:{mime};base64,{payload}"


def _entry_from_dict(key: str, data: Mapping[str, Any]) -> AssetEntry:
    required = {
        "file",
        "sha256",
        "source",
        "roles",
        "usage",
        "license",
        "distribution_scope",
        "source_evidence",
    }
    missing = required - set(data)
    if missing:
        raise AssetManifestError(f"asset {key} missing field: {sorted(missing)[0]}")
    relative = PurePosixPath(str(data["file"]))
    if relative.is_absolute() or ".." in relative.parts:
        raise AssetManifestError(f"unsafe asset path: {relative}")
    scope = str(data["distribution_scope"])
    if scope not in {"public", "internal", "local-only"}:
        raise AssetManifestError(f"invalid distribution scope: {scope}")
    digest = str(data["sha256"])
    if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest.lower()):
        raise AssetManifestError(f"invalid sha256 for asset: {key}")
    return AssetEntry(
        key=key,
        file=relative.as_posix(),
        sha256=digest.lower(),
        source=str(data["source"]),
        roles=tuple(str(role) for role in data["roles"]),
        usage=str(data["usage"]),
        license=str(data["license"]),
        distribution_scope=scope,
        source_evidence=str(data["source_evidence"]),
    )


def load_asset_manifest(path: str | Path) -> AssetManifest:
    manifest_path = Path(path).resolve()
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AssetManifestError(f"cannot load asset manifest: {manifest_path}") from exc
    assets = {
        str(key): _entry_from_dict(str(key), value)
        for key, value in payload.get("assets", {}).items()
    }
    if not assets:
        raise AssetManifestError("asset manifest is empty")
    return AssetManifest(manifest_path, int(payload.get("version", 1)), assets)
