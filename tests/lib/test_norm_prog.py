from lib.conftest import norm_prog, norm_prog_json


def test_norm_prog_maps_v9_cli_names_only():
    assert norm_prog("run `node '/opt/odd root/dist/cli/review-mode.js' disable`") == "run `odd-claude review-mode disable`"
    assert norm_prog("usage: coordinator.js [--action on|off|status]") == "usage: odd-claude coordinator [--action on|off|status]"
    assert norm_prog("usage: coordinator [--action on|off|state]") == "usage: coordinator [--action on|off|state]"


def test_norm_prog_json_normalizes_nested_strings_keeping_shape():
    assert norm_prog_json({"b": ["setup.js x", 1, None, {"c": True}], "a": "ok"}) == {"b": ["odd-claude setup x", 1, None, {"c": True}], "a": "ok"}
    assert list(norm_prog_json({"z": 1, "a": 2})) == ["z", "a"]


def test_norm_prog_json_survives_deep_v9_results():
    deep = 1
    for _ in range(3000):
        deep = {"a": deep}
    out = norm_prog_json(deep)
    depth = 0
    while isinstance(out, dict):
        out, depth = out["a"], depth + 1
    assert (depth, out) == (3000, 1)  # `==` on the nested dicts would itself recurse
