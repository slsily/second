"""Offline subprocess fixture: real Logger, synthetic episode protocol, no CARLA."""
import json
from pathlib import Path
import os
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from experiments.phase1.run_contract import json_read, message
from experiments.phase1.evaluate_once import selection
from frea.util.cbv_audit import CBVAudit


def main():
    directory, fault = Path(sys.argv[1]), sys.argv[2]
    manifest = json_read(directory / 'manifest.json')
    run_id, plan = manifest['run_id'], manifest['plan']
    if fault == 'abnormal':
        os._exit(7)
    if fault == 'timeout':
        time.sleep(60)
    if fault == 'flood':
        for _ in range(1500):
            print('x' * 4096)
            print('y' * 4096, file=sys.stderr)
    for phase in ('reset_after', 'episode', 'episode_end', 'cleanup', 'flush_after', 'global_cleanup_after'):
        message('phase', run_id=run_id, phase=phase)
    audit = None
    if plan['audit_enabled']:
        audit = CBVAudit(output_root=directory / 'audit', run_id=run_id)
        audit.emit('fixture_event')
        if fault == 'unhealthy':
            audit.fail(RuntimeError('injected unhealthy'))
        audit.close(execution_completed=True)
        if fault == 'late_emit':
            audit.emit('after_close')
        if fault == 'late_all_writes_fail':
            from unittest.mock import patch
            with patch.object(Path, 'open', side_effect=OSError('all writes denied')):
                audit.emit('after_close')
        if fault == 'invalid':
            audit.path.with_name('INVALID').touch()
        if fault == 'truncated':
            with audit.path.open('ab') as stream:
                stream.write(b'{"broken":')
        if fault == 'sequence_gap':
            lines = [json.loads(line) for line in audit.path.read_text().splitlines()]
            lines[1]['event_seq'] += 10
            audit.path.write_text(''.join(json.dumps(row) + '\n' for row in lines), encoding='utf-8')
    snapshot = audit.status() if audit else None
    if fault == 'memory_invalid_zero':
        snapshot.update(healthy=False, error_count=1)
    if fault != 'missing_terminal':
        message('terminal', run_id='wrong' if fault == 'bad_id' else run_id,
                execution_completed=fault != 'incomplete', episodes=0 if fault == 'zero' else 1,
                steps=1, audit_enabled=plan['audit_enabled'], audit=snapshot, errors=[],
                code=manifest['code'], input_identity=manifest['inputs'], selection=selection(plan))
    return 3 if fault == 'nonzero' else (1 if audit and not audit.healthy else 0)


if __name__ == '__main__':
    sys.exit(main())
