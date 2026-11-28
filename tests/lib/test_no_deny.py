"""Phase 5 side of the no-deny guarantee (the hook-source scan itself landed in Phase 4: tests/hooks/test_no_deny.py).
Decision D1: the plugin ships no deny; only the user-run `setup --deny-profile install` adds permission rules.
These tests pin that no hook code or hook config can reach that profile or the setup write path."""
import ast
import json
import re
from pathlib import Path

import pytest
from odd_claude.lib.deny_profile import DENY_PROFILE_RULES

ROOT = Path(__file__).resolve().parents[2]
HOOKS = sorted((ROOT / "src" / "odd_claude" / "hooks").glob("*.py"))
KEY = "de" + "ny"
SETUP_MODULES = {"setup", "setup_fs", "deny_profile"}


def test_there_are_hook_sources_to_scan():
    assert len(HOOKS) >= 10


@pytest.mark.parametrize("path", HOOKS, ids=lambda p: p.name)
def test_hook_source_never_mentions_the_deny_profile_or_permission_rules(path):
    assert not re.search(rf"DENY_PROFILE|deny_profile|permissions\.{KEY}|setup_fs|defaultMode", path.read_text(encoding="utf-8")), str(path)


def test_no_hook_module_imports_the_setup_modules():
    for path in HOOKS:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            for n in names:
                assert not (set(n.split(".")) & SETUP_MODULES), f"{path.name} imports {n}"


def test_hooks_json_declares_no_permission_rules():
    text = (ROOT / "plugins" / "odd-claude" / "hooks" / "hooks.json").read_text(encoding="utf-8")
    assert "permissions" not in json.loads(text) and f'"{KEY}"' not in text


def test_the_profile_is_only_secret_path_access_and_delivery_commands():
    assert all(re.fullmatch(r"(Read|Edit)\(.+\)|Bash\((git push|gh pr merge)( \*)?\)", r) for r in DENY_PROFILE_RULES)
