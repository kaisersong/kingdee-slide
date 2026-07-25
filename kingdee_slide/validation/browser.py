from __future__ import annotations

import io
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence

from PIL import Image, ImageStat
from bs4 import BeautifulSoup

from kingdee_slide.brand.contract import BrandContract, resolve_brand
from kingdee_slide.errors import ContractError
from kingdee_slide.io import write_json_atomic
from kingdee_slide.media import media_evidence
from kingdee_slide.provenance import artifact_evidence

from .density import load_density_policy
from .cover_text import validate_cover_text
from .issues import Issue, ValidationReport


INSTALL_COMMAND = "python3 -m playwright install chromium"
DEFAULT_VIEWPORTS = ((1280, 720), (1440, 900), (1920, 1080), (390, 844))
GEOMETRY_AUDIT_STATES = ("normal", "editing", "presenting")
_STRETCHED_SURFACE_DENSITY_POLICY = {
    "version": "stretched-surface-density-v1",
    "surface_occupancy_min": 0.85,
    "semantic_occupancy_max": 0.04,
    "surface_to_semantic_ratio_min": 16.0,
    "component_roles": frozenset(
        {
            "info-cards",
            "metrics",
            "process",
            "quote",
        }
    ),
}


@dataclass
class BrowserSlideResult:
    slide_id: str
    role: str
    title_line_count: int
    title_font_size: float
    body_font_sizes: tuple[float, ...]
    label_font_sizes: tuple[float, ...]
    subtitle_font_sizes: tuple[float, ...]
    footer_font_sizes: tuple[float, ...]
    computed_font_family: str
    cover_fields: tuple[tuple[str, str], ...]
    component_roles: tuple[str, ...]
    overflow: bool
    overlap: bool
    safe_area_violation: bool
    framed_in_viewport: bool
    title_balanced: bool
    occupancy: float
    empty_grid_slots: int
    semantic_occupancy: float = 0.0
    surface_to_semantic_ratio: float = 0.0
    text_paint_overflow: tuple[str, ...] = ()
    text_paint_overlaps: tuple[str, ...] = ()
    metric_value_line_counts: tuple[int, ...] = ()
    measurement_limit_exceeded: bool = False
    nonblank_pixels: bool = False
    type_role_sizes: tuple[tuple[str, tuple[float, ...]], ...] = ()
    dark_surface_violations: tuple[str, ...] = ()
    media_failures: tuple[str, ...] = ()
    collisions: tuple[dict[str, Any], ...] = ()
    cjk_heading_widows: tuple[dict[str, Any], ...] = ()
    oversized_assets: tuple[dict[str, Any], ...] = ()
    state_measurements: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "slide_id": self.slide_id,
            "role": self.role,
            "title_line_count": self.title_line_count,
            "title_font_size": self.title_font_size,
            "body_font_sizes": list(self.body_font_sizes),
            "label_font_sizes": list(self.label_font_sizes),
            "subtitle_font_sizes": list(self.subtitle_font_sizes),
            "footer_font_sizes": list(self.footer_font_sizes),
            "computed_font_family": self.computed_font_family,
            "cover_fields": dict(self.cover_fields),
            "component_roles": list(self.component_roles),
            "overflow": self.overflow,
            "overlap": self.overlap,
            "safe_area_violation": self.safe_area_violation,
            "framed_in_viewport": self.framed_in_viewport,
            "title_balanced": self.title_balanced,
            "occupancy": self.occupancy,
            "surface_occupancy": self.occupancy,
            "semantic_occupancy": self.semantic_occupancy,
            "surface_to_semantic_ratio": self.surface_to_semantic_ratio,
            "empty_grid_slots": self.empty_grid_slots,
            "collisions": [dict(collision) for collision in self.collisions],
            "state_measurements": [
                {
                    **dict(measurement),
                    "collisions": [
                        dict(collision)
                        for collision in measurement.get("collisions", ())
                    ],
                }
                for measurement in self.state_measurements
            ],
            "cjk_heading_widows": [
                dict(widow) for widow in self.cjk_heading_widows
            ],
            "oversized_assets": [
                dict(asset) for asset in self.oversized_assets
            ],
            "text_paint_overflow": list(self.text_paint_overflow),
            "text_paint_overlaps": list(self.text_paint_overlaps),
            "metric_value_line_counts": list(self.metric_value_line_counts),
            "measurement_limit_exceeded": self.measurement_limit_exceeded,
            "nonblank_pixels": self.nonblank_pixels,
            "type_role_sizes": {
                role: list(sizes) for role, sizes in self.type_role_sizes
            },
            "dark_surface_violations": list(self.dark_surface_violations),
            "media_failures": list(self.media_failures),
        }


@dataclass(frozen=True)
class BrowserRuntimeResult:
    first_slide_visible: bool = False
    arrow_navigation: bool = False
    previous_navigation: bool = False
    home_end_navigation: bool = False
    present_api_enter_exit: bool = False
    f5_mapping: bool = False
    escape_exit: bool = False
    edit_toggle: bool = False
    javascript_disabled_visible: bool = False
    animation_enabled_visible: bool = False
    save_button: bool = False
    save_shortcut: bool = False
    saved_file_reopens: bool = False
    saved_file_clean: bool = False
    wheel_navigation: bool = False
    touch_navigation: bool = False
    controls_discoverable: bool = False
    cover_motion_contained: bool = False
    editing_input_guard: bool = False

    def to_dict(self) -> dict[str, bool]:
        return {
            "first_slide_visible": self.first_slide_visible,
            "arrow_navigation": self.arrow_navigation,
            "previous_navigation": self.previous_navigation,
            "home_end_navigation": self.home_end_navigation,
            "present_api_enter_exit": self.present_api_enter_exit,
            "f5_mapping": self.f5_mapping,
            "escape_exit": self.escape_exit,
            "edit_toggle": self.edit_toggle,
            "javascript_disabled_visible": self.javascript_disabled_visible,
            "animation_enabled_visible": self.animation_enabled_visible,
            "save_button": self.save_button,
            "save_shortcut": self.save_shortcut,
            "saved_file_reopens": self.saved_file_reopens,
            "saved_file_clean": self.saved_file_clean,
            "wheel_navigation": self.wheel_navigation,
            "touch_navigation": self.touch_navigation,
            "controls_discoverable": self.controls_discoverable,
            "cover_motion_contained": self.cover_motion_contained,
            "editing_input_guard": self.editing_input_guard,
        }


@dataclass(frozen=True)
class BrowserViewportResult:
    width: int
    height: int
    slides: tuple[BrowserSlideResult, ...]
    runtime: BrowserRuntimeResult = field(default_factory=BrowserRuntimeResult)

    def to_dict(self) -> dict[str, Any]:
        return {
            "width": self.width,
            "height": self.height,
            "runtime": self.runtime.to_dict(),
            "slides": [slide.to_dict() for slide in self.slides],
        }


@dataclass(frozen=True)
class BrowserQAReport:
    report: ValidationReport
    viewports: tuple[BrowserViewportResult, ...] = ()
    runtime: BrowserRuntimeResult = field(default_factory=BrowserRuntimeResult)
    screenshots: tuple[str, ...] = ()
    origin: str = ""
    occupancy_threshold: float = 0.0
    report_path: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.report.ok

    @property
    def slides(self) -> tuple[BrowserSlideResult, ...]:
        return self.viewports[0].slides if self.viewports else ()

    @property
    def validation_report(self) -> ValidationReport:
        return self.report

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "issues": self.report.to_dict()["issues"],
            "origin": self.origin,
            "occupancy_threshold": self.occupancy_threshold,
            "runtime": self.runtime.to_dict(),
            "viewports": [viewport.to_dict() for viewport in self.viewports],
            "screenshots": list(self.screenshots),
            "evidence": dict(self.evidence),
        }


