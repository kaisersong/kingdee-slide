from __future__ import annotations

import hashlib
import importlib.util
import json
import multiprocessing
import os
import zipfile
from contextlib import contextmanager
from pathlib import Path

import kingdee_slide.delivery as delivery

from test_delivery_bundle import _stage_complete_bundle


ROOT = Path(__file__).resolve().parents[1]


def _load_script(name: str):
    path = ROOT / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"kingdee_{name}_cli", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _installed_delivery(
    tmp_path: Path,
    *,
    with_media: bool = False,
) -> tuple[Path, str]:
    bundle, artifact_sha256 = _stage_complete_bundle(
        tmp_path,
        delivery,
        with_media=with_media,
    )
    output = tmp_path / "published" / "deck.html"
    result = delivery.install_delivery_bundle(bundle, output)
    assert result.ok, result.report.to_dict()
    return output, artifact_sha256


def test_verify_delivery_cli_returns_zero_for_a_complete_bundle(
    tmp_path: Path,
    capsys,
) -> None:
    output, artifact_sha256 = _installed_delivery(tmp_path)
    cli = _load_script("verify_delivery")

    code = cli.main([str(output)])

    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["ok"] is True
    assert payload["artifact_sha256"] == artifact_sha256
    assert payload["manifest_path"].endswith("delivery-manifest.json")


def test_verify_delivery_cli_returns_one_for_tampered_evidence(
    tmp_path: Path,
    capsys,
) -> None:
    output, artifact_sha256 = _installed_delivery(tmp_path)
    evidence_root = output.parent / "deck.evidence" / artifact_sha256
    (evidence_root / "generate-report.json").write_bytes(b"tampered")
    cli = _load_script("verify_delivery")

    code = cli.main([str(output)])

    payload = json.loads(capsys.readouterr().out)
    assert code == 1
    assert payload["ok"] is False
    assert "delivery_hash_mismatch" in {
        issue["code"] for issue in payload["issues"]
    }


def test_package_cli_refuses_invalid_delivery_and_preserves_previous_zip(
    tmp_path: Path,
    capsys,
) -> None:
    output, artifact_sha256 = _installed_delivery(tmp_path)
    evidence_root = output.parent / "deck.evidence" / artifact_sha256
    (evidence_root / "final-report.json").unlink()
    archive = tmp_path / "deck.delivery.zip"
    archive.write_bytes(b"previous-known-good-zip")
    cli = _load_script("package_delivery")

    code = cli.main([str(output), "--output", str(archive)])

    payload = json.loads(capsys.readouterr().out)
    assert code == 1
    assert payload["ok"] is False
    assert archive.read_bytes() == b"previous-known-good-zip"


def test_package_cli_atomically_writes_a_self_verifying_archive(
    tmp_path: Path,
    monkeypatch,
    capsys,
) -> None:
    output, artifact_sha256 = _installed_delivery(tmp_path)
    archive = tmp_path / "deck.delivery.zip"
    archive.write_bytes(b"previous")
    cli = _load_script("package_delivery")
    real_replace = os.replace
    replacements: list[tuple[Path, Path]] = []

    def audited_replace(source, target):
        replacements.append((Path(source), Path(target)))
        return real_replace(source, target)

    monkeypatch.setattr(cli.os, "replace", audited_replace)

    code = cli.main([str(output), "--output", str(archive)])

    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["ok"] is True
    assert payload["artifact_sha256"] == artifact_sha256
    assert replacements[-1][1] == archive
    assert replacements[-1][0].parent == archive.parent
    assert not replacements[-1][0].exists()

    with zipfile.ZipFile(archive) as package:
        names = set(package.namelist())
        package_manifest = json.loads(package.read("package-manifest.json"))
        assert package_manifest["artifact_path"] == "deck.html"
        assert package_manifest["artifact_sha256"] == artifact_sha256
        assert package_manifest["run_id"]
        assert names == {
            "package-manifest.json",
            *(entry["path"] for entry in package_manifest["files"]),
        }
        for entry in package_manifest["files"]:
            member = package.read(entry["path"])
            assert entry["bytes"] == len(member)
            assert entry["sha256"] == hashlib.sha256(member).hexdigest()
            assert not Path(entry["path"]).is_absolute()
            assert ".." not in Path(entry["path"]).parts

        extracted = tmp_path / "extracted"
        package.extractall(extracted)

    verified = delivery.verify_delivery_bundle(extracted / "deck.html")
    assert verified.ok, verified.report.to_dict()


