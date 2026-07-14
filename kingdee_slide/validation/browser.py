from __future__ import annotations

import io
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from PIL import Image, ImageStat

from kingdee_slide.brand.contract import KINGDEE_BRAND
from kingdee_slide.io import write_json_atomic

from .density import load_density_policy
from .issues import Issue, ValidationReport


INSTALL_COMMAND = "python3 -m playwright install chromium"
DEFAULT_VIEWPORTS = ((1280, 720), (1440, 900), (1920, 1080), (390, 844))


@dataclass
class BrowserSlideResult:
    slide_id: str
    role: str
    title_line_count: int
    title_font_size: float
    body_font_sizes: tuple[float, ...]
    component_roles: tuple[str, ...]
    overflow: bool
    overlap: bool
    safe_area_violation: bool
    framed_in_viewport: bool
    title_balanced: bool
    occupancy: float
    empty_grid_slots: int
    nonblank_pixels: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "slide_id": self.slide_id,
            "role": self.role,
            "title_line_count": self.title_line_count,
            "title_font_size": self.title_font_size,
            "body_font_sizes": list(self.body_font_sizes),
            "component_roles": list(self.component_roles),
            "overflow": self.overflow,
            "overlap": self.overlap,
            "safe_area_violation": self.safe_area_violation,
            "framed_in_viewport": self.framed_in_viewport,
            "title_balanced": self.title_balanced,
            "occupancy": self.occupancy,
            "empty_grid_slots": self.empty_grid_slots,
            "nonblank_pixels": self.nonblank_pixels,
        }


@dataclass(frozen=True)
class BrowserViewportResult:
    width: int
    height: int
    slides: tuple[BrowserSlideResult, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "width": self.width,
            "height": self.height,
            "slides": [slide.to_dict() for slide in self.slides],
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
        }