MEASURE_SLIDE_JS = r"""
(payload) => {
  const index = typeof payload === 'number' ? payload : payload.index;
  const state = typeof payload === 'number' ? 'normal' : payload.state;
  const slides = [...document.querySelectorAll('section.slide')];
  if (window.kingdee?.slides?.show) window.kingdee.slides.show(index);
  else slides.forEach((slide, position) => slide.classList.toggle('active', position === index));
  const slide = slides[index];
  const slideRect = slide.getBoundingClientRect();
  const canvasScale = slideRect.width / Math.max(1, slide.offsetWidth);
  const slideStyle = getComputedStyle(slide);
  const isEffectivelyVisible = (node) => {
    let opacity = 1;
    for (let current = node; current; current = current.parentElement) {
      const style = getComputedStyle(current);
      if (style.display === 'none' || style.visibility === 'hidden') return false;
      const layerOpacity = parseFloat(style.opacity || '1');
      opacity *= Number.isFinite(layerOpacity) ? layerOpacity : 1;
      if (opacity <= .01) return false;
    }
    return true;
  };
  const stableSelector = (node) => {
    if (node.id) return `#${CSS.escape(node.id)}`;
    if (node.matches('[data-component-role]')) {
      return `[data-component-role="${CSS.escape(node.dataset.componentRole || '')}"]`;
    }
    const preferredClass = [
      'brand-logo', 'brand-motion', 'page-title', 'content-area', 'page-footer',
      'cover-content', 'cover-identities', 'meeting-cover-content',
      'cover-confidentiality', 'section-content', 'closing-content',
      'nav-dots', 'edit-actions', 'progress-bar'
    ].find((className) => node.classList.contains(className));
    if (preferredClass === 'page-footer') return '.page-footer';
    if (preferredClass) return `.${preferredClass}`;
    if (node.parentElement?.classList.contains('page-footer')) {
      const siblings = [...node.parentElement.children].filter(
        (candidate) => candidate.tagName === node.tagName
      );
      return `.page-footer > ${node.tagName.toLowerCase()}:nth-of-type(${siblings.indexOf(node) + 1})`;
    }
    const className = [...node.classList][0];
    return className
      ? `${node.tagName.toLowerCase()}.${CSS.escape(className)}`
      : node.tagName.toLowerCase();
  };
  const content = slide.querySelector('.content-area');
  const components = [...slide.querySelectorAll('[data-component-role]')];
  const componentRoles = components.map((node) => node.dataset.componentRole || '');
  const computedFontFamily = slideStyle.fontFamily || '';
  const coverFields = Object.fromEntries(
    [...slide.querySelectorAll('[data-cover-field]')].map((node) => [
      node.dataset.coverField || '',
      node.innerText.trim()
    ])
  );
  const title = slide.querySelector('.cover-title, .page-title, .section-title, .closing-title, .legal-title');
  let titleLines = 0;
  let titleFont = 0;
  let titleBalanced = true;
  if (title) {
    const style = getComputedStyle(title);
    titleFont = parseFloat(style.fontSize) || 0;
    const lineHeight = parseFloat(style.lineHeight) || titleFont * 1.2;
    titleLines = Math.max(1, Math.round(title.getBoundingClientRect().height / (lineHeight * canvasScale)));
    const node = title.firstChild;
    if (node && node.nodeType === Node.TEXT_NODE && titleLines > 1) {
      const lines = new Map();
      for (let position = 0; position < node.length; position += 1) {
        const range = document.createRange();
        range.setStart(node, position); range.setEnd(node, position + 1);
        const rect = range.getBoundingClientRect();
        const key = Math.round(rect.top);
        const bounds = lines.get(key) || {left: rect.left, right: rect.right};
        bounds.left = Math.min(bounds.left, rect.left); bounds.right = Math.max(bounds.right, rect.right);
        lines.set(key, bounds);
      }
      const widths = [...lines.values()].map((bounds) => bounds.right - bounds.left);
      titleBalanced = widths.length < 2 || widths.at(-1) / Math.max(...widths) >= 0.35;
    }
  }
  const cjkHeadingWidows = [];
  const cjkPattern = /^[\u3400-\u9fff\uf900-\ufaff]$/u;
  const headingNodes = [...slide.querySelectorAll(
    '.cover-title, .page-title, .section-title, .closing-title, .legal-title, [data-type-role="heading"]'
  )];
  for (const heading of headingNodes) {
    const style = getComputedStyle(heading);
    if (
      style.display === 'none' ||
      style.visibility === 'hidden' ||
      parseFloat(style.opacity || '1') <= .01
    ) continue;
    const lines = new Map();
    const walker = document.createTreeWalker(heading, NodeFilter.SHOW_TEXT);
    let textNode = walker.nextNode();
    while (textNode) {
      for (let offset = 0; offset < textNode.length;) {
        const character = String.fromCodePoint(textNode.data.codePointAt(offset));
        const nextOffset = offset + character.length;
        const range = document.createRange();
        range.setStart(textNode, offset);
        range.setEnd(textNode, nextOffset);
        const rect = range.getBoundingClientRect();
        if (rect.width > .1 && rect.height > .1) {
          const key = Math.round(rect.top / Math.max(1, canvasScale));
          lines.set(key, `${lines.get(key) || ''}${character}`);
        }
        offset = nextOffset;
      }
      textNode = walker.nextNode();
    }
    const renderedLines = [...lines.entries()]
      .sort((left, right) => left[0] - right[0])
      .map((entry) => entry[1].trim())
      .filter(Boolean);
    const lastLine = renderedLines.at(-1) || '';
    if (renderedLines.length > 1 && cjkPattern.test(lastLine)) {
      cjkHeadingWidows.push({
        selector: stableSelector(heading),
        text: heading.textContent.trim().replace(/\s+/g, ' '),
        lastLine,
        lineCount: renderedLines.length
      });
    }
  }
  const bodySelector = [
    '[data-component-role] li',
    '[data-component-role] p',
    '[data-component-role] h3',
    '[data-component-role] blockquote',
    '[data-component-role] td',
    '[data-component-role] th',
    '[data-component-role] .metric-label',
    '[data-component-role] .metric-value',
    '[data-component-role] .sequence-index'
  ].join(',');
  const bodyNodes = [...slide.querySelectorAll(bodySelector)].filter(
    (node) => node.textContent.trim() && getComputedStyle(node).display !== 'none'
  );
  const bodyFontSizes = bodyNodes.map((node) => parseFloat(getComputedStyle(node).fontSize) || 0);
  const typeRoleSizes = {};
  for (const node of slide.querySelectorAll('[data-type-role]')) {
    const style = getComputedStyle(node);
    if (!node.textContent.trim() || style.display === 'none' || style.visibility === 'hidden') continue;
    const role = node.dataset.typeRole || '';
    if (!typeRoleSizes[role]) typeRoleSizes[role] = [];
    typeRoleSizes[role].push(parseFloat(style.fontSize) || 0);
  }
  const sizesFor = (selector) => [...slide.querySelectorAll(selector)]
    .filter((node) => node.textContent.trim() && getComputedStyle(node).display !== 'none')
    .map((node) => parseFloat(getComputedStyle(node).fontSize) || 0);
  const labelFontSizes = typeRoleSizes.label || sizesFor('.page-kicker, .agenda-index');
  const subtitleFontSizes = typeRoleSizes.subtitle || sizesFor('.cover-subtitle, .section-subtitle, .closing-subtitle');
  const footerFontSizes = typeRoleSizes.footer || sizesFor('.page-footer span, .cover-confidentiality');
  const darkSurfaceViolations = [];
  const nearWhite = (color) => {
    const values = String(color).match(/[\d.]+/g);
    return Boolean(values && values.length >= 3 && values.slice(0, 3).every((value) => Number(value) >= 238));
  };
  const darkSurfaces = [
    ...(slide.matches('[data-surface="dark"]') ? [slide] : []),
    ...slide.querySelectorAll('[data-surface="dark"]')
  ];
  for (const surface of darkSurfaces) {
    for (const node of surface.querySelectorAll('[data-type-role]')) {
      const style = getComputedStyle(node);
      if (!node.textContent.trim() || style.display === 'none' || style.visibility === 'hidden') continue;
      if (!nearWhite(style.color)) {
        darkSurfaceViolations.push(`text:${node.dataset.typeRole || 'unknown'}:${style.color}`);
      }
    }
    for (const picture of surface.querySelectorAll('picture[data-icon-variant]')) {
      if (picture.dataset.iconVariant !== 'dark') {
        darkSurfaceViolations.push(`icon:${picture.dataset.iconId || 'unknown'}:${picture.dataset.iconVariant || 'missing'}`);
      }
    }
  }
  const inspected = [content, ...components].filter(Boolean);
  let overflow = inspected.some((node) =>
    node.scrollWidth > node.clientWidth + 1 || node.scrollHeight > node.clientHeight + 1
  );
  let safeAreaViolation = false;
  for (const node of components) {
    const rect = node.getBoundingClientRect();
    if (
      rect.left < slideRect.left - 1 || rect.top < slideRect.top - 1 ||
      rect.right > slideRect.right + 1 || rect.bottom > slideRect.bottom + 1
    ) safeAreaViolation = true;
    for (const child of node.querySelectorAll('li, p, h3, strong, span, blockquote, td, th, img')) {
      const childRect = child.getBoundingClientRect();
      const childStyle = getComputedStyle(child);
      if (
        (childRect.width === 0 && childRect.height === 0) ||
        childStyle.display === 'none' || childStyle.visibility === 'hidden'
      ) continue;
      if (
        childRect.left < rect.left - 1 || childRect.top < rect.top - 1 ||
        childRect.right > rect.right + 1 || childRect.bottom > rect.bottom + 1
      ) overflow = true;
    }
  }
  const semanticCandidates = slide.dataset.role === 'content'
    ? [...slide.querySelectorAll('[data-type-role]')].filter((node) => {
        const style = getComputedStyle(node);
        return node.textContent.trim() &&
          style.display !== 'none' &&
          style.visibility !== 'hidden' &&
          parseFloat(style.opacity || '1') > .01 &&
          !node.querySelector('[data-type-role]');
      })
    : [];
  const measurementLimitExceeded = semanticCandidates.length > 500;
  const semanticNodes = semanticCandidates.slice(0, 500);
  const paintTolerance = 1.5 * canvasScale;
  const overlapTolerance = 2 * canvasScale;
  const textPaintOverflow = new Set();
  const textPaintOverlaps = new Set();
  const metricValueLineCounts = [];
  const textRecords = [];
  const describeText = (node) => {
    const role = node.dataset.typeRole || 'unknown';
    return `${role}:${node.textContent.trim().replace(/\s+/g, ' ').slice(0, 36)}`;
  };
  const boundaryFor = (node) => (
    node.closest('td, th') ||
    node.closest('.metric, .info-card, .comparison-column, .matrix-cell, .sequence-step') ||
    node.closest('[data-component-role]') ||
    node.closest('.content-area')
  );
  const paddingBox = (node) => {
    const rect = node.getBoundingClientRect();
    const style = getComputedStyle(node);
    return {
      left: rect.left + (parseFloat(style.borderLeftWidth) || 0) * canvasScale,
      right: rect.right - (parseFloat(style.borderRightWidth) || 0) * canvasScale,
      top: rect.top + (parseFloat(style.borderTopWidth) || 0) * canvasScale,
      bottom: rect.bottom - (parseFloat(style.borderBottomWidth) || 0) * canvasScale
    };
  };
  const lineBands = (rectangles) => {
    const bands = [];
    for (const rect of [...rectangles].sort((left, right) => left.top - right.top || left.left - right.left)) {
      const band = bands.find((candidate) =>
        Math.abs(candidate.top - rect.top) <= paintTolerance
      );
      if (band) {
        band.top = Math.min(band.top, rect.top);
        band.bottom = Math.max(band.bottom, rect.bottom);
      } else {
        bands.push({top: rect.top, bottom: rect.bottom});
      }
    }
    return bands;
  };
  for (const node of semanticNodes) {
    const nodeStyle = getComputedStyle(node);
    const clipsX = ['hidden', 'clip'].includes(nodeStyle.overflowX);
    const clipsY = ['hidden', 'clip'].includes(nodeStyle.overflowY);
    if (
      node.clientWidth > 0 &&
      (
        (clipsX && node.scrollWidth > node.clientWidth + 1.5) ||
        (clipsY && node.scrollHeight > node.clientHeight + 1.5)
      )
    ) {
      textPaintOverflow.add(describeText(node));
    }
    const range = document.createRange();
    range.selectNodeContents(node);
    const rectangles = [...range.getClientRects()].filter(
      (rect) => rect.width > .1 && rect.height > .1
    );
    if (!rectangles.length) continue;
    const boundary = boundaryFor(node);
    if (boundary) {
      const box = paddingBox(boundary);
      if (rectangles.some((rect) =>
        rect.left < box.left - paintTolerance ||
        rect.right > box.right + paintTolerance ||
        rect.top < box.top - paintTolerance ||
        rect.bottom > box.bottom + paintTolerance
      )) {
        textPaintOverflow.add(describeText(node));
      }
    }
    if (node.classList.contains('metric-value')) {
      metricValueLineCounts.push(lineBands(rectangles).length);
    }
    textRecords.push({node, boundary, rectangles});
  }
  for (let leftIndex = 0; leftIndex < textRecords.length; leftIndex += 1) {
    const left = textRecords[leftIndex];
    if (!left.boundary) continue;
    for (const right of textRecords.slice(leftIndex + 1)) {
      if (left.boundary !== right.boundary) continue;
      if (left.node.contains(right.node) || right.node.contains(left.node)) continue;
      const leftInline = left.node.closest('p, li');
      const rightInline = right.node.closest('p, li');
      if (leftInline && leftInline === rightInline) continue;
      const intersects = left.rectangles.some((first) => right.rectangles.some((second) => {
        const width = Math.min(first.right, second.right) - Math.max(first.left, second.left);
        const height = Math.min(first.bottom, second.bottom) - Math.max(first.top, second.top);
        return width > overlapTolerance &&
          height > overlapTolerance &&
          width * height > overlapTolerance * overlapTolerance;
      }));
      if (intersects) {
        textPaintOverlaps.add(`${describeText(left.node)} <> ${describeText(right.node)}`);
      }
    }
  }
  const meetingCoverContent = slide.querySelector('.meeting-cover-content');
  if (meetingCoverContent) {
    const meetingRect = meetingCoverContent.getBoundingClientRect();
    const safeBottom = slideRect.top + slideRect.height * (460 / 720);
    if (meetingRect.bottom > safeBottom + 1) safeAreaViolation = true;
  }
  const contentRegionNodes = [
    ...slide.querySelectorAll(
      '.brand-logo, .brand-motion, .page-title, .content-area, .page-footer span, ' +
      '.cover-content, .cover-identities, .meeting-cover-content, ' +
      '.cover-confidentiality, .section-content, .closing-content, [data-component-role]'
    )
  ];
  const runtimeRegionNodes = [
    ...document.querySelectorAll(
      '.nav-dots, .edit-actions, #present-btn, #present-exit, ' +
      '#present-counter, .progress-bar'
    )
  ];
  const regions = [
    ...contentRegionNodes.map((node) => ({node, runtime: false})),
    ...runtimeRegionNodes.map((node) => ({node, runtime: true}))
  ].filter(({node}) => {
    const style = getComputedStyle(node);
    const rect = node.getBoundingClientRect();
    return style.visibility !== 'hidden' &&
      style.display !== 'none' &&
      parseFloat(style.opacity || '1') > .01 &&
      rect.width > .1 &&
      rect.height > .1;
  });
  const rectRecord = (rect) => ({
    left: Math.round(rect.left * 10) / 10,
    top: Math.round(rect.top * 10) / 10,
    right: Math.round(rect.right * 10) / 10,
    bottom: Math.round(rect.bottom * 10) / 10,
    width: Math.round(rect.width * 10) / 10,
    height: Math.round(rect.height * 10) / 10
  });
  const collisions = [];
  for (let leftIndex = 0; leftIndex < regions.length; leftIndex += 1) {
    const left = regions[leftIndex];
    for (const right of regions.slice(leftIndex + 1)) {
      if (left.node.contains(right.node) || right.node.contains(left.node)) continue;
      const leftRect = left.node.getBoundingClientRect();
      const rightRect = right.node.getBoundingClientRect();
      const width = Math.min(leftRect.right, rightRect.right) -
        Math.max(leftRect.left, rightRect.left);
      const height = Math.min(leftRect.bottom, rightRect.bottom) -
        Math.max(leftRect.top, rightRect.top);
      if (width <= 2 || height <= 2) continue;
      collisions.push({
        kind: left.runtime || right.runtime
          ? 'runtime_control_overlap'
          : 'content_element_overlap',
        state,
        viewport: `${innerWidth}x${innerHeight}`,
        selectors: [stableSelector(left.node), stableSelector(right.node)],
        rects: {
          left: rectRecord(leftRect),
          right: rectRecord(rightRect)
        },
        overlap: {
          width: Math.round(width * 10) / 10,
          height: Math.round(height * 10) / 10
        }
      });
    }
  }
  const overlap = collisions.length > 0;
  const unionArea = (rectangles) => {
    if (!rectangles.length) return 0;
    const xs = [...new Set(rectangles.flatMap((rect) => [rect.left, rect.right]))].sort((a, b) => a - b);
    let area = 0;
    for (let index = 0; index < xs.length - 1; index += 1) {
      const left = xs[index]; const right = xs[index + 1];
      if (right <= left) continue;
      const intervals = rectangles
        .filter((rect) => rect.left < right && rect.right > left)
        .map((rect) => [rect.top, rect.bottom])
        .sort((a, b) => a[0] - b[0]);
      let covered = 0; let start = null; let end = null;
      for (const [top, bottom] of intervals) {
        if (start === null) { start = top; end = bottom; continue; }
        if (top > end) { covered += end - start; start = top; end = bottom; }
        else end = Math.max(end, bottom);
      }
      if (start !== null) covered += end - start;
      area += (right - left) * covered;
    }
    return area;
  };
  let occupancy = 1;
  let semanticOccupancy = 0;
  let surfaceToSemanticRatio = 0;
  let emptyGridSlots = 0;
  if (content) {
    const contentRect = content.getBoundingClientRect();
    const area = Math.max(1, contentRect.width * contentRect.height);
    const densityBoxes = [...content.querySelectorAll('[data-density-box]')];
    const rectangles = densityBoxes.map((node) => {
      const rect = node.getBoundingClientRect();
      return {
        left: Math.max(rect.left, contentRect.left),
        right: Math.min(rect.right, contentRect.right),
        top: Math.max(rect.top, contentRect.top),
        bottom: Math.min(rect.bottom, contentRect.bottom)
      };
    }).filter((rect) => rect.right > rect.left && rect.bottom > rect.top);
    occupancy = Math.min(1, unionArea(rectangles) / area);
    const clipToContent = (rect) => ({
      left: Math.max(rect.left, contentRect.left),
      right: Math.min(rect.right, contentRect.right),
      top: Math.max(rect.top, contentRect.top),
      bottom: Math.min(rect.bottom, contentRect.bottom)
    });
    const semanticRectangles = textRecords
      .flatMap((record) => record.rectangles)
      .map(clipToContent)
      .filter((rect) => rect.right > rect.left && rect.bottom > rect.top);
    for (const node of content.querySelectorAll('img, video, [data-semantic-mark], .bar-chart-fill, .donut-chart-plot')) {
      const style = getComputedStyle(node);
      if (style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity || '1') <= .01) continue;
      const clipped = clipToContent(node.getBoundingClientRect());
      if (clipped.right > clipped.left && clipped.bottom > clipped.top) {
        semanticRectangles.push(clipped);
      }
    }
    semanticOccupancy = Math.min(1, unionArea(semanticRectangles) / area);
    surfaceToSemanticRatio = semanticOccupancy > .0001
      ? occupancy / semanticOccupancy
      : (occupancy > 0 ? 999 : 0);
    const gridStyle = getComputedStyle(content);
    const trackSizes = (value) => String(value).split(/\s+/)
      .map((token) => parseFloat(token))
      .filter((size) => Number.isFinite(size) && size > 0);
    const columns = trackSizes(gridStyle.gridTemplateColumns);
    const rows = trackSizes(gridStyle.gridTemplateRows);
    if (columns.length > 1 && rows.length && components.length) {
      const columnGap = parseFloat(gridStyle.columnGap) || 0;
      const rowGap = parseFloat(gridStyle.rowGap) || 0;
      const scaleX = contentRect.width / Math.max(1, content.offsetWidth);
      const scaleY = contentRect.height / Math.max(1, content.offsetHeight);
      const centers = (sizes, start, gap) => {
        const values = [];
        let cursor = start;
        for (const size of sizes) {
          values.push(cursor + size / 2);
          cursor += size + gap;
        }
        return values;
      };
      const columnCenters = centers(
        columns.map((size) => size * scaleX),
        contentRect.left,
        columnGap * scaleX
      );
      const rowCenters = centers(
        rows.map((size) => size * scaleY),
        contentRect.top,
        rowGap * scaleY
      );
      const componentRects = components.map((node) => node.getBoundingClientRect());
      for (const y of rowCenters) {
        for (const x of columnCenters) {
          const occupied = componentRects.some(
            (rect) => x >= rect.left - 1 && x <= rect.right + 1 &&
              y >= rect.top - 1 && y <= rect.bottom + 1
          );
          if (!occupied) emptyGridSlots += 1;
        }
      }
    }
  }
  const visible = (
    isEffectivelyVisible(slide) &&
    slideRect.width > 0 &&
    slideRect.height > 0
  );
  const framed = slideRect.left >= -1 && slideRect.top >= -1 && slideRect.right <= innerWidth + 1 && slideRect.bottom <= innerHeight + 1;
  const mediaFailures = [];
  const oversizedAssets = [];
  const mediaSource = (node, attribute = 'src') => {
    const value = attribute === 'src'
      ? (node.currentSrc || node.getAttribute(attribute) || '')
      : (node.getAttribute(attribute) || '');
    if (value.startsWith('data:')) return value.slice(0, value.indexOf(';') + 1);
    return value.slice(0, 180);
  };
  for (const image of slide.querySelectorAll('img')) {
    if (!image.complete || image.naturalWidth < 1) {
      mediaFailures.push(`image:${image.complete ? 'error' : 'pending'}:${mediaSource(image)}`);
      continue;
    }
    const renderedWidth = image.clientWidth;
    const renderedHeight = image.clientHeight;
    if (renderedWidth > 0 && renderedHeight > 0) {
      const pixelRatio = (
        image.naturalWidth * image.naturalHeight
      ) / (renderedWidth * renderedHeight);
      if (pixelRatio > 16) {
        oversizedAssets.push({
          selector: stableSelector(image),
          source: mediaSource(image),
          natural: {
            width: image.naturalWidth,
            height: image.naturalHeight
          },
          rendered: {
            width: renderedWidth,
            height: renderedHeight
          },
          pixelRatio: Math.round(pixelRatio * 100) / 100
        });
      }
    }
  }
  for (const video of slide.querySelectorAll('video')) {
    const source = mediaSource(video);
    if (video.error) mediaFailures.push(`video:error-${video.error.code}:${source}`);
    else if (video.readyState < HTMLMediaElement.HAVE_METADATA) mediaFailures.push(`video:metadata-pending:${source}`);
    else if (!Number.isFinite(video.duration) || video.duration <= 0 || video.videoWidth < 1 || video.videoHeight < 1) {
      mediaFailures.push(`video:invalid-metadata:${source}`);
    }
    if (video.poster && video.dataset.posterQa !== 'loaded') {
      mediaFailures.push(`poster:${video.dataset.posterQa || 'pending'}:${mediaSource(video, 'poster')}`);
    }
    for (const track of video.querySelectorAll('track[src]')) {
      if (track.readyState !== HTMLTrackElement.LOADED) {
        const state = track.readyState === HTMLTrackElement.ERROR ? 'error' : 'pending';
        mediaFailures.push(`caption:${state}:${mediaSource(track)}`);
      } else if (!track.track.cues || track.track.cues.length < 1) {
        mediaFailures.push(`caption:empty:${mediaSource(track)}`);
      }
    }
  }
  return {
    state,
    slideId: slide.id,
    role: slide.dataset.role || '',
    titleLineCount: titleLines,
    titleFontSize: titleFont,
    bodyFontSizes,
    typeRoleSizes,
    labelFontSizes,
    subtitleFontSizes,
    footerFontSizes,
    computedFontFamily,
    coverFields,
    componentRoles,
    overflow,
    overlap,
    collisions,
    cjkHeadingWidows,
    oversizedAssets,
    safeAreaViolation,
    occupancy,
    semanticOccupancy,
    surfaceToSemanticRatio,
    emptyGridSlots,
    textPaintOverflow: [...textPaintOverflow],
    textPaintOverlaps: [...textPaintOverlaps],
    metricValueLineCounts,
    measurementLimitExceeded,
    darkSurfaceViolations,
    mediaFailures,
    visible,
    framed,
    titleBalanced,
    rect: {x: slideRect.x, y: slideRect.y, width: slideRect.width, height: slideRect.height},
    textLength: slide.innerText.trim().length
  };
}
"""


