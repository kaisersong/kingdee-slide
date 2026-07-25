#!/usr/bin/env python3
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import shutil
import tempfile
import threading
import zipfile
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Sequence


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kingdee_slide.delivery import verify_delivery_bundle  # noqa: E402


PACKAGE_MANIFEST = "package-manifest.json"
_PROCESS_ARCHIVE_LOCK = threading.Lock()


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


def _fsync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


@contextmanager
def _archive_lock(archive: Path):
    lock_root = Path(tempfile.gettempdir()) / f"kingdee-slide-locks-{os.getuid()}"
    lock_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if (
        lock_root.is_symlink()
        or not lock_root.is_dir()
        or lock_root.stat().st_uid != os.getuid()
    ):
        raise OSError("archive lock directory is unsafe")
    lock_key = hashlib.sha256(
        os.fsencode(str(archive.resolve(strict=False)))
    ).hexdigest()
    lock_path = lock_root / f"{lock_key}.archive.lock"
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    with _PROCESS_ARCHIVE_LOCK:
        descriptor = os.open(lock_path, flags, 0o600)
        with os.fdopen(descriptor, "a+b") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _load_manifest(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("delivery manifest root must be an object")
    return payload


def _manifest_evidence_files(
    root: Path,
    manifest: dict[str, Any],
) -> list[Path]:
    entries: list[Any] = [manifest.get("input")]
    sources = manifest.get("sources")
    reports = manifest.get("reports")
    screenshots = manifest.get("screenshots")
    media_sources = manifest.get("media_sources")
    if not isinstance(sources, list):
        raise ValueError("delivery manifest sources must be an array")
    if not isinstance(reports, dict):
        raise ValueError("delivery manifest reports must be an object")
    if not isinstance(screenshots, list):
        raise ValueError("delivery manifest screenshots must be an array")
    if not isinstance(media_sources, list):
        raise ValueError("delivery manifest media_sources must be an array")
    entries.extend(sources)
    entries.extend(reports.values())
    entries.extend(screenshots)
    entries.extend(media_sources)

    files = [root / "delivery-manifest.json"]
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("delivery manifest evidence entry is invalid")
        raw_path = entry.get("path")
        if (
            not isinstance(raw_path, str)
            or not raw_path
            or Path(raw_path).is_absolute()
        ):
            raise ValueError("delivery manifest evidence path is invalid")
        candidate = root / raw_path
        resolved = candidate.resolve(strict=False)
        try:
            resolved.relative_to(root.resolve())
        except ValueError as exc:
            raise ValueError("delivery evidence leaves its immutable root") from exc
        if candidate.is_symlink() or not candidate.is_file():
            raise ValueError(f"delivery evidence is not a regular file: {raw_path}")
        files.append(candidate)
    if len({path.relative_to(root).as_posix() for path in files}) != len(files):
        raise ValueError("delivery manifest contains duplicate evidence paths")
    return sorted(files)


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
    verification_root: Path | None = None
    backup: Path | None = None
    retain_backup = False
    try:
        archive_resolved = archive.resolve(strict=False)
        if archive_resolved == artifact.resolve(strict=False):
            raise ValueError("archive output must not alias the delivered HTML")
        protected_sidecars = (
            artifact.parent / f"{artifact.stem}.evidence",
            artifact.parent / f"{artifact.stem}.assets",
        )
        for protected_sidecar in protected_sidecars:
            try:
                archive_resolved.relative_to(
                    protected_sidecar.resolve(strict=False)
                )
            except ValueError:
                continue
            raise ValueError(
                "archive output must not be inside immutable delivery sidecars"
            )
        if archive.is_symlink() or (archive.exists() and not archive.is_file()):
            raise ValueError("archive output must be a regular file")

        delivery_manifest = _load_manifest(manifest_path)
        artifact_sha256 = str(delivery_manifest["artifact_sha256"])
        run_id = str(delivery_manifest["run_id"])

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
            for source in _manifest_evidence_files(
                evidence_root,
                delivery_manifest,
            )
        )
        media_entries = delivery_manifest.get("media", [])
        if not isinstance(media_entries, list):
            raise ValueError("delivery manifest media must be an array")
        media_prefix = f"{artifact.stem}.assets"
        media_files: list[tuple[Path, str]] = []
        for entry in media_entries:
            if not isinstance(entry, dict):
                raise ValueError("delivery manifest media entry is invalid")
            raw_path = entry.get("path")
            if (
                not isinstance(raw_path, str)
                or not raw_path
                or Path(raw_path).is_absolute()
            ):
                raise ValueError("delivery manifest media path is invalid")
            source = (evidence_root / raw_path).resolve(strict=False)
            try:
                member = source.relative_to(artifact.parent.resolve(strict=False))
            except ValueError as exc:
                raise ValueError(
                    "delivery media leaves the artifact directory"
                ) from exc
            if not member.parts or member.parts[0] != media_prefix:
                raise ValueError("delivery media leaves the named sidecar")
            if source.is_symlink() or not source.is_file():
                raise ValueError(f"delivery media is not a regular file: {member}")
            media_files.append((source, member.as_posix()))
        if len({member for _, member in media_files}) != len(media_files):
            raise ValueError("delivery manifest contains duplicate media paths")
        package_files.extend(sorted(media_files, key=lambda item: item[1]))
        if any(
            archive_resolved == source.resolve(strict=False)
            for source, _ in package_files
        ):
            raise ValueError("archive output must not overwrite delivery content")
        if media_files:
            media_root = (
                artifact.parent / media_prefix
            ).resolve(strict=False)
            try:
                archive_resolved.relative_to(media_root)
            except ValueError:
                pass
            else:
                raise ValueError(
                    "archive output must not be inside immutable media"
                )
        package_manifest = {
            "schema_version": 1,
            "run_id": run_id,
            "artifact_path": artifact_member,
            "artifact_sha256": artifact_sha256,
            "evidence_path": evidence_prefix,
            "media_path": media_prefix if media_files else "",
            "files": [
                _entry(source, member) for source, member in package_files
            ],
        }

        archive.parent.mkdir(parents=True, exist_ok=True)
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
        verification_root = Path(
            tempfile.mkdtemp(
                prefix=f".{archive.stem}.verify-",
                dir=archive.parent,
            )
        )
        with zipfile.ZipFile(temporary) as package:
            package.extractall(verification_root)
        packaged_verification = verify_delivery_bundle(
            verification_root / artifact_member
        )
        if not packaged_verification.ok:
            raise ValueError(
                "packaged delivery failed verification: "
                + ", ".join(packaged_verification.report.codes)
            )
        shutil.rmtree(verification_root)
        verification_root = None
        with _archive_lock(archive):
            if archive.is_symlink() or (
                archive.exists() and not archive.is_file()
            ):
                raise ValueError("archive output must be a regular file")
            if archive.exists():
                descriptor, backup_name = tempfile.mkstemp(
                    prefix=f".{archive.name}.",
                    suffix=".backup",
                    dir=archive.parent,
                )
                os.close(descriptor)
                backup = Path(backup_name)
                shutil.copy2(archive, backup)
                with backup.open("rb") as handle:
                    os.fsync(handle.fileno())
                _fsync_directory(archive.parent)
            os.replace(temporary, archive)
            temporary = None
            try:
                _fsync_directory(archive.parent)
            except OSError:
                try:
                    if backup is not None:
                        os.replace(backup, archive)
                        backup = None
                    else:
                        archive.unlink(missing_ok=True)
                    _fsync_directory(archive.parent)
                except OSError:
                    retain_backup = backup is not None
                    raise
                raise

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
        if verification_root is not None:
            shutil.rmtree(verification_root, ignore_errors=True)
        if backup is not None and not retain_backup:
            try:
                backup.unlink(missing_ok=True)
            except OSError:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
