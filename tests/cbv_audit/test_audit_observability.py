"""S2: compare original effects and exceptions with the audit disabled/enabled."""
import ast
import json
from pathlib import Path
import random
import runpy
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from stubs import Fixture, ROOT, baseline_modules


class AuditObservabilityTests(unittest.TestCase):
    def setUp(self):
        (ROOT / 'runs').mkdir(exist_ok=True)
        self.tmp = self.enterContext(TemporaryDirectory(dir=ROOT / 'runs', prefix='s2-test-'))
        self.output = Path(self.tmp)

    def exercise(self, enabled, cleanup='both', write_failure=False, fail_control=False, reset=False):
        with baseline_modules() as m:
            audit = m.audit.configure(enabled, output_root=self.output)
            f = Fixture(m)
            a, b = f.actor(2, 5), f.actor(3, 10)
            env = f.environment()
            env.env_id = 0
            env.config = SimpleNamespace(scenario_id=9, route_id=12, data_id=80)
            env.scenario_manager.ego_vehicle = f.ego
            route = m.route.RouteScenario.__new__(m.route.RouteScenario)
            route.ego_vehicle, route.unactivated_actors = f.ego, []
            route.logger = SimpleNamespace(log=lambda *args, **kw: None)
            route.get_location_nearby_spawn_points = lambda: (2, [a.transform, b.transform])
            env.scenario_manager.route_scenario = route
            adv = m.adv.AdvBehaviorSingle.__new__(m.adv.AdvBehaviorSingle)
            adv.ego_vehicle, adv.signalized_junction = f.ego, False
            adv.acc_max, adv.steering_max = 3.0, 0.3
            env.scenario_manager.scenario_instance = adv
            error = None
            history, method_returns = [], []
            def snapshot(label):
                history.append((label, list(env.CBVs), list(env.CBVs_collision_sensor),
                                {ego: {kind: list(actors) for kind, actors in groups.items()}
                                 for ego, groups in f.p.scenario_actors.items()}))
            try:
                with patch.object(f.p, 'request_new_batch_actors', return_value=[a, b]):
                    if reset:
                        env.max_waypt, env.global_route_waypoints = 1, []
                        env.reset_step, env.birdeye_render, env.warm_up_steps = 0, None, 0
                        planner = SimpleNamespace(run_step=lambda: ([], f.goal, False))
                        with patch.object(env, '_create_sensors'), patch.object(env, '_create_scenario'), \
                                patch.object(env, '_attach_sensor'), patch.object(env, '_get_obs', return_value={}), \
                                patch.object(env, '_get_info', return_value={}), \
                                patch.object(m.env, 'RoutePlanner', return_value=planner):
                            reset_return = env.reset(env.config, 0)
                    else:
                        route.initialize_actors()
                        reset_return = None
                candidates = f.candidates()
                selected = m.utils.find_closest_vehicle(f.ego, 25, candidates)
                with patch.object(a, 'set_autopilot', side_effect=ValueError('control sentinel')) \
                        if fail_control else patch.object(a, 'set_autopilot', wraps=a.set_autopilot):
                    method_returns.append(env.CBVs_selection())
                snapshot('first_selection')
                if audit and write_failure:
                    with patch.object(audit, '_write', side_effect=OSError('disk sentinel')):
                        audit.flush()
                method_returns.append(env.CBVs_selection())  # Existing nearest must still block B.
                snapshot('second_selection')
                method_returns.append(env.scenario_manager.get_update(
                    SimpleNamespace(frame=1, elapsed_seconds=0.1, delta_seconds=0.1),
                    {key: [0.5, 0.0] for key in env.CBVs}))
                snapshot('control_and_background_activation')
                env.CBVs_collision[a.id] = ({'other_actor_id': f.ego.id}
                                            if cleanup in ('both', 'terminated') else None)
                env.scenario_manager.running = cleanup not in ('both', 'truncated')
                flags = dict(CBVs_terminated=env._get_CBVs_terminated(),
                             CBVs_truncated=env._get_CBVs_truncated())
                method_returns.append(env._remove_and_clean_CBV(flags))
                snapshot('cleanup')
            except Exception as exc:
                error = (type(exc).__name__, str(exc))
                reset_return, candidates, selected, flags = None, [], None, None
            def normalize(event):
                return tuple(vars(item) if isinstance(item, SimpleNamespace) else item for item in event)
            outcome = dict(reset_return=reset_return, candidates=[x.id for x in candidates],
                           history=history, method_returns=method_returns,
                           selected=selected.id if selected else None, error=error, flags=flags,
                           effects=[normalize(e) for e in f.events], self_cbvs=list(env.CBVs),
                           pool=list(f.p.get_actors()), sensor_ids=list(env.CBVs_collision_sensor),
                           registry={ego: {kind: list(actors) for kind, actors in groups.items()}
                                     for ego, groups in f.p.scenario_actors.items()})
            records, status = [], None
            if audit:
                audit.close()
                status = audit.status()
                if audit.healthy:
                    records = m.audit.validate_log(audit.path)
            return outcome, records, status

    def test_default_disabled_has_no_files_or_uuid_allocation(self):
        with baseline_modules() as m, patch.object(m.audit.uuid, 'uuid4', side_effect=AssertionError('ID allocation')), \
                patch.object(m.audit, 'CBVAudit', side_effect=AssertionError('disabled constructor')):
            self.assertIsNone(m.audit.configure())
            f = Fixture(m)
            f.actor(2, 5)
            f.environment().CBVs_selection()
        self.assertEqual(list(self.output.iterdir()), [])

    def test_both_modes_have_identical_behavior_and_cleanup(self):
        for cleanup in ('both', 'terminated', 'truncated', 'neither'):
            with self.subTest(cleanup=cleanup):
                off, _, _ = self.exercise(False, cleanup=cleanup)
                on, rows, status = self.exercise(True, cleanup=cleanup)
                self.assertEqual(off, on)
                self.assertIsNone(on['error'])
                self.assertTrue(status['healthy'])
                self.assertTrue(rows)

    def test_both_modes_reset_and_autopilot_order_identical(self):
        off, _, _ = self.exercise(False, reset=True)
        on, rows, _ = self.exercise(True, reset=True)
        self.assertEqual(off, on)
        self.assertIsNone(on['error'])
        self.assertEqual([e[2] for e in on['effects'] if e[0] == 'autopilot'], [False, True, True, True])
        events = [r['lifecycle_event'] for r in rows]
        self.assertIn('reset_initialized', events)
        self.assertIn('spawned_unactivated', events)
        self.assertIn('apply_control', events)

    def test_original_exception_is_preserved(self):
        off, _, _ = self.exercise(False, fail_control=True)
        on, rows, status = self.exercise(True, fail_control=True)
        self.assertEqual(off, on)
        self.assertEqual(on['error'], ('ValueError', 'control sentinel'))
        self.assertTrue(status['healthy'])
        self.assertFalse(any(r['activation_succeeded'] for r in rows))
        self.assertTrue(any(r['activation_attempted'] for r in rows))

    def test_disk_failure_does_not_change_control_or_exception(self):
        off, _, _ = self.exercise(False)
        with patch('sys.stderr'):
            on, _, status = self.exercise(True, write_failure=True)
        self.assertEqual(off, on)
        self.assertFalse(status['healthy'])
        self.assertIn('disk sentinel', status['first_error'])
        self.assertGreater(status['dropped_events'], 0)

    def test_schema_order_unique_ids_and_buffer_flush(self):
        required = {'run_id', 'episode_id', 'scenario_id', 'route_id', 'data_id', 'frame_id',
                    'event_seq', 'ego_id', 'slot_id', 'candidate_id', 'candidate_distance',
                    'candidate_stage', 'exclusion_reason', 'is_controlled', 'is_initialized',
                    'selected_vehicle_id', 'activation_attempted', 'activation_succeeded',
                    'autopilot_command', 'lifecycle_event', 'destroy_requested', 'destroy_result'}
        _, rows, status = self.exercise(True, reset=True)
        for row in rows:
            self.assertTrue(required <= row.keys())
        self.assertEqual([r['event_seq'] for r in rows], list(range(len(rows))))
        self.assertEqual(status['persisted_events'], len(rows))
        self.assertEqual(status['buffered_events'], 0)
        _, other, _ = self.exercise(True)
        self.assertNotEqual(rows[0]['run_id'], other[0]['run_id'])

    def test_controlled_nearest_occlusion_can_be_reconstructed(self):
        _, rows, _ = self.exercise(True)
        skipped = next(r for r in rows if r['event_type'] == 'activation_skipped_existing')
        selection = skipped['selection_id']
        group = [r for r in rows if r['selection_id'] == selection]
        pool = next(r for r in group if r['event_type'] == 'candidate_pool'
                    and r['candidate_stage'] == 'control_state_checked')
        self.assertEqual(pool['candidate_order'], [2, 3])
        states = {r['candidate_id']: r['is_controlled'] for r in group
                  if r['event_type'] == 'candidate' and r['candidate_stage'] == 'control_state_checked'}
        self.assertEqual(states, {2: True, 3: False})
        self.assertEqual([r['candidate_id'] for r in group if r['event_type'] == 'selection_scan'], [2, 3])
        self.assertEqual(skipped['selected_vehicle_id'], 2)
        self.assertIs(skipped['retry_after_membership'], False)
        self.assertFalse(any(r['activation_attempted'] for r in group))

    def test_cross_slot_registration_is_observed_not_prevented(self):
        with baseline_modules() as m:
            audit = m.audit.configure(True, output_root=self.output)
            f = Fixture(m)
            ego2, a = f.actor(10, 20), f.actor(11, 5)
            f.p.set_ego_vehicle_route(ego2, [])
            f.p.set_scenario_actors(ego2, [a])
            env = f.environment()
            env.env_id = 1
            audit.bind(env)
            foreign_env = SimpleNamespace(ego_vehicle=ego2, env_id=2)
            audit.bind(foreign_env)
            f.p.add_CBV(ego2, a)
            env.CBVs_selection()
            audit.close()
            rows = m.audit.validate_log(audit.path)
            before = [r for r in rows if r['lifecycle_event'] == 'registration_before' and r['ego_id'] == 1][-1]
            after = [r for r in rows if r['lifecycle_event'] == 'cbv_registered' and r['ego_id'] == 1][-1]
            self.assertTrue(before['controlled_other_slot'])
            self.assertEqual(before['controlled_slot_ids'], [2])
            self.assertEqual(after['controlled_ego_ids'], [1, 10])
            self.assertTrue(after['duplicate_registration'])
            self.assertIn(a.id, f.p.get_CBVs_by_ego(ego2))

    def test_no_additional_cached_or_actor_state_reads(self):
        results = []
        for enabled in (False, True):
            with baseline_modules() as m:
                audit = m.audit.configure(enabled, output_root=self.output)
                f = Fixture(m)
                f.actor(2, 5)
                env = f.environment()
                with patch.object(f.p, 'get_location', wraps=f.p.get_location) as loc, \
                        patch.object(f.p, 'get_transform', wraps=f.p.get_transform) as trans, \
                        patch.object(f.world, 'tick', side_effect=AssertionError('extra tick')):
                    env.CBVs_selection()
                    results.append((loc.call_count, trans.call_count))
                if audit:
                    audit.close()
        self.assertEqual(results[0], results[1])

    def test_threshold_ties_and_rejections_are_equal_in_both_modes(self):
        for case in ('equal', 'at_radius', 'outside', 'opposite', 'no_interaction', 'blocked'):
            results = []
            for enabled in (False, True):
                with baseline_modules() as m:
                    audit = m.audit.configure(enabled, output_root=self.output)
                    f = Fixture(m)
                    if case == 'equal':
                        f.actor(2, 10)
                        f.actor(3, 10)
                    elif case in ('at_radius', 'outside'):
                        f.actor(2, 25 if case == 'at_radius' else 25.001)
                    elif case == 'opposite':
                        f.actor(2, 5, lane=-1)
                    elif case == 'no_interaction':
                        f.actor(2, -10, yaw=180)
                    else:
                        a = f.actor(2, 5)
                        f.actor(3, 10)
                        f.p.add_CBV(f.ego, a)
                        f.p.CBV_reach_goal(f.ego, a)
                    env = f.environment()
                    candidates = f.candidates()
                    selected = m.utils.find_closest_vehicle(f.ego, 25, candidates)
                    env.CBVs_selection()
                    results.append(([a.id for a in candidates], selected.id if selected else None,
                                    list(env.CBVs), f.events))
                    if audit:
                        audit.close()
                        m.audit.validate_log(audit.path)
            with self.subTest(case=case):
                self.assertEqual(results[0], results[1])

    def test_seeded_rng_state_is_unchanged(self):
        random.seed(17)
        np.random.seed(17)
        python_state, numpy_state = random.getstate(), np.random.get_state()
        self.exercise(True)
        self.assertEqual(python_state, random.getstate())
        actual = np.random.get_state()
        self.assertEqual(numpy_state[0], actual[0])
        np.testing.assert_array_equal(numpy_state[1], actual[1])
        self.assertEqual(numpy_state[2:], actual[2:])

    def test_buffering_does_not_write_in_decision_path_and_does_not_lose_events(self):
        with baseline_modules() as m:
            audit = m.audit.configure(True, output_root=self.output)
            for i in range(200):
                audit.emit('probe', probe=i)
            self.assertFalse(audit.path.exists())
            audit.flush()
            self.assertEqual(audit.persisted_events, 201)
            for i in range(200, 400):
                audit.emit('probe', probe=i)
            audit.close()
            rows = m.audit.validate_log(audit.path)
            self.assertEqual([r['probe'] for r in rows if r['event_type'] == 'probe'], list(range(400)))

    def test_overflow_and_serialization_errors_are_detectable(self):
        with baseline_modules() as m, patch('sys.stderr'):
            audit = m.audit.configure(True, output_root=self.output, max_buffer=1)
            audit.emit('overflow')
            self.assertFalse(audit.healthy)
            self.assertEqual(audit.dropped_events, 1)
            audit.close()
            audit = m.audit.configure(True, output_root=self.output)
            audit.emit('bad', invalid=float('nan'))
            self.assertFalse(audit.healthy)
            audit.close()

    def test_corrupt_or_truncated_jsonl_is_rejected(self):
        with baseline_modules() as m:
            audit = m.audit.configure(True, output_root=self.output)
            audit.close()
            lines = audit.path.read_text(encoding='utf-8').splitlines()
            audit.path.write_text('\n'.join(lines[:-1]) + '\n', encoding='utf-8')
            with self.assertRaises(ValueError):
                m.audit.validate_log(audit.path)
            damaged = json.loads(lines[-1])
            damaged['event_seq'] = 999
            audit.path.write_text(lines[0] + '\n' + json.dumps(damaged) + '\n', encoding='utf-8')
            with self.assertRaises(ValueError):
                m.audit.validate_log(audit.path)

    def test_record_order_is_stable_and_episode_ids_are_unique(self):
        _, first, _ = self.exercise(True, reset=True)
        _, second, _ = self.exercise(True, reset=True)
        fields = ('event_type', 'event_seq', 'candidate_id', 'candidate_stage', 'exclusion_reason',
                  'selected_vehicle_id', 'activation_succeeded', 'slot_id', 'lifecycle_event', 'autopilot_command')
        self.assertEqual([[r.get(k) for k in fields] for r in first],
                         [[r.get(k) for k in fields] for r in second])
        with baseline_modules() as m:
            audit = m.audit.configure(True, output_root=self.output)
            f = Fixture(m)
            env = f.environment()
            env.env_id = 0
            audit.bind(env, reset=True)
            one = audit.contexts[f.ego.id]['episode_id']
            audit.bind(env, reset=True)
            self.assertNotEqual(one, audit.contexts[f.ego.id]['episode_id'])
            audit.close()

    def test_funnel_mismatch_is_rejected_even_when_sequence_is_complete(self):
        with baseline_modules() as m:
            audit = m.audit.configure(True, output_root=self.output)
            f = Fixture(m)
            f.actor(2, 5)
            f.candidates()
            audit.close()
            rows = m.audit.validate_log(audit.path)
            next(r for r in rows if r['event_type'] == 'candidate'
                 and r['candidate_stage'] == 'road_filtered')['candidate_id'] = 999
            audit.path.write_text(''.join(json.dumps(r)+'\n' for r in rows), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'funnel input/order mismatch'):
                m.audit.validate_log(audit.path)

    def test_output_outside_ignored_project_runs_is_rejected(self):
        with baseline_modules() as m, patch('sys.stderr'):
            audit = m.audit.configure(True, output_root=ROOT / 'reports' / 'not-allowed')
            self.assertFalse(audit.healthy)
            self.assertIsNone(audit.path)
            audit.close()
            self.assertFalse((ROOT / 'reports' / 'not-allowed').exists())

    def test_status_write_failure_invalidates_otherwise_complete_jsonl(self):
        with baseline_modules() as m, patch('sys.stderr'):
            audit = m.audit.configure(True, output_root=self.output)
            with patch.object(Path, 'write_text', side_effect=OSError('status sentinel')):
                audit.close()
            self.assertFalse(audit.healthy)
            self.assertIn('status sentinel', audit.first_error)
            with self.assertRaisesRegex(ValueError, 'missing final audit status'):
                m.audit.validate_log(audit.path)

    def test_cli_switch_is_explicitly_opt_in_without_loading_runner(self):
        tree = ast.parse((ROOT / 'scripts' / 'run.py').read_text(encoding='utf-8'))
        flags = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Attribute) and node.func.attr == 'add_argument'
                 and node.args and isinstance(node.args[0], ast.Constant)
                 and node.args[0].value == '--cbv_audit_enabled']
        self.assertEqual(len(flags), 1)
        keywords = {kw.arg: ast.literal_eval(kw.value) for kw in flags[0].keywords}
        self.assertEqual(keywords['action'], 'store_true')
        self.assertIs(keywords['default'], False)

    def test_malformed_cleanup_keeps_original_exception(self):
        results = []
        for enabled in (False, True):
            with baseline_modules() as m, patch('sys.stderr'):
                audit = m.audit.configure(enabled, output_root=self.output)
                env = Fixture(m).environment()
                try:
                    env._remove_and_clean_CBV({})
                except Exception as error:
                    results.append((type(error).__name__, str(error)))
                if audit:
                    audit.close()
        self.assertEqual(results, [('KeyError', "'CBVs_truncated'")] * 2)

    def test_destroy_return_is_recorded_without_claiming_actual_destruction(self):
        outcomes = []
        for enabled in (False, True):
            with baseline_modules() as m:
                audit = m.audit.configure(enabled, output_root=self.output)
                f = Fixture(m)
                actor = f.actor(2, 5)
                response = SimpleNamespace(actor_id=2, error='request denied')
                with patch.object(f.p._client, 'apply_batch', return_value=[response]):
                    result = f.p.remove_actor_by_id(2)
                outcomes.append((result, 2 in f.p.get_actors(), actor.is_alive))
                if audit:
                    audit.close()
                    rows = m.audit.validate_log(audit.path)
                    returned = next(r for r in rows if r['lifecycle_event'] == 'destroy_returned')
                    self.assertEqual(returned['destroy_result'], [{'actor_id': 2, 'error': 'request denied'}])
                    self.assertTrue(returned['destroy_requested'])
                    self.assertNotIn('actor_destroyed', returned)
        self.assertEqual(outcomes, [(None, False, True)] * 2)

    def test_offline_summary_reports_separate_funnel_counts(self):
        with baseline_modules() as m, patch.object(sys, 'path', list(sys.path)):
            audit = m.audit.configure(True, output_root=self.output)
            f = Fixture(m)
            f.actor(2, 5)
            f.candidates()
            audit.close()
            tool = runpy.run_path(str(ROOT / 'tools' / 'cbv_audit' / 'summarize.py'))
            summary = tool['summarize'](audit.path)
            self.assertEqual(summary['funnel_totals']['raw_candidates'], 2)
            self.assertEqual(summary['funnel_totals']['distance_filtered'], 1)
            self.assertEqual(summary['funnel_totals']['uncontrolled_projection'], 1)
            self.assertEqual(summary['activations'], 0)
            self.assertTrue(summary['complete'])

    def test_real_episode_cleanup_flushes_and_preserves_effects(self):
        outcomes = []
        for enabled in (False, True):
            with baseline_modules() as m:
                audit = m.audit.configure(enabled, output_root=self.output)
                f = Fixture(m)
                f.actor(2, 5)
                env = f.environment()
                env.env_id = 0
                env.lidar_sensor = env.camera_sensor = env.sem_sensor = None
                env.scenario_manager.route_scenario.clean_up = lambda: None
                env.CBVs_selection()
                result = env.clean_up()
                outcomes.append((result, f.events, list(f.p.get_actors())))
                if audit:
                    self.assertGreater(audit.persisted_events, 0)
                    self.assertEqual(len(audit.buffer), 0)
                    audit.close()
                    rows = m.audit.validate_log(audit.path)
                    boundary = next(r for r in rows if r['event_type'] == 'episode_cleanup_boundary')
                    self.assertEqual(boundary['ego_id'], 1)
                    self.assertIsNotNone(boundary['episode_id'])
        self.assertEqual(outcomes[0], outcomes[1])


if __name__ == '__main__':
    unittest.main()