def test_package_cli_rolls_back_previous_zip_when_directory_fsync_fails(
    tmp_path: Path,
    monkeypatch,
    capsys,
) -> None:
    output, _ = _installed_delivery(tmp_path)
    archive = tmp_path / "deck.delivery.zip"
    previous = b"previous-known-good-zip"
    archive.write_bytes(previous)
    cli = _load_script("package_delivery")
    real_replace = cli.os.replace
    real_fsync = cli.os.fsync
    archive_replaced = False
    failure_injected = False

    def recording_replace(source, target):
        nonlocal archive_replaced
        result = real_replace(source, target)
        if Path(target) == archive:
            archive_replaced = True
        return result

    def fail_first_post_replace_fsync(descriptor):
        nonlocal failure_injected
        if archive_replaced and not failure_injected:
            failure_injected = True
            raise OSError("forced archive directory fsync failure")
        return real_fsync(descriptor)

    monkeypatch.setattr(cli.os, "replace", recording_replace)
    monkeypatch.setattr(cli.os, "fsync", fail_first_post_replace_fsync)

    code = cli.main([str(output), "--output", str(archive)])

    payload = json.loads(capsys.readouterr().out)
    assert failure_injected
    assert code == 1
    assert payload["ok"] is False
    assert archive.read_bytes() == previous


def test_package_cli_serializes_archive_commit_and_rollback(
    tmp_path: Path,
) -> None:
    output, _ = _installed_delivery(tmp_path)
    archive = tmp_path / "deck.delivery.zip"
    previous = b"previous-known-good-zip"
    archive.write_bytes(previous)
    context = multiprocessing.get_context("fork")
    first_waiting_to_fail = context.Event()
    allow_first_failure = context.Event()
    second_attempted_lock = context.Event()
    second_acquired_lock = context.Event()
    results = context.Queue()

    def first_writer() -> None:
        cli = _load_script("package_delivery")
        real_replace = cli.os.replace
        real_fsync_directory = cli._fsync_directory
        archive_replaced = False
        failure_injected = False

        def recording_replace(source, target):
            nonlocal archive_replaced
            result = real_replace(source, target)
            if Path(target) == archive:
                archive_replaced = True
            return result

        def fail_post_replace_fsync(path):
            nonlocal failure_injected
            if archive_replaced and not failure_injected:
                failure_injected = True
                first_waiting_to_fail.set()
                if not allow_first_failure.wait(timeout=10):
                    raise RuntimeError("timed out waiting to inject rollback")
                raise OSError("forced first writer directory fsync failure")
            return real_fsync_directory(path)

        cli.os.replace = recording_replace
        cli._fsync_directory = fail_post_replace_fsync
        results.put(("first", cli.main([str(output), "--output", str(archive)])))

    def second_writer() -> None:
        cli = _load_script("package_delivery")
        real_archive_lock = cli._archive_lock

        @contextmanager
        def observed_archive_lock(path):
            second_attempted_lock.set()
            with real_archive_lock(path):
                second_acquired_lock.set()
                yield

        cli._archive_lock = observed_archive_lock
        results.put(("second", cli.main([str(output), "--output", str(archive)])))

    first = context.Process(target=first_writer)
    second = context.Process(target=second_writer)
    try:
        first.start()
        assert first_waiting_to_fail.wait(timeout=10)
        second.start()
        assert second_attempted_lock.wait(timeout=10)
        assert not second_acquired_lock.wait(timeout=0.5)
        allow_first_failure.set()
        first.join(timeout=10)
        second.join(timeout=10)
    finally:
        allow_first_failure.set()
        for process in (first, second):
            if process.is_alive():
                process.terminate()
                process.join(timeout=5)

    assert first.exitcode == 0
    assert second.exitcode == 0
    assert second_acquired_lock.is_set()
    codes = dict(results.get(timeout=2) for _ in range(2))
    assert codes == {"first": 1, "second": 0}
    with zipfile.ZipFile(archive) as package_file:
        assert "package-manifest.json" in package_file.namelist()


