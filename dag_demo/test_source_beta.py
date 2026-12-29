"""Tests for the beta metrics data source."""

import unittest

from dag_demo.source_beta import get_beta_metrics


class TestSourceBeta(unittest.TestCase):
    def test_get_beta_metrics_returns_expected_values(self) -> None:
        self.assertEqual(
            get_beta_metrics(),
            {"beta_count": 20, "beta_score": 58},
        )

    def test_get_beta_metrics_returns_fresh_dict(self) -> None:
        first = get_beta_metrics()
        first["beta_count"] = 0
        self.assertEqual(get_beta_metrics()["beta_count"], 20)


if __name__ == "__main__":
    unittest.main()
