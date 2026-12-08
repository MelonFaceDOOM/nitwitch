// Rare words browser: one book's lists. Data comes from /rarewords/api/...;
// everything is built with DOM calls (no innerHTML), since it is book text.
(function () {
  'use strict';

  const cfg = JSON.parse(document.getElementById('rw-config').textContent);
  const PAGE = 50;
  const KNOWN_KEY = 'rarewords.known.v1';   // ["w:lemma", "s:lemma", ...]
  const CUTOFF_KEY = 'rarewords.cutoff.v1';

  const $ = (id) => document.getElementById(id);
  const els = {
    tabs: document.querySelectorAll('.rw-tab'),
    about: $('rw-about'),
    rarity: $('rw-rarity'),
    status: $('rw-status'),
    entries: $('rw-entries'),
    more: $('rw-more'),
  };

  // ------------------------------------------------------------ state
  const lists = {};          // name -> entries (as served)
  const firstUses = {};      // name -> {lemma: use|null}
  let current = null;
  let shown = [];            // entries of the current list after filtering
  let rendered = 0;
  let showKnown = false;
  let cutoff = parseFloat(localStorage.getItem(CUTOFF_KEY)) || cfg.cutoff;
  let known = new Set(readJSON(KNOWN_KEY, []));

  function readJSON(key, fallback) {
    try { return JSON.parse(localStorage.getItem(key)) || fallback; } catch (e) { return fallback; }
  }
  function saveKnown() {
    try { localStorage.setItem(KNOWN_KEY, JSON.stringify([...known])); } catch (e) { /* private mode */ }
  }
  // Knowing the word "want" is not knowing it once meant "lack".
  const knownKey = (name, entry) => (name === 'senses' ? 's:' : 'w:') + entry.lemma;

  function api(kind, name, params) {
    const url = new URL(cfg.urls[kind].replace('NAME', name), location.origin);
    url.searchParams.set('v', cfg.version);
    for (const [k, v] of params || []) url.searchParams.append(k, v);
    return fetch(url).then((r) => {
      if (r.status === 429) throw new Error('Too many requests. Wait a little and reload.');
      if (!r.ok) throw new Error('Could not load (' + r.status + ').');
      return r.json();
    });
  }

  // ------------------------------------------------------------ helpers
  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }
  const percent = (x) => Math.round(x * 100) + '%';
  const plural = (n, one, many) => n + ' ' + (n === 1 ? one : (many || one + 's'));

  // Positions count Unicode code points (Python), not UTF-16 units.
  function sentenceNode(use) {
    const p = el('p', 'rw-sentence');
    const chars = Array.from(use.sentence);
    const [a, b] = use.hit;
    if (use.before) p.append(el('span', 'rw-context', use.before + ' '));
    p.append(chars.slice(0, a).join(''));
    p.append(el('mark', 'rw-hit', chars.slice(a, b).join('')));
    p.append(chars.slice(b).join(''));
    if (use.after) p.append(el('span', 'rw-context', ' ' + use.after));
    return p;
  }

  function useNode(use) {
    const box = el('div', 'rw-use');
    box.append(sentenceNode(use));
    const where = el('p', 'rw-where');
    const title = use.title || ('Section ' + (use.section + 1));
    where.append(title + ' · ' + Math.round(use.pos * 100) + '% through ');
    if (use.before || use.after) {
      const toggle = el('button', 'mn-link-btn rw-context-toggle', 'more context');
      toggle.type = 'button';
      toggle.addEventListener('click', () => {
        const open = box.classList.toggle('rw-use--open');
        toggle.textContent = open ? 'less context' : 'more context';
      });
      where.append(toggle);
    }
    box.append(where);
    return box;
  }

  // ------------------------------------------------------------ entries
  function entryNode(name, entry) {
    const box = el('article', 'rw-entry');
    box.dataset.lemma = entry.lemma;

    const head = el('div', 'rw-entry-head');
    head.append(el('span', 'rw-word', entry.printed || entry.lemma));
    if (entry.printed) head.append(el('span', 'rw-headword', '(' + entry.lemma + ')'));
    for (const label of entry.labels || []) head.append(el('span', 'rw-tag', label));
    if (entry.known !== null && entry.known !== undefined) {
      const k = el('span', 'rw-known', 'known by ' + percent(entry.known));
      k.title = 'Share of people who know this word';
      head.append(k);
    }
    const isKnown = known.has(knownKey(name, entry));
    const kb = el('button', 'mn-link-btn rw-know', isKnown ? 'forget' : 'I know this');
    kb.type = 'button';
    kb.title = isKnown ? 'Show this again in every book' : 'Hide this in every book';
    kb.addEventListener('click', () => {
      const key = knownKey(name, entry);
      if (known.has(key)) known.delete(key); else known.add(key);
      saveKnown();
      box.remove();
      shown = shown.filter((e) => e !== entry);
      rendered = Math.max(0, rendered - 1);
      updateStatus();
    });
    head.append(kb);
    box.append(head);

    if (name === 'senses') {
      const def = el('p', 'rw-def');
      def.append(el('span', 'rw-def-note', 'once meant: '), entry.meaning);
      box.append(def);
      box.append(el('p', 'rw-meta',
        entry.count + ' of the ' + plural(entry.checked, 'use') + ' checked ' +
        (entry.count === 1 ? 'has' : 'have') + ' this meaning; the word is used ' +
        plural(entry.uses, 'time') + ' in all.'));
    } else if (entry.definition) {
      const def = el('p', 'rw-def');
      if (entry.definition.of) {
        def.append(el('span', 'rw-def-note', 'as '), el('i', null, entry.definition.of), ': ');
      }
      def.append(entry.definition.text);
      if (!entry.definition.fitted) def.append(el('span', 'rw-def-note', ' (general definition)'));
      box.append(def);
    }
    if (entry.built_from) {
      const from = el('p', 'rw-meta');
      from.append('built from ', el('b', null, entry.built_from));
      box.append(from);
    }

    const first = el('div', 'rw-first');
    box.append(first);
    const use = (firstUses[name] || {})[entry.lemma];
    if (use) first.append(useNode(use));

    const others = entry.places - 1;
    if (others > 0) {
      const more = el('button', 'mn-link-btn rw-more-uses',
        name === 'senses' ? plural(others, 'more use') + ' in this meaning'
                          : 'used ' + plural(others, 'more time'));
      more.type = 'button';
      const list = el('div', 'rw-uses');
      let offset = 1;
      more.addEventListener('click', () => {
        more.disabled = true;
        api('uses', name, [['lemma', entry.lemma], ['offset', offset]]).then((data) => {
          data.uses.forEach((u) => list.append(useNode(u)));
          offset = data.offset + data.size;
          const left = data.total - offset;
          more.disabled = left <= 0;
          more.textContent = left > 0 ? 'show ' + Math.min(left, data.size) + ' more' : '';
          if (left <= 0) more.remove();
        }).catch((err) => { more.disabled = false; more.textContent = err.message; });
      });
      box.append(list, more);
    }
    return box;
  }

  function fillFirstUses(name, batch) {
    const want = batch.filter((e) => !(e.lemma in (firstUses[name] = firstUses[name] || {})));
    const chunks = [];
    for (let i = 0; i < want.length; i += cfg.firstBatch) chunks.push(want.slice(i, i + cfg.firstBatch));
    chunks.forEach((chunk) => {
      api('first', name, chunk.map((e) => ['l', e.lemma])).then((found) => {
        Object.assign(firstUses[name], found);
        if (name !== current) return;
        for (const entry of chunk) {
          const use = found[entry.lemma];
          const box = els.entries.querySelector('.rw-entry[data-lemma="' + CSS.escape(entry.lemma) + '"] .rw-first');
          if (use && box && !box.firstChild) box.append(useNode(use));
        }
      }).catch(() => { /* sentences are optional; the list still works */ });
    });
  }

  function renderMore() {
    const batch = shown.slice(rendered, rendered + PAGE);
    const frag = document.createDocumentFragment();
    batch.forEach((entry) => frag.append(entryNode(current, entry)));
    els.entries.append(frag);
    rendered += batch.length;
    fillFirstUses(current, batch);
    updateStatus();
  }

  // ------------------------------------------------------------ filtering
  function filtered(name) {
    const scored = cfg.scored.includes(name);
    return (lists[name] || []).filter((e) => {
      if (scored && e.known !== null && e.known > cutoff + 1e-9) return false;
      return showKnown === known.has(knownKey(name, e));
    });
  }

  function hiddenKnownCount(name) {
    const scored = cfg.scored.includes(name);
    return (lists[name] || []).filter((e) =>
      known.has(knownKey(name, e)) && !(scored && e.known !== null && e.known > cutoff + 1e-9)).length;
  }

  function updateStatus() {
    els.status.textContent = '';
    if (!lists[current]) return;
    const total = shown.length;
    els.status.append(showKnown
      ? plural(total, 'entry', 'entries') + ' you marked as known. '
      : 'Showing ' + Math.min(rendered, total) + ' of ' + plural(total, 'entry', 'entries') + '. ');
    const hidden = hiddenKnownCount(current);
    if (hidden || showKnown) {
      const toggle = el('button', 'mn-link-btn',
        showKnown ? 'Back to the list' : plural(hidden, 'entry', 'entries') + ' you know hidden: show them');
      toggle.type = 'button';
      toggle.addEventListener('click', () => { showKnown = !showKnown; draw(); });
      els.status.append(toggle);
    }
    els.more.hidden = rendered >= total;
    const count = document.querySelector('[data-count-for="' + current + '"]');
    if (count && !showKnown) count.textContent = total;
  }

  function draw() {
    shown = filtered(current);
    rendered = 0;
    els.entries.textContent = '';
    if (!shown.length) {
      els.entries.append(el('p', 'rw-meta', showKnown
        ? 'Nothing here is marked as known.'
        : 'Nothing in this list at this setting.'));
    }
    renderMore();
  }

  // ------------------------------------------------------------ controls
  function setCutoffLinks() {
    els.rarity.querySelectorAll('[data-cutoff]').forEach((a) => {
      a.classList.toggle('is-active', Math.abs(parseFloat(a.dataset.cutoff) - cutoff) < 1e-9);
    });
  }

  function select(name) {
    if (!cfg.lists[name] || !cfg.lists[name].count) name = 'words';
    current = name;
    showKnown = false;
    els.tabs.forEach((t) => t.classList.toggle('is-active', t.dataset.list === name));
    els.tabs.forEach((t) => t.setAttribute('aria-selected', t.dataset.list === name));
    const tab = document.querySelector('.rw-tab[data-list="' + name + '"]');
    els.about.textContent = tab ? tab.dataset.about : '';
    els.rarity.hidden = !cfg.scored.includes(name);
    history.replaceState(null, '', name === 'words' ? location.pathname : '#' + name);
    if (lists[name]) { draw(); return; }
    els.entries.textContent = '';
    els.more.hidden = true;
    els.status.textContent = 'Loading…';
    api('list', name).then((entries) => {
      lists[name] = entries;
      if (current === name) draw();
    }).catch((err) => { if (current === name) els.status.textContent = err.message; });
  }

  els.tabs.forEach((t) => t.addEventListener('click', () => select(t.dataset.list)));
  els.rarity.addEventListener('click', (ev) => {
    const a = ev.target.closest('[data-cutoff]');
    if (!a) return;
    ev.preventDefault();
    cutoff = parseFloat(a.dataset.cutoff);
    try { localStorage.setItem(CUTOFF_KEY, String(cutoff)); } catch (e) { /* ignore */ }
    setCutoffLinks();
    draw();
  });
  els.more.addEventListener('click', renderMore);
  if ('IntersectionObserver' in window) {
    new IntersectionObserver((seen) => {
      if (seen.some((s) => s.isIntersecting) && !els.more.hidden) renderMore();
    }, { rootMargin: '600px' }).observe(els.more);
  }

  setCutoffLinks();
  select(location.hash.slice(1) || 'words');
})();
