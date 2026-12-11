"""Put a new rarewords library live.

    python manage.py rarewords_install ~/rarewords-upload/2027-01-15/    # a release folder
    python manage.py rarewords_install ~/library.sqlite                  # a library file

RAREWORDS_LIBRARY is a symlink this command manages. It points at the live
release, ``releases/<name>/`` next to the symlink: a folder holding the
library's files and a ``manifest.json`` naming each with its size and sha256
(``rarewords.release``).

- **A release folder** is copied in, and every file is checked against the manifest. With
  ``--move`` a folder already on the same disk (the publish tool uploads into
  ``releases/.<name>.upload/``) is checked where it is and then moved into place, not copied.
- **A library file** (the build's own SQLite file) is made into a release here, with the rarewords
  package's export, so it needs no other step. This suits a small library; a large one is exported
  where it is built and sent as a folder.

Either way the release is opened the way the site will open it, and refused,
leaving nothing behind, if the site cannot read it. Then the symlink is
switched in one atomic step. Running workers pick the new release up on their
next request (the library version changes with it), so nothing needs
restarting. Older releases are kept for rollback: run the command again with
one of them.
"""

import hashlib
import json
import os
import re
import shutil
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
    help = 'Check a rarewords release (or make one from a library file) and make it the live one.'

    def add_arguments(self, parser):
        parser.add_argument('source', help='a release folder with a manifest.json, or a library .sqlite file')
        parser.add_argument('--name', help='name for a release made from a file (default: the date and time)')
        parser.add_argument('--move', action='store_true',
                            help='move a release folder into place instead of copying it (it must be on the same disk)')
        parser.add_argument('--keep', type=int, default=3,
                            help='installed releases to keep, the live one included (default 3)')

    def handle(self, source, name, keep, move=False, **options):
        source = Path(source).expanduser().resolve()
        link = Path(settings.RAREWORDS_LIBRARY)
        folder = link.parent
        folder.mkdir(parents=True, exist_ok=True)
        if link.exists() and not link.is_symlink():
            raise CommandError(f'{link} is not a symlink; move it aside first (the command manages a symlink there)')
        releases = folder / 'releases'
        releases.mkdir(exist_ok=True)
        if source.is_dir():
            target, works = self._install_folder(source, releases, move)
        elif source.is_file():
            target, works = self._install_file(source, releases, name)
        else:
            raise CommandError(f'nothing at {source}')

        tmp = folder / f'.{link.name}.new'
        if tmp.is_symlink() or tmp.exists():
            tmp.unlink()
        os.symlink(target.relative_to(folder), tmp)  # relative, so the folder can move
        os.replace(tmp, link)
        self.stdout.write(self.style.SUCCESS(f'Live: {link} -> {target.relative_to(folder)} ({works} works)'))

        # Newest first by name (release names carry their date).
        others = sorted((p for p in releases.iterdir() if p.is_dir() and not p.name.startswith('.') and p != target),
                        reverse=True)
        for old in others[max(keep - 1, 0):]:
            shutil.rmtree(old)
            self.stdout.write(f'Removed releases/{old.name}')

    # ------------------------------------------------------------------ a release folder

    def _install_folder(self, source: Path, releases: Path, move: bool = False):
        manifest = self._manifest(source)
        target = releases / manifest['name']
        if source == target.resolve():
            self._verify(target, manifest)  # rolling back to a release installed earlier
            return target, self._check(target)
        if target.exists():
            raise CommandError(f'release {manifest["name"]} is already installed; to go back to it, install {target}')
        if move:
            # Checked where it is, then renamed into place: no second copy of a large release.
            if os.stat(source).st_dev != os.stat(releases).st_dev:
                raise CommandError(f'--move needs {source} on the same disk as {releases}; leave out --move to copy it')
            self._verify(source, manifest)
            works = self._check(source)
            os.replace(source, target)
            return target, works
        partial = releases / f'.{manifest["name"]}.partial'
        if partial.exists():
            shutil.rmtree(partial)
        self.stdout.write(f'Copying to {target} ...')
        shutil.copytree(source, partial)
        try:
            self._verify(partial, manifest)
            works = self._check(partial)
        except CommandError:
            shutil.rmtree(partial)
            raise
        os.replace(partial, target)
        return target, works

    def _manifest(self, source: Path) -> dict:
        try:
            manifest = json.loads((source / library.MANIFEST).read_text(encoding='utf-8'))
            files = manifest['files']
            files['library']['path']  # noqa: B018 - must be there
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise CommandError(f'{source} has no usable {library.MANIFEST}: {error}') from error
        if not _NAME.match(str(manifest.get('name', ''))):
            raise CommandError('the manifest needs a "name" (letters, digits, . _ -), e.g. its date')
        if str(manifest.get('format')) not in library.FORMATS:
            raise CommandError(f'release format {manifest.get("format")!r} is not one this site reads '
                               f'({", ".join(sorted(library.FORMATS))})')
        for key, entry in files.items():
            path = Path(entry.get('path', ''))
            if not entry.get('path') or path.is_absolute() or '..' in path.parts or not entry.get('sha256'):
                raise CommandError(f'manifest entry {key!r} needs a relative path and a sha256')
        return manifest

    def _verify(self, root: Path, manifest: dict) -> None:
        for entry in manifest['files'].values():
            path = root / entry['path']
            if not path.is_file():
                raise CommandError(f'{entry["path"]} is missing')
            if 'bytes' in entry and path.stat().st_size != entry['bytes']:
                raise CommandError(f'{entry["path"]} is {path.stat().st_size} bytes, the manifest says {entry["bytes"]}')
            self.stdout.write(f'Checking {entry["path"]} ...')
            if sha256_of(path) != entry['sha256']:
                raise CommandError(f'{entry["path"]} does not match its sha256 in the manifest')

    # ------------------------------------------------------------------ a library file

    def _install_file(self, source: Path, releases: Path, name: str | None):
        name = name or f'{datetime.now():%Y-%m-%d-%H%M%S}'
        if not _NAME.match(name):
            raise CommandError('a release name may hold letters, digits and . _ - only')
        target = releases / name
        if target.exists():
            raise CommandError(f'release {name} is already installed')
        try:
            from rarewords.release import export
        except ImportError as error:
            raise CommandError('the rarewords package is not installed, or is too old to make releases') from error
        # The export records addresses in the file it reads: give it a copy.
        copy = releases / f'.{name}.source.sqlite'
        partial = releases / f'.{name}.partial'
        if partial.exists():
            shutil.rmtree(partial)
        self.stdout.write(f'Making release {name} from {source.name} ...')
        failure = None
        try:
            shutil.copyfile(source, copy)
            export(copy, partial, name=name, report=lambda *args: None)
            manifest = self._manifest(partial)
            self._verify(partial, manifest)
            works = self._check(partial)
        except CommandError as error:
            failure = error
        except Exception as error:  # a damaged or foreign file fails inside the export
            failure = CommandError(f'{source.name} could not be made into a release: {error}')
        if failure is not None:
            if partial.exists():
                shutil.rmtree(partial, ignore_errors=True)
        for leftover in (copy, Path(f'{copy}-journal'), Path(f'{copy}-wal'), Path(f'{copy}-shm')):
            try:
                leftover.unlink(missing_ok=True)
            except OSError:
                self.stderr.write(f'Could not remove {leftover}; delete it by hand.')
        if failure is not None:
            raise failure
        os.replace(partial, target)
        return target, works

    # ------------------------------------------------------------------ checks

    def _check(self, folder: Path) -> int:
        """Open the release exactly as the site will, and count its works."""
        try:
            reader = library.open_reader(str(folder))
        except library.Unavailable as error:
            raise CommandError(str(error)) from error
        try:
            figures = reader.totals()
            works = figures.get('works_text', 0) + figures.get('works_counts', 0)
        except Exception as error:
            raise CommandError(f'{folder.name} cannot be read: {error}') from error
        finally:
            reader.close()
        if not works:
            raise CommandError(f'{folder.name} holds no books')
        return works
