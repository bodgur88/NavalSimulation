"""Automated tests for the headless naval warfare simulation core."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from sim.geo import bearing_deg, distance_nm, is_in_rear_baffle, radar_horizon_nm
from sim.scenario_loader import list_scenarios, load_scenario


DATA_DIR = BASE_DIR / "data"


class TestNavalSimulation(unittest.TestCase):
    def test_geo_math(self) -> None:
        self.assertAlmostEqual(distance_nm(0, 0, 3, 4), 5.0, places=5)
        self.assertAlmostEqual(bearing_deg(0, 0, 0, 10), 0.0, places=5)
        self.assertAlmostEqual(bearing_deg(0, 0, 10, 0), 90.0, places=5)
        self.assertAlmostEqual(bearing_deg(0, 0, 0, -10), 180.0, places=5)
        self.assertAlmostEqual(bearing_deg(0, 0, -10, 0), 270.0, places=5)
        self.assertTrue(is_in_rear_baffle(0.0, 180.0, 20.0))
        self.assertFalse(is_in_rear_baffle(0.0, 90.0, 20.0))
        # High altitude AEW&C sees dramatically further than surface ship
        surface_h = radar_horizon_nm(85.0, 25.0)
        aew_h = radar_horizon_nm(28000.0, 25.0)
        self.assertGreater(aew_h, surface_h * 8.0)

    def test_scenarios_load_and_contain_required_classes(self) -> None:
        scenarios = list_scenarios(DATA_DIR)
        ids = {s["id"] for s in scenarios}
        self.assertTrue({"strait_intercept", "csg_defense", "sub_hunt"}.issubset(ids))

        csg = load_scenario(DATA_DIR, "csg_defense", seed=123)
        cats = {u.category for u in csg.units}
        for required in ("CORVETTE", "FRIGATE", "DESTROYER", "CRUISER", "CARRIER", "SUBMARINE"):
            self.assertIn(required, cats)

    def test_fog_of_war_snapshot(self) -> None:
        eng = load_scenario(DATA_DIR, "strait_intercept", seed=42)
        fow = eng.get_snapshot(truth=False)
        truth = eng.get_snapshot(truth=True)
        self.assertTrue(all(u["side"] == "BLUE" for u in fow["units"]))
        self.assertTrue(any(u["side"] == "RED" for u in truth["units"]))

    def test_combat_engagement_runs_cleanly(self) -> None:
        eng = load_scenario(DATA_DIR, "strait_intercept", seed=7)
        for _ in range(300):  # 150 simulated seconds
            eng.step(0.5)
        snap = eng.get_snapshot(truth=True)
        # Either tracks, weapons, or events should have recorded combat/contact activity
        self.assertGreater(len(snap["tracks"]), 0)
        self.assertGreater(len(snap["events"]), 1)

    def test_carrier_launches_aircraft(self) -> None:
        eng = load_scenario(DATA_DIR, "csg_defense", seed=9)
        before = len(eng.units)
        res = eng.execute_command({
            "type": "LAUNCH_AIRCRAFT",
            "unit_id": "blue_cvn_1",
            "air_platform_id": "fighter_f35c",
        })
        self.assertTrue(res["ok"])
        self.assertEqual(len(eng.units), before + 1)

    def test_emcon_and_sonobuoy_commands(self) -> None:
        eng = load_scenario(DATA_DIR, "sub_hunt", seed=11)
        res = eng.execute_command({"type": "SET_EMCON", "unit_id": "blue_ffg_1", "emcon": "SILENT"})
        self.assertTrue(res["ok"])
        ffg = next(u for u in eng.units if u.id == "blue_ffg_1")
        self.assertFalse(ffg.is_emitting_radar)
        self.assertFalse(ffg.is_emitting_sonar)

        buoy_res = eng.execute_command({"type": "DROP_SONOBUOY", "unit_id": "blue_helo_1", "active": True})
        self.assertTrue(buoy_res["ok"])
        self.assertEqual(len(eng.sonobuoys), 1)

    def test_deterministic_with_same_seed(self) -> None:
        e1 = load_scenario(DATA_DIR, "strait_intercept", seed=2026)
        e2 = load_scenario(DATA_DIR, "strait_intercept", seed=2026)
        for _ in range(120):
            e1.step(0.5)
            e2.step(0.5)
        self.assertEqual(e1.get_snapshot(truth=True)["score"], e2.get_snapshot(truth=True)["score"])
        u1 = [(u.x_nm, u.y_nm, u.hp) for u in e1.units]
        u2 = [(u.x_nm, u.y_nm, u.hp) for u in e2.units]
        self.assertEqual(u1, u2)


if __name__ == "__main__":
    unittest.main()
