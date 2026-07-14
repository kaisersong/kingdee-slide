#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kingdee_slide.pipeline import (  # noqa: E402
    BrowserRunner,
    production_browser_runner,
    validate_artifact_file,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Validate an existing Kingdee HTML presentation."
    )
    parser.add_argument("artifact")
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--report", help="Write the merged validation report as JSON")
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    browser_runner: BrowserRunner | None = None,
) -> int:
    args = build_parser().parse_args(argv)
    result = validate_artifact_file(
        args.artifact,
        strict=args.strict,
        report_path=args.report,
        browser_runner=browser_runner or production_browser_runner,
    )
    print(json.dumps(result.report.to_dict(), ensure_ascii=False, indent=2))
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

