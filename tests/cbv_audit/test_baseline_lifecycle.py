"""Cases 5–7: execute original reset/activation/control/cleanup with external I/O stubs."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from stubs import Fixture, assert_source, baseline_modules


class BaselineLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.m = self.enterContext(baseline_modules())
        self.f = Fixture(self.m)

    def controlled(self):
        actor = self.f.actor(2, 5)
        self.f.p.set_scenario_actors(self.f.ego, [actor])
        env = self.f.environment()
        env.CBVs_selection()
        return env, actor

    def test_source_provenance(self):
        for name in ("reset", "register_CBV_sensor", "_get_CBVs_terminated",
                     "_get_CBVs_truncated", "_remove_and_clean_CBV", "_remove_CBV_sensor"):
            assert_source(self, getattr(self.m.env.CarlaEnv, name),
                          "frea/gym_carla/envs/carla_env.py")
        for name in ("initialize_actors", "activate_background_actors"):
            assert_source(self, getattr(self.m.route.RouteScenario, name),
                          "frea/scenario/scenario_definition/route_scenario.py")
        assert_source(self, self.m.manager.ScenarioManager.get_update,
                      "frea/scenario/scenario_manager/scenario_manager.py")
        assert_source(self, self.m.adv.AdvBehaviorSingle.update_behavior,
                      "frea/scenario/scenario_definition/adv_behavior_scenario.py")

    def test_reset_selection_then_background_activation_reenables_autopilot(self):
        """Case 5: real reset -> initialization -> select; real get_update later emits True.

        Map/route/sensor construction and observation return are I/O boundaries replaced
        here. No replacement of reset, initialize_actors, selection or activation logic.
        The sequence is confirmed; actual CARLA control arbitration remains untested.
        """
        a = self.f.actor(2, 5)
        env = self.f.environment()
        route = self.m.route.RouteScenario.__new__(self.m.route.RouteScenario)
        route.ego_vehicle, route.unactivated_actors = self.f.ego, []
        route.logger = SimpleNamespace(log=lambda *args, **kw: None)
        route.get_location_nearby_spawn_points = lambda: (1, [a.get_transform()])
        env.scenario_manager.route_scenario = route
        adv = self.m.adv.AdvBehaviorSingle.__new__(self.m.adv.AdvBehaviorSingle)
        adv.ego_vehicle, adv.signalized_junction = self.f.ego, False
        adv.acc_max, adv.steering_max = 3.0, 0.3
        env.scenario_manager.scenario_instance = adv
        env.max_waypt, env.global_route_waypoints = 1, []
        env.reset_step, env.birdeye_render, env.warm_up_steps = 0, None, 0
        planner = SimpleNamespace(run_step=lambda: ([], self.f.goal, False))
        with patch.object(env, "_create_sensors"), patch.object(env, "_create_scenario"), \
                patch.object(env, "_attach_sensor"), patch.object(env, "_get_obs", return_value={}), \
                patch.object(env, "_get_info", return_value={}), \
                patch.object(self.m.env, "RoutePlanner", return_value=planner), \
                patch.object(self.f.p, "request_new_batch_actors", return_value=[a]) as spawn:
            env.reset(SimpleNamespace(), 0)
        self.assertIs(spawn.call_args.kwargs["autopilot"], False)
        self.assertEqual(env.time_step, 0)
        self.assertEqual(route.unactivated_actors, [a])
        self.assertEqual(env.CBVs, {a.id: a})
        self.assertEqual(a.last_autopilot_command, False)
        self.assertNotIn(("world_tick",), self.f.events)
        timestamp = SimpleNamespace(frame=1, elapsed_seconds=0.1, delta_seconds=0.1)
        env.scenario_manager.get_update(timestamp, {a.id: [0.5, 0.0]})
        self.assertEqual(route.unactivated_actors, [])
        self.assertIn(a.id, env.CBVs)
        self.assertIn(a.id, self.f.p.get_CBVs_by_ego(self.f.ego))
        self.assertEqual([event[0] for event in self.f.events],
                         ["autopilot", "sensor_spawn", "world_settings", "apply_control", "autopilot"])
        self.assertEqual([e[2] for e in self.f.events if e[0] == "autopilot"], [False, True])
        self.assertEqual(a.last_autopilot_command, True)

    def test_background_activation_strict_50m_and_not_repeated(self):
        """Boundary control for case 5: equality does not activate, inside activates once."""
        at, inside = self.f.actor(2, 50), self.f.actor(3, 49.999)
        route = self.m.route.RouteScenario.__new__(self.m.route.RouteScenario)
        route.ego_vehicle = self.f.ego
        route.unactivated_actors = [at, inside]
        route.activate_background_actors()
        route.activate_background_actors()
        self.assertEqual(route.unactivated_actors, [at])
        self.assertEqual(self.f.events, [("autopilot", inside.id, True, 8000)])

    def test_simultaneous_collision_and_truncation_releases_without_actor_destroy(self):
        """Case 6: genuine flag methods report both True when collision+scenario stop.

        Source env:703 processes truncated first; sensor cleaned once, vehicle restored
        to BV; terminated branch then finds no CBV. This is not a CARLA leak proof.
        """
        env, a = self.controlled()
        sensor = env.CBVs_collision_sensor[a.id]
        env.CBVs_collision[a.id] = {"other_actor_id": self.f.ego.id}
        env.scenario_manager.running = False
        info = {"CBVs_terminated": env._get_CBVs_terminated(),
                "CBVs_truncated": env._get_CBVs_truncated()}
        self.assertEqual(info, {"CBVs_terminated": {a.id: True},
                                "CBVs_truncated": {a.id: True}})
        self.f.events.clear()
        env._remove_and_clean_CBV(info)
        env._remove_and_clean_CBV(info)  # Same flags do not clean sensor/actor twice.
        self.assertEqual(self.f.events, [("sensor_stop", a.id), ("sensor_destroy", a.id),
                                        ("autopilot", a.id, True, 8000)])
        self.assertFalse(sensor.is_alive)
        self.assertIn(a.id, self.f.p.get_actors())
        self.assertTrue(a.is_alive)  # In-memory recorder only.
        self.assertIn(a.id, self.f.p.get_scenario_actors_by_ego(self.f.ego)["BVs"])
        self.assertEqual(env.CBVs, {})
        self.assertEqual(env.CBVs_collision_sensor, {})
        self.assertEqual(env.CBVs_collision, {})
        self.assertEqual(env.CBVs_nearby_vehicles, {})

    def test_termination_only_destroys_collision_actor(self):
        """Case 6 control: collision with running scenario -> terminated only -> destroy."""
        env, a = self.controlled()
        env.CBVs_collision[a.id] = {"other_actor_id": self.f.ego.id}
        info = {"CBVs_terminated": env._get_CBVs_terminated(),
                "CBVs_truncated": env._get_CBVs_truncated()}
        self.assertEqual(info["CBVs_truncated"], {a.id: False})
        self.f.events.clear()
        env._remove_and_clean_CBV(info)
        self.assertEqual(self.f.events, [("sensor_stop", a.id), ("sensor_destroy", a.id),
                                        ("actor_destroy", a.id)])
        self.assertNotIn(a.id, self.f.p.get_actors())
        self.assertNotIn(a.id, self.f.p.get_CBVs_by_ego(self.f.ego))

    def test_continued_control_then_truncation_and_reentry(self):
        """Case 7: BV -> CBV -> repeated real update_behavior -> truncated BV -> CBV."""
        env, a = self.controlled()
        adv = self.m.adv.AdvBehaviorSingle.__new__(self.m.adv.AdvBehaviorSingle)
        adv.ego_vehicle, adv.signalized_junction = self.f.ego, False
        adv.acc_max, adv.steering_max = 3.0, 0.3
        self.assertNotIn(a.id, self.f.p.get_scenario_actors_by_ego(self.f.ego)["BVs"])
        for _ in range(2):
            adv.update_behavior({a.id: [0.5, 0.0]})
        controls = [e[2] for e in self.f.events if e[0] == "apply_control"]
        self.assertEqual(len(controls), 2)
        self.assertEqual([c.throttle for c in controls], [0.5, 0.5])
        self.assertEqual([c.reverse for c in controls], [False, False])
        env.scenario_manager.running = False
        info = {"CBVs_terminated": env._get_CBVs_terminated(),
                "CBVs_truncated": env._get_CBVs_truncated()}
        self.assertEqual(info["CBVs_terminated"], {a.id: False})
        env._remove_and_clean_CBV(info)
        self.assertIn(a.id, self.f.p.get_scenario_actors_by_ego(self.f.ego)["BVs"])
        count = len(self.f.events)
        adv.update_behavior({})
        self.assertEqual(len(self.f.events), count)
        env.scenario_manager.running = True
        self.assertEqual(self.f.candidates(), [a])
        env.CBVs_selection()
        self.assertIn(a.id, env.CBVs)
        self.assertEqual(a.last_autopilot_command, False)

    def test_goal_reward_and_isolated_terminated_cleanup_prevent_reselection(self):
        """Case 7 control: real reward marks reached_goal; isolated terminal cleanup.

        truncated=False is an explicit input to cleanup, NOT a claim about the full
        flag calculation: that path asks CARLA for a zero-vector angle against self.
        The fixture deliberately refuses to invent CARLA semantics for that angle.
        """
        env, a = self.controlled()
        env.goal_waypoint.transform.location.x = 5.5
        env.goal_point_radius = 2
        self.m.utils.update_goal_CBV_dis(self.f.ego, env.goal_waypoint)
        self.assertEqual(env._get_scenario_reward(), {a.id: 15.0})
        info = {"CBVs_terminated": env._get_CBVs_terminated(),
                "CBVs_truncated": {a.id: False}}
        self.assertEqual(info, {"CBVs_terminated": {a.id: True},
                                "CBVs_truncated": {a.id: False}})
        env._remove_and_clean_CBV(info)
        self.assertIn(a.id, self.f.p.get_CBVs_reach_goal_by_ego(self.f.ego))
        self.assertIn(a.id, self.f.p.get_actors())
        self.assertEqual(a.last_autopilot_command, True)
        self.assertEqual(self.f.candidates(), [])


if __name__ == "__main__":
    unittest.main()
