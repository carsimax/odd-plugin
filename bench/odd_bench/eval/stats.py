import math
from typing import Any


def summarize(values: list[Any]) -> dict[str, Any]:
    """Ignores null/non-finite values. Sample stdev (n-1); None when fewer than two values."""
    v = sorted(x for x in values if isinstance(x, int | float) and not isinstance(x, bool) and math.isfinite(x))
    n = len(v)
    if n == 0:
        return {"n": n, "mean": None, "median": None, "stdev": None}
    mean = sum(v) / n
    median = v[(n - 1) // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2
    stdev = None if n < 2 else math.sqrt(sum((x - mean) ** 2 for x in v) / (n - 1))
    return {"n": n, "mean": mean, "median": median, "stdev": stdev}
