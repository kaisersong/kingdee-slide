from __future__ import annotations

import html
import re
from typing import Any

from kingdee_slide.brand.contract import BrandContract
from kingdee_slide.ir import KingdeeDeck, Slide

from .components import render_component


def _escape(value: object) -> str:
    return html.escape(str(value or ""), quote=True)


def _style_background(assets: Any, key: str) -> str:
    return f' style="background-image:url(\'{assets.data_url(key)}\')"'


def _classification(deck: KingdeeDeck, brand: BrandContract) -> str:
    key = str(deck.metadata.get("classification") or "04-internal")
    return brand.classification_labels.get(key, "")


def _footer(
    deck: KingdeeDeck,
    brand: BrandContract,
    index: int,
    total: int,
) -> str:
    classification = _classification(deck, brand)
    right = f"{classification} · {index:02d} / {total:02d}" if classification else f"{index:02d} / {total:02d}"
    return (
        '<footer class="page-footer">'
        f'<span data-type-role="footer">{_escape(brand.legal_notice["copyright"])}</span>'
        f'<span data-type-role="footer">{_escape(right)}</span>'
        "</footer>"
    )


_LEADING_YEAR = re.compile(r"^\s*((?:19|20)\d{2})(?!\d)\s*(?:年(?:度)?)?\s*")
_ANY_YEAR = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")


def _meeting_title_parts(title: str, metadata: dict[str, object]) -> tuple[str, str]:
    prefix = _LEADING_YEAR.match(title)
    prefix_year = prefix.group(1) if prefix else ""
    explicit = str(metadata.get("year") or "").strip()
    explicit_year = explicit if re.fullmatch(r"(?:19|20)\d{2}", explicit) else ""
    date_match = _ANY_YEAR.search(str(metadata.get("date_location") or ""))
    year = explicit_year or prefix_year or (date_match.group(1) if date_match else "")

    if explicit_year and prefix_year and explicit_year != prefix_year:
        return "", title
    if prefix and prefix_year == year:
        remaining = title[prefix.end() :].strip()
        if remaining:
            return year, remaining
        return "", title
    return year, title


def _cover_identities(metadata: dict[str, object], fields: tuple[str, ...]) -> str:
    return "".join(
        f'<span class="cover-identity" data-cover-field="{field}" '
        f'data-type-role="subtitle">{_escape(metadata.get(field))}</span>'
        for field in fields
        if metadata.get(field)
    )


def render_cover(
    slide: Slide,
    deck: KingdeeDeck,
    assets: Any,
    brand: BrandContract,
    index: int,
    total: int,
) -> str:
    meeting = deck.scenario == "meeting-report"
    background = "meeting-cover" if meeting else brand.assets["cover"]
    metadata = deck.metadata
    title = slide.title or str(metadata.get("title") or "")
    subtitle = slide.subtitle or str(metadata.get("subtitle") or "")
    classification = _escape(_classification(deck, brand))
    if meeting:
        year, display_title = _meeting_title_parts(title, metadata)
        year_html = (
            f'<div class="meeting-cover-year" data-cover-field="year" '
            f'data-type-role="cover-title">{_escape(year)}</div>'
            if year
            else ""
        )
        no_year = " meeting-cover-no-year" if not year else ""
        badges = _cover_identities(metadata, ("meeting_group", "edition"))
        byline = _cover_identities(metadata, ("speaker", "department"))
        content = (
            f'<div class="meeting-cover-content{no_year}">'
            f'<p class="meeting-cover-date" data-cover-field="date_location" '
            f'data-type-role="subtitle">{_escape(metadata.get("date_location"))}</p>'
            f'{year_html}<h1 class="cover-title editable" data-cover-field="title" '
            f'data-type-role="cover-title">{_escape(display_title)}</h1>'
            f'<p class="cover-subtitle editable" data-cover-field="subtitle" '
            f'data-type-role="subtitle">{_escape(subtitle)}</p>'
            f'<div class="meeting-cover-badges">{badges}</div>'
            f'<div class="meeting-cover-byline">{byline}</div>'
            "</div>"
        )
        classes = "slide cover meeting-cover active"
    else:
        identities = _cover_identities(
            metadata,
            ("speaker", "department", "meeting_group", "edition", "date_location"),
        )
        content = (
            f'<img class="brand-motion" width="192" height="108" '
            f'src="{assets.data_url(brand.assets["motion"])}" alt="Kingdee">'
            '<div class="cover-content">'
            f'<h1 class="cover-title editable" data-cover-field="title" '
            f'data-type-role="cover-title">{_escape(title)}</h1>'
            f'<p class="cover-subtitle editable" data-cover-field="subtitle" '
            f'data-type-role="subtitle">{_escape(subtitle)}</p>'
            "</div>"
            f'<div class="cover-identities">{identities}</div>'
        )
        classes = "slide cover standard-cover active"
    return (
        f'<section id="{_escape(slide.id)}" class="{classes}" data-role="cover" '
        f'data-layout="cover" data-surface="dark" data-slide-title="{_escape(title)}" '
        f'data-notes="{_escape(slide.notes)}" '
        f'aria-hidden="false"{_style_background(assets, background)}>'
        '<div class="slide-shell">'
        f'{content}<span class="cover-confidentiality" '
        f'data-cover-field="confidentiality" data-type-role="footer">{classification}</span>'
        "</div></section>"
    )


