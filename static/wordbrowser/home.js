// Rare words landing page: the two finders suggest as you type. Without
// JavaScript each is a plain search form that opens the Words or Books page.
// Results are built with DOM calls (no innerHTML).
(function () {
  'use strict';

  const cfg = JSON.parse(document.getElementById('rw-config').textContent);
  const WAIT = 150;

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function wordRow(row) {
    const a = el('a');
    a.href = cfg.urls.word.replace('LEMMA', encodeURIComponent(row.lemma));
    a.append(el('b', '', row.lemma));
    if (row.phrase) a.append(el('span', 'rw-suggest-kind', 'phrase'));
    a.append(el('span', 'rw-suggest-n', row.books + (row.books === 1 ? ' book' : ' books')));
    return a;
  }

  function bookRow(row) {
    const a = el('a');
    a.href = cfg.urls.book.replace('KEY', encodeURIComponent(row.key));
    a.append(el('b', '', row.title));
    a.append(el('span', 'rw-suggest-n', [row.author, row.year].filter(Boolean).join(', ')));
    return a;
  }

  function setUp(form) {
    const kind = form.dataset.kind;
    const input = form.querySelector('input[type="search"]');
    const list = form.querySelector('.rw-suggest');
    let timer = 0;
    let asked = '';
    let active = -1;

    function links() { return Array.from(list.querySelectorAll('a')); }

    function close() {
      list.hidden = true;
      list.textContent = '';
      input.setAttribute('aria-expanded', 'false');
      active = -1;
    }

    function mark(i) {
      const all = links();
      active = all.length ? (i + all.length) % all.length : -1;
      all.forEach((a, j) => a.classList.toggle('is-active', j === active));
    }

    function show(data) {
      if (data.query !== asked) return;  // an older answer
      list.textContent = '';
      if (!data.rows.length) {
        list.append(el('li', 'rw-suggest-none', 'Nothing starts with that.'));
      }
      for (const row of data.rows) {
        const li = el('li');
        li.setAttribute('role', 'option');
        li.append(kind === 'words' ? wordRow(row) : bookRow(row));
        list.append(li);
      }
      if (data.total > data.rows.length) {
        const li = el('li', 'rw-suggest-all');
        const a = el('a', '', 'All ' + data.total.toLocaleString() +
          (kind === 'words' ? ' starting with “' + data.query + '”' : ' matching “' + data.query + '”') + ' →');
        a.href = (kind === 'words' ? cfg.urls.allWords : cfg.urls.allBooks) + '?q=' + encodeURIComponent(data.query);
        li.append(a);
        list.append(li);
      }
      list.hidden = false;
      input.setAttribute('aria-expanded', 'true');
      // Enter opens an exact match; otherwise it searches (the form's own submit).
      const first = data.rows[0];
      const exact = first && (first.lemma || first.title || '').toLowerCase() === data.query;
      active = -1;
      if (exact) mark(0);
    }

    function ask() {
      const q = input.value.trim().replace(/\s+/g, ' ').toLowerCase();
      if (!q) { asked = ''; close(); return; }
      asked = q;
      const url = new URL(cfg.urls[kind], location.origin);
      url.searchParams.set('q', q);
      url.searchParams.set('v', cfg.version);
      fetch(url).then((r) => (r.ok ? r.json() : null)).then((data) => { if (data) show(data); })
        .catch(() => { /* the form still works */ });
    }

    input.addEventListener('input', () => {
      clearTimeout(timer);
      timer = setTimeout(ask, WAIT);
    });
    input.addEventListener('keydown', (ev) => {
      if (list.hidden) return;
      if (ev.key === 'ArrowDown') { ev.preventDefault(); mark(active + 1); }
      else if (ev.key === 'ArrowUp') { ev.preventDefault(); mark(active - 1); }
      else if (ev.key === 'Escape') { close(); }
      else if (ev.key === 'Enter' && active >= 0) {
        ev.preventDefault();
        location.href = links()[active].href;
      }
    });
    document.addEventListener('click', (ev) => { if (!form.contains(ev.target)) close(); });
  }

  document.querySelectorAll('.rw-finder').forEach(setUp);
})();
