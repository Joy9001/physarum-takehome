"""Tests for the final report builder."""

import unittest

from dag_demo.report import build_report


class ReportTests(unittest.TestCase):
    def test_build_report_default_title(self) -> None:
        self.assertEqual(build_report(), "DAG Report: count=30, score=100")

    def test_build_report_custom_title(self) -> None:
        self.assertEqual(build_report("Weekly"), "Weekly: count=30, score=100")


if __name__ == "__main__":
    unittest.main()
