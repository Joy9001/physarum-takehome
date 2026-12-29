"""Metrics aggregator for the orchestration DAG demo."""

from dag_demo.source_alpha import get_alpha_metrics
from dag_demo.source_beta import get_beta_metrics


def aggregate_metrics() -> dict[str, int]:
    """Return combined metrics from the alpha and beta sources."""
    alpha = get_alpha_metrics()
    beta = get_beta_metrics()
    return {
        "total_count": alpha["alpha_count"] + beta["beta_count"],
        "total_score": alpha["alpha_score"] + beta["beta_score"],
    }
