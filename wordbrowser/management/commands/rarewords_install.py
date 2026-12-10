"""Put a new rarewords library live.

    python manage.py rarewords_install ~/library.sqlite
    python manage.py rarewords_install ~/rarewords-upload/2027-01-15/

RAREWORDS_LIBRARY is a symlink this command manages. It points at the live
release, which is either one SQLite file or a release folder:

- **A file** is copied next to the symlink under a dated name.
- **A release folder** holds the library's files and a ``manifest.json`` naming each with its size and
  sha256. It is copied into ``releases/<its name>/`` next to the symlink, and every file is checked
  against the manifest.

Either way the copy is opened the way the site will open it, and refused if
the site cannot read it. Then the symlink is switched in one atomic step.
Running workers pick the new release up on their next request (the library
version changes with it), so nothing needs restarting. Older releases are
kept for rollback: run the command again with one of them.
"""

import hashlib
import json
import os
import re
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from wordbrowser import library

_NAME = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$')


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


class Command(BaseCommand):
    help = 'Check a rarewords library (a file or a release folder) and make it the live one.'

    def add_arguments(self, parser):
        parser.add_argument('source', help='a library.sqlite, or a release folder with a manifest.json')
        parser.add_argument('--keep', type=int, default=3,
                            help='installed releases to keep, the live one included (default 3)')

    def handle(self, source, keep, **options):
        source = Path(source).expanduser().resolve()
        link = Path(settings.RAREWORDS_LIBRARY)
        folder = link.parent
        folder.mkdir(parents=True, exist_ok=True)
        if link.exists() and not link.is_symlink():
            raise CommandError(f'{link} is not a symlink; move it aside first (the command manages a symlink there)')
        if source.is_dir():
            target, books, pattern = self._install_folder(source, folder)
        elif source.is_file():
            target, books, pattern = self._install_file(source, folder)
        else:
            raise CommandError(f'nothing at {source}')

        tmp = folder / f'.{link.name}.new'
        if tmp.is_symlink() or tmp.exists():
            tmp.unlink()
        os.symlink(target.relative_to(folder), tmp)  # relative, so the folder can move
        os.replace(tmp, link)
        self.stdout.write(self.style.SUCCESS(f'Live: {link} -> {target.relative_to(folder)} ({books} books)'))

        # Newest first by name (file names carry the install time, release names their date).
        others = sorted((p for p in folder.glob(pattern) if p != target), reverse=True)
        for old in others[max(keep - 1, 0):]:
            shutil.rmtree(old) if old.is_dir() else old.unlink()
            self.stdout.write(f'Removed {old.relative_to(folder)}')

    # ------------------------------------------------------------------ a file

    def _install_file(self, source: Path, folder: Path):
        copied = not (source.parent == folder.resolve() and source.name.startswith('library-'))
        if copied:
            target = folder / f"library-{datetime.now():%Y%m%d-%H%M%S}.sqlite"
            self.stdout.write(f'Copying to {target} ...')
            shutil.copyfile(source, target)
        else:
            target = source  # rolling back to a copy installed earlier
        try:
            self._upgrade(target)
            books = self._check(target)
        except CommandError:
            if copied:
                target.unlink()
            raise
        return target, books, 'library-*.sqlite'

    # ------------------------------------------------------------------ a release folder

    def _install_folder(self, source: Path, folder: Path):
        manifest = self._manifest(source)
        name = manifest['name']
        releases = folder / 'releases'
        target = releases / name
        copied = source != target.resolve()
        if copied:
            if target.exists():
                raise CommandError(f'release {name} is already installed; to go back to it, install {target}')
            releases.mkdir(exist_ok=True)
            partial = releases / f'.{name}.partial'
            if partial.exists():
                shutil.rmtree(partial)
            self.stdout.write(f'Copying to {target} ...')
            shutil.copytree(source, partial)
            try:
                self._verify(partial, manifest)
                books = self._check(partial / manifest['files']['library']['path'])
            except CommandError:
                shutil.rmtree(partial)
                raise
            os.replace(partial, target)
        else:
            self._verify(target, manifest)
            books = self._check(target / manifest['files']['library']['path'])
        return target, books, 'releases/[!.]*'

    def _manifest(self, source: Path) -> dict:
        try:
            manifest = json.loads((source / library.MANIFEST).read_text(encoding='utf-8'))
            files = manifest['files']
            files['library']['path']  # noqa: B018 - must be there
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise CommandError(f'{source} has no usable {library.MANIFEST}: {error}') from error
        if not _NAME.match(str(manifest.get('name', ''))):
            raise CommandError('the manifest needs a "name" (letters, digits, . _ -), e.g. its date')
        fmt = str(manifest.get('format', '1'))
        if fmt not in library.FORMATS:
            raise CommandError(f'release format {fmt} is newer than this site reads')
        for key, entry in files.items():
            path = Path(entry.get('path', ''))
            if path.is_absolute() or '..' in path.parts or not entry.get('sha256'):
                raise CommandError(f'manifest entry {key!r} needs a relative path and a sha256')
        return manifest

    def _verify(self, root: Path, manifest: dict) -> None:
        for key, entry in manifest['files'].items():
            path = root / entry['path']
            if not path.is_file():
                raise CommandError(f'{entry["path"]} is missing')
            if 'bytes' in entry and path.stat().st_size != entry['bytes']:
                raise CommandError(f'{entry["path"]} is {path.stat().st_size} bytes, the manifest says {entry["bytes"]}')
            self.stdout.write(f'Checking {entry["path"]} ...')
            if sha256_of(path) != entry['sha256']:
                raise CommandError(f'{entry["path"]} does not match its sha256 in the manifest')

    # ------------------------------------------------------------------ checks

    def _upgrade(self, path: Path) -> None:
        """A single file from an older build may lack columns the package adds
        when it opens a library for writing: let it add them now, once, rather
        than ever in a web request. (Release folders come complete.)"""
        self._integrity(path)
        try:
            from rarewords.store import Store
        except ImportError as error:
            raise CommandError('the rarewords package is not installed in this environment') from error
        with Store(path):
            pass

    def _integrity(self, path: Path) -> None:
        db = sqlite3.connect(path)
        try:
            result = db.execute('PRAGMA quick_check').fetchone()[0]
            if result != 'ok':
                raise CommandError(f'{path.name} is damaged: {result}')
        except sqlite3.DatabaseError as error:
            raise CommandError(f'{path.name} is not a library: {error}') from error
        finally:
            db.close()

    def _check(self, path: Path) -> int:
        """Open the library exactly as the site will, and count its works."""
        try:
            db = library.connect(str(path), immutable=True)
            try:
                library.check_format(db)
                return self._works(db, path)
            finally:
                db.close()
        except library.Unavailable as error:
            raise CommandError(f'{path.name}: {error}') from error

    def _works(self, db, path: Path) -> int:
        try:
            works = db.execute('SELECT COUNT(*) FROM books WHERE same_as IS NULL').fetchone()[0]
        except sqlite3.DatabaseError as error:
            raise CommandError(f'{path.name} is not a library: {error}') from error
        if not works:
            raise CommandError(f'{path.name} holds no books')
        return works
