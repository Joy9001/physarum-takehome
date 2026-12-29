"""Final report builder for the orchestration DAG demo."""

from dag_demo.aggregator import aggregate_metrics
from dag_demo.formatter import format_summary


def build_report(title: str = "DAG Report") -> str:
    """Return the formatted report for the aggregated metrics."""
    agg = aggregate_metrics()
    return format_summary(title, agg["total_count"], agg["total_score"])
