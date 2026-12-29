"""Tests for the alpha metrics data source."""

import unittest

from dag_demo.source_alpha import get_alpha_metrics


class SourceAlphaTests(unittest.TestCase):
    def test_get_alpha_metrics_returns_expected_values(self) -> None:
        self.assertEqual(
            get_alpha_metrics(),
            {"alpha_count": 10, "alpha_score": 42},
        )

    def test_get_alpha_metrics_returns_int_values(self) -> None:
        metrics = get_alpha_metrics()
        self.assertTrue(all(isinstance(value, int) for value in metrics.values()))


if __name__ == "__main__":
    unittest.main()
