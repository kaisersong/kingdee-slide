from __future__ import annotations

import re

from bs4 import BeautifulSoup

from kingdee_slide.brand.contract import DEFAULT_BRAND, resolve_brand
from kingdee_slide.errors import ContractError

from .cover_text import validate_cover_text
from .issues import Issue, ValidationReport


RULE_RE = re.compile(r"([^{}]+)\{([^{}]*)\}", re.DOTALL)
FONT_RE = re.compile(r"font-family\s*:\s*([^;}!]+)(?:\s*!important)?", re.IGNORECASE)


def _body_first_font(css: str) -> str:
    value = ""
    for rule in RULE_RE.finditer(css):
        selectors = {selector.strip() for selector in rule.group(1).split(",")}
        if "body" not in selectors:
            continue
        declarations = tuple(FONT_RE.finditer(rule.group(2)))
        if declarations:
            value = declarations[-1].group(1)
    return value.split(",", 1)[0].strip().strip("'\"")


def validate_brand_html(html_text: str) -> ValidationReport:
    soup = BeautifulSoup(html_text, "html.parser")
    issues: list[Issue] = []
    body = soup.body
    if body is None or body.get("data-preset") != "Kingdee":
        issues.append(Issue("preset_identity", 'body[data-preset] must equal "Kingdee"'))
    try:
        brand = resolve_brand(
            str(body.get("data-brand-contract", "")) if body is not None else None
        )
    except ContractError as exc:
        issues.append(Issue("brand_profile_unknown", str(exc)))
        brand = DEFAULT_BRAND

    css = "\n".join(style.get_text() for style in soup.find_all("style"))
    if _body_first_font(css) != brand.font_stack[0]:
        issues.append(Issue("font_stack_order", "Microsoft YaHei must be the first font"))

    slides = soup.select("section.slide, section[data-role]")
    covers = []
    if slides:
        if str(slides[0].get("data-role", "")) != "cover":
            issues.append(Issue("cover_role_identity", "first slide must retain cover role"))
        covers.append(slides[0])
    for cover in covers:
        for component in cover.select("[data-component-role]"):
            role = str(component.get("data-component-role", ""))
            if role not in brand.allowed_components["cover"]:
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

    allowed_type_roles = set(brand.type_roles)
    for node in soup.select("[data-type-role]"):
        role = str(node.get("data-type-role", ""))
        if role not in allowed_type_roles:
            issues.append(Issue("type_role_unknown", f"unknown data-type-role: {role}"))
            continue
        slide = node.find_parent("section", attrs={"data-role": True})
        slide_role = str(slide.get("data-role", "")) if slide else ""
        component = node.find_parent(attrs={"data-component-role": True})
        component_role = str(component.get("data-component-role", "")) if component else ""
        if role == "legal" and slide_role != "legal":
            issues.append(
                Issue("type_role_legal_scope", "legal text role is only valid on legal pages")
            )
        if role == "caption" and component_role not in {"image", "quote", "video"}:
            issues.append(
                Issue(
                    "type_role_caption_scope",
                    "caption text role is only valid in image, quote, or video components",
                )
            )
        if role == "label":
            allowed_label = (
                component_role == "icon-grid"
                or any(
                    css_class in set(node.get("class", []))
                    for css_class in (
                        "page-kicker",
                        "agenda-index",
                        "section-number",
                        "sequence-index",
                    )
                )
            )
            if not allowed_label:
                issues.append(
                    Issue(
                        "type_role_label_scope",
                        "label text role is outside an approved short-label position",
                    )
                )
            if component_role == "icon-grid" and len(node.get_text(strip=True)) > 16:
                issues.append(
                    Issue("type_role_label_length", "icon-grid label exceeds 16 characters")
                )

    for component in soup.select("[data-component-role]"):
        for node in component.select(".editable"):
            if node.get_text(" ", strip=True) and not node.has_attr("data-type-role"):
                issues.append(
                    Issue(
                        "type_role_missing",
                        "visible component text is missing data-type-role",
                    )
                )

    for surface in soup.select('[data-surface="dark"]'):
        for icon in surface.select("[data-icon-variant]"):
            if str(icon.get("data-icon-variant", "")) != "dark":
                issues.append(
                    Issue(
                        "dark_surface_icon_variant",
                        "dark surfaces must use the dark icon asset variant",
                    )
                )
    return ValidationReport(tuple(issues))
