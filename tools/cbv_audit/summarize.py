"""Validate and summarize an audit JSONL offline; no CARLA/model imports."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from frea.util.cbv_audit import validate_log


def summarize(path):
    rows = validate_log(path)
    funnel = {stage: sum(row.get('candidate_count_at_stage', 0) for row in rows
                        if row['event_type'] == 'candidate_pool' and row['candidate_stage'] == stage)
              for stage in ('raw_candidates', 'control_state_checked')}
    funnel.update({stage: sum(row.get('stage_result') == 'passed' for row in rows
                             if row['event_type'] == 'candidate' and row['candidate_stage'] == stage)
                   for stage in ('distance_filtered', 'road_filtered', 'interaction_filtered', 'stuck_filtered')})
    funnel['uncontrolled_projection'] = sum(row['is_controlled'] is False for row in rows
                                           if row['event_type'] == 'candidate'
                                           and row['candidate_stage'] == 'control_state_checked')
    return dict(run_id=rows[0]['run_id'], complete=True, experiment_accepted=False,
                scope='audit-file-diagnostic', events=len(rows),
                execution_completed=rows[-1].get('execution_completed'), funnel_totals=funnel,
                event_types=dict(Counter(row['event_type'] for row in rows)),
                exclusions=dict(Counter(row['exclusion_reason'] for row in rows
                                        if row['exclusion_reason'])),
                activations=sum(row['activation_succeeded'] is True for row in rows),
                selected_existing=sum(row['event_type'] == 'activation_skipped_existing' for row in rows),
                slots=sorted({str(row['slot_id']) for row in rows if row['slot_id'] is not None}))


def summarize_experiment(directory):
    from experiments.phase1.run_contract import validate_execution
    manifest, _ = validate_execution(directory)
    if manifest['profile'] != 'carla-smoke':
        raise ValueError('offline fake-child evidence is not a CARLA experiment')
    summary = summarize(Path(directory) / 'audit' / manifest['run_id'] / 'events.jsonl')
    summary.update(experiment_accepted=True, scope='supervised-experiment')
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_directory', type=Path)
    parser.add_argument('--audit-file-only', action='store_true',
                        help='diagnostic only; never grants experiment acceptance')
    args = parser.parse_args()
    result = summarize(args.run_directory) if args.audit_file_only else summarize_experiment(args.run_directory)
    print(json.dumps(result, ensure_ascii=False, indent=2))
