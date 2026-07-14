from __future__ import annotations

import re

from bs4 import BeautifulSoup

from kingdee_slide.brand.contract import KINGDEE_BRAND

from .cover_text import validate_cover_text
from .issues import Issue, ValidationReport


FONT_RE = re.compile(r"font-family\s*:\s*([^;}]+)", re.IGNORECASE)


def _first_font(css: str) -> str:
    match = FONT_RE.search(css)
    if not match:
        return ""
    return match.group(1).split(",", 1)[0].strip().strip("'\"")


def validate_brand_html(html_text: str) -> ValidationReport:
    soup = BeautifulSoup(html_text, "html.parser")
    issues: list[Issue] = []
    body = soup.body
    if body is None or body.get("data-preset") != "Kingdee":
        issues.append(Issue("preset_identity", 'body[data-preset] must equal "Kingdee"'))

    css = "\n".join(style.get_text() for style in soup.find_all("style"))
    if _first_font(css) != KINGDEE_BRAND.font_stack[0]:
        issues.append(Issue("font_stack_order", "Microsoft YaHei must be the first font"))

    for cover in soup.select('[data-role="cover"]'):
        for component in cover.select("[data-component-role]"):
            role = str(component.get("data-component-role", ""))
            if role not in KINGDEE_BRAND.allowed_components["cover"]:
                issues.append(
                    Issue(
                        f"cover_forbidden_component:{role}",
                        f"cover contains forbidden component: {role}",
                    )
                )
        fields = {
            str(element.get("data-cover-field")): element.get_text(" ", strip=True)
            for element in cover.select("[data-cover-field]")
        }
        for field, match in validate_cover_text(fields):
            issues.append(
                Issue(
                    "cover_kpi_text",
                    f"cover field {field} contains KPI or list text: {match}",
                )
            )
    return ValidationReport(tuple(issues))