def render_agenda(
    slide: Slide,
    deck: KingdeeDeck,
    assets: Any,
    brand: BrandContract,
    index: int,
    total: int,
) -> str:
    items = [item.strip() for item in slide.subtitle.split("\n") if item.strip()]
    rows = "".join(
        f'<div class="agenda-item"><span class="agenda-index" data-type-role="label">'
        f'{position:02d}</span><span class="editable" data-type-role="body">'
        f'{_escape(item)}</span></div>'
        for position, item in enumerate(items, start=1)
    )
    return (
        f'<section id="{_escape(slide.id)}" class="slide agenda" data-role="agenda" '
        f'data-layout="agenda" data-surface="light" '
        f'data-slide-title="{_escape(slide.title)}" data-notes="{_escape(slide.notes)}" '
        f'aria-hidden="true"{_style_background(assets, brand.assets["agenda"])}>'
        '<div class="slide-shell">'
        f'<img class="brand-logo" src="{assets.data_url(brand.assets["logo-light"])}" alt="Kingdee">'
        '<header class="page-header"><div><div class="page-kicker" '
        'data-type-role="label">AGENDA</div>'
        f'<h2 class="page-title editable" data-type-role="page-title">{_escape(slide.title)}</h2>'
        '<div class="title-rule"></div></div></header>'
        f'<div class="agenda-list">{rows}</div>{_footer(deck, brand, index, total)}'
        "</div></section>"
    )


def render_section(
    slide: Slide,
    deck: KingdeeDeck,
    assets: Any,
    brand: BrandContract,
    index: int,
    total: int,
) -> str:
    section_index = sum(
        candidate.role == "section" for candidate in deck.slides[:index]
    )
    return (
        f'<section id="{_escape(slide.id)}" class="slide section" data-role="section" '
        f'data-layout="section" data-surface="dark" '
        f'data-slide-title="{_escape(slide.title)}" data-notes="{_escape(slide.notes)}" '
        f'aria-hidden="true"{_style_background(assets, brand.assets["section"])}>'
        '<div class="slide-shell">'
        f'<img class="brand-logo" src="{assets.data_url(brand.assets["logo-dark"])}" alt="Kingdee">'
        '<div class="section-content">'
        f'<span class="section-number" data-type-role="label">SECTION {section_index:02d}</span>'
        f'<h2 class="section-title editable" data-type-role="page-title">{_escape(slide.title)}</h2>'
        f'<p class="section-subtitle editable" data-type-role="subtitle">{_escape(slide.subtitle)}</p>'
        f'</div>{_footer(deck, brand, index, total)}</div></section>'
    )


