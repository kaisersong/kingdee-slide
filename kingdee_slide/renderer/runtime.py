RUNTIME_JS = r"""
class SlidePresentation {
  constructor() {
    this.slides = [...document.querySelectorAll('.slide')];
    this.index = 0;
    this.counter = document.querySelector('[data-counter]');
    this.progress = document.querySelector('[data-progress]');
    this.fit = this.fit.bind(this);
    window.addEventListener('resize', this.fit);
    document.addEventListener('keydown', (event) => this.onKey(event));
    document.querySelector('[data-action="previous"]').addEventListener('click', () => this.show(this.index - 1));
    document.querySelector('[data-action="next"]').addEventListener('click', () => this.show(this.index + 1));
    this.fit();
    this.show(0);
  }
  fit() {
    const scale = Math.min(window.innerWidth / 1280, window.innerHeight / 720);
    document.documentElement.style.setProperty('--deck-scale', String(scale));
  }
  show(index) {
    this.index = Math.max(0, Math.min(index, this.slides.length - 1));
    this.slides.forEach((slide, position) => {
      const active = position === this.index;
      slide.classList.toggle('active', active);
      slide.setAttribute('aria-hidden', active ? 'false' : 'true');
    });
    this.counter.textContent = `${this.index + 1} / ${this.slides.length}`;
    this.progress.style.width = `${((this.index + 1) / this.slides.length) * 100}%`;
  }
  onKey(event) {
    if (event.key === 'F5') { event.preventDefault(); window.kingdee.present.enter(); return; }
    if (event.key === 'Escape') { window.kingdee.present.exit(); return; }
    if (['ArrowRight', 'ArrowDown', 'PageDown', ' '].includes(event.key)) { event.preventDefault(); this.show(this.index + 1); }
    if (['ArrowLeft', 'ArrowUp', 'PageUp'].includes(event.key)) { event.preventDefault(); this.show(this.index - 1); }
    if (event.key === 'Home') { event.preventDefault(); this.show(0); }
    if (event.key === 'End') { event.preventDefault(); this.show(this.slides.length - 1); }
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 's') { event.preventDefault(); saveFile(); }
  }
}

class PresentMode {
  enter() {
    document.body.classList.add('presenting');
    if (document.documentElement.requestFullscreen) document.documentElement.requestFullscreen().catch(() => {});
  }
  exit() {
    document.body.classList.remove('presenting');
    document.querySelector('.deck-stage').style.removeProperty('transform');
    if (document.fullscreenElement && document.exitFullscreen) document.exitFullscreen().catch(() => {});
  }
}

function toggleEdit() {
  const editing = document.body.classList.toggle('editing');
  document.querySelectorAll('.editable').forEach((node) => node.setAttribute('contenteditable', editing ? 'true' : 'false'));
}

function saveFile() {
  const clone = document.documentElement.cloneNode(true);
  clone.querySelector('body').classList.remove('editing', 'presenting');
  clone.querySelector('.deck-stage').style.removeProperty('transform');
  clone.style.removeProperty('--deck-scale');
  clone.querySelectorAll('[contenteditable]').forEach((node) => node.removeAttribute('contenteditable'));
  clone.querySelectorAll('.slide').forEach((slide, index) => {
    slide.classList.toggle('active', index === 0);
    slide.setAttribute('aria-hidden', index === 0 ? 'false' : 'true');
  });
  const counter = clone.querySelector('[data-counter]');
  if (counter) counter.textContent = `1 / ${clone.querySelectorAll('.slide').length}`;
  const progress = clone.querySelector('[data-progress]');
  if (progress) progress.style.width = `${100 / clone.querySelectorAll('.slide').length}%`;
  const blob = new Blob(['<!doctype html>\n' + clone.outerHTML], {type: 'text/html;charset=utf-8'});
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = (document.body.dataset.deckId || 'kingdee-deck') + '.html';
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

window.kingdee = { present: new PresentMode() };
window.kingdee.slides = new SlidePresentation();
document.querySelector('[data-action="edit"]').addEventListener('click', toggleEdit);
document.querySelector('[data-action="save"]').addEventListener('click', saveFile);
""".strip()
