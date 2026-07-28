/*
 * Kingdee structured-editor read-only runtime.
 *
 * Scope (Task 6A minimal implementation): this script may only navigate
 * slides and report integrity status. It never sets `contenteditable`,
 * never writes to the DOM's data-kd-* authority attributes, and exposes no
 * save/patch/undo/redo/export entry point. Runs fully offline: no network
 * requests, no eval, no dynamic script injection.
 */
(function () {
  'use strict';

  function isInteractiveTarget(target) {
    var element = target instanceof Element ? target : null;
    if (!element) return false;
    return Boolean(element.closest('.nav-dot'));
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
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
