"""SessionEnd (port of v9 hooks/session-end.ts): removes only this session's scratch dir (R56), marks the status file `ended` (R70), clears the
terminal title (R62) and prints the resume hint (R64) except after `/clear`. Advisory output only."""
import re

from ..lib.agent_status import record_agent_status
from ..lib.scratch import remove_session_scratch
from ..lib.state import StateOptions, log_error
from ..lib.terminal import CLEAR_TITLE
from .run import HookInput, HookOutput

SAFE_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")


def session_end(input: HookInput, opts: StateOptions | None = None) -> HookOutput:
    opts = opts or StateOptions()
    sid = input.get("session_id")
    id_ = sid if isinstance(sid, str) else ""
    if id_ != "":
        try:
            if remove_session_scratch(id_, opts) == "refused":
                log_error(f"SessionEnd scratch: refused to remove an unsafe path for session {id_}", opts)
        except Exception as err:  # noqa: BLE001
            log_error(f"SessionEnd scratch: {err}", opts)
        record_agent_status(input, "ended", opts)
    out: HookOutput = {"terminalSequence": CLEAR_TITLE}
    if SAFE_ID.fullmatch(id_) and input.get("reason") != "clear":
        out["systemMessage"] = f"odd-claude: resume this session with `claude --resume {id_}`"
        # Headless runs do not show SessionEnd output, so the hint is also logged.
        log_error(f"SessionEnd: resume with: claude --resume {id_}", opts)
    return out
