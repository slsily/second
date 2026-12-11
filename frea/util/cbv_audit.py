"""Opt-in, fail-open observation. Never reads CARLA state or controls an actor.

emit() only buffers JSON; flush() belongs at episode/run boundaries. A failed
audit is invalid, never a valid zero-event run. No filesystem work when disabled.
"""
import functools
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid
from collections import Counter

SCHEMA_VERSION = 'phase1-cbv/1'
REPO_ROOT = Path(__file__).resolve().parents[2]
_active = None


def get_audit():
    return _active


def guarded(method):
    @functools.wraps(method)
    def call(self, *args, **kwargs):
        try:
            if self.closed and method.__name__ not in ('emit', 'close', 'flush'):
                self.dropped_events += 1
                self.fail(RuntimeError('audit observer called after close: ' + method.__name__))
                return None
            return method(self, *args, **kwargs)
        except Exception as error:
            self.fail(error)
            return None
    return call


class CBVAudit:
    def __init__(self, output_root=None, max_buffer=100000, metadata=None, run_id=None, summary_only=False):
        self.summary_only = summary_only
        self.counts = Counter() if summary_only else None
        self.metadata = metadata or {}
        self.run_id = None
        self.path = None
        self.buffer = []
        self.event_seq = self.persisted_events = self.dropped_events = 0
        self.error_count = 0
        self.first_error = None
        self.closed = self.started = False
        self.contexts, self.selections = {}, {}
        self.candidate_calls = {}
        self.candidate_distances = {}
        self.candidate_call_seq = 0
        self.actor_owners = {}
        self.background, self.initialized = set(), set()
        self.max_buffer = max_buffer
        self.destroy_request_seq = 0
        self.invalidation_persisted = False
        self.invalidation_errors = []
        self.invalidation_error_count = 0
        try:
            self.run_id = uuid.uuid4().hex if run_id is None else run_id
            if (not isinstance(self.run_id, str) or not self.run_id
                    or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in self.run_id)):
                raise ValueError('invalid run_id')
            root = Path(output_root) if output_root else REPO_ROOT / 'runs' / 'cbv_audit'
            root = root.resolve()
            root.relative_to((REPO_ROOT / 'runs').resolve())
            # Also protect against an existing runs symlink escaping the repository.
            root.relative_to(REPO_ROOT)
            if max_buffer < 1:
                raise ValueError('max_buffer must be positive')
            self.path = root / self.run_id / 'events.jsonl'
            self.emit('run_start', metadata=metadata or {})
        except Exception as error:
            self.fail(error)

    @property
    def healthy(self):
        return self.error_count == 0 and self.dropped_events == 0

    def fail(self, error):
        self.error_count += 1
        if self.first_error is None:
            self.first_error = '{}: {}'.format(type(error).__name__, error)
            try:
                sys.stderr.write('CBV_AUDIT_FAILED: {}\n'.format(self.first_error))
            except Exception:
                pass
        if self.closed:
            self._persist_invalidation()

    def _persist_invalidation(self):
        """Sticky marker first, unhealthy status second; never raise into FREA.

        Marker existence is sufficient, even if its payload write was interrupted.
        If storage refuses ALL writes, only memory/stderr can report failure; an
        external run supervisor must reject that run. No local API can guarantee
        a durable state change on a completely unwritable filesystem.
        """
        if self.invalidation_persisted or self.path is None:
            return
        try:
            directory = self.path.parent.resolve()
            directory.relative_to(REPO_ROOT / 'runs')
            directory.relative_to(REPO_ROOT)
        except Exception as error:
            self._invalidation_error(error)
            return
        marker = directory / 'INVALID'
        try:
            with marker.open('x', encoding='utf-8') as stream:
                stream.write(json.dumps(dict(run_id=self.run_id, first_error=self.first_error)))
                stream.flush()
                os.fsync(stream.fileno())
            self.invalidation_persisted = True
        except FileExistsError:
            self.invalidation_persisted = True
        except Exception as error:
            self._invalidation_error(error)
        # Do not erase or replace the JSONL: preserve original evidence.
        try:
            status_path = directory / 'status.json'
            status_path.write_text(json.dumps(self.status()), encoding='utf-8')
            with status_path.open('r+b') as stream:
                stream.flush()
                os.fsync(stream.fileno())
            self.invalidation_persisted = True
        except Exception as error:
            self._invalidation_error(error)
        if not self.invalidation_persisted:
            try:
                # Independent fallback when directory creation and status writes fail.
                with self.path.open('a', encoding='utf-8') as stream:
                    stream.write('\nCBV_AUDIT_INVALID_AFTER_CLOSE\n')
                    stream.flush()
                    os.fsync(stream.fileno())
                self.invalidation_persisted = True
            except Exception as error:
                self._invalidation_error(error)
                try:
                    sys.stderr.write('CBV_AUDIT_INVALIDATION_NOT_PERSISTED\n')
                except Exception:
                    pass

    def _invalidation_error(self, error):
        self.invalidation_error_count += 1
        if len(self.invalidation_errors) < 8:
            self.invalidation_errors.append(str(error))

    def status(self):
        return dict(run_id=self.run_id, healthy=self.healthy, closed=self.closed,
                    error_count=self.error_count, first_error=self.first_error,
                    dropped_events=self.dropped_events, buffered_events=len(self.buffer),
                    persisted_events=self.persisted_events,
                    invalidation_persisted=self.invalidation_persisted,
                    invalidation_error_count=self.invalidation_error_count,
                    invalidation_errors=list(self.invalidation_errors))

    @guarded
    def emit(self, event_type, ego_id=None, **fields):
        if self.closed:
            self.dropped_events += 1
            self.fail(RuntimeError('emit attempted after audit close'))
            return
        if not self.healthy:
            self.dropped_events += 1
            return
        if self.summary_only:
            self.counts['event:' + event_type] += 1
            if event_type == 'selection_decision':
                prefix = fields['selection_mode'] + ':'
                self.counts[prefix + 'decisions'] += 1
                for key in ('original_nearest_is_controlled', 'm1_triggered', 'm1_replaced', 'no_qualified_alternative'):
                    if fields[key] is not None:
                        self.counts[prefix + key] += int(fields[key])
                count = fields['uncontrolled_alternative_count']
                self.counts[prefix + ('qualified_alternative_appearances' if count is not None else 'unknown_alternative_counts')] += count if count is not None else 1
            self.event_seq += 1
            return
        if len(self.buffer) >= self.max_buffer:
            self.dropped_events += 1
            raise BufferError('audit buffer full; run is invalid')
        record = dict(schema_version=SCHEMA_VERSION, run_id=self.run_id,
                      episode_id=None, scenario_id=None, route_id=None, data_id=None,
                      frame_id=None, sim_time=None, env_step=None, phase=None,
                      event_seq=self.event_seq, ego_id=ego_id, slot_id=None,
                      selection_id=None, candidate_id=None, candidate_distance=None,
                      candidate_call_id=None,
                      candidate_stage=None, exclusion_reason=None, is_controlled=None,
                      is_initialized=None, is_activated=None, selected_vehicle_id=None,
                      activation_attempted=None, activation_succeeded=None,
                      autopilot_command=None, autopilot_state='unknown',
                      lifecycle_event=None, destroy_requested=None, destroy_result=None,
                      event_type=event_type)
        record.update(self.contexts.get(ego_id, {}))
        record.update(fields)
        self.buffer.append(json.dumps(record, allow_nan=False, ensure_ascii=False) + '\n')
        self.event_seq += 1

    @guarded
    def bind(self, env, reset=False):
        ego_id = env.ego_vehicle.id
        old = self.contexts.get(ego_id, {})
        config = getattr(env, 'config', None)
        episode = old.get('episode_id')
        if reset or episode is None:
            episode = '{}:{}'.format(getattr(env, 'env_id', None), uuid.uuid4().hex)
        if reset:
            self.background = {key for key in self.background if key[0] != ego_id}
            self.initialized = {key for key in self.initialized if key[0] != ego_id}
        self.contexts[ego_id] = dict(
            selection_mode=getattr(env, 'cbv_selection_mode', 'baseline'),
            episode_id=episode, slot_id=getattr(env, 'env_id', None),
            scenario_id=getattr(config, 'scenario_id', None),
            route_id=getattr(config, 'route_id', None), data_id=getattr(config, 'data_id', None),
            env_step=None if reset else getattr(env, 'time_step', None),
            frame_id=None if reset else old.get('frame_id'),
            sim_time=None if reset else old.get('sim_time'),
            phase='reset' if reset else old.get('phase'))

    @guarded
    def boundary(self, ego_id, phase, frame_id=None, sim_time=None, env_step=None):
        self.contexts.setdefault(ego_id, {}).update(
            phase=phase, frame_id=frame_id, sim_time=sim_time,
            selection_id=None, candidate_call_id=None, env_step=env_step)

    @guarded
    def environment_boundary(self, env, phase):
        self.boundary(env.ego_vehicle.id, phase, env_step=getattr(env, 'time_step', None))

    @guarded
    def refresh_step(self, env):
        self.contexts.setdefault(env.ego_vehicle.id, {})['env_step'] = getattr(env, 'time_step', None)

    @guarded
    def begin_selection(self, env):
        self.bind(env)
        ego_id = env.ego_vehicle.id
        self.selections[ego_id] = self.selections.get(ego_id, 0) + 1
        self.contexts[ego_id]['selection_id'] = '{}:{}'.format(
            self.contexts[ego_id]['episode_id'], self.selections[ego_id])
        self.emit('selection_gate', ego_id, learnable=env.scenario_agent_learnable,
                  active_ids=list(env.CBVs), env_step=env.time_step,
                  gate_pass=env.scenario_agent_learnable and len(env.CBVs) < 2 and env.time_step % 2 == 0)

    def _membership(self, provider, ego_id, actor_id):
        registry = provider.scenario_actors
        owners = [key for key, groups in registry.items()
                  if any(actor_id in groups.get(kind, {}) for kind in ('BVs', 'CBVs', 'CBVs_reach_goal'))]
        controlled = [key for key, groups in registry.items() if actor_id in groups.get('CBVs', {})]
        return dict(owner_ego_ids=owners, controlled_ego_ids=controlled,
                    controlled_slot_ids=[self.contexts.get(key, {}).get('slot_id') for key in controlled],
                    is_controlled=ego_id in controlled, controlled_other_slot=any(key != ego_id for key in controlled),
                    is_initialized=((ego_id, actor_id) in self.initialized
                                    if (ego_id, actor_id) in self.background else None))

    @guarded
    def candidate(self, provider, ego_id, actor_id, stage, **fields):
        if stage == 'distance_filtered':
            self.candidate_distances.setdefault(ego_id, {})[actor_id] = fields['candidate_distance']
        if self.summary_only:
            return
        self.emit('candidate', ego_id, candidate_id=actor_id, candidate_stage=stage,
                  **dict(self._membership(provider, ego_id, actor_id), **fields))

    @guarded
    def pool(self, provider, ego_id, ids, stage):
        if stage == 'raw_candidates':
            self.candidate_distances[ego_id] = {}
        if self.summary_only:
            return
        ids = list(ids)
        if stage == 'raw_candidates':
            self.candidate_calls[ego_id] = self.candidate_calls.get(ego_id, 0) + 1
            self.candidate_call_seq += 1
            self.contexts.setdefault(ego_id, {})['candidate_call_id'] = '{}:candidate:{}'.format(
                self.run_id, self.candidate_call_seq)
        self.emit('candidate_pool', ego_id, candidate_stage=stage,
                  candidate_order=ids, candidate_count_at_stage=len(ids))
        for actor_id in ids:
            self.candidate(provider, ego_id, actor_id, stage)

    @guarded
    def count_alternatives(self, ego_id, ids, controlled, radius):
        distances = self.candidate_distances.get(ego_id, {})
        if any(actor_id not in distances for actor_id in ids):
            return None
        return sum(actor_id not in controlled and distances[actor_id] < radius for actor_id in ids)

    @guarded
    def registration(self, provider, ego_id, actor_id, before=False):
        fields = self._membership(provider, ego_id, actor_id)
        self.actor_owners[actor_id] = fields['owner_ego_ids'][:]
        self.emit('lifecycle', ego_id, candidate_id=actor_id, lifecycle_event=(
            'registration_before' if before else 'cbv_registered'),
            duplicate_registration=(bool(fields['controlled_ego_ids']) if before
                                    else len(fields['controlled_ego_ids']) > 1), **fields)

    @guarded
    def exit_flags(self, env, info):
        self.refresh_step(env)
        self.emit('exit_flags', env.ego_vehicle.id, terminated=dict(info['CBVs_terminated']),
                  truncated=dict(info['CBVs_truncated']))

    @guarded
    def before_update(self, manager, timestamp, env_step=None):
        self.boundary(manager.ego_vehicle.id, 'before_tick',
                      frame_id=timestamp.frame, sim_time=timestamp.elapsed_seconds, env_step=env_step)

    @guarded
    def cleanup_complete(self, env):
        self.refresh_step(env)
        self.emit('cleanup_complete', env.ego_vehicle.id, self_controlled_ids=list(env.CBVs),
                  sensor_ids=list(env.CBVs_collision_sensor), nearby_ids=list(env.CBVs_nearby_vehicles))

    @guarded
    def cleanup_identity(self, env):
        if env.ego_vehicle is not None:
            self.refresh_step(env)
        return env.ego_vehicle.id if env.ego_vehicle is not None else None

    @guarded
    def destroy_requested(self, actor_id):
        owners = self.actor_owners.get(actor_id, [])
        request_id = self._destroy_request_id()
        self.emit('lifecycle', owners[0] if len(owners) == 1 else None,
                  candidate_id=actor_id, lifecycle_event='destroy_requested',
                  destroy_requested=True, owner_ego_ids=owners, request_kind='single',
                  destroy_request_id=request_id)
        return request_id

    @guarded
    def destroy_returned(self, actor_id, result, request_id=None):
        responses = None if result is None else [dict(
            actor_id=getattr(item, 'actor_id', None), error=getattr(item, 'error', None)) for item in result]
        owners = self.actor_owners.get(actor_id, [])
        self.emit('lifecycle', owners[0] if len(owners) == 1 else None,
                  candidate_id=actor_id, lifecycle_event='destroy_returned', owner_ego_ids=owners,
                  destroy_requested=True, destroy_result=responses,
                  request_kind='single', destroy_request_id=request_id,
                  destroy_result_source='client.apply_batch return; not actor state')

    def _destroy_request_id(self):
        self.destroy_request_seq += 1
        return '{}:destroy:{}'.format(self.run_id, self.destroy_request_seq)

    @guarded
    def batch_destroy_requested(self, actor_ids, source):
        request_id = self._destroy_request_id()
        actor_contexts = []
        for actor_id in actor_ids:
            owners = self.actor_owners.get(actor_id, [])
            actor_contexts.append(dict(candidate_id=actor_id, owner_ego_ids=list(owners),
                                       episodes=[dict(ego_id=ego, **self.contexts.get(ego, {})) for ego in owners]))
        self.emit('lifecycle', lifecycle_event='destroy_batch_requested', destroy_requested=True,
                  request_kind='batch', destroy_request_id=request_id, actor_ids=list(actor_ids),
                  actor_count=len(actor_ids), actor_contexts=actor_contexts, command_source=source)
        return request_id

    @guarded
    def batch_destroy_returned(self, request_id, result):
        responses = None if result is None else [dict(actor_id=getattr(item, 'actor_id', None),
                                                    error=getattr(item, 'error', None)) for item in result]
        self.emit('lifecycle', lifecycle_event='destroy_batch_returned', request_kind='batch',
                  destroy_request_id=request_id, destroy_result=responses)

    @guarded
    def batch_destroy_exception(self, request_id, error):
        self.emit('lifecycle', lifecycle_event='destroy_batch_exception', request_kind='batch',
                  destroy_request_id=request_id, api_exception=str(error))

    @guarded
    def actor_retired(self, actor_id):
        self.actor_owners.pop(actor_id, None)
        self.background = {key for key in self.background if key[1] != actor_id}
        self.initialized = {key for key in self.initialized if key[1] != actor_id}

    def _release_episode_state(self):
        for mapping in (self.contexts, self.selections, self.candidate_calls, self.actor_owners,
                        self.candidate_distances):
            mapping.clear()
        self.background.clear()
        self.initialized.clear()

    @guarded
    def episode_end(self, source):
        self.emit('episode_end', episodes=[dict(ego_id=ego, **ctx) for ego, ctx in self.contexts.items()],
                  command_source=source)
        # This boundary is AFTER the original provider clears ALL episode actors.
        self._release_episode_state()
        self.flush()

    @guarded
    def spawned(self, ego_id, actors):
        for actor in actors:
            self.background.add((ego_id, actor.id))
            self.actor_owners[actor.id] = [ego_id]
            self.emit('lifecycle', ego_id, candidate_id=actor.id,
                      lifecycle_event='spawned_unactivated', is_initialized=False)

    @guarded
    def background_activated(self, ego_id, actor_id):
        self.initialized.add((ego_id, actor_id))
        self.emit('lifecycle', ego_id, candidate_id=actor_id,
                  lifecycle_event='autopilot_command', autopilot_command=True,
                  autopilot_state='commanded_on', is_initialized=True,
                  command_source='RouteScenario.activate_background_actors')

    def _write(self, text):
        if not self.started:
            # Re-resolve at the actual write boundary to reject redirected paths.
            self.path.parent.resolve().relative_to(REPO_ROOT / 'runs')
            self.path.parent.resolve().relative_to(REPO_ROOT)
            self.path.parent.mkdir(parents=True, exist_ok=False)
            self.started = True
        with self.path.open('a', encoding='utf-8', newline='\n') as stream:
            stream.write(text)
            stream.flush()

    @guarded
    def flush(self):
        if self.summary_only:
            if self.path is None:
                return
            directory = self.path.parent.resolve()
            directory.relative_to(REPO_ROOT / 'runs')
            directory.relative_to(REPO_ROOT)
            directory.mkdir(parents=True, exist_ok=True)
            temporary = directory / 'aggregate.pending'
            temporary.write_text(json.dumps(dict(run_id=self.run_id, summary_only=True,
                                                 healthy=self.healthy, metadata=self.metadata,
                                                 counts=dict(self.counts))), encoding='utf-8')
            os.replace(str(temporary), str(directory / 'aggregate.json'))
            return
        if not self.healthy or not self.buffer:
            return
        self._write(''.join(self.buffer))
        self.persisted_events += len(self.buffer)
        self.buffer.clear()

    @guarded
    def close(self, execution_completed=None):
        if self.closed:
            if not self.healthy:
                self._persist_invalidation()
            return
        self.emit('run_end', expected_events=self.event_seq + 1, audit_status=self.status(),
                  execution_completed=execution_completed)
        self.flush()
        self.closed = True
        self._release_episode_state()
        # Best effort status even if event output failed; in-memory status remains authoritative.
        if self.path is not None:
            self.path.parent.resolve().relative_to(REPO_ROOT / 'runs')
            self.path.parent.resolve().relative_to(REPO_ROOT)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            (self.path.parent / 'status.json').write_text(
                json.dumps(self.status(), ensure_ascii=False), encoding='utf-8')


