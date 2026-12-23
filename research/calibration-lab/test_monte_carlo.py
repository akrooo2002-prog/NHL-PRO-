import importlib.util
import math
import random
import unittest

SPEC = importlib.util.spec_from_file_location(
    "monte_carlo", "research/calibration-lab/monte_carlo.py")
mc = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mc)


class MonteCarloTests(unittest.TestCase):
    def test_poisson_zero(self):
        self.assertEqual(mc.poisson(random.Random(1), 0), 0)

    def test_poisson_mean(self):
        rng = random.Random(42)
        samples = [mc.poisson(rng, 1.4) for _ in range(30000)]
        mean = sum(samples) / len(samples)
        self.assertLess(abs(mean - 1.4), 0.04)

    def test_probability_ci_contains_estimate(self):
        out = mc.probability_summary(250, 1000)
        self.assertEqual(out["prob"], 0.25)
        self.assertLessEqual(out["ci95_mc"][0], out["prob"])
        self.assertGreaterEqual(out["ci95_mc"][1], out["prob"])

    def test_player_market_order(self):
        out = mc.simulate_player(0.4, 0.3, 12000, 7, 8.0)
        self.assertGreater(out["goal_1plus"]["prob"], out["goal_2plus"]["prob"])
        self.assertGreater(out["point_1plus"]["prob"], 0)


if __name__ == "__main__":
    unittest.main()
