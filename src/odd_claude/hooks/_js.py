"""JS-semantics helpers shared by the hook handlers (hook input is parsed JSON, read the way the v9 handlers read it)."""
import math
from typing import Any


def truthy(v: Any) -> bool:
    """JS `Boolean(v)` for a JSON value."""
    if v is None or v is False or v == "":
        return False
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return not (v == 0 or (isinstance(v, float) and math.isnan(v)))
    return True


def nonempty_str(v: Any) -> str | None:
    """`typeof v === "string" && v !== ""` as an Optional."""
    return v if isinstance(v, str) and v != "" else None
