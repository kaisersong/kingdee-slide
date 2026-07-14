#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kingdee_slide.validation.browser import DEFAULT_VIEWPORTS, run_browser_qa  # noqa: E402


def parse_viewport(value: str) -> tuple[int, int]:
    try:
        width_text, height_text = value.lower().split("x", 1)
        width, height = int(width_text), int(height_text)
    except (TypeError, ValueError) as exc:
        raise argparse.ArgumentTypeError("viewport must use WIDTHxHEIGHT") from exc
    if width < 1 or height < 1:
        raise argparse.ArgumentTypeError("viewport dimensions must be positive")
    return width, height


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Playwright QA for a Kingdee HTML deck.")
    parser.add_argument("artifact")
    parser.add_argument(
        "--viewport",
        action="append",
        type=parse_viewport,
        help="Repeatable WIDTHxHEIGHT viewport; defaults to the canonical matrix",
    )
    parser.add_argument("--work-dir", help="Directory for per-slide screenshots")
    parser.add_argument("--report", help="JSON report path")
    args = parser.parse_args(argv)
    report = run_browser_qa(
        args.artifact,
        viewports=args.viewport or DEFAULT_VIEWPORTS,
        work_dir=args.work_dir,
        report_path=args.report,
    )
    print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

