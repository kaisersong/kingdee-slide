from __future__ import annotations

from pathlib import PurePosixPath
from typing import Any


def is_safe_relative_source_file_name(value: Any) -> bool:
    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or "\\" in value
        or "\x00" in value
    ):
        return False
    segments = value.split("/")
    return not (
        PurePosixPath(value).is_absolute()
        or any(segment in {"", ".", ".."} for segment in segments)
        or segments[0].startswith("~")
        or (
            len(segments[0]) >= 2
            and segments[0][0].isalpha()
            and segments[0][1] == ":"
        )
    )


def require_safe_relative_source_file_name(value: Any) -> str:
    if not is_safe_relative_source_file_name(value):
        raise ValueError("source file_name must be a safe relative path")
    return value
