"""Offline microbenchmark against the exact S1 Git module, using external stubs.

No algorithm is reimplemented. Git source is executed in memory for the timing
reference only; normal S1/S2 tests import the working repository source files.
Enabled samples leave raw logs under ignored runs/cbv_audit for inspection.
"""
import argparse
import json
from pathlib import Path
import statistics
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tests' / 'cbv_audit'))
from stubs import Fixture, baseline_modules


def benchmark(iterations=1000, repeats=5, reference='53c20f82b7da2e09ff5ee16e4509a4652ebd9d51'):
    if iterations < 1 or repeats < 1:
        raise ValueError('positive iterations/repeats required')
    source = subprocess.check_output(
        ['git', 'show', reference + ':frea/gym_carla/envs/utils.py'],
        cwd=ROOT, encoding='utf-8')
    results = dict(reference=reference, iterations=iterations, repeats=repeats)
    with baseline_modules() as modules:
        original = dict(modules.utils.__dict__)
        exec(compile(source, 'git:' + reference + ':utils.py', 'exec'), original)
        fixture = Fixture(modules)
        fixture.actor(2, 5)
        fixture.actor(3, 10)
        for mode in ('s1_reference', 'disabled', 'enabled'):
            samples = []
            for _ in range(repeats):
                audit = modules.audit.configure(mode == 'enabled', metadata={'purpose': 'offline-performance'})
                function = original['get_CBV_candidates'] if mode == 's1_reference' else modules.utils.get_CBV_candidates
                started = time.perf_counter()
                for _ in range(iterations):
                    function(fixture.ego, fixture.goal, 25, 4)
                samples.append((time.perf_counter() - started) / iterations * 1e6)
                if audit:
                    started = time.perf_counter()
                    audit.close()
                    results['flush_ms_last_run'] = (time.perf_counter() - started) * 1000
                    rows = modules.audit.validate_log(audit.path)
                    results['events_per_run'] = len(rows)
                    results['last_log'] = str(audit.path.relative_to(ROOT))
            results[mode + '_us_median'] = statistics.median(samples)
            results[mode + '_us_range'] = [min(samples), max(samples)]
        modules.audit.configure(False)
        started = time.perf_counter()
        for _ in range(1000000):
            modules.audit.get_audit()
        results['disabled_getter_ns'] = (time.perf_counter() - started) * 1000
    results['disabled_over_reference'] = results['disabled_us_median'] / results['s1_reference_us_median']
    results['enabled_over_disabled'] = results['enabled_us_median'] / results['disabled_us_median']
    return results


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--iterations', type=int, default=1000)
    parser.add_argument('--repeats', type=int, default=5)
    args = parser.parse_args()
    print(json.dumps(benchmark(args.iterations, args.repeats), indent=2))
