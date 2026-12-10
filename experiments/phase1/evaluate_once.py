"""Single Expert/FPPO/HJR smoke episode using the original CarlaRunner.eval loop.

    python -B experiments/phase1/evaluate_once.py --manifest <supervisor manifest>

No CARLA imports at module import time. Only the supervisor owns success markers.
"""
import argparse
import os
from pathlib import Path
import sys
import traceback
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from experiments.phase1.run_contract import (ROOT, check_identity, digest, inside_runs,
    json_read, message, rss_bytes)


class InitializationTimeoutMixin:
    """Dedicated smoke entry only; preserve the baseline deadline after setup."""
    def _init_world(self, town):
        self.client.set_timeout(120.0)
        try:
            return super()._init_world(town)
        finally:
            self.client.set_timeout(15.0)


def selection(plan):
    return {key: plan[key] for key in ('town', 'scenario_id', 'route_id', 'data_id')}


def exact_configs(grouped, plan):
    chosen = [config for town, configs in grouped.items() if town == plan['town']
              for config in configs if all(getattr(config, key, None) == plan[key]
                                           for key in ('town', 'scenario_id', 'route_id', 'data_id'))]
    if len(chosen) != 1:
        raise ValueError('expected exactly one matching Town/Scenario/Route/data_id; got {}'.format(len(chosen)))
    return {plan['town']: chosen}


def bounded_eval(runner, loader, original_eval, plan, state, phase):
    """Wrap job boundaries; delegate every action/selection/evaluation to FREA."""
    exact_configs({plan['town']: loader.constant_config_lists}, plan)
    if len(loader.constant_config_lists) != 1:
        raise ValueError('data loader contains more than one configuration')
    if getattr(runner.scenario_policy, 'continue_episode', 0) <= 0:
        raise ValueError('missing trained CBV checkpoint; refuse random fallback')
    env = runner.env
    reset, step, clean = env.reset, env.step, env.clean_up

    def reset_once(configs):
        if state['started']:
            raise ValueError('second episode reset refused')
        exact_configs({plan['town']: configs}, plan)
        if len(configs) != 1:
            raise ValueError('reset requires one configuration')
        state['started'] += 1
        result = reset(configs)
        phase('reset_after')
        phase('episode')
        return result

    def step_once(*args, **kwargs):
        if state['steps'] >= plan['max_steps']:
            raise RuntimeError('original environment exceeded requested step limit')
        value = step(*args, **kwargs)
        state['steps'] += 1
        return value

    def cleanup_once():
        # Original eval calls cleanup only after all_scenario_done returned true.
        completed = env.all_scenario_done()
        phase('episode_end')
        phase('cleanup')
        value = clean()
        state['cleaned'] = True
        if completed:
            state['episodes'] += 1
        phase('flush_after')  # original VectorWrapper cleanup includes audit flush
        return value

    with patch.object(env, 'reset', reset_once), patch.object(env, 'step', step_once), \
            patch.object(env, 'clean_up', cleanup_once):
        return original_eval(loader)


