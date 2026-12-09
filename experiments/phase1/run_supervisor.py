"""One owned evaluation process, exclusive evidence directory, fail-closed acceptance."""
import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from experiments.phase1.run_contract import (ROOT, PREFIX, VERSION, check_identity, code_identity,
    digest, inside_runs, json_read, publish, rss_bytes, validate_execution, write_new)


def stop_owned(process):
    """Popen handle identifies our child; POSIX new-session PGID identifies its group.

    Windows offline tests terminate only the owned direct child. Descendant cleanup
    there is NOT claimed; real CARLA runs target Linux with start_new_session=True.
    """
    if process.poll() is not None:
        return
    if os.name == 'posix':
        if os.getpgid(process.pid) != process.pid:
            raise RuntimeError('cannot confirm owned process group; no automatic cleanup')
        os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
    else:
        process.terminate()
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        process.kill()  # Windows Popen uses the original owned process HANDLE.
        process.wait(timeout=3)


def run(plan, output_root=None, command_factory=None, profile='carla-smoke'):
    """command_factory is only for offline fake-child tests; CLI cannot select it."""
    if profile == 'offline-test' and command_factory is None:
        raise ValueError('offline profile requires fake child')
    if command_factory is not None and profile != 'offline-test':
        raise ValueError('custom child is test-only')
    if plan['expected_episodes'] != 1 or plan['max_steps'] < 1:
        raise ValueError('exactly one bounded episode required')
    for key in ('initialization_timeout', 'episode_timeout', 'cleanup_timeout', 'total_timeout'):
        if not 0 < float(plan[key]) < float('inf'):
            raise ValueError('invalid timeout: ' + key)
    identity = code_identity()
    if profile == 'carla-smoke' and identity['worktree_status']:
        raise ValueError('commit approved local changes and synchronize exact SHA before CARLA')
    root = inside_runs(output_root or ROOT / 'runs' / 'phase1')
    root.mkdir(parents=True, exist_ok=True)
    run_id = uuid.uuid4().hex
    directory = inside_runs(root / run_id)
    directory.mkdir()  # exclusive: never reuse, even when UUID is supplied by a test
    inputs = {}
    for name in plan['input_files']:
        path = Path(name).resolve()
        path.relative_to(ROOT)
        inputs[str(path)] = digest(path)
    manifest = dict(schema_version=VERSION, run_id=run_id, profile=profile, state='running',
                    started_at_unix=time.time(), code=identity, inputs=inputs, plan=plan,
                    model_identifiers={p: h for p, h in inputs.items() if p.endswith(('.torch', '.ckpt'))})
    command = (command_factory(directory, manifest) if command_factory else
               [sys.executable, '-B', str(ROOT / 'experiments/phase1/evaluate_once.py'),
                '--manifest', str(directory / 'manifest.json')])
    manifest['command'] = command
    check_identity(manifest)
    write_new(directory / 'manifest.json', manifest)  # failure must precede Popen
    env = os.environ.copy()
    # Process-local redirection, including model/plot/driver caches and temporary files.
    for key, name in [('HOME', 'home'), ('USERPROFILE', 'home'), ('XDG_CACHE_HOME', 'cache'),
                      ('XDG_CONFIG_HOME', 'config'), ('XDG_DATA_HOME', 'data'),
                      ('XDG_STATE_HOME', 'state'), ('TMPDIR', 'tmp'), ('TEMP', 'tmp'), ('TMP', 'tmp'),
                      ('MPLCONFIGDIR', 'mpl'), ('TORCH_HOME', 'torch'),
                      ('CUDA_CACHE_PATH', 'cuda'), ('NUMBA_CACHE_DIR', 'numba')]:
        target = inside_runs(directory / 'runtime' / name)
        target.mkdir(parents=True, exist_ok=True)
        env[key] = str(target)
    env.update(PYTHONDONTWRITEBYTECODE='1', PYTHONUNBUFFERED='1', PYTHONHASHSEED=str(plan['seed']))
    errors, terminals, readers = [], [], []
    lock = threading.Lock()
    phase = ['initialization', time.monotonic()]
    stream_ended = [False, False]
    phase_samples = []
    started = time.monotonic()
    process = None
    files = {}

    def error(message):
        with lock:
            if len(errors) < 32:
                errors.append(message)

    def sample(label):
        return dict(elapsed_seconds=time.monotonic() - started, phase=label,
                    parent_rss_bytes=rss_bytes(os.getpid()),
                    child_rss_bytes=rss_bytes(process.pid) if process else None)

    def drain(pipe, name, index):
        # Binary chunks bound memory even for a child emitting a huge unterminated line.
        pending = b''
        saving = files.get(name)
        try:
            while True:
                chunk = pipe.read(4096)
                if not chunk:
                    break
                if saving is not None:
                    try:
                        saving.write(chunk)
                        saving.flush()
                    except Exception as exc:
                        error(name + ' write failed: ' + str(exc))
                        saving = None  # keep draining, never block the child's pipes
                pending += chunk
                while b'\n' in pending:
                    line, pending = pending.split(b'\n', 1)
                    observe(line)
                if len(pending) > 65536:
                    error('oversized protocol/log line')
                    pending = b''
            if pending:
                observe(pending)
        except Exception as exc:
            error(name + ' drain failed: ' + str(exc))
        finally:
            pipe.close()
            with lock:
                stream_ended[index] = True

    def observe(line):
        text = line.decode('utf-8', errors='replace')
        if 'CBV_AUDIT_FAILED:' in text or 'CBV_AUDIT_INVALIDATION_NOT_PERSISTED:' in text:
            error('child reported audit failure')
        if not text.startswith(PREFIX):
            return
        try:
            item = json.loads(text[len(PREFIX):])
            if item['run_id'] != run_id:
                raise ValueError('protocol run_id mismatch')
            with lock:
                if item['kind'] == 'terminal':
                    if terminals:
                        raise ValueError('duplicate terminal')
                    terminals.append(item)
                elif item['kind'] == 'phase':
                    label = item['phase']
                    if label in ('initialization', 'episode', 'cleanup'):
                        phase[:] = [label, time.monotonic()]
                    if len(phase_samples) >= 64:
                        raise ValueError('too many phase samples')
                    entry = sample(label)
                    entry['child_rss_at_emit_bytes'] = item.get('child_rss_at_emit_bytes')
                    phase_samples.append(entry)
                else:
                    raise ValueError('unknown protocol message')
        except Exception as exc:
            error('invalid protocol: ' + str(exc))

    try:
        # Failure to open capture files does not stop draining if the child is started.
        for name in ('stdout.log', 'stderr.log', 'rss.jsonl'):
            try:
                files[name] = (directory / name).open('xb')
            except Exception as exc:
                error(name + ' open failed: ' + str(exc))
        process = subprocess.Popen(command, cwd=str(ROOT), env=env, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   start_new_session=(os.name == 'posix'), bufsize=0)
        for index, (pipe, name) in enumerate(((process.stdout, 'stdout.log'), (process.stderr, 'stderr.log'))):
            reader = threading.Thread(target=drain, args=(pipe, name, index), daemon=True)
            reader.start()
            readers.append(reader)
        next_sample = started
        timed_out = False
        exit_seen = None
        while True:
            now = time.monotonic()
            with lock:
                current_phase, phase_started = phase
                samples, phase_samples[:] = phase_samples[:], []
                ended = all(stream_ended)
            if now >= next_sample:
                samples.append(sample('periodic'))
                next_sample = now + 1.0
            output = files.get('rss.jsonl')
            if output:
                try:
                    for entry in samples:
                        output.write((json.dumps(entry) + '\n').encode('utf-8'))
                    output.flush()
                except Exception as exc:
                    error('RSS write failed: ' + str(exc))
                    files['rss.jsonl'] = None
                    output.close()
            code = process.poll()
            if code is not None:
                exit_seen = exit_seen or now
                if ended:
                    break
                if now - exit_seen > 3:
                    error('pipes not closed after child exit; descendants/ownership unresolved')
                    # Do not guess ownership of a group after its leader has exited.
                    break
            timeout = (now - started > plan['total_timeout'] or
                       now - phase_started > plan[current_phase + '_timeout'])
            if code is None and timeout and not timed_out:
                error('timeout in ' + current_phase)
                timed_out = True
                stop_owned(process)
            time.sleep(0.02)
        process.wait()  # final exit is required, never accept a live child
        for reader in readers:
            reader.join(timeout=1)
        if any(reader.is_alive() for reader in readers):
            error('capture threads did not finish')
        # Drain phase samples queued just before EOF.
        if files.get('rss.jsonl'):
            for entry in phase_samples:
                files['rss.jsonl'].write((json.dumps(entry) + '\n').encode('utf-8'))
    except BaseException:
        if process is not None and process.poll() is None:
            stop_owned(process)
        raise
    finally:
        for stream in files.values():
            if stream is not None:
                try:
                    stream.flush()
                    os.fsync(stream.fileno())
                    stream.close()
                except Exception as exc:
                    error('capture close failed: ' + str(exc))
    if (directory / 'run_complete.json').exists() or (directory / 'execution_complete.json').exists():
        error('child created supervisor-owned completion marker')
    result = dict(run_id=run_id, returncode=process.returncode, terminal=terminals[0] if len(terminals) == 1 else None,
                  errors=errors[:], elapsed_seconds=time.monotonic() - started)
    write_new(directory / 'supervisor_result.json', result)
    try:
        validate_execution(directory, require_marker=False, audited=plan['audit_enabled'])
        artifacts = {}
        for path in directory.rglob('*'):
            if path.is_file() and 'runtime' not in path.relative_to(directory).parts:
                path.resolve().relative_to(directory)
                artifacts[path.relative_to(directory).as_posix()] = digest(path)
        marker = dict(schema_version=VERSION, run_id=run_id, profile=profile,
                      audit_validated=plan['audit_enabled'], execution_completed=True,
                      manifest_sha256=digest(directory / 'manifest.json'), artifacts=artifacts)
        name = 'run_complete.json' if plan['audit_enabled'] else 'execution_complete.json'
        publish(directory / name, marker)
        return directory, True
    except Exception as exc:
        # No completion marker on failed verification or publication.
        try:
            write_new(directory / 'rejection.json', dict(run_id=run_id, reason=str(exc)))
        except Exception as persistence_error:
            print('REJECTION_NOT_PERSISTED: ' + str(persistence_error), file=sys.stderr)
        print('RUN_REJECTED {}: {}'.format(run_id, exc), file=sys.stderr)
        return directory, False


