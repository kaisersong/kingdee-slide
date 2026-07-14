#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kingdee_slide.validation.browser import INSTALL_COMMAND, browser_available  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check kingdee-slide runtime dependencies.")
    parser.add_argument("--require-browser", action="store_true")
    args = parser.parse_args(argv)
    available, detail = browser_available()
    payload = {
        "browser_available": available,
        "detail": detail,
        "install_command": INSTALL_COMMAND,
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 1 if args.require_browser and not available else 0


if __name__ == "__main__":
    raise SystemExit(main())

