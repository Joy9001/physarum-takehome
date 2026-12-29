"""Tests for dag_demo.formatter."""

import unittest

from dag_demo.formatter import format_summary


class FormatterTest(unittest.TestCase):
    def test_format_summary(self) -> None:
        self.assertEqual(
            format_summary("DAG Report", 30, 100),
            "DAG Report: count=30, score=100",
        )

    def test_format_summary_custom_title(self) -> None:
        self.assertEqual(
            format_summary("Weekly", 0, 0),
            "Weekly: count=0, score=0",
        )


if __name__ == "__main__":
    unittest.main()
