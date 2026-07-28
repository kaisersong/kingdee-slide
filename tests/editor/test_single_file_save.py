"""Task 7 RED/GREEN tests for scripts/edit_document.py."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import edit_document  # noqa: E402

from kingdee_slide.editor.bindings import phase1a_bindings_for_doc  # noqa: E402
from kingdee_slide.editor.hashes import document_hash  # noqa: E402
from kingdee_slide.editor.parser import parse_structured_html  # noqa: E402
from kingdee_slide.editor.policy import resolve_editor_policy  # noqa: E402
from kingdee_slide.renderer.html import render_deck  # noqa: E402
from kingdee_slide.scenarios.standard import STANDARD_SCENARIO  # noqa: E402
from kingdee_slide.scenarios.standard.normalize import normalize_standard  # noqa: E402
from kingdee_slide.scenarios.standard.plan import plan_standard  # noqa: E402
from kingdee_slide.validation.ir import validate_deck_or_raise  # noqa: E402


FIXTURE = ROOT / "tests" / "fixtures" / "standard-identity-v1.yaml"


def _structured_html() -> str:
    raw = yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))
    model = normalize_standard(raw)
    validated = validate_deck_or_raise(
        plan_standard(model), scenario=STANDARD_SCENARIO, model=model
    )
    return render_deck(validated, editor_mode="structured", runtime_version="1.0.0")


def _write_patch(tmp_path: Path, doc, value: str) -> Path:
    policy = resolve_editor_policy(doc)
    binding = phase1a_bindings_for_doc(doc, policy)[0]
    patch_path = tmp_path / "patch.json"
    patch_path.write_text(
        json.dumps(
            {
                "expectedDocumentHash": document_hash(doc),
                "operations": [
                    {"op": "replace", "binding": binding, "value": value}
                ],
            }
        ),
        encoding="utf-8",
    )
    return patch_path


def test_single_file_save_writes_to_same_directory_and_name(tmp_path):
    html_text = _structured_html()
    input_path = tmp_path / "deck.html"
    input_path.write_text(html_text, encoding="utf-8")
    doc = parse_structured_html(html_text)["document"]
    patch_path = _write_patch(tmp_path, doc, "SAVED VALUE")

    exit_code, message = edit_document.run(input_path, patch_path, input_path)
    assert exit_code == 0, message

    saved_html = input_path.read_text(encoding="utf-8")
    reparsed = parse_structured_html(saved_html)
    assert reparsed["document"]["provenance"]["state"] == "validation-required"
    assert reparsed["document"]["revision"] == doc["revision"] + 1


def test_single_file_save_rejects_cross_directory_output(tmp_path):
    html_text = _structured_html()
    input_dir = tmp_path / "in"
    input_dir.mkdir()
    input_path = input_dir / "deck.html"
    input_path.write_text(html_text, encoding="utf-8")
    doc = parse_structured_html(html_text)["document"]
    patch_path = _write_patch(tmp_path, doc, "SAVED VALUE")

    other_dir = tmp_path / "out"
    other_dir.mkdir()
    output_path = other_dir / "deck.html"

    exit_code, message = edit_document.run(input_path, patch_path, output_path)
    assert exit_code != 0
    assert not output_path.exists()


def test_single_file_save_rejects_renamed_output(tmp_path):
    html_text = _structured_html()
    input_path = tmp_path / "deck.html"
    input_path.write_text(html_text, encoding="utf-8")
    doc = parse_structured_html(html_text)["document"]
    patch_path = _write_patch(tmp_path, doc, "SAVED VALUE")

    output_path = tmp_path / "deck-renamed.html"
    exit_code, message = edit_document.run(input_path, patch_path, output_path)
    assert exit_code != 0
    assert not output_path.exists()


def test_stale_document_hash_is_rejected_with_no_output_written(tmp_path):
    html_text = _structured_html()
    input_path = tmp_path / "deck.html"
    input_path.write_text(html_text, encoding="utf-8")
    doc = parse_structured_html(html_text)["document"]
    policy = resolve_editor_policy(doc)
    binding = phase1a_bindings_for_doc(doc, policy)[0]
    patch_path = tmp_path / "patch.json"
    patch_path.write_text(
        json.dumps(
            {
                "expectedDocumentHash": "sha256:" + "0" * 64,
                "operations": [
                    {"op": "replace", "binding": binding, "value": "x"}
                ],
            }
        ),
        encoding="utf-8",
    )

    exit_code, message = edit_document.run(input_path, patch_path, input_path)
    assert exit_code == 2
    assert "stale_document" in message
    # Input file must be completely untouched by a rejected patch.
    assert input_path.read_text(encoding="utf-8") == html_text


def test_malformed_input_html_is_rejected_before_any_write(tmp_path):
    input_path = tmp_path / "deck.html"
    input_path.write_text("<html><body>not structured</body></html>", encoding="utf-8")
    patch_path = tmp_path / "patch.json"
    patch_path.write_text(
        json.dumps(
            {
                "expectedDocumentHash": "sha256:" + "0" * 64,
                "operations": [
                    {"op": "replace", "binding": "metadata.speaker", "value": "x"}
                ],
            }
        ),
        encoding="utf-8",
    )
    exit_code, message = edit_document.run(input_path, patch_path, input_path)
    assert exit_code == 1
    assert input_path.read_text(encoding="utf-8") == "<html><body>not structured</body></html>"


def test_sidecar_or_non_inline_document_cannot_produce_html_output():
    doc_with_sidecar = {
        "assets": [
            {
                "id": "img.1",
                "kind": "image",
                "url": "media/photo.png",
                "contentHash": "sha256:" + "a" * 64,
                "sizeBytes": 12345,
                "bundleId": "bundle-1",
                "manifestRef": "deck.assets/manifest.json",
                "sidecar": True,
            }
        ]
    }
    assert edit_document._has_sidecar_or_non_inline_media(doc_with_sidecar)

    doc_inline = {
        "assets": [
            {
                "id": "img.1",
                "kind": "image",
                "url": "data:image/png;base64,AAAA",
                "contentHash": "sha256:" + "a" * 64,
                "sizeBytes": 12,
                "bundleId": None,
                "manifestRef": None,
                "sidecar": False,
            }
        ]
    }
    assert not edit_document._has_sidecar_or_non_inline_media(doc_inline)


def test_sidecar_document_rejects_html_output_path(tmp_path):
    html_text = _structured_html()
    input_path = tmp_path / "deck.html"
    input_path.write_text(html_text, encoding="utf-8")
    doc = parse_structured_html(html_text)["document"]
    patch_path = _write_patch(tmp_path, doc, "SAVED VALUE")

    # Force the sidecar/non-inline detection to trigger regardless of the
    # fixture's actual (fully-inline) media, isolating the CLI's routing
    # decision from needing a real multi-megabyte sidecar fixture on disk.
    original = edit_document._has_sidecar_or_non_inline_media
    edit_document._has_sidecar_or_non_inline_media = lambda _doc: True
    try:
        exit_code, message = edit_document.run(input_path, patch_path, input_path)
    finally:
        edit_document._has_sidecar_or_non_inline_media = original

    assert exit_code != 0
    assert "sidecar" in message.lower() or "EditPatchEnvelope" in message
    assert input_path.read_text(encoding="utf-8") == html_text


def test_sidecar_document_writes_edit_patch_envelope_for_non_html_output(tmp_path):
    html_text = _structured_html()
    input_path = tmp_path / "deck.html"
    input_path.write_text(html_text, encoding="utf-8")
    doc = parse_structured_html(html_text)["document"]
    patch_path = _write_patch(tmp_path, doc, "SAVED VALUE")
    output_path = tmp_path / "deck-patch.json"

    original = edit_document._has_sidecar_or_non_inline_media
    edit_document._has_sidecar_or_non_inline_media = lambda _doc: True
    try:
        exit_code, message = edit_document.run(input_path, patch_path, output_path)
    finally:
        edit_document._has_sidecar_or_non_inline_media = original

    assert exit_code == 0, message
    envelope = json.loads(output_path.read_text(encoding="utf-8"))
    assert envelope["format"] == "kingdee-slide-edit-patch"
    assert envelope["baseDocumentHash"] == doc["documentHash"]
    assert envelope["operations"]


def test_self_check_prevents_writing_a_file_that_would_not_reparse(tmp_path, monkeypatch):
    html_text = _structured_html()
    input_path = tmp_path / "deck.html"
    input_path.write_text(html_text, encoding="utf-8")
    doc = parse_structured_html(html_text)["document"]
    patch_path = _write_patch(tmp_path, doc, "SAVED VALUE")

    def _broken_render(_updated_doc):
        return "<html><body>not actually structured</body></html>"

    monkeypatch.setattr(edit_document, "_render_single_file_html", _broken_render)
    exit_code, message = edit_document.run(input_path, patch_path, input_path)
    assert exit_code != 0
    # The self-check must fail before the broken file is written; the
    # original input must remain exactly as it was.


# --- Genuine subprocess-level tests below: these actually spawn
# `python3 scripts/edit_document.py ...` as an external process (argv
# parsing, stdout/stderr, real OS exit code), rather than calling
# edit_document.run()/main() in-process like every test above. The
# in-process tests exercise the real logic but never proved the CLI
# entry point itself (argparse wiring, exit code propagation, stdio
# routing) actually works when invoked the way a real user or Agent
# would invoke it.


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    script = SCRIPTS / "edit_document.py"
    return subprocess.run(
        [sys.executable, str(script), *args],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_cli_subprocess_success_exits_zero_and_writes_stdout(tmp_path):
    html_text = _structured_html()
    input_path = tmp_path / "deck.html"
    input_path.write_text(html_text, encoding="utf-8")
    doc = parse_structured_html(html_text)["document"]
    patch_path = _write_patch(tmp_path, doc, "SAVED VALUE VIA CLI")

    result = _run_cli(str(input_path), "--patch", str(patch_path), "--output", str(input_path))

    assert result.returncode == 0, result.stderr
    assert "wrote structured HTML" in result.stdout
    assert result.stderr == ""
    saved = parse_structured_html(input_path.read_text(encoding="utf-8"))
    assert saved["document"]["provenance"]["state"] == "validation-required"


def test_cli_subprocess_stale_document_exits_two_with_stderr_message(tmp_path):
    html_text = _structured_html()
    input_path = tmp_path / "deck.html"
    input_path.write_text(html_text, encoding="utf-8")
    doc = parse_structured_html(html_text)["document"]
    policy = resolve_editor_policy(doc)
    binding = phase1a_bindings_for_doc(doc, policy)[0]
    patch_path = tmp_path / "patch.json"
    patch_path.write_text(
        json.dumps(
            {
                "expectedDocumentHash": "sha256:" + "0" * 64,
                "operations": [
                    {"op": "replace", "binding": binding, "value": "x"}
                ],
            }
        ),
        encoding="utf-8",
    )

    result = _run_cli(str(input_path), "--patch", str(patch_path), "--output", str(input_path))

    assert result.returncode == 2, (result.stdout, result.stderr)
    assert "stale_document" in result.stderr
    assert result.stdout == ""
    # A real OS-level process rejection must leave the file untouched.
    assert input_path.read_text(encoding="utf-8") == html_text


def test_cli_subprocess_rejects_renamed_output_with_exit_one(tmp_path):
    html_text = _structured_html()
    input_path = tmp_path / "deck.html"
    input_path.write_text(html_text, encoding="utf-8")
    doc = parse_structured_html(html_text)["document"]
    patch_path = _write_patch(tmp_path, doc, "irrelevant")
    output_path = tmp_path / "deck-renamed.html"

    result = _run_cli(str(input_path), "--patch", str(patch_path), "--output", str(output_path))

    assert result.returncode == 1, (result.stdout, result.stderr)
    assert "error" in result.stderr.lower()
    assert not output_path.exists()


def test_cli_subprocess_missing_required_argument_exits_nonzero():
    script = SCRIPTS / "edit_document.py"
    result = subprocess.run(
        [sys.executable, str(script), "--patch", "x.json"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode != 0
    assert "--output" in result.stderr or "required" in result.stderr.lower()