SET_GEOMETRY_AUDIT_STATE_JS = r"""
(state) => {
  const body = document.body;
  body.classList.remove('editing', 'presenting', 'present-controls-visible');
  for (const node of document.querySelectorAll('.editable')) {
    node.removeAttribute('contenteditable');
  }
  if (state === 'editing') {
    body.classList.add('editing');
    for (const node of document.querySelectorAll('.editable')) {
      node.setAttribute('contenteditable', 'true');
    }
  } else if (state === 'presenting') {
    body.classList.add('presenting', 'present-controls-visible');
  }
}
"""


WAIT_FOR_SLIDE_MEDIA_JS = r"""
async (index) => {
  const slides = [...document.querySelectorAll('section.slide')];
  if (window.kingdee?.slides?.show) window.kingdee.slides.show(index);
  else slides.forEach((slide, position) => slide.classList.toggle('active', position === index));
  const slide = slides[index];
  const settle = (node, ready, successEvent, errorEvent) => {
    if (ready()) return Promise.resolve();
    return new Promise((resolve) => {
      const finish = () => {
        clearTimeout(timer);
        node.removeEventListener(successEvent, finish);
        node.removeEventListener(errorEvent, finish);
        resolve();
      };
      const timer = setTimeout(finish, 5000);
      node.addEventListener(successEvent, finish, {once: true});
      node.addEventListener(errorEvent, finish, {once: true});
    });
  };
  const pending = [];
  for (const image of slide.querySelectorAll('img')) {
    pending.push(settle(image, () => image.complete, 'load', 'error').then(async () => {
      if (image.decode) { try { await image.decode(); } catch (error) { /* measured below */ } }
    }));
  }
  for (const video of slide.querySelectorAll('video')) {
    pending.push(settle(
      video,
      () => Boolean(video.error) || video.readyState >= HTMLMediaElement.HAVE_METADATA,
      'loadedmetadata',
      'error'
    ));
    if (video.poster) {
      pending.push(new Promise((resolve) => {
        const poster = new Image();
        const finish = (status) => {
          clearTimeout(timer);
          video.dataset.posterQa = status;
          resolve();
        };
        const timer = setTimeout(() => finish('timeout'), 5000);
        poster.onload = () => finish(poster.naturalWidth > 0 ? 'loaded' : 'error');
        poster.onerror = () => finish('error');
        poster.src = video.poster;
      }));
    }
    for (const track of video.querySelectorAll('track[src]')) {
      pending.push(settle(
        track,
        () => track.readyState === HTMLTrackElement.LOADED || track.readyState === HTMLTrackElement.ERROR,
        'load',
        'error'
      ));
    }
  }
  await Promise.all(pending);
  await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
}
"""


