"""Time every kind of rare words page against a library, and check the budgets.

    python manage.py rarewords_bench                     # the configured library
    python manage.py rarewords_bench path/to/release-or-file --runs 7 --strict

Each case is run once cold (every cache in this process emptied and the
connection closed, as in a fresh worker) and then ``--runs`` times warm. The
budgets are those in the scaling plan: a page under 100 ms, an API call
under 50 ms (95th percentile, warm), a fresh worker's first page under 1 s,
and a page's HTML under 100 KB. ``--strict`` exits with an error when any
case is over.

Pages are requested through Django's test client, as an anonymous visitor,
so nothing is written to the site's database. The JSON calls are timed on
the functions behind them, because the endpoints' rate limit would record
the requests in the database.
"""

import statistics
import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.test import Client, override_settings
from django.urls import reverse

from wordbrowser import browse, library, wordpage

PAGE_MS = 100
API_MS = 50
COLD_MS = 1000
HTML_KB = 100


class Command(BaseCommand):
    help = 'Time every kind of rare words page against a library (file or release folder).'

    def add_arguments(self, parser):
        parser.add_argument('library_arg', metavar='library', nargs='?', help='a library file or release folder (default: RAREWORDS_LIBRARY)')
        parser.add_argument('--runs', type=int, default=5, help='warm runs per case (default 5)')
        parser.add_argument('--strict', action='store_true', help='exit with an error if any case is over budget')

    def handle(self, library_arg, runs, strict, **options):
        overrides = {'RAREWORDS_LIBRARY': library_arg} if library_arg else {}
        with override_settings(**overrides):
            library.clear_caches()
            try:
                ver = library.version()
            except library.Unavailable as error:
                raise CommandError(str(error)) from error
            self.stdout.write(f'Library {library.library_path()} (version {ver})')
            try:
                over = self.run_cases(max(runs, 1))
            finally:
                library.clear_caches()
        if over and strict:
            raise CommandError(f'{over} case(s) over budget')

    # ------------------------------------------------------------------ cases

    def find_cases(self):
        """The heaviest and the ordinary of each kind, found once and untimed."""
        with library.open_store() as store:
            big_id = store.db.execute(
                'SELECT c.book_id FROM book_counts c JOIN books b ON b.id = c.book_id'
                ' WHERE c.list = 0 AND b.work_id = b.id ORDER BY c.entries DESC LIMIT 1'
            ).fetchone()[0]
            slug = store.db.execute('SELECT slug FROM books WHERE id = ?', (big_id,)).fetchone()[0]
            total, top = store.word_index('', ('words',), 'books', 1)
            _, middle = store.word_index('', ('words',), 'books', 1, total // 2)
            first = store.words(slug, 'words', order='reading', limit=1, occurrences=False)[0]['lemma']
            big = library.book_record(store.book(slug))
            lemmas = [row['lemma'] for row in store.words(slug, 'words', order='reading', limit=library.FIRST_BATCH,
                                                          occurrences=False)]
        figures = library.totals()
        books = figures['works_text'] + figures['works_counts']
        word_pages = min(max((total + browse.PAGE - 1) // browse.PAGE, 1), browse.MAX_PAGES)
        book_pages = min(max((books + browse.PAGE - 1) // browse.PAGE, 1), browse.MAX_PAGES)
        common, ordinary = top[0]['lemma'], middle[0]['lemma']
        page = wordpage._build(library.version(), common)
        group = page['rare']['groups'][0]
        row = group['rows'][0]

        pages = [
            ('landing', reverse('wordbrowser:index')),
            ('words: default', reverse('wordbrowser:words')),
            ('words: rarest', reverse('wordbrowser:words') + '?sort=rarest'),
            ('words: last page (or 200)', reverse('wordbrowser:words') + f'?page={word_pages}'),
            ('words: one letter', reverse('wordbrowser:words') + '?q=s'),
            ('words: prefix', reverse('wordbrowser:words') + '?q=pre'),
            ('words: phrases', reverse('wordbrowser:words') + '?list=phrases'),
            ('words: old meanings', reverse('wordbrowser:words') + '?list=senses'),
            ('books: default', reverse('wordbrowser:books')),
            ('books: search', reverse('wordbrowser:books') + '?q=the'),
            ('books: by year', reverse('wordbrowser:books') + '?sort=year'),
            ('books: last page (or 200)', reverse('wordbrowser:books') + f'?page={book_pages}'),
            (f'book: biggest ({big["key"]})', reverse('wordbrowser:book', args=[big['key']])),
            (f'word: most books ({common})', reverse('wordbrowser:word', args=[common])),
            (f'word: middling ({ordinary})', reverse('wordbrowser:word', args=[ordinary])),
            (f'word: books by year, last page (or 200) ({common})',
             reverse('wordbrowser:word', args=[common]) + f'?sort=year&page={max((page["rare"]["books"] + 49) // 50, 1)}'),
            (f'word: books with text, by uses, page 5 ({common})',
             reverse('wordbrowser:word', args=[common]) + '?kind=text&page=5'),
        ]
        calls = [
            ('api list: biggest book, page 1', lambda: library.list_page(big['slug'], 'words')),
            ('api list: biggest book, page 20', lambda: library.list_page(big['slug'], 'words', None,
                                                                          19 * library.LIST_PAGE)),
            ('api first uses: 60 entries', lambda: library.first_uses(big['slug'], 'words', lemmas)),
            ('api uses: one entry', lambda: library.uses(big['slug'], 'words', first, 0)),
            ('api word uses', lambda: wordpage.uses(common, group['key'], row['key'], 0, wordpage.SENTENCES)),
            ('api word rows: next 50 of a meaning', lambda: wordpage.rows(common, group['key'], wordpage.BOOKS_SHOWN)),
            ('api suggest words', lambda: browse.suggest_words('pre')),
            ('api suggest books', lambda: browse.suggest_books('the')),
        ]
        return pages, calls

    def run_cases(self, runs):
        client = Client(HTTP_HOST=_host())
        pages, calls = self.find_cases()

        library.clear_caches()
        start = time.perf_counter()
        response = client.get(pages[0][1], secure=True)
        cold_ms = (time.perf_counter() - start) * 1000
        self.check_status(pages[0], response)

        rows = [('fresh worker: landing', [cold_ms], len(response.content), COLD_MS, None)]
        for label, url in pages:
            timings, size = [], 0
            library.clear_caches()
            for _ in range(runs + 1):
                start = time.perf_counter()
                response = client.get(url, secure=True)
                timings.append((time.perf_counter() - start) * 1000)
                self.check_status((label, url), response)
                size = len(response.content)
            rows.append((label, timings, size, PAGE_MS, HTML_KB))
        for label, call in calls:
            timings = []
            library.clear_caches()
            for _ in range(runs + 1):
                start = time.perf_counter()
                call()
                timings.append((time.perf_counter() - start) * 1000)
            rows.append((label, timings, None, API_MS, None))
        return self.report(rows)

    def check_status(self, case, response):
        if response.status_code != 200:
            raise CommandError(f'{case[0]}: {case[1]} answered {response.status_code}')

    # ------------------------------------------------------------------ report

    def report(self, rows):
        over = 0
        width = max(len(r[0]) for r in rows)
        self.stdout.write(f'\n{"case":<{width}}  {"cold":>8}  {"warm p50":>8}  {"warm p95":>8}  {"HTML":>7}  budget')
        for label, timings, size, budget_ms, budget_kb in rows:
            cold, warm = timings[0], timings[1:] or timings
            p95 = _p95(warm) if len(timings) > 1 else cold
            measured = p95
            kb = size / 1024 if size is not None else None
            bad = measured > budget_ms or (budget_kb is not None and kb is not None and kb > budget_kb)
            over += bad
            line = (f'{label:<{width}}  {cold:>6.0f}ms  {statistics.median(warm):>6.1f}ms  {p95:>6.1f}ms  '
                    f'{(f"{kb:.0f}KB" if kb is not None else ""):>7}  {budget_ms}ms'
                    f'{f" / {budget_kb}KB" if budget_kb else ""}')
            self.stdout.write(self.style.ERROR(line + '  OVER') if bad else line)
        self.stdout.write('')
        self.stdout.write(self.style.ERROR(f'{over} case(s) over budget') if over
                          else self.style.SUCCESS('Every case is within budget.'))
        return over


def _p95(values):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(0.95 * (len(ordered) - 1)))]


def _host():
    hosts = [h for h in settings.ALLOWED_HOSTS if h and not h.startswith('.') and h != '*']
    return hosts[0] if hosts else 'localhost'
