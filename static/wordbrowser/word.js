// Rare words browser: one word's page. The page is drawn on the server; this
// loads each book's sentences when its row is opened, loads the further books
// of a meaning (the page holds its first few), and opens the row a chart dot
// points to. Book text is added with DOM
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

  function api(params, which) {
    const url = new URL(cfg.urls[which || 'uses'], location.origin);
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
    if (use.full_title && use.full_title !== use.title) where.title = use.full_title;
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

  function watch(row) {
    row.addEventListener('toggle', () => { if (row.open) load(row); });
    if (row.open) load(row);
  }
  document.querySelectorAll('details.wp-book').forEach(watch);

  // ------------------------------------------------------------ long lists
  // A row as the server draws it in _meanings.html.
  function rowNode(meaning, data) {
    const row = el('details', 'wp-book');
    row.id = data.id;
    row.dataset.m = meaning;
    row.dataset.b = data.b;
    const summary = el('summary');
    const title = el('span', 'wp-btitle');
    const link = el('a', null, data.title);
    link.href = data.url;
    title.append(link, ' ', el('span', 'wp-by', data.by));
    data.also.forEach((also) => {
      const tag = el('span', 'wp-also', 'also ');
      tag.style.setProperty('--c', also.colour);
      tag.append(el('b', null, String(also.num)));
      title.append(' ', tag);
    });
    const count = el('span', 'wp-count', data.note);
    if (data.count_title) count.title = data.count_title;
    summary.append(title, count);
    const uses = el('div', 'wp-uses');
    const back = el('p', 'rw-meta');
    const list = el('a', null, 'The book’s word list');
    list.href = data.url;
    back.append(list);
    uses.append(back);
    row.append(summary, uses);
    return row;
  }

  const loading = {};
  // Loads the meaning's next books; resolves to false when there are no more.
  function more(button) {
    const meaning = button.dataset.for;
    if (loading[meaning]) return loading[meaning];
    const shown = Number(button.dataset.shown);
    button.disabled = true;
    button.textContent = 'Loading…';
    loading[meaning] = api([['m', meaning], ['offset', shown]], 'rows').then((data) => {
      data.rows.forEach((r) => {
        const row = rowNode(meaning, r);
        button.before(row);
        watch(row);
      });
      button.dataset.shown = shown + data.rows.length;
      const left = data.total - (shown + data.rows.length);
      if (left > 0 && data.rows.length) {
        button.textContent = 'Show ' + Math.min(left, 50) + ' more (' + left + ' left)';
        button.disabled = false;
        return true;
      }
      button.remove();
      return false;
    }).catch((err) => {
      button.textContent = err.message + ' Try again';
      button.disabled = false;
      return false;
    }).finally(() => { delete loading[meaning]; });
    return loading[meaning];
  }
  document.querySelectorAll('.wp-all').forEach((button) => {
    button.hidden = false;
    button.addEventListener('click', () => more(button));
  });

  // ------------------------------------------------------------ chart dots
  // A dot links to its book's row (#r1-key), loading the meaning's further
  // books until the row is there; a lane links to its meaning (#r1).
  async function follow() {
    const id = decodeURIComponent(location.hash.slice(1));
    if (!id) return;
    let target = document.getElementById(id);
    const meaning = id.split('-')[0];
    const button = document.querySelector('.wp-all[data-for="' + CSS.escape(meaning) + '"]');
    while (!target && button && button.isConnected && await more(button)) target = document.getElementById(id);
    target = target || document.getElementById(id);
    if (!target || !target.matches('details.wp-book')) return;
    target.open = true;
    target.scrollIntoView({ block: 'start' });
  }
  window.addEventListener('hashchange', follow);
  follow();
})();
