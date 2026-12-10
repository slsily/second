"""Phase A: fake-process fault injection and delegated evaluation boundaries."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from experiments.phase1 import run_contract as contract
from experiments.phase1 import run_supervisor as supervisor
from experiments.phase1 import evaluate_once as once


class RunInfrastructureTests(unittest.TestCase):
    def setUp(self):
        (ROOT / 'runs').mkdir(exist_ok=True)
        self.tmp = self.enterContext(TemporaryDirectory(dir=ROOT / 'runs', prefix='phase-a-test-'))
        self.root = Path(self.tmp)
        self.input = self.root / 'input.json'
        self.input.write_text('{}', encoding='utf-8')
        self.plan = dict(expected_episodes=1, max_steps=3, town='Town02', scenario_id=9,
                         route_id=12, data_id=80, seed=0, audit_enabled=True,
                         initialization_timeout=10, episode_timeout=10, cleanup_timeout=10,
                         total_timeout=15, input_files=[str(self.input)])

    def launch(self, fault='normal'):
        def command(directory, manifest):
            return [sys.executable, '-B', str(ROOT / 'tests/cbv_audit/fake_evaluation_child.py'),
                    str(directory), fault]
        return supervisor.run(self.plan, self.root / 'jobs', command, profile='offline-test')

    def rejected(self, fault):
        directory, accepted = self.launch(fault)
        self.assertFalse(accepted)
        self.assertFalse((directory / 'run_complete.json').exists())
        with self.assertRaises((ValueError, OSError, KeyError)):
            contract.validate_execution(directory)
        return directory

    def test_normal_real_logger_and_hashed_artifacts(self):
        directory, accepted = self.launch()
        self.assertTrue(accepted)
        manifest, result = contract.validate_execution(directory)
        self.assertEqual(result['returncode'], 0)
        self.assertEqual(manifest['profile'], 'offline-test')
        marker = contract.json_read(directory / 'run_complete.json')
        self.assertIn('stdout.log', marker['artifacts'])
        samples = [json.loads(s) for s in (directory / 'rss.jsonl').read_text().splitlines()]
        self.assertTrue(any(s['parent_rss_bytes'] is not None for s in samples))

    def test_nonzero_exit(self):
        self.rejected('nonzero')

    def test_abnormal_exit(self):
        self.rejected('abnormal')

    def test_timeout_terminates_owned_process(self):
        self.plan['total_timeout'] = 0.15
        directory = self.rejected('timeout')
        result = contract.json_read(directory / 'supervisor_result.json')
        self.assertIsNotNone(result['returncode'])
        self.assertTrue(any('timeout' in e for e in result['errors']))

    def test_missing_terminal(self):
        self.rejected('missing_terminal')

    def test_run_id_mismatch(self):
        self.rejected('bad_id')

    def test_logger_unhealthy(self):
        self.rejected('unhealthy')

    def test_invalid_memory_snapshot_refused_even_with_zero_exit(self):
        directory = self.rejected('memory_invalid_zero')
        self.assertEqual(contract.json_read(directory / 'supervisor_result.json')['returncode'], 0)

    def test_sequence_gap_refused(self):
        self.rejected('sequence_gap')

    def test_jsonl_truncated(self):
        self.rejected('truncated')

    def test_invalid_marker(self):
        self.rejected('invalid')

    def test_manifest_failure_never_starts_process(self):
        identity = contract.code_identity()
        with patch.object(supervisor, 'write_new', side_effect=OSError('manifest denied')), \
                patch.object(supervisor, 'code_identity', return_value=identity), \
                patch.object(supervisor.subprocess, 'Popen') as spawn:
            with self.assertRaises(OSError):
                self.launch()
            spawn.assert_not_called()

    def test_parent_log_failure_still_drains_flood(self):
        original = Path.open
        class BrokenWriter:
            def write(self, data):
                raise OSError('log disk full')
            def flush(self):
                pass
            def fileno(self):
                raise OSError('disk full')
            def close(self):
                pass
        def opened(path, *args, **kwargs):
            if path.name in ('stdout.log', 'stderr.log') and args and args[0] == 'xb':
                return BrokenWriter()
            return original(path, *args, **kwargs)
        with patch.object(Path, 'open', opened):
            directory = self.rejected('flood')
        result = contract.json_read(directory / 'supervisor_result.json')
        self.assertEqual(result['returncode'], 0)
        self.assertIsNotNone(result['terminal'])  # reached end after >12 MB pipe traffic
        self.assertTrue(any('write failed' in e for e in result['errors']))

    def test_publication_failure(self):
        with patch.object(contract.os, 'link', side_effect=OSError('link denied')):
            self.rejected('normal')

    def test_existing_run_directory_refused(self):
        self.launch()
        run_id = next((self.root / 'jobs').iterdir()).name
        identity = contract.code_identity()
        with patch.object(supervisor.uuid, 'uuid4', return_value=SimpleNamespace(hex=run_id)), \
                patch.object(supervisor, 'code_identity', return_value=identity), \
                patch.object(supervisor.subprocess, 'Popen') as spawn:
            with self.assertRaises(FileExistsError):
                self.launch()
            spawn.assert_not_called()

    def test_zero_episode(self):
        self.rejected('zero')

    def test_close_after_event_invalidates_exit(self):
        directory = self.rejected('late_emit')
        self.assertNotEqual(contract.json_read(directory / 'supervisor_result.json')['returncode'], 0)

    def test_all_persistence_failure_bridged_by_final_memory_and_exit(self):
        directory = self.rejected('late_all_writes_fail')
        result = contract.json_read(directory / 'supervisor_result.json')
        self.assertFalse(result['terminal']['audit']['healthy'])
        self.assertNotEqual(result['returncode'], 0)
        # Even old healthy disk status cannot promote a failed process.
        old = contract.json_read(directory / 'audit' / result['run_id'] / 'status.json')
        self.assertTrue(old['healthy'])

    def test_incomplete_execution(self):
        self.rejected('incomplete')

    def test_audit_off_gets_execution_marker_only(self):
        self.plan['audit_enabled'] = False
        directory, accepted = self.launch()
        self.assertTrue(accepted)
        self.assertFalse((directory / 'audit').exists())
        self.assertTrue((directory / 'execution_complete.json').exists())
        self.assertFalse((directory / 'run_complete.json').exists())
        contract.validate_execution(directory, audited=False)
        with self.assertRaises(ValueError):
            contract.validate_execution(directory)

    def test_hash_tampering_refused(self):
        directory, _ = self.launch()
        (directory / 'stdout.log').write_text('changed', encoding='utf-8')
        with self.assertRaises(ValueError):
            contract.validate_execution(directory)

    def test_missing_complete_marker_refused(self):
        with patch.object(supervisor, 'publish', side_effect=OSError('denied')):
            directory = self.rejected('normal')
        self.assertTrue(contract.json_read(directory / 'supervisor_result.json')['terminal']['execution_completed'])

    def test_changed_configuration_refused(self):
        directory, _ = self.launch()
        self.input.write_text('{"changed":1}', encoding='utf-8')
        with self.assertRaises(ValueError):
            contract.validate_execution(directory)

    def test_completion_never_overwrites_existing(self):
        path = self.root / 'marker.json'
        contract.write_new(path, {'old': True})
        with self.assertRaises(FileExistsError):
            contract.publish(path, {'new': True})
        self.assertEqual(contract.json_read(path), {'old': True})

    def test_formal_summarizer_refuses_offline_evidence(self):
        from tools.cbv_audit.summarize import summarize_experiment
        directory, _ = self.launch()
        with self.assertRaises(ValueError):
            summarize_experiment(directory)

    def test_prepare_plan_resolves_models_without_importing_carla(self):
        paths = [
            'frea/agent/config/expert.yaml', 'frea/scenario/config/fppo_adv_eval.yaml',
            'frea/feasibility/config/HJR.yaml',
            'frea/scenario/config/scenario_type/Scenario9_Town05_Town02_10x.json',
            'frea/scenario/scenario_data/route/scenario_09_routes/scenario_09_route_12.xml',
            'frea/scenario/scenario_data/route/scenarios/scenario_09.json',
            'frea/scenario/scenario_data/model_ckpt/fppo_adv/expert_rule-based_seed0/Scenario9_Town02/model.fppo_adv.cbv.0020.torch',
            'frea/feasibility/model_ckpt/min_dis_threshold_0.1_seed0/Scenario9_Town02/model.HJR.100000.torch']
        for name in paths:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('fixture input', encoding='utf-8')
        with patch.object(supervisor, 'ROOT', self.root):
            plan = supervisor.prepare_plan(self.root / 'plan.json')
        self.assertFalse(plan['audit_enabled'])
        self.assertEqual(plan['data_id'], 80)
        self.assertEqual(plan['max_steps'], 130)
        self.assertEqual(len(plan['input_files']), 8)

    def test_prepare_plan_missing_models_does_not_create_plan(self):
        with patch.object(supervisor, 'ROOT', self.root):
            with self.assertRaises(ValueError):
                supervisor.prepare_plan(self.root / 'missing_plan.json')
        self.assertFalse((self.root / 'missing_plan.json').exists())


class InitializationTimeoutTests(unittest.TestCase):
    def exercise(self, error=None):
        calls = []
        class Client:
            timeout = 15.0
            def set_timeout(self, value):
                self.timeout = value
                calls.append(('timeout', value))
        class Baseline:
            def _init_world(inner, town):
                calls.append(('baseline_init', town, inner.client.timeout))
                if error is not None:
                    raise error
                return 'original-world-result'
        class Runner(once.InitializationTimeoutMixin, Baseline):
            client = Client()
        runner = Runner()
        try:
            result = runner._init_world('Town02')
        finally:
            self.assertEqual(runner.client.timeout, 15.0)
            self.assertEqual(calls, [('timeout', 120.0), ('baseline_init', 'Town02', 120.0),
                                     ('timeout', 15.0)])
        return result

    def test_delegates_same_town_and_preserves_return(self):
        self.assertEqual(self.exercise(), 'original-world-result')

    def test_restores_deadline_and_preserves_rpc_error(self):
        error = RuntimeError('simulator initialization failed')
        with self.assertRaises(RuntimeError) as caught:
            self.exercise(error)
        self.assertIs(caught.exception, error)

    def test_restores_deadline_on_interruption(self):
        with self.assertRaises(KeyboardInterrupt):
            self.exercise(KeyboardInterrupt())


class BoundedEntryTests(unittest.TestCase):
    def setUp(self):
        self.plan = dict(town='Town02', scenario_id=9, route_id=12, data_id=80, max_steps=2)
        self.config = SimpleNamespace(**{k: self.plan[k] for k in ('town', 'scenario_id', 'route_id', 'data_id')})

    def test_filter_excludes_same_route_other_data_and_other_town(self):
        other = SimpleNamespace(**vars(self.config))
        other.data_id = 81
        groups = {'Town02': [other, self.config], 'Town05': [self.config]}
        self.assertEqual(once.exact_configs(groups, self.plan), {'Town02': [self.config]})

    def test_missing_or_duplicate_exact_configuration_refused(self):
        for configs in ([], [self.config, self.config]):
            with self.assertRaises(ValueError):
                once.exact_configs({'Town02': configs}, self.plan)

    def exercise(self, second_reset=False, excessive_steps=False):
        calls, phases = [], []
        env = SimpleNamespace(reset=lambda configs: calls.append('reset'),
                              step=lambda: calls.append('step'), clean_up=lambda: calls.append('cleanup'),
                              all_scenario_done=lambda: True)
        runner = SimpleNamespace(env=env, scenario_policy=SimpleNamespace(continue_episode=10))
        loader = SimpleNamespace(constant_config_lists=[self.config])
        state = dict(started=0, steps=0, episodes=0, cleaned=False)
        original_reset = env.reset
        def delegate(received):
            self.assertIs(received, loader)
            env.reset([self.config])
            if second_reset:
                env.reset([self.config])
            for _ in range(3 if excessive_steps else 2):
                env.step()
            env.clean_up()
            return 'original-return'
        try:
            result = once.bounded_eval(runner, loader, delegate, self.plan, state, phases.append)
        finally:
            self.assertIs(env.reset, original_reset)
        return result, state, calls, phases

    def test_delegation_preserves_return_and_limits_one_episode(self):
        result, state, calls, phases = self.exercise()
        self.assertEqual(result, 'original-return')
        self.assertEqual(state['episodes'], 1)
        self.assertEqual(calls, ['reset', 'step', 'step', 'cleanup'])
        self.assertEqual(phases, ['reset_after', 'episode', 'episode_end', 'cleanup', 'flush_after'])

    def test_second_reset_refused(self):
        with self.assertRaises(ValueError):
            self.exercise(second_reset=True)

    def test_step_limit_refuses_additional_step(self):
        with self.assertRaises(RuntimeError):
            self.exercise(excessive_steps=True)

    def test_real_baseline_pre_append_threshold_caps_actual_steps(self):
        from stubs import Fixture, baseline_modules
        with baseline_modules() as modules:
            modules.route.Status = SimpleNamespace(FAILURE='FAILURE')  # external py_trees enum
            fixture = Fixture(modules)
            route = modules.route.RouteScenario.__new__(modules.route.RouteScenario)
            route.ego_vehicle = fixture.ego
            route.logger = SimpleNamespace(log=lambda *a, **kw: None)
            route.mode, route.timeout = 'eval', 60
            route.criteria = {name: SimpleNamespace(update=lambda value=value: value)
                              for name, value in [('collision', ('RUNNING', None)),
                                                  ('off_road', 'RUNNING'), ('route_complete', 0)]}
            for maximum in (1, 2, 130):
                route.max_running_step = maximum - 1
                manager = modules.manager.ScenarioManager({}, route.logger)
                manager.route_scenario, manager.running = route, True
                count = 0
                while manager.running:
                    manager.update_running_status({})
                    count += 1
                    self.assertLessEqual(count, maximum)
                self.assertEqual(count, maximum)


if __name__ == '__main__':
    unittest.main()