MEASURE_SLIDE_JS = r"""
(index) => {
  const slides = [...document.querySelectorAll('section.slide')];
  if (window.kingdee?.slides?.show) window.kingdee.slides.show(index);
  else slides.forEach((slide, position) => slide.classList.toggle('active', position === index));
  const slide = slides[index];
  const slideRect = slide.getBoundingClientRect();
  const content = slide.querySelector('.content-area');
  const components = [...slide.querySelectorAll('[data-component-role]')];
  const componentRoles = components.map((node) => node.dataset.componentRole || '');
  const title = slide.querySelector('.cover-title, .page-title, .section-title, .closing-title');
  let titleLines = 0;
  let titleFont = 0;
  let titleBalanced = true;
  if (title) {
    const style = getComputedStyle(title);
    titleFont = parseFloat(style.fontSize) || 0;
    const lineHeight = parseFloat(style.lineHeight) || titleFont * 1.2;
    const canvasScale = slideRect.width / Math.max(1, slide.offsetWidth);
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
      if (
        childRect.left < rect.left - 1 || childRect.top < rect.top - 1 ||
        childRect.right > rect.right + 1 || childRect.bottom > rect.bottom + 1
      ) overflow = true;
    }
  }
  const regions = [...slide.querySelectorAll('.brand-logo, .page-title, .content-area, .page-footer, .cover-content, .cover-confidentiality, .section-content, .closing-content')]
    .filter((node) => getComputedStyle(node).visibility !== 'hidden');
  const overlap = regions.some((left, leftIndex) => regions.slice(leftIndex + 1).some((right) => {
    if (left.contains(right) || right.contains(left)) return false;
    const a = left.getBoundingClientRect(); const b = right.getBoundingClientRect();
    return Math.min(a.right, b.right) - Math.max(a.left, b.left) > 2 && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 2;
  }));
  let occupancy = 1;
  let emptyGridSlots = 0;
  if (content) {
    const contentRect = content.getBoundingClientRect();
    const area = Math.max(1, contentRect.width * contentRect.height);
    const used = components.reduce((sum, node) => {
      const rect = node.getBoundingClientRect();
      const width = Math.max(0, Math.min(rect.right, contentRect.right) - Math.max(rect.left, contentRect.left));
      const height = Math.max(0, Math.min(rect.bottom, contentRect.bottom) - Math.max(rect.top, contentRect.top));
      return sum + width * height;
    }, 0);
    occupancy = Math.min(1, used / area);
    const columns = getComputedStyle(content).gridTemplateColumns.split(/\s+/).filter(Boolean).length || 1;
    if (columns > 1 && components.length) {
      emptyGridSlots = (columns - (components.length % columns)) % columns;
    }
  }
  const visible = getComputedStyle(slide).visibility !== 'hidden' && slideRect.width > 0 && slideRect.height > 0;
  const framed = slideRect.left >= -1 && slideRect.top >= -1 && slideRect.right <= innerWidth + 1 && slideRect.bottom <= innerHeight + 1;
  return {
    slideId: slide.id,
    role: slide.dataset.role || '',
    titleLineCount: titleLines,
    titleFontSize: titleFont,
    bodyFontSizes,
    componentRoles,
    overflow,
    overlap,
    safeAreaViolation,
    occupancy,
    emptyGridSlots,
    visible,
    framed,
    titleBalanced,
    rect: {x: slideRect.x, y: slideRect.y, width: slideRect.width, height: slideRect.height},
    textLength: slide.innerText.trim().length
  };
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


def _runtime_checks(browser: Any, origin: str, viewport: tuple[int, int]) -> BrowserRuntimeResult:
    width, height = viewport
    context = browser.new_context(viewport={"width": width, "height": height})
    page = context.new_page()
    page.goto(origin)
    _wait_for_stable_page(page)
    first_visible = bool(
        page.evaluate(
            "() => { const s=document.querySelector('.slide.active'); if(!s) return false; const r=s.getBoundingClientRect(); return getComputedStyle(s).visibility !== 'hidden' && r.width > 0 && r.height > 0 && s.innerText.trim().length > 0; }"
        )
    )
    animation_visible = first_visible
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

    page.evaluate("() => window.kingdee.present.enter()")
    api_enter = page.evaluate("() => document.body.classList.contains('presenting')")
    page.evaluate("() => window.kingdee.present.exit()")
    api_exit = not page.evaluate("() => document.body.classList.contains('presenting')")

    page.evaluate(
        "() => document.dispatchEvent(new KeyboardEvent('keydown', {key: 'F5', bubbles: true, cancelable: true}))"
    )
    f5_mapping = page.evaluate("() => document.body.classList.contains('presenting')")
    page.keyboard.press("Escape")
    escape_exit = not page.evaluate("() => document.body.classList.contains('presenting')")

    page.evaluate("() => document.querySelector('[data-action=edit]').click()")
    edit_on = page.evaluate(
        "() => document.body.classList.contains('editing') && [...document.querySelectorAll('.editable')].every(node => node.getAttribute('contenteditable') === 'true')"
    )
    page.evaluate("() => document.querySelector('[data-action=edit]').click()")
    edit_off = not page.evaluate("() => document.body.classList.contains('editing')")
    context.close()

    no_js_context = browser.new_context(
        viewport={"width": width, "height": height}, java_script_enabled=False
    )
    no_js_page = no_js_context.new_page()
    no_js_page.goto(origin)
    no_js_page.wait_for_load_state("load")
    no_js_visible = bool(
        no_js_page.evaluate(
            "() => { const s=document.querySelector('.slide.active'); if(!s) return false; const r=s.getBoundingClientRect(); return getComputedStyle(s).visibility !== 'hidden' && r.width > 0 && r.height > 0 && s.innerText.trim().length > 0; }"
        )
    )
    no_js_context.close()
    return BrowserRuntimeResult(
        first_slide_visible=first_visible,
        arrow_navigation=bool(arrow),
        previous_navigation=bool(previous),
        home_end_navigation=bool(at_end and at_home),
        present_api_enter_exit=bool(api_enter and api_exit),
        f5_mapping=bool(f5_mapping),
        escape_exit=bool(escape_exit),
        edit_toggle=bool(edit_on and edit_off),
        javascript_disabled_visible=no_js_visible,
        animation_enabled_visible=animation_visible,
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
    if not artifact.is_file():
        result = BrowserQAReport(
            ValidationReport((Issue("artifact_missing", f"HTML artifact not found: {artifact}"),)),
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
    origin = artifact.as_uri()
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            runtime = _runtime_checks(browser, origin, requested_viewports[0])
            issues.extend(_runtime_issues(runtime))
            for width, height in requested_viewports:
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
                    measured = page.evaluate(MEASURE_SLIDE_JS, index)
                    page.evaluate(
                        "() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))"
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
                        component_roles=tuple(str(value) for value in measured["componentRoles"]),
                        overflow=bool(measured["overflow"]),
                        overlap=bool(measured["overlap"]),
                        safe_area_violation=bool(measured["safeAreaViolation"]),
                        framed_in_viewport=bool(measured["framed"]),
                        title_balanced=bool(measured["titleBalanced"]),
                        occupancy=round(float(measured["occupancy"]), 4),
                        empty_grid_slots=int(measured["emptyGridSlots"]),
                        nonblank_pixels=nonblank,
                    )
                    slides.append(slide)
                    if not measured["visible"] or not measured["textLength"]:
                        issues.append(
                            Issue("slide_invisible", "active slide is not meaningfully visible", slide_id=slide.slide_id)
                        )
                    if not slide.framed_in_viewport:
                        issues.append(
                            Issue("viewport_framing", "scaled slide is outside the viewport", slide_id=slide.slide_id)
                        )
                    if not nonblank:
                        issues.append(
                            Issue("blank_pixels", "slide screenshot is blank", slide_id=slide.slide_id)
                        )
                    if slide.role == "cover" and slide.component_roles:
                        issues.append(
                            Issue("cover_component_role", "cover contains content components", slide_id=slide.slide_id)
                        )
                    if slide.title_line_count > 2:
                        issues.append(
                            Issue("title_line_overflow", "slide title exceeds two lines", slide_id=slide.slide_id)
                        )
                    if not slide.title_balanced:
                        issues.append(
                            Issue("title_orphan_line", "slide title has an underused final line", slide_id=slide.slide_id)
                        )
                    if slide.body_font_sizes and min(slide.body_font_sizes) < KINGDEE_BRAND.type_scale["body_min"]:
                        issues.append(
                            Issue("body_type_floor", "content body text is below 18px", slide_id=slide.slide_id)
                        )
                    if slide.overflow:
                        issues.append(
                            Issue("browser_overflow", "slide content overflows its geometry", slide_id=slide.slide_id)
                        )
                    if slide.overlap:
                        issues.append(
                            Issue("element_overlap", "title, logo, content, or footer regions overlap", slide_id=slide.slide_id)
                        )
                    if slide.safe_area_violation:
                        issues.append(
                            Issue("safe_area_violation", "component leaves the slide safe area", slide_id=slide.slide_id)
                        )
                    if slide.role == "content" and slide.occupancy < threshold:
                        issues.append(
                            Issue(
                                "occupancy_underuse",
                                f"content occupancy {slide.occupancy:.1%} is below {threshold:.1%}",
                                slide_id=slide.slide_id,
                            )
                        )
                    if slide.empty_grid_slots:
                        issues.append(
                            Issue("empty_grid_slot", "content grid has an empty slot", slide_id=slide.slide_id)
                        )
                viewport_results.append(BrowserViewportResult(width, height, tuple(slides)))
                context.close()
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
    )
    if final_report_path:
        write_json_atomic(final_report_path, result.to_dict())
    return result
