"""External adapters for S1; no candidate/selection/lifecycle algorithm lives here.

Load entire repository modules with importlib, never extract/copy function bodies.
Only unused imports, CARLA objects and construction/I/O boundaries are replaced.
NumPy and six are real dependencies. Import substitutions are scoped and restored.
Run from repo root: python -B -m unittest discover -s tests/cbv_audit -v
"""
from contextlib import contextmanager
import importlib.util
import inspect
import math
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]


def unavailable(*args, **kwargs):
    """Fail closed if a test accidentally reaches an unsupported dependency."""
    raise AssertionError("S1 reached an unimplemented external dependency")


class Vector:
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = x, y, z

    def __sub__(self, other):
        return Vector(self.x - other.x, self.y - other.y, self.z - other.z)

    def distance(self, other):
        d = self - other
        return math.sqrt(d.x ** 2 + d.y ** 2 + d.z ** 2)

    def get_vector_angle(self, other):
        norm = self.distance(Vector()) * other.distance(Vector())
        if norm == 0:
            raise AssertionError("Zero vector angle is undefined in this fixture")
        dot = self.x * other.x + self.y * other.y + self.z * other.z
        return math.acos(max(-1.0, min(1.0, dot / norm)))


class Rotation:
    def __init__(self, yaw=0.0):
        self.yaw, self.pitch, self.roll = yaw, 0.0, 0.0

    def get_forward_vector(self):
        return Vector(math.cos(math.radians(self.yaw)), math.sin(math.radians(self.yaw)))


class Actor:
    def __init__(self, actor_id, x, events, y=0.0, z=0.0, yaw=0.0, lane=1):
        self.id, self.events = actor_id, events
        self.transform = SimpleNamespace(location=Vector(x, y, z), rotation=Rotation(yaw))
        self.bounding_box = SimpleNamespace(extent=Vector(2.0, 1.0, 1.0))
        self.lane, self.junction = lane, False
        self.is_alive = True
        self.last_autopilot_command = None  # A command, NOT a real TM state observation.

    def get_location(self):
        return self.transform.location

    def get_transform(self):
        return self.transform

    def get_velocity(self):
        return Vector()

    def set_autopilot(self, enabled, tm_port):
        self.last_autopilot_command = enabled
        self.events.append(("autopilot", self.id, enabled, tm_port))

    def apply_control(self, control):
        self.events.append(("apply_control", self.id, control))


class Sensor:
    def __init__(self, actor_id, events):
        self.actor_id, self.events, self.is_alive = actor_id, events, True

    def listen(self, callback):
        self.callback = callback

    def stop(self):
        self.events.append(("sensor_stop", self.actor_id))

    def destroy(self):
        self.events.append(("sensor_destroy", self.actor_id))
        self.is_alive = False


class World:
    """In-memory I/O recorder; never opens a socket or launches a simulator."""
    def __init__(self, events):
        self.events = events

    def spawn_actor(self, blueprint, transform, attach_to):
        self.events.append(("sensor_spawn", attach_to.id))
        return Sensor(attach_to.id, self.events)

    def get_settings(self):
        return SimpleNamespace()

    def apply_settings(self, settings):
        self.events.append(("world_settings",))

    def tick(self):
        self.events.append(("world_tick",))


class Client:
    def __init__(self, events):
        self.events = events

    def apply_batch(self, commands):
        for command in commands:
            actor = command.actor
            self.events.append(("actor_destroy", actor.id))
            actor.is_alive = False


class RoadMap:
    def __init__(self, provider):
        self.provider = provider

    def get_waypoint(self, location, project_to_road=True):
        actor = next(a for a in self.provider.get_actors().values()
                     if a.transform.location is location)
        return SimpleNamespace(lane_id=actor.lane, is_junction=actor.junction, road_id=1)


def module(name, **attributes):
    result = ModuleType(name)
    result.__dict__.update(attributes)
    return result


