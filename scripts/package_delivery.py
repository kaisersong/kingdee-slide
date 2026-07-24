#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
import zipfile
import sys
from pathlib import Path
from typing import Any, Sequence


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kingdee_slide.delivery import verify_delivery_bundle  # noqa: E402


PACKAGE_MANIFEST = "package-manifest.json"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Package a verified Kingdee HTML delivery as an atomic ZIP."
    )
    parser.add_argument("artifact", help="Path to a verified delivered HTML file")
    parser.add_argument("--output", required=True, help="Destination ZIP path")
    return parser


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_manifest(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("delivery manifest root must be an object")
    return payload


def _safe_regular_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for candidate in sorted(root.rglob("*")):
        if candidate.is_symlink():
            raise ValueError(f"evidence contains a symlink: {candidate}")
        if candidate.is_dir():
            continue
        if not candidate.is_file():
            raise ValueError(f"evidence entry is not a regular file: {candidate}")
        files.append(candidate)
    return files


def _entry(path: Path, archive_path: str) -> dict[str, Any]:
    member = Path(archive_path)
    if member.is_absolute() or ".." in member.parts:
        raise ValueError(f"unsafe archive path: {archive_path}")
    return {
        "path": member.as_posix(),
        "sha256": _sha256(path),
        "bytes": path.stat().st_size,
    }


def _verify_archive(path: Path, expected_manifest: dict[str, Any]) -> None:
    with zipfile.ZipFile(path) as package:
        names = package.namelist()
        if len(names) != len(set(names)):
            raise ValueError("package contains duplicate member names")
        for name in names:
            member = Path(name)
            if member.is_absolute() or ".." in member.parts:
                raise ValueError(f"package contains an unsafe member: {name}")
        if PACKAGE_MANIFEST not in names:
            raise ValueError("package manifest is missing")
        actual_manifest = json.loads(package.read(PACKAGE_MANIFEST))
        if actual_manifest != expected_manifest:
            raise ValueError("package manifest changed while writing")
        expected_names = {
            PACKAGE_MANIFEST,
            *(entry["path"] for entry in expected_manifest["files"]),
        }
        if set(names) != expected_names:
            raise ValueError("package members do not match its manifest")
        for entry in expected_manifest["files"]:
            content = package.read(entry["path"])
            if len(content) != entry["bytes"]:
                raise ValueError(f"package member size mismatch: {entry['path']}")
            if hashlib.sha256(content).hexdigest() != entry["sha256"]:
                raise ValueError(f"package member hash mismatch: {entry['path']}")


def _failure_payload(code: str, message: str) -> dict[str, Any]:
    return {
        "ok": False,
        "issues": [
            {
                "code": code,
                "message": message,
                "severity": "fatal",
                "slide_id": None,
            }
        ],
    }


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    artifact = Path(args.artifact).expanduser()
    archive = Path(args.output).expanduser()
    verification = verify_delivery_bundle(artifact)
    if not verification.ok or verification.manifest_path is None:
        print(json.dumps(verification.report.to_dict(), ensure_ascii=False, indent=2))
        return 1

    manifest_path = verification.manifest_path
    evidence_root = manifest_path.parent
    temporary: Path | None = None
    try:
        if archive.resolve(strict=False) == artifact.resolve(strict=False):
            raise ValueError("archive output must not alias the delivered HTML")
        try:
            archive.resolve(strict=False).relative_to(evidence_root.resolve())
        except ValueError:
            pass
        else:
            raise ValueError("archive output must not be inside immutable evidence")
        if archive.is_symlink() or (archive.exists() and not archive.is_file()):
            raise ValueError("archive output must be a regular file")

        delivery_manifest = _load_manifest(manifest_path)
        artifact_sha256 = str(delivery_manifest["artifact_sha256"])
        run_id = str(delivery_manifest["run_id"])
        archive.parent.mkdir(parents=True, exist_ok=True)

        artifact_member = artifact.name
        if artifact_member == PACKAGE_MANIFEST:
            raise ValueError("artifact name collides with the package manifest")
        evidence_prefix = (
            f"{artifact.stem}.evidence/{artifact_sha256}"
        )
        package_files: list[tuple[Path, str]] = [(artifact, artifact_member)]
        package_files.extend(
            (
                source,
                f"{evidence_prefix}/{source.relative_to(evidence_root).as_posix()}",
            )
            for source in _safe_regular_files(evidence_root)
        )
        package_manifest = {
            "schema_version": 1,
            "run_id": run_id,
            "artifact_path": artifact_member,
            "artifact_sha256": artifact_sha256,
            "evidence_path": evidence_prefix,
            "files": [
                _entry(source, member) for source, member in package_files
            ],
        }

        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{archive.name}.",
            suffix=".tmp",
            dir=archive.parent,
        )
        os.close(descriptor)
        temporary = Path(temporary_name)
        with zipfile.ZipFile(
            temporary,
            "w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=9,
        ) as package:
            for source, member in package_files:
                package.write(source, arcname=member)
            package.writestr(
                PACKAGE_MANIFEST,
                json.dumps(
                    package_manifest,
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n",
            )
        with temporary.open("rb") as handle:
            os.fsync(handle.fileno())
        _verify_archive(temporary, package_manifest)
        os.replace(temporary, archive)
        temporary = None
        directory = os.open(archive.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)

        payload = {
            "ok": True,
            "issues": [],
            "output_path": str(archive.resolve(strict=False)),
            "artifact_sha256": artifact_sha256,
            "run_id": run_id,
            "package_manifest": PACKAGE_MANIFEST,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        json.JSONDecodeError,
        zipfile.BadZipFile,
    ) as exc:
        payload = _failure_payload(
            "delivery_package_error",
            f"cannot package delivery: {exc}",
        )
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main())
