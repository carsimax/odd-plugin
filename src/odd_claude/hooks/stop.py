"""Stop (port of v9 hooks/stop.ts). R70: marks the session idle in the status file.

The ONLY thing this hook may ever print is the RDD settle reminder (decision S3, which amends the v0.5 no-refusal rule): a single block, only
while RDD is ON, only for an unreviewed candidate that status offers to START and the risk assessment says is due, once per session and
candidate. In every other case the output is empty, and any failure fails open (silent). It never runs START and never answers a consent
question. The review engine is the Phase 3 Python package (`odd_claude.review`)."""
import re

from ..lib.agent_status import record_agent_status
from ..lib.root import odd_claude_root
from ..lib.state import StateOptions, log_error, update_session_state
from ..review._paths import js_join
from ..review.consent import shell_quote
from ..review.due import GIT_MS, find_due_candidate
from ..review.mode import ModeOptions, is_global_mode_on, read_review_mode
from ..review.snapshot import resolve_repository
from ._js import nonempty_str
from .run import HookInput, HookOutput

#: Candidate identities already reminded about, per session (bounded).
REMINDED_KEY = "rddStopReminded"
MAX_REMINDED = 32
SAFE_SESSION = re.compile(r"[A-Za-z0-9._-]{1,128}")


def stop(input: HookInput, opts: StateOptions | None = None) -> HookOutput | None:
    opts = opts or StateOptions()
    record_agent_status(input, "idle", opts)
    try:
        return settle_reminder(input, opts)
    except Exception as err:  # noqa: BLE001
        log_error(f"Stop settle: {err}", opts)
        return None


def _reminder_text(root: str, status: dict, target: dict, opts: StateOptions) -> str:
    def mode_command(verb: str) -> str:
        return f"node {shell_quote(js_join(odd_claude_root(opts.env), 'dist', 'cli', 'review-mode.js'))} {verb}"

    rng = f" The candidate is the committed range from base-ref {target['baseRef']} to HEAD (committed-only)." if target["kind"] == "base-diff" else ""
    return "\n".join([
        f"Review-driven development is enabled for this repository, and it holds an unreviewed candidate (target_identity {status['target_identity']}).{rng}",
        "By the review entry rule, call the review_status tool of the odd-claude review tools (MCP server `odd-review`; Claude Code lists it as mcp__odd-review__review_status) for this repository and route only from the next_transition it returns before reporting completion; never infer a command from prose or a stale reply.",
        "The START that status offers names review_start: call it with the arguments status gives, unchanged and never edited. It always relays consent and never answers it.",
        "If review_start returns a consent envelope, relay it to the human losslessly and never answer it on the human's behalf: only the human's explicit answer goes to review_answer_consent. The one exception is a standing consent recorded in the feature document `## Log`, which covers only that tracked feature branch's work-unit commit candidates (never on your own judgment).",
        "This hook never runs review start itself, and it reminds once per session and candidate.",
        f"To turn review-driven development off, the human can run: {mode_command('disable')} (user-wide), or {mode_command(f'disable --scope clone --cwd {shell_quote(root)}')} (this repository only).",
    ])


def settle_reminder(input: HookInput, opts: StateOptions) -> HookOutput | None:
    """The Stop reminder proper (the lazy entry, `lazy.py`, loads this module only when the global RDD switch is on)."""
    if input.get("stop_hook_active") is True:
        return None
    cwd = nonempty_str(input.get("cwd"))
    sid = input.get("session_id")
    session = sid if isinstance(sid, str) and SAFE_SESSION.fullmatch(sid) else None
    # Without a session id the "once" guarantee cannot be kept, so there is no reminder at all.
    if cwd is None or session is None:
        return None
    # Fast path: a clone override can only disable, so a global switch that is not on means off everywhere: no git.
    if not is_global_mode_on(opts):
        return None
    if read_review_mode(cwd, ModeOptions(data_dir=opts.data_dir, env=opts.env, git_timeout_ms=GIT_MS))["effective"] != "on":
        return None
    root = resolve_repository(cwd, {"gitTimeoutMs": GIT_MS})["root"]
    found = find_due_candidate(root)
    if found is None:
        return None
    identity = found["status"]["target_identity"]

    # Claim the candidate under the session lock before printing: two concurrent Stops cannot both remind.
    claimed = False

    def claim(current: dict) -> dict:
        nonlocal claimed
        raw = current.get(REMINDED_KEY)
        seen = [x for x in raw if isinstance(x, str)] if isinstance(raw, list) else []
        if identity in seen:
            return current
        claimed = True
        return {**current, REMINDED_KEY: [*seen, identity][-MAX_REMINDED:]}

    update_session_state(session, claim, opts)
    if not claimed:
        return None
    return dict(decision="block", reason=_reminder_text(root, found["status"], found["target"], opts))
