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
      var panelOpen = (
        document.body.classList.contains('kd-editing') &&
        document.body.hasAttribute('data-kd-panel-open')
      );
      var availableWidth = window.innerWidth;
      var availableHeight = window.innerHeight;
      if (panelOpen) {
        if (window.innerWidth <= 768) {
          /* Mobile: the inspector becomes a bottom sheet capped at 46vh
           * (editor/styles.css's matching `@media (max-width: 768px)`
           * rule) rather than a right-side dock. */
          availableHeight = window.innerHeight * 0.54;
        } else {
          availableWidth = window.innerWidth - 360;
        }
      }
      var scale = Math.min(availableWidth / 1280, availableHeight / 720);
      document.documentElement.style.setProperty('--deck-scale', String(scale));
    }
    window.__kdRefit = fit;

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
      /* Single hook point for every navigation path (nav dots,
       * ArrowLeft/ArrowRight, and the prev/next buttons setupEditTransaction
       * adds next to the edit toggle) -- all of them call this same `show`
       * closure, so attaching the hook here (rather than only wrapping the
       * externally-exposed `nav.show` reference) keeps it correct
       * regardless of which path triggered the navigation. */
      if (typeof show.afterNavigate === 'function') show.afterNavigate();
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
    return {
      show: show,
      currentIndex: function () { return index; },
      slideCount: slides.length,
    };
  }

  function boot() {
    if (document.body.getAttribute('data-kingdee-artifact') !== 'structured') return;
    var nav = buildNavigation();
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
    setupEditTransaction(badge, nav);
  }

  /* ---------------------------------------------------------------------
   * Context inspector panel (approved design:
   * docs/superpowers/specs/2026-07-24-editor-doc-ui-prototype-design.md).
   * Desktop: 360px fixed right dock. Narrow viewports: bottom sheet (see
   * the `@media (max-width: 768px)` rule in editor/styles.css). The panel
   * is read-only chrome built by this runtime, exactly like `.nav-dots` /
   * `.progress-bar` -- it never becomes a second source of truth for a
   * field's value. Selecting a field puts a live-updating mirror of its
   * canvas `contenteditable` text (plus binding/source/validation
   * metadata) in the panel; typing still only ever happens directly on
   * the canvas node, matching the rest of Task 6B's single-DOM-node
   * write model.
   * ------------------------------------------------------------------- */

  function getEditorDocData() {
    var script = document.getElementById('kingdee-doc');
    if (!script) return null;
    try {
      return JSON.parse(script.textContent);
    } catch (error) {
      return null;
    }
  }

  var BINDABLE_FIELD_SEGMENT = /^[a-z][a-z0-9_-]{0,63}$/;
  var STABLE_ID = /^[a-z0-9][a-z0-9._-]{0,63}$/;

  /* Tolerant JS mirror of kingdee_slide.editor.source_map.source_binding_map:
   * same owner-scope expansion (slide sourceRefs -> that slide's title/
   * subtitle bindings only; component sourceRefs -> that component's
   * registered leaf bindings), but never throws -- malformed or
   * unexpected shapes just contribute nothing to the map, since this is
   * read-only display, not a validation boundary. */
  function iterComponentLeafBindings(data, componentBinding) {
    var out = [];
    if (!data || typeof data !== 'object') return out;
    Object.keys(data).forEach(function (field) {
      if (field === 'emphasis') return;
      var nested = data[field];
      var isContainer = nested !== null && typeof nested === 'object';
      if (!isContainer) {
        if (BINDABLE_FIELD_SEGMENT.test(field)) {
          out.push(componentBinding + '.' + field);
        }
        return;
      }
      if (field !== 'items' || !Array.isArray(nested)) return;
      nested.forEach(function (item) {
        if (!item || typeof item !== 'object') return;
        var itemId = item.id;
        if (typeof itemId !== 'string' || !STABLE_ID.test(itemId)) return;
        Object.keys(item).forEach(function (leaf) {
          if (leaf === 'id') return;
          var leafValue = item[leaf];
          if (leafValue !== null && typeof leafValue === 'object') return;
          if (BINDABLE_FIELD_SEGMENT.test(leaf)) {
            out.push(componentBinding + '.items.' + itemId + '.' + leaf);
          }
        });
      });
    });
    return out;
  }

  function sourceBindingMap(doc) {
    var map = {};
    if (!doc || typeof doc !== 'object') return map;
    var sourceIds = {};
    (Array.isArray(doc.sources) ? doc.sources : []).forEach(function (source) {
      if (source && typeof source.id === 'string') sourceIds[source.id] = true;
    });

    function registerOwner(refs, bindings) {
      if (!Array.isArray(refs) || !refs.length || !bindings.length) return;
      var validRefs = refs.filter(function (ref) {
        return typeof ref === 'string' && sourceIds[ref];
      });
      if (!validRefs.length) return;
      bindings.forEach(function (binding) {
        map[binding] = validRefs.slice();
      });
    }

    (Array.isArray(doc.slides) ? doc.slides : []).forEach(function (slide) {
      if (!slide || typeof slide !== 'object') return;
      var slideBindings = [];
      if (slide.title && typeof slide.title.binding === 'string') {
        slideBindings.push(slide.title.binding);
      }
      if (slide.subtitle && typeof slide.subtitle.binding === 'string') {
        slideBindings.push(slide.subtitle.binding);
      }
      registerOwner(slide.sourceRefs, slideBindings);
      (Array.isArray(slide.components) ? slide.components : []).forEach(function (component) {
        if (!component || typeof component.binding !== 'string') return;
        var bindings = iterComponentLeafBindings(component.data, component.binding);
        registerOwner(component.sourceRefs, bindings);
      });
    });
    return map;
  }

  function sourceRecordById(doc, sourceId) {
    var records = doc && Array.isArray(doc.sources) ? doc.sources : [];
    for (var index = 0; index < records.length; index += 1) {
      if (records[index] && records[index].id === sourceId) return records[index];
    }
    return null;
  }

  var LOCKED_FIELD_REASONS = {
    logo: { title: '\u91d1\u8776 Logo', reason: '\u54c1\u724c\u6807\u8bc6\u7531 brand contract \u56fa\u5b9a\u751f\u6210\uff0c\u6d4f\u89c8\u5668\u4e0d\u53ef\u7f16\u8f91\u3002', policy: 'brand-logo-locked' },
    copyright: { title: '\u7248\u6743\u9875\u811a', reason: '\u7248\u6743\u9875\u811a\u5c5e\u4e8e\u96c6\u56e2\u6807\u51c6\u6a21\u677f\u4fdd\u62a4\u533a\u57df\u3002', policy: 'footer-copyright-locked' },
    classification: { title: '\u5bc6\u7ea7\u6807\u8bc6\u4e0e\u9875\u7801', reason: '\u5206\u7c7b\u6807\u8bc6\u548c\u9875\u7801\u7531\u54c1\u724c\u3001\u6cd5\u5f8b\u548c\u9875\u9762\u987a\u5e8f\u5951\u7ea6\u751f\u6210\u3002', policy: 'classification-page-number-locked' },
    'sys.legal': { title: '\u6cd5\u5f8b\u58f0\u660e\u9875', reason: '\u6cd5\u5f8b\u58f0\u660e\u5185\u5bb9\u5168\u90e8\u9501\u5b9a\uff0c\u4e0d\u5f00\u653e\u7ed9\u5e38\u89c4\u7f16\u8f91\u3002', policy: 'legal-locked' },
    notes: { title: '\u5907\u6ce8', reason: '\u5907\u6ce8\u4e0d\u5c55\u793a\u5728\u753b\u9762\u4e0a\uff0c\u4ec5\u4f5c\u4e3a\u975e\u53ef\u89c1\u6743\u5a01\u6ce8\u91ca\u3002', policy: 'notes-locked' },
  };

  function lockedFieldReason(key) {
    return LOCKED_FIELD_REASONS[key] || {
      title: key,
      reason: '\u8be5\u5b57\u6bb5\u5c5e\u4e8e\u9501\u5b9a\u533a\u57df\uff0c\u6d4f\u89c8\u5668\u4e0d\u63d0\u4f9b\u7f16\u8f91\u5165\u53e3\u3002',
      policy: 'locked',
    };
  }

  /* ---------------------------------------------------------------------
   * Rich component editing (delete component / insert image or SVG after
   * a component / text styling) -- deliberately scoped narrower than
   * xiaok-desktop's general-purpose HTML editor per
   * docs/design/2026-07-30-structured-editor-rich-component-editing.md:
   * only reaches components whose kind is already Phase 1A/1B-editable
   * (never locked/agent-only content), never fetches a remote resource,
   * and every mutation still only ever downgrades verification state --
   * there is still no code path that can re-claim "verified".
   * ------------------------------------------------------------------- */

  var EDITABLE_COMPONENT_KINDS = {
    statement: true,
    'bullet-list': true,
    'info-cards': true,
    metrics: true,
    'bar-chart': true,
    'donut-chart': true,
  };

  /* Must match kingdee_slide.media.INLINE_IMAGE_MAX_BYTES exactly -- the
   * same 512 KiB ceiling the generator itself enforces for inline images,
   * so a browser-inserted image never gets a laxer budget than a
   * generator-authored one. */
  var INLINE_IMAGE_MAX_BYTES = 512 * 1024;

  function closestEditableComponent(node) {
    if (!node) return null;
    var component = node.closest('[data-component-role]');
    if (!component) return null;
    var kind = component.getAttribute('data-component-role') || '';
    return EDITABLE_COMPONENT_KINDS[kind] ? component : null;
  }

  function dataUriByteLength(dataUri) {
    var comma = dataUri.indexOf(',');
    if (comma === -1) return Infinity;
    var payload = dataUri.slice(comma + 1);
    var isBase64 = /;base64/i.test(dataUri.slice(0, comma));
    if (!isBase64) return decodeURIComponent(payload).length;
    var padding = payload.endsWith('==') ? 2 : payload.endsWith('=') ? 1 : 0;
    return Math.floor((payload.length * 3) / 4) - padding;
  }

  /* Pure-JS SVG sanitizer (no DOMPurify or other dependency, matching the
   * runtime's zero-dependency, offline-only budget). Mirrors
   * xiaok-desktop's html-editor rule set: only an `<svg ...>...</svg>`
   * fragment is accepted; `<script>`, `<foreignObject>`, every `on*=`
   * event attribute, and every `javascript:` URL are stripped before the
   * markup is ever inserted into the live document. This is
   * defense-in-depth, not the only line of defense -- the page's own CSP
   * (`script-src` with no `'unsafe-inline'`) already blocks inline
   * `<script>` and `on*=` handlers from ever executing. */
  function sanitizeSvgFragment(rawMarkup) {
    var trimmed = String(rawMarkup || '').trim();
    if (!/^<svg[\s>]/i.test(trimmed) || !/<\/svg>\s*$/i.test(trimmed)) {
      return null;
    }
    var parser = new DOMParser();
    var parsed = parser.parseFromString(trimmed, 'image/svg+xml');
    if (parsed.querySelector('parsererror')) return null;
    var root = parsed.documentElement;
    if (!root || root.nodeName.toLowerCase() !== 'svg') return null;

    var JAVASCRIPT_URL = /^\s*javascript:/i;
    (function sanitizeNode(node) {
      Array.prototype.slice.call(node.querySelectorAll('script, foreignObject')).forEach(
        function (bad) { bad.remove(); }
      );
      var walker = [node].concat(
        Array.prototype.slice.call(node.querySelectorAll('*'))
      );
      walker.forEach(function (element) {
        Array.prototype.slice.call(element.attributes).forEach(function (attr) {
          var name = attr.name.toLowerCase();
          if (name.indexOf('on') === 0) {
            element.removeAttribute(attr.name);
            return;
          }
          if (
            (name === 'href' || name === 'xlink:href' || name === 'src') &&
            JAVASCRIPT_URL.test(attr.value)
          ) {
            element.removeAttribute(attr.name);
          }
        });
      });
    })(root);

    if (root.querySelector('script')) return null;
    return root.outerHTML;
  }

  function readFileAsDataUri(file) {
    return new Promise(function (resolve, reject) {
      var reader = new FileReader();
      reader.onload = function () { resolve(String(reader.result || '')); };
      reader.onerror = function () { reject(reader.error); };
      reader.readAsDataURL(file);
    });
  }

  function readFileAsText(file) {
    return new Promise(function (resolve, reject) {
      var reader = new FileReader();
      reader.onload = function () { resolve(String(reader.result || '')); };
      reader.onerror = function () { reject(reader.error); };
      reader.readAsText(file);
    });
  }

  /* `<input type="color">` requires a `#rrggbb` value; inline style reads
   * back as `rgb(r, g, b)` (or is empty). This only feeds the picker's
   * displayed value -- it is never used to decide what gets written. */
  function rgbToHex(value) {
    if (!value) return '';
    if (/^#[0-9a-f]{6}$/i.test(value)) return value;
    var match = /^rgba?\((\d+),\s*(\d+),\s*(\d+)/.exec(value);
    if (!match) return '';
    function hex(part) {
      return Number(part).toString(16).padStart(2, '0');
    }
    return '#' + hex(match[1]) + hex(match[2]) + hex(match[3]);
  }


  function EditorPanel() {
    this.root = null;
    this.body = null;
    this.titleNode = null;
    this.kindNode = null;
    this.bindingNode = null;
  }

  EditorPanel.prototype.mount = function () {
    if (this.root) return this.root;
    var root = document.createElement('aside');
    root.id = 'kingdee-editor';
    root.setAttribute('data-kd-editor-root', 'true');
    root.setAttribute('aria-label', '\u5b57\u6bb5\u68c0\u67e5\u5668');

    var heading = document.createElement('div');
    heading.className = 'kd-editor-heading';
    var headingRow = document.createElement('div');
    headingRow.className = 'kd-editor-heading-row';
    this.titleNode = document.createElement('h2');
    this.kindNode = document.createElement('span');
    this.kindNode.className = 'kd-editor-kind';
    headingRow.appendChild(this.titleNode);
    headingRow.appendChild(this.kindNode);
    this.bindingNode = document.createElement('code');
    this.bindingNode.className = 'kd-editor-binding';
    heading.appendChild(headingRow);
    heading.appendChild(this.bindingNode);

    var body = document.createElement('section');
    body.id = 'kd-editor-panel-content';
    body.className = 'kd-editor-panel-body';
    this.body = body;

    root.appendChild(heading);
    root.appendChild(body);
    document.body.appendChild(root);
    this.root = root;
    return root;
  };

  function escapeText(value) {
    return String(value == null ? '' : value);
  }

  /* A single native <details>/<summary> disclosure widget -- keyboard
   * and screen-reader operable with no hand-rolled ARIA tab machinery
   * (Enter/Space toggles, the summary is exposed as the accessible
   * name), collapsed by default so 来源/校验 metadata stays out of the
   * way of the primary editing content until the user asks for it. */
  EditorPanel.prototype.buildCollapsibleSection = function (title, contentNodes) {
    var details = document.createElement('details');
    details.className = 'kd-editor-collapsible';
    var summary = document.createElement('summary');
    summary.textContent = title;
    details.appendChild(summary);
    var body = document.createElement('div');
    body.className = 'kd-editor-collapsible-body';
    contentNodes.forEach(function (node) { body.appendChild(node); });
    details.appendChild(body);
    return details;
  };

  EditorPanel.prototype.showEmpty = function () {
    this.mount();
    this.titleNode.textContent = '\u672a\u9009\u4e2d\u5b57\u6bb5';
    this.kindNode.textContent = '';
    this.bindingNode.textContent = '';
    var empty = document.createElement('p');
    empty.className = 'kd-editor-empty';
    empty.textContent = '\u5728\u753b\u9762\u4e2d\u70b9\u51fb\u4e00\u4e2a\u5b57\u6bb5\u4ee5\u67e5\u770b\u5185\u5bb9\u3001\u6765\u6e90\u548c\u6821\u9a8c\u4fe1\u606f\u3002';
    this.body.innerHTML = '';
    this.body.appendChild(empty);
  };

  EditorPanel.prototype.showDiagnostic = function (binding) {
    this.mount();
    this.titleNode.textContent = '\u5b8c\u6574\u6027\u68c0\u67e5\u5931\u8d25';
    this.kindNode.textContent = '';
    this.bindingNode.textContent = binding || '';
    var diagnostic = document.createElement('div');
    diagnostic.className = 'kd-editor-diagnostic';
    var strong = document.createElement('strong');
    strong.textContent = '\u6587\u6863\u7ed3\u6784\u4e0e\u9875\u9762\u5feb\u7167\u4e0d\u4e00\u81f4';
    var code = document.createElement('code');
    code.textContent = 'editor_doc_snapshot_mismatch';
    diagnostic.appendChild(strong);
    diagnostic.appendChild(code);
    this.body.innerHTML = '';
    this.body.appendChild(diagnostic);
  };

  EditorPanel.prototype.showInserted = function (session) {
    this.mount();
    var node = session.selectedInsertedNode;
    var kind = node && node.getAttribute('data-kd-inserted') === 'svg' ? 'SVG' : 'IMAGE';
    this.titleNode.textContent = '\u5df2\u63d2\u5165\u5185\u5bb9';
    this.kindNode.textContent = kind;
    this.bindingNode.textContent = '';

    var section = document.createElement('div');
    section.className = 'kd-editor-section';
    var heading = document.createElement('h3');
    heading.textContent = '\u5df2\u63d2\u5165\u5185\u5bb9';
    var note = document.createElement('p');
    note.className = 'kd-editor-empty';
    note.textContent = '\u8fd9\u662f\u672c\u6b21\u4f1a\u8bdd\u65b0\u63d2\u5165\u7684\u5185\u5bb9\uff0c\u6ca1\u6709\u76f8\u5173\u6765\u6e90\u8bb0\u5f55\uff0c\u4e0d\u63d0\u4f9b\u6837\u5f0f\u7f16\u8f91\uff0c\u53ea\u80fd\u6574\u4f53\u5220\u9664\u3002';
    var deleteButton = document.createElement('button');
    deleteButton.type = 'button';
    deleteButton.className = 'kd-editor-action-button kd-editor-action-danger';
    deleteButton.textContent = '\u5220\u9664\u6b64\u5185\u5bb9';
    deleteButton.addEventListener('click', function () {
      session.removeSelectedComponent();
    });
    section.appendChild(heading);
    section.appendChild(note);
    section.appendChild(deleteButton);

    this.body.innerHTML = '';
    this.body.appendChild(section);
    this.body.appendChild(
      this.buildCollapsibleSection('\u6765\u6e90', [note.cloneNode(true)])
    );
    this.body.appendChild(
      this.buildCollapsibleSection('\u6821\u9a8c', [
        this.buildValidationRow(
          '\u6587\u6863\u72b6\u6001',
          document.body.getAttribute('data-editor-state') === 'verified' ? '\u5df2\u9a8c\u8bc1' : '\u5f85\u91cd\u65b0\u9a8c\u8bc1',
          document.body.getAttribute('data-editor-state') !== 'verified'
        ),
      ])
    );
  };

  EditorPanel.prototype.showLocked = function (key) {
    this.mount();
    var info = lockedFieldReason(key);
    this.titleNode.textContent = info.title;
    this.kindNode.textContent = 'LOCKED';
    this.bindingNode.textContent = 'locked:' + key;

    var lockedView = document.createElement('div');
    lockedView.className = 'kd-editor-locked-view';
    var inner = document.createElement('div');
    inner.className = 'kd-editor-locked-view-inner';
    var icon = document.createElement('div');
    icon.className = 'kd-editor-lock-icon';
    icon.setAttribute('aria-hidden', 'true');
    icon.textContent = '\ud83d\udd12';
    var h3 = document.createElement('h3');
    h3.textContent = info.title;
    var p = document.createElement('p');
    p.textContent = info.reason;
    var code = document.createElement('code');
    code.className = 'kd-editor-policy-code';
    code.textContent = info.policy;
    inner.appendChild(icon);
    inner.appendChild(h3);
    inner.appendChild(p);
    inner.appendChild(code);
    lockedView.appendChild(inner);

    var sourceP = document.createElement('p');
    sourceP.textContent = '\u9501\u5b9a\u5b57\u6bb5\u4e0d\u5f00\u653e\u6765\u6e90\u8ffd\u8e2a\u5c55\u793a\u3002';

    this.body.innerHTML = '';
    this.body.appendChild(lockedView);
    this.body.appendChild(this.buildCollapsibleSection('\u6765\u6e90', [sourceP]));
    this.body.appendChild(
      this.buildCollapsibleSection('\u6821\u9a8c', [
        this.buildValidationRow('\u9501\u5b9a\u4fdd\u62a4', '\u9501\u5b9a\u5b57\u6bb5\u4e0d\u53c2\u4e0e\u6821\u9a8c', false),
      ])
    );
  };


  EditorPanel.prototype.buildValidationRow = function (title, detail, pending) {
    var row = document.createElement('div');
    row.className = 'kd-editor-validation-row' + (pending ? ' is-pending' : '');
    var copy = document.createElement('span');
    copy.textContent = title + (detail ? '\uff1a' + detail : '');
    var result = document.createElement('span');
    result.className = 'kd-editor-validation-result';
    result.textContent = pending ? '\u5f85\u590d\u6838' : '\u901a\u8fc7';
    row.appendChild(copy);
    row.appendChild(result);
    return row;
  };

  /* Text styling: color/font-size/font-family/font-weight only -- the
   * closed allowlist ALLOWED_TEXT_STYLE_PROPERTIES also enforced on the
   * EditSession side, so this is not a general CSS-injection surface.
   * Available for any selected editable binding (title/subtitle included,
   * not just component-internal text), matching the design memo's
   * decision to key eligibility off "already editable", not off a
   * narrower per-component subset. */
  EditorPanel.prototype.buildStyleSection = function (descriptor) {
    var section = document.createElement('div');
    section.className = 'kd-editor-section';
    var heading = document.createElement('h3');
    heading.textContent = '\u6587\u5b57\u6837\u5f0f';
    section.appendChild(heading);

    var session = descriptor.session;
    var node = session ? session.selectedNode : null;
    var current = node ? node.style : {};

    function styleRow(labelText, inputEl) {
      var row = document.createElement('div');
      row.className = 'kd-editor-field';
      var label = document.createElement('div');
      label.className = 'kd-editor-field-label';
      var span = document.createElement('span');
      span.textContent = labelText;
      label.appendChild(span);
      row.appendChild(label);
      row.appendChild(inputEl);
      return row;
    }

    var colorInput = document.createElement('input');
    colorInput.type = 'color';
    colorInput.className = 'kd-editor-style-color';
    colorInput.value = rgbToHex(current.color) || '#10223f';
    colorInput.disabled = !node;
    colorInput.addEventListener('input', function () {
      if (session) session.applyTextStyle({ color: colorInput.value });
    });

    var sizeInput = document.createElement('input');
    sizeInput.type = 'number';
    sizeInput.className = 'kd-editor-style-size';
    sizeInput.min = '8';
    sizeInput.max = '200';
    sizeInput.placeholder = 'px';
    sizeInput.disabled = !node;
    var currentSize = parseInt(current.fontSize, 10);
    if (!isNaN(currentSize)) sizeInput.value = String(currentSize);
    sizeInput.addEventListener('change', function () {
      var value = sizeInput.value ? sizeInput.value + 'px' : '';
      if (session) session.applyTextStyle({ fontSize: value });
    });

    var familySelect = document.createElement('select');
    familySelect.className = 'kd-editor-style-family';
    familySelect.disabled = !node;
    [
      ['', '\u9ed8\u8ba4\u5b57\u4f53'],
      ['"Microsoft YaHei", "\u5fae\u8f6f\u96c5\u9ed1", sans-serif', '\u96c5\u9ed1'],
      ['"PingFang SC", sans-serif', '\u82f9\u65b9'],
      ['serif', '\u4e32\u5b57 (serif)'],
      ['monospace', '\u7b49\u5bbd (monospace)'],
    ].forEach(function (pair) {
      var option = document.createElement('option');
      option.value = pair[0];
      option.textContent = pair[1];
      familySelect.appendChild(option);
    });
    familySelect.value = current.fontFamily || '';
    familySelect.addEventListener('change', function () {
      if (session) session.applyTextStyle({ fontFamily: familySelect.value });
    });

    var weightSelect = document.createElement('select');
    weightSelect.className = 'kd-editor-style-weight';
    weightSelect.disabled = !node;
    [
      ['', '\u9ed8\u8ba4\u7c97\u7ec6'],
      ['400', '\u5e38\u89c4'],
      ['600', '\u4e2d\u7c97'],
      ['700', '\u52a0\u7c97'],
      ['800', '\u7279\u7c97'],
    ].forEach(function (pair) {
      var option = document.createElement('option');
      option.value = pair[0];
      option.textContent = pair[1];
      weightSelect.appendChild(option);
    });
    weightSelect.value = current.fontWeight || '';
    weightSelect.addEventListener('change', function () {
      if (session) session.applyTextStyle({ fontWeight: weightSelect.value });
    });

    section.appendChild(styleRow('\u989c\u8272', colorInput));
    section.appendChild(styleRow('\u5b57\u53f7', sizeInput));
    section.appendChild(styleRow('\u5b57\u4f53', familySelect));
    section.appendChild(styleRow('\u7c97\u7ec6', weightSelect));
    return section;
  };

  /* Structure controls (delete / insert image / insert SVG) only render
   * when `descriptor.component` resolved -- i.e. the selected field lives
   * inside a component whose *kind* is itself Phase 1A/1B-editable
   * (EDITABLE_COMPONENT_KINDS). Locked/agent-only components never reach
   * this code path since `closestEditableComponent` returns null for
   * them; there is no separate "unlock" toggle to bypass that. */
  EditorPanel.prototype.buildStructureSection = function (descriptor) {
    var section = document.createElement('div');
    section.className = 'kd-editor-section';
    var heading = document.createElement('h3');
    heading.textContent = '\u7ec4\u4ef6\u7ed3\u6784';
    section.appendChild(heading);

    var session = descriptor.session;
    var status = document.createElement('p');
    status.className = 'kd-editor-empty';
    status.hidden = true;

    function showStatus(message) {
      status.textContent = message;
      status.hidden = false;
    }

    var deleteButton = document.createElement('button');
    deleteButton.type = 'button';
    deleteButton.className = 'kd-editor-action-button kd-editor-action-danger';
    deleteButton.textContent = '\u5220\u9664\u6b64\u7ec4\u4ef6';
    deleteButton.addEventListener('click', function () {
      if (!session) return;
      var result = session.removeSelectedComponent();
      if (!result.ok) {
        showStatus('\u5220\u9664\u5931\u8d25\uff0c\u8bf7\u91cd\u65b0\u9009\u62e9\u753b\u9762\u4e2d\u7684\u5185\u5bb9\u540e\u91cd\u8bd5\u3002');
      }
    });
    section.appendChild(deleteButton);

    var imageUrlInput = document.createElement('input');
    imageUrlInput.type = 'text';
    imageUrlInput.className = 'kd-editor-insert-input';
    imageUrlInput.placeholder = 'data:image/... (\u4ec5\u652f\u6301 data URI\uff0c\u4e0d\u652f\u6301\u8fdc\u7a0b\u56fe\u7247)';
    var imageUrlButton = document.createElement('button');
    imageUrlButton.type = 'button';
    imageUrlButton.className = 'kd-editor-action-button';
    imageUrlButton.textContent = '\u63d2\u5165\u56fe\u7247';
    imageUrlButton.addEventListener('click', function () {
      if (!session) return;
      var result = session.insertImageAfterSelected(imageUrlInput.value.trim(), '');
      if (!result.ok) {
        showStatus(
          result.error === 'image-exceeds-inline-size-limit'
            ? '\u56fe\u7247\u8d85\u8fc7 512 KiB \u5185\u8054\u4e0a\u9650\uff0c\u672a\u63d2\u5165\u3002'
            : result.error === 'only-data-uri-images-are-allowed'
              ? '\u53ea\u652f\u6301 data:image/... \u672c\u5730\u56fe\u7247\uff0c\u4e0d\u652f\u6301\u8fdc\u7a0b\u56fe\u7247\u94fe\u63a5\u3002'
              : '\u63d2\u5165\u5931\u8d25\uff0c\u8bf7\u91cd\u65b0\u9009\u62e9\u753b\u9762\u4e2d\u7684\u5185\u5bb9\u540e\u91cd\u8bd5\u3002'
        );
      } else {
        imageUrlInput.value = '';
      }
    });

    var imageFileInput = document.createElement('input');
    imageFileInput.type = 'file';
    imageFileInput.accept = 'image/*';
    imageFileInput.className = 'kd-editor-file-input';
    imageFileInput.addEventListener('change', function () {
      var file = imageFileInput.files && imageFileInput.files[0];
      imageFileInput.value = '';
      if (!file || !session) return;
      if (file.size > INLINE_IMAGE_MAX_BYTES) {
        showStatus('\u56fe\u7247\u8d85\u8fc7 512 KiB \u5185\u8054\u4e0a\u9650\uff0c\u672a\u63d2\u5165\u3002');
        return;
      }
      readFileAsDataUri(file).then(function (dataUri) {
        var result = session.insertImageAfterSelected(dataUri, file.name);
        if (!result.ok) {
          showStatus('\u63d2\u5165\u5931\u8d25\uff0c\u8bf7\u91cd\u65b0\u9009\u62e9\u753b\u9762\u4e2d\u7684\u5185\u5bb9\u540e\u91cd\u8bd5\u3002');
        }
      });
    });

    var imageRow = document.createElement('div');
    imageRow.className = 'kd-editor-field';
    var imageLabel = document.createElement('div');
    imageLabel.className = 'kd-editor-field-label';
    var imageLabelText = document.createElement('span');
    imageLabelText.textContent = '\u63d2\u5165\u56fe\u7247\uff08\u5f53\u524d\u7ec4\u4ef6\u4e4b\u540e\uff09';
    imageLabel.appendChild(imageLabelText);
    imageRow.appendChild(imageLabel);
    imageRow.appendChild(imageUrlInput);
    imageRow.appendChild(imageUrlButton);
    imageRow.appendChild(imageFileInput);
    section.appendChild(imageRow);

    var svgTextarea = document.createElement('textarea');
    svgTextarea.className = 'kd-editor-insert-textarea';
    svgTextarea.placeholder = '<svg ...>...</svg>';
    var svgButton = document.createElement('button');
    svgButton.type = 'button';
    svgButton.className = 'kd-editor-action-button';
    svgButton.textContent = '\u63d2\u5165 SVG';
    svgButton.addEventListener('click', function () {
      if (!session) return;
      var result = session.insertSvgAfterSelected(svgTextarea.value);
      if (!result.ok) {
        showStatus('SVG \u65e0\u6cd5\u89e3\u6790\u6216\u542b\u4e0d\u5141\u8bb8\u7684\u5185\u5bb9\uff0c\u672a\u63d2\u5165\u3002');
      } else {
        svgTextarea.value = '';
      }
    });

    var svgFileInput = document.createElement('input');
    svgFileInput.type = 'file';
    svgFileInput.accept = '.svg,image/svg+xml';
    svgFileInput.className = 'kd-editor-file-input';
    svgFileInput.addEventListener('change', function () {
      var file = svgFileInput.files && svgFileInput.files[0];
      svgFileInput.value = '';
      if (!file || !session) return;
      readFileAsText(file).then(function (text) {
        var result = session.insertSvgAfterSelected(text);
        if (!result.ok) {
          showStatus('SVG \u65e0\u6cd5\u89e3\u6790\u6216\u542b\u4e0d\u5141\u8bb8\u7684\u5185\u5bb9\uff0c\u672a\u63d2\u5165\u3002');
        }
      });
    });

    var svgRow = document.createElement('div');
    svgRow.className = 'kd-editor-field';
    var svgLabel = document.createElement('div');
    svgLabel.className = 'kd-editor-field-label';
    var svgLabelText = document.createElement('span');
    svgLabelText.textContent = '\u63d2\u5165 SVG\uff08\u5f53\u524d\u7ec4\u4ef6\u4e4b\u540e\uff09';
    svgLabel.appendChild(svgLabelText);
    svgRow.appendChild(svgLabel);
    svgRow.appendChild(svgTextarea);
    svgRow.appendChild(svgButton);
    svgRow.appendChild(svgFileInput);
    section.appendChild(svgRow);

    section.appendChild(status);
    return section;
  };

  EditorPanel.prototype.showField = function (descriptor) {
    this.mount();
    this.titleNode.textContent = descriptor.title;
    this.kindNode.textContent = descriptor.kind;
    this.bindingNode.textContent = descriptor.binding;

    var contentSection = document.createElement('div');
    contentSection.className = 'kd-editor-section';
    var h3 = document.createElement('h3');
    h3.textContent = descriptor.title;
    var field = document.createElement('div');
    field.className = 'kd-editor-field';
    var label = document.createElement('div');
    label.className = 'kd-editor-field-label';
    var labelText = document.createElement('span');
    labelText.textContent = '\u5f53\u524d\u5185\u5bb9';
    var limit = document.createElement('span');
    limit.className = 'kd-editor-field-limit';
    limit.textContent = descriptor.value.length + ' \u5b57\u7b26';
    label.appendChild(labelText);
    label.appendChild(limit);
    var readonly = document.createElement('div');
    readonly.className = 'kd-editor-readonly';
    readonly.setAttribute('aria-readonly', 'true');
    readonly.textContent = descriptor.value;
    field.appendChild(label);
    field.appendChild(readonly);
    contentSection.appendChild(h3);
    contentSection.appendChild(field);

    var constraintsSection = document.createElement('div');
    constraintsSection.className = 'kd-editor-section';
    var constraintsHeading = document.createElement('h3');
    constraintsHeading.textContent = '\u5b57\u6bb5\u7ea6\u675f';
    var list = document.createElement('ul');
    list.className = 'kd-editor-constraints';
    ['\u5728\u753b\u9762\u4e0a\u76f4\u63a5\u70b9\u51fb\u5e76\u8f93\u5165\u4ee5\u4fee\u6539\u6b64\u5b57\u6bb5\u3002', '\u9762\u677f\u53ea\u955c\u50cf\u5f53\u524d\u503c\uff0c\u4e0d\u63d0\u4f9b\u7b2c\u4e8c\u4e2a\u8f93\u5165\u5165\u53e3\u3002', '\u6d4f\u89c8\u5668\u4fee\u6539\u540e\u4fdd\u6301\u201c\u5f85\u91cd\u65b0\u9a8c\u8bc1\u201d\u3002'].forEach(function (text) {
      var li = document.createElement('li');
      li.textContent = text;
      list.appendChild(li);
    });
    constraintsSection.appendChild(constraintsHeading);
    constraintsSection.appendChild(list);

    this.body.innerHTML = '';
    this.body.appendChild(contentSection);
    this.body.appendChild(this.buildStyleSection(descriptor));
    if (descriptor.component) {
      this.body.appendChild(this.buildStructureSection(descriptor));
    }
    this.body.appendChild(constraintsSection);

    var sourceNodes = [];
    if (descriptor.sources && descriptor.sources.length) {
      descriptor.sources.forEach(function (source) {
        var section = document.createElement('div');
        section.className = 'kd-editor-section';
        var heading = document.createElement('h3');
        heading.textContent = '\u6765\u6e90\u8ffd\u8e2a';
        var block = document.createElement('div');
        block.className = 'kd-editor-source-block';
        var id = document.createElement('div');
        id.className = 'kd-editor-source-id';
        id.textContent = source.id;
        var excerpt = document.createElement('p');
        excerpt.className = 'kd-editor-source-excerpt';
        excerpt.textContent = source.sourceExcerpt || '';
        var state = document.createElement('span');
        state.className = 'kd-editor-source-state' + (descriptor.changed ? ' is-pending' : '');
        state.textContent = descriptor.changed
          ? '\u4fee\u6539\u540e\u5f85\u6765\u6e90\u590d\u6838'
          : '\u6765\u6e90\u5df2\u9a8c\u8bc1';
        block.appendChild(id);
        block.appendChild(excerpt);
        block.appendChild(state);
        section.appendChild(heading);
        section.appendChild(block);
        sourceNodes.push(section);
      });
    } else {
      var noSource = document.createElement('p');
      noSource.className = 'kd-editor-empty';
      noSource.textContent = '\u6b64\u5b57\u6bb5\u6ca1\u6709\u5173\u8054\u7684\u6765\u6e90\u8bb0\u5f55\u3002';
      sourceNodes.push(noSource);
    }
    var permissionSection = document.createElement('div');
    permissionSection.className = 'kd-editor-section';
    var permissionHeading = document.createElement('h3');
    permissionHeading.textContent = '\u6765\u6e90\u6743\u9650';
    var permissionList = document.createElement('ul');
    permissionList.className = 'kd-editor-constraints';
    ['\u6d4f\u89c8\u5668\u4e0d\u80fd\u7f16\u8f91\u3001\u5220\u9664\u6216\u65b0\u5efa source ref\u3002', '\u6b63\u5f0f\u5347\u7ea7\u9700\u8981\u63d0\u4f9b\u652f\u6301\u65b0\u503c\u7684\u66f4\u65b0\u6765\u6e90\u3002'].forEach(function (text) {
      var li = document.createElement('li');
      li.textContent = text;
      permissionList.appendChild(li);
    });
    permissionSection.appendChild(permissionHeading);
    permissionSection.appendChild(permissionList);
    sourceNodes.push(permissionSection);
    this.body.appendChild(this.buildCollapsibleSection('\u6765\u6e90', sourceNodes));

    var validationNodes = [
      this.buildValidationRow('\u5b57\u6bb5\u89c4\u5219', '\u7c7b\u578b\u548c\u57fa\u672c\u683c\u5f0f\u68c0\u67e5\u901a\u8fc7', false),
      this.buildValidationRow(
        '\u6765\u6e90\u8986\u76d6',
        descriptor.changed ? '\u4fee\u6539\u5b57\u6bb5\u7b49\u5f85\u6b63\u5f0f\u6765\u6e90\u590d\u6838' : '\u6240\u6709\u5b57\u6bb5\u6765\u6e90\u5df2\u9a8c\u8bc1',
        descriptor.changed
      ),
    ];
    validationNodes.push(
      this.buildValidationRow(
        '\u6587\u6863\u72b6\u6001',
        descriptor.editorState === 'verified' ? '\u5df2\u9a8c\u8bc1' : '\u5f85\u91cd\u65b0\u9a8c\u8bc1',
        descriptor.editorState !== 'verified'
      )
    );
    this.body.appendChild(this.buildCollapsibleSection('\u6821\u9a8c', validationNodes));
  };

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

  function EditSession(badge, panel) {
    this.badge = badge;
    this.panel = panel;
    this.editing = false;
    this.firstEditDone = (
      document.body.getAttribute('data-editor-state') !== 'verified'
    );
    this.history = [];
    this.historyIndex = -1;
    this.changedBindings = {};
    this.originalValues = new Map();
    this.selectedNode = null;
    this.selectedLockedKey = null;
    this.selectedInsertedNode = null;
  }

  EditSession.prototype.blocked = function () {
    return document.body.getAttribute('data-editor-state') === 'integrity-error';
  };

  EditSession.prototype.toggle = function () {
    if (this.blocked()) return;
    if (this.editing) this.stop();
    else this.start();
  };

  EditSession.prototype.lockedNodes = function () {
    return Array.prototype.slice.call(
      document.querySelectorAll('[id^="kd-locked\\:"]')
    );
  };

  EditSession.prototype.insertedNodes = function () {
    return Array.prototype.slice.call(
      document.querySelectorAll('[data-kd-inserted]')
    );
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
      node.addEventListener('focus', function () {
        self.selectNode(node);
      });
      node.addEventListener('click', function () {
        self.selectNode(node);
      });
    });
    this.lockedNodes().forEach(function (node) {
      node.addEventListener('click', function () {
        self.selectLocked(node);
      });
    });
    this.bindInsertedNodeSelection(this.insertedNodes());
    document.body.setAttribute('data-kd-panel-open', 'true');
    this.refreshPanel();
    this.updateStatus();
    if (typeof window.__kdRefit === 'function') window.__kdRefit();
  };

  EditSession.prototype.bindInsertedNodeSelection = function (nodes) {
    var self = this;
    nodes.forEach(function (node) {
      if (node.__kdSelectionBound) return;
      node.__kdSelectionBound = true;
      node.addEventListener('click', function () {
        self.selectInserted(node);
      });
    });
  };

  EditSession.prototype.stop = function () {
    this.editing = false;
    document.body.classList.remove('kd-editing');
    document.body.removeAttribute('data-kd-panel-open');
    this.selectedNode = null;
    this.selectedLockedKey = null;
    this.selectedInsertedNode = null;
    editableBindingNodes().forEach(function (node) {
      node.setAttribute('contenteditable', 'false');
      node.classList.remove('kd-field-selected');
    });
    this.lockedNodes().forEach(function (node) {
      node.classList.remove('kd-field-selected');
    });
    this.insertedNodes().forEach(function (node) {
      node.classList.remove('kd-field-selected');
    });
    this.updateStatus();
    if (typeof window.__kdRefit === 'function') window.__kdRefit();
  };

  EditSession.prototype.clearSelectionHighlight = function () {
    editableBindingNodes().forEach(function (candidate) {
      candidate.classList.remove('kd-field-selected');
    });
    this.lockedNodes().forEach(function (candidate) {
      candidate.classList.remove('kd-field-selected');
    });
    this.insertedNodes().forEach(function (candidate) {
      candidate.classList.remove('kd-field-selected');
    });
  };

  /* Called when navigating to a different slide via the prev/next
   * buttons (or nav dots): the previously selected field's node is about
   * to become invisible (only the active `.slide` is interactable), so
   * the panel would otherwise keep showing stale content for a field the
   * user can no longer see or edit. */
  EditSession.prototype.deselectAll = function () {
    this.selectedNode = null;
    this.selectedLockedKey = null;
    this.selectedInsertedNode = null;
    this.clearSelectionHighlight();
    this.refreshPanel();
  };

  EditSession.prototype.selectNode = function (node) {
    if (this.blocked()) return;
    this.selectedNode = node;
    this.selectedLockedKey = null;
    this.selectedInsertedNode = null;
    this.clearSelectionHighlight();
    node.classList.add('kd-field-selected');
    this.refreshPanel();
  };

  EditSession.prototype.selectLocked = function (node) {
    if (this.blocked()) return;
    var pair = decodePairId(node.id, 'kd-locked');
    this.selectedNode = null;
    this.selectedInsertedNode = null;
    this.selectedLockedKey = pair ? pair.key : node.id;
    this.clearSelectionHighlight();
    node.classList.add('kd-field-selected');
    this.refreshPanel();
  };

  EditSession.prototype.selectInserted = function (node) {
    if (this.blocked()) return;
    this.selectedNode = null;
    this.selectedLockedKey = null;
    this.selectedInsertedNode = node;
    this.clearSelectionHighlight();
    node.classList.add('kd-field-selected');
    this.refreshPanel();
  };

  EditSession.prototype.fieldDescriptor = function () {
    var node = this.selectedNode;
    if (!node) return null;
    var binding = node.getAttribute('data-kd-binding') || '';
    var policyRef = node.getAttribute('data-kd-policy') || '';
    var doc = getEditorDocData();
    var map = doc ? sourceBindingMap(doc) : {};
    var sourceIds = map[binding] || [];
    var sources = sourceIds.map(function (id) {
      return sourceRecordById(doc, id);
    }).filter(Boolean);
    var changed = Object.prototype.hasOwnProperty.call(this.changedBindings, binding);
    var kindLabel = policyRef.replace(/-v1$/, '').replace(/-data$/, '').toUpperCase();
    return {
      title: node.getAttribute('aria-label') || binding,
      kind: kindLabel || 'FIELD',
      binding: binding,
      value: readNodeText(node) || '',
      sources: sources,
      changed: changed,
      editorState: document.body.getAttribute('data-editor-state') || 'verified',
      component: closestEditableComponent(node),
    };
  };

  EditSession.prototype.refreshPanel = function () {
    if (!this.panel) return;
    if (this.blocked()) {
      this.panel.showDiagnostic(this.selectedNode ? this.selectedNode.getAttribute('data-kd-binding') : '');
      return;
    }
    if (this.selectedLockedKey) {
      this.panel.showLocked(this.selectedLockedKey);
      return;
    }
    if (this.selectedInsertedNode) {
      this.panel.showInserted(this);
      return;
    }
    var descriptor = this.fieldDescriptor();
    if (!descriptor) {
      this.panel.showEmpty();
      return;
    }
    descriptor.session = this;
    this.panel.showField(descriptor);
  };

  /* Structural edits (component removal/insertion) and style-only edits
   * deliberately do NOT synthesize a fake `changedBindings` entry: that
   * provenance array's `binding` field must resolve to exactly one
   * registered EditorDoc leaf binding (kingdee_slide/editor/schema.py's
   * `leaf_binding_owners` check) -- component removal deletes bindings
   * entirely, inserted images/SVG never had a binding to begin with, and
   * a style-only edit to an existing binding does not change that
   * binding's bound *value* (schema-tracked dimension). Inventing a
   * binding string outside that registry would make the saved file fail
   * to reparse. The downgrade itself (verified -> validation-required,
   * clearing the three hashes) is the correct and sufficient signal --
   * it already means "no longer exactly what the generator produced". */
  EditSession.prototype.recordStructuralChange = function () {
    if (!this.firstEditDone) this.downgradeOnFirstEdit();
    this.updateStatus();
  };

  function allFragmentPartitionComponentIds(doc) {
    var partitions = doc && doc.fragmentPartitions;
    var families = partitions && Array.isArray(partitions.families) ? partitions.families : [];
    var ids = {};
    families.forEach(function (family) {
      (Array.isArray(family.fragments) ? family.fragments : []).forEach(function (fragment) {
        if (fragment.componentId) ids[fragment.componentId] = true;
      });
      if (family.familyKind === 'multi-component' && Array.isArray(family.inputMemberIds)) {
        family.inputMemberIds.forEach(function (id) { ids[id] = true; });
      }
    });
    return Object.keys(ids);
  }

  function anyFragmentPartitionComponentIsMissingFromDom(doc) {
    return allFragmentPartitionComponentIds(doc).some(function (id) {
      return !document.querySelector('[data-component-id="' + id + '"]');
    });
  }

  EditSession.prototype.removeSelectedComponent = function () {
    if (this.blocked()) return { ok: false, error: 'session-blocked' };
    if (this.selectedInsertedNode) {
      var insertedNode = this.selectedInsertedNode;
      if (!insertedNode.parentNode) return { ok: false, error: 'nothing-selected' };
      var insertedParent = insertedNode.parentNode;
      var insertedNextSibling = insertedNode.nextSibling;
      insertedParent.removeChild(insertedNode);
      this.pushHistory({
        type: 'remove-component',
        parent: insertedParent,
        nextSibling: insertedNextSibling,
        node: insertedNode,
      });
      this.selectedInsertedNode = null;
      this.recordStructuralChange();
      this.refreshPanel();
      return { ok: true };
    }
    var component = this.selectedNode ? closestEditableComponent(this.selectedNode) : null;
    if (!component || !component.parentNode) {
      return { ok: false, error: 'no-eligible-component-selected' };
    }
    /* Every component in an identity.version=1 structured document is
     * always registered in at least one fragmentPartitions family
     * (multi-component tracks full per-slide component membership even
     * when a slide never actually needed splitting; single-collection
     * additionally tracks any items/steps-bearing component) -- this is
     * unconditional provenance bookkeeping, not something that only
     * exists for content that was actually split. fragmentPartitions is
     * generation-time, browser-immutable structural authority (the
     * design's own invariant: "浏览器不可编辑...不能从当前 DOM 自动补写"),
     * so removal is allowed to proceed live (preview, undo/redo, delete a
     * freshly-inserted item) but -- exactly like inserted images/SVG --
     * blocks save until undone. See save()'s guard, which is the single
     * authority for this, not a separate flag threaded through undo/redo. */
    var parent = component.parentNode;
    var nextSibling = component.nextSibling;
    parent.removeChild(component);
    this.pushHistory({
      type: 'remove-component',
      parent: parent,
      nextSibling: nextSibling,
      node: component,
    });
    this.selectedNode = null;
    this.recordStructuralChange();
    this.refreshPanel();
    return { ok: true };
  };

  EditSession.prototype.insertAfterSelectedComponent = function (fragmentNode) {
    if (this.blocked()) return false;
    var component = this.selectedNode ? closestEditableComponent(this.selectedNode) : null;
    if (!component || !component.parentNode) return false;
    var referenceNode = component.nextSibling;
    component.parentNode.insertBefore(fragmentNode, referenceNode);
    this.bindInsertedNodeSelection([fragmentNode]);
    this.pushHistory({
      type: 'insert-node',
      parent: component.parentNode,
      referenceNode: referenceNode,
      node: fragmentNode,
    });
    this.recordStructuralChange();
    this.selectInserted(fragmentNode);
    return true;
  };

  EditSession.prototype.insertImageAfterSelected = function (dataUri, altText) {
    if (!/^data:image\//i.test(dataUri)) {
      return { ok: false, error: 'only-data-uri-images-are-allowed' };
    }
    if (dataUriByteLength(dataUri) > INLINE_IMAGE_MAX_BYTES) {
      return { ok: false, error: 'image-exceeds-inline-size-limit' };
    }
    var figure = document.createElement('figure');
    figure.setAttribute('data-kd-inserted', 'image');
    var img = document.createElement('img');
    img.src = dataUri;
    img.alt = altText || '';
    figure.appendChild(img);
    var inserted = this.insertAfterSelectedComponent(figure);
    return inserted ? { ok: true } : { ok: false, error: 'no-eligible-component-selected' };
  };

  EditSession.prototype.insertSvgAfterSelected = function (rawMarkup) {
    var sanitized = sanitizeSvgFragment(rawMarkup);
    if (!sanitized) return { ok: false, error: 'invalid-or-unsafe-svg' };
    var figure = document.createElement('figure');
    figure.className = 'kd-inserted-svg';
    figure.setAttribute('data-kd-inserted', 'svg');
    figure.innerHTML = sanitized;
    var inserted = this.insertAfterSelectedComponent(figure);
    return inserted ? { ok: true } : { ok: false, error: 'no-eligible-component-selected' };
  };

  var ALLOWED_TEXT_STYLE_PROPERTIES = {
    color: true, fontSize: true, fontFamily: true, fontWeight: true,
  };

  EditSession.prototype.applyTextStyle = function (styles) {
    if (this.blocked() || !this.selectedNode) return false;
    var node = this.selectedNode;
    var changedAny = false;
    Object.keys(styles || {}).forEach(function (property) {
      if (!ALLOWED_TEXT_STYLE_PROPERTIES[property]) return;
      var value = styles[property];
      if (value) {
        node.style[property] = value;
      } else {
        node.style[property] = '';
      }
      changedAny = true;
    });
    if (!changedAny) return false;
    this.recordStructuralChange();
    this.refreshPanel();
    return true;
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
    this.refreshPanel();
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
    if (entry.type === 'remove-component') {
      entry.parent.insertBefore(entry.node, entry.nextSibling);
      this.historyIndex -= 1;
      this.refreshPanel();
      this.updateStatus();
      return;
    }
    if (entry.type === 'insert-node') {
      if (entry.node.parentNode) entry.node.parentNode.removeChild(entry.node);
      this.historyIndex -= 1;
      this.refreshPanel();
      this.updateStatus();
      return;
    }
    entry.node.textContent = entry.before;
    this.markChanged(entry.node, entry.before);
    if (entry.node.classList.contains('metric-value')) {
      var undoGrid = entry.node.closest('.metric-grid');
      if (undoGrid) recomputeMetricGridFontSize(undoGrid);
    }
    this.historyIndex -= 1;
    this.selectNode(entry.node);
    this.updateStatus();
  };

  EditSession.prototype.redo = function () {
    if (this.blocked() || this.historyIndex >= this.history.length - 1) return;
    this.historyIndex += 1;
    var entry = this.history[this.historyIndex];
    if (entry.type === 'remove-component') {
      if (entry.node.parentNode) entry.node.parentNode.removeChild(entry.node);
      this.refreshPanel();
      this.updateStatus();
      return;
    }
    if (entry.type === 'insert-node') {
      entry.parent.insertBefore(entry.node, entry.referenceNode);
      this.refreshPanel();
      this.updateStatus();
      return;
    }
    entry.node.textContent = entry.after;
    this.markChanged(entry.node, entry.after);
    if (entry.node.classList.contains('metric-value')) {
      var redoGrid = entry.node.closest('.metric-grid');
      if (redoGrid) recomputeMetricGridFontSize(redoGrid);
    }
    this.selectNode(entry.node);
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
      '[data-kd-prev-slide]',
      '[data-kd-next-slide]',
      '[data-kd-editor-root]',
      '.nav-dots',
      '.progress-bar',
    ].forEach(function (selector) {
      Array.prototype.slice.call(clone.querySelectorAll(selector)).forEach(
        function (node) { node.remove(); }
      );
    });
    Array.prototype.slice.call(
      clone.querySelectorAll('.kd-field-selected')
    ).forEach(function (node) { node.classList.remove('kd-field-selected'); });
    var cloneBody = clone.querySelector('body');
    if (cloneBody) cloneBody.removeAttribute('data-kd-panel-open');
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
    /* A deleted component must also disappear from the embedded
     * EditorDoc, not just the live DOM -- reconcile_editor_doc_and_dom's
     * strict component-count check (kingdee_slide/editor/reconcile.py)
     * would otherwise reject the saved file as "StaticSnapshot does not
     * match EditorDoc" the moment anyone tries to reopen or CLI-revalidate
     * it. Driven off *current* DOM component ids (not a history replay),
     * so it is correct regardless of how many deletes/undos happened in
     * this session. */
    var slideSectionsById = {};
    Array.prototype.slice.call(clone.querySelectorAll('section.slide')).forEach(
      function (section) {
        if (section.id) slideSectionsById[section.id] = section;
      }
    );
    doc.slides = (doc.slides || []).map(function (slide) {
      var section = slideSectionsById[slide.id];
      if (!section || !Array.isArray(slide.components)) return slide;
      var existingComponentIds = {};
      Array.prototype.slice.call(section.querySelectorAll('[data-component-id]')).forEach(
        function (node) {
          existingComponentIds[node.getAttribute('data-component-id')] = true;
        }
      );
      var keptComponents = slide.components.filter(function (component) {
        return existingComponentIds[component.id];
      });
      if (keptComponents.length === slide.components.length) return slide;
      return Object.assign({}, slide, { components: keptComponents });
    });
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

  /* Inserted images/SVG deliberately have no EditorDoc representation
   * (see the design memo) -- there is currently no schema-safe way to
   * carry them through save. Rather than either (a) silently dropping
   * them from the saved file, which would contradict what "插入" just
   * told the user happened, or (b) saving a file that fails to reparse,
   * save is a hard block with a clear, honest message until inserted
   * content is either removed or a follow-up gives it a real EditorDoc
   * representation. Preview/undo/redo/select-then-delete all still work
   * live in the browser session regardless of this save restriction.
   *
   * The same restriction applies to deleted components: every component
   * in an identity.version=1 structured document is unconditionally
   * registered in a fragmentPartitions family (see
   * removeSelectedComponent's comment), so removing any component makes
   * the file unable to reopen/reparse until the deletion is undone. */
  EditSession.prototype.save = function () {
    if (this.blocked()) return;
    if (this.insertedNodes().length > 0) {
      this.badge.textContent = '\u63d2\u5165\u7684\u56fe\u7247/SVG\u65e0\u6cd5\u968f\u5f53\u524d\u4fdd\u5b58\u5199\u5165\uff0c\u8bf7\u5148\u5220\u9664\u63d2\u5165\u5185\u5bb9\u540e\u91cd\u8bd5';
      this.badge.className = 'kd-structured-badge kd-structured-badge-warning';
      this.badge.removeAttribute('title');
      return;
    }
    var currentDoc = getEditorDocData();
    if (currentDoc && anyFragmentPartitionComponentIsMissingFromDom(currentDoc)) {
      this.badge.textContent = '\u5220\u9664\u7684\u7ec4\u4ef6\u65e0\u6cd5\u968f\u5f53\u524d\u4fdd\u5b58\u5199\u5165\uff0c\u8bf7\u5148\u64a4\u9500\u5220\u9664\u540e\u91cd\u8bd5';
      this.badge.className = 'kd-structured-badge kd-structured-badge-warning';
      this.badge.removeAttribute('title');
      return;
    }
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

  /* A crisp, unambiguous "download" glyph (arrow into an open tray) --
   * the previous plain Unicode character (U+2913, "downwards arrow with
   * double stroke") rendered too faint/unclear to read as "save" at this
   * button's 34px size in several fonts. Inline SVG rather than a font
   * glyph so it renders identically everywhere without depending on
   * font coverage; same path data as the approved UI prototype design's
   * own `i-download` icon (docs/superpowers/specs/2026-07-24-editor-doc-
   * ui-prototype-design.md), so this stays visually consistent with that
   * reviewed icon set rather than inventing a new one. */
  function buildDownloadIcon() {
    var svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('width', '18');
    svg.setAttribute('height', '18');
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('fill', 'none');
    svg.setAttribute('stroke', 'currentColor');
    svg.setAttribute('stroke-width', '2');
    svg.setAttribute('stroke-linecap', 'round');
    svg.setAttribute('stroke-linejoin', 'round');
    [
      'M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4',
      'm7 10 5 5 5-5',
      'M12 15V3',
    ].forEach(function (d) {
      var path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
      path.setAttribute('d', d);
      svg.appendChild(path);
    });
    return svg;
  }

  function setupEditTransaction(badge, nav) {
    var panel = new EditorPanel();
    var session = new EditSession(badge, panel);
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
    save.appendChild(buildDownloadIcon());
    save.addEventListener('click', function () { session.save(); });

    if (!session.blocked()) {
      document.body.appendChild(toggle);
      document.body.appendChild(save);
    }

    /* Requested convenience while editing: jumping between nav dots to
     * edit a different slide was fiddly once a field is selected and the
     * inspector panel is open. These sit right next to the edit toggle,
     * only appear once editing is active (see editor/styles.css's
     * `body.kd-editing .kd-structured-prev/-next` rule), and always
     * deselect the current field first so the panel never keeps showing
     * a field from a page that just became invisible. */
    if (nav && !session.blocked()) {
      var prev = document.createElement('button');
      prev.type = 'button';
      prev.className = 'kd-structured-prev';
      prev.setAttribute('data-kd-prev-slide', 'true');
      prev.setAttribute('aria-label', '\u4e0a\u4e00\u9875');
      prev.textContent = '\u2039';
      prev.addEventListener('click', function () {
        nav.show(nav.currentIndex() - 1);
      });

      var next = document.createElement('button');
      next.type = 'button';
      next.className = 'kd-structured-next';
      next.setAttribute('data-kd-next-slide', 'true');
      next.setAttribute('aria-label', '\u4e0b\u4e00\u9875');
      next.textContent = '\u203a';
      next.addEventListener('click', function () {
        nav.show(nav.currentIndex() + 1);
      });

      /* Any navigation -- via these buttons, the nav dots, or
       * ArrowLeft/ArrowRight -- goes through the single `show` closure
       * inside buildNavigation(), which calls this same hook; deselecting
       * here (rather than only on these two buttons' own click) means the
       * inspector panel never keeps showing a field from a page the user
       * just navigated away from, no matter which of the three
       * navigation paths they used. */
      nav.show.afterNavigate = function () {
        if (session.editing) session.deselectAll();
        prev.disabled = nav.currentIndex() <= 0;
        next.disabled = nav.currentIndex() >= nav.slideCount - 1;
      };
      prev.disabled = nav.currentIndex() <= 0;
      next.disabled = nav.currentIndex() >= nav.slideCount - 1;

      document.body.appendChild(prev);
      document.body.appendChild(next);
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
