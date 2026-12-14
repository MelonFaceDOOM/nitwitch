"""Words grouped for browsing: typical of a period, lost and new, and the words that mark a
classic or an author. The rarewords build works the groups out (``rarewords.explore``); this
only picks and labels them. A release made without them simply has none of these sections.
"""
import datetime
import functools
import hashlib

from . import library

LANDING_WORDS = 5
LANDING_CHANGED = 6
LANDING_CLASSICS = 4
AUTHOR_WORDS = 18
SPARK_WIDTH, SPARK_HEIGHT = 90, 20

# The books shown as classics: (the book's internal name, the title most people know it by), oldest first.
CLASSICS = (
    ('pg6130', 'The Iliad'), ('pg1727', 'The Odyssey'), ('pg1232', 'The Prince'), ('pg1533', 'Macbeth'),
    ('pg1513', 'Romeo and Juliet'), ('pg996', 'Don Quixote'), ('pg521', 'Robinson Crusoe'), ('pg829', 'Gulliver’s Travels'),
    ('pg1342', 'Pride and Prejudice'), ('pg158', 'Emma'), ('pg84', 'Frankenstein'), ('pg41', 'The Legend of Sleepy Hollow'),
    ('pg1184', 'The Count of Monte Cristo'), ('pg1260', 'Jane Eyre'), ('pg768', 'Wuthering Heights'), ('pg599', 'Vanity Fair'),
    ('pg25344', 'The Scarlet Letter'), ('pg2701', 'Moby-Dick'), ('pg1023', 'Bleak House'), ('pg203', 'Uncle Tom’s Cabin'),
    ('pg205', 'Walden'), ('pg2413', 'Madame Bovary'), ('pg98', 'A Tale of Two Cities'), ('pg1400', 'Great Expectations'),
    ('pg135', 'Les Misérables'), ('pg11', 'Alice’s Adventures in Wonderland'), ('pg2554', 'Crime and Punishment'),
    ('pg514', 'Little Women'), ('pg2600', 'War and Peace'), ('pg164', 'Twenty Thousand Leagues under the Sea'),
    ('pg145', 'Middlemarch'), ('pg103', 'Around the World in Eighty Days'), ('pg74', 'The Adventures of Tom Sawyer'),
    ('pg271', 'Black Beauty'), ('pg1399', 'Anna Karenina'), ('pg28054', 'The Brothers Karamazov'), ('pg120', 'Treasure Island'),
    ('pg76', 'Adventures of Huckleberry Finn'), ('pg43', 'Dr. Jekyll and Mr. Hyde'), ('pg174', 'The Picture of Dorian Gray'),
    ('pg110', 'Tess of the d’Urbervilles'), ('pg1661', 'The Adventures of Sherlock Holmes'), ('pg236', 'The Jungle Book'),
    ('pg35', 'The Time Machine'), ('pg345', 'Dracula'), ('pg36', 'The War of the Worlds'), ('pg209', 'The Turn of the Screw'),
    ('pg219', 'Heart of Darkness'), ('pg55', 'The Wonderful Wizard of Oz'), ('pg2852', 'The Hound of the Baskervilles'),
    ('pg289', 'The Wind in the Willows'), ('pg113', 'The Secret Garden'), ('pg16', 'Peter Pan'), ('pg4300', 'Ulysses'),
)

# The writers shown: as the library names them, by surname. Wilde, Carroll and others reach it only in some releases,
# so one with too few books there is left out.
AUTHORS = (
    'Louisa May Alcott', 'Jane Austen', 'Honoré de Balzac', 'L. Frank Baum', 'Charlotte Brontë', 'Frances Hodgson Burnett',
    'Edgar Rice Burroughs', 'Lewis Carroll', 'G. K. Chesterton', 'Wilkie Collins', 'Joseph Conrad', 'James Fenimore Cooper',
    'Charles Darwin', 'Daniel Defoe', 'Charles Dickens', 'Arthur Conan Doyle', 'Alexandre Dumas', 'George Eliot',
    'Elizabeth Cleghorn Gaskell', 'Zane Grey', 'H. Rider Haggard', 'Thomas Hardy', 'Nathaniel Hawthorne', 'Washington Irving',
    'Henry James', 'Rudyard Kipling', 'Jack London', 'Herman Melville', 'John Milton', 'Samuel Pepys', 'Edgar Allan Poe',
    'Walter Scott', 'William Shakespeare', 'Bernard Shaw', 'Robert Louis Stevenson', 'Bram Stoker', 'Jonathan Swift',
    'William Makepeace Thackeray', 'Anthony Trollope', 'Mark Twain', 'Jules Verne', 'H. G. Wells', 'Edith Wharton',
    'Oscar Wilde', 'W. B. Yeats',
)


