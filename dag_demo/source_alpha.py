"""Alpha metrics data source for the orchestration DAG demo."""


def get_alpha_metrics() -> dict[str, int]:
    """Return the fixed alpha metrics for the demo pipeline."""
    return {"alpha_count": 10, "alpha_score": 42}
