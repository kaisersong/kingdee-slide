from __future__ import annotations

import html
import re
from collections.abc import Callable

from kingdee_slide.ir import KingdeeDeck, Slide

from .components import render_component


def _escape(value: object) -> str:
    return html.escape(str(value or ""), quote=True)


def _style_background(asset_url: Callable[[str], str], key: str) -> str:
    return f' style="background-image:url(\'{asset_url(key)}\')"'


def _footer(slide: Slide, index: int, total: int) -> str:
    return (
        '<footer class="page-footer">'
        f'<span>{_escape(slide.id)}</span><span>{index:02d} / {total:02d}</span>'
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
        f'<span class="cover-identity" data-cover-field="{field}">{_escape(metadata.get(field))}</span>'
        for field in fields
        if metadata.get(field)
    )


def render_cover(
    slide: Slide,
    deck: KingdeeDeck,
    asset_url: Callable[[str], str],
    index: int,
    total: int,
) -> str:
    meeting = deck.scenario == "meeting-report"
    background = "meeting-cover" if meeting else "homepage"
    metadata = deck.metadata
    title = slide.title or str(metadata.get("title") or "")
    subtitle = slide.subtitle or str(metadata.get("subtitle") or "")
    confidentiality = _escape(metadata.get("confidentiality"))
    if meeting:
        year, display_title = _meeting_title_parts(title, metadata)
        year_html = (
            f'<div class="meeting-cover-year" data-cover-field="year">{_escape(year)}</div>'
            if year
            else ""
        )
        no_year = " meeting-cover-no-year" if not year else ""
        badges = _cover_identities(metadata, ("meeting_group", "edition"))
        byline = _cover_identities(metadata, ("speaker", "department"))
        content = (
            f'<div class="meeting-cover-content{no_year}">'
            f'<p class="meeting-cover-date" data-cover-field="date_location">{_escape(metadata.get("date_location"))}</p>'
            f'{year_html}<h1 class="cover-title editable" data-cover-field="title">{_escape(display_title)}</h1>'
            f'<p class="cover-subtitle editable" data-cover-field="subtitle">{_escape(subtitle)}</p>'
            f'<div class="meeting-cover-badges">{badges}</div>'
            f'<div class="meeting-cover-byline">{byline}</div>'
            "</div>"
        )
        classes = "slide cover meeting-cover active"
    else:
        identities = _cover_identities(
            metadata, ("speaker", "department", "edition", "date_location")
        )
        content = (
            f'<img class="brand-motion" width="192" height="108" '
            f'src="{asset_url("kingdee-dynamic-white")}" alt="Kingdee">'
            '<div class="cover-content">'
            f'<h1 class="cover-title editable" data-cover-field="title">{_escape(title)}</h1>'
            f'<p class="cover-subtitle editable" data-cover-field="subtitle">{_escape(subtitle)}</p>'
            "</div>"
            f'<div class="cover-identities">{identities}</div>'
        )
        classes = "slide cover standard-cover active"
    return (
        f'<section id="{_escape(slide.id)}" class="{classes}" data-role="cover" '
        f'data-layout="cover" data-notes="{_escape(slide.notes)}" aria-hidden="false"'
        f'{_style_background(asset_url, background)}>'
        '<div class="slide-shell">'
        f'{content}'
        f'<span class="cover-confidentiality" data-cover-field="confidentiality">{confidentiality}</span>'
        "</div></section>"
    )


