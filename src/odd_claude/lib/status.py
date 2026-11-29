"""Read-only status (port of v9 lib/status.ts): plugin, data dir, session state, hooks, roadmap."""
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from .js import js_keys, js_stringify
from .state import StateOptions, data_dir_from_env, list_session_ids, read_session_state

ROADMAP_PHASE = "v5.3: harness research, done-when lint and verifier calibration shipped"


@dataclass
class StatusDeps:
    plugin_version: str
    env: Mapping[str, str | None] = field(default_factory=dict)
    #: Hook events registered in the config dir settings.json (v9 `dist/hooks/run.js` or v10 `-m odd_claude.hooks.run` commands).
    hooks: Callable[[], list[str]] = list
    #: Explicit session id (CLI flag); wins over the environment.
    session_id: str | None = None


def collect_status(deps: StatusDeps) -> dict:
    """The StatusReport as a dict with v9's camelCase keys."""
    data_dir = data_dir_from_env(deps.env)
    sid: str | None = None
    origin = "none"
    if deps.session_id:
        sid, origin = deps.session_id, "flag"
    elif deps.env.get("CLAUDE_SESSION_ID"):
        sid, origin = deps.env["CLAUDE_SESSION_ID"], "env"
    else:
        latest = list_session_ids(StateOptions(data_dir=data_dir))
        if latest:
            sid, origin = latest[0], "latest"
    state = read_session_state(sid, StateOptions(data_dir=data_dir)) if sid is not None else {}
    return {
        "schema": 1,
        "pluginVersion": deps.plugin_version,
        "dataDir": data_dir,
        "session": {"id": sid, "origin": origin, "state": state},
        "hooks": deps.hooks(),
        "roadmapPhase": ROADMAP_PHASE,
    }


def render_status(s: dict) -> str:
    state = s["session"]["state"]
    sid = s["session"]["id"]
    if sid is None:
        summary = "session: none"
    else:
        summary = f"session: {sid} ({s['session']['origin']})" + (
            " no state recorded" if not state else " " + " ".join(f"{k}={js_stringify(state[k])}" for k in js_keys(state))
        )
    return "\n".join([
        f"odd-claude {s['pluginVersion']}",
        f"data dir: {s['dataDir']}",
        summary,
        f"hooks: {', '.join(s['hooks']) if s['hooks'] else 'none'}",
        f"roadmap: {s['roadmapPhase']}",
    ])
