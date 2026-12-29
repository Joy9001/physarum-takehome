"""Tests for the metrics aggregator."""

import unittest

from dag_demo.aggregator import aggregate_metrics


class AggregatorTests(unittest.TestCase):
    def test_aggregate_metrics_returns_expected_totals(self) -> None:
        metrics = aggregate_metrics()
        self.assertEqual(metrics["total_count"], 30)
        self.assertEqual(metrics["total_score"], 100)

    def test_aggregate_metrics_returns_int_values(self) -> None:
        metrics = aggregate_metrics()
        self.assertTrue(all(isinstance(value, int) for value in metrics.values()))


if __name__ == "__main__":
    unittest.main()
