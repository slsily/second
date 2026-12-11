"""Real FREA selection/registration, paired observer modes, protocol adapters."""
from collections import defaultdict
from contextlib import ExitStack
import importlib.util
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace, ModuleType
import unittest
from unittest.mock import patch

from stubs import ROOT, Fixture, baseline_modules
from experiments.m1 import run as experiment


class M1SelectionTests(unittest.TestCase):
    def setUp(self):
        (ROOT / 'runs').mkdir(exist_ok=True)
        self.tmp = self.enterContext(TemporaryDirectory(dir=ROOT / 'runs', prefix='m1-test-'))

    def run_case(self, mode='baseline', distances=(5, 10), controlled=True, enabled=False,
                 summary=False, full=False, step=0):
        with baseline_modules() as m:
            audit = m.audit.configure(enabled, output_root=self.tmp, summary_only=summary)
            f = Fixture(m)
            actors = [f.actor(i + 2, distance) for i, distance in enumerate(distances)]
            f.p.set_scenario_actors(f.ego, actors)
            env = f.environment()
            if mode is not None:
                env.cbv_selection_mode = mode
            if controlled:
                env.CBVs[actors[0].id] = actors[0]
                f.p.add_CBV(f.ego, actors[0])
            if full:
                env.CBVs[actors[1].id] = actors[1]
                f.p.add_CBV(f.ego, actors[1])
            env.time_step = step
            f.events.clear()
            with patch.object(m.env, 'find_closest_vehicle', wraps=m.utils.find_closest_vehicle) as selected, \
                    patch.object(f.p, 'get_location', wraps=f.p.get_location) as locations:
                env.CBVs_selection()
                selections = [call.args[2] for call in selected.call_args_list]
            calls = selected.call_count
            outcome = dict(ids=list(env.CBVs), events=f.events[:], nearby=list(env.CBVs_nearby_vehicles),
                           calls=calls, scans=[[v.id for v in group] for group in selections],
                           location_reads=locations.call_count)
            decisions = [] if not audit or summary else [json.loads(line) for line in audit.buffer
                         if json.loads(line)['event_type'] == 'selection_decision']
            if audit:
                audit.close(execution_completed=True)
                if summary:
                    outcome['aggregate'] = json.loads(audit.path.with_name('aggregate.json').read_text())
                    self.assertFalse(audit.path.exists())
                    self.assertEqual(audit.buffer, [])
            return outcome, decisions

    def test_default_is_explicit_baseline(self):
        self.assertEqual(self.run_case(None)[0], self.run_case('baseline')[0])
        self.assertEqual(self.run_case(None)[0]['ids'], [2])

    def test_original_uncontrolled_same_behavior(self):
        self.assertEqual(self.run_case('baseline', controlled=False)[0],
                         self.run_case('nearest_uncontrolled', controlled=False)[0])

    def test_nearest_uncontrolled_with_another_controlled_car_same_behavior(self):
        self.assertEqual(self.run_case('baseline', distances=(10, 5))[0],
                         self.run_case('nearest_uncontrolled', distances=(10, 5))[0])

    def test_controlled_nearest_replaced_and_one_new_activation(self):
        old, _ = self.run_case()
        new, decisions = self.run_case('nearest_uncontrolled', enabled=True)
        self.assertEqual(old['ids'], [2])
        self.assertEqual(new['ids'], [2, 3])
        self.assertEqual(new['scans'], [[2, 3], [3]])
        self.assertEqual(sum(e[0] == 'sensor_spawn' for e in new['events']), 1)
        self.assertEqual(decisions[0]['original_nearest_id'], 2)
        self.assertTrue(decisions[0]['original_nearest_is_controlled'])
        self.assertEqual(decisions[0]['uncontrolled_alternative_count'], 1)
        self.assertTrue(decisions[0]['m1_replaced'])
        self.assertEqual(decisions[0]['selected_vehicle_id'], 3)

    def test_no_alternative_preserves_maintenance(self):
        baseline, _ = self.run_case(distances=(5,))
        improved, decisions = self.run_case('nearest_uncontrolled', distances=(5,), enabled=True)
        for key in ('ids', 'events', 'nearby'):
            self.assertEqual(baseline[key], improved[key])
        self.assertTrue(decisions[0]['no_qualified_alternative'])
        self.assertEqual(improved['nearby'], [2])

    def test_multiple_alternatives_select_nearest(self):
        self.assertEqual(self.run_case('nearest_uncontrolled', distances=(5, 15, 10))[0]['ids'], [2, 4])

    def test_tied_alternatives_keep_original_order(self):
        self.assertEqual(self.run_case('nearest_uncontrolled', distances=(5, 10, 10))[0]['ids'], [2, 3])

    def test_exact_25_not_selected_and_maintenance_preserved(self):
        result, decision = self.run_case('nearest_uncontrolled', distances=(5, 25), enabled=True)
        self.assertEqual(result['ids'], [2])
        self.assertEqual(result['nearby'], [2])
        self.assertEqual(decision[0]['uncontrolled_alternative_count'], 0)

    def test_all_candidates_exact_25_select_none(self):
        self.assertEqual(self.run_case('nearest_uncontrolled', distances=(25,), controlled=False)[0]['ids'], [])

    def test_full_slots_no_candidate_selection(self):
        result, _ = self.run_case('nearest_uncontrolled', full=True)
        self.assertEqual(result['ids'], [2, 3])
        self.assertEqual(result['calls'], 0)
        self.assertEqual(result['events'], [])

    def test_odd_step_unchanged(self):
        self.assertEqual(self.run_case('nearest_uncontrolled', step=1)[0]['calls'], 0)

    def test_audit_switch_preserves_both_modes_and_cache_reads(self):
        for mode in ('baseline', 'nearest_uncontrolled'):
            for distances in ((5, 10), (5,), (5, 25), (5, 10, 10)):
                with self.subTest(mode=mode, distances=distances):
                    self.assertEqual(self.run_case(mode, distances=distances)[0],
                                     self.run_case(mode, distances=distances, enabled=True)[0])

    def test_training_aggregate_does_not_create_jsonl(self):
        full, _ = self.run_case('nearest_uncontrolled', enabled=True)
        aggregate, _ = self.run_case('nearest_uncontrolled', enabled=True, summary=True)
        stats = aggregate.pop('aggregate')
        self.assertEqual(full, aggregate)
        self.assertEqual(stats['counts']['nearest_uncontrolled:m1_replaced'], 1)
        self.assertEqual(stats['counts']['event:actual_activation'], 1)

    def test_invalid_modes_rejected(self):
        with self.assertRaises(ValueError):
            self.run_case('unknown')

    def test_foreign_slot_control_is_deliberately_not_fixed(self):
        with baseline_modules() as m:
            f = Fixture(m)
            nearest, foreign = f.actor(2, 5), f.actor(3, 10)
            other_ego = f.actor(10, 20)
            f.p.set_ego_vehicle_route(other_ego, [])
            f.p.set_scenario_actors(f.ego, [nearest])
            f.p.set_scenario_actors(other_ego, [foreign])
            f.p.add_CBV(other_ego, foreign)
            f.p.add_CBV(f.ego, nearest)
            env = f.environment()
            env.CBVs = {nearest.id: nearest}
            env.cbv_selection_mode = 'nearest_uncontrolled'
            env.CBVs_selection()
            self.assertIn(foreign.id, env.CBVs)
            self.assertIn(foreign.id, f.p.get_CBVs_by_ego(other_ego))

    def test_summary_is_bounded_and_distance_cache_released(self):
        with baseline_modules() as m:
            audit = m.audit.configure(True, output_root=self.tmp, summary_only=True, max_buffer=1)
            f = Fixture(m)
            f.actor(2, 5)
            env = f.environment()
            env.cbv_selection_mode = 'nearest_uncontrolled'
            env.CBVs_selection()
            for _ in range(1000):
                audit.emit('selection_scan', f.ego.id, candidate_id=2)
            self.assertTrue(audit.healthy)
            self.assertEqual(audit.buffer, [])
            self.assertLess(len(audit.counts), 30)
            audit.episode_end('test')
            self.assertEqual(audit.candidate_distances, {})
            audit.close()

    def test_attention_m1_is_rejected_without_control_changes(self):
        with baseline_modules() as m:
            f = Fixture(m)
            env = f.environment()
            env.cbv_selection_mode = 'nearest_uncontrolled'
            env.CBVs_select_method = 'attention-based'
            with self.assertRaises(ValueError):env.CBVs_selection()
            self.assertEqual(env.CBVs, {})


