from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import zipfile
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


def _installed_delivery(tmp_path: Path) -> tuple[Path, str]:
    bundle, artifact_sha256 = _stage_complete_bundle(tmp_path, delivery)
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
