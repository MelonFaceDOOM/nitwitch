"""Tests for publish_rarewords.py against a fake server (no ssh, no network).

    python -m unittest discover -s tools -p "test_*.py"
"""

import contextlib
import hashlib
import io
import json
import os
import shlex
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import publish_rarewords as pr  # noqa: E402

HOME = '/home/melon'
LIB = '/mnt/md0/rarewords/library.sqlite'
NEW = 'f412349' + 'a' * 33
OLD = '0123456' + 'b' * 33


class FakeServer:
    """Answers the commands publish_rarewords sends, keeping state in memory."""

    def __init__(self, local_sha):
        self.local_sha = local_sha
        self.files = {f'{HOME}/nitwitch/manage.py', f'{HOME}/nitwitch/venv/bin/python', f'{HOME}/rarewords/.git',
                      '/mnt/md0/rarewords'}
        self.uploads = {}              # path -> sha256 of files in staging
        self.head, self.stamp = OLD, OLD
        self.origin = NEW              # what a fetch makes available
        self.fetched = False
        self.ahead = False             # merge --ff-only leaves HEAD past the commit
        self.dirty = ''
        self.live_target, self.live_sha = '/mnt/md0/rarewords/library-20261201-000000.sqlite', 'c' * 64
        self.corrupt_upload = False
        self.fail = None               # regex: that command exits 1
        self.log = []                  # every command, in order
        self.restarts = 0
        self.master_user_is_me = True  # gunicorn's master runs as the SSH user
        self.installs = 0

    def __call__(self, argv, stdout=None, stderr=None, text=None, cwd=None):
        if Path(argv[0]).stem == 'scp':
            dest = argv[-1].split(':', 1)[1]
            self.log.append(f'scp {dest}')
            self.uploads[dest] = 'd' * 64 if self.corrupt_upload else self.local_sha
            return subprocess.CompletedProcess(argv, 0, '', '')
        cmd = argv[-1]
        self.log.append(cmd)
        if self.fail and re.search(self.fail, cmd):
            return subprocess.CompletedProcess(argv, 1, '', 'boom')
        rc, out = self.answer(cmd)
        return subprocess.CompletedProcess(argv, rc, out, '')

    def answer(self, cmd):
        if cmd == 'printf %s "$HOME"':
            return 0, HOME
        if 'ps -o user=' in cmd:
            return 0, 'yes\n' if self.master_user_is_me else 'no\n'
        if m := re.fullmatch(r'if test -[fxd] (\S+); then echo yes; else echo no; fi', cmd):
            return 0, 'yes\n' if m[1] in self.files else 'no\n'
        if cmd.endswith('rev-parse HEAD'):
            return 0, self.head + '\n'
        if cmd.startswith('cat ') and pr.STAMP in cmd:
            return 0, (self.stamp + '\n') if self.stamp else ''
        if 'status --porcelain' in cmd:
            return 0, self.dirty
        if cmd.endswith('fetch --quiet origin'):
            self.fetched = True
            return 0, ''
        if m := re.search(r'rev-parse --verify --quiet (\w+)\^\{commit\}', cmd):
            return (0, self.origin + '\n') if self.fetched and self.origin.startswith(m[1]) else (1, '')
        if m := re.search(r'merge --ff-only --quiet (\w+)$', cmd):
            if not self.ahead:
                self.head = m[1]
            return 0, ''
        if 'pip install' in cmd or 'import rarewords.reader' in cmd:
            return 0, ''
        if cmd.startswith('pid=$(systemctl show -p MainPID'):
            assert 'kill -HUP' in cmd and 'sudo' not in cmd
            self.restarts += 1
            return 0, ''
        if m := re.fullmatch(r'printf "%s\\n" (\w+) > \S+', cmd):
            self.stamp = m[1]
            return 0, ''
        if cmd.startswith('f=$(readlink -f'):
            return 0, f'{self.live_sha}  {self.live_target}\n'
        if m := re.fullmatch(r'test -f (\S+) && sha256sum \S+ \|\| true', cmd):
            return 0, f'{self.uploads[m[1]]}  {m[1]}\n' if m[1] in self.uploads else ''
        if m := re.fullmatch(r'sha256sum (\S+)', cmd):
            return (0, f'{self.uploads[m[1]]}  {m[1]}\n') if m[1] in self.uploads else (1, '')
        if cmd.startswith('mkdir -p'):
            return 0, ''
        if m := re.fullmatch(r'mv -f (\S+) (\S+)', cmd):
            self.uploads[m[2]] = self.uploads.pop(m[1])
            return 0, ''
        if cmd.startswith('readlink -f'):
            return 0, self.live_target + '\n'
        if m := re.search(r'manage\.py rarewords_install (\S+)$', cmd):
            self.installs += 1
            self.live_target = f'/mnt/md0/rarewords/library-2026121{self.installs}-000000.sqlite'
            self.live_sha = self.uploads[m[1]]
            return 0, ''
        if m := re.fullmatch(r'rm -f (\S+)', cmd):
            self.uploads.pop(m[1], None)
            return 0, ''
        raise AssertionError(f'unexpected server command: {cmd}')


class PublishTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # Run by manage.py, the settings have put the real .env's server in the environment, which wins over --env-file.
        outside = {k: v for k, v in os.environ.items() if not k.startswith('SSH_')}
        patch = mock.patch.dict(os.environ, outside, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.dir = Path(tmp.name)
        self.lib = self.dir / 'library.sqlite'
        self.lib.write_bytes(b'a library')
        self.sha = hashlib.sha256(b'a library').hexdigest()
        self.env = self.dir / '.env'
        self.env.write_text('SSH_HOST=example.test\nSSH_USER=melon\nSSH_PASSWORD="hunter2"\n')
        self.server = FakeServer(self.sha)
        self.staged = f'{HOME}/rarewords-upload/library-{self.sha[:12]}.sqlite'

    def publish(self, *extra, commit='f412349'):
        lines = []
        args = [str(self.lib), '--env-file', str(self.env), *extra]
        if commit:
            args += ['--commit', commit]
        code = pr.main(args, execute=self.server, out=lines.append)
        self.output = '\n'.join(lines)
        return code

    def changes(self):
        reads = ('printf %s', 'if test', 'cat ', 'f=$(readlink', 'test -f ', 'sha256sum ', 'readlink -f')
        git_reads = (' rev-parse ', ' status --porcelain')
        return [c for c in self.server.log
                if not c.startswith(reads) and not any(r in c for r in git_reads)]

    # ---------------------------------------------------------------- happy path
    def test_full_run(self):
        self.assertEqual(self.publish('--sha256', self.sha), 0, self.output)
        s = self.server
        self.assertEqual((s.head, s.stamp), (NEW, NEW))
        self.assertEqual(s.restarts, 1)
        self.assertEqual(s.installs, 1)
        self.assertEqual(s.live_sha, self.sha)
        self.assertEqual(s.uploads, {}, 'staged copy is removed after install')
        # Order: package before upload before install.
        log = s.log
        self.assertLess(log.index(next(c for c in log if 'kill -HUP' in c)),
                        log.index(f'scp {self.staged}.part'))
        self.assertIn('Done.', self.output)

    def test_rerun_after_success_changes_nothing(self):
        self.assertEqual(self.publish(), 0)
        self.server.log.clear()
        self.assertEqual(self.publish(), 0, self.output)
        self.assertEqual(self.changes(), [])
        self.assertIn('already checked out and installed', self.output)
        self.assertIn('live library already is this file', self.output)

    # ---------------------------------------------------------------- local checks
    def test_wrong_local_file_stops_before_connecting(self):
        self.assertEqual(self.publish('--sha256', 'e' * 64), 1)
        self.assertEqual(self.server.log, [])
        self.assertIn('not the expected one', self.output)

    def test_missing_local_file(self):
        self.lib.unlink()
        self.assertEqual(self.publish(), 1)
        self.assertEqual(self.server.log, [])

    def test_bad_commit_is_refused(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                self.publish(commit='main; rm -rf ~')
            with self.assertRaises(SystemExit):
                self.publish(commit=None)
        self.assertEqual(self.server.log, [])

    def test_secrets_are_not_printed(self):
        self.publish('--dry-run')
        self.assertNotIn('hunter2', self.output)
        self.assertIn('melon@example.test', self.output)

    # ---------------------------------------------------------------- modes
    def test_dry_run_contacts_nothing(self):
        self.assertEqual(self.publish('--dry-run'), 0, self.output)
        self.assertEqual(self.server.log, [])
        self.assertIn('would run: cd ~/nitwitch', self.output)
        self.assertIn('Nothing was changed (dry run)', self.output)

    def test_check_only_reads(self):
        self.assertEqual(self.publish('--check'), 0, self.output)
        self.assertEqual(self.changes(), [])
        self.assertEqual((self.server.head, self.server.installs), (OLD, 0))
        self.assertIn('kill -HUP', self.output)
        self.assertIn(f'now: rarewords at {OLD[:12]}, venv stamp {OLD[:12]}', self.output)
        self.assertIn('now: live library library-20261201-000000.sqlite', self.output)
        self.assertIn('would copy:', self.output)

    def test_skip_package(self):
        self.assertEqual(self.publish('--skip-package', commit=None), 0, self.output)
        self.assertEqual(self.server.restarts, 0)
        self.assertEqual(self.server.installs, 1)

    def test_skip_library(self):
        self.lib.unlink()  # not needed then
        self.assertEqual(self.publish('--skip-library'), 0, self.output)
        self.assertEqual(self.server.installs, 0)
        self.assertEqual(self.server.stamp, NEW)

    # ---------------------------------------------------------------- package step
    def test_package_checked_out_but_not_installed_is_installed(self):
        self.server.head = NEW  # git moved earlier, pip or the restart failed
        self.assertEqual(self.publish('--skip-library'), 0, self.output)
        self.assertFalse(self.server.fetched)
        self.assertEqual((self.server.stamp, self.server.restarts), (NEW, 1))

    def test_clone_ahead_of_commit_stops(self):
        self.server.ahead = True
        self.assertEqual(self.publish(), 1)
        self.assertIn('ahead or has diverged', self.output)
        self.assertFalse(any('pip install' in c for c in self.server.log))
        self.assertEqual(self.server.installs, 0)

    def test_dirty_clone_stops(self):
        self.server.dirty = ' M rarewords/store.py\n'
        self.assertEqual(self.publish(), 1)
        self.assertIn('local changes', self.output)
        self.assertFalse(self.server.fetched)

    def test_unknown_commit_stops(self):
        self.assertEqual(self.publish(commit='9999999'), 1)
        self.assertIn('not in ~/rarewords after fetching', self.output)

    def test_restart_failure_stops_and_rerun_retries(self):
        self.server.fail = r'kill -HUP'
        self.assertEqual(self.publish(), 1)
        self.assertEqual(self.server.stamp, OLD, 'stamp is written only after the restart')
        self.assertFalse(any(c.startswith('scp') for c in self.server.log), 'no upload after a failure')
        self.server.fail = None
        self.assertEqual(self.publish(), 0, self.output)
        self.assertEqual((self.server.stamp, self.server.restarts), (NEW, 1))

    # ---------------------------------------------------------------- upload / install
    def test_damaged_upload_is_removed_and_not_installed(self):
        self.server.corrupt_upload = True
        self.assertEqual(self.publish('--skip-package', commit=None), 1)
        self.assertIn('upload damaged', self.output)
        self.assertEqual(self.server.uploads, {})
        self.assertEqual(self.server.installs, 0)

    def test_staged_file_already_there_is_not_sent_again(self):
        self.server.uploads[self.staged] = self.sha
        self.assertEqual(self.publish('--skip-package', commit=None), 0, self.output)
        self.assertFalse(any(c.startswith('scp') for c in self.server.log))
        self.assertEqual(self.server.installs, 1)

    def test_failed_install_keeps_staged_file(self):
        self.server.fail = r'rarewords_install'
        self.assertEqual(self.publish('--skip-package', commit=None), 1)
        self.assertEqual(self.server.uploads, {self.staged: self.sha})
        self.server.fail = None
        self.server.log.clear()
        self.assertEqual(self.publish('--skip-package', commit=None), 0, self.output)
        self.assertFalse(any(c.startswith('scp') for c in self.server.log), 're-run reuses the upload')

    def test_master_owned_by_someone_else_stops_in_preflight(self):
        self.server.master_user_is_me = False
        self.assertEqual(self.publish(), 1)
        self.assertIn('reloaded without sudo', self.output)
        self.assertEqual(self.changes(), [])

    def test_reload_check_skipped_without_package(self):
        self.server.master_user_is_me = False
        self.assertEqual(self.publish('--skip-package', commit=None), 0, self.output)

    def test_missing_server_folder_stops_in_preflight(self):
        self.server.files.discard('/mnt/md0/rarewords')
        self.assertEqual(self.publish(), 1)
        self.assertIn('library folder /mnt/md0/rarewords', self.output)
        self.assertEqual(self.changes(), [])


class ConfigTests(unittest.TestCase):
    def test_env_file_parsing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / '.env'
            path.write_text('# c\nexport SSH_HOST=a.test\nSSH_USER="u"\nSSH_PORT=2222 # note\n\nJUNK\n')
            env = pr.read_env_file(path)
        self.assertEqual(env, {'SSH_HOST': 'a.test', 'SSH_USER': 'u', 'SSH_PORT': '2222'})
        dest, ssh_opts, scp_opts = pr.ssh_target(None, env)
        self.assertEqual(dest, 'u@a.test')
        self.assertIn('-p', ssh_opts)
        self.assertIn('-P', scp_opts)

    def test_host_flag_wins(self):
        self.assertEqual(pr.ssh_target('nitwitch', {'SSH_HOST': 'a.test'})[0], 'nitwitch')

    def test_no_host_at_all(self):
        with self.assertRaises(pr.Failed):
            pr.ssh_target(None, {})

    def test_reload_command_needs_no_sudo(self):
        cmd = pr.reload_command('gunicorn')
        self.assertNotIn('sudo', cmd)
        self.assertIn('kill -HUP "$pid"', cmd)
        self.assertIn('systemctl show -p MainPID --value gunicorn', cmd)

    def test_quoting_keeps_tilde(self):
        self.assertEqual(pr.q('~/a b'), "~/'a b'")
        self.assertEqual(pr.q('/x;y'), "'/x;y'")


if __name__ == '__main__':
    unittest.main()


# ------------------------------------------------------------------ release folders

LIBDIR = f'{HOME}/rarewords-library'
LINK = f'{LIBDIR}/current'


class ReleaseServer:
    """A fake server for release folders: files by path, each (sha256, bytes)."""

    def __init__(self):
        self.files: dict[str, tuple[str, int]] = {}
        self.manifests: dict[str, str] = {}      # folder -> manifest.json text
        self.live = None                         # folder the symlink points at
        self.setting = LINK
        self.can_move = True
        self.free = 10 ** 12
        self.corrupt = False
        self.unmarked = False                    # the library folder holds other things and no mark
        self.marked = False
        self.previous = None                     # folder the `previous` link points at
        self.removals = ''                       # what `rarewords_install --removals` lists
        self.log, self.sent, self.linked, self.installs, self.restarts = [], [], [], 0, 0
        self.stamp = OLD
        self.head = OLD
        self.order = []                          # 'install' and 'reload', as they happen

    def __call__(self, argv, stdout=None, stderr=None, text=None, cwd=None):
        if Path(argv[0]).stem == 'scp':
            local, dest = Path(cwd) / argv[-2], argv[-1].split(':', 1)[1]
            data = local.read_bytes()
            sha = hashlib.sha256(data).hexdigest()
            self.files[dest] = ('d' * 64 if self.corrupt else sha, len(data))
            if dest.endswith('manifest.json.part'):
                self.manifests[dest] = data.decode()
            self.sent.append(dest)
            self.log.append(f'scp {dest}')
            return subprocess.CompletedProcess(argv, 0, '', '')
        cmd = argv[-1]
        self.log.append(cmd)
        rc, out = self.answer(cmd)
        return subprocess.CompletedProcess(argv, rc, out, '')

    def answer(self, cmd):
        if cmd == 'printf %s "$HOME"':
            return 0, HOME
        if 'ps -o user=' in cmd:
            return 0, 'yes\n'
        if cmd.endswith('rarewords_install --removals'):
            return 0, self.removals
        if 'rarewords_install --help' in cmd:
            return 0, 'yes\n' if self.can_move else 'no\n'
        if m := re.fullmatch(r'if test -[fxd] (\S+); then echo yes; else echo no; fi', cmd):
            return 0, 'yes\n'
        if '.rarewords-releases' in cmd and 'ls -A' in cmd:
            return 0, 'no\n' if self.unmarked else 'yes\n'
        if cmd.startswith('mkdir -p') and cmd.endswith('/.rarewords-releases'):
            self.marked = True
            return 0, ''
        if 'print(settings.RAREWORDS_LIBRARY)' in cmd:
            return 0, self.setting + '\n'
        if cmd.startswith('f=$(readlink -f') and 'manifest.json' in cmd:
            return 0, self.manifests.get(self.live, '') if self.live else ''
        if cmd.startswith('readlink -f'):
            return 0, (self.live or '') + '\n'
        if 'df -B1' in cmd:
            return 0, f'{self.free}\n'
        if cmd.endswith('rev-parse HEAD'):
            return 0, self.head + '\n'
        if cmd.startswith('cat ') and pr.STAMP in cmd:
            return 0, self.stamp + '\n'
        if 'status --porcelain' in cmd or cmd.endswith('fetch --quiet origin'):
            return 0, ''
        if re.search(r'rev-parse --verify --quiet (\w+)\^\{commit\}', cmd):
            return 0, NEW + '\n'
        if m := re.search(r'merge --ff-only --quiet (\w+)$', cmd):
            self.head = m[1]
            return 0, ''
        if 'pip install' in cmd or 'import rarewords.reader' in cmd:
            return 0, ''
        if cmd.startswith('pid=$(systemctl show -p MainPID'):
            self.restarts += 1
            self.order.append('reload')
            return 0, ''
        if m := re.fullmatch(r'printf "%s\\n" (\w+) > \S+', cmd):
            self.stamp = m[1]
            return 0, ''
        if m := re.fullmatch(r'test -f (\S+) && test "\$\(stat -c %s \S+\)" = (\d+) && sha256sum \S+ \|\| true', cmd):
            found = self.files.get(m[1])
            return 0, f'{found[0]}  {m[1]}\n' if found and found[1] == int(m[2]) else ''
        if m := re.fullmatch(r'sha256sum (\S+)', cmd):
            return 0, f'{self.files[m[1]][0]}  {m[1]}\n'
        if cmd.startswith('mkdir -p'):
            return 0, ''
        if m := re.fullmatch(r'ln -f (\S+) (\S+)', cmd):
            self.files[m[2]] = self.files[m[1]]
            self.linked.append(m[2])
            return 0, ''
        if m := re.fullmatch(r'mv -f (\S+) (\S+)', cmd):
            self.files[m[2]] = self.files.pop(m[1])
            if m[1] in self.manifests:
                self.manifests[m[2]] = self.manifests.pop(m[1])
            return 0, ''
        if m := re.fullmatch(r'rm -f (\S+)', cmd):
            self.files.pop(m[1], None)
            return 0, ''
        if m := re.search(r'rarewords_install --move (\S+)$', cmd):
            staging = m[1]
            manifest = json.loads(self.manifests[f'{staging}/manifest.json'])
            for entry in manifest['files'].values():
                assert self.files[f'{staging}/{entry["path"]}'] == (entry['sha256'], entry['bytes'])
            target = f'{LIBDIR}/releases/{manifest["name"]}'
            for path in [p for p in self.files if p.startswith(staging + '/')]:
                self.files[target + path[len(staging):]] = self.files.pop(path)
            self.manifests[target] = self.manifests.pop(f'{staging}/manifest.json')
            assert self.marked, 'a release was written into an unmarked folder'
            self.previous, self.live = self.live, target
            self.installs += 1
            self.order.append('install')
            return 0, ''
        if cmd.endswith('rarewords_install --rollback'):
            assert self.previous, 'no previous release'
            self.live, self.previous = self.previous, self.live
            self.order.append('rollback')
            return 0, ''
        if cmd.startswith('curl '):
            return 0, '200 0.01s\n'
        raise AssertionError(f'unexpected server command: {cmd}')


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.env = self.dir / '.env'
        self.env.write_text('SSH_HOST=example.test\nSSH_USER=melon\n')
        self.server = ReleaseServer()

    def release(self, name, files):
        folder = self.dir / name
        folder.mkdir()
        entries = {}
        for key, (path, data) in files.items():
            (folder / path).write_bytes(data)
            entries[key] = {'path': path, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
        (folder / 'manifest.json').write_text(json.dumps({'format': '2', 'name': name, 'files': entries}))
        return folder

    def publish(self, folder, *extra):
        lines = []
        code = pr.main([str(folder), '--env-file', str(self.env), '--library', LINK, '--commit', 'f412349', *extra],
                       execute=self.server, out=lines.append)
        self.output = '\n'.join(lines)
        return code

    def first(self):
        return self.release('2027-01-01', {'library': ('index.sqlite', b'index one'),
                                           'text-0001': ('text-0001.sqlite', b'books one to four thousand'),
                                           'text-0002': ('text-0002.sqlite', b'the next four thousand')})

    def test_first_release(self):
        self.assertEqual(self.publish(self.first(), '--warm-url', 'https://example.test/rarewords/'), 0, self.output)
        s = self.server
        self.assertEqual(s.live, f'{LIBDIR}/releases/2027-01-01')
        self.assertEqual(len([p for p in s.sent if not p.endswith('manifest.json.part')]), 3)
        self.assertEqual(s.order, ['install', 'reload'])  # new workers only once the release is live
        self.assertEqual(s.stamp, NEW)
        self.assertEqual(sum(c.startswith('curl ') for c in s.log), 9)

    def test_shows_which_releases_the_install_removes(self):
        self.server.removals = '2026-12-20\ntrial-9\n'
        self.assertEqual(self.publish(self.first(), '--check'), 0, self.output)
        self.assertIn('will remove older releases 2026-12-20, trial-9', self.output)

    def test_unsafe_options_are_refused(self):
        folder = self.first()
        for bad in ('https://x/$(touch${IFS}marker)', 'https://x/`id`', 'https://x/a;b', "https://x/a'b",
                    'https://x/a b', 'ftp://x/', 'http://-x/', 'https://x/a/../b'):
            with self.subTest(url=bad), self.assertRaises(SystemExit):
                pr.parse_args([str(folder), '--commit', 'f412349', '--library', LINK, '--warm-url', bad])
        for bad in ('/home/melon/x/../../current', '/home/melon/./current', '/home/melon//current', '/home/melon/current/',
                    '/current'):
            with self.subTest(library=bad), self.assertRaises(SystemExit):
                pr.parse_args([str(folder), '--commit', 'f412349', '--library', bad])
        for bad in ('-oProxyCommand=calc', '--', '-p22'):
            with self.subTest(host=bad):
                self.assertEqual(self.publish(folder, f'--host={bad}'), 1)
                self.assertIn('is not an ssh destination', self.output)
        self.assertEqual(self.server.log, [])  # nothing reached the server

    def test_warm_up_keeps_the_address_out_of_the_shell(self):
        self.assertEqual(self.publish(self.first(), '--warm-url', 'https://example.test/rare_words~/'), 0, self.output)
        curls = [c for c in self.server.log if c.startswith('curl ')]
        self.assertEqual(curls[0], "curl -sS -o /dev/null -w '%{http_code} %{time_total}s %{url_effective}\\n' "
                                   "'https://example.test/rare_words~/'")
        for cmd in curls:
            self.assertEqual(shlex.split(cmd)[-1].startswith('https://example.test/rare_words~'), True)

    def test_a_folder_in_other_use_is_never_written_into(self):
        self.server.unmarked = True
        self.assertEqual(self.publish(self.first()), 1)
        self.assertIn('not marked as a rare words library folder', self.output)
        self.assertEqual((self.server.sent, self.server.installs), ([], 0))

    def test_rollback_switches_back_without_sending(self):
        self.assertEqual(self.publish(self.first()), 0, self.output)
        second = self.release('2027-02-01', {'library': ('index.sqlite', b'index two'),
                                             'text-0001': ('text-0001.sqlite', b'books one to four thousand'),
                                             'text-0002': ('text-0002.sqlite', b'the next four thousand')})
        self.assertEqual(self.publish(second), 0, self.output)
        sent, lines = len(self.server.sent), []
        code = pr.main(['--rollback', '--env-file', str(self.env), '--library', LINK,
                        '--warm-url', 'https://example.test/rarewords/'], execute=self.server, out=lines.append)
        output = '\n'.join(lines)
        self.assertEqual(code, 0, output)
        self.assertEqual(self.server.live, f'{LIBDIR}/releases/2027-01-01')
        self.assertIn('live: release 2027-01-01', output)
        self.assertEqual(len(self.server.sent), sent)  # nothing sent
        self.assertNotIn('pip install', '\n'.join(self.server.log[-15:]))
        with self.assertRaises(SystemExit):  # --rollback only switches back
            pr.parse_args(['--rollback', '--commit', 'f412349', '--library', LINK])

    def test_unchanged_files_are_linked_not_sent(self):
        self.assertEqual(self.publish(self.first()), 0, self.output)
        self.server.sent.clear()
        second = self.release('2027-02-01', {'library': ('index.sqlite', b'index two'),
                                             'text-0001': ('text-0001.sqlite', b'books one to four thousand'),
                                             'text-0002': ('text-0002.sqlite', b'the next four thousand, changed'),
                                             'text-0003': ('text-0003.sqlite', b'new books')})
        self.assertEqual(self.publish(second), 0, self.output)
        s = self.server
        self.assertEqual(s.live, f'{LIBDIR}/releases/2027-02-01')
        self.assertEqual(sorted(Path(p).name for p in s.sent),
                         ['index.sqlite.part', 'manifest.json.part', 'text-0002.sqlite.part', 'text-0003.sqlite.part'])
        self.assertEqual([Path(p).name for p in s.linked], ['text-0001.sqlite'])
        self.assertIn('1 reused from the live release', self.output)

    def test_rerun_when_live_sends_nothing(self):
        folder = self.first()
        self.assertEqual(self.publish(folder), 0)
        self.server.sent.clear()
        installs = self.server.installs
        self.assertEqual(self.publish(folder), 0, self.output)
        self.assertEqual((self.server.sent, self.server.installs), ([], installs))
        self.assertIn('already live', self.output)

    def test_interrupted_upload_keeps_what_arrived(self):
        folder = self.first()
        staging = f'{LIBDIR}/releases/.2027-01-01.upload'
        data = b'books one to four thousand'
        self.server.files[f'{staging}/text-0001.sqlite'] = (hashlib.sha256(data).hexdigest(), len(data))
        self.assertEqual(self.publish(folder), 0, self.output)
        self.assertNotIn(f'{staging}/text-0001.sqlite.part', self.server.sent)
        self.assertIn('1 already there', self.output)

    def test_damaged_upload_stops_before_install(self):
        self.server.corrupt = True
        self.assertEqual(self.publish(self.first()), 1)
        self.assertIn('arrived damaged', self.output)
        self.assertEqual((self.server.installs, self.server.restarts, self.server.live), (0, 0, None))

    def test_library_must_match_the_site_setting(self):
        self.server.setting = '/mnt/md0/rarewords/library.sqlite'
        self.assertEqual(self.publish(self.first()), 1)
        self.assertIn('the site reads RAREWORDS_LIBRARY=/mnt/md0/rarewords/library.sqlite', self.output)
        self.assertEqual(self.server.sent, [])

    def test_old_site_code_stops_in_preflight(self):
        self.server.can_move = False
        self.assertEqual(self.publish(self.first()), 1)
        self.assertIn('can install release folders', self.output)

    def test_not_enough_room(self):
        self.server.free = 10
        self.assertEqual(self.publish(self.first()), 1)
        self.assertIn('not enough room', self.output)
        self.assertEqual(self.server.sent, [])

    def test_missing_local_file(self):
        folder = self.first()
        (folder / 'text-0002.sqlite').unlink()
        self.assertEqual(self.publish(folder), 1)
        self.assertIn('missing', self.output)
        self.assertEqual(self.server.log, [])
