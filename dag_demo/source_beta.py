"""Beta metrics data source for the orchestration DAG demo."""


def get_beta_metrics() -> dict[str, int]:
    """Return the static beta metrics."""
    return {"beta_count": 20, "beta_score": 58}
