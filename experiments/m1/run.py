"""M0/M1 experiment adapter: original training/evaluation loops, isolated outputs.

Training is opt-in via --mode train_scenario; this module imports no CARLA/Torch
until main executes. No checkpoint resume and no duplicated PPO/evaluation loop.
"""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import sys
import uuid
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from experiments.phase1.run_contract import digest, code_identity, inside_runs, write_new
from experiments.phase1.evaluate_once import InitializationTimeoutMixin


def load_plan(path):
    path = Path(path).resolve()
    path.relative_to(ROOT)
    plan = json.loads(path.read_text(encoding='utf-8'))
    if plan['selection_mode'] not in ('baseline', 'nearest_uncontrolled'):
        raise ValueError('unknown selection mode')
    if plan['seed'] not in (0, 1) or plan['num_scenario'] != 1 or plan['town'] != 'Town02':
        raise ValueError('M1 first experiment protocol requires Town02, single slot, seed0/1')
    if plan['episodes'] != 2000:
        raise ValueError('preserve original Town02 training budget')
    return plan


def network_hash(network):
    checksum = hashlib.sha256()
    for name, tensor in sorted(network.state_dict().items()):
        value = tensor.detach().cpu().contiguous().numpy()
        checksum.update((name + str(value.dtype) + str(value.shape)).encode())
        checksum.update(value.tobytes())
    return checksum.hexdigest()


def assert_pair(initial, reference):
    for key in ('seed', 'code_sha', 'networks', 'hjr_sha256', 'base_config_sha256'):
        if initial[key] != reference[key]:
            raise ValueError('paired initialization mismatch: ' + key)
    if reference['selection_mode'] != 'baseline':
        raise ValueError('pair reference must be M0')


def ensure_no_resume(model_path):
    if any(Path(model_path).rglob('*.torch')):
        raise ValueError('refuse historical CBV checkpoint/resume')