def _spark(shares: list[float]) -> list[dict]:
    """The columns of a small chart, one for each 25 years, the tallest filling its height."""
    top = max(shares, default=0) or 1
    step = SPARK_WIDTH / max(len(shares), 1)
    columns = []
    for i, share in enumerate(shares):
        height = max(1.0, share / top * SPARK_HEIGHT)
        columns.append({'x': f'{i * step:.1f}', 'w': f'{step - 2:.1f}', 'y': f'{SPARK_HEIGHT - height:.1f}', 'h': f'{height:.1f}'})
    return columns


@functools.lru_cache(maxsize=4)
def _groups(ver: str) -> dict | None:
    """The periods and the lost and new words, labelled; None when the release has none."""
    with library.open_store() as store:
        found = store.explore() if hasattr(store, 'explore') else None
    if not found:
        return None
    periods = []
    for period in found['periods']:
        novels = period['kind'] == 'counts'
        periods.append({
            'label': period['label'], 'key': str(period['from']), 'works': f"{period['works']:,}", 'novels': novels,
            'what': 'novels' if novels else 'books',
            'words': [{**w, 'here': library.percent(w['share']), 'others': library.percent(w['elsewhere'])} for w in period['words']],
        })
    changed = found['changed']
    spans = changed['spans']
    result = {'periods': [p for p in periods if p['words']], 'works_old': f"{changed['works_old']:,}", 'works_recent': f"{changed['works_recent']:,}",
              'since': changed['recent'][0], 'span_from': spans[0] if spans else None}
    for name in ('lost', 'new'):
        result[name] = [{**w, 'then': library.percent(w['old']), 'now': library.percent(w['recent']), 'spark': _spark(w['shares'])} for w in changed[name]]
    return result


def groups() -> dict | None:
    return _groups(library.version())


@functools.lru_cache(maxsize=4)
def _classics(ver: str) -> tuple[dict, ...]:
    found = []
    with library.open_store() as store:
        if not hasattr(store, 'book_marks'):
            return ()
        for slug, title in CLASSICS:
            book = library.find_book(slug)[0]
            words = store.book_marks(slug) if book else []
            if words:
                found.append({'key': book['key'], 'title': title, 'author': book['author'], 'when': book['when'],
                              'words': [w['lemma'] for w in words]})
    return tuple(found)


def classics() -> tuple[dict, ...]:
    return _classics(library.version())


@functools.lru_cache(maxsize=4)
def _authors(ver: str) -> tuple[dict, ...]:
    found = []
    with library.open_store() as store:
        if not hasattr(store, 'author_marks'):
            return ()
        for author in AUTHORS:
            row = store.author_marks(author)
            if row and row['words']:
                found.append({'author': author, 'works': row['works'], 'words': [w['lemma'] for w in row['words'][:AUTHOR_WORDS]]})
    return tuple(found)


def authors() -> tuple[dict, ...]:
    return _authors(library.version())


def book_words(slug: str) -> list[str]:
    """The words that mark one book out, for its page."""
    with library.open_store() as store:
        return [w['lemma'] for w in store.book_marks(slug)] if hasattr(store, 'book_marks') else []


def landing(day: datetime.date) -> dict | None:
    """What the landing page shows of each group. The classics change daily, going through them all."""
    found = groups()
    if found is None:
        return None
    # In a mixed but fixed order, so one day's four are not neighbours in time or by one writer.
    books = sorted(classics(), key=lambda b: hashlib.sha1(b['key'].encode()).hexdigest())
    start = day.toordinal() * LANDING_CLASSICS
    periods, seen = [], set()
    for period in found['periods']:  # the two kinds of period are ranked apart, so a word can lead in both
        words = [w for w in period['words'] if w['lemma'] not in seen][:LANDING_WORDS]
        seen.update(w['lemma'] for w in words)
        periods.append({**period, 'words': words})
    return {
        'periods': periods,
        'lost': found['lost'][:LANDING_CHANGED], 'new': found['new'][:LANDING_CHANGED],
        'since': found['since'],
        'classics': [{**b, 'words': b['words'][:6]} for b in
                     (books[(start + i) % len(books)] for i in range(min(LANDING_CLASSICS, len(books))))],
    }
