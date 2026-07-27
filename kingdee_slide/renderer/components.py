from __future__ import annotations

import html
from typing import Any, Callable

from kingdee_slide.errors import RenderError
from kingdee_slide.ir import Component


AssetUrl = Callable[[str], str]
IconUrls = Callable[[str, str], tuple[str, str]]


def _text(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _items(component: Component) -> list[dict[str, Any]]:
    value = component.data.get("items", [])
    if not isinstance(value, list):
        raise RenderError(f"{component.kind}.items must be a list")
    return [dict(item) if isinstance(item, dict) else {"text": item} for item in value]


def _render_statement(
    component: Component,
    _: AssetUrl,
    __: IconUrls,
    ___: str,
) -> str:
    return (
        '<p class="statement-text editable" data-type-role="body">'
        f'{_text(component.data.get("text", ""))}</p>'
    )


def _render_bullet_list(
    component: Component,
    _: AssetUrl,
    __: IconUrls,
    ___: str,
) -> str:
    items = "".join(
        '<li class="editable" data-type-role="body">'
        f'{_text(item.get("text", item.get("title", "")))}</li>'
        for item in _items(component)
    )
    return f'<ul class="bullet-list-items" data-density-box>{items}</ul>'


def _render_cards(
    component: Component,
    _: AssetUrl,
    __: IconUrls,
    ___: str,
) -> str:
    values = _items(component)
    cards = "".join(
        '<article class="info-card" data-density-box>'
        f'<h3 class="editable" data-type-role="heading">{_text(item.get("title", ""))}</h3>'
        f'<p class="editable" data-type-role="body">{_text(item.get("text", item.get("description", "")))}</p>'
        "</article>"
        for item in values
    )
    count = len(values)
    layout = "2x2" if count == 4 else f"{count}-column"
    return (
        f'<div class="card-grid" data-card-count="{count}" '
        f'data-card-layout="{layout}">{cards}</div>'
    )


def _metric_value_char_weight(character: str) -> float:
    """Per-character width weight relative to a full-width CJK glyph, for
    picking a metric-value font size that avoids horizontal overflow.

    Calibrated against real rendered glyph widths (Microsoft YaHei) inside
    `.metric-value` (measured via headless Chromium at 58/50/40px): digits
    and `%` are much wider than a flat ASCII discount assumes, while ASCII
    punctuation like `,`/`.` is much narrower. A single blanket "ASCII vs.
    non-ASCII" weight (the previous 0.56 for all `ord < 128`) undercounted
    digit- and `%`-heavy values such as "不到1000元" or "670万元", which
    measurably overflowed their column (up to 41% wider than available
    space) despite scoring under the old size-58 threshold.
    """
    if character.isdigit():
        return 0.60
    if character == "%":
        return 0.996
    if character in ",.":
        return 0.275
    if ord(character) < 128 and character.isalpha():
        return 0.679
    if ord(character) < 128:
        return 0.56
    return 1.0


def _render_metrics(
    component: Component,
    _: AssetUrl,
    __: IconUrls,
    ___: str,
) -> str:
    values = _items(component)
    count = len(values)
    longest = max(
        (
            sum(
                _metric_value_char_weight(character)
                for character in str(item.get("value", ""))
            )
            for item in values
        ),
        default=0,
    )
    # Thresholds calibrated against the narrowest realistic metric column in
    # this deck (a metrics-count-2 block sharing a `grid`/`two-column` slide,
    # ~214px per value) with a ~10% safety margin, so a value at the
    # threshold still fits with room to spare rather than exactly touching
    # the edge.
    size = 58 if longest <= 3.32 else 50 if longest <= 3.85 else 40
    metrics = "".join(
        '<article class="metric" data-density-box>'
        f'<strong class="metric-value editable" data-type-role="heading">{_text(item.get("value", ""))}</strong>'
        f'<span class="metric-label editable" data-type-role="body">{_text(item.get("label", ""))}</span>'
        "</article>"
        for item in values
    )
    return (
        f'<div class="metric-grid metrics-count-{count} metric-size-{size}" '
        f'data-metric-count="{count}" data-metric-font-size="{size}">{metrics}</div>'
    )


def _render_bar_chart(
    component: Component,
    _: AssetUrl,
    __: IconUrls,
    ___: str,
) -> str:
    values = _items(component)
    maximum = max((float(item["value"]) for item in values), default=0.0)
    unit = str(component.data.get("unit", ""))
    rows: list[str] = []
    summaries: list[str] = []
    for item in values:
        value = float(item["value"])
        ratio = round(value / maximum * 100) if maximum else 0
        default_display = f"{value:g}{unit}"
        display = str(item.get("display", default_display))
        label = str(item["label"])
        summaries.append(f"{label}：{display}")
        rows.append(
            '<div class="bar-chart-item" role="listitem" '
            f'aria-label="{_text(label)}：{_text(display)}" data-density-box>'
            '<div class="bar-chart-label-row">'
            f'<span class="bar-chart-label editable" data-type-role="body">{_text(label)}</span>'
            f'<strong class="bar-chart-value editable" data-type-role="heading">{_text(display)}</strong>'
            '</div><div class="bar-chart-track" aria-hidden="true">'
            f'<span class="bar-chart-fill" style="--bar-ratio: {ratio}%"></span>'
            "</div></div>"
        )
    zero = (
        '<p class="bar-chart-zero" data-type-role="body">全部为 0</p>'
        if maximum == 0
        else ""
    )
    summary = "；".join(summaries)
    return (
        f'<div class="bar-chart-list bar-chart-count-{len(values)}" '
        f'role="img" aria-label="{_text(summary)}">'
        f'<div class="bar-chart-items" role="list">{"".join(rows)}</div>{zero}</div>'
    )


_DONUT_COLORS = (
    "#1771EB",
    "#00A6D9",
    "#F4B73B",
    "#36A269",
    "#6AA9FF",
    "#8A98AD",
)


def _render_donut_chart(
    component: Component,
    _: AssetUrl,
    __: IconUrls,
    ___: str,
) -> str:
    items = _items(component)
    unit = str(component.data.get("unit", ""))
    total_label = str(component.data.get("total_label", "合计"))
    values = [float(item["value"]) for item in items]
    total = sum(values)
    displays = [
        str(item.get("display", f"{value:g}{unit}"))
        for item, value in zip(items, values)
    ]
    summaries = [
        f"{str(item['label'])}：{display}"
        for item, display in zip(items, displays)
    ]
    summary = "；".join(summaries)

    if total:
        start = 0.0
        segments: list[str] = []
        for index, value in enumerate(values):
            end = 100.0 if index == len(values) - 1 else start + value / total * 100
            segments.append(
                f"{_DONUT_COLORS[index]} {start:.3f}% {end:.3f}%"
            )
            start = end
        plot_style = f"background: conic-gradient({', '.join(segments)})"
        zero = ""
    else:
        plot_style = "background: #E8EEF7"
        zero = (
            '<span class="donut-chart-zero editable" '
            'data-type-role="body">全部为 0</span>'
        )

    legend = "".join(
        '<div class="donut-chart-legend-item" role="listitem" '
        f'aria-label="{_text(summary_item)}" data-density-box>'
        f'<span class="donut-chart-swatch" style="--donut-color: {_DONUT_COLORS[index]}" '
        'aria-hidden="true"></span>'
        f'<span class="donut-chart-legend-label editable" data-type-role="body">'
        f'{_text(item["label"])}</span>'
        f'<strong class="donut-chart-legend-value editable" data-type-role="heading">'
        f"{_text(display)}</strong></div>"
        for index, (item, display, summary_item) in enumerate(
            zip(items, displays, summaries)
        )
    )
    total_display = f"{total:g}{unit}"
    return (
        f'<div class="donut-chart" role="group" aria-label="{_text(summary)}" '
        'data-density-box>'
        f'<div class="donut-chart-plot" role="img" aria-label="{_text(summary)}" '
        f'style="{plot_style}">'
        '<div class="donut-chart-hole">'
        f'<strong class="donut-chart-total editable" data-type-role="heading">'
        f"{_text(total_display)}</strong>"
        f'<span class="donut-chart-total-label editable" data-type-role="body">'
        f"{_text(total_label)}</span>{zero}</div></div>"
        f'<div class="donut-chart-legend" role="list">{legend}</div></div>'
    )


def _render_comparison(
    component: Component,
    _: AssetUrl,
    __: IconUrls,
    ___: str,
) -> str:
    items = _items(component)
    if not items:
        items = [
            dict(component.data.get("left", {})),
            dict(component.data.get("right", {})),
        ]
    columns = "".join(
        '<article class="comparison-column" data-density-box>'
        f'<h3 class="editable" data-type-role="heading">{_text(item.get("title", ""))}</h3>'
        f'<p class="editable" data-type-role="body">{_text(item.get("text", item.get("description", "")))}</p>'
        "</article>"
        for item in items
        if item
    )
    return f'<div class="comparison-grid">{columns}</div>'


def _render_sequence(
    component: Component,
    _: AssetUrl,
    __: IconUrls,
    ___: str,
) -> str:
    key = "steps" if component.kind == "process" else "items"
    values = component.data.get(key, [])
    steps = "".join(
        '<article class="sequence-step" data-density-box>'
        f'<span class="sequence-index" data-type-role="label">{index:02d}</span>'
        f'<div><h3 class="editable" data-type-role="heading">{_text(item.get("title", ""))}</h3>'
        f'<p class="editable" data-type-role="body">{_text(item.get("text", item.get("description", "")))}</p></div>'
        "</article>"
        for index, raw in enumerate(values, start=1)
        for item in [dict(raw) if isinstance(raw, dict) else {"title": raw}]
    )
    return f'<div class="sequence sequence-count-{len(values)}">{steps}</div>'


def _render_matrix(
    component: Component,
    _: AssetUrl,
    __: IconUrls,
    ___: str,
) -> str:
    cells = "".join(
        '<article class="matrix-cell" data-density-box>'
        f'<h3 class="editable" data-type-role="heading">{_text(item.get("title", ""))}</h3>'
        f'<p class="editable" data-type-role="body">{_text(item.get("text", item.get("description", "")))}</p>'
        "</article>"
        for item in _items(component)
    )
    return f'<div class="matrix-grid">{cells}</div>'


def _render_quote(
    component: Component,
    _: AssetUrl,
    __: IconUrls,
    ___: str,
) -> str:
    return (
        '<figure class="quote-body" data-density-box>'
        f'<blockquote class="editable" data-type-role="body">{_text(component.data.get("text", ""))}</blockquote>'
        f'<figcaption class="editable" data-type-role="caption">{_text(component.data.get("attribution", ""))}</figcaption>'
        "</figure>"
    )


def _render_image(
    component: Component,
    asset_url: AssetUrl,
    _: IconUrls,
    __: str,
) -> str:
    src = component.data.get("src")
    if not src:
        src = asset_url(str(component.data.get("asset", "")))
    caption = str(component.data.get("caption", ""))
    caption_html = (
        f'<figcaption class="editable" data-type-role="caption">{_text(caption)}</figcaption>'
        if caption
        else ""
    )
    return (
        '<figure class="image-block" data-density-box>'
        f'<img src="{_text(src)}" alt="{_text(component.data.get("alt", ""))}">'
        f"{caption_html}</figure>"
    )


def _render_video(
    component: Component,
    _: AssetUrl,
    __: IconUrls,
    ___: str,
) -> str:
    caption = str(component.data.get("caption", ""))
    caption_html = (
        f'<figcaption class="editable" data-type-role="caption">{_text(caption)}</figcaption>'
        if caption
        else ""
    )
    poster = str(component.data.get("poster", ""))
    poster_attribute = f' poster="{_text(poster)}"' if poster else ""
    captions = str(component.data.get("captions", ""))
    track = (
        f'<track kind="captions" src="{_text(captions)}" srclang="zh-CN" '
        'label="中文字幕" default>'
        if captions
        else ""
    )
    return (
        '<figure class="video-block" data-density-box>'
        f'<video src="{_text(component.data["src"])}"{poster_attribute} '
        f'aria-label="{_text(component.data.get("alt", ""))}" '
        'controls playsinline preload="metadata">'
        f'{track}<span>您的浏览器无法播放此视频。</span></video>'
        f"{caption_html}</figure>"
    )


def _render_table(
    component: Component,
    _: AssetUrl,
    __: IconUrls,
    ___: str,
) -> str:
    columns = list(component.data.get("columns", []))
    rows = list(component.data.get("rows", []))
    head = "".join(
        f'<th class="editable" data-type-role="body">{_text(column)}</th>'
        for column in columns
    )
    body = "".join(
        "<tr>"
        + "".join(
            f'<td class="editable" data-type-role="body">{_text(cell)}</td>'
            for cell in row
        )
        + "</tr>"
        for row in rows
    )
    return (
        '<table class="simple-table" data-density-box>'
        f"<thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"
    )


def _picture(icon_id: str, title: str, variant: str, icon_urls: IconUrls) -> str:
    svg, png = icon_urls(icon_id, variant)
    return (
        f'<picture class="icon-picture" data-icon-id="{_text(icon_id)}" '
        f'data-icon-variant="{variant}">'
        f'<source type="image/svg+xml" srcset="{_text(svg)}">'
        f'<img src="{_text(png)}" alt="{_text(title)}">'
        "</picture>"
    )


def _render_icon_grid(
    component: Component,
    _: AssetUrl,
    icon_urls: IconUrls,
    surface: str,
) -> str:
    variant = "dark" if surface == "dark" else "light"
    values = _items(component)
    columns = 3 if len(values) == 6 else min(6, len(values))
    items = "".join(
        '<article class="icon-grid-item" data-density-box>'
        f'{_picture(str(item["icon"]), str(item["title"]), variant, icon_urls)}'
        f'<span class="editable" data-type-role="label">{_text(item["title"])}</span>'
        "</article>"
        for item in values
    )
    return (
        f'<div class="icon-grid-list" style="--icon-columns: {columns}">'
        f"{items}</div>"
    )


def _render_icon_feature_list(
    component: Component,
    _: AssetUrl,
    icon_urls: IconUrls,
    surface: str,
) -> str:
    variant = "dark" if surface == "dark" else "light"
    values = _items(component)
    items = "".join(
        '<article class="icon-feature-item" data-density-box>'
        f'{_picture(str(item["icon"]), str(item["title"]), variant, icon_urls)}'
        '<div class="icon-feature-copy">'
        f'<h3 class="editable" data-type-role="heading">{_text(item["title"])}</h3>'
        f'<p class="editable" data-type-role="body">{_text(item["text"])}</p>'
        "</div></article>"
        for item in values
    )
    return (
        f'<div class="icon-feature-list icon-feature-count-{len(values)}" '
        f'data-feature-count="{len(values)}">{items}</div>'
    )


RENDERERS = {
    "statement": _render_statement,
    "bullet-list": _render_bullet_list,
    "info-cards": _render_cards,
    "metrics": _render_metrics,
    "bar-chart": _render_bar_chart,
    "donut-chart": _render_donut_chart,
    "comparison": _render_comparison,
    "process": _render_sequence,
    "timeline": _render_sequence,
    "matrix": _render_matrix,
    "quote": _render_quote,
    "image": _render_image,
    "video": _render_video,
    "simple-table": _render_table,
    "icon-grid": _render_icon_grid,
    "icon-feature-list": _render_icon_feature_list,
}


def render_component(
    component: Component,
    asset_url: AssetUrl,
    icon_urls: IconUrls,
    surface: str,
) -> str:
    try:
        body = RENDERERS[component.kind](component, asset_url, icon_urls, surface)
    except KeyError as exc:
        raise RenderError(f"unknown component renderer: {component.kind}") from exc
    density = " data-density-box" if component.kind == "statement" else ""
    return (
        f'<div class="component {component.kind}" '
        f'data-component-role="{component.kind}"{density}>{body}</div>'
    )
