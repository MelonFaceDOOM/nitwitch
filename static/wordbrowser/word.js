// Rare words browser: one word's page. The page is drawn on the server; this
// loads each book's sentences when its row is opened, reveals long lists,
// and opens the row a chart dot points to. Book text is added with DOM
// calls only (no innerHTML).
(function () {
  'use strict';

  const cfg = JSON.parse(document.getElementById('rw-config').textContent);
  const FIRST = 3;     // sentences shown when a row opens
  const MORE = 10;     // sentences per "show more"

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }
  const plural = (n, one, many) => n + ' ' + (n === 1 ? one : (many || one + 's'));

  function api(params) {
    const url = new URL(cfg.urls.uses, location.origin);
    url.searchParams.set('v', cfg.version);
    url.searchParams.set('w', cfg.lemma);
    for (const [k, v] of params) url.searchParams.set(k, v);
    return fetch(url).then((r) => {
      if (r.status === 429) throw new Error('Too many requests. Wait a little and try again.');
      if (!r.ok) throw new Error('Could not load (' + r.status + ').');
      return r.json();
    });
  }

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
    where.append((use.title || ('Section ' + (use.section + 1))) + ' · ' + Math.round(use.pos * 100) + '% through');
    if (use.unsure) {
      const mark = el('span', 'wp-unsure', ' · uncertain');
      mark.title = 'This sentence could be read in more than one meaning.';
      where.append(mark);
    }
    if (use.before || use.after) {
      const toggle = el('button', 'mn-link-btn rw-context-toggle', 'more context');
      toggle.type = 'button';
      toggle.addEventListener('click', () => {
        const open = box.classList.toggle('rw-use--open');
        toggle.textContent = open ? 'less context' : 'more context';
      });
      where.append(' ', toggle);
    }
    box.append(where);
    return box;
  }

  // ------------------------------------------------------------ rows
  function load(row) {
    if (row.dataset.loaded) return;
    row.dataset.loaded = '1';
    const box = row.querySelector('.wp-uses');
    box.replaceChildren(el('p', 'rw-meta', 'Loading…'));
    const more = el('button', 'mn-link-btn rw-more-uses');
    more.type = 'button';
    let offset = 0;

    function page(size) {
      more.disabled = true;
      return api([['m', row.dataset.m], ['b', row.dataset.b], ['offset', offset], ['size', size]]).then((data) => {
        if (offset === 0) {
          box.replaceChildren();
          if (!data.uses.length) box.append(el('p', 'rw-meta', 'These sentences cannot be shown here.'));
        }
        data.uses.forEach((u) => box.insertBefore(useNode(u), more.isConnected ? more : null));
        offset = data.offset + data.size;
        const left = data.total - offset;
        if (left > 0) {
          more.textContent = 'show ' + plural(Math.min(left, MORE), 'more use') + ' (' + left + ' left)';
          more.disabled = false;
          if (!more.isConnected) box.append(more);
        } else {
          more.remove();
        }
      }).catch((err) => {
        more.disabled = false;
        if (offset === 0) {
          box.replaceChildren(el('p', 'rw-meta', err.message));
          delete row.dataset.loaded;
        } else {
          more.textContent = err.message;
        }
      });
    }
    more.addEventListener('click', () => page(MORE));
    page(FIRST);
  }

  const rows = document.querySelectorAll('details.wp-book');
  rows.forEach((row) => {
    row.addEventListener('toggle', () => { if (row.open) load(row); });
    if (row.open) load(row);
  });

  // ------------------------------------------------------------ long lists
  function reveal(key) {
    document.querySelectorAll('details.wp-book[data-m="' + CSS.escape(key) + '"][hidden]')
      .forEach((row) => { row.hidden = false; });
    const button = document.querySelector('.wp-all[data-for="' + CSS.escape(key) + '"]');
    if (button) button.remove();
  }
  document.querySelectorAll('.wp-all').forEach((button) => {
    button.hidden = false;
    button.addEventListener('click', () => reveal(button.dataset.for));
  });

  // ------------------------------------------------------------ chart dots
  // A dot links to its book's row (#r1-slug); a lane to its meaning (#r1).
  function follow() {
    const id = decodeURIComponent(location.hash.slice(1));
    const target = id && document.getElementById(id);
    if (!target || !target.matches('details.wp-book')) return;
    if (target.hidden) reveal(target.dataset.m);
    target.open = true;
    target.scrollIntoView({ block: 'start' });
  }
  window.addEventListener('hashchange', follow);
  follow();
})();
