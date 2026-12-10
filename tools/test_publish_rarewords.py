"""Tests for publish_rarewords.py against a fake server (no ssh, no network).

    python -m unittest discover -s tools -p "test_*.py"
"""

import contextlib
import hashlib
import io
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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
