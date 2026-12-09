"""Small, standard-library-only execution contract. No simulator imports."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
PREFIX = 'FREA_RUN_MESSAGE '
VERSION = 'phase-a/1'


def digest(path):
    value = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def json_read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def write_new(path, value):
    """Exclusive file creation; a partial write is never a completion marker."""
    with Path(path).open('x', encoding='utf-8', newline='\n') as stream:
        json.dump(value, stream, ensure_ascii=False, sort_keys=True, allow_nan=False)
        stream.write('\n')
        stream.flush()
        os.fsync(stream.fileno())


def publish(path, value):
    """Same-filesystem hard-link publication is atomic and refuses replacement.

    Keep the fsynced pending file as evidence. Unsupported filesystems fail closed.
    The completion link is the LAST write; readers never accept a pending file.
    """
    path = Path(path)
    pending = path.with_name('.' + path.name + '.pending')
    write_new(pending, value)
    if os.name == 'posix':
        fd = os.open(str(path.parent), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    os.link(str(pending), str(path))


def inside_runs(path):
    path = Path(path).resolve()
    path.relative_to(ROOT / 'runs')
    path.relative_to(ROOT)
    return path


def code_identity():
    def git(*args):
        return subprocess.check_output(['git', '--no-optional-locks', *args], cwd=str(ROOT),
                                       encoding='utf-8').strip()
    return dict(commit=git('rev-parse', 'HEAD'),
                worktree_status=git('status', '--porcelain=v1', '-uall'))


def message(kind, **fields):
    print(PREFIX + json.dumps(dict(kind=kind, **fields), allow_nan=False), flush=True)


def rss_bytes(pid):
    """Current RSS, not peak RSS. None explicitly means unavailable."""
    try:
        if sys.platform.startswith('linux'):
            fields = Path('/proc/{}/statm'.format(pid)).read_text().split()
            return int(fields[1]) * os.sysconf('SC_PAGE_SIZE')
        if os.name == 'nt':
            import ctypes
            from ctypes import wintypes
            class Counters(ctypes.Structure):
                _fields_ = [('cb', wintypes.DWORD), ('faults', wintypes.DWORD)] + [
                    (name, ctypes.c_size_t) for name in ('peak', 'working', 'pool_peak', 'pool',
                                                        'nonpaged_peak', 'nonpaged', 'page', 'page_peak')]
            kernel = ctypes.WinDLL('kernel32', use_last_error=True)
            psapi = ctypes.WinDLL('psapi', use_last_error=True)
            kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel.OpenProcess.restype = wintypes.HANDLE
            kernel.CloseHandle.argtypes = [wintypes.HANDLE]
            psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
            handle = kernel.OpenProcess(0x0400 | 0x0010, False, pid)
            if not handle:
                return None
            try:
                counters = Counters()
                counters.cb = ctypes.sizeof(counters)
                if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                    return counters.working
            finally:
                kernel.CloseHandle(handle)
    except (OSError, ValueError, IndexError):
        return None
    return None


def check_identity(manifest):
    if manifest['schema_version'] != VERSION or manifest['state'] != 'running':
        raise ValueError('invalid manifest version/state')
    if len(manifest['code']['commit']) != 40 or not manifest['inputs']:
        raise ValueError('missing code/config identity')
    if manifest['profile'] == 'carla-smoke':
        if manifest['code']['worktree_status'] or code_identity() != manifest['code']:
            raise ValueError('code changed or dirty')
    elif manifest['profile'] != 'offline-test':
        raise ValueError('unknown profile')
    for name, expected in manifest['inputs'].items():
        path = Path(name).resolve()
        path.relative_to(ROOT)
        if digest(path) != expected:
            raise ValueError('input changed: ' + name)


def validate_execution(directory, require_marker=True, audited=True):
    """Experiment acceptance, separate from low-level JSONL validation."""
    from frea.util.cbv_audit import validate_log
    directory = inside_runs(directory)
    manifest = json_read(directory / 'manifest.json')
    if manifest['run_id'] != directory.name:
        raise ValueError('manifest/directory run_id mismatch')
    check_identity(manifest)
    plan = manifest['plan']
    if plan['expected_episodes'] != 1 or plan['max_steps'] < 1:
        raise ValueError('invalid bounded plan')
    result = json_read(directory / 'supervisor_result.json')
    terminal = result['terminal']
    if result['errors'] or result['returncode'] != 0 or result['run_id'] != manifest['run_id']:
        raise ValueError('supervisor/child failed')
    if (not terminal or terminal.get('run_id') != manifest['run_id']
            or terminal.get('execution_completed') is not True
            or terminal.get('errors')
            or terminal.get('episodes') != 1 or not 0 < terminal.get('steps', 0) <= plan['max_steps']
            or terminal.get('input_identity') != manifest['inputs']
            or terminal.get('code') != manifest['code']
            or terminal.get('selection') != {k: plan[k] for k in ('town', 'scenario_id', 'route_id', 'data_id')}
            or terminal.get('audit_enabled') is not plan['audit_enabled']):
        raise ValueError('missing/mismatched terminal execution evidence')
    required_phases = {'reset_after', 'episode_end', 'flush_after', 'global_cleanup_after'}
    samples = [json.loads(line) for line in (directory / 'rss.jsonl').read_text().splitlines()]
    if not required_phases.issubset({s['phase'] for s in samples}):
        raise ValueError('missing lifecycle RSS samples')
    if manifest['profile'] == 'carla-smoke':
        models = terminal.get('loaded_models', {})
        if len(models) < 2 or any(manifest['inputs'].get(p) != h for p, h in models.items()):
            raise ValueError('missing actual checkpoint provenance')
        evaluation_files = terminal.get('evaluation_artifacts', [])
        if len(evaluation_files) != 2 or {Path(p).name for p in evaluation_files} != {'records.pkl', 'results.pkl'}:
            raise ValueError('missing evaluation outputs')
        for name in evaluation_files:
            output = (directory / name).resolve()
            output.relative_to(directory / 'evaluation')
            if not output.is_file():
                raise ValueError('missing evaluation output: ' + name)
    if audited:
        if not plan['audit_enabled']:
            raise ValueError('audit disabled')
        audit = terminal['audit']
        if (audit.get('run_id') != manifest['run_id'] or audit.get('healthy') is not True
                or audit.get('closed') is not True or audit.get('error_count') != 0
                or audit.get('dropped_events') != 0 or audit.get('buffered_events') != 0):
            raise ValueError('final in-memory audit failed')
        event_path = directory / 'audit' / manifest['run_id'] / 'events.jsonl'
        with event_path.open('rb') as stream:
            stream.seek(-1, os.SEEK_END)
            if stream.read(1) != b'\n':
                raise ValueError('JSONL final newline missing')
        rows = validate_log(event_path)
        status = json_read(event_path.with_name('status.json'))
        if (rows[0]['run_id'] != manifest['run_id'] or rows[-1].get('execution_completed') is not True
                or status != audit or status['error_count'] != 0 or status['dropped_events'] != 0):
            raise ValueError('audit identities/footer/status differ')
    if require_marker:
        marker = json_read(directory / ('run_complete.json' if audited else 'execution_complete.json'))
        if (marker['schema_version'] != VERSION or marker['execution_completed'] is not True
                or marker['run_id'] != manifest['run_id'] or marker['manifest_sha256'] != digest(directory / 'manifest.json')
                or marker['audit_validated'] is not audited or marker['profile'] != manifest['profile']):
            raise ValueError('completion marker mismatch')
        for name, expected in marker['artifacts'].items():
            path = (directory / name).resolve()
            path.relative_to(directory)
            if digest(path) != expected:
                raise ValueError('artifact changed: ' + name)
        required = {'manifest.json', 'supervisor_result.json', 'stdout.log', 'stderr.log', 'rss.jsonl'}
        if audited:
            required |= {'audit/{}/{}'.format(manifest['run_id'], n) for n in ('events.jsonl', 'status.json')}
        if manifest['profile'] == 'carla-smoke':
            required |= set(terminal['evaluation_artifacts'])
        if not required.issubset(marker['artifacts']):
            raise ValueError('completion marker missing artifact identities')
    return manifest, result
