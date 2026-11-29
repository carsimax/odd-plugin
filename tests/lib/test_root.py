"""Port of v9 lib/root.spec.ts. The payload root `<repo>/payload` (the dir holding
agents/, rules/, hooks/), found from this module's location, so the off-switch command keeps naming the real review-mode CLI."""
from pathlib import Path

from odd_claude.lib.root import module_root, odd_claude_root


def test_claude_plugin_root_wins_when_set_and_non_empty():
    assert odd_claude_root({"CLAUDE_PLUGIN_ROOT": "/opt/odd root"}) == "/opt/odd root"


def test_without_the_env_or_empty_the_root_is_the_module_relative_package_root():
    assert odd_claude_root({}) == module_root()
    assert odd_claude_root({"CLAUDE_PLUGIN_ROOT": ""}) == module_root()
    assert Path(module_root()) == Path(__file__).resolve().parents[2] / "payload"
    assert (Path(module_root()) / "agents").exists()


def test_default_env_is_the_process_environment(monkeypatch):
    monkeypatch.setenv("CLAUDE_PLUGIN_ROOT", "/from/env")
    assert odd_claude_root() == "/from/env"
    monkeypatch.delenv("CLAUDE_PLUGIN_ROOT")
    assert odd_claude_root() == module_root()


def test_module_root_is_absolute_and_normalized():
    r = module_root()
    assert r.startswith("/") and ".." not in r and not r.endswith("/")


def _installed(tmp_path):
    v = tmp_path / "versions" / "10.0.0"
    (v / "agents").mkdir(parents=True)
    (v / "agents" / "odd-review-risk.md").write_text("x")
    (v / "hooks").mkdir()
    (v / "hooks" / "hooks.json").write_text("{}")
    (v / "venv").mkdir()
    return v


def test_installed_venv_resolves_to_the_version_dir(tmp_path):
    v = _installed(tmp_path)
    fake_file = v / "venv/lib/python3.12/site-packages/odd_claude/lib/root.py"
    assert module_root(file=fake_file, prefix=v / "venv") == str(v)
    assert (Path(module_root(file=fake_file, prefix=v / "venv")) / "agents" / "odd-review-risk.md").is_file()


def test_checkout_payload_wins_over_installed_detection(tmp_path):
    v = _installed(tmp_path)
    assert module_root(prefix=v / "venv") == str(Path(__file__).resolve().parents[2] / "payload")


def test_venv_without_payload_items_falls_back(tmp_path):
    (tmp_path / "venv").mkdir()
    fake_file = tmp_path / "venv/lib/python3.12/site-packages/odd_claude/lib/root.py"
    assert module_root(file=fake_file, prefix=tmp_path / "venv") == str(fake_file.resolve().parents[3] / "payload")


def _fake_file(v):
    return v / "venv/lib/python3.14/site-packages/odd_claude/lib/root.py"


def test_installed_venv_through_current_symlink_returns_the_current_path(tmp_path):
    v = _installed(tmp_path)
    (tmp_path / "current").symlink_to(v)
    assert module_root(file=_fake_file(v), prefix=tmp_path / "current" / "venv") == str(tmp_path / "current")
    assert module_root(file=_fake_file(v), prefix=v / "venv") == str(tmp_path / "current")


def test_current_pointing_at_another_version_returns_the_version_dir(tmp_path):
    v = _installed(tmp_path)
    (tmp_path / "versions" / "10.0.1").mkdir()
    (tmp_path / "current").symlink_to(tmp_path / "versions" / "10.0.1")
    assert module_root(file=_fake_file(v), prefix=v / "venv") == str(v)


def test_no_current_returns_the_version_dir(tmp_path):
    v = _installed(tmp_path)
    assert module_root(file=_fake_file(v), prefix=v / "venv") == str(v)