def prepare_plan(path, audit_enabled=False):
    """Pinned first-smoke profile; inspect existing checkpoints, never load them.

    Resolve the same highest numeric episode as the baseline model loaders. Any
    discrepancy at actual torch.load is rejected by evaluate_once's input check.
    """
    def checkpoint(folder, template):
        episodes = [int(p.name.split('.')[-2]) for p in folder.rglob('*torch') if p.is_file()]
        if not episodes:
            raise ValueError('no checkpoint in ' + str(folder))
        model = folder / template.format(max(episodes))
        model.resolve().relative_to(ROOT)
        if not model.is_file():
            raise ValueError('baseline latest checkpoint missing: ' + str(model))
        return model
    cbv = checkpoint(ROOT / 'frea/scenario/scenario_data/model_ckpt/fppo_adv/expert_rule-based_seed0/Scenario9_Town02',
                     'model.fppo_adv.cbv.{:04}.torch')
    hjr = checkpoint(ROOT / 'frea/feasibility/model_ckpt/min_dis_threshold_0.1_seed0/Scenario9_Town02',
                     'model.HJR.{:04}.torch')
    inputs = [ROOT / p for p in (
        'frea/agent/config/expert.yaml', 'frea/scenario/config/fppo_adv_eval.yaml',
        'frea/feasibility/config/HJR.yaml',
        'frea/scenario/config/scenario_type/Scenario9_Town05_Town02_10x.json',
        'frea/scenario/scenario_data/route/scenario_09_routes/scenario_09_route_12.xml',
        'frea/scenario/scenario_data/route/scenarios/scenario_09.json')]
    inputs += [cbv, hjr]
    for source in inputs:
        source.resolve().relative_to(ROOT)
        if not source.is_file():
            raise ValueError('missing smoke input: ' + str(source))
    plan = dict(expected_episodes=1, max_steps=130, town='Town02', scenario_id=9, route_id=12,
                data_id=80, seed=0, audit_enabled=audit_enabled, initialization_timeout=180,
                episode_timeout=180, cleanup_timeout=60, total_timeout=480,
                agent_cfg='expert.yaml', scenario_cfg='fppo_adv_eval.yaml', feasibility_cfg='HJR.yaml',
                device='cuda:0', threads=4, port=2000, tm_port=8000,
                input_files=[str(p.resolve()) for p in inputs])
    path = inside_runs(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_new(path, plan)
    return plan


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument('--plan', type=Path)
    choice.add_argument('--prepare-plan', type=Path, help='only prepare pinned smoke plan; does not connect to CARLA')
    parser.add_argument('--audit-enabled', action='store_true', default=False,
                        help='used only with --prepare-plan')
    args = parser.parse_args()
    if args.prepare_plan:
        prepare_plan(args.prepare_plan, args.audit_enabled)
        return 0
    if args.audit_enabled:
        parser.error('--audit-enabled is a prepare-plan option; execution uses the recorded plan')
    plan_path = args.plan.resolve()
    plan_path.relative_to(ROOT)
    plan = json_read(plan_path)
    plan['input_files'] = list(dict.fromkeys(plan['input_files'] + [str(plan_path)]))
    directory, accepted = run(plan)
    print(json.dumps(dict(directory=str(directory), accepted=accepted)))
    return 0 if accepted else 1


if __name__ == '__main__':
    sys.exit(main())
