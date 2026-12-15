// Runs on every page (see templates/base.html).
(function () {
  'use strict';

  // ---- paper colour: beige or white, remembered across pages ------------
  // base.html applies a saved choice in <head>, before the first paint.
  const root = document.documentElement;
  const toggle = document.getElementById('paper-toggle');
  if (toggle) {
    toggle.setAttribute('aria-pressed', String(root.dataset.paper === 'white'));
    toggle.addEventListener('click', () => {
      const white = root.dataset.paper !== 'white';
      if (white) root.dataset.paper = 'white';
      else delete root.dataset.paper;
      toggle.setAttribute('aria-pressed', String(white));
      try {
        if (white) localStorage.setItem('nw-paper', 'white');
        else localStorage.removeItem('nw-paper');
      } catch (e) { /* private mode: the choice lasts for this page only */ }
    });
  }

  // ---- grid snapping ------------------------------------------------------
  // Boxes whose height depends on their content are rounded up to whole grid
  // units, so their bottom edges land on grid lines like their tops do. The
  // sheet is rounded too (+1px for its closing line).
  const BOXES = '.nw-panel, .article-content, .submit-comment-container, .infobox, .mn-panel';

  function unit() {
    return parseFloat(getComputedStyle(root).getPropertyValue('--unit')) || 26;
  }

  function snap() {
    const u = unit();
    document.querySelectorAll(BOXES).forEach((el) => {
      el.style.minHeight = '';
      const h = el.getBoundingClientRect().height;
      if (h) el.style.minHeight = Math.ceil(h / u - 0.01) * u + 'px';
    });
    const sheet = document.querySelector('.background-grid');
    if (sheet) {
      sheet.style.height = '';
      const h = sheet.getBoundingClientRect().height;
      sheet.style.height = Math.ceil((h - 1) / u - 0.01) * u + 1 + 'px';
    }
  }

  // For checking a page by hand: run gridCheck() in the browser console. It
  // lists the boxes whose edges miss a grid line.
  window.gridCheck = function () {
    const u = unit();
    const s = document.querySelector('.background-grid').getBoundingClientRect();
    const sel = '.nw-toggle, .nw-zig, .nw-moons svg, ' + BOXES +
      ', .comment-text-input, .submit-comment-button, .auth-form input, .auth-button';
    const off = [];
    document.querySelectorAll(sel).forEach((el) => {
      const r = el.getBoundingClientRect();
      if (!r.width) return;
      const edges = [r.left - s.left, r.top - s.top, r.right - s.left, r.bottom - s.top].map((v) => v / u);
      if (edges.some((v) => Math.abs(v - Math.round(v)) > 0.02)) {
        off.push(el.className + ': ' + edges.map((v) => v.toFixed(2)).join(', '));
      }
    });
    return { sheet: [(s.width - 1) / u, (s.height - 1) / u], off };
  };

  let queued = false;
  const later = () => {
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; snap(); });
  };
  snap();
  window.addEventListener('load', snap);
  window.addEventListener('resize', later);
  // Lists that fill in after load (rare words) change heights.
  new MutationObserver(later).observe(document.body, { childList: true, subtree: true });
  if (document.fonts) document.fonts.ready.then(snap);

  // Firefox (seen in 162) leaves bands of a long rare words page blank for a
  // few seconds when Back brings it out of its back-forward cache. An unload
  // listener keeps these pages out of that cache in Firefox only, so Back
  // loads them again, from the HTTP cache, and they are drawn whole.
  if (/\bFirefox\//.test(navigator.userAgent) && document.querySelector('.rw')) {
    window.addEventListener('unload', () => {});
  }
})();
