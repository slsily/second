"""S2.6 regressions: current steps, actual batch requests, durable invalidation."""
import json
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from stubs import Fixture, ROOT, baseline_modules


class AuditCorrectnessTests(unittest.TestCase):
    def setUp(self):
        (ROOT / 'runs').mkdir(exist_ok=True)
        self.tmp = self.enterContext(TemporaryDirectory(dir=ROOT / 'runs', prefix='s26-test-'))
        self.output = Path(self.tmp)
        self.m = self.enterContext(baseline_modules())
        self.audit = self.m.audit.configure(True, output_root=self.output)
        self.f = Fixture(self.m)

    def rows(self):
        return [json.loads(line) for line in self.audit.buffer]

    def controlled(self):
        car = self.f.actor(2, 5)
        env = self.f.environment()
        env.env_id = 0
        env.config = SimpleNamespace(scenario_id=9, route_id=12, data_id=80)
        env.CBVs_selection()
        adv = self.m.adv.AdvBehaviorSingle.__new__(self.m.adv.AdvBehaviorSingle)
        adv.ego_vehicle, adv.signalized_junction = self.f.ego, False
        adv.acc_max, adv.steering_max = 3., .3
        manager = env.scenario_manager
        manager.ego_vehicle, manager.scenario_instance = self.f.ego, adv
        manager.route_scenario.unactivated_actors = []
        env.auto_ego = True
        return env, car

    def test_p1_real_environment_passes_current_step_on_continuous_controls(self):
        env, car = self.controlled()
        for step in (0, 1, 2):
            env.time_step = step
            timestamp = SimpleNamespace(frame=100+step, elapsed_seconds=.1*(step+1), delta_seconds=.1)
            with patch.object(self.f.world, 'get_snapshot', create=True,
                              return_value=SimpleNamespace(timestamp=timestamp)):
                env.step_before_tick(None, {car.id: [.5, 0.]})
        controls = [r for r in self.rows() if r['lifecycle_event'] == 'apply_control']
        self.assertEqual([r['env_step'] for r in controls], [0, 1, 2])
        self.assertEqual([r['frame_id'] for r in controls], [100, 101, 102])
        self.assertFalse(any(e[0] == 'world_tick' for e in self.f.events))

    def test_p1_unknown_manager_step_is_null_not_previous_selection_step(self):
        env, car = self.controlled()
        env.time_step = 99
        self.audit.bind(env)
        env.scenario_manager.get_update(
            SimpleNamespace(frame=1, elapsed_seconds=.1, delta_seconds=.1), {car.id: [.5, 0.]})
        row = next(r for r in reversed(self.rows()) if r['lifecycle_event'] == 'apply_control')
        self.assertIsNone(row['env_step'])

    def test_p1_missing_environment_step_is_null(self):
        env, car = self.controlled()
        del env.time_step
        with patch.object(self.f.world, 'get_snapshot', create=True, return_value=SimpleNamespace(
                timestamp=SimpleNamespace(frame=1, elapsed_seconds=.1, delta_seconds=.1))):
            env.step_before_tick(None, {car.id: [.5, 0.]})
        row = next(r for r in reversed(self.rows()) if r['lifecycle_event'] == 'apply_control')
        self.assertIsNone(row['env_step'])

    def test_p1_real_reset_does_not_reuse_previous_episode_step_or_frame(self):
        env = self.f.environment()
        env.env_id, env.time_step = 0, 99
        env.config = SimpleNamespace(scenario_id=9, route_id=12, data_id=80)
        self.audit.bind(env)
        old_episode = self.audit.contexts[1]['episode_id']
        self.audit.boundary(1, 'before_tick', frame_id=999, sim_time=99., env_step=99)
        route = self.m.route.RouteScenario.__new__(self.m.route.RouteScenario)
        route.ego_vehicle, route.unactivated_actors = self.f.ego, []
        route.logger = SimpleNamespace(log=lambda *args, **kw: None)
        car = self.f.actor(2, 5)
        route.get_location_nearby_spawn_points = lambda: (1, [car.transform])
        env.scenario_manager.route_scenario = route
        env.max_waypt, env.global_route_waypoints = 1, []
        env.reset_step, env.birdeye_render, env.warm_up_steps = 0, None, 0
        with patch.object(env, '_create_sensors'), patch.object(env, '_create_scenario'), \
                patch.object(env, '_attach_sensor'), patch.object(env, '_get_obs', return_value={}), \
                patch.object(env, '_get_info', return_value={}), \
                patch.object(self.m.env, 'RoutePlanner', return_value=SimpleNamespace(
                    run_step=lambda: ([], self.f.goal, False))), \
                patch.object(self.f.p, 'request_new_batch_actors', return_value=[car]):
            env.reset(env.config, 0)
        reset = next(r for r in self.rows() if r['lifecycle_event'] == 'reset_initialized')
        self.assertNotEqual(reset['episode_id'], old_episode)
        self.assertIsNone(reset['env_step'])
        self.assertIsNone(reset['frame_id'])
        self.assertIsNone(reset['sim_time'])
        gate = [r for r in self.rows() if r['event_type'] == 'selection_gate'][-1]
        self.assertEqual(gate['env_step'], 0)
        self.assertEqual(gate['episode_id'], reset['episode_id'])

    def test_p1_exit_cleanup_and_after_tick_refresh_current_step(self):
        env, car = self.controlled()
        env.time_step = 7
        self.audit.environment_boundary(env, 'after_tick')
        self.assertEqual(self.audit.contexts[1]['env_step'], 7)
        self.assertIsNone(self.audit.contexts[1]['frame_id'])
        env.time_step = 8
        env._remove_and_clean_CBV(dict(CBVs_terminated={car.id: False}, CBVs_truncated={car.id: False}))
        flags = [r for r in self.rows() if r['event_type'] == 'exit_flags'][-1]
        self.assertEqual(flags['env_step'], 8)
        env.time_step = 9
        self.assertEqual(self.audit.cleanup_identity(env), 1)
        self.assertEqual(self.audit.contexts[1]['env_step'], 9)

    def batch_exercise(self, enabled, single_first=False, failure=None, audit_failure=False,
                       final_cleanup=False, no_client=False, empty=False):
        with baseline_modules() as m:
            audit = m.audit.configure(enabled, output_root=self.output)
            f = Fixture(m)
            a, b, dead = f.actor(2, 5), f.actor(3, 10), f.actor(4, 15)
            dead.is_alive = False
            f.p._carla_actor_pool[5] = None
            f.p.set_scenario_actors(f.ego, [a, b, dead])
            if audit:
                audit.bind(f.environment())
                audit.spawned(1, [a, b, dead])
            if single_first:
                f.p.remove_actor_by_id(2)
                if audit:
                    self.assertNotIn(2, audit.actor_owners)
            if empty:
                f.p._carla_actor_pool = {}
            requested = []
            def api(commands):
                requested.append([cmd.actor.id for cmd in commands])
                if failure:
                    raise failure
                return [SimpleNamespace(actor_id=cmd.actor.id, error='') for cmd in commands]
            f.p._client.apply_batch_sync = api
            if no_client:
                f.p._client = None
            error = None
            with patch('sys.stderr'):
                context = patch.object(audit, '_destroy_request_id', side_effect=OSError('audit sentinel')) \
                    if audit and audit_failure else patch.object(f.world, 'tick', side_effect=AssertionError('extra tick'))
                with context:
                    try:
                        (f.p.clean_up if final_cleanup else f.p.clean_up_after_episode)()
                    except Exception as exc:
                        error = (type(exc).__name__, str(exc))
                snapshots = dict(contexts=len(audit.contexts), owners=len(audit.actor_owners),
                                 selections=len(audit.selections), calls=len(audit.candidate_calls),
                                 background=len(audit.background), initialized=len(audit.initialized)) if audit else None
                if audit:
                    audit.close(execution_completed=error is None)
            rows = m.audit.validate_log(audit.path) if audit and audit.healthy else []
            outcome = dict(requests=requested, error=error, pool=list(f.p.get_actors()),
                           registry=list(f.p.scenario_actors), seed=f.p._random_seed,
                           actor_alive=[a.is_alive, b.is_alive, dead.is_alive])
            return outcome, rows, snapshots, audit.status() if audit else None

    def test_p2_batch_records_exact_actual_ids_count_and_return(self):
        off, _, _, _ = self.batch_exercise(False)
        on, rows, _, _ = self.batch_exercise(True)
        self.assertEqual(off, on)
        self.assertEqual(on['requests'], [[1, 2, 3]])
        request = next(r for r in rows if r['lifecycle_event'] == 'destroy_batch_requested')
        returned = next(r for r in rows if r['lifecycle_event'] == 'destroy_batch_returned')
        self.assertEqual(request['actor_ids'], [1, 2, 3])
        self.assertEqual(request['actor_count'], 3)
        self.assertEqual(request['request_kind'], 'batch')
        self.assertEqual(request['destroy_request_id'], returned['destroy_request_id'])
        self.assertEqual([r['actor_id'] for r in returned['destroy_result']], [1, 2, 3])
        self.assertFalse(any(r['lifecycle_event'] == 'destroy_requested' for r in rows))
        self.assertTrue(on['actor_alive'][0])  # Request response is not actual destruction evidence.

    def test_p2_single_then_batch_does_not_duplicate_vehicle_requests(self):
        off, _, _, _ = self.batch_exercise(False, single_first=True)
        on, rows, _, _ = self.batch_exercise(True, single_first=True)
        self.assertEqual(off, on)
        single = [r for r in rows if r['lifecycle_event'] == 'destroy_requested']
        batch = [r for r in rows if r['lifecycle_event'] == 'destroy_batch_requested']
        self.assertEqual([r['candidate_id'] for r in single], [2])
        self.assertEqual([r['actor_ids'] for r in batch], [[1, 3]])
        self.assertNotEqual(single[0]['destroy_request_id'], batch[0]['destroy_request_id'])

    def test_p2_observation_failure_keeps_actual_cleanup_identical(self):
        off, _, _, _ = self.batch_exercise(False)
        on, _, _, status = self.batch_exercise(True, audit_failure=True)
        self.assertEqual(off, on)
        self.assertFalse(status['healthy'])
        self.assertIn('audit sentinel', status['first_error'])

    def test_p2_api_exceptions_preserve_timeout_and_reraise_semantics(self):
        for failure in (RuntimeError('time-out sentinel'), RuntimeError('fatal sentinel'), ValueError('other sentinel')):
            with self.subTest(error=str(failure)):
                off, _, _, _ = self.batch_exercise(False, failure=failure)
                on, rows, _, _ = self.batch_exercise(True, failure=failure)
                self.assertEqual(off, on)
                self.assertEqual(len(on['requests']), 1)
                if isinstance(failure, RuntimeError):
                    self.assertEqual(len([r for r in rows if r['lifecycle_event'] == 'destroy_batch_exception']), 1)
                self.assertFalse(any(r['lifecycle_event'] == 'destroy_batch_returned' for r in rows))

    def test_p2_final_global_cleanup_is_also_observed(self):
        off, _, _, _ = self.batch_exercise(False, final_cleanup=True)
        on, rows, sizes, _ = self.batch_exercise(True, final_cleanup=True)
        self.assertEqual(off, on)
        self.assertEqual(next(r['command_source'] for r in rows
                              if r['lifecycle_event'] == 'destroy_batch_requested'), 'clean_up')
        self.assertTrue(all(size == 0 for size in sizes.values()))

    def test_p2_empty_batch_is_real_request_but_no_client_is_not(self):
        empty, rows, _, _ = self.batch_exercise(True, empty=True)
        self.assertEqual(empty['requests'], [[]])
        self.assertEqual(next(r['actor_count'] for r in rows if r['lifecycle_event'] == 'destroy_batch_requested'), 0)
        no_client, rows, _, _ = self.batch_exercise(True, no_client=True)
        self.assertEqual(no_client['requests'], [])
        self.assertFalse(any(r['lifecycle_event'] == 'destroy_batch_requested' for r in rows))

    def test_memory_maps_release_after_completed_episode(self):
        _, rows, sizes, status = self.batch_exercise(True)
        self.assertTrue(all(size == 0 for size in sizes.values()))
        self.assertTrue(status['healthy'])
        self.assertTrue(any(r['event_type'] == 'episode_end' for r in rows))

    def test_memory_does_not_grow_over_many_episodes(self):
        last_seq = 0
        for episode in range(20):
            f = self.f if episode == 0 else Fixture(self.m)
            f.p.set_scenario_actors(f.ego, [f.actor(100+episode, 5)])
            env = f.environment()
            env.env_id = 0
            self.audit.bind(env, reset=True)
            self.audit.spawned(1, list(f.p.scenario_actors[1]['BVs'].values()))
            self.audit.begin_selection(env)
            f.candidates()
            f.p._client.apply_batch_sync = lambda commands: []
            f.p.clean_up_after_episode()
            for mapping in (self.audit.contexts, self.audit.selections, self.audit.candidate_calls,
                            self.audit.actor_owners, self.audit.background, self.audit.initialized):
                self.assertEqual(len(mapping), 0)
            self.assertEqual(len(self.audit.buffer), 0)
            self.assertGreater(self.audit.event_seq, last_seq)
            last_seq = self.audit.event_seq
        self.audit.close()
        rows = self.m.audit.validate_log(self.audit.path)
        self.assertEqual(sum(r['event_type'] == 'episode_end' for r in rows), 20)
        self.assertEqual(len({r['destroy_request_id'] for r in rows
                              if r['lifecycle_event'] == 'destroy_batch_requested'}), 20)
        self.assertEqual(len({r['candidate_call_id'] for r in rows
                              if r['event_type'] == 'candidate_pool' and r['candidate_stage'] == 'raw_candidates'}), 20)

    def test_p3_normal_close_and_repeated_close_are_idempotent(self):
        self.audit.close()
        before = self.audit.path.read_bytes()
        seq = self.audit.event_seq
        self.audit.close()
        self.audit.flush()
        self.assertEqual(before, self.audit.path.read_bytes())
        self.assertEqual(self.audit.event_seq, seq)
        self.assertTrue(self.audit.healthy)
        self.m.audit.validate_log(self.audit.path)

    def test_p3_late_emit_writes_sticky_marker_and_invalidates_summary(self):
        self.audit.close()
        original = self.audit.path.read_bytes()
        with patch('sys.stderr') as stderr:
            self.audit.emit('late')
        self.assertFalse(self.audit.healthy)
        self.assertEqual(self.audit.dropped_events, 1)
        self.assertTrue(self.audit.invalidation_persisted)
        self.assertTrue(self.audit.path.with_name('INVALID').exists())
        self.assertEqual(original, self.audit.path.read_bytes())
        self.assertFalse(json.loads(self.audit.path.with_name('status.json').read_text())['healthy'])
        stderr.write.assert_called()
        self.audit.close()
        self.assertTrue(self.audit.path.with_name('INVALID').exists())
        with self.assertRaisesRegex(ValueError, 'invalidation'):
            self.m.audit.validate_log(self.audit.path)
        with patch.object(sys, 'path', list(sys.path)):
            tool = runpy.run_path(str(ROOT / 'tools/cbv_audit/summarize.py'))
            with self.assertRaises(ValueError):
                tool['summarize'](self.audit.path)

    def test_p3_marker_alone_rejects_even_with_old_healthy_status(self):
        self.audit.close()
        old = self.audit.path.with_name('status.json').read_text()
        with patch('sys.stderr'), patch.object(Path, 'write_text', side_effect=OSError('status read-only')):
            self.audit.emit('late')
        self.assertEqual(old, self.audit.path.with_name('status.json').read_text())
        with self.assertRaisesRegex(ValueError, 'invalidation'):
            self.m.audit.validate_log(self.audit.path)

    def test_p3_status_fallback_rejects_when_marker_creation_fails(self):
        self.audit.close()
        original_open = Path.open
        def opening(path, *args, **kwargs):
            if path.name == 'INVALID':
                raise OSError('marker denied')
            return original_open(path, *args, **kwargs)
        with patch('sys.stderr'), patch.object(Path, 'open', opening):
            self.audit.emit('late')
        self.assertTrue(self.audit.invalidation_persisted)
        with self.assertRaises(ValueError):
            self.m.audit.validate_log(self.audit.path)

    def test_p3_jsonl_fallback_rejects_when_marker_and_status_fail(self):
        self.audit.close()
        original_open = Path.open
        def opening(path, *args, **kwargs):
            if path.name == 'INVALID':
                raise OSError('marker denied')
            return original_open(path, *args, **kwargs)
        with patch('sys.stderr'), patch.object(Path, 'open', opening), \
                patch.object(Path, 'write_text', side_effect=OSError('status denied')):
            self.audit.emit('late')
        self.assertTrue(self.audit.invalidation_persisted)
        with self.assertRaises(ValueError):
            self.m.audit.validate_log(self.audit.path)

    def test_p3_total_storage_failure_is_explicit_and_never_raises_to_control(self):
        self.audit.close()
        with patch('sys.stderr') as stderr, patch.object(Path, 'open', side_effect=OSError('all writes denied')), \
                patch.object(Path, 'write_text', side_effect=OSError('all writes denied')):
            for _ in range(10):
                self.audit.emit('late')
        self.assertFalse(self.audit.healthy)
        self.assertFalse(self.audit.invalidation_persisted)
        self.assertGreater(self.audit.invalidation_error_count, 8)
        self.assertLessEqual(len(self.audit.invalidation_errors), 8)
        self.assertTrue(any('INVALIDATION_NOT_PERSISTED' in str(call) for call in stderr.write.call_args_list))

    def test_p3_closed_observers_do_not_change_frea_control_or_allocate_contexts(self):
        outcomes = []
        for enabled in (False, True):
            with baseline_modules() as m, patch('sys.stderr'):
                audit = m.audit.configure(enabled, output_root=self.output)
                if audit:
                    audit.close()
                f = Fixture(m)
                car = f.actor(2, 5)
                env = f.environment()
                env.CBVs_selection()
                env._remove_and_clean_CBV(dict(CBVs_terminated={car.id: False}, CBVs_truncated={car.id: True}))
                outcomes.append((f.events, list(env.CBVs), list(f.p.get_actors())))
                if audit:
                    self.assertEqual(audit.contexts, {})
                    self.assertEqual(audit.actor_owners, {})
                    self.assertFalse(audit.healthy)
                    with self.assertRaises(ValueError):
                        m.audit.validate_log(audit.path)
        self.assertEqual(outcomes[0], outcomes[1])


if __name__ == '__main__':
    unittest.main()