def execute(manifest, directory):
    """All final checks happen after synchronous producers and cleanup have stopped."""
    check_identity(manifest)
    if manifest['profile'] != 'carla-smoke':
        raise ValueError('real evaluation requires carla-smoke profile')
    plan, run_id = manifest['plan'], manifest['run_id']
    if (plan['agent_cfg'] != 'expert.yaml' or plan['scenario_cfg'] != 'fppo_adv_eval.yaml'
            or plan['feasibility_cfg'] != 'HJR.yaml' or plan['expected_episodes'] != 1):
        raise ValueError('minimal entry supports Expert + fppo_adv_eval + HJR only')
    state = dict(episodes=0, started=0, steps=0, cleaned=False)
    audit, runner, provider = None, None, None
    completed = False
    errors, loaded_models, runtime = [], {}, {}
    evaluation_artifacts = []

    def phase(label):
        message('phase', run_id=run_id, phase=label, child_rss_at_emit_bytes=rss_bytes(os.getpid()))

    phase('initialization')
    try:
        import torch
        import frea.carla_runner as runner_module
        from frea.util.run_util import load_config
        from frea.util.torch_util import set_seed, set_torch_variable
        from frea.util.cbv_audit import configure
        from frea.scenario.scenario_manager.carla_data_provider import CarlaDataProvider
        provider = CarlaDataProvider
        import numpy
        runtime.update(python=sys.version, torch=torch.__version__, numpy=numpy.__version__,
                       provider_seed_initial=provider._random_seed,
                       map_initialization_rpc_timeout_seconds=120.0, normal_rpc_timeout_seconds=15.0,
                       traffic_manager_seed_controlled=False, frame_skip=1, fixed_delta_seconds=0.1)
        args = dict(ROOT_DIR=str(ROOT), output_dir=str(directory / 'evaluation'),
                    CBV_selection='rule-based', auto_ego=False, viz_route=False, mode='eval',
                    eval_mode='analysis', eval_obj='cbv', pretrain_ego='expert', pretrain_cbv='standard',
                    seed=plan['seed'], threads=plan.get('threads', 4), device=plan.get('device', 'cuda:0'),
                    num_scenario=1, save_video=False, spectator=False, frame_skip=1,
                    port=plan.get('port', 2000), tm_port=plan.get('tm_port', 8000), fixed_delta_seconds=0.1)
        set_torch_variable(args['device'])
        torch.set_num_threads(args['threads'])
        set_seed(args['seed'])
        paths = [ROOT / 'frea/agent/config' / plan['agent_cfg'],
                 ROOT / 'frea/scenario/config' / plan['scenario_cfg'],
                 ROOT / 'frea/feasibility/config' / plan['feasibility_cfg']]
        for path in paths:
            if str(path.resolve()) not in manifest['inputs']:
                raise ValueError('config not in manifest: ' + str(path))
        agent, scenario, feasibility = [load_config(str(p)) for p in paths]
        # Require the actual route resources used by the baseline parser in provenance.
        resources = [ROOT / scenario['scenario_type_dir'] / scenario['scenario_type'],
                     ROOT / scenario['route_dir'] / ('scenario_%02d_routes/scenario_%02d_route_%02d.xml' %
                         (plan['scenario_id'], plan['scenario_id'], plan['route_id'])),
                     ROOT / scenario['route_dir'] / ('scenarios/scenario_%02d.json' % plan['scenario_id'])]
        for path in resources:
            if str(path.resolve()) not in manifest['inputs']:
                raise ValueError('route resource not in manifest: ' + str(path))
        for config in (agent, scenario, feasibility):
            config.update(args)
        scenario.update(scenario_id=plan['scenario_id'], route_id=plan['route_id'])
        baseline_parse = runner_module.scenario_parse

        def parse_one(config, logger):
            return exact_configs(baseline_parse(config, logger), plan)

        baseline_load = torch.load

        def load_identified(source, *positional, **keywords):
            path = Path(source if isinstance(source, (str, os.PathLike)) else source.name).resolve()
            expected = manifest['inputs'].get(str(path))
            if expected is None or digest(path) != expected:
                raise ValueError('checkpoint not declared or changed: ' + str(path))
            loaded_models[str(path)] = expected
            return baseline_load(source, *positional, **keywords)

        class OnceRunner(InitializationTimeoutMixin, runner_module.CarlaRunner):
            def eval(self, loader):
                return bounded_eval(self, loader, super().eval, plan, state, phase)

        audit = configure(plan['audit_enabled'], output_root=directory / 'audit', run_id=run_id,
                          metadata=dict(code=manifest['code'], inputs=manifest['inputs'], selection=selection(plan)))
        # Scope wrappers to this dedicated child; all underlying loads/loops remain FREA's.
        with patch.object(runner_module, 'scenario_parse', parse_one), patch.object(torch, 'load', load_identified):
            runner = OnceRunner(agent, scenario, feasibility)
            # Baseline checks len(running_record) BEFORE appending this step's
            # record. Threshold N-1 therefore caps actual env.step calls at N.
            runner.env_params['max_episode_step'] = plan['max_steps'] - 1
            runner.run()
        completed = state['episodes'] == 1 and 0 < state['steps'] <= plan['max_steps']
        if not completed or len(loaded_models) < 2:
            raise RuntimeError('episode/checkpoint execution evidence incomplete')
        if set(runner.logger.eval_records[plan['town']]) != {plan['data_id']}:
            raise RuntimeError('evaluation records do not contain exactly the requested data_id')
        for filename in (runner.logger.result_file[plan['town']], runner.logger.record_file[plan['town']]):
            artifact = Path(filename).resolve()
            evaluation_artifacts.append(artifact.relative_to(directory).as_posix())
            if not artifact.is_file():
                raise RuntimeError('missing evaluation artifact: ' + str(artifact))
    except BaseException as exc:
        errors.append('{}: {}'.format(type(exc).__name__, exc))
        traceback.print_exc()
    finally:
        phase('cleanup')
        try:
            if runner is not None and not state['cleaned']:
                runner.close()
        except BaseException as exc:
            errors.append('environment cleanup: ' + str(exc))
            traceback.print_exc()
        try:
            if provider is not None:
                provider.clean_up()
            phase('global_cleanup_after')
        except BaseException as exc:
            errors.append('cleanup: ' + str(exc))
            traceback.print_exc()
        if audit is not None:
            audit.close(execution_completed=completed and not errors)
        # No FREA calls or audit producers follow this point. Final snapshot is
        # authoritative even if all post-close persistent invalidation writes failed.
        final_audit = audit.status() if audit is not None else None
        if plan['audit_enabled'] and (not final_audit or not final_audit['healthy']
                                      or not final_audit['closed']):
            errors.append('final in-memory audit invalid')
        try:
            check_identity(manifest)
        except Exception as exc:
            errors.append('final identity: ' + str(exc))
    message('terminal', run_id=run_id, execution_completed=completed and not errors,
            episodes=state['episodes'], steps=state['steps'], audit_enabled=plan['audit_enabled'],
            audit=final_audit, errors=errors, loaded_models=loaded_models,
            runtime=runtime,
            evaluation_artifacts=evaluation_artifacts,
            code=manifest['code'], input_identity=manifest['inputs'], selection=selection(plan))
    return 0 if completed and not errors else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, required=True)
    args = parser.parse_args()
    path = inside_runs(args.manifest)
    return execute(json_read(path), path.parent)


if __name__ == '__main__':
    sys.exit(main())