def browser_available() -> tuple[bool, str]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return False, f"Playwright is not installed. Install Chromium with: {INSTALL_COMMAND}"
    try:
        with sync_playwright() as playwright:
            executable = Path(playwright.chromium.executable_path)
            if not executable.is_file():
                return False, f"Chromium unavailable. Install with: {INSTALL_COMMAND}"
            browser = playwright.chromium.launch(headless=True)
            browser.close()
            return True, str(executable)
    except Exception as exc:
        return False, f"Chromium unavailable: {exc}. Install with: {INSTALL_COMMAND}"


def _wait_for_stable_page(page: Any) -> None:
    page.wait_for_load_state("load")
    page.evaluate("() => document.fonts ? document.fonts.ready : Promise.resolve()")
    page.evaluate(
        """async () => {
          const images = [...document.querySelectorAll('.slide.active img')];
          await Promise.all(images.map(async (image) => {
            if (!image.complete) {
              await new Promise((resolve) => {
                const finish = () => { clearTimeout(timer); resolve(); };
                const timer = setTimeout(finish, 5000);
                image.addEventListener('load', finish, {once: true});
                image.addEventListener('error', finish, {once: true});
              });
            }
            if (image.decode) {
              try { await image.decode(); } catch (error) { /* naturalWidth is checked by QA */ }
            }
          }));
        }"""
    )
    page.evaluate(
        "() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))"
    )
    page.wait_for_timeout(50)


def _image_is_nonblank(payload: bytes) -> bool:
    with Image.open(io.BytesIO(payload)) as image:
        sample = image.convert("RGB")
        sample.thumbnail((96, 54))
        statistics = ImageStat.Stat(sample)
        nearly_white = all(channel > 250 for channel in statistics.mean)
        has_variation = any(channel > 1 for channel in statistics.var)
        return has_variation or not nearly_white


def _saved_download_evidence(
    page: Any,
    context: Any,
    trigger: Callable[[], None],
) -> tuple[bool, bool, bool]:
    try:
        with page.expect_download(timeout=5000) as download_info:
            trigger()
        download = download_info.value
        with tempfile.TemporaryDirectory(prefix="kingdee-browser-save-") as directory:
            path = Path(directory) / "saved.html"
            download.save_as(path)
            html_text = path.read_text(encoding="utf-8")
            soup = BeautifulSoup(html_text, "html.parser")
            body = soup.body
            classes = set(body.get("class", ())) if body else set()
            slides = soup.select("section.slide")
            clean = bool(
                body
                and not classes.intersection({"editing", "presenting"})
                and not soup.select('[contenteditable="true"]')
                and slides
                and "active" in slides[0].get("class", ())
                and all("active" not in slide.get("class", ()) for slide in slides[1:])
            )
            reopened = context.new_page()
            reopened.goto(path.as_uri())
            _wait_for_stable_page(reopened)
            reopens = bool(
                reopened.evaluate(
                    "() => Boolean(window.kingdee?.slides && document.querySelector('.slide.active') && document.querySelector('.nav-dots') && !document.querySelector('.controls'))"
                )
            )
            reopened.close()
        return True, reopens, clean
    except Exception:
        return False, False, False


