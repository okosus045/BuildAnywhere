#!/usr/bin/env python3
"""Build trusted projects in fresh, deliberately inconvenient locations."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from typing import Callable, Optional

VERSION = '0.1.0'
DEFAULT_EXCLUDES = frozenset({'.git', '.venv', 'node_modules', '__pycache__', '.pytest_cache'})
SCENARIOS = {
    'plain': 'project',
    'spaces': 'project with spaces',
    'unicode': 'проект 日本語 ñ',
    'nested': 'nested folder/' + 'long_path_segment_' * 3 + '/project',
}
MAX_OUTPUT = 48_000


class CopyError(Exception):
    pass


class CancelledError(Exception):
    pass


def is_link(path: Path) -> bool:
    # Python 3.10+; also explicitly reject Windows reparse points (including junctions).
    mode = path.lstat()
    return stat.S_ISLNK(mode.st_mode) or bool(getattr(mode, 'st_file_attributes', 0) & 0x400)


def copy_project(source: Path, dest: Path, excludes: set[str], max_bytes: int,
                 cancel: Optional[threading.Event] = None) -> int:
    """Copy regular files only; never follow links, junctions or special files."""
    copied = 0

    def recurse(src: Path, dst: Path) -> None:
        nonlocal copied
        dst.mkdir(parents=True, exist_ok=True)
        for entry in sorted(src.iterdir(), key=lambda p: p.name):
            if cancel is not None and cancel.is_set():
                raise CancelledError("Cancelled while copying")
            if entry.name in excludes:
                continue
            if is_link(entry):
                raise CopyError(f'Linked or reparse-point entry is not copied: {entry.relative_to(source)}')
            attrs = entry.lstat()
            output = dst / entry.name
            if stat.S_ISDIR(attrs.st_mode):
                recurse(entry, output)
            elif stat.S_ISREG(attrs.st_mode):
                copied += attrs.st_size
                if copied > max_bytes:
                    raise CopyError(f'Copy exceeds {max_bytes} bytes. Raise --max-copy-mib or exclude generated directories.')
                shutil.copy2(entry, output, follow_symlinks=False)
            else:
                raise CopyError(f'Special file is not copied: {entry.relative_to(source)}')
    recurse(source, dest)
    return copied


def clean_env(home: Path, path: Optional[str], preserve: list[str]) -> dict[str, str]:
    """Minimal environment; explicit preserve entries only, never export secrets by default."""
    env: dict[str, str] = {}
    for key in ('SYSTEMROOT', 'WINDIR', 'COMSPEC', 'PATHEXT', 'SYSTEMDRIVE', 'LANG', 'LC_ALL', 'LC_CTYPE'):
        if key in os.environ:
            env[key] = os.environ[key]
    for key in preserve:
        if key in os.environ:
            env[key] = os.environ[key]
    env['PATH'] = path if path is not None else os.environ.get('PATH', os.defpath)
    dirs = {'HOME': home, 'USERPROFILE': home, 'TMPDIR': home / 'tmp', 'TMP': home / 'tmp', 'TEMP': home / 'tmp',
            'APPDATA': home / 'AppData/Roaming', 'LOCALAPPDATA': home / 'AppData/Local',
            'XDG_CACHE_HOME': home / '.cache', 'XDG_CONFIG_HOME': home / '.config', 'XDG_DATA_HOME': home / '.local/share',
            'XDG_STATE_HOME': home / '.local/state'}
    for key, value in dirs.items():
        value.mkdir(parents=True, exist_ok=True)
        env[key] = str(value)
    if os.name == 'nt':
        env['HOMEDRIVE'], env['HOMEPATH'] = str(home.drive), str(home)[len(home.drive):]
    env['CI'] = 'true'
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    env['PYTHONUTF8'] = '1'
    env['PYTHONIOENCODING'] = 'utf-8'
    return env


def offline_prefix() -> list[str]:
    """Enforce offline network namespace only when Linux unshare really works."""
    if not sys.platform.startswith('linux') or not shutil.which('unshare'):
        raise RuntimeError('--offline requires Linux with a working unshare network namespace; no build was started.')
    candidate = [shutil.which('unshare') or 'unshare', '--user', '--map-root-user', '--net', '--']
    try:
        original = os.readlink('/proc/self/ns/net')
        command = [*candidate, sys.executable, '-c', 'import os; print(os.readlink("/proc/self/ns/net"))']
        check = subprocess.run(command, capture_output=True, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f'Cannot create offline network namespace: {exc}; no build was started.') from exc
    if check.returncode != 0:
        raise RuntimeError('Cannot create offline network namespace (unshare refused); no build was started.')
    observed = check.stdout.decode('ascii', errors='replace').strip()
    if not observed.startswith('net:[') or observed == original:
        raise RuntimeError('Offline network namespace could not be verified; no build was started.')
    return candidate


def terminate(proc: subprocess.Popen) -> None:
    if os.name == 'posix':
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    elif os.name == 'nt':
        # Ask Windows to terminate descendants too. Fallback to the direct child.
        try:
            subprocess.run(['taskkill', '/pid', str(proc.pid), '/T', '/F'], timeout=5,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired):
            pass
    if proc.poll() is None:
        proc.kill()
    proc.wait()


def tail(path: Path) -> tuple[str, bool]:
    if not path.exists():
        return '', False
    length = path.stat().st_size
    with path.open('rb') as f:
        if length > MAX_OUTPUT:
            f.seek(-MAX_OUTPUT, os.SEEK_END)
        return f.read().decode('utf-8', errors='replace'), length > MAX_OUTPUT


def run_command(command: list[str], cwd: Path, env: dict[str, str], timeout: float, log: Path,
                cancel: Optional[threading.Event] = None) -> dict:
    start = time.monotonic()
    status = 'error'
    error = None
    code = None
    if cancel is not None and cancel.is_set():
        return {'status': 'cancelled', 'elapsed_seconds': 0, 'error': 'Cancelled before launch',
                'exit_code': None, 'output_tail': '', 'output_truncated': False}
    with log.open('wb') as output:
        try:
            proc = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                    stdout=output, stderr=subprocess.STDOUT,
                                    start_new_session=(os.name == 'posix'), shell=False)
            try:
                while True:
                    if cancel is not None and cancel.is_set():
                        status = 'cancelled'
                        error = 'Cancelled by user'
                        terminate(proc)
                        break
                    remaining = timeout - (time.monotonic() - start)
                    if remaining <= 0:
                        raise subprocess.TimeoutExpired(command, timeout)
                    try:
                        code = proc.wait(timeout=min(remaining, 0.1) if cancel is not None else remaining)
                        status = 'pass' if code == 0 else 'fail'
                        break
                    except subprocess.TimeoutExpired:
                        if cancel is None:
                            raise
            except subprocess.TimeoutExpired:
                status = 'timeout'
                error = f'Build exceeded {timeout:g}s timeout'
                terminate(proc)
            except KeyboardInterrupt:
                terminate(proc)
                raise
        except OSError as exc:
            error = str(exc)
    output, truncated = tail(log)
    return {'status': status, 'exit_code': code, 'elapsed_seconds': round(time.monotonic() - start, 3),
            'error': error, 'output_tail': output, 'output_truncated': truncated}


def run_suite(source: Path, command: list[str], scenarios: list[str], excludes: set[str],
              timeout: float, max_bytes: int, path: Optional[str], preserve: list[str], offline: bool,
              cancel: Optional[threading.Event] = None,
              progress: Optional[Callable[[dict], None]] = None) -> dict:
    if not source.is_dir():
        raise RuntimeError('Project path must be a directory.')
    if is_link(source):
        raise RuntimeError('Source must not be a symlink or reparse point.')
    source = source.resolve()
    prefix = offline_prefix() if offline else []
    results = []
    with tempfile.TemporaryDirectory(prefix='buildanywhere-') as name:
        root = Path(name).resolve()
        if root == source or source in root.parents:
            raise RuntimeError('Temporary directory must be outside the source tree.')
        for scenario in SCENARIOS:
            if scenario not in scenarios:
                continue
            start = time.monotonic()
            result = {'scenario': scenario, 'relative_path': SCENARIOS[scenario]}
            try:
                if cancel is not None and cancel.is_set():
                    raise CancelledError('Cancelled before scenario')
                if progress:
                    progress({'scenario': scenario, 'status': 'running'})
                # Remove each copy before the next scenario to limit disk use.
                with tempfile.TemporaryDirectory(prefix=scenario + '-', dir=root) as work:
                    base = Path(work)
                    project = base / SCENARIOS[scenario]
                    copied = copy_project(source, project, excludes, max_bytes, cancel)
                    env = clean_env(base / 'isolated-home', path, preserve)
                    result['copied_bytes'] = copied
                    result.update(run_command([*prefix, *command], project, env, timeout, base / 'build.log', cancel))
            except CancelledError as exc:
                result.update({'status': 'cancelled', 'error': str(exc), 'exit_code': None,
                               'elapsed_seconds': round(time.monotonic() - start, 3),
                               'output_tail': '', 'output_truncated': False})
            except (OSError, CopyError) as exc:
                result.update({'status': 'copy_error', 'error': str(exc), 'exit_code': None,
                               'elapsed_seconds': round(time.monotonic() - start, 3),
                               'output_tail': '', 'output_truncated': False})
            results.append(result)
            if progress:
                progress(result)
    return {'version': VERSION, 'offline_enforced': offline, 'results': results,
            'all_passed': all(result['status'] == 'pass' for result in results)}


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__, epilog='Example: buildanywhere.py --trust-project --project . -- python -m pytest')
    p.add_argument('--version', action='version', version=VERSION)
    p.add_argument('--project', type=Path, default=Path('.'))
    p.add_argument('--trust-project', action='store_true', help='Confirm the source and build command are trusted (not a security sandbox).')
    p.add_argument('--scenario', choices=SCENARIOS, action='append', help='Repeat to select specific scenarios; default: all.')
    p.add_argument('--exclude', action='append', default=[], metavar='NAME', help='Skip this exact file/directory name anywhere in the copy.')
    p.add_argument('--include-generated', action='store_true', help='Disable default exclusions.')
    p.add_argument('--timeout', type=float, default=120, help='Timeout per command in seconds.')
    p.add_argument('--max-copy-mib', type=int, default=2048, help='Maximum project size per scenario in MiB.')
    p.add_argument('--path', help='Override inherited PATH for a more controlled toolchain.')
    p.add_argument('--preserve', action='append', default=[], metavar='ENV_NAME', help='Explicitly preserve additional environment variables.')
    p.add_argument('--offline', action='store_true', help='Enforce a Linux network namespace or refuse to execute.')
    p.add_argument('--json', type=Path, help='Write report locally; output may contain private build logs.')
    return p


def main(argv: Optional[list[str]] = None) -> int:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(errors='replace')
    argv = list(sys.argv[1:] if argv is None else argv)
    p = parser()
    command: list[str] = []
    if '--' in argv:
        split = argv.index('--')
        command = argv[split+1:]
        argv = argv[:split]
    args = p.parse_args(argv)
    if not args.trust_project or not command:
        p.error('supply --trust-project and a build command after --; never run untrusted source')
    if not (0 < args.timeout <= 86400) or args.max_copy_mib <= 0:
        p.error('timeout must be between 0 and 86400 and max-copy-mib must be positive')
    excludes = set() if args.include_generated else set(DEFAULT_EXCLUDES)
    excludes.update(args.exclude)
    try:
        report = run_suite(args.project, command, args.scenario or list(SCENARIOS), excludes,
                           args.timeout, args.max_copy_mib * 1024 * 1024, args.path, args.preserve, args.offline)
        for r in report['results']:
            print(f"[{r['status'].upper()}] {r['scenario']} ({r['elapsed_seconds']:.3f}s): {r.get('error') or 'exit ' + str(r['exit_code'])}")
            if r['status'] != 'pass' and r['output_tail']:
                print(r['output_tail'])
        if args.json:
            # Refuse to overwrite existing files; report contents are local only.
            with args.json.open('x', encoding='utf-8') as out:
                json.dump(report, out, ensure_ascii=False, indent=2)
                out.write('\n')
        return 0 if report['all_passed'] else 1
    except (OSError, RuntimeError) as exc:
        print(f'BuildAnywhere: {exc}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