def render_agenda(
    slide: Slide,
    deck: KingdeeDeck,
    asset_url: Callable[[str], str],
    index: int,
    total: int,
) -> str:
    items = [item.strip() for item in slide.subtitle.split("\n") if item.strip()]
    rows = "".join(
        f'<div class="agenda-item"><span class="agenda-index">{position:02d}</span><span class="editable">{_escape(item)}</span></div>'
        for position, item in enumerate(items, start=1)
    )
    return (
        f'<section id="{_escape(slide.id)}" class="slide agenda" data-role="agenda" data-layout="agenda" '
        f'data-notes="{_escape(slide.notes)}" aria-hidden="true">'
        '<div class="slide-shell">'
        f'<img class="brand-logo" src="{asset_url("kingdee-blue")}" alt="Kingdee">'
        f'<header class="page-header"><div><div class="page-kicker">AGENDA</div><h2 class="page-title editable">{_escape(slide.title)}</h2><div class="title-rule"></div></div></header>'
        f'<div class="agenda-list">{rows}</div>{_footer(slide, index, total)}'
        "</div></section>"
    )


def render_section(
    slide: Slide,
    deck: KingdeeDeck,
    asset_url: Callable[[str], str],
    index: int,
    total: int,
) -> str:
    return (
        f'<section id="{_escape(slide.id)}" class="slide section" data-role="section" data-layout="section" '
        f'data-notes="{_escape(slide.notes)}" aria-hidden="true"'
        f'{_style_background(asset_url, "kingdee-chapter")}>'
        '<div class="slide-shell">'
        f'<img class="brand-logo" src="{asset_url("kingdee-white")}" alt="Kingdee">'
        '<div class="section-content">'
        f'<span class="section-number">SECTION {index:02d}</span>'
        f'<h2 class="section-title editable">{_escape(slide.title)}</h2>'
        f'<p class="section-subtitle editable">{_escape(slide.subtitle)}</p>'
        "</div></div></section>"
    )


def render_content(
    slide: Slide,
    deck: KingdeeDeck,
    asset_url: Callable[[str], str],
    index: int,
    total: int,
) -> str:
    component_count = len(slide.components)
    layout = slide.layout or ("wide" if component_count <= 1 else "two-column" if component_count == 2 else "grid")
    body = "".join(render_component(component, asset_url) for component in slide.components)
    kicker = (
        f'<div class="page-kicker editable">{_escape(slide.subtitle)}</div>'
        if slide.subtitle
        else ""
    )
    section_classes = "slide content content-with-kicker" if kicker else "slide content"
    return (
        f'<section id="{_escape(slide.id)}" class="{section_classes}" data-role="content" data-layout="{_escape(layout)}" '
        f'data-notes="{_escape(slide.notes)}" aria-hidden="true">'
        '<div class="slide-shell">'
        f'<img class="brand-logo" style="top:42px;right:58px;width:108px" src="{asset_url("kingdee-blue")}" alt="Kingdee">'
        '<header class="page-header"><div>'
        f'{kicker}'
        f'<h2 class="page-title editable">{_escape(slide.title)}</h2>'
        '<div class="title-rule"></div></div></header>'
        f'<div class="content-area" data-layout="{_escape(layout)}">{body}</div>'
        f'{_footer(slide, index, total)}</div></section>'
    )


def render_closing(
    slide: Slide,
    deck: KingdeeDeck,
    asset_url: Callable[[str], str],
    index: int,
    total: int,
) -> str:
    meeting = deck.scenario == "meeting-report"
    background = "meeting-closing" if meeting else "kingdee-endpage"
    logo = "meeting-wordmark" if meeting else "kingdee-white"
    return (
        f'<section id="{_escape(slide.id)}" class="slide closing" data-role="closing" data-layout="closing" '
        f'data-notes="{_escape(slide.notes)}" aria-hidden="true"'
        f'{_style_background(asset_url, background)}>'
        '<div class="slide-shell">'
        f'<img class="brand-logo" src="{asset_url(logo)}" alt="Kingdee">'
        '<div class="closing-content">'
        f'<h2 class="closing-title editable">{_escape(slide.title)}</h2>'
        f'<p class="closing-subtitle editable">{_escape(slide.subtitle)}</p>'
        "</div></div></section>"
    )


RENDERERS = {
    "cover": render_cover,
    "agenda": render_agenda,
    "section": render_section,
    "content": render_content,
    "closing": render_closing,
}
