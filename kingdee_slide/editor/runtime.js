/*
 * Kingdee structured-editor runtime.
 *
 * Read-only core: navigates slides and reports integrity status. Never
 * contacts a network, never uses eval/dynamic script injection.
 *
 * Task 6B write transaction (Phase 1A only): direct text edits to the
 * same fields already exposed as `[data-kd-binding][data-kd-policy]`
 * (slide title/subtitle, cover metadata, statement/bullet-list/info-cards
 * text) -- excluding agenda slides, locked/derived nodes, and anything
 * outside the Phase 1A registry, which are never made editable. The
 * first real edit immediately downgrades `data-editor-state` and clears
 * the three cryptographic hash attributes -- this runtime never claims
 * to (re-)verify a document. Saving downloads a new file; it never
 * claims an in-place, re-certified overwrite. All write entry points
 * (edit toggle, save, undo/redo) are unavailable outright whenever
 * `data-editor-state="integrity-error"`.
 */
(function () {
  'use strict';

  function isInteractiveTarget(target) {
    var element = target instanceof Element ? target : null;
    if (!element) return false;
    if (element.closest('.nav-dot')) return true;
    var editable = element.closest('[contenteditable="true"]');
    return Boolean(editable);
  }

  /* ---------------------------------------------------------------------
   * Canonical JSON + SHA-256, mirroring kingdee_slide.canonical_json so a
   * document that has not been tampered with hashes identically in the
   * browser and in the Python generator.
   * ------------------------------------------------------------------- */

  var MAX_SAFE_INTEGER = Number.MAX_SAFE_INTEGER;

  function normalizeString(value) {
    return value.replace(/\r\n/g, '\n').replace(/\r/g, '\n').normalize('NFC');
  }

  function normalizeJson(value) {
    if (value === null || typeof value === 'boolean') return value;
    if (typeof value === 'string') return normalizeString(value);
    if (typeof value === 'number') {
      if (!Number.isFinite(value)) {
        throw new Error('number must be finite');
      }
      if (Number.isInteger(value) && Math.abs(value) > MAX_SAFE_INTEGER) {
        throw new Error('integer exceeds safe range');
      }
      return value;
    }
    if (Array.isArray(value)) {
      return value.map(normalizeJson);
    }
    if (typeof value === 'object') {
      var normalized = {};
      var keys = Object.keys(value);
      for (var index = 0; index < keys.length; index += 1) {
        var key = normalizeString(keys[index]);
        normalized[key] = normalizeJson(value[keys[index]]);
      }
      return normalized;
    }
    throw new Error('non-JSON type');
  }

  function floatToEcmaScript(value) {
    /* JS's own String() conversion for finite numbers already implements
     * the ECMAScript Number::toString algorithm that the Python side
     * (`_float_to_ecmascript`) was written to replicate, so this is a
     * thin, explicit wrapper rather than a from-scratch port. */
    if (value === 0) return Object.is(value, -0) ? '0' : '0';
    return String(value);
  }

  function serializeNormalized(value) {
    if (value === null) return 'null';
    if (value === true) return 'true';
    if (value === false) return 'false';
    if (typeof value === 'string') return JSON.stringify(value);
    if (typeof value === 'number') {
      return Number.isInteger(value) ? String(value) : floatToEcmaScript(value);
    }
    if (Array.isArray(value)) {
      return '[' + value.map(serializeNormalized).join(',') + ']';
    }
    if (typeof value === 'object') {
      var keys = Object.keys(value).sort();
      var entries = keys.map(function (key) {
        return JSON.stringify(key) + ':' + serializeNormalized(value[key]);
      });
      return '{' + entries.join(',') + '}';
    }
    throw new Error('unexpected normalized JSON type');
  }

  function canonicalJsonBytes(value) {
    var normalized = normalizeJson(value);
    if (typeof normalized !== 'object' || normalized === null || Array.isArray(normalized)) {
      throw new Error('canonical JSON root must be an object');
    }
    return new TextEncoder().encode(serializeNormalized(normalized));
  }

  function sha256Hex(bytes) {
    return crypto.subtle.digest('SHA-256', bytes).then(function (digest) {
      var view = new Uint8Array(digest);
      var hex = '';
      for (var index = 0; index < view.length; index += 1) {
        hex += view[index].toString(16).padStart(2, '0');
      }
      return hex;
    });
  }

  function canonicalSha256(value) {
    return sha256Hex(canonicalJsonBytes(value)).then(function (hex) {
      return 'sha256:' + hex;
    });
  }

  /* ---------------------------------------------------------------------
   * Static snapshot extraction, mirroring
   * kingdee_slide.editor.reconcile.snapshot_from_html's slide/component/
   * binding/derived/locked/attributes shape for the subset that a
   * compliant renderer always produces. This function only reads the DOM;
   * it never mutates it.
   * ------------------------------------------------------------------- */

  var CONTRACT_ATTRIBUTE_ORDER = [
    'id', 'data-role', 'data-layout', 'data-surface',
    'data-component-id', 'data-component-role',
    'data-type-role', 'data-cover-field',
    'data-kd-binding', 'data-kd-derived-from', 'data-kd-policy',
    'role', 'aria-label',
  ];

  function componentNodes(section) {
    return Array.prototype.slice.call(
      section.querySelectorAll('[data-component-role]')
    );
  }

  function bindingValue(node, path, policyRef) {
    var raw;
    if (node.tagName === 'IMG') {
      raw = node.getAttribute('alt') || '';
    } else if (node.tagName === 'SECTION') {
      raw = node.getAttribute('data-slide-title') || '';
    } else if (node.classList.contains('agenda-list')) {
      raw = Array.prototype.slice.call(
        node.querySelectorAll('.agenda-item .editable')
      ).map(function (item) { return item.textContent; }).join('\n');
    } else {
      raw = node.textContent || '';
    }
    if (path === 'metadata.year' && /^(?:19|20)\d{2}$/.test(raw)) {
      return parseInt(raw, 10);
    }
    if (
      (policyRef === 'bar-chart-data-v1' || policyRef === 'donut-chart-data-v1') &&
      path.endsWith('.value')
    ) {
      try {
        return JSON.parse(raw);
      } catch (error) {
        return raw;
      }
    }
    return raw;
  }

  function decodePairId(value, prefix) {
    var parts = value.split(':');
    if (parts.length !== 3 || parts[0] !== prefix) return null;
    var owner = decodeUrlSafeBase64(parts[1]);
    var key = decodeUrlSafeBase64(parts[2]);
    if (owner === null || key === null) return null;
    return { owner: owner, key: key };
  }

  function decodeUrlSafeBase64(value) {
    try {
      var padded = value.replace(/-/g, '+').replace(/_/g, '/');
      while (padded.length % 4) padded += '=';
      var binary = atob(padded);
      var bytes = new Uint8Array(binary.length);
      for (var index = 0; index < binary.length; index += 1) {
        bytes[index] = binary.charCodeAt(index);
      }
      return new TextDecoder('utf-8', { fatal: true }).decode(bytes);
    } catch (error) {
      return null;
    }
  }

  function pad2(value) {
    return value < 10 ? '0' + value : String(value);
  }

  function pad4(value) {
    var text = String(value);
    while (text.length < 4) text = '0' + text;
    return text;
  }

  function extractSnapshot() {
    var sections = Array.prototype.slice.call(
      document.querySelectorAll('section.slide')
    );
    var slides = sections.map(function (section, sectionIndex) {
      var slidePosition = sectionIndex + 1;
      var components = componentNodes(section).map(function (node) {
        return {
          id: node.getAttribute('data-component-id') || '',
          type: node.getAttribute('data-component-role') || '',
        };
      });

      var bindings = Array.prototype.slice.call(
        section.querySelectorAll('[data-kd-binding][data-kd-policy]')
      ).map(function (node) {
        var path = node.getAttribute('data-kd-binding') || '';
        var policyRef = node.getAttribute('data-kd-policy') || '';
        return {
          path: path,
          policyRef: policyRef,
          value: bindingValue(node, path, policyRef),
        };
      });

      var derived = Array.prototype.slice.call(
        section.querySelectorAll(
          '[data-kd-binding][data-kd-derived-from]:not([data-kd-policy])'
        )
      ).map(function (node) {
        return {
          path: node.getAttribute('data-kd-binding') || '',
          derivedFrom: node.getAttribute('data-kd-derived-from') || '',
          value: node.textContent || '',
        };
      });

      var locked = [{ key: 'notes', text: section.getAttribute('data-notes') || '' }];
      Array.prototype.slice.call(
        section.querySelectorAll('[id^="kd-locked:"]')
      ).forEach(function (node) {
        var pair = decodePairId(node.id, 'kd-locked');
        if (!pair || pair.key === 'notes') return;
        locked.push({ key: pair.key, text: node.textContent || '' });
      });

      var attributes = [];
      var domNodes = [section].concat(
        Array.prototype.slice.call(section.querySelectorAll('*'))
      );
      domNodes.forEach(function (node, domIndex) {
        var nodePosition = domIndex + 1;
        var lockedPair = null;
        if ((node.id || '').indexOf('kd-locked:') === 0) {
          lockedPair = decodePairId(node.id, 'kd-locked');
        }
        CONTRACT_ATTRIBUTE_ORDER.forEach(function (attribute) {
          if (!node.hasAttribute(attribute)) return;
          var path;
          if (
            node === section &&
            ['id', 'data-role', 'data-layout', 'data-surface'].indexOf(attribute) !== -1
          ) {
            path = section.id || '';
          } else if (
            node.hasAttribute('data-component-id') &&
            ['data-component-id', 'data-component-role'].indexOf(attribute) !== -1
          ) {
            path = node.getAttribute('data-component-id') || '';
          } else if (node.hasAttribute('data-kd-binding')) {
            path = node.getAttribute('data-kd-binding') || '';
          } else if (lockedPair) {
            path = 'locked.' + pad2(slidePosition) + '.' + lockedPair.key;
          } else {
            path = 'node.' + pad2(slidePosition) + '.' + pad4(nodePosition);
          }
          attributes.push({
            path: path,
            name: attribute,
            value: node.getAttribute(attribute) || '',
          });
        });
      });

      return {
        id: section.id || '',
        role: section.getAttribute('data-role') || '',
        layout: section.getAttribute('data-layout') || '',
        components: components,
        bindings: bindings,
        derived: derived,
        locked: locked,
        attributes: attributes,
      };
    });
    return { contractVersion: 1, slides: slides };
  }

  /* ---------------------------------------------------------------------
   * Integrity check: compare a freshly-extracted DOM snapshot's hash
   * against the document's own declared static-snapshot hash. This is a
   * read-only diagnostic; it can only ever report status, never repair or
   * re-verify a document, and never contacts a network.
   * ------------------------------------------------------------------- */

  function runIntegrityCheck(badge) {
    var declared = document.body.getAttribute('data-static-snapshot-sha256') || '';
    var state = document.body.getAttribute('data-editor-state') || 'validation-required';
    if (state === 'integrity-error') {
      badge.textContent = '\u5b8c\u6574\u6027\u5f02\u5e38';
      badge.className = 'kd-structured-badge kd-structured-badge-error';
      badge.setAttribute('title', 'integrity-error');
      return;
    }
    var snapshot = extractSnapshot();
    canonicalSha256(snapshot).then(function (computed) {
      if (computed === declared) {
        badge.textContent = '\u5df2\u9a8c\u8bc1';
        badge.className = 'kd-structured-badge kd-structured-badge-ok';
        badge.setAttribute('title', computed);
      } else {
        badge.textContent = '\u5185\u5bb9\u5df2\u53d8\u66f4\uff0c\u5f85\u91cd\u65b0\u9a8c\u8bc1';
        badge.className = 'kd-structured-badge kd-structured-badge-warning';
        badge.setAttribute('title', 'snapshot hash mismatch');
      }
    }).catch(function () {
      badge.textContent = '\u65e0\u6cd5\u9a8c\u8bc1';
      badge.className = 'kd-structured-badge kd-structured-badge-warning';
    });
  }

  /* ---------------------------------------------------------------------
   * Minimal read-only navigation shell. The structured render pipeline
   * removes the legacy `.nav-dots` / `.progress-bar` containers (they
   * belong to the editable legacy chrome), so this constructs its own
   * equivalent read-only controls rather than reusing legacy write-capable
   * markup or script.
   * ------------------------------------------------------------------- */

  function buildNavigation() {
    var slides = Array.prototype.slice.call(document.querySelectorAll('.slide'));
    var viewport = document.querySelector('.deck-viewport');
    if (!viewport || !slides.length) return null;

    var progress = document.createElement('div');
    progress.className = 'progress-bar';
    progress.setAttribute('aria-hidden', 'true');
    viewport.appendChild(progress);

    var navDots = document.createElement('nav');
    navDots.className = 'nav-dots';
    navDots.setAttribute('aria-label', 'Slide navigation');
    slides.forEach(function (slide, position) {
      var dot = document.createElement('button');
      dot.type = 'button';
      dot.className = 'nav-dot';
      dot.setAttribute('data-slide-index', String(position));
      var title = (
        slide.getAttribute('data-slide-title') ||
        slide.getAttribute('aria-label') ||
        ''
      ).trim();
      dot.setAttribute('aria-label', '\u7b2c ' + (position + 1) + ' \u9875\uff1a' + title);
      dot.addEventListener('click', function () { show(position); });
      navDots.appendChild(dot);
    });
    viewport.appendChild(navDots);

    var counter = document.querySelector('[data-counter]');
    var index = 0;

    function fit() {
      var scale = Math.min(window.innerWidth / 1280, window.innerHeight / 720);
      document.documentElement.style.setProperty('--deck-scale', String(scale));
    }

    function show(next) {
      index = Math.max(0, Math.min(next, slides.length - 1));
      slides.forEach(function (slide, position) {
        var active = position === index;
        slide.classList.toggle('active', active);
        slide.setAttribute('aria-hidden', active ? 'false' : 'true');
      });
      if (counter) counter.textContent = (index + 1) + ' / ' + slides.length;
      progress.style.width = (((index + 1) / slides.length) * 100) + '%';
      navDots.querySelectorAll('.nav-dot').forEach(function (dot, position) {
        if (position === index) dot.setAttribute('aria-current', 'page');
        else dot.removeAttribute('aria-current');
      });
    }

    function onKey(event) {
      if (isInteractiveTarget(event.target)) return;
      if (event.key === 'ArrowRight' || event.key === 'PageDown' || event.key === ' ') {
        event.preventDefault();
        show(index + 1);
      } else if (event.key === 'ArrowLeft' || event.key === 'PageUp') {
        event.preventDefault();
        show(index - 1);
      } else if (event.key === 'Home') {
        event.preventDefault();
        show(0);
      } else if (event.key === 'End') {
        event.preventDefault();
        show(slides.length - 1);
      }
    }

    window.addEventListener('resize', fit);
    document.addEventListener('keydown', onKey);
    fit();
    show(0);
    return { show: show };
  }

  function boot() {
    if (document.body.getAttribute('data-kingdee-artifact') !== 'structured') return;
    buildNavigation();
    var badge = document.createElement('div');
    badge.className = 'kd-structured-badge';
    badge.setAttribute('data-kd-structured-badge', 'true');
    badge.setAttribute('aria-live', 'polite');
    document.body.appendChild(badge);
    runIntegrityCheck(badge);
    /* Read-only diagnostic hook: re-runs the same integrity comparison on
     * demand. It cannot write to the document or the EditorDoc; it only
     * recomputes and redisplays the existing badge state. */
    window.__kdRerunIntegrityCheck = function () {
      runIntegrityCheck(badge);
    };
    setupEditTransaction(badge);
  }

  /* ---------------------------------------------------------------------
   * Task 6B: Phase 1A browser write transaction.
   *
   * Scope: direct text edits to the same fields Phase 1A already exposes
   * as `[data-kd-binding][data-kd-policy]` (slide title/subtitle, cover
   * metadata, statement/bullet-list/info-cards text) -- excluding agenda
   * slides, which carry the same binding markers for display/
   * reconciliation but must stay read-only. Locked (`[id^="kd-locked:"]`),
   * derived (`[data-kd-derived-from]` without a policy), and anything
   * outside the Phase 1A registry is never made editable.
   *
   * The browser never claims to re-verify a document: the first real edit
   * immediately downgrades `data-editor-state` to "validation-required",
   * clears the three cryptographic hash attributes (there is no valid
   * hash for edited-but-unverified content), and the saved file is
   * downloaded rather than claimed as an in-place, re-certified overwrite.
   * Formal revalidation remains the CLI's job (Task 7/8), not this
   * runtime's.
   * ------------------------------------------------------------------- */

  function isAgendaSlide(section) {
    return section.getAttribute('data-role') === 'agenda';
  }

  function editableBindingNodes() {
    return Array.prototype.slice.call(
      document.querySelectorAll('[data-kd-binding][data-kd-policy]')
    ).filter(function (node) {
      if (node.tagName === 'IMG') return false;
      var section = node.closest('section.slide');
      if (!section || isAgendaSlide(section)) return false;
      return true;
    });
  }

  function readNodeText(node) {
    if (node.classList.contains('agenda-list')) return null;
    return node.textContent;
  }

  function EditSession(badge) {
    this.badge = badge;
    this.editing = false;
    this.firstEditDone = (
      document.body.getAttribute('data-editor-state') !== 'verified'
    );
    this.history = [];
    this.historyIndex = -1;
    this.changedBindings = {};
    this.originalValues = new Map();
  }

  EditSession.prototype.blocked = function () {
    return document.body.getAttribute('data-editor-state') === 'integrity-error';
  };

  EditSession.prototype.toggle = function () {
    if (this.blocked()) return;
    if (this.editing) this.stop();
    else this.start();
  };

  EditSession.prototype.start = function () {
    if (this.blocked()) return;
    this.editing = true;
    document.body.classList.add('kd-editing');
    var self = this;
    editableBindingNodes().forEach(function (node) {
      if (!self.originalValues.has(node)) {
        self.originalValues.set(node, readNodeText(node));
      }
      node.setAttribute('contenteditable', 'true');
      node.addEventListener('input', function () {
        self.onInput(node);
      });
    });
    this.updateStatus();
  };

  EditSession.prototype.stop = function () {
    this.editing = false;
    document.body.classList.remove('kd-editing');
    editableBindingNodes().forEach(function (node) {
      node.setAttribute('contenteditable', 'false');
    });
    this.updateStatus();
  };

  /* Mirrors kingdee_slide.renderer.components._render_metrics's derived
   * font-size tier exactly (per-character glyph-width weights and
   * 3.32/3.85 tier thresholds, calibrated against real rendered glyph
   * widths -- see kingdee_slide.renderer.components._metric_value_char_weight),
   * so a live edit's visual sizing never drifts from what the
   * saved/re-rendered file will actually show. */
  function metricValueCharWeight(character) {
    if (/\p{Nd}/u.test(character)) return 0.60;
    if (character === '%') return 0.996;
    if (character === ',' || character === '.') return 0.275;
    var code = character.charCodeAt(0);
    if (code < 128 && /[a-zA-Z]/.test(character)) return 0.679;
    if (code < 128) return 0.56;
    return 1.0;
  }

  function recomputeMetricGridFontSize(grid) {
    var values = Array.prototype.slice.call(
      grid.querySelectorAll('.metric-value')
    ).map(function (node) { return node.textContent || ''; });
    var longest = values.reduce(function (max, value) {
      var width = 0;
      for (var index = 0; index < value.length; index += 1) {
        width += metricValueCharWeight(value.charAt(index));
      }
      return Math.max(max, width);
    }, 0);
    var size = longest <= 3.32 ? 58 : longest <= 3.85 ? 50 : 40;
    grid.className = grid.className.replace(/\bmetric-size-\d+\b/, '').trim();
    grid.classList.add('metric-size-' + size);
    grid.setAttribute('data-metric-font-size', String(size));
  }

  EditSession.prototype.onInput = function (node) {
    var current = readNodeText(node);
    var last = this.history.length
      ? this.history[this.history.length - 1]
      : null;
    if (last && last.node === node) {
      last.after = current;
    } else {
      this.pushHistory({
        node: node,
        path: node.getAttribute('data-kd-binding') || '',
        before: this.originalValues.has(node)
          ? this.lastKnownValue(node)
          : current,
        after: current,
      });
    }
    this.markChanged(node, current);
    if (node.classList.contains('metric-value')) {
      var grid = node.closest('.metric-grid');
      if (grid) recomputeMetricGridFontSize(grid);
    }
    if (!this.firstEditDone) this.downgradeOnFirstEdit();
    this.updateStatus();
  };

  EditSession.prototype.lastKnownValue = function (node) {
    for (var index = this.history.length - 1; index >= 0; index -= 1) {
      if (this.history[index].node === node) return this.history[index].after;
    }
    return this.originalValues.get(node);
  };

  EditSession.prototype.pushHistory = function (entry) {
    this.history = this.history.slice(0, this.historyIndex + 1);
    this.history.push(entry);
    if (this.history.length > 100) this.history.shift();
    this.historyIndex = this.history.length - 1;
  };

  EditSession.prototype.markChanged = function (node, current) {
    var path = node.getAttribute('data-kd-binding') || '';
    var original = this.originalValues.get(node);
    if (current === original) {
      delete this.changedBindings[path];
    } else {
      this.changedBindings[path] = { node: node, before: original, after: current };
    }
  };

  EditSession.prototype.undo = function () {
    if (this.blocked() || this.historyIndex < 0) return;
    var entry = this.history[this.historyIndex];
    entry.node.textContent = entry.before;
    this.markChanged(entry.node, entry.before);
    if (entry.node.classList.contains('metric-value')) {
      var undoGrid = entry.node.closest('.metric-grid');
      if (undoGrid) recomputeMetricGridFontSize(undoGrid);
    }
    this.historyIndex -= 1;
    this.updateStatus();
  };

  EditSession.prototype.redo = function () {
    if (this.blocked() || this.historyIndex >= this.history.length - 1) return;
    this.historyIndex += 1;
    var entry = this.history[this.historyIndex];
    entry.node.textContent = entry.after;
    this.markChanged(entry.node, entry.after);
    if (entry.node.classList.contains('metric-value')) {
      var redoGrid = entry.node.closest('.metric-grid');
      if (redoGrid) recomputeMetricGridFontSize(redoGrid);
    }
    this.updateStatus();
  };

  EditSession.prototype.downgradeOnFirstEdit = function () {
    this.firstEditDone = true;
    document.body.setAttribute('data-editor-state', 'validation-required');
    document.body.setAttribute('data-source-trace-status', 'unverified');
    document.body.removeAttribute('data-document-sha256');
    document.body.removeAttribute('data-static-snapshot-sha256');
    document.body.removeAttribute('data-integrity-sha256');
  };

  EditSession.prototype.updateStatus = function () {
    if (this.blocked()) return;
    var state = document.body.getAttribute('data-editor-state');
    if (state === 'validation-required') {
      this.badge.textContent = '\u5df2\u7f16\u8f91\uff0c\u5f85\u6b63\u5f0f\u91cd\u65b0\u9a8c\u8bc1';
      this.badge.className = 'kd-structured-badge kd-structured-badge-warning';
      this.badge.removeAttribute('title');
    }
  };

  EditSession.prototype.exportHtml = function () {
    var clone = document.documentElement.cloneNode(true);
    Array.prototype.slice.call(
      clone.querySelectorAll('[contenteditable]')
    ).forEach(function (node) {
      node.removeAttribute('contenteditable');
    });
    clone.classList.remove('kd-editing');
    /* Remove every element this runtime injected at boot time (badge,
     * edit/save buttons, and the freshly-built nav-dots/progress-bar), so
     * re-opening the saved file gets exactly one clean copy of each from
     * a fresh boot() rather than accumulating duplicates. The runtime
     * script itself is kept so the saved file stays navigable and keeps
     * reporting its own (now downgraded) integrity status. */
    [
      '[data-kd-structured-badge]',
      '[data-kd-edit-toggle]',
      '[data-kd-save]',
      '.nav-dots',
      '.progress-bar',
    ].forEach(function (selector) {
      Array.prototype.slice.call(clone.querySelectorAll(selector)).forEach(
        function (node) { node.remove(); }
      );
    });
    var docScript = clone.querySelector('script#kingdee-doc');
    if (!docScript) {
      return Promise.resolve('<!doctype html>\n' + clone.outerHTML);
    }
    var doc;
    try {
      doc = JSON.parse(docScript.textContent);
    } catch (error) {
      return Promise.resolve('<!doctype html>\n' + clone.outerHTML);
    }
    var entries = Object.keys(this.changedBindings).map(function (path) {
      return { path: path, changed: this.changedBindings[path] };
    }, this);
    /* changedBindings entries must carry sha256 beforeHash/afterHash of
     * the value, matching the schema's closed {binding, beforeHash,
     * afterHash} shape (kingdee_slide/editor/schema-v1.json's
     * changedBinding $def) -- a bare {binding} object is not valid
     * EditorDoc provenance and would fail parse_structured_html/
     * validate_editor_doc on the Python side. */
    return Promise.all(
      entries.map(function (entry) {
        return Promise.all([
          canonicalSha256({ value: entry.changed.before }),
          canonicalSha256({ value: entry.changed.after }),
        ]).then(function (hashes) {
          return { binding: entry.path, beforeHash: hashes[0], afterHash: hashes[1] };
        });
      })
    ).then(function (changedBindings) {
      doc.provenance = Object.assign({}, doc.provenance, {
        state: 'validation-required',
        editCount: (
          doc.provenance && doc.provenance.editCount ? doc.provenance.editCount : 0
        ) + changedBindings.length,
        changedBindings: changedBindings,
      });
      docScript.textContent = JSON.stringify(doc)
        .replace(/&/g, '\\u0026')
        .replace(/</g, '\\u003c')
        .replace(/\u2028/g, '\\u2028')
        .replace(/\u2029/g, '\\u2029');
      return '<!doctype html>\n' + clone.outerHTML;
    });
  };

  EditSession.prototype.save = function () {
    if (this.blocked()) return;
    this.exportHtml().then(function (html) {
      var blob = new Blob([html], { type: 'text/html' });
      var url = URL.createObjectURL(blob);
      var link = document.createElement('a');
      link.href = url;
      link.download = (document.title || 'deck') + '-edited.html';
      link.style.display = 'none';
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
    });
  };

  function setupEditTransaction(badge) {
    var session = new EditSession(badge);
    var toggle = document.createElement('button');
    toggle.type = 'button';
    toggle.className = 'kd-structured-edit-toggle';
    toggle.setAttribute('data-kd-edit-toggle', 'true');
    toggle.setAttribute('aria-label', '\u5207\u6362\u7f16\u8f91');
    toggle.textContent = '\u270e';
    toggle.addEventListener('click', function () { session.toggle(); });

    var save = document.createElement('button');
    save.type = 'button';
    save.className = 'kd-structured-save';
    save.setAttribute('data-kd-save', 'true');
    save.setAttribute('aria-label', '\u53e6\u5b58\u4e3a\u65b0\u6587\u4ef6');
    save.textContent = '\u2913';
    save.addEventListener('click', function () { session.save(); });

    if (!session.blocked()) {
      document.body.appendChild(toggle);
      document.body.appendChild(save);
    }

    document.addEventListener('keydown', function (event) {
      var modifier = event.metaKey || event.ctrlKey;
      if (!modifier) return;
      var key = event.key.toLowerCase();
      if (key === 's') {
        event.preventDefault();
        session.save();
      } else if (key === 'z' && !event.shiftKey) {
        if (!session.editing) return;
        event.preventDefault();
        session.undo();
      } else if ((key === 'z' && event.shiftKey) || key === 'y') {
        if (!session.editing) return;
        event.preventDefault();
        session.redo();
      }
    });

    window.__kdEditSession = session;
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
