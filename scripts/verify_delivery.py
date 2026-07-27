#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Sequence


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kingdee_slide.io import write_json_atomic  # noqa: E402
from kingdee_slide.delivery import verify_delivery_bundle  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Verify an installed Kingdee HTML delivery and its evidence."
    )
    parser.add_argument("artifact", help="Path to the delivered HTML file")
    parser.add_argument("--report", help="Write the verification result as JSON")
    return parser


def _sha256_if_file(path: Path) -> str:
    if path.is_symlink() or not path.is_file():
        return ""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def _manifest_metadata(path: Path | None) -> dict[str, Any]:
    if path is None or path.is_symlink() or not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    if not isinstance(payload, dict):
        return {}
    return {
        "run_id": payload.get("run_id", ""),
        "artifact_sha256": payload.get("artifact_sha256", ""),
    }


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    artifact = Path(args.artifact).expanduser()
    result = verify_delivery_bundle(artifact)
    payload = result.report.to_dict()
    payload.update(
        {
            "artifact_path": str(artifact.resolve(strict=False)),
            "manifest_path": (
                str(result.manifest_path.resolve(strict=False))
                if result.manifest_path is not None
                else ""
            ),
            **_manifest_metadata(result.manifest_path),
        }
    )
    if not payload.get("artifact_sha256"):
        payload["artifact_sha256"] = _sha256_if_file(artifact)
    if args.report:
        write_json_atomic(args.report, payload)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
