"""Route table (port of tui/src/router.ts): every screen of every flow with its Forward and Backward neighbour (Esc = Backward, Enter on the last input of a screen = Forward)."""
Route = dict[str, str]

ROUTES: dict[str, dict[str, Route]] = {
    "install": {
        "welcome": {"forward": "detection"},
        "detection": {"forward": "profile", "backward": "welcome"},
        "profile": {"forward": "models", "backward": "detection"},
        "models": {"forward": "extras", "backward": "profile"},
        "extras": {"forward": "deps", "backward": "models"},
        "deps": {"forward": "review", "backward": "extras"},
        "review": {"forward": "installing", "backward": "deps"},
        "installing": {"forward": "complete"},
        "complete": {"backward": "welcome"},
    },
    "models": {
        "welcome": {"forward": "profile"},
        "profile": {"forward": "models", "backward": "welcome"},
        "models": {"forward": "review", "backward": "profile"},
        "review": {"forward": "installing", "backward": "models"},
        "installing": {"forward": "complete"},
        "complete": {"backward": "welcome"},
    },
    "update": {
        "welcome": {"forward": "review"},
        "review": {"forward": "installing", "backward": "welcome"},
        "installing": {"forward": "complete"},
        "complete": {"backward": "welcome"},
    },
    "uninstall": {
        "welcome": {"forward": "confirm"},
        "confirm": {"forward": "installing", "backward": "welcome"},
        "installing": {"forward": "complete"},
        "complete": {"backward": "welcome"},
    },
    "backups": {
        "welcome": {"forward": "backups"},
        "backups": {"forward": "installing", "backward": "welcome"},
        "installing": {"forward": "complete"},
        "complete": {"backward": "backups"},
    },
}


def forward(flow: str, screen: str) -> str | None:
    return ROUTES[flow].get(screen, {}).get("forward")


def backward(flow: str, screen: str) -> str | None:
    return ROUTES[flow].get(screen, {}).get("backward")


def path(flow: str) -> list[str]:
    """Screens of a flow in forward order, from the welcome menu."""
    out = ["welcome"]
    s = forward(flow, "welcome")
    while s and s not in out:
        out.append(s)
        s = forward(flow, s)
    return out
