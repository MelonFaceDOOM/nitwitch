#!/usr/bin/env python3
"""Publish a new rarewords library to the server in one step.

Run from this PC (the repo checkout that holds your .env):

    python tools/publish_rarewords.py --commit f412349 --sha256 bfa28753...

Steps, in the order the rarewords project recommends (each works with the
old version of the others):

  1. preflight  hash the local file (and compare with --sha256), reach the
                server, check the site, venv and rarewords clone are there
  2. package    ~/rarewords: git fetch, fast-forward to --commit, pip install
                into the site venv, send gunicorn HUP so new workers load
                it (no sudo, no downtime)
  3. upload     scp to a staging folder as .part, compare sha256 on the
                server with the local one, then rename it into place
  4. install    manage.py rarewords_install <staged file> (switches the
                symlink, no restart), check the live file's sha256, delete
                the staged copy

Every step checks first and skips work already done, so a re-run after a
failure picks up where it stopped. The first failure stops the run.

  --dry-run   connect to nothing; print every server command it would run
  --check     connect and run only read-only commands; print what it would do

Standard library only, plus the ssh and scp on PATH. The SSH target comes
from SSH_HOST, SSH_USER, SSH_PORT and SSH_PKEY (the same settings the DB
tunnel uses), read from the environment or the repo's .env; --host
overrides it with any ssh destination. Nothing from .env is printed except
the user@host it connects to.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import posixpath
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

DEFAULTS = {
    'file': 'D:/code/new_words/data/library.sqlite',
    'site': '~/nitwitch',
    'venv': '~/nitwitch/venv',
    'clone': '~/rarewords',
    'library': '/mnt/md0/rarewords/library.sqlite',  # RAREWORDS_LIBRARY on the server
    'staging': '~/rarewords-upload',
    'service': 'gunicorn',
}
STAMP = '.rarewords-commit'  # in the venv: the commit last pip-installed there
SHA256 = re.compile(r'^[0-9a-f]{64}$')
COMMIT = re.compile(r'^[0-9a-f]{7,40}$')
SERVICE = re.compile(r'^[A-Za-z0-9@._-]+$')


class Failed(Exception):
    """A step failed; the run stops here."""


# ------------------------------------------------------------------- config

def read_env_file(path: Path) -> dict[str, str]:
    """KEY=value lines; comments, blanks and `export ` prefixes allowed."""
    values: dict[str, str] = {}
    try:
        text = path.read_text(encoding='utf-8-sig')
    except OSError:
        return values
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, _, value = line.removeprefix('export ').partition('=')
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in '"\'':
            value = value[1:-1]
        else:
            value = value.split(' #', 1)[0].strip()
        values[key.strip()] = value
    return values


def ssh_target(host: str | None, env: dict[str, str]) -> tuple[str, list[str], list[str]]:
    """(destination, ssh options, scp options) from --host or SSH_* settings."""
    common = ['-o', 'ConnectTimeout=20', '-o', 'ServerAliveInterval=30']
    key = env.get('SSH_PKEY')
    if key:
        key = os.path.expanduser(key)
        if not os.path.isfile(key):
            raise Failed('SSH_PKEY in .env points at no file (check the path)')
        common += ['-i', key]
    port = env.get('SSH_PORT', '').strip()
    if host:
        dest = host
    else:
        if not env.get('SSH_HOST'):
            raise Failed('no server: set SSH_HOST (and SSH_USER) in .env, or pass --host')
        dest = f"{env['SSH_USER']}@{env['SSH_HOST']}" if env.get('SSH_USER') else env['SSH_HOST']
    ssh_opts, scp_opts = list(common), list(common)
    if port and port != '22':
        ssh_opts += ['-p', port]
        scp_opts += ['-P', port]
    return dest, ssh_opts, scp_opts


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def q(path: str) -> str:
    """Quote a server path for the remote shell, keeping a leading ~/ live."""
    if path == '~':
        return '~'
    if path.startswith('~/'):
        return '~/' + shlex.quote(path[2:])
    return shlex.quote(path)


def master_is_mine(service: str) -> str:
    """Shell test: the service's main process belongs to the SSH user."""
    return (f'test "$(ps -o user= -p "$(systemctl show -p MainPID --value {service})" 2>/dev/null'
            f' | tr -d " ")" = "$(id -un)"')