def render_content(
    slide: Slide,
    deck: KingdeeDeck,
    assets: Any,
    brand: BrandContract,
    index: int,
    total: int,
) -> str:
    component_count = len(slide.components)
    layout = slide.layout or (
        "wide"
        if component_count <= 1
        else "two-column"
        if component_count == 2
        else "grid"
    )
    surface = brand.role_surfaces["content"]
    body = "".join(
        render_component(
            component,
            assets.data_url,
            assets.icon_urls,
            surface,
        )
        for component in slide.components
    )
    kicker = (
        f'<div class="page-kicker editable" data-type-role="label">{_escape(slide.subtitle)}</div>'
        if slide.subtitle
        else ""
    )
    section_classes = "slide content content-with-kicker" if kicker else "slide content"
    return (
        f'<section id="{_escape(slide.id)}" class="{section_classes}" data-role="content" '
        f'data-layout="{_escape(layout)}" data-surface="{surface}" '
        f'data-slide-title="{_escape(slide.title)}" '
        f'data-notes="{_escape(slide.notes)}" aria-hidden="true">'
        '<div class="slide-shell">'
        f'<img class="brand-logo content-logo" src="{assets.data_url(brand.assets["logo-light"])}" alt="Kingdee">'
        '<header class="page-header"><div>'
        f'{kicker}<h2 class="page-title editable" data-type-role="page-title">'
        f'{_escape(slide.title)}</h2><div class="title-rule"></div></div></header>'
        f'<div class="content-area" data-layout="{_escape(layout)}">{body}</div>'
        f'{_footer(deck, brand, index, total)}</div></section>'
    )


def render_closing(
    slide: Slide,
    deck: KingdeeDeck,
    assets: Any,
    brand: BrandContract,
    index: int,
    total: int,
) -> str:
    meeting = deck.scenario == "meeting-report"
    background = "meeting-closing" if meeting else brand.assets["closing"]
    logo = "meeting-wordmark" if meeting else brand.assets["logo-dark"]
    thanks = (
        ""
        if meeting
        else f'<img class="closing-wordmark" src="{assets.data_url(brand.assets["thanks"])}" alt="">'
    )
    if not meeting and brand.id == "group-standard-2024":
        return (
            f'<section id="{_escape(slide.id)}" class="slide closing" '
            f'data-role="closing" data-layout="closing" data-surface="dark" '
            f'data-slide-title="{_escape(slide.title)}" '
            f'data-notes="{_escape(slide.notes)}" role="img" aria-label="致谢页" '
            f'aria-hidden="true"{_style_background(assets, background)}>'
            '<div class="slide-shell">'
            f'<img class="brand-logo" src="{assets.data_url(logo)}" '
            f'alt="Kingdee">{thanks}{_footer(deck, brand, index, total)}'
            "</div></section>"
        )
    return (
        f'<section id="{_escape(slide.id)}" class="slide closing" data-role="closing" '
        f'data-layout="closing" data-surface="dark" '
        f'data-slide-title="{_escape(slide.title)}" data-notes="{_escape(slide.notes)}" '
        f'aria-hidden="true"{_style_background(assets, background)}>'
        '<div class="slide-shell">'
        f'<img class="brand-logo" src="{assets.data_url(logo)}" alt="Kingdee">{thanks}'
        '<div class="closing-content">'
        f'<h2 class="closing-title editable" data-type-role="page-title">{_escape(slide.title)}</h2>'
        f'<p class="closing-subtitle editable" data-type-role="subtitle">{_escape(slide.subtitle)}</p>'
        f'</div>{_footer(deck, brand, index, total)}</div></section>'
    )


def render_legal(
    slide: Slide,
    deck: KingdeeDeck,
    assets: Any,
    brand: BrandContract,
    index: int,
    total: int,
) -> str:
    classification = str(deck.metadata.get("classification") or "04-internal")
    internal = classification != "public"
    body = (
        f'{brand.legal_notice["confidential_claim"]} '
        f'{brand.classification_labels.get(classification, "")}'
        if internal
        else brand.legal_notice["public_notice"]
    )
    return (
        f'<section id="{_escape(slide.id)}" class="slide legal" data-role="legal" '
        f'data-layout="legal" data-surface="dark" '
        f'data-slide-title="{_escape(slide.title)}" data-notes="{_escape(slide.notes)}" '
        f'aria-hidden="true" style="background-color:{brand.colors["blue"]}">'
        '<div class="slide-shell">'
        f'<img class="brand-logo" src="{assets.data_url(brand.assets["logo-dark"])}" alt="Kingdee">'
        '<div class="legal-content">'
        f'<h2 class="legal-title" data-type-role="page-title">{_escape(slide.title)}</h2>'
        f'<p class="legal-copy" data-type-role="legal">{_escape(body)}</p>'
        f'<p class="legal-version" data-type-role="legal">{_escape(brand.legal_notice["version"])}</p>'
        f'</div>{_footer(deck, brand, index, total)}</div></section>'
    )


RENDERERS = {
    "cover": render_cover,
    "agenda": render_agenda,
    "section": render_section,
    "content": render_content,
    "closing": render_closing,
    "legal": render_legal,
}
