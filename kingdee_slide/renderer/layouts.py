from __future__ import annotations

import html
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


def render_cover(
    slide: Slide,
    deck: KingdeeDeck,
    asset_url: Callable[[str], str],
    index: int,
    total: int,
) -> str:
    meeting = deck.scenario == "meeting-report"
    background = "meeting-cover" if meeting else "homepage"
    logo = "meeting-wordmark" if meeting else "kingdee-white"
    metadata = deck.metadata
    identities = "".join(
        f'<span class="cover-identity" data-cover-field="{field}">{_escape(metadata.get(field))}</span>'
        for field in ("speaker", "department", "meeting_group", "edition", "date_location")
        if metadata.get(field)
    )
    motion = ""
    if not meeting:
        motion = f'<img class="brand-motion" src="{asset_url("kingdee-dynamic-white")}" alt="">'
    classes = "slide cover meeting-cover" if meeting else "slide cover"
    return (
        f'<section id="{_escape(slide.id)}" class="{classes} active" data-role="cover" '
        f'data-layout="cover" data-notes="{_escape(slide.notes)}" aria-hidden="false"'
        f'{_style_background(asset_url, background)}>'
        '<div class="slide-shell">'
        f'{motion}<img class="brand-logo" src="{asset_url(logo)}" alt="Kingdee">'
        '<div class="cover-content">'
        f'<h1 class="cover-title editable" data-cover-field="title">{_escape(slide.title or metadata.get("title"))}</h1>'
        f'<p class="cover-subtitle editable" data-cover-field="subtitle">{_escape(slide.subtitle or metadata.get("subtitle"))}</p>'
        f'<div class="cover-identities">{identities}</div>'
        "</div>"
        f'<span class="cover-confidentiality" data-cover-field="confidentiality">{_escape(metadata.get("confidentiality"))}</span>'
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
