"""Formatting helpers for DAG report summaries."""


def format_summary(title: str, total_count: int, total_score: int) -> str:
    """Return a one-line summary for the report title and aggregate totals."""
    return f"{title}: count={total_count}, score={total_score}"
