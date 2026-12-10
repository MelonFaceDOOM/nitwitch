"""Make a release folder from one library file.

    python manage.py rarewords_release data/library.sqlite ~/rarewords-out/ [--name 2026-12-10]

Writes ``<out>/<name>/`` holding the library and a ``manifest.json`` that
names it with its size and sha256: the layout ``rarewords_install`` checks
and installs. Until the rarewords build writes release folders itself, this
turns a single file into one (for the server, or for ``rarewords_bench``).
"""

import json
import os
import shutil
from datetime import datetime
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from wordbrowser import library

from .rarewords_install import _NAME, sha256_of


class Command(BaseCommand):
    help = 'Make a release folder (library file + manifest.json) from one library file.'

    def add_arguments(self, parser):
        parser.add_argument('source', help='the library.sqlite')
        parser.add_argument('out', help='folder to make the release folder in')
        parser.add_argument('--name', help='release name (default: the date and time now)')
        parser.add_argument('--link', action='store_true',
                            help='hard-link the file instead of copying it (same disk only)')

    def handle(self, source, out, name, link, **options):
        source = Path(source).expanduser().resolve()
        if not source.is_file():
            raise CommandError(f'no file at {source}')
        name = name or f'{datetime.now():%Y-%m-%d-%H%M%S}'
        if not _NAME.match(name):
            raise CommandError('a name may hold letters, digits and . _ - only')
        target = Path(out).expanduser().resolve() / name
        if target.exists():
            raise CommandError(f'{target} already exists')

        db = library.connect(str(source), immutable=False)
        try:
            library.check_format(db)
            works = db.execute('SELECT COUNT(*) FROM books WHERE same_as IS NULL').fetchone()[0]
        except library.Unavailable as error:
            raise CommandError(f'{source.name}: {error}') from error
        finally:
            db.close()

        target.mkdir(parents=True)
        dest = target / 'library.sqlite'
        if link:
            os.link(source, dest)
        else:
            self.stdout.write(f'Copying to {dest} ...')
            shutil.copyfile(source, dest)
        manifest = {
            'format': '1',
            'name': name,
            'made': datetime.now().isoformat(timespec='seconds'),
            'files': {'library': {'path': dest.name, 'bytes': dest.stat().st_size, 'sha256': sha256_of(dest)}},
            'totals': {'works': works},
        }
        (target / library.MANIFEST).write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
        self.stdout.write(self.style.SUCCESS(f'Release {name}: {target} ({works} works)'))
