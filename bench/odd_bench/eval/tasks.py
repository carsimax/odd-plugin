import json
import os
from dataclasses import dataclass, field
from typing import Any

KINDS = ["bugfix", "feature", "refactor"]
SIZES = ["small", "medium", "large"]


@dataclass
class EvalTask:
    id: str
    kind: str
    size: str
    prompt: str
    grade: str  # shell command run in the workspace root after the hidden tests are copied in; exit 0 = pass
    timeout_s: float
    dir: str
    checks: dict[str, str] | None = None  # named grade checks (name -> shell command); when present, a run passes only if `grade` and every check exit 0
    difficulty: str | None = None  # free-form difficulty label, recorded on the run record
    allowed_tools: list[str] | None = None  # extra allowed tools on top of the defaults
    raw: dict[str, Any] = field(default_factory=dict)


def load_task(tasks_dir: str, id_: str) -> EvalTask:
    d = os.path.join(tasks_dir, id_)
    try:
        with open(os.path.join(d, "task.json"), encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError) as e:
        raise ValueError(f"task {id_}: cannot read task.json ({e})") from None

    def bad(m: str) -> None:
        raise ValueError(f"task {id_}: {m}")

    if raw.get("id") != id_:
        bad(f"task.json id {json.dumps(raw.get('id'))} does not match its directory")
    if raw.get("kind") not in KINDS:
        bad(f"kind must be one of {'|'.join(KINDS)}")
    if raw.get("size") not in SIZES:
        bad(f"size must be one of {'|'.join(SIZES)}")
    if not isinstance(raw.get("prompt"), str) or raw["prompt"] == "":
        bad("prompt must be a non-empty string")
    if not isinstance(raw.get("grade"), str) or raw["grade"] == "":
        bad("grade must be a non-empty string")
    ts = raw.get("timeout_s")
    if isinstance(ts, bool) or not isinstance(ts, int | float) or not ts > 0:
        bad("timeout_s must be a positive number")
    if "checks" in raw:
        c = raw["checks"]
        if not isinstance(c, dict) or len(c) == 0 or not all(isinstance(v, str) and v != "" for v in c.values()):
            bad("checks must be an object of name -> non-empty command string")
    if "difficulty" in raw and (not isinstance(raw["difficulty"], str) or raw["difficulty"] == ""):
        bad("difficulty must be a non-empty string")
    if "allowed_tools" in raw and not (isinstance(raw["allowed_tools"], list) and all(isinstance(t, str) for t in raw["allowed_tools"])):
        bad("allowed_tools must be a string array")
    for sub in ("repo", "hidden"):
        if not os.path.exists(os.path.join(d, sub)):
            bad(f"missing {sub}/ directory")
    return EvalTask(id=id_, kind=raw["kind"], size=raw["size"], prompt=raw["prompt"], grade=raw["grade"], timeout_s=ts, dir=d, checks=raw.get("checks"), difficulty=raw.get("difficulty"), allowed_tools=raw.get("allowed_tools"), raw=raw)


def load_tasks(tasks_dir: str, ids: list[str] | None = None) -> list[EvalTask]:
    """Loads the selected tasks (all subdirectories with a task.json when `ids` is None), sorted by id. Unknown ids raise."""
    if not os.path.exists(tasks_dir):
        raise ValueError(f"tasks dir not found: {tasks_dir}")
    all_ = sorted(n for n in os.listdir(tasks_dir) if os.path.isdir(os.path.join(tasks_dir, n)) and os.path.exists(os.path.join(tasks_dir, n, "task.json")))
    wanted = all_ if ids is None else ids
    for i in wanted:
        if i not in all_:
            raise ValueError(f"unknown task {json.dumps(i)}; available: {', '.join(all_) or '(none)'}")
    if not wanted:
        raise ValueError(f"no tasks found in {tasks_dir}")
    return [load_task(tasks_dir, i) for i in wanted]