def _runtime_checks(browser: Any, origin: str, viewport: tuple[int, int]) -> BrowserRuntimeResult:
    width, height = viewport
    context = browser.new_context(
        viewport={"width": width, "height": height},
        accept_downloads=True,
        has_touch=True,
    )
    page = context.new_page()

    def reload_page() -> None:
        page.goto(origin)
        _wait_for_stable_page(page)

    reload_page()
    first_visible = bool(
        page.evaluate(
            """() => {
              const s = document.querySelector('.slide.active');
              if (!s) return false;
              let opacity = 1;
              for (let current = s; current; current = current.parentElement) {
                const style = getComputedStyle(current);
                if (style.display === 'none' || style.visibility === 'hidden') {
                  return false;
                }
                const layerOpacity = parseFloat(style.opacity || '1');
                opacity *= Number.isFinite(layerOpacity) ? layerOpacity : 1;
                if (opacity <= .01) return false;
              }
              const r = s.getBoundingClientRect();
              return r.width > 0 && r.height > 0 && s.innerText.trim().length > 0;
            }"""
        )
    )
    animation_name = str(
        page.evaluate(
            "() => getComputedStyle(document.querySelector('.slide.active .slide-shell')).animationName"
        )
    )
    page.wait_for_timeout(600)
    animation_visible = bool(
        first_visible
        and animation_name != "none"
        and page.evaluate(
            """() => {
              const s = document.querySelector('.slide.active');
              if (!s) return false;
              let opacity = 1;
              for (let current = s; current; current = current.parentElement) {
                const style = getComputedStyle(current);
                if (style.display === 'none' || style.visibility === 'hidden') {
                  return false;
                }
                const layerOpacity = parseFloat(style.opacity || '1');
                opacity *= Number.isFinite(layerOpacity) ? layerOpacity : 1;
                if (opacity <= .01) return false;
              }
              return true;
            }"""
        )
    )
    initial = page.evaluate("() => window.kingdee.slides.index")
    page.keyboard.press("ArrowRight")
    arrow = page.evaluate("() => window.kingdee.slides.index") == min(
        initial + 1,
        page.evaluate("() => window.kingdee.slides.slides.length - 1"),
    )
    page.keyboard.press("ArrowLeft")
    previous = page.evaluate("() => window.kingdee.slides.index") == initial
    page.keyboard.press("End")
    at_end = page.evaluate(
        "() => window.kingdee.slides.index === window.kingdee.slides.slides.length - 1"
    )
    page.keyboard.press("Home")
    at_home = page.evaluate("() => window.kingdee.slides.index === 0")

    reload_page()
    dot_count = page.locator(".nav-dot").count()
    if dot_count > 1:
        second_dot = page.locator(".nav-dot").nth(1)
        second_dot.click()
        dot_navigation = bool(
            page.evaluate("() => window.kingdee.slides.index === 1")
            and second_dot.get_attribute("aria-current") == "page"
            and second_dot.evaluate("(node) => document.activeElement === node")
        )
    else:
        dot_navigation = dot_count == 1

    reload_page()
    page.mouse.move(width / 2, height / 2)
    page.mouse.wheel(0, 100)
    page.wait_for_timeout(60)
    wheel_forward = page.evaluate("() => window.kingdee.slides.index === 1")
    page.evaluate(
        """async () => {
          const viewport = document.querySelector('.deck-viewport');
          for (let index = 0; index < 18; index += 1) {
            viewport.dispatchEvent(new WheelEvent('wheel', {deltaY: 15, bubbles: true, cancelable: true}));
            await new Promise((resolve) => setTimeout(resolve, 50));
          }
        }"""
    )
    wheel_single_step = page.evaluate("() => window.kingdee.slides.index === 1")
    page.wait_for_timeout(220)
    page.evaluate(
        "() => document.querySelector('.deck-viewport').dispatchEvent(new WheelEvent('wheel', {deltaY: -100, bubbles: true, cancelable: true}))"
    )
    page.wait_for_timeout(60)
    wheel_reverse = page.evaluate("() => window.kingdee.slides.index === 0")
    reload_page()
    page.evaluate(
        "() => document.querySelector('.deck-viewport').dispatchEvent(new WheelEvent('wheel', {deltaY: 3, deltaMode: 1, bubbles: true, cancelable: true}))"
    )
    page.wait_for_timeout(60)
    wheel_line_mode = page.evaluate("() => window.kingdee.slides.index === 1")
    reload_page()
    ctrl_wheel = page.evaluate(
        """() => {
          const viewport = document.querySelector('.deck-viewport');
          const event = new WheelEvent('wheel', {deltaY: 120, ctrlKey: true, bubbles: true, cancelable: true});
          const dispatched = viewport.dispatchEvent(event);
          return {
            stayed: window.kingdee.slides.index === 0,
            nativeAllowed: dispatched && !event.defaultPrevented
          };
        }"""
    )

    reload_page()
    touch_result = page.evaluate(
        """() => {
          const target = document.querySelector('.deck-viewport');
          const point = (identifier, x, y) => new Touch({identifier, target, clientX: x, clientY: y});
          const dispatch = (type, touches, changedTouches) => target.dispatchEvent(new TouchEvent(type, {
            touches, targetTouches: touches, changedTouches, bubbles: true, cancelable: true
          }));
          const x = innerWidth / 2;
          let start = point(1, x, 500); let end = point(1, x, 480);
          dispatch('touchstart', [start], [start]); dispatch('touchend', [], [end]);
          const tapStayed = window.kingdee.slides.index === 0;
          start = point(2, x, 500); end = point(2, x, 300);
          dispatch('touchstart', [start], [start]); dispatch('touchmove', [end], [end]); dispatch('touchend', [], [end]);
          const forward = window.kingdee.slides.index === 1;
          start = point(3, x, 300); end = point(3, x, 500);
          dispatch('touchstart', [start], [start]); dispatch('touchmove', [end], [end]); dispatch('touchend', [], [end]);
          const reverse = window.kingdee.slides.index === 0;
          const first = point(4, x, 500); const second = point(5, x + 40, 500); const moved = point(4, x, 260);
          dispatch('touchstart', [first], [first]);
          dispatch('touchstart', [first, second], [second]);
          const secondEndSuppressed = !dispatch('touchend', [first], [second]);
          const continuedMoveSuppressed = !dispatch('touchmove', [moved], [moved]);
          const firstEndSuppressed = !dispatch('touchend', [], [moved]);
          const multiTouchStayed = window.kingdee.slides.index === 0;
          const nav = document.querySelector('.nav-dots');
          const navStart = new Touch({identifier: 6, target: nav, clientX: x, clientY: 500});
          const navEnd = new Touch({identifier: 6, target: nav, clientX: x, clientY: 260});
          nav.dispatchEvent(new TouchEvent('touchstart', {touches:[navStart], changedTouches:[navStart], bubbles:true, cancelable:true}));
          nav.dispatchEvent(new TouchEvent('touchend', {touches:[], changedTouches:[navEnd], bubbles:true, cancelable:true}));
          const navSwipeStayed = window.kingdee.slides.index === 0;
          return {
            tapStayed, forward, reverse, multiTouchStayed,
            secondEndSuppressed, continuedMoveSuppressed, firstEndSuppressed,
            navSwipeStayed
          };
        }"""
    )

    reload_page()
    visual_runtime = page.evaluate(
        """() => {
          const legacyRailAbsent = !document.querySelector('.controls');
          const nav = document.querySelector('.nav-dots');
          const present = document.querySelector('#present-btn');
          const edit = document.querySelector('[data-action="edit"]');
          const navStyle = getComputedStyle(nav);
          const presentStyle = getComputedStyle(present);
          const editStyle = getComputedStyle(edit);
          const active = document.querySelector('.slide.active');
          const regions = [...active.querySelectorAll(
            '.brand-logo, .brand-motion, .page-title, .content-area, .page-footer span, .cover-content, .cover-identities, .meeting-cover-content, .cover-confidentiality, .section-content, .closing-content, [data-component-role], img, svg, canvas, video'
          )].filter((node) => {
            const style = getComputedStyle(node);
            return style.visibility !== 'hidden' && style.display !== 'none' && parseFloat(style.opacity || '1') > .01;
          });
          const intersects = (left, right) => {
            const a = left.getBoundingClientRect(); const b = right.getBoundingClientRect();
            return Math.min(a.right, b.right) - Math.max(a.left, b.left) > 2 &&
              Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 2;
          };
          const navClear = !regions.some((node) => intersects(nav, node));
          const presentClear = !regions.some((node) => intersects(present, node));
          const editCollisionTargets = [
            ...active.querySelectorAll('[data-type-role], button, a, input, textarea, select'),
            nav,
            present
          ].filter((node) => {
            const style = getComputedStyle(node);
            return style.visibility !== 'hidden' && style.display !== 'none' &&
              parseFloat(style.opacity || '1') > .01;
          });
          const editRect = edit.getBoundingClientRect();
          const editUsable = editRect.width >= 34 && editRect.height >= 34 &&
            parseFloat(editStyle.opacity || '1') > .2 &&
            editStyle.pointerEvents !== 'none';
          const editClear = !editCollisionTargets.some((node) => intersects(edit, node));
          const dots = [...nav.querySelectorAll('.nav-dot')];
          const currentWindowUsable = () => {
            const navRect = nav.getBoundingClientRect();
            const visibleDots = dots.filter((button) => !button.hidden);
            const hiddenDots = dots.filter((button) => button.hidden);
            const visibleDotsUsable = visibleDots.length > 0 && visibleDots.every((button) => {
              const rect = button.getBoundingClientRect(); const style = getComputedStyle(button);
              const centerX = rect.left + rect.width / 2;
              const centerY = rect.top + rect.height / 2;
              return rect.width >= 28 && rect.height >= 28 &&
                rect.left >= navRect.left - 1 && rect.right <= navRect.right + 1 &&
                document.elementFromPoint(centerX, centerY) === button &&
                style.pointerEvents !== 'none' && button.tabIndex === 0;
            });
            const hiddenDotsInert = hiddenDots.every((button) =>
              button.tabIndex === -1 && button.getBoundingClientRect().width === 0
            );
            return visibleDotsUsable && hiddenDotsInert;
          };
          const originalSlideIndex = window.kingdee.slides.index;
          const navigationWindowsUsable = [
            0,
            Math.floor(dots.length / 2),
            Math.max(0, dots.length - 1)
          ].every((index) => {
            window.kingdee.slides.show(index);
            return currentWindowUsable();
          });
          window.kingdee.slides.show(originalSlideIndex);
          const dotsUsable = dots.length === document.querySelectorAll('.slide').length &&
            navigationWindowsUsable;
          const activeDots = dots.filter((dot) => dot.getAttribute('aria-current') === 'page');
          const cover = document.querySelector('[data-role="cover"]');
          const motion = cover ? cover.querySelector('.brand-motion') : null;
          const logos = cover ? cover.querySelectorAll('.brand-motion, .brand-logo') : [];
          const scenario = document.body.dataset.scenario;
          let motionContained = !motion;
          if (scenario === 'standard' && motion) {
            const slideRect = cover.getBoundingClientRect(); const motionRect = motion.getBoundingClientRect();
            const ratio = (motionRect.width * motionRect.height) / Math.max(1, slideRect.width * slideRect.height);
            motionContained = logos.length === 1 && ratio <= .05 &&
              motionRect.left >= slideRect.left - 1 && motionRect.top >= slideRect.top - 1 &&
              motionRect.right <= slideRect.right + 1 && motionRect.bottom <= slideRect.bottom + 1 &&
              getComputedStyle(motion).mixBlendMode === 'normal';
          } else if (scenario === 'standard') {
            motionContained = false;
          } else {
            motionContained = !motion;
          }
          return {
            controlsDiscoverable: legacyRailAbsent &&
              navStyle.visibility !== 'hidden' && navStyle.display !== 'none' &&
              nav.getBoundingClientRect().width > 0 && dotsUsable && activeDots.length === 1 &&
              parseFloat(presentStyle.opacity) > .2 && presentStyle.pointerEvents !== 'none' &&
              editUsable && navClear && presentClear && editClear,
            motionContained
          };
        }"""
    )

    page.evaluate("() => window.kingdee.present.enter()")
    api_enter = page.evaluate("() => document.body.classList.contains('presenting')")
    page.evaluate("() => window.kingdee.present.exit()")
    api_exit = not page.evaluate("() => document.body.classList.contains('presenting')")

    page.evaluate(
        "() => document.dispatchEvent(new KeyboardEvent('keydown', {key: 'F5', bubbles: true, cancelable: true}))"
    )
    f5_mapping = page.evaluate("() => document.body.classList.contains('presenting')")
    page.keyboard.press("e")
    present_edit_guard = page.evaluate(
        "() => document.body.classList.contains('presenting') && !document.body.classList.contains('editing')"
    )
    page.keyboard.press("Escape")
    escape_exit = not page.evaluate("() => document.body.classList.contains('presenting')")

    reload_page()
    edit_revealed = bool(
        page.locator('[data-action="edit"]').evaluate(
            "(node) => parseFloat(getComputedStyle(node).opacity) > .2 && getComputedStyle(node).pointerEvents !== 'none'"
        )
    )
    page.locator('[data-action="edit"]').click()
    edit_on = page.evaluate(
        "() => document.body.classList.contains('editing') && [...document.querySelectorAll('.editable')].every(node => node.getAttribute('contenteditable') === 'true')"
    )
    page.evaluate("() => document.querySelector('.slide.active .editable').focus()")
    page.keyboard.press("ArrowRight")
    focused_key_guard = page.evaluate("() => window.kingdee.slides.index === 0")
    page.evaluate("() => document.activeElement.blur()")
    page.keyboard.press("ArrowRight")
    body_key_guard = page.evaluate("() => window.kingdee.slides.index === 0")
    page.mouse.move(width / 2, height / 2)
    page.mouse.wheel(0, 120)
    page.wait_for_timeout(60)
    wheel_edit_guard = page.evaluate("() => window.kingdee.slides.index === 0")
    touch_edit_guard = page.evaluate(
        """() => {
          const target = document.querySelector('.deck-viewport'); const x = innerWidth / 2;
          const start = new Touch({identifier: 9, target, clientX: x, clientY: 500});
          const end = new Touch({identifier: 9, target, clientX: x, clientY: 250});
          target.dispatchEvent(new TouchEvent('touchstart', {touches:[start], changedTouches:[start], bubbles:true, cancelable:true}));
          target.dispatchEvent(new TouchEvent('touchend', {touches:[], changedTouches:[end], bubbles:true, cancelable:true}));
          return window.kingdee.slides.index === 0;
        }"""
    )
    page.locator('[data-action="edit"]').click()
    edit_off = not page.evaluate("() => document.body.classList.contains('editing')")
    page.evaluate(
        """() => {
          const target = document.querySelector('.slide.active .editable');
          target.setAttribute('contenteditable', 'true');
          target.focus();
        }"""
    )
    page.keyboard.press("ArrowRight")
    target_key_guard = page.evaluate("() => window.kingdee.slides.index === 0")
    page.evaluate(
        """() => {
          window.kingdee.slides.show(0);
          const target = document.querySelector('.slide.active .editable');
          target.dispatchEvent(new WheelEvent('wheel', {deltaY: 120, bubbles: true, cancelable: true}));
        }"""
    )
    target_wheel_guard = page.evaluate("() => window.kingdee.slides.index === 0")
    target_touch_guard = page.evaluate(
        """() => {
          window.kingdee.slides.show(0);
          const target = document.querySelector('.slide.active .editable');
          const x = innerWidth / 2;
          const start = new Touch({identifier: 10, target, clientX: x, clientY: 500});
          const end = new Touch({identifier: 10, target, clientX: x, clientY: 250});
          target.dispatchEvent(new TouchEvent('touchstart', {touches:[start], changedTouches:[start], bubbles:true, cancelable:true}));
          target.dispatchEvent(new TouchEvent('touchend', {touches:[], changedTouches:[end], bubbles:true, cancelable:true}));
          target.removeAttribute('contenteditable');
          target.blur();
          return window.kingdee.slides.index === 0;
        }"""
    )

    reload_page()
    page.locator("#present-btn").click()
    present_button_enter = page.evaluate(
        "() => document.body.classList.contains('presenting')"
    )
    page.locator(".deck-viewport").dispatch_event(
        "pointerdown", {"pointerType": "touch", "bubbles": True}
    )
    touch_exit_revealed = bool(
        page.evaluate(
            """() => new Promise((resolve) => {
              const deadline = performance.now() + 1000;
              const check = () => {
                const node = document.querySelector('#present-exit');
                const style = getComputedStyle(node);
                if (parseFloat(style.opacity) > .2 && style.pointerEvents !== 'none') return resolve(true);
                if (performance.now() >= deadline) return resolve(false);
                requestAnimationFrame(check);
              };
              check();
            })"""
        )
    )
    page.locator("#present-exit").click()
    present_touch_exit = not page.evaluate(
        "() => document.body.classList.contains('presenting')"
    )

    reload_page()
    sidecar_mode = bool(page.evaluate("() => document.body.dataset.mediaManifest"))
    if sidecar_mode:
        save_button = page.locator('[data-action="save"]')
        button_saved = bool(
            save_button.is_disabled()
            and save_button.get_attribute("aria-disabled") == "true"
            and page.evaluate("() => saveFile() === false")
        )
        shortcut_saved = bool(
            page.evaluate(
                """() => {
                  const event = new KeyboardEvent('keydown', {
                    key: 's', ctrlKey: true, bubbles: true, cancelable: true
                  });
                  return !document.dispatchEvent(event) && event.defaultPrevented;
                }"""
            )
        )
        button_reopens = shortcut_reopens = True
        button_clean = shortcut_clean = True
    else:
        page.evaluate(
            "() => { document.body.classList.add('editing'); document.querySelectorAll('.editable').forEach(node => node.setAttribute('contenteditable', 'true')); }"
        )
        button_saved, button_reopens, button_clean = _saved_download_evidence(
            page,
            context,
            lambda: page.locator('[data-action="save"]').click(),
        )
        reload_page()
        page.evaluate(
            "() => { document.body.classList.add('editing', 'presenting', 'present-controls-visible'); document.querySelectorAll('.editable').forEach(node => node.setAttribute('contenteditable', 'true')); }"
        )
        shortcut_saved, shortcut_reopens, shortcut_clean = _saved_download_evidence(
            page,
            context,
            lambda: page.keyboard.press("Control+s"),
        )
    context.close()

    no_js_context = browser.new_context(
        viewport={"width": width, "height": height}, java_script_enabled=False
    )
    no_js_page = no_js_context.new_page()
    no_js_page.goto(origin)
    no_js_page.wait_for_load_state("load")
    no_js_visible = bool(
        no_js_page.evaluate(
            """() => {
              const s = document.querySelector('.slide.active');
              if (!s) return false;
              let opacity = 1;
              for (let current = s; current; current = current.parentElement) {
                const style = getComputedStyle(current);
                if (style.display === 'none' || style.visibility === 'hidden') {
                  return false;
                }
                const layerOpacity = parseFloat(style.opacity || '1');
                opacity *= Number.isFinite(layerOpacity) ? layerOpacity : 1;
                if (opacity <= .01) return false;
              }
              const r = s.getBoundingClientRect();
              return r.width > 0 && r.height > 0 && s.innerText.trim().length > 0;
            }"""
        )
    )
    no_js_visible = no_js_visible and _image_is_nonblank(no_js_page.screenshot())
    no_js_context.close()
    return BrowserRuntimeResult(
        first_slide_visible=first_visible,
        arrow_navigation=bool(arrow),
        previous_navigation=bool(previous),
        home_end_navigation=bool(at_end and at_home),
        present_api_enter_exit=bool(api_enter and api_exit),
        f5_mapping=bool(f5_mapping and present_edit_guard),
        escape_exit=bool(escape_exit),
        edit_toggle=bool(edit_revealed and edit_on and edit_off),
        javascript_disabled_visible=no_js_visible,
        animation_enabled_visible=animation_visible,
        save_button=button_saved,
        save_shortcut=shortcut_saved,
        saved_file_reopens=button_reopens and shortcut_reopens,
        saved_file_clean=button_clean and shortcut_clean,
        wheel_navigation=bool(
            wheel_forward
            and wheel_single_step
            and wheel_reverse
            and wheel_line_mode
            and ctrl_wheel["stayed"]
            and ctrl_wheel["nativeAllowed"]
        ),
        touch_navigation=bool(all(touch_result.values())),
        controls_discoverable=bool(
            visual_runtime["controlsDiscoverable"]
            and dot_navigation
            and present_button_enter
            and touch_exit_revealed
            and present_touch_exit
        ),
        cover_motion_contained=bool(visual_runtime["motionContained"]),
        editing_input_guard=bool(
            focused_key_guard
            and body_key_guard
            and wheel_edit_guard
            and touch_edit_guard
            and target_key_guard
            and target_wheel_guard
            and target_touch_guard
        ),
    )


