"""Pure state helpers of the TUI (port of the logic the Ink app.spec covered)."""
from odd_claude.installer.models import default_selection
from odd_claude.tui.logic import PROFILES, builtin_selection, cycle_role, pick_profile, profile_of, profile_summary, role_label


def test_profiles_are_the_presets_then_custom():
    assert PROFILES == ["balanced", "economy", "max", "custom"]


def test_cycling_a_role_makes_the_profile_custom_and_cycling_back_restores_the_preset():
    sel = default_selection("balanced")
    role = "odd-worker"
    up = cycle_role(sel, role, 1)
    assert up["profile"] == "custom" and up["roles"][role] != sel["roles"][role]
    assert cycle_role(up, role, -1) == sel
    assert profile_of(sel["roles"]) == "balanced"
    assert cycle_role({"profile": "custom", "roles": {role: "haiku"}}, role, -1)["roles"][role] == "opus", "wraps around"


def test_pick_profile_replaces_roles_for_a_preset_and_keeps_them_for_custom():
    cur = cycle_role(default_selection("balanced"), "odd-worker", 1)
    assert pick_profile("economy", cur) == default_selection("economy")
    kept = pick_profile("custom", cur)
    assert kept == {"profile": "custom", "roles": cur["roles"]} and kept["roles"] is not cur["roles"]


def test_role_label_and_profile_summary():
    assert role_label("odd-review-risk") == "review-risk"
    assert profile_summary({"profile": "x", "roles": {"a": "opus", "b": "haiku", "c": "opus"}}) == "haiku x1, opus x2"


def test_builtin_selection_is_keep_all_or_a_subset_and_ignores_protected_ones():
    b = [{"id": "a", "protected": False}, {"id": "b", "protected": False}, {"id": "p", "protected": True}]
    assert builtin_selection(b, set()) == {"mode": "keep"}
    assert builtin_selection(b, {"a", "b", "p"}) == {"mode": "all"}
    assert builtin_selection(b, {"a"}) == {"mode": "subset", "ids": ["a"]}
