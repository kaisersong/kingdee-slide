from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


Severity = Literal["fatal", "warning"]


@dataclass(frozen=True)
class Issue:
    code: str
    message: str
    severity: Severity = "fatal"
    slide_id: str | None = None


@dataclass(frozen=True)
class ValidationReport:
    issues: tuple[Issue, ...] = ()

    @property
    def ok(self) -> bool:
        return not any(issue.severity == "fatal" for issue in self.issues)

    @property
    def fatal(self) -> tuple[Issue, ...]:
        return tuple(issue for issue in self.issues if issue.severity == "fatal")

    @property
    def warnings(self) -> tuple[Issue, ...]:
        return tuple(issue for issue in self.issues if issue.severity == "warning")

    @property
    def codes(self) -> tuple[str, ...]:
        return tuple(issue.code for issue in self.issues)

    def merge(self, *others: "ValidationReport") -> "ValidationReport":
        return ValidationReport(
            self.issues + tuple(issue for other in others for issue in other.issues)
        )
