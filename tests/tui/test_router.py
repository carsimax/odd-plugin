from odd_claude.tui.router import ROUTES, backward, forward, path


def test_every_flow_path_ends_at_complete_and_follows_the_v9_screens():
    assert path("install") == ["welcome", "detection", "profile", "models", "extras", "deps", "review", "installing", "complete"]
    assert path("models") == ["welcome", "profile", "models", "review", "installing", "complete"]
    assert path("update") == ["welcome", "review", "installing", "complete"]
    assert path("uninstall") == ["welcome", "confirm", "installing", "complete"]
    assert path("backups") == ["welcome", "backups", "installing", "complete"]


def test_backward_and_forward_neighbours():
    assert (forward("install", "models"), backward("install", "models")) == ("extras", "profile")
    assert backward("backups", "complete") == "backups" and backward("install", "complete") == "welcome"
    assert backward("install", "welcome") is None and forward("install", "complete") is None
    assert set(ROUTES) == {"install", "update", "models", "uninstall", "backups"}