class TrainingCounters:
    """Observe completed operations, never infer updates from an episode budget."""
    def __init__(self, output):
        self.output = output
        self.error = None
        self.values = dict(environment_steps=0, observed_cbv_reward_entries=0,
                           completed_trajectory_samples=0, admitted_buffer_samples=0,
                           training_batches=0, optimizer_actor_steps=0, optimizer_critic_steps=0,
                           episodes_completed=0)

    def flush(self):
        try:
            temporary = self.output.with_suffix('.pending')
            temporary.write_text(json.dumps(dict(counts=self.values, telemetry_error=self.error)), encoding='utf-8')
            os.replace(str(temporary), str(self.output))
        except Exception as exc:
            if self.error is None:
                self.error = str(exc)
                print('M1_TELEMETRY_FAILED: ' + str(exc), file=sys.stderr)

    def wrap(self, stack, obj, method, observe):
        original = getattr(obj, method)
        def call(*args, **kwargs):
            before = getattr(obj, 'scenario_pos', None)
            result = original(*args, **kwargs)
            observe(result, before)
            return result
        stack.enter_context(patch.object(obj, method, call))

    def attach_buffer(self, stack, buffer):
        self.wrap(stack, buffer, 'process_CBV_data', lambda result, _: self.add('completed_trajectory_samples', len(result[5])))
        self.wrap(stack, buffer, 'store', lambda _, before: self.add('admitted_buffer_samples', buffer.scenario_pos - before))
        self.wrap(stack, buffer, 'get', lambda result, _: self.add('training_batches', 1))

    def add(self, key, count):
        self.values[key] += count

    def attach_environment(self, stack, env):
        def stepped(result, _):
            self.add('environment_steps', 1)
            self.add('observed_cbv_reward_entries', sum(len(info.get('CBVs_reward', {})) for info in result[4]))
        def cleaned(result, _):
            self.add('episodes_completed', 1)
            self.flush()
        self.wrap(stack, env, 'step', stepped)
        self.wrap(stack, env, 'clean_up', cleaned)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True, type=Path)
    parser.add_argument('--mode', choices=['train_scenario', 'eval'], required=True)
    parser.add_argument('--port', type=int, default=2000)
    parser.add_argument('--tm-port', type=int, default=8000)
    parser.add_argument('--device', default='cuda:0')
    parser.add_argument('--checkpoint-episode', type=int, default=2000)
    parser.add_argument('--eval-seed', type=int, default=100,
                        help='shared evaluation seed; separate from checkpoint training seed')
    args = parser.parse_args()
    plan = load_plan(args.config)
    experiment_seed = args.eval_seed if args.mode == 'eval' else plan['seed']
    code = code_identity()
    if code['worktree_status']:
        raise ValueError('commit reviewed code before experiments')
    source = inside_runs(ROOT / plan['output'])
    reference = None
    if args.mode == 'train_scenario' and plan['selection_mode'] == 'nearest_uncontrolled':
        reference = json.loads(inside_runs(ROOT / plan['pair_reference']).read_text())
    output = source if args.mode == 'train_scenario' else inside_runs(source / 'evaluations' / uuid.uuid4().hex)
    output.mkdir(parents=True, exist_ok=False)
    env_dirs = {'HOME': 'home', 'XDG_CACHE_HOME': 'cache', 'XDG_CONFIG_HOME': 'config',
                'XDG_DATA_HOME': 'data', 'XDG_STATE_HOME': 'state', 'TMPDIR': 'tmp',
                'TMP': 'tmp', 'TEMP': 'tmp', 'MPLCONFIGDIR': 'mpl', 'TORCH_HOME': 'torch',
                'CUDA_CACHE_PATH': 'cuda', 'NUMBA_CACHE_DIR': 'numba'}
    for key, name in env_dirs.items():
        directory = inside_runs(output / 'runtime' / name)
        directory.mkdir(parents=True, exist_ok=True)
        os.environ[key] = str(directory)
    # Set PYTHONHASHSEED before starting Python, as documented in the run commands.
    if os.environ.get('PYTHONHASHSEED') != str(experiment_seed):
        raise ValueError('set PYTHONHASHSEED to group seed before process launch')
    import torch
    import frea.carla_runner as module
    from frea.util.run_util import load_config
    from frea.util.torch_util import set_seed, set_torch_variable
    from frea.util.cbv_audit import configure
    from frea.scenario.scenario_manager.carla_data_provider import CarlaDataProvider
    set_torch_variable(args.device)
    torch.set_num_threads(4)
    set_seed(experiment_seed)
    if args.mode == 'eval':
        CarlaDataProvider.set_random_seed(experiment_seed)
    base_paths = [ROOT / p for p in ('frea/agent/config/expert.yaml',
                  'frea/scenario/config/fppo_adv_train.yaml', 'frea/feasibility/config/HJR.yaml')]
    agent, scenario, feasibility = [load_config(str(path)) for path in base_paths]
    config_hashes = {str(path.relative_to(ROOT)): digest(path) for path in base_paths}
    if scenario['train_episode'][plan['town']] != plan['episodes']:
        raise ValueError('base training budget changed')
    common = dict(ROOT_DIR=str(ROOT), output_dir=str(output / 'logs'), mode=args.mode,
                  seed=plan['seed'], num_scenario=1, CBV_selection='rule-based',
                  cbv_selection_mode=plan['selection_mode'], auto_ego=False, viz_route=False,
                  eval_mode='analysis' if args.mode == 'eval' else None, save_video=False,
                  spectator=False, eval_obj='cbv', pretrain_ego='expert', pretrain_cbv='standard',
                  frame_skip=1, fixed_delta_seconds=0.1, port=args.port, tm_port=args.tm_port)
    for config in (agent, scenario, feasibility):
        config.update(common)
    agent['seed'] = experiment_seed
    scenario['model_path'] = str(inside_runs(source / 'models'))
    # Fixed HJR uses seed0 path for ALL four groups, including CBV seed1.
    feasibility['seed'] = 0
    hjr = (ROOT / plan['hjr_checkpoint']).resolve()
    hjr.relative_to(ROOT)
    if digest(hjr) != plan['hjr_sha256']:
        raise ValueError('fixed HJR checkpoint differs')
    write_new(output / 'manifest.json', dict(code=code, plan=plan, mode=args.mode,
              config_sha256=config_hashes, hjr_sha256=digest(hjr), command=sys.argv,
              plan_sha256=digest(args.config), python=sys.version, torch=torch.__version__,
              device=args.device, cuda_visible_devices=os.environ.get('CUDA_VISIBLE_DEVICES'),
              protocol=common, experiment_seed=experiment_seed,
              provider_initial_seed=1 if args.mode == 'train_scenario' else experiment_seed,
              traffic_manager_seed=experiment_seed,
              model_resume=False if args.mode == 'train_scenario' else None))
    audit = configure(True, summary_only=args.mode == 'train_scenario', output_root=output / 'audit',
                      metadata=dict(code=code, plan=plan))
    counters = TrainingCounters(output / 'progress.json')
    original_parse = module.scenario_parse
    def parse_town(config, logger):
        groups = original_parse(config, logger)
        configs = groups.get(plan['town'], [])
        if not configs:
            raise ValueError('no training/evaluation scenarios for target Town')
        write_new(output / 'scenario_inventory.json', [dict(data_id=c.data_id, route_id=c.route_id,
                   scenario_id=c.scenario_id, town=c.town) for c in configs])
        return {plan['town']: configs}

    class Runner(InitializationTimeoutMixin, module.CarlaRunner):
        def _init_world(self, town):
            super()._init_world(town)
            tm = self.client.get_trafficmanager(args.tm_port)
            tm.set_synchronous_mode(True)
            tm.set_random_device_seed(experiment_seed)

        def check_continue_training(self, policy):
            ensure_no_resume(policy.model_path)
            start = super().check_continue_training(policy)  # original fresh fallback, same RNG consumption
            if start != 1 or policy.continue_episode != 0:
                raise ValueError('not a fresh policy')
            initial = dict(seed=plan['seed'], selection_mode=plan['selection_mode'], code_sha=code['commit'],
                           networks={name: network_hash(getattr(policy, name)) for name in ('policy', 'value')},
                           hjr_sha256=digest(hjr), base_config_sha256=config_hashes)
            if reference is not None:
                assert_pair(initial, reference)
            write_new(output / 'initialization.json', initial)
            return start

        def check_onpolicy(self, start_episode=None):
            buffer, onpolicy = super().check_onpolicy(start_episode)
            if args.mode == 'train_scenario':
                counters.attach_buffer(observers, buffer)
            return buffer, onpolicy

        def train(self, loader, start_episode=0):
            counters.attach_environment(observers, self.env)
            counters.wrap(observers, self.scenario_policy.policy_optim, 'step',
                          lambda result, before: counters.add('optimizer_actor_steps', 1))
            counters.wrap(observers, self.scenario_policy.value_optim, 'step',
                          lambda result, before: counters.add('optimizer_critic_steps', 1))
            return super().train(loader, start_episode)

    runner = None
    completed = False
    try:
        with ExitStack() as observers, patch.object(module, 'scenario_parse', parse_town):
            runner = Runner(agent, scenario, feasibility)
            baseline_hjr_load = runner.feasibility_policy.load_model
            def fixed_hjr(map_name, episode=None):
                actual = (Path(runner.feasibility_policy.model_path) / ('Scenario9_' + map_name) /
                          'model.HJR.2000000.torch').resolve()
                if map_name != plan['town'] or actual != hjr or digest(hjr) != plan['hjr_sha256']:
                    raise ValueError('HJR identity mismatch')
                return baseline_hjr_load(map_name, episode=2000000)
            observers.enter_context(patch.object(runner.feasibility_policy, 'load_model', fixed_hjr))
            if args.mode == 'eval':
                baseline_load = runner.scenario_policy.load_model
                def trained_cbv(map_name, episode=None):
                    value = baseline_load(map_name, episode=args.checkpoint_episode)
                    if runner.scenario_policy.continue_episode != args.checkpoint_episode:
                        raise ValueError('missing requested trained checkpoint')
                    return value
                observers.enter_context(patch.object(runner.scenario_policy, 'load_model', trained_cbv))
            runner.run()
            completed = True
    finally:
        try:
            if runner is not None:
                runner.close()
            CarlaDataProvider.clean_up()
        finally:
            audit.close(execution_completed=completed)
            counters.flush()
            write_new(output / 'status.json', dict(execution_completed=completed,
                       audit=audit.status(), telemetry_error=counters.error, counts=counters.values))
    if not audit.healthy or counters.error:
        raise RuntimeError('training telemetry invalid; review artifacts')
    print(json.dumps(dict(output=str(output), execution_completed=completed)))


if __name__ == '__main__':
    main()
