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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Generate a validated Kingdee HTML presentation."
    )
    parser.add_argument("--scenario", required=True, choices=("standard", "meeting-report"))
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--report", help="Write the merged validation report as JSON")
    parser.add_argument("--strict", action="store_true")
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    browser_runner: BrowserRunner | None = None,
) -> int:
    args = build_parser().parse_args(argv)
    result = generate_file(
        args.scenario,
        args.input,
        args.output,
        strict=args.strict,
        report_path=args.report,
        browser_runner=browser_runner or production_browser_runner,
    )
    print(json.dumps(result.report.to_dict(), ensure_ascii=False, indent=2))
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

