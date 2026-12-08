"""Put a new rarewords library live.

    python manage.py rarewords_install ~/library.sqlite

Copies the file next to RAREWORDS_LIBRARY under a dated name, checks it,
then points the RAREWORDS_LIBRARY symlink at it in one atomic step. Running
workers pick the new file up on their next request (the library version
changes with the file), so nothing needs restarting. Older copies are kept
for rollback: run the command again with one of them.
"""

import os
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Check a rarewords library file and make it the live one.'

    def add_arguments(self, parser):
        parser.add_argument('source', help='the library.sqlite to install')
        parser.add_argument('--keep', type=int, default=3,
                            help='installed copies to keep, the live one included (default 3)')

    def handle(self, source, keep, **options):
        source = Path(source).expanduser().resolve()
        if not source.is_file():
            raise CommandError(f'no file at {source}')
        link = Path(settings.RAREWORDS_LIBRARY)
        folder = link.parent
        folder.mkdir(parents=True, exist_ok=True)
        if link.exists() and not link.is_symlink():
            raise CommandError(f'{link} is a plain file; move it aside first (the command manages a symlink there)')

        copied = not (source.parent == folder.resolve() and source.name.startswith('library-'))
        if copied:
            target = folder / f"library-{datetime.now():%Y%m%d-%H%M%S}.sqlite"
            self.stdout.write(f'Copying to {target} ...')
            shutil.copyfile(source, target)
        else:
            target = source  # rolling back to a copy installed earlier

        try:
            books = self._check(target)
        except CommandError:
            if copied:
                target.unlink()
            raise

        tmp = folder / f'.{link.name}.new'
        if tmp.is_symlink() or tmp.exists():
            tmp.unlink()
        os.symlink(target.name, tmp)  # relative, so the folder can move
        os.replace(tmp, link)
        self.stdout.write(self.style.SUCCESS(f'Live: {link} -> {target.name} ({books} books)'))

        # Newest first by name (the names carry the install time).
        others = sorted((p for p in folder.glob('library-*.sqlite') if p != target), reverse=True)
        for old in others[max(keep - 1, 0):]:
            old.unlink()
            self.stdout.write(f'Removed {old.name}')

    def _check(self, path: Path) -> int:
        """Open the file the way the site will, after a quick integrity check."""
        db = sqlite3.connect(path)
        try:
            result = db.execute('PRAGMA quick_check').fetchone()[0]
            if result != 'ok':
                raise CommandError(f'{path.name} is damaged: {result}')
        except sqlite3.DatabaseError as error:
            raise CommandError(f'{path.name} is not a library: {error}') from error
        finally:
            db.close()
        try:
            from rarewords.store import Store
        except ImportError as error:
            raise CommandError('the rarewords package is not installed in this environment') from error
        # Opening also brings an older library's tables up to date, once,
        # here rather than inside a web request.
        with Store(path) as store:
            books = [b for b in store.books() if not b['same_as']]
            if not books:
                raise CommandError(f'{path.name} holds no books')
            return len(books)
