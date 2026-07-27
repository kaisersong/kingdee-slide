RUNTIME_JS = r"""
function isInteractiveTarget(target) {
  const element = target instanceof Element ? target : null;
  if (!element) return false;
  return Boolean(
    element.closest('input, textarea, select, button') ||
    element.closest('.nav-dots') ||
    element.isContentEditable ||
    element.closest('[contenteditable]:not([contenteditable="false"])')
  );
}

class SlidePresentation {
  constructor() {
    this.slides = [...document.querySelectorAll('.slide')];
    this.index = 0;
    this.counter = document.querySelector('[data-counter]');
    this.presentCounter = document.querySelector('[data-present-counter]');
    this.progress = document.querySelector('[data-progress]');
    this.navDots = document.querySelector('[data-nav-dots]');
    this.viewport = document.querySelector('.deck-viewport');
    this.wheelTotal = 0;
    this.wheelDirection = 0;
    this.wheelArmed = true;
    this.wheelLastNavigation = -Infinity;
    this.wheelRearmTimer = 0;
    this.touchGesture = null;
    this.fit = this.fit.bind(this);
    window.addEventListener('resize', this.fit);
    document.addEventListener('keydown', (event) => this.onKey(event));
    this.viewport.addEventListener('wheel', (event) => this.onWheel(event), {passive: false});
    this.viewport.addEventListener('touchstart', (event) => this.onTouchStart(event), {passive: true});
    this.viewport.addEventListener('touchmove', (event) => this.onTouchMove(event), {passive: false});
    this.viewport.addEventListener('touchend', (event) => this.onTouchEnd(event), {passive: false});
    this.viewport.addEventListener('touchcancel', () => { this.touchGesture = null; });
    this.setupNavDots();
    this.fit();
    this.show(0);
  }
  setupNavDots() {
    this.navDots.replaceChildren();
    this.slides.forEach((slide, position) => {
      const dot = document.createElement('button');
      dot.type = 'button';
      dot.className = 'nav-dot';
      dot.setAttribute('data-slide-index', String(position));
      const title = (
        slide.getAttribute('data-slide-title') ||
        slide.querySelector('.cover-title, .page-title, .section-title, .closing-title, .legal-title')?.textContent ||
        `第 ${position + 1} 页`
      ).trim();
      dot.setAttribute('aria-label', `第 ${position + 1} 页：${title}`);
      dot.addEventListener('click', () => this.show(position));
      this.navDots.appendChild(dot);
    });
  }
  updateNavWindow() {
    const dots = [...this.navDots.querySelectorAll('.nav-dot')];
    this.navDots.querySelectorAll('.nav-ellipsis').forEach((node) => node.remove());
    const visible = new Set();
    const navWidth = Math.min(316, Math.max(0, window.innerWidth - 224));
    const requiredWidth = (positions) => {
      const ordered = [...positions].sort((left, right) => left - right);
      const gaps = ordered.slice(0, -1).filter(
        (position, orderedIndex) => ordered[orderedIndex + 1] - position > 1
      ).length;
      return positions.size * 28 + gaps * 18;
    };
    const windowAtRadius = (radius) => {
      const candidate = new Set([0, dots.length - 1]);
      for (
        let position = this.index - radius;
        position <= this.index + radius;
        position += 1
      ) {
        if (position >= 0 && position < dots.length) candidate.add(position);
      }
      return candidate;
    };
    if (dots.length <= 12 && dots.length * 28 <= navWidth) {
      dots.forEach((_, position) => visible.add(position));
    } else {
      for (let radius = 2; radius >= 0; radius -= 1) {
        const candidate = windowAtRadius(radius);
        if (requiredWidth(candidate) <= navWidth) {
          candidate.forEach((position) => visible.add(position));
          break;
        }
      }
      if (!visible.size) visible.add(this.index);
    }
    dots.forEach((dot, position) => {
      const shown = visible.has(position);
      dot.hidden = !shown;
      dot.tabIndex = shown ? 0 : -1;
    });
    const ordered = [...visible].sort((left, right) => left - right);
    ordered.slice(0, -1).forEach((position, orderedIndex) => {
      if (ordered[orderedIndex + 1] - position <= 1) return;
      const ellipsis = document.createElement('span');
      ellipsis.className = 'nav-ellipsis';
      ellipsis.setAttribute('aria-hidden', 'true');
      ellipsis.textContent = '…';
      dots[position].after(ellipsis);
    });
  }
  fit() {
    const scale = Math.min(window.innerWidth / 1280, window.innerHeight / 720);
    document.documentElement.style.setProperty('--deck-scale', String(scale));
    this.updateNavWindow();
  }
  show(index) {
    this.index = Math.max(0, Math.min(index, this.slides.length - 1));
    this.slides.forEach((slide, position) => {
      const active = position === this.index;
      slide.classList.toggle('active', active);
      slide.setAttribute('aria-hidden', active ? 'false' : 'true');
    });
    this.counter.textContent = `${this.index + 1} / ${this.slides.length}`;
    this.presentCounter.textContent = `${this.index + 1} / ${this.slides.length}`;
    this.progress.style.width = `${((this.index + 1) / this.slides.length) * 100}%`;
    this.navDots.querySelectorAll('.nav-dot').forEach((dot, position) => {
      if (position === this.index) dot.setAttribute('aria-current', 'page');
      else dot.removeAttribute('aria-current');
    });
    this.updateNavWindow();
    const focused = document.activeElement;
    if (focused?.classList?.contains('nav-dot') && focused.hidden) {
      this.navDots.querySelector(`.nav-dot[data-slide-index="${this.index}"]`)?.focus();
    }
  }
  navigationBlocked(event) {
    return document.body.classList.contains('editing') || isInteractiveTarget(event.target);
  }
  normalizeWheelDelta(event) {
    if (event.deltaMode === 1) return event.deltaY * 40;
    if (event.deltaMode === 2) return event.deltaY * window.innerHeight;
    return event.deltaY;
  }
  scheduleWheelRearm() {
    clearTimeout(this.wheelRearmTimer);
    this.wheelRearmTimer = setTimeout(() => {
      const remaining = 500 - (performance.now() - this.wheelLastNavigation);
      if (remaining > 0) {
        this.wheelRearmTimer = setTimeout(() => this.rearmWheel(), remaining);
      } else {
        this.rearmWheel();
      }
    }, 180);
  }
  rearmWheel() {
    this.wheelArmed = true;
    this.wheelTotal = 0;
    this.wheelDirection = 0;
  }
  onWheel(event) {
    if (event.ctrlKey) return;
    if (this.navigationBlocked(event)) return;
    event.preventDefault();
    this.scheduleWheelRearm();
    if (!this.wheelArmed) return;
    const delta = this.normalizeWheelDelta(event);
    if (!delta) return;
    const direction = Math.sign(delta);
    if (this.wheelDirection && direction !== this.wheelDirection) this.wheelTotal = 0;
    this.wheelDirection = direction;
    this.wheelTotal += delta;
    if (Math.abs(this.wheelTotal) < 80) return;
    this.show(this.index + direction);
    this.wheelArmed = false;
    this.wheelLastNavigation = performance.now();
    this.wheelTotal = 0;
    this.wheelDirection = 0;
  }
  onTouchStart(event) {
    if (this.navigationBlocked(event)) { this.touchGesture = null; return; }
    if (event.touches.length !== 1) {
      if (this.touchGesture) this.touchGesture.cancelled = true;
      return;
    }
    const touch = event.touches[0];
    this.touchGesture = {
      identifier: touch.identifier,
      x: touch.clientX,
      y: touch.clientY,
      cancelled: false
    };
  }
  onTouchMove(event) {
    if (!this.touchGesture || this.navigationBlocked(event)) return;
    event.preventDefault();
    if (event.touches.length !== 1) this.touchGesture.cancelled = true;
  }
  onTouchEnd(event) {
    const gesture = this.touchGesture;
    if (!gesture || this.navigationBlocked(event)) return;
    if (gesture.cancelled) {
      event.preventDefault();
      if (event.touches.length === 0) this.touchGesture = null;
      return;
    }
    this.touchGesture = null;
    const touch = [...event.changedTouches].find((item) => item.identifier === gesture.identifier);
    if (!touch) return;
    event.preventDefault();
    const deltaX = touch.clientX - gesture.x;
    const deltaY = touch.clientY - gesture.y;
    const horizontal = Math.abs(deltaX) > Math.abs(deltaY);
    const primary = horizontal ? deltaX : deltaY;
    if (Math.abs(primary) < 56) return;
    this.show(this.index + (primary < 0 ? 1 : -1));
  }
  onKey(event) {
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 's') { event.preventDefault(); saveFile(); return; }
    if (event.key === 'F5') { event.preventDefault(); window.kingdee.present.enter(); return; }
    if (event.key === 'Escape') { window.kingdee.present.exit(); return; }
    if (event.key.toLowerCase() === 'e' && !document.body.classList.contains('presenting') && !isInteractiveTarget(event.target)) { event.preventDefault(); toggleEdit(); return; }
    if (this.navigationBlocked(event)) return;
    if (['ArrowRight', 'ArrowDown', 'PageDown', ' '].includes(event.key)) { event.preventDefault(); this.show(this.index + 1); }
    if (['ArrowLeft', 'ArrowUp', 'PageUp'].includes(event.key)) { event.preventDefault(); this.show(this.index - 1); }
    if (event.key === 'Home') { event.preventDefault(); this.show(0); }
    if (event.key === 'End') { event.preventDefault(); this.show(this.slides.length - 1); }
  }
}

class PresentMode {
  constructor() {
    this.hideTimer = 0;
  }
  enter() {
    document.body.classList.add('presenting');
    if (document.documentElement.requestFullscreen) document.documentElement.requestFullscreen().catch(() => {});
  }
  revealControls() {
    if (!document.body.classList.contains('presenting')) return;
    clearTimeout(this.hideTimer);
    document.body.classList.add('present-controls-visible');
    this.hideTimer = setTimeout(() => {
      document.body.classList.remove('present-controls-visible');
    }, 2000);
  }
  exit() {
    clearTimeout(this.hideTimer);
    document.body.classList.remove('presenting', 'present-controls-visible');
    document.querySelector('.deck-stage').style.removeProperty('transform');
    if (document.fullscreenElement && document.exitFullscreen) document.exitFullscreen().catch(() => {});
  }
}

function toggleEdit() {
  const editing = document.body.classList.toggle('editing');
  document.querySelectorAll('.editable').forEach((node) => node.setAttribute('contenteditable', editing ? 'true' : 'false'));
  const toggle = document.querySelector('[data-action="edit"]');
  toggle.classList.toggle('active', editing);
  toggle.setAttribute('aria-pressed', editing ? 'true' : 'false');
  toggle.setAttribute('aria-label', editing ? '完成编辑' : '编辑');
  toggle.setAttribute('title', editing ? '完成编辑' : '编辑');
  toggle.textContent = editing ? '✓' : '✎';
  if (!editing) document.activeElement?.blur();
}

function setupEditorChrome() {
  const toggle = document.querySelector('[data-action="edit"]');
  toggle.addEventListener('click', toggleEdit);
}

function saveFile() {
  if (document.body.hasAttribute('data-media-manifest')) return false;
  const clone = document.documentElement.cloneNode(true);
  const clonedBody = clone.querySelector('body');
  clonedBody.classList.remove('editing', 'presenting', 'present-controls-visible');
  clonedBody.dataset.editorState = 'validation-required';
  clonedBody.dataset.sourceTraceStatus = 'unverified';
  clonedBody.removeAttribute('data-deck-sha256');
  clonedBody.setAttribute('data-source-trace-coverage', 'partial');
  clonedBody.setAttribute('data-source-fact-assurance', 'unverified');
  clone.querySelector('.deck-stage').style.removeProperty('transform');
  clone.style.removeProperty('--deck-scale');
  clone.querySelectorAll('[contenteditable]').forEach((node) => node.removeAttribute('contenteditable'));
  clone.querySelectorAll('.slide').forEach((slide, index) => {
    slide.classList.toggle('active', index === 0);
    slide.setAttribute('aria-hidden', index === 0 ? 'false' : 'true');
  });
  const counter = clone.querySelector('[data-counter]');
  if (counter) counter.textContent = `1 / ${clone.querySelectorAll('.slide').length}`;
  const presentCounter = clone.querySelector('[data-present-counter]');
  if (presentCounter) presentCounter.textContent = `1 / ${clone.querySelectorAll('.slide').length}`;
  const progress = clone.querySelector('[data-progress]');
  if (progress) progress.style.width = `${100 / clone.querySelectorAll('.slide').length}%`;
  clone.querySelectorAll('.nav-dot').forEach((dot, index) => {
    if (index === 0) dot.setAttribute('aria-current', 'page');
    else dot.removeAttribute('aria-current');
  });
  clone.querySelectorAll('.nav-ellipsis').forEach((node) => node.remove());
  const editToggle = clone.querySelector('[data-action="edit"]');
  if (editToggle) {
    editToggle.classList.remove('active');
    editToggle.setAttribute('aria-pressed', 'false');
    editToggle.setAttribute('aria-label', '编辑');
    editToggle.setAttribute('title', '编辑');
    editToggle.textContent = '✎';
  }
  const blob = new Blob(['<!doctype html>\n' + clone.outerHTML], {type: 'text/html;charset=utf-8'});
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = (document.body.dataset.deckId || 'kingdee-deck') + '.html';
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  return true;
}

window.kingdee = { present: new PresentMode() };
window.kingdee.slides = new SlidePresentation();
setupEditorChrome();
document.querySelector('[data-action="save"]').addEventListener('click', saveFile);
document.querySelector('[data-action="present"]').addEventListener('click', () => window.kingdee.present.enter());
document.querySelector('[data-action="present-exit"]').addEventListener('click', (event) => {
  event.stopPropagation();
  window.kingdee.present.exit();
});
document.addEventListener('pointerdown', (event) => {
  if (document.body.classList.contains('presenting') && !event.target.closest('#present-exit')) {
    window.kingdee.present.revealControls();
  }
});
""".strip()
