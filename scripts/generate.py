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
from kingdee_slide.release import generate_release  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Generate a validated Kingdee HTML presentation."
    )
    parser.add_argument("--scenario", required=True, choices=("standard", "meeting-report"))
    parser.add_argument("--input", required=True)
    parser.add_argument(
        "--output",
        help="Output HTML path; required unless --check is used",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help=(
            "Fast pre-flight: validate schema, normalization, planning and all "
            "policy/IR rules, then stop before rendering HTML or browser QA. "
            "Produces no deliverable artifact"
        ),
    )
    parser.add_argument(
        "--report",
        help="Write a development report; only valid with --relaxed --no-evidence",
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
    parser.add_argument(
        "--editor-mode",
        choices=("legacy", "structured"),
        default="legacy",
        help="Generate legacy HTML or the structured read-only development shell",
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    browser_runner: BrowserRunner | None = None,
) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.check and (args.relaxed or args.no_evidence or args.strict):
        parser.error("--check cannot be combined with --relaxed, --no-evidence, or --strict")
    if args.check and args.editor_mode == "structured":
        parser.error("--check cannot be combined with --editor-mode structured")
    if not args.check and not args.output:
        parser.error("--output is required unless --check is used")
    if args.strict and (args.relaxed or args.no_evidence):
        parser.error("--strict cannot be combined with --relaxed or --no-evidence")
    if args.relaxed != args.no_evidence:
        parser.error("--relaxed and --no-evidence must be used together")
    if args.report and not (args.relaxed or args.check):
        parser.error("--report is only valid with --relaxed --no-evidence or --check")
    if args.editor_mode == "structured" and not args.relaxed:
        parser.error(
            "--editor-mode structured requires --relaxed --no-evidence until Task 8C"
        )
    if args.check:
        output = args.output or str(Path(args.input).with_suffix(".check.html"))
        result = generate_file(
            args.scenario,
            args.input,
            output,
            strict=True,
            check_only=True,
            report_path=args.report,
            browser_runner=browser_runner or production_browser_runner,
        )
    elif args.relaxed:
        result = generate_file(
            args.scenario,
            args.input,
            args.output,
            strict=False,
            report_path=args.report,
            browser_runner=browser_runner or production_browser_runner,
            editor_mode=args.editor_mode,
        )
    else:
        result = generate_release(
            args.scenario,
            args.input,
            args.output,
            browser_qa_runner=browser_runner,
        )
    print(json.dumps(result.report.to_dict(), ensure_ascii=False, indent=2))
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
