"""Port of v9 lib/agents-frontmatter.spec.ts: PROFILE_ROLES lists exactly the shipped agent files and every preset routes each."""
from pathlib import Path

from odd_claude.lib.profiles import PRESET_NAMES, PRESETS, PROFILE_ROLES

ROOT = Path(__file__).resolve().parents[2]
# shortcut: the payload still lives under plugins/odd-claude until the Phase 8 restructure, then at the repo root.
AGENTS = next(d for d in (ROOT / "plugins" / "odd-claude" / "agents", ROOT / "agents") if d.is_dir())


def test_profile_roles_list_exactly_the_agent_files_and_every_preset_routes_each():
    files = sorted(f.stem for f in AGENTS.iterdir() if f.suffix == ".md")
    assert sorted(PROFILE_ROLES) == files
    for name in PRESET_NAMES:
        for role in PROFILE_ROLES:
            assert PRESETS[name].get(role), f"{name} lacks {role}"
