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
    generate_file,
    production_browser_runner,
)
from kingdee_slide.io import write_json_atomic  # noqa: E402
from kingdee_slide.release import generate_release  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Generate a validated Kingdee HTML presentation."
    )
    parser.add_argument("--scenario", required=True, choices=("standard", "meeting-report"))
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument(
        "--report",
        help="Optionally copy the command summary report; production evidence is automatic",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Deprecated compatibility spelling; production mode is strict by default",
    )
    parser.add_argument(
        "--relaxed",
        action="store_true",
        help="Use the legacy development path; requires --no-evidence",
    )
    parser.add_argument(
        "--no-evidence",
        action="store_true",
        help="Disable the delivery evidence transaction; requires --relaxed",
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    browser_runner: BrowserRunner | None = None,
) -> int:
    args = build_parser().parse_args(argv)
    if args.relaxed != args.no_evidence:
        build_parser().error("--relaxed and --no-evidence must be used together")
    if args.relaxed:
        result = generate_file(
            args.scenario,
            args.input,
            args.output,
            strict=False,
            report_path=args.report,
            browser_runner=browser_runner or production_browser_runner,
        )
    else:
        result = generate_release(
            args.scenario,
            args.input,
            args.output,
            browser_qa_runner=browser_runner,
        )
        if args.report:
            write_json_atomic(args.report, result.report.to_dict())
    print(json.dumps(result.report.to_dict(), ensure_ascii=False, indent=2))
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