def _runtime_issues(runtime: BrowserRuntimeResult) -> list[Issue]:
    issues: list[Issue] = []
    for field_name, value in runtime.to_dict().items():
        if not value:
            issues.append(
                Issue(
                    f"runtime_{field_name}",
                    f"browser runtime check failed: {field_name}",
                )
            )
    return issues


def _aggregate_runtimes(runtimes: Sequence[BrowserRuntimeResult]) -> BrowserRuntimeResult:
    if not runtimes:
        return BrowserRuntimeResult()
    values = {
        field_name: all(runtime.to_dict()[field_name] for runtime in runtimes)
        for field_name in BrowserRuntimeResult().to_dict()
    }
    return BrowserRuntimeResult(**values)


def _declared_brand(html_text: str) -> BrandContract:
    soup = BeautifulSoup(html_text, "html.parser")
    body = soup.body
    profile = str(body.get("data-brand-contract", "")) if body else ""
    return resolve_brand(profile or None)


def run_browser_qa(
    html_path: str | Path,
    *,
    viewports: Sequence[tuple[int, int]] | None = None,
    work_dir: str | Path | None = None,
    report_path: str | Path | None = None,
) -> BrowserQAReport:
    artifact = Path(html_path).resolve()
    policy = load_density_policy()
    threshold_value = policy.get("occupancy_threshold")
    threshold = float(threshold_value) if threshold_value is not None else 0.0
    final_report_path = Path(report_path).resolve() if report_path else None
    if final_report_path is None and work_dir is not None:
        final_report_path = Path(work_dir).resolve() / "browser-qa.json"
    if final_report_path == artifact:
        return BrowserQAReport(
            ValidationReport(
                (Issue("path_alias", "artifact and browser report paths must not alias"),)
            ),
            origin=artifact.as_uri(),
            occupancy_threshold=threshold,
            report_path=str(final_report_path),
        )
    if not artifact.is_file():
        result = BrowserQAReport(
            ValidationReport((Issue("artifact_missing", f"HTML artifact not found: {artifact}"),)),
            occupancy_threshold=threshold,
            report_path=str(final_report_path or ""),
        )
        if final_report_path:
            write_json_atomic(final_report_path, result.to_dict())
        return result

    try:
        html_text = artifact.read_text(encoding="utf-8")
        brand = _declared_brand(html_text)
    except (OSError, UnicodeError, ContractError) as exc:
        result = BrowserQAReport(
            ValidationReport(
                (Issue("brand_contract_unknown", f"cannot resolve browser brand: {exc}"),)
            ),
            origin=artifact.as_uri(),
            occupancy_threshold=threshold,
            report_path=str(final_report_path or ""),
        )
        if final_report_path:
            write_json_atomic(final_report_path, result.to_dict())
        return result

    available, detail = browser_available()
    if not available:
        result = BrowserQAReport(
            ValidationReport((Issue("browser_unavailable", detail),)),
            origin=artifact.as_uri(),
            occupancy_threshold=threshold,
            report_path=str(final_report_path or ""),
        )
        if final_report_path:
            write_json_atomic(final_report_path, result.to_dict())
        return result

    requested_viewports = tuple(viewports or DEFAULT_VIEWPORTS)
    screenshots_dir = Path(work_dir).resolve() if work_dir is not None else None
    if screenshots_dir:
        screenshots_dir.mkdir(parents=True, exist_ok=True)
    issues: list[Issue] = []
    viewport_results: list[BrowserViewportResult] = []
    screenshot_paths: list[str] = []
    runtime = BrowserRuntimeResult()
    runtimes: list[BrowserRuntimeResult] = []
    origin = artifact.as_uri()
    try:
        evidence = artifact_evidence(
            artifact,
            html_text,
            origin="browser-qa",
        )
        media = media_evidence(artifact, html_text)
        if media is not None:
            evidence["media"] = media
            if not media.get("final_verified"):
                issues.append(
                    Issue(
                        "media_package_invalid",
                        "browser artifact media package failed integrity validation",
                    )
                )
    except OSError:
        evidence = {}
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            for width, height in requested_viewports:
                viewport_runtime = _runtime_checks(browser, origin, (width, height))
                runtimes.append(viewport_runtime)
                issues.extend(_runtime_issues(viewport_runtime))
                context = browser.new_context(
                    viewport={"width": width, "height": height},
                    reduced_motion="reduce",
                )
                page = context.new_page()
                page.goto(origin)
                _wait_for_stable_page(page)
                slide_count = page.locator("section.slide").count()
                slides: list[BrowserSlideResult] = []
                for index in range(slide_count):
                    page.evaluate(WAIT_FOR_SLIDE_MEDIA_JS, index)
                    raw_state_measurements: list[dict[str, Any]] = []
                    for state in GEOMETRY_AUDIT_STATES:
                        page.evaluate(SET_GEOMETRY_AUDIT_STATE_JS, state)
                        page.evaluate(
                            "() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))"
                        )
                        raw_state_measurements.append(
                            page.evaluate(
                                MEASURE_SLIDE_JS,
                                {"index": index, "state": state},
                            )
                        )
                    page.evaluate(SET_GEOMETRY_AUDIT_STATE_JS, "normal")
                    page.evaluate(
                        "() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))"
                    )
                    measured = raw_state_measurements[0]
                    state_measurements = tuple(
                        {
                            "state": str(value["state"]),
                            "viewport": f"{width}x{height}",
                            "overflow": bool(value["overflow"]),
                            "overlap": bool(value["overlap"]),
                            "safe_area_violation": bool(
                                value["safeAreaViolation"]
                            ),
                            "framed_in_viewport": bool(value["framed"]),
                            "visible": bool(value["visible"]),
                            "text_length": int(value["textLength"]),
                            "collisions": tuple(
                                dict(collision)
                                for collision in value.get("collisions", ())
                            ),
                        }
                        for value in raw_state_measurements
                    )
                    collisions = tuple(
                        dict(collision)
                        for measurement in state_measurements
                        for collision in measurement["collisions"]
                    )
                    screenshot_path = None
                    if screenshots_dir:
                        screenshot_path = screenshots_dir / (
                            f"{width}x{height}-slide-{index + 1:02d}.png"
                        )
                    page.screenshot(path=str(screenshot_path) if screenshot_path else None)
                    rect = measured["rect"]
                    if measured["framed"]:
                        slide_payload = page.screenshot(
                            clip={
                                "x": max(0, float(rect["x"])),
                                "y": max(0, float(rect["y"])),
                                "width": min(float(rect["width"]), width),
                                "height": min(float(rect["height"]), height),
                            }
                        )
                        nonblank = _image_is_nonblank(slide_payload)
                    else:
                        nonblank = False
                    if screenshot_path:
                        screenshot_paths.append(str(screenshot_path))
                    slide = BrowserSlideResult(
                        slide_id=str(measured["slideId"]),
                        role=str(measured["role"]),
                        title_line_count=int(measured["titleLineCount"]),
                        title_font_size=float(measured["titleFontSize"]),
                        body_font_sizes=tuple(float(value) for value in measured["bodyFontSizes"]),
                        label_font_sizes=tuple(float(value) for value in measured["labelFontSizes"]),
                        subtitle_font_sizes=tuple(
                            float(value) for value in measured["subtitleFontSizes"]
                        ),
                        footer_font_sizes=tuple(float(value) for value in measured["footerFontSizes"]),
                        computed_font_family=str(measured["computedFontFamily"]),
                        cover_fields=tuple(
                            (str(key), str(value))
                            for key, value in measured["coverFields"].items()
                        ),
                        component_roles=tuple(str(value) for value in measured["componentRoles"]),
                        overflow=any(
                            bool(value["overflow"])
                            for value in raw_state_measurements
                        ),
                        overlap=bool(collisions),
                        safe_area_violation=any(
                            bool(value["safeAreaViolation"])
                            for value in raw_state_measurements
                        ),
                        framed_in_viewport=all(
                            bool(value["framed"])
                            for value in raw_state_measurements
                        ),
                        title_balanced=bool(measured["titleBalanced"]),
                        occupancy=round(float(measured["occupancy"]), 4),
                        empty_grid_slots=int(measured["emptyGridSlots"]),
                        semantic_occupancy=round(
                            float(measured.get("semanticOccupancy", 0.0)),
                            4,
                        ),
                        surface_to_semantic_ratio=round(
                            float(measured.get("surfaceToSemanticRatio", 0.0)),
                            4,
                        ),
                        collisions=collisions,
                        cjk_heading_widows=tuple(
                            dict(value)
                            for value in measured.get("cjkHeadingWidows", ())
                        ),
                        oversized_assets=tuple(
                            dict(value)
                            for value in measured.get("oversizedAssets", ())
                        ),
                        text_paint_overflow=tuple(
                            str(value) for value in measured["textPaintOverflow"]
                        ),
                        text_paint_overlaps=tuple(
                            str(value) for value in measured["textPaintOverlaps"]
                        ),
                        metric_value_line_counts=tuple(
                            int(value) for value in measured["metricValueLineCounts"]
                        ),
                        measurement_limit_exceeded=bool(
                            measured["measurementLimitExceeded"]
                        ),
                        nonblank_pixels=nonblank,
                        type_role_sizes=tuple(
                            (
                                str(role),
                                tuple(float(value) for value in sizes),
                            )
                            for role, sizes in sorted(measured["typeRoleSizes"].items())
                        ),
                        dark_surface_violations=tuple(
                            str(value) for value in measured["darkSurfaceViolations"]
                        ),
                        media_failures=tuple(
                            str(value) for value in measured["mediaFailures"]
                        ),
                        state_measurements=state_measurements,
                    )
                    slides.append(slide)
                    for measurement in slide.state_measurements:
                        if (
                            not measurement["visible"]
                            or measurement["text_length"] <= 0
                        ):
                            issues.append(
                                Issue(
                                    "slide_invisible",
                                    "active slide is not meaningfully visible",
                                    slide_id=slide.slide_id,
                                    details={
                                        "state": measurement["state"],
                                        "viewport": measurement["viewport"],
                                    },
                                )
                            )
                        if not measurement["framed_in_viewport"]:
                            issues.append(
                                Issue(
                                    "viewport_framing",
                                    "scaled slide is outside the viewport",
                                    slide_id=slide.slide_id,
                                    details={
                                        "state": measurement["state"],
                                        "viewport": measurement["viewport"],
                                    },
                                )
                            )
                    if not nonblank:
                        issues.append(
                            Issue("blank_pixels", "slide screenshot is blank", slide_id=slide.slide_id)
                        )
                    for failure in slide.media_failures:
                        issues.append(
                            Issue(
                                "media_load_error",
                                f"slide media failed to load: {failure}",
                                slide_id=slide.slide_id,
                            )
                        )
                    if index == 0 and slide.role != "cover":
                        issues.append(
                            Issue("cover_role_identity", "first slide must retain cover role", slide_id=slide.slide_id)
                        )
                    if index == slide_count - 1 and slide.role not in {"closing", "legal"}:
                        issues.append(
                            Issue(
                                "closing_role_identity",
                                "last slide must retain closing or legal role",
                                slide_id=slide.slide_id,
                            )
                        )
                    if index == 0 and slide.component_roles:
                        issues.append(
                            Issue("cover_component_role", "cover contains content components", slide_id=slide.slide_id)
                        )
                    for field, match in validate_cover_text(dict(slide.cover_fields) if index == 0 else {}):
                        issues.append(
                            Issue(
                                "cover_kpi_text",
                                f"cover field {field} contains KPI or list text: {match}",
                                slide_id=slide.slide_id,
                            )
                        )
                    if slide.role != "closing" or slide.title_line_count > 0:
                        expected_title_floor = (
                            brand.type_roles["cover-title"]
                            if slide.role == "cover"
                            else brand.type_roles["page-title"]
                        )
                        if slide.title_font_size < expected_title_floor:
                            issues.append(
                                Issue(
                                    "title_type_floor",
                                    "slide title is below its type floor",
                                    slide_id=slide.slide_id,
                                )
                            )
                    if slide.title_line_count > 2:
                        issues.append(
                            Issue("title_line_overflow", "slide title exceeds two lines", slide_id=slide.slide_id)
                        )
                    if not slide.title_balanced:
                        issues.append(
                            Issue("title_orphan_line", "slide title has an underused final line", slide_id=slide.slide_id)
                        )
                    type_issue_codes = {
                        "body": "body_type_floor",
                        "heading": "heading_type_floor",
                        "label": "label_type_floor",
                        "subtitle": "subtitle_type_floor",
                        "caption": "caption_type_floor",
                        "legal": "legal_type_floor",
                        "footer": "footer_type_floor",
                    }
                    for role, sizes in slide.type_role_sizes:
                        if role in {"cover-title", "page-title"} or not sizes:
                            continue
                        expected = brand.type_roles.get(role)
                        if expected is None:
                            issues.append(
                                Issue(
                                    "type_role_unknown",
                                    f"unknown computed type role: {role}",
                                    slide_id=slide.slide_id,
                                )
                            )
                        elif min(sizes) < expected:
                            issues.append(
                                Issue(
                                    type_issue_codes.get(role, "type_role_floor"),
                                    f"{role} text is below {expected}px",
                                    slide_id=slide.slide_id,
                                )
                            )
                    first_font = slide.computed_font_family.split(",", 1)[0].strip().strip("'\"")
                    if first_font != brand.font_stack[0]:
                        issues.append(
                            Issue("font_stack_order", "computed slide font must start with Microsoft YaHei", slide_id=slide.slide_id)
                        )
                    for measurement in slide.state_measurements:
                        if measurement["overflow"]:
                            issues.append(
                                Issue(
                                    "browser_overflow",
                                    "slide content overflows its geometry",
                                    slide_id=slide.slide_id,
                                    details={
                                        "state": measurement["state"],
                                        "viewport": measurement["viewport"],
                                    },
                                )
                            )
                    for collision in slide.collisions:
                        collision_kind = str(
                            collision.get("kind", "content_element_overlap")
                        )
                        selectors = collision.get("selectors", ())
                        issues.append(
                            Issue(
                                collision_kind,
                                "rendered regions overlap: "
                                + " <> ".join(str(value) for value in selectors),
                                slide_id=slide.slide_id,
                                details=dict(collision),
                            )
                        )
                    for widow in slide.cjk_heading_widows:
                        issues.append(
                            Issue(
                                "cjk_heading_widow",
                                "heading leaves one CJK character on its final line",
                                slide_id=slide.slide_id,
                                details={
                                    "selector": str(widow.get("selector", "")),
                                    "text": str(widow.get("text", "")),
                                    "last_line": str(widow.get("lastLine", "")),
                                    "line_count": int(widow.get("lineCount", 0)),
                                },
                            )
                        )
                    for asset in slide.oversized_assets:
                        issues.append(
                            Issue(
                                "oversized_rendered_asset",
                                "source image pixel area exceeds rendered area by more than 16x",
                                severity="warning",
                                slide_id=slide.slide_id,
                                details={
                                    "selector": str(asset.get("selector", "")),
                                    "source": str(asset.get("source", "")),
                                    "natural": dict(asset.get("natural", {})),
                                    "rendered": dict(asset.get("rendered", {})),
                                    "pixel_ratio": float(
                                        asset.get("pixelRatio", 0.0)
                                    ),
                                },
                            )
                        )
                    for detail in slide.text_paint_overflow:
                        issues.append(
                            Issue(
                                "text_paint_overflow",
                                f"text paint leaves or is clipped by its semantic boundary: {detail}",
                                slide_id=slide.slide_id,
                            )
                        )
                    for detail in slide.text_paint_overlaps:
                        issues.append(
                            Issue(
                                "text_paint_overlap",
                                f"semantic text paint overlaps: {detail}",
                                slide_id=slide.slide_id,
                            )
                        )
                    if any(
                        line_count != 1
                        for line_count in slide.metric_value_line_counts
                    ):
                        issues.append(
                            Issue(
                                "metric_value_wrap",
                                "metric values must remain on one line",
                                slide_id=slide.slide_id,
                            )
                        )
                    if slide.measurement_limit_exceeded:
                        issues.append(
                            Issue(
                                "qa_measurement_limit",
                                "slide exceeds the 500 semantic text node measurement limit",
                                slide_id=slide.slide_id,
                            )
                        )
                    for measurement in slide.state_measurements:
                        if measurement["safe_area_violation"]:
                            issues.append(
                                Issue(
                                    "safe_area_violation",
                                    "component leaves the slide safe area",
                                    slide_id=slide.slide_id,
                                    details={
                                        "state": measurement["state"],
                                        "viewport": measurement["viewport"],
                                    },
                                )
                            )
                    if any(
                        violation.startswith("text:")
                        for violation in slide.dark_surface_violations
                    ):
                        issues.append(
                            Issue(
                                "dark_surface_contrast",
                                "dark surface contains non-white computed text",
                                slide_id=slide.slide_id,
                            )
                        )
                    if any(
                        violation.startswith("icon:")
                        for violation in slide.dark_surface_violations
                    ):
                        issues.append(
                            Issue(
                                "dark_surface_icon_variant",
                                "dark surface contains a non-dark icon variant",
                                slide_id=slide.slide_id,
                            )
                        )
                    if slide.role == "content" and slide.occupancy < threshold:
                        issues.append(
                            Issue(
                                "occupancy_underuse",
                                f"content occupancy {slide.occupancy:.1%} is below {threshold:.1%}",
                                slide_id=slide.slide_id,
                            )
                        )
                    stretched_policy = _STRETCHED_SURFACE_DENSITY_POLICY
                    if (
                        slide.role == "content"
                        and set(slide.component_roles).intersection(
                            stretched_policy["component_roles"]
                        )
                        and slide.occupancy
                        >= stretched_policy["surface_occupancy_min"]
                        and slide.semantic_occupancy
                        <= stretched_policy["semantic_occupancy_max"]
                        and slide.surface_to_semantic_ratio
                        >= stretched_policy["surface_to_semantic_ratio_min"]
                    ):
                        issues.append(
                            Issue(
                                "stretched_surface_density",
                                "large component surfaces contain too little measured semantic content",
                                severity="warning",
                                slide_id=slide.slide_id,
                                details={
                                    "state": "normal",
                                    "viewport": f"{width}x{height}",
                                    "surface_occupancy": slide.occupancy,
                                    "semantic_occupancy": slide.semantic_occupancy,
                                    "surface_to_semantic_ratio": (
                                        slide.surface_to_semantic_ratio
                                    ),
                                    "policy_version": stretched_policy[
                                        "version"
                                    ],
                                    "thresholds": {
                                        "surface_occupancy_min": (
                                            stretched_policy[
                                                "surface_occupancy_min"
                                            ]
                                        ),
                                        "semantic_occupancy_max": (
                                            stretched_policy[
                                                "semantic_occupancy_max"
                                            ]
                                        ),
                                        "surface_to_semantic_ratio_min": (
                                            stretched_policy[
                                                "surface_to_semantic_ratio_min"
                                            ]
                                        ),
                                    },
                                },
                            )
                        )
                    if slide.empty_grid_slots:
                        issues.append(
                            Issue("empty_grid_slot", "content grid has an empty slot", slide_id=slide.slide_id)
                        )
                viewport_results.append(
                    BrowserViewportResult(width, height, tuple(slides), viewport_runtime)
                )
                context.close()
            runtime = _aggregate_runtimes(runtimes)
            browser.close()
    except Exception as exc:
        issues.append(Issue("browser_runner_error", f"browser QA failed: {exc}"))

    result = BrowserQAReport(
        report=ValidationReport(tuple(issues)),
        viewports=tuple(viewport_results),
        runtime=runtime,
        screenshots=tuple(screenshot_paths),
        origin=origin,
        occupancy_threshold=threshold,
        report_path=str(final_report_path or ""),
        evidence=evidence,
    )
    if final_report_path:
        write_json_atomic(final_report_path, result.to_dict())
    return result
