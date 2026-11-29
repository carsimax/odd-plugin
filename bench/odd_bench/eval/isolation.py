"""Per-run isolation of Claude Code state. See docs/eval/README.md ("Isolation") for the mechanism and what is unproven."""
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass

from odd_claude.lib.state import StateOptions, write_plugin_state

ARMS = ("none", "coord-on", "coord-off", "skills")
# Arms run when `--arms` is not given (the plugin eval); `skills` is opt-in.
DEFAULT_ARMS = ("none", "coord-on", "coord-off")
ARM_MODE = {"none": None, "coord-on": "full", "coord-off": "organic", "skills": None}
# Id the legacy `--plugin-dir` arm loaded odd-claude under; no arm may show it any more (the plugin distribution was removed).
LEGACY_PLUGIN_ID = "odd-claude@inline"


def is_installed_arm(arm: str) -> bool:
    """Arms that run odd-claude installed by the real installer into the run's private config dir (the layout that is distributed)."""
    return arm in ("coord-on", "coord-off")


@dataclass
class RunDirs:
    root: str
    home: str
    config: str
    odd_home: str  # ODD_CLAUDE_HOME of the installed arms
    data_dir: str  # `<odd_home>/data`: where the runtime keeps `delegation.json`


def run_dirs(root: str) -> RunDirs:
    """Layout of one run's private directories; everything lives under `root`."""
    odd_home = os.path.join(root, "odd-claude")
    return RunDirs(root, os.path.join(root, "home"), os.path.join(root, "claude-config"), odd_home, os.path.join(odd_home, "data"))


# Variables that carry credentials or provider routing; the only parent variables a run inherits besides PATH, TMPDIR and proxy/CA settings.
_INHERIT = re.compile(r"^(ANTHROPIC_|CLAUDE_CODE_OAUTH_TOKEN$|CLAUDE_CODE_USE_|AWS_|GOOGLE_|GCLOUD_|CLOUD_ML_|VERTEX_|HTTPS?_PROXY$|NO_PROXY$|ALL_PROXY$|SSL_CERT_|NODE_EXTRA_CA_CERTS$|https?_proxy$|no_proxy$)")
_NEVER = re.compile(r"^(CLAUDE_CONFIG_DIR|CLAUDE_PLUGIN_|CLAUDE_CODE_PLUGIN_|CLAUDE_CODE_SIMPLE$|ANTHROPIC_CONFIG_DIR)")


def has_auth_env(base: Mapping[str, str | None]) -> bool:
    """True when the parent environment carries a credential that works with a fresh CLAUDE_CONFIG_DIR (the user's stored login does not)."""
    return any(base.get(k) for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY"))


def build_run_env(base: Mapping[str, str | None], dirs: RunDirs, arm: str) -> dict[str, str]:
    """Environment built from scratch: private HOME/config/XDG/ODD_CLAUDE_HOME, no inherited CLAUDE_* location variables, fixed git identity."""
    r = dirs.root
    env: dict[str, str] = {
        "PATH": base.get("PATH") or "/usr/bin:/bin", "LANG": "C", "HOME": dirs.home, "CLAUDE_CONFIG_DIR": dirs.config,
        "XDG_CONFIG_HOME": os.path.join(r, "xdg", "config"), "XDG_DATA_HOME": os.path.join(r, "xdg", "data"), "XDG_CACHE_HOME": os.path.join(r, "xdg", "cache"), "XDG_STATE_HOME": os.path.join(r, "xdg", "state"),
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.path.join(dirs.home, ".gitconfig"),
        "GIT_AUTHOR_NAME": "odd-eval", "GIT_AUTHOR_EMAIL": "eval@example.invalid", "GIT_COMMITTER_NAME": "odd-eval", "GIT_COMMITTER_EMAIL": "eval@example.invalid",
    }
    if base.get("TMPDIR"):
        env["TMPDIR"] = base["TMPDIR"]  # type: ignore[assignment]
    for k, v in base.items():
        if v is not None and _INHERIT.match(k) and not _NEVER.match(k):
            env[k] = v
    # The installed runtime (hooks, MCP servers) resolves its data dir from ODD_CLAUDE_HOME; the installer reads it too.
    if is_installed_arm(arm):
        env["ODD_CLAUDE_HOME"] = dirs.odd_home
    return env


def prepare_isolation(dirs: RunDirs, arm: str) -> None:
    """Creates the run's private dirs and, for a coordinator arm, writes the `delegation` state with the runtime's own writer
    (`odd_claude.lib.state.write_plugin_state`: `<ODD_CLAUDE_HOME>/data/delegation.json` = {version:1, sessionId:"delegation", data:{mode}})."""
    for d in (dirs.home, dirs.config, *(os.path.join(dirs.root, "xdg", s) for s in ("config", "data", "cache", "state"))):
        os.makedirs(d, exist_ok=True)
    mode = ARM_MODE[arm]
    if mode is None:
        return
    os.makedirs(dirs.data_dir, exist_ok=True)
    write_plugin_state("delegation", {"mode": mode}, StateOptions(data_dir=dirs.data_dir))