def test_package_cli_includes_external_media_sidecar(
    tmp_path: Path,
    capsys,
) -> None:
    output, _ = _installed_delivery(tmp_path, with_media=True)
    archive = tmp_path / "deck-with-media.delivery.zip"
    cli = _load_script("package_delivery")

    code = cli.main([str(output), "--output", str(archive)])

    payload = json.loads(capsys.readouterr().out)
    assert code == 0, payload
    with zipfile.ZipFile(archive) as package:
        names = set(package.namelist())
        assert any(name.startswith("deck.assets/") for name in names)
        assert any(
            "/media-sources/" in name and name.endswith(".mp4")
            for name in names
        )
        extracted = tmp_path / "media-extracted"
        package.extractall(extracted)
    verified = delivery.verify_delivery_bundle(extracted / "deck.html")
    assert verified.ok, verified.report.to_dict()


def test_package_cli_refuses_to_overwrite_delivery_media(
    tmp_path: Path,
    capsys,
) -> None:
    output, _ = _installed_delivery(tmp_path, with_media=True)
    media = next((output.parent / "deck.assets").glob("b-*/videos/*"))
    original_media = media.read_bytes()
    cli = _load_script("package_delivery")

    code = cli.main([str(output), "--output", str(media)])

    payload = json.loads(capsys.readouterr().out)
    assert code == 1, payload
    assert media.read_bytes() == original_media
    assert delivery.verify_delivery_bundle(output).ok


def test_package_cli_rejects_media_changed_after_initial_verification(
    tmp_path: Path,
    monkeypatch,
    capsys,
) -> None:
    output, _ = _installed_delivery(tmp_path, with_media=True)
    media = next((output.parent / "deck.assets").glob("b-*/videos/*"))
    cli = _load_script("package_delivery")
    real_load_manifest = cli._load_manifest

    def load_then_tamper(path):
        payload = real_load_manifest(path)
        media.write_bytes(media.read_bytes() + b"tampered")
        return payload

    monkeypatch.setattr(cli, "_load_manifest", load_then_tamper)
    archive = tmp_path / "deck.delivery.zip"

    code = cli.main([str(output), "--output", str(archive)])

    payload = json.loads(capsys.readouterr().out)
    assert code == 1, payload
    assert not archive.exists()


def test_package_cli_does_not_create_paths_inside_media_bundle(
    tmp_path: Path,
    capsys,
) -> None:
    output, _ = _installed_delivery(tmp_path, with_media=True)
    bundle_root = next((output.parent / "deck.assets").glob("b-*"))
    nested_parent = bundle_root / "new-subdir"
    archive = nested_parent / "deck.zip"
    cli = _load_script("package_delivery")

    code = cli.main([str(output), "--output", str(archive)])

    payload = json.loads(capsys.readouterr().out)
    assert code == 1, payload
    assert not nested_parent.exists()
    assert delivery.verify_delivery_bundle(output).ok


def test_package_cli_protects_all_evidence_hash_directories(
    tmp_path: Path,
    capsys,
) -> None:
    output, _ = _installed_delivery(tmp_path)
    historical = output.parent / "deck.evidence" / ("f" * 64)
    historical.mkdir()
    sentinel = historical / "keep.txt"
    sentinel.write_text("historical evidence", encoding="utf-8")
    cli = _load_script("package_delivery")

    code = cli.main([str(output), "--output", str(sentinel)])

    payload = json.loads(capsys.readouterr().out)
    assert code == 1, payload
    assert sentinel.read_text(encoding="utf-8") == "historical evidence"
    assert delivery.verify_delivery_bundle(output).ok
