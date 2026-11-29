from typing import Any


def step(action: dict[str, Any], expect: dict[str, Any]) -> dict[str, Any]:
    """One step with the normalized facts it must produce."""
    return {"do": action, "expect": expect}