class M1ConfigAndCountersTests(unittest.TestCase):
    def test_historical_checkpoint_is_rejected(self):
        with TemporaryDirectory(dir=ROOT / 'runs', prefix='m1-fresh-') as tmp:
            folder = Path(tmp)
            experiment.ensure_no_resume(folder)
            (folder / 'model.old.0200.torch').write_bytes(b'existing model fixture')
            with self.assertRaises(ValueError):experiment.ensure_no_resume(folder)

    def test_four_plans_only_group_seed_mode_output_differ(self):
        plans = [experiment.load_plan(ROOT / 'experiments/m1/configs' / (name + '.json'))
                 for name in ('M0_seed0', 'M0_seed1', 'M1_seed0', 'M1_seed1')]
        common = [{k: v for k, v in p.items() if k not in ('group', 'seed', 'selection_mode', 'output', 'pair_reference')}
                  for p in plans]
        self.assertTrue(all(c == common[0] for c in common))
        self.assertEqual(len({p['output'] for p in plans}), 4)

    def test_paired_network_identity_mismatch_rejected(self):
        baseline = dict(seed=0, code_sha='sha', networks={'policy': 'p', 'value': 'v'},
                        hjr_sha256='hjr', base_config_sha256={'config': 'c'}, selection_mode='baseline')
        improved = dict(baseline, selection_mode='nearest_uncontrolled')
        experiment.assert_pair(improved, baseline)
        for key in ('seed', 'code_sha', 'networks', 'hjr_sha256', 'base_config_sha256'):
            with self.subTest(key=key), self.assertRaises(ValueError):
                experiment.assert_pair(dict(improved, **{key: None}), baseline)

    def test_counters_observe_completed_operations(self):
        with TemporaryDirectory(dir=ROOT / 'runs', prefix='m1-count-') as tmp, ExitStack() as stack:
            counter = experiment.TrainingCounters(Path(tmp) / 'progress.json')
            class Buffer:
                scenario_pos = 0
                def process_CBV_data(self, *args):
                    return ([], [], [], [], [], [1, 2, 3])
                def store(self):
                    self.process_CBV_data()
                    self.scenario_pos += 2
                    return 'stored'
                def get(self):
                    return {'obs': [1, 2]}
            buffer = Buffer()
            counter.attach_buffer(stack, buffer)
            self.assertEqual(buffer.store(), 'stored')
            self.assertEqual(buffer.get(), {'obs': [1, 2]})
            self.assertEqual(counter.values['completed_trajectory_samples'], 3)
            self.assertEqual(counter.values['admitted_buffer_samples'], 2)
            self.assertEqual(counter.values['training_batches'], 1)

    def test_progress_write_failure_is_detectable_and_nonintrusive(self):
        counter = experiment.TrainingCounters(ROOT / 'runs' / 'unused-progress.json')
        with patch.object(Path, 'write_text', side_effect=OSError('disk full')):
            counter.flush()
        self.assertIn('disk full', counter.error)

    def test_real_runner_passes_mode_to_environment_in_train_and_eval(self):
        """Import real CarlaRunner with external dependencies stubbed; stop after env_params."""
        class Configured(Exception):
            pass
        def fake_module(name, **attrs):
            module = ModuleType(name)
            module.__dict__.update(attrs)
            return module
        with baseline_modules() as m:
            specs = {
                'frea.feasibility': {'FEASIBILITY_LIST': {}}, 'tqdm': {'tqdm': object},
                'torch.utils.tensorboard': {'SummaryWriter': object},
                'frea.util.run_util': {'load_config': object},
                'frea.gym_carla.env_wrapper': {'VectorWrapper': object},
                'frea.gym_carla.envs.render': {'BirdeyeRender': object},
                'frea.gym_carla.replay_buffer': {'ReplayBuffer': object},
                'frea.gym_carla.rollout_buffer': {'RolloutBuffer': object},
                'frea.agent': {'AGENT_POLICY_LIST': {}}, 'frea.scenario': {'SCENARIO_POLICY_LIST': {}},
                'frea.agent.agent_utils.agent_state_encoder': {'AgentStateEncoder': object},
                'frea.scenario.scenario_data_loader': {'ScenarioDataLoader': object},
                'frea.scenario.tools.scenario_utils': {'scenario_parse': object},
                'frea.util.logger': {'Logger': object, 'setup_logger_kwargs': object},
                'frea.util.metric_util': {'get_route_scores': object}}
            missing = object()
            previous = {name: sys.modules.get(name, missing) for name in specs}
            try:
                sys.modules.update({name: fake_module(name, **attrs) for name, attrs in specs.items()})
                spec = importlib.util.spec_from_file_location('_m1_real_runner', ROOT / 'frea/carla_runner.py')
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                with patch.object(sys.modules['carla'], 'Client', lambda *a: SimpleNamespace(set_timeout=lambda x: None), create=True), \
                        patch.object(m.provider.CarlaDataProvider, 'set_ego_desired_speed', side_effect=Configured):
                    for mode in ('train_scenario', 'eval'):
                        for selection in (None, 'baseline', 'nearest_uncontrolled'):
                            config = defaultdict(lambda: 0, mode=mode, scenario_type='Scenario9_Town02',
                                                 CBV_selection='rule-based', cbv_selection_mode=selection)
                            if selection is None:config.pop('cbv_selection_mode')
                            runner = module.CarlaRunner.__new__(module.CarlaRunner)
                            with self.assertRaises(Configured):
                                runner.__init__(defaultdict(lambda: 0), config, {})
                            self.assertEqual(runner.env_params['cbv_selection_mode'], selection or 'baseline')
                            self.assertEqual(runner.env_params['traffic_intensity'], 0.6 if mode == 'train_scenario' else 0.3)
            finally:
                for name, original in previous.items():
                    if original is missing:sys.modules.pop(name, None)
                    else:sys.modules[name] = original


if __name__ == '__main__':
    unittest.main()
