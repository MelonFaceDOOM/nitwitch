// Rare words browser: filter and sort the book list (all rows are on the page).
(function () {
  'use strict';
  const filter = document.getElementById('rw-filter');
  const sort = document.getElementById('rw-sort');
  const body = document.getElementById('rw-book-rows');
  const shown = document.getElementById('rw-shown');
  const rows = Array.from(body.rows);
  const total = rows.length;
  const article = /^(the|a|an) /;

  const keys = {
    title: (r) => r.dataset.title.replace(article, ''),
    author: (r) => r.dataset.author,
    year: (r) => parseInt(r.dataset.year, 10) || 99999,
    words: (r) => -parseInt(r.dataset.words, 10),
  };

  function apply() {
    const words = filter.value.toLowerCase().split(/\s+/).filter(Boolean);
    let count = 0;
    for (const row of rows) {
      const match = words.every((w) => row.dataset.search.includes(w));
      row.hidden = !match;
      if (match) count += 1;
    }
    const key = keys[sort.value] || keys.title;
    const sorted = rows.slice().sort((a, b) => {
      const x = key(a), y = key(b);
      return x < y ? -1 : x > y ? 1 : 0;
    });
    body.append(...sorted);
    shown.textContent = count === total ? total + ' books.' : count + ' of ' + total + ' books.';
  }

  filter.addEventListener('input', apply);
  sort.addEventListener('change', apply);
  if (filter.value) apply();
})();
