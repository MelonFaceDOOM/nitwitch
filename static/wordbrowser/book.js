// Rare words browser: one book's lists. Data comes from /rarewords/api/...,
// one page of a list at a time, already filtered by the rarity setting and in
// reading order; everything is built with DOM calls (no innerHTML), since it
// is book text.
(function () {
  'use strict';

  const cfg = JSON.parse(document.getElementById('rw-config').textContent);
  const PAGE = cfg.page;
  const CUTOFF_KEY = 'rarewords.cutoff.v1';
  const WHAT = {
    words: ['rare word', 'rare words'], phrases: ['phrase', 'phrases'], senses: ['old meaning', 'old meanings'],
  };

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
  const pages = {};          // 'name|cutoff' -> {entries: [...], total: n or null, loading}
  const firstUses = {};      // name -> {lemma: use|null}
  let current = null;
  let rendered = 0;          // entries of the current list on the page
  let cutoff = parseFloat(localStorage.getItem(CUTOFF_KEY)) || cfg.cutoff;
  if (!cfg.presets.some((p) => p.value === cutoff)) cutoff = cfg.cutoff;  // a setting no longer offered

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
    if (use.full_title && use.full_title !== use.title) where.title = use.full_title;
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
    // The headword leads to its page: every book that lists it, by meaning.
    const word = el('a', 'rw-word', entry.printed || entry.lemma);
    word.href = cfg.urls.word.replace('LEMMA', encodeURIComponent(entry.lemma));
    head.append(word);
    if (entry.printed) head.append(el('span', 'rw-headword', '(' + entry.lemma + ')'));
    for (const label of entry.labels || []) head.append(el('span', 'rw-tag', label));
    if (entry.known !== null && entry.known !== undefined) {
      const k = el('span', 'rw-known', 'known by ' + percent(entry.known));
      k.title = 'Share of people who know this word';
      head.append(k);
    }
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
      else if (entry.definition.usual) {
        const note = el('span', 'rw-def-note', ' (its usual meaning)');
        note.title = 'The definition this word has in most books; no sentence of this book was judged.';
        def.append(note);
      }
      box.append(def);
    }
    if (entry.built_from) {
      const from = el('p', 'rw-meta');
      from.append('built from ', el('b', null, entry.built_from));
      box.append(from);
    }

    if (cfg.hathi) {
      box.append(pagesNode(entry));
      return box;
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

  // A book known by word counts: the scan pages a word is on, linked to
  // HathiTrust where it shows the pages, and a search for the word there.
  function pagesNode(entry) {
    const p = el('p', 'rw-meta rw-pages');
    const pages = entry.pages || [];
    const view = cfg.hathi.view !== 'search';
    p.append(plural(entry.count, 'use') + ' on ' + plural(entry.places, 'scan page') + (pages.length ? ': ' : ''));
    pages.forEach(([seq, uses], i) => {
      if (i) p.append(', ');
      const label = String(seq) + (uses > 1 ? ' (' + uses + ')' : '');
      if (view) {
        const a = el('a', null, label);
        a.href = cfg.hathi.page.replace('SEQ', encodeURIComponent(seq));
        p.append(a);
      } else {
        p.append(label);
      }
    });
    if (entry.places > pages.length) p.append(' and ' + (entry.places - pages.length) + ' more');
    p.append(' · ');
    const search = el('a', null, 'find it at HathiTrust');
    search.href = cfg.hathi.search.replace('WORD', encodeURIComponent(entry.printed || entry.lemma));
    p.append(search);
    return p;
  }

  function fillFirstUses(name, batch) {
    if (cfg.hathi) return;  // no sentences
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

  // The loaded pages of a list at the current setting (unscored lists ignore it).
  function keyOf(name) { return name + '|' + (cfg.scored.includes(name) ? cutoff : 'all'); }
  function state() {
    const key = keyOf(current);
    return pages[key] || (pages[key] = { entries: [], total: null, loading: false });
  }

  function load() {
    const name = current;
    const key = keyOf(name);
    const st = state();
    if (st.loading || (st.total !== null && st.entries.length >= st.total)) return;
    st.loading = true;
    const params = [['offset', st.entries.length]];
    if (cfg.scored.includes(name)) params.push(['cutoff', cutoff]);
    api('list', name, params).then((data) => {
      st.loading = false;
      st.total = data.total;
      st.entries.push(...data.entries);
      if (keyOf(current) === key) renderMore();
    }).catch((err) => {
      st.loading = false;
      if (keyOf(current) === key) els.status.textContent = err.message;
    });
  }

  // Shows the next entries already loaded, or asks for the next page.
  function renderMore() {
    const st = state();
    if (rendered < st.entries.length) {
      const batch = st.entries.slice(rendered, rendered + PAGE);
      const frag = document.createDocumentFragment();
      batch.forEach((entry) => frag.append(entryNode(current, entry)));
      els.entries.append(frag);
      rendered += batch.length;
      fillFirstUses(current, batch);
    } else if (st.total === null || st.entries.length < st.total) {
      load();
    }
    if (st.total === 0 && !els.entries.firstChild) {
      els.entries.append(el('p', 'rw-meta', 'Nothing in this list at this setting.'));
    }
    updateStatus();
  }

  function updateStatus() {
    const st = state();
    els.status.textContent = '';
    if (st.total === null) {
      els.status.textContent = 'Loading…';
      els.more.hidden = true;
      return;
    }
    const what = WHAT[current] || ['entry', 'entries'];
    const many = plural(st.total, what[0], what[1]);
    els.status.append(rendered < st.total ? rendered + ' of ' + many : many);
    els.more.hidden = rendered >= st.total;
  }

  // Every tab shows how many entries it holds at the current setting.
  function updateCounts() {
    for (const [name, info] of Object.entries(cfg.lists)) {
      const count = document.querySelector('[data-count-for="' + name + '"]');
      if (!count) continue;
      const shown = cfg.scored.includes(name) ? info.shown[String(cutoff)] : info.count;
      count.textContent = shown === undefined ? info.count : shown;
    }
  }

  function draw() {
    rendered = 0;
    els.entries.textContent = '';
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
    els.tabs.forEach((t) => t.classList.toggle('is-active', t.dataset.list === name));
    els.tabs.forEach((t) => t.setAttribute('aria-selected', t.dataset.list === name));
    const tab = document.querySelector('.rw-tab[data-list="' + name + '"]');
    els.about.textContent = tab ? tab.dataset.about : '';
    els.rarity.hidden = !cfg.scored.includes(name);
    history.replaceState(null, '', name === 'words' ? location.pathname : '#' + name);
    draw();
  }

  els.tabs.forEach((t) => t.addEventListener('click', () => select(t.dataset.list)));
  els.rarity.addEventListener('click', (ev) => {
    const a = ev.target.closest('[data-cutoff]');
    if (!a) return;
    ev.preventDefault();
    cutoff = parseFloat(a.dataset.cutoff);
    try { localStorage.setItem(CUTOFF_KEY, String(cutoff)); } catch (e) { /* ignore */ }
    setCutoffLinks();
    updateCounts();
    draw();
  });
  els.more.addEventListener('click', renderMore);
  if ('IntersectionObserver' in window) {
    new IntersectionObserver((seen) => {
      if (seen.some((s) => s.isIntersecting) && !els.more.hidden) renderMore();
    }, { rootMargin: '600px' }).observe(els.more);
  }

  setCutoffLinks();
  updateCounts();
  select(location.hash.slice(1) || 'words');
})();