def reload_command(service: str, wait: int = 60) -> str:
    """HUP the gunicorn master and wait until every old worker is replaced.

    gunicorn answers HUP by starting new workers, which import the app (and
    so the new rarewords package) afresh, then stopping the old ones once
    their requests are done: no downtime and no sudo, since the master runs
    as the SSH user. (That holds only without --preload, which the unit
    does not use.)
    """
    return (
        f'pid=$(systemctl show -p MainPID --value {service}); '
        f'if [ "${{pid:-0}}" -le 0 ]; then echo "{service} is not running" >&2; exit 1; fi; '
        'old=$(pgrep -P "$pid"); kill -HUP "$pid" || exit 1; i=0; '
        f'while [ $i -lt {wait} ]; do sleep 1; i=$((i+1)); new=" $(echo $(pgrep -P "$pid")) "; left=0; '
        'for w in $old; do case "$new" in *" $w "*) left=1;; esac; done; '
        'if [ "$new" != "  " ] && [ $left = 0 ]; then echo "workers replaced after ${i}s"; exit 0; fi; done; '
        f'echo "{service} workers were not replaced within {wait}s" >&2; exit 1'
    )


# ------------------------------------------------------------------- runner

class Server:
    """Runs commands on the server over ssh, or only shows them.

    mode 'run': everything runs. 'check': reads run, changes are shown only.
    'dry': nothing runs; every read answers None ("unknown").
    """

    def __init__(self, dest, ssh_opts, scp_opts, mode='run', verbose=False, out=print,
                 ssh='ssh', scp='scp', execute=subprocess.run):
        self.dest, self.ssh_opts, self.scp_opts = dest, ssh_opts, scp_opts
        self.mode, self.verbose, self.out = mode, verbose, out
        self.ssh, self.scp, self.execute = ssh, scp, execute
        self.home: str | None = None

    def path(self, p: str) -> str:
        """~/x -> /home/user/x once the home folder is known."""
        if self.home and (p == '~' or p.startswith('~/')):
            return self.home + p[1:]
        return p

    def read(self, cmd: str, ok_codes=(0,)) -> str | None:
        """A read-only command: its stdout, or None in a dry run."""
        if self.mode == 'dry':
            self.out(f'    [server, read] {cmd}')
            return None
        if self.verbose:
            self.out(f'    [server, read] {cmd}')
        result = self.execute([self.ssh, *self.ssh_opts, self.dest, cmd],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if result.returncode not in ok_codes:
            raise Failed(f'server command failed ({result.returncode}): {cmd}\n{result.stderr.strip()}')
        return result.stdout

    def test(self, cmd: str) -> bool | None:
        """A read-only yes/no check (exit 0 = yes, 1 = no); None in a dry run."""
        out = self.read(f'if {cmd}; then echo yes; else echo no; fi')
        return None if out is None else out.strip() == 'yes'

    def change(self, cmd: str, stream=True) -> bool:
        """A command that changes the server. True if it ran."""
        if self.mode != 'run':
            self.out(f'    would run: {cmd}')
            return False
        self.out(f'    $ {cmd}')
        result = self.execute([self.ssh, *self.ssh_opts, self.dest, cmd],
                              stdout=None if stream else subprocess.PIPE, stderr=None if stream else subprocess.PIPE,
                              text=True)
        if result.returncode != 0:
            detail = '' if stream else '\n' + (result.stderr or '').strip()
            raise Failed(f'server command failed ({result.returncode}): {cmd}{detail}')
        return True

    def upload(self, local: Path, remote: str) -> bool:
        if self.mode != 'run':
            self.out(f'    would copy: {local} -> {self.dest}:{remote}')
            return False
        self.out(f'    copying {local.name} -> {remote}')
        # Run from the file's folder with a bare name: a Windows drive letter
        # ("D:/...") would otherwise read as a host name to some scp builds.
        result = self.execute([self.scp, *self.scp_opts, local.name, f'{self.dest}:{remote}'], cwd=str(local.parent))
        if result.returncode != 0:
            raise Failed(f'scp failed ({result.returncode})')
        return True


# -------------------------------------------------------------------- steps

class Publish:
    def __init__(self, server: Server, args, out=print):
        self.s, self.a, self.out = server, args, out

    def run(self) -> None:
        steps = [('preflight', self.preflight)]
        if not self.a.skip_package:
            steps.append(('package', self.package))
        if not self.a.skip_library:
            steps += [('upload', self.upload), ('install', self.install)]
        for n, (name, step) in enumerate(steps, 1):
            self.out(f'\n[{n}/{len(steps)}] {name}')
            step()
        self.out('\nDone.' if self.s.mode == 'run' else '\nNothing was changed (%s).' % (
            'dry run' if self.s.mode == 'dry' else 'check'))

    # 1 -------------------------------------------------------------------
    def preflight(self) -> None:
        a, s = self.a, self.s
        if not a.skip_library:
            if not a.file.is_file():
                raise Failed(f'no library file at {a.file}')
            size = a.file.stat().st_size
            self.out(f'    local file {a.file} ({size / 1e6:.1f} MB)')
            self.sha = sha256_of(a.file)
            self.out(f'    sha256 {self.sha}')
            if a.sha256 and a.sha256 != self.sha:
                raise Failed(f'local file is not the expected one: sha256 {self.sha}, expected {a.sha256}')
        home = s.read('printf %s "$HOME"')
        if home is not None:
            if not home.startswith('/'):
                raise Failed(f'unexpected home folder on the server: {home!r}')
            s.home = home
        self.out(f'    server {s.dest}' + (f' (home {home})' if home else ''))
        checks = [(f'test -f {q(s.path(a.site))}/manage.py', f'site at {a.site}'),
                  (f'test -x {q(s.path(a.venv))}/bin/python', f'venv at {a.venv}')]
        if not a.skip_package:
            checks.append((f'test -d {q(s.path(a.clone))}/.git', f'rarewords clone at {a.clone}'))
            checks.append((master_is_mine(a.service),
                           f'{a.service} running as the SSH user (so it can be reloaded without sudo)'))
        if not a.skip_library:
            checks.append((f'test -d {q(posixpath.dirname(a.library))}', f'library folder {posixpath.dirname(a.library)}'))
        for cmd, what in checks:
            found = s.test(cmd)
            if found is False:
                raise Failed(f'check failed on the server: {what}')
            if found:
                self.out(f'    ok: {what}')

    # 2 -------------------------------------------------------------------
    def package(self) -> None:
        a, s = self.a, self.s
        git = f'git -C {q(s.path(a.clone))}'
        py = f'{q(s.path(a.venv))}/bin/python'
        stamp = f'{q(s.path(a.venv))}/{STAMP}'

        head = s.read(f'{git} rev-parse HEAD')
        head = head.strip() if head else None
        installed = s.read(f'cat {stamp} 2>/dev/null || true')
        installed = installed.strip() if installed else None
        if head is not None:
            self.out(f'    now: rarewords at {head[:12]}, venv stamp {installed[:12] if installed else "none"}')
        if head and head.startswith(a.commit) and installed == head:
            self.out(f'    skip: rarewords {head[:12]} is already checked out and installed')
            return

        target = head if head and head.startswith(a.commit) else None
        if target is None:
            dirty = s.read(f'{git} status --porcelain --untracked-files=no')
            if dirty and dirty.strip():
                raise Failed(f'{a.clone} has local changes; not touching it:\n{dirty.rstrip()}')
            s.change(f'{git} fetch --quiet origin')
            full = s.read(f'{git} rev-parse --verify --quiet {a.commit}^{{commit}}', ok_codes=(0, 1))
            if full is not None and not full.strip():
                if s.mode == 'run':
                    raise Failed(f'commit {a.commit} is not in {a.clone} after fetching')
                self.out(f'    note: {a.commit} is not fetched yet; the run would fetch it first')
            full = full.strip() if full and full.strip() else a.commit
            s.change(f'{git} merge --ff-only --quiet {full}')
            if s.mode == 'run':
                head = s.read(f'{git} rev-parse HEAD').strip()
                if head != full:
                    raise Failed(f'{a.clone} is at {head[:12]}, not {full[:12]} (it is ahead or has diverged); '
                                 'move it by hand, then re-run')
                self.out(f'    rarewords checked out at {head[:12]}')
            target = full
        else:
            self.out(f'    rarewords already at {head[:12]}; installing it into the venv')

        # A local folder is reinstalled even when its version string has not
        # changed (--force-reinstall); the second call adds any new dependency.
        s.change(f'{py} -m pip install --quiet --force-reinstall --no-deps {q(s.path(a.clone))}'
                 f' && {py} -m pip install --quiet {q(s.path(a.clone))}')
        s.change(f'{py} -c "import rarewords.store"')
        s.change(reload_command(a.service))
        # Written last: if anything above failed, a re-run does it all again.
        s.change(f'printf "%s\\n" {target} > {stamp}', stream=False)
        if s.mode == 'run':
            self.out(f'    rarewords {target[:12]} installed; {a.service} workers reloaded')

    # 3 -------------------------------------------------------------------
    def live_sha(self, show=False) -> str | None:
        out = self.s.read(f'f=$(readlink -f {q(self.a.library)}) && test -f "$f" && sha256sum "$f" || true')
        if show and out is not None:
            self.out(f'    now: live library {posixpath.basename(out.split()[1]) if out.strip() else "none"}')
        return out.split()[0] if out and out.strip() else None

    def staged(self) -> str:
        return f'{self.s.path(self.a.staging)}/library-{self.sha[:12]}.sqlite'

    def upload(self) -> None:
        s = self.s
        live = self.live_sha(show=True)
        if live == self.sha:
            self.out('    skip: the live library already is this file')
            self.already_live = True
            return
        self.already_live = False
        staged = self.staged()
        have = s.read(f'test -f {q(staged)} && sha256sum {q(staged)} || true')
        if have and have.split()[0] == self.sha:
            self.out(f'    skip: {staged} is already uploaded and matches')
            return
        part = staged + '.part'
        s.change(f'mkdir -p {q(s.path(self.a.staging))}', stream=False)
        if s.upload(self.a.file, part):
            got = s.read(f'sha256sum {q(part)}').split()[0]
            if got != self.sha:
                s.change(f'rm -f {q(part)}', stream=False)
                raise Failed(f'upload damaged: server has sha256 {got}, local {self.sha}; removed it, re-run')
            self.out(f'    sha256 matches on the server')
        s.change(f'mv -f {q(part)} {q(staged)}', stream=False)

    # 4 -------------------------------------------------------------------
    def install(self) -> None:
        s, a = self.s, self.a
        if getattr(self, 'already_live', False):
            self.out('    skip: nothing to install')
            return
        staged = self.staged()
        link = f'readlink -f {q(a.library)} || true'
        before = s.read(link)
        s.change(f'cd {q(s.path(a.site))} && {q(s.path(a.venv))}/bin/python manage.py rarewords_install {q(staged)}')
        if s.mode != 'run':
            s.change(f'rm -f {q(staged)}', stream=False)
            return
        after = s.read(link).strip()
        if not after or after == (before or '').strip():
            raise Failed(f'{a.library} still points at {after or "nothing"}; the install did not switch it')
        self.out(f'    live: {a.library} -> {posixpath.basename(after)}')
        if self.live_sha() == self.sha:
            self.out('    live library matches the local file')
        else:
            # rarewords_install opens the file with the installed package,
            # which brings an older library's tables up to date in place.
            self.out('    note: the live file differs from the upload (the install updated its tables)')
        s.change(f'rm -f {q(staged)}', stream=False)


# --------------------------------------------------------------------- main

def parse_args(argv=None):
    p = argparse.ArgumentParser(description='Publish a rarewords library (and package) to the server.',
                                formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    p.add_argument('file', nargs='?', type=Path, default=Path(DEFAULTS['file']), help='local library.sqlite')
    p.add_argument('--commit', help='rarewords commit to install in the site venv (hex); required unless --skip-package')
    p.add_argument('--sha256', help="the library's expected sha256; checked before anything is sent")
    p.add_argument('--skip-package', action='store_true', help='leave the rarewords package as it is')
    p.add_argument('--skip-library', action='store_true', help='only update the package')
    mode = p.add_mutually_exclusive_group()
    mode.add_argument('--dry-run', action='store_true', help='connect to nothing; print the commands')
    mode.add_argument('--check', action='store_true', help='run read-only commands only; print what would change')
    p.add_argument('--host', help='ssh destination (alias or user@host); default from SSH_* in .env')
    p.add_argument('--env-file', type=Path, default=REPO / '.env', help='where to read SSH_* settings')
    p.add_argument('--site', default=DEFAULTS['site'], help='site checkout on the server')
    p.add_argument('--venv', default=DEFAULTS['venv'], help="the site's venv on the server")
    p.add_argument('--clone', default=DEFAULTS['clone'], help='rarewords git clone on the server')
    p.add_argument('--library', default=DEFAULTS['library'], help='RAREWORDS_LIBRARY on the server (absolute)')
    p.add_argument('--staging', default=DEFAULTS['staging'], help='server folder uploads land in')
    p.add_argument('--service', default=DEFAULTS['service'], help='systemd unit to reload (HUP) after a package update')
    p.add_argument('-v', '--verbose', action='store_true', help='also print read-only server commands')
    a = p.parse_args(argv)
    if a.skip_package and a.skip_library:
        p.error('--skip-package and --skip-library leave nothing to do')
    if not a.skip_package:
        if not a.commit:
            p.error('--commit is required (or pass --skip-package)')
        a.commit = a.commit.lower()
        if not COMMIT.match(a.commit):
            p.error('--commit must be a hex commit id (7 to 40 characters)')
    if a.sha256:
        a.sha256 = a.sha256.lower()
        if not SHA256.match(a.sha256):
            p.error('--sha256 must be 64 hex characters')
    if not a.library.startswith('/'):
        p.error('--library must be an absolute path')
    if not SERVICE.match(a.service):
        p.error('--service is not a unit name')
    a.file = a.file.expanduser().resolve()
    return a


def main(argv=None, execute=subprocess.run, out=print) -> int:
    a = parse_args(argv)
    try:
        env = {**read_env_file(a.env_file), **{k: v for k, v in os.environ.items() if k.startswith('SSH_')}}
        dest, ssh_opts, scp_opts = ssh_target(a.host, env)
        mode = 'dry' if a.dry_run else 'check' if a.check else 'run'
        ssh, scp = shutil.which('ssh') or 'ssh', shutil.which('scp') or 'scp'
        if mode != 'dry' and execute is subprocess.run and not shutil.which('ssh'):
            raise Failed('ssh is not on PATH')
        server = Server(dest, ssh_opts, scp_opts, mode=mode, verbose=a.verbose, out=out,
                        ssh=ssh, scp=scp, execute=execute)
        Publish(server, a, out=out).run()
    except Failed as error:
        out(f'\nFAILED: {error}\nStopped here; fix it and re-run (finished steps are skipped).')
        return 1
    except KeyboardInterrupt:
        out('\nInterrupted; re-run to continue (finished steps are skipped).')
        return 130
    return 0


if __name__ == '__main__':
    sys.exit(main())