@contextmanager
def baseline_modules():
    """Import actual files in a temporary module namespace, without package side effects."""
    imports = {}

    def stub(name, **attrs):
        imports[name] = module(name, **attrs)

    # Empty package shells avoid training/registry side effects in __init__.py.
    for name in ("frea", "frea.gym_carla", "frea.gym_carla.envs", "frea.scenario",
                 "frea.scenario.tools", "frea.scenario.scenario_manager",
                 "frea.scenario.scenario_definition", "frea.agent",
                 "frea.agent.agent_utils", "frea.util", "matplotlib", "skimage"):
        stub(name, __path__=[])
    stub("carla", Client=unavailable, Location=Vector, Vector3D=Vector,
         Transform=lambda: SimpleNamespace(), VehicleControl=lambda **kw: SimpleNamespace(**kw),
         command=SimpleNamespace(DestroyActor=lambda actor: SimpleNamespace(actor=actor)))
    stub("torch")
    stub("rdp", rdp=unavailable)
    stub("distance3d", gjk=SimpleNamespace(), colliders=SimpleNamespace())
    stub("pygame")
    stub("cv2")
    stub("matplotlib.path", Path=unavailable)
    stub("skimage.transform", resize=unavailable)
    stub("gym", Env=object)
    stub("frea.util.torch_util", CUDA=unavailable, CPU=unavailable)
    stub("frea.scenario.tools.scenario_utils", compute_box2origin=unavailable,
         get_valid_spawn_points=unavailable, convert_transform_to_location=unavailable,
         calculate_distance_transforms=unavailable)
    stub("frea.scenario.tools.scenario_operation", ScenarioOperation=unavailable)
    stub("frea.scenario.scenario_definition.basic_scenario", BasicScenario=object)
    stub("frea.scenario.tools.route_manipulation", interpolate_trajectory=unavailable)
    stub("frea.scenario.scenario_definition.atomic_criteria", **{
        name: unavailable for name in (
            "Status", "CollisionTest", "DrivenDistanceTest", "AverageVelocityTest",
            "OffRoadTest", "KeepLaneTest", "InRouteTest", "RouteCompletionTest",
            "StuckDetectorTest", "RunningRedLightTest", "RunningStopTest")})
    stub("frea.agent.agent_utils.explainability_utils", get_masked_viz_3rd_person=unavailable)
    stub("frea.agent.agent_utils.visualization", draw_route=unavailable)
    stub("frea.gym_carla.envs.route_planner", RoutePlanner=unavailable)

    loaded = {}
    files = {
        "audit": "frea/util/cbv_audit.py",
        "provider": "frea/scenario/scenario_manager/carla_data_provider.py",
        "misc": "frea/gym_carla/envs/misc.py",
        "utils": "frea/gym_carla/envs/utils.py",
        "timer": "frea/scenario/scenario_manager/timer.py",
        "adv": "frea/scenario/scenario_definition/adv_behavior_scenario.py",
        "route": "frea/scenario/scenario_definition/route_scenario.py",
        "manager": "frea/scenario/scenario_manager/scenario_manager.py",
        "env": "frea/gym_carla/envs/carla_env.py",
    }
    # Restore only names we replace. Restoring a snapshot of ALL sys.modules would
    # evict lazily imported NumPy extension modules and make later imports unsafe.
    names = set(imports) | {path[:-3].replace("/", ".") for path in files.values()}
    missing = object()
    previous = {name: sys.modules.get(name, missing) for name in names}
    try:
        sys.modules.update(imports)
        for key, relative in files.items():
            name = relative[:-3].replace("/", ".")
            spec = importlib.util.spec_from_file_location(name, ROOT / relative)
            obj = importlib.util.module_from_spec(spec)
            sys.modules[name] = obj
            spec.loader.exec_module(obj)
            loaded[key] = obj
        yield SimpleNamespace(**loaded)
    finally:
        for name, original in previous.items():
            if original is missing:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = original


class Fixture:
    """Prepare external state; production methods perform all tested transitions."""
    def __init__(self, modules):
        self.m, self.events = modules, []
        self.p = modules.provider.CarlaDataProvider
        self.world = World(self.events)
        self.p._world = self.world
        self.p._client = Client(self.events)
        self.p._map = RoadMap(self.p)
        self.p._blueprint_library = SimpleNamespace(find=lambda name: name)
        self.ego = self.actor(1, 0)
        self.p.set_ego_vehicle_route(self.ego, [])
        self.goal = SimpleNamespace(lane_id=1, is_junction=False,
                                    transform=SimpleNamespace(location=Vector(30)))

    def actor(self, actor_id, x, **kwargs):
        actor = Actor(actor_id, x, self.events, **kwargs)
        self.p._carla_actor_pool[actor.id] = actor
        self.p.register_actor(actor)
        self.p._actor_location_map[actor] = actor.get_location()
        self.p._actor_transform_map[actor] = actor.get_transform()
        return actor

    def environment(self):
        # Bypass heavy constructor only; all methods under test remain the real class methods.
        env = self.m.env.CarlaEnv.__new__(self.m.env.CarlaEnv)
        env.ego_vehicle, env.ego_length = self.ego, 4.0
        env.world, env.goal_waypoint = self.world, self.goal
        env.search_radius, env.CBVs_select_method = 25, "rule-based"
        env.scenario_agent_learnable, env.time_step = True, 0
        env.CBVs, env.CBVs_nearby_vehicles = {}, {}
        env.CBVs_collision, env.CBVs_collision_sensor = {}, {}
        env.scenario_manager = self.m.manager.ScenarioManager({}, SimpleNamespace())
        env.scenario_manager.route_scenario = SimpleNamespace()
        env.scenario_manager.running = True
        return env

    def candidates(self):
        return self.m.utils.get_CBV_candidates(self.ego, self.goal, 25, 4.0)


def assert_source(test, function, relative):
    """Verify the executed function's code object belongs to the repository file."""
    actual = Path(inspect.getsourcefile(function)).resolve()
    test.assertEqual(actual, (ROOT / relative).resolve())
    test.assertEqual(Path(function.__code__.co_filename).resolve(), actual)
