"""Cases 1–4: deterministic characterization of real baseline selection methods."""
import unittest
from unittest.mock import patch

from stubs import Fixture, assert_source, baseline_modules


class BaselineSelectionTests(unittest.TestCase):
    def setUp(self):
        self.m = self.enterContext(baseline_modules())
        self.f = Fixture(self.m)

    def test_source_provenance(self):
        """Executed code objects, including filters/registration, originate in FREA."""
        for function in (self.m.utils.get_CBV_candidates, self.m.utils.find_closest_vehicle,
                         self.m.utils.check_interaction, self.m.utils.check_CBV_BV_stuck):
            assert_source(self, function, "frea/gym_carla/envs/utils.py")
        assert_source(self, self.m.env.CarlaEnv.CBVs_selection,
                      "frea/gym_carla/envs/carla_env.py")
        assert_source(self, self.f.p.add_CBV,
                      "frea/scenario/scenario_manager/carla_data_provider.py")

    def test_25m_candidate_and_selection_boundaries(self):
        """Case 1: utils:513 includes <=25; utils:316 selects only <25."""
        for distance, included, selected in ((24.999, True, True), (25.0, True, False),
                                             (25.001, False, False)):
            with self.subTest(distance=distance), baseline_modules() as m:
                f = Fixture(m)
                actor = f.actor(2, distance)
                f.p.set_scenario_actors(f.ego, [actor])
                candidates = f.candidates()
                self.assertEqual(candidates, [actor] if included else [])
                self.assertIs(m.utils.find_closest_vehicle(f.ego, 25, candidates),
                              actor if selected else None)
                env = f.environment()
                env.CBVs_selection()
                self.assertEqual(list(env.CBVs), [actor.id] if selected else [])
                self.assertEqual(len([e for e in f.events if e[0] == "sensor_spawn"]),
                                 int(selected))

    def test_equal_distance_uses_first_pool_entry(self):
        """Case 2: pool insertion order survives candidates; strict < retains first tie."""
        a, b = self.f.actor(2, 10), self.f.actor(3, 10)
        for order in ((a, b), (b, a)):
            with self.subTest(order=[a.id for a in order]):
                self.f.p._carla_actor_pool = {a.id: a for a in (self.f.ego,) + order}
                for _ in range(3):
                    candidates = self.f.candidates()
                    self.assertEqual(candidates, list(order))
                    self.assertIs(self.m.utils.find_closest_vehicle(self.f.ego, 25, candidates),
                                  order[0])

    def test_controlled_nearest_blocks_new_activation(self):
        """Case 3: env:197 returns existing A; never retries farther uncontrolled B."""
        a, b = self.f.actor(2, 5), self.f.actor(3, 10)
        self.f.p.set_scenario_actors(self.f.ego, [a, b])
        env = self.f.environment()
        env.CBVs_selection()  # Real registration of A, one of two slots occupied.
        self.assertEqual(env.CBVs, {a.id: a})
        self.assertEqual(self.f.candidates(), [a, b])
        self.assertIs(self.m.utils.find_closest_vehicle(self.f.ego, 25, [a, b]), a)
        self.f.events.clear()
        with patch.object(self.m.env, "find_closest_vehicle",
                          wraps=self.m.utils.find_closest_vehicle) as selector:
            env.CBVs_selection()
        self.assertEqual(selector.call_count, 1)
        self.assertEqual(env.CBVs, {a.id: a})
        self.assertIn(b.id, self.f.p.get_scenario_actors_by_ego(self.f.ego)["BVs"])
        self.assertEqual(self.f.events, [])  # No second autopilot/sensor/new registration.

    def test_uncontrolled_nearest_is_activated_with_spare_slot(self):
        """Case 3 control: nearer uncontrolled B is registered, at most one per call."""
        a = self.f.actor(2, 10)
        self.f.p.set_scenario_actors(self.f.ego, [a])
        env = self.f.environment()
        env.CBVs_selection()
        b = self.f.actor(3, 5)
        self.f.p.set_scenario_actors(self.f.ego, [b])
        env.CBVs_selection()
        self.assertEqual(list(env.CBVs), [a.id, b.id])
        self.assertEqual(list(self.f.p.get_CBVs_by_ego(self.f.ego)), [a.id, b.id])
        self.assertEqual(b.last_autopilot_command, False)

    def test_cross_slot_actor_and_other_ego_are_visible(self):
        """Case 4: utils:513 ignores ownership; env:197 can register another slot's CBV."""
        ego2, foreign = self.f.actor(10, 20), self.f.actor(11, 5)
        self.f.p.set_ego_vehicle_route(ego2, [])
        self.f.p.set_scenario_actors(ego2, [foreign])
        self.f.p.add_CBV(ego2, foreign)
        self.assertEqual(self.f.candidates(), [ego2, foreign])
        self.assertIs(self.m.utils.find_closest_vehicle(self.f.ego, 25,
                                                      self.f.candidates()), foreign)
        env = self.f.environment()
        env.CBVs_selection()
        self.assertIn(foreign.id, self.f.p.get_CBVs_by_ego(ego2))
        self.assertIn(foreign.id, self.f.p.get_CBVs_by_ego(self.f.ego))
        self.assertIn(foreign.id, env.CBVs)

    def test_selection_gate_does_not_call_candidates_when_closed(self):
        """Controls: nonlearnable, odd time_step or two occupied slots skip candidate call."""
        a, b = self.f.actor(2, 5), self.f.actor(3, 10)
        for label in ("nonlearnable", "odd", "full"):
            with self.subTest(gate=label):
                env = self.f.environment()
                if label == "nonlearnable":
                    env.scenario_agent_learnable = False
                elif label == "odd":
                    env.time_step = 1
                else:
                    env.CBVs = {a.id: a, b.id: b}
                with patch.object(self.m.env, "get_CBV_candidates",
                                  wraps=self.m.utils.get_CBV_candidates) as candidates:
                    env.CBVs_selection()
                candidates.assert_not_called()

    def test_lane_filter_uses_or_junction_condition(self):
        """Source utils:543: opposite lane survives only if BOTH points are junctions."""
        a = self.f.actor(2, 5, lane=-1)
        for ego_junction in (False, True):
            for goal_junction in (False, True):
                with self.subTest(ego=ego_junction, goal=goal_junction):
                    self.f.ego.junction = ego_junction
                    self.f.goal.is_junction = goal_junction
                    self.assertEqual(self.f.candidates(),
                                     [a] if ego_junction and goal_junction else [])

    def test_reached_goal_excluded_but_current_controlled_retained(self):
        """Filter removes only current Ego's reached-goal IDs, not current controlled IDs."""
        a, b = self.f.actor(2, 5), self.f.actor(3, 10)
        self.f.p.set_scenario_actors(self.f.ego, [a, b])
        self.f.p.add_CBV(self.f.ego, a)
        self.assertEqual(self.f.candidates(), [a, b])
        self.f.p.CBV_reach_goal(self.f.ego, a)
        # The real stuck filter also removes B, 5m ahead of old reached A.
        self.assertEqual(self.f.candidates(), [])
        b.transform.location.x = 20  # Outside the 12m old-CBV blocking range.
        self.assertEqual(self.f.candidates(), [b])


if __name__ == "__main__":
    unittest.main()