def configure(cbv_audit_enabled=False, **kwargs):
    """Explicit process-level session. Disabled mode performs no I/O or ID allocation."""
    global _active
    _active = CBVAudit(**kwargs) if cbv_audit_enabled else None
    return _active


def code_metadata():
    """Only called on explicit enable, outside the simulator's decision path."""
    try:
        def git(*args):
            return subprocess.check_output(['git', '--no-optional-locks', *args],
                                           cwd=str(REPO_ROOT), encoding='utf-8').strip()
        return dict(code_sha=git('rev-parse', 'HEAD'), tree_sha=git('rev-parse', 'HEAD^{tree}'),
                    worktree_status=git('status', '--porcelain=v1', '-uall'))
    except Exception as error:
        return dict(code_sha=None, version_error=str(error))


def validate_log(path):
    """Offline completeness check. Raises ValueError for partial/failed runs."""
    with Path(path).open(encoding='utf-8') as stream:
        records = [json.loads(line) for line in stream]
    if not records or records[0]['event_type'] != 'run_start' or records[-1]['event_type'] != 'run_end':
        raise ValueError('missing run boundaries')
    run_id = records[0]['run_id']
    for index, record in enumerate(records):
        required = {'run_id', 'episode_id', 'event_seq', 'event_type', 'ego_id', 'slot_id',
                    'candidate_id', 'candidate_stage', 'activation_succeeded', 'destroy_result'}
        if not required.issubset(record):
            raise ValueError('missing common fields')
        if record['event_seq'] != index or record['run_id'] != run_id or record['schema_version'] != SCHEMA_VERSION:
            raise ValueError('sequence/run/schema mismatch')
        if record['event_type'] == 'candidate_pool':
            if len(record['candidate_order']) != record['candidate_count_at_stage']:
                raise ValueError('pool count mismatch')
    if records[-1]['expected_events'] != len(records) or not records[-1]['audit_status']['healthy']:
        raise ValueError('incomplete audit')
    status_path = Path(path).with_name('status.json')
    if not status_path.is_file():
        raise ValueError('missing final audit status')
    if Path(path).with_name('INVALID').exists():
        raise ValueError('persistent audit invalidation marker')
    status = json.loads(status_path.read_text(encoding='utf-8'))
    if (status['run_id'] != run_id or not status['healthy'] or not status['closed']
            or status['persisted_events'] != len(records) or status['buffered_events'] != 0):
        raise ValueError('failed or inconsistent final status')
    calls = {}
    for record in records:
        if record['event_type'] in ('candidate', 'candidate_pool'):
            calls.setdefault((record['ego_id'], record['candidate_call_id']), []).append(record)
    for group in calls.values():
        pools = {r['candidate_stage']: r for r in group if r['event_type'] == 'candidate_pool'}
        if 'raw_candidates' not in pools or 'control_state_checked' not in pools:
            raise ValueError('unfinished candidate call')
        expected = pools['raw_candidates']['candidate_order']
        if len(expected) != len(set(expected)):
            raise ValueError('duplicate pool identity')
        excluded = {r['candidate_id'] for r in group if r['candidate_stage'] == 'base_exclusions'}
        expected = [actor for actor in expected if actor not in excluded]
        for stage in ('distance_filtered', 'road_filtered', 'interaction_filtered', 'stuck_filtered'):
            rows = [r for r in group if r['event_type'] == 'candidate' and r['candidate_stage'] == stage]
            if [r['candidate_id'] for r in rows] != expected:
                raise ValueError('funnel input/order mismatch: ' + stage)
            if any(r.get('stage_result') not in ('passed', 'excluded') for r in rows):
                raise ValueError('unknown funnel result')
            expected = [r['candidate_id'] for r in rows if r['stage_result'] == 'passed']
        if expected != pools['control_state_checked']['candidate_order']:
            raise ValueError('funnel final pool mismatch')
    return records
