"""kill -9 of the REAL MCP server process at every filesystem call of START, of a reviewer capture and of the acknowledgement (before
each call, plus right after the last one), then a restart. Invariants that must hold after EVERY crash:
  - the authority is readable: every lineage with a state record decodes; a lineage directory without one is an abandoned START (inert);
  - the receipt is written first and is inert while the state is unburned: `consumed` only with a burned state AND a valid receipt bound to it;
  - never two burns, never two lineages for one candidate, never a state that is both burned and receipt-less;
  - debris is only what a dead writer leaves (`.atomic-*` temp files, dead LOCK directories): the next mutation of the same lineage sweeps
    the temps and the next lock acquisition reclaims the dead locks; nothing else appears.
The server is started through the Python kill preload (os/shutil patched in that process only); the world is copied from a template per
crash point (the real `claude` is never run: a fake first on PATH)."""
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import pytest

from .harness import (
    RANGE, FakeReviewer, McpClient, World, commit_high, commit_low, commit_medium, consent_args, copy_world, error_code, good, lineage_dirs, lit, make_fake_reviewer,
    make_world, run_hook, set_review_mode, store_files, with_client,
)
from .scenarios import Ack, acknowledge, approve_through_capture, grant, relay, run_to_outcome, status
from .store import (
    LIVE_LINEAGE, StoreNotFoundError, backdate, is_target_consumed, plant_live_lineage, read_receipt, read_state, store_root_for, validate_receipt,
)

# ---- crash driver ----


def allow_push(w: World) -> None:
    """The delivery gate without the S6b ask: a global guardrails config (HOME is the world dir) that allows `git push`."""
    d = os.path.join(w.dir, ".odd-claude")
    os.makedirs(d, exist_ok=True)
    Path(d, "runtime-guardrails.json").write_text(json.dumps({"guardedCommands": {"gitPush": "allow"}}))


def assert_never_denies(stdout: str, why: str) -> None:
    """The delivery hook never denies: whatever the review state, the output has no permission decision (a notice at most)."""
    assert not re.search(r'permission|"decision"', stdout, re.I), why


@dataclass
class Crash:
    w: World
    died: bool
    signal: str | None
    result: Any
    n: int
    labels: list[str]


@dataclass
class Call:
    tool: str
    args: dict[str, Any]


def crash_at(template: World, fake: FakeReviewer, call: Call, k: int, phase: str, prepare: Callable[[World], None] | None = None) -> Crash:
    w = copy_world(template)
    if prepare:
        prepare(w)
    arm = os.path.join(w.dir, "arm")
    log = os.path.join(w.dir, "kill-log.json")
    c = McpClient(fake, w, preload=True, env={"ODD_KILL_CD": w.common_dir, "ODD_KILL_ARM": arm, "ODD_KILL_LOG": log, "ODD_KILL_AT": str(k), "ODD_KILL_PHASE": phase})
    c.initialize()
    Path(arm).write_text("")  # from here every fs call under the common dir counts
    r = c.call_or_die(call.tool, {**call.args, "cwd": w.repo})
    sig = None
    if r == "died":
        sig = c.exit_info()[1]
        c.close()
    else:
        assert c.close() == 0
    counted = json.loads(Path(log).read_text()) if os.path.exists(log) else {"n": 0, "labels": []}
    return Crash(w, r == "died", sig, None if r == "died" else r, counted["n"], counted["labels"])


# ---- invariants ----

DEBRIS = re.compile(r"(^|/)(review-state\.json|review-receipt\.json|\.atomic-\d+-[0-9a-f]+|owner\.json|declines/[0-9a-f]+\.json)$")


@dataclass
class Authority:
    lineages: list[str] = field(default_factory=list)  # lineages that have a decodable state record
    abandoned: list[str] = field(default_factory=list)
    burned: list[str] = field(default_factory=list)
    receipts: list[str] = field(default_factory=list)


def assert_authority(w: World, why: str) -> Authority:
    """Asserts the invariants that hold at ANY instant and returns what is there."""
    out = Authority()
    for f in store_files(w.common_dir):
        assert DEBRIS.search(f), f"{why}: unexpected file {f}"
    targets: dict[str, int] = {}
    for lid in lineage_dirs(w.common_dir):
        try:
            rec = read_state(w.common_dir, lid)
        except StoreNotFoundError:
            assert not os.path.exists(os.path.join(w.common_dir, "odd-plugin", "review-transactions", "v2", lid, "review-receipt.json")), f"{why}: a receipt without a state in {lid}"
            out.abandoned.append(lid)
            continue
        except Exception as e:
            raise AssertionError(f"{why}: {lid} is unreadable: {e}")
        out.lineages.append(lid)
        targets[rec["target_identity"]] = targets.get(rec["target_identity"], 0) + 1
        try:
            receipt = read_receipt(w.common_dir, lid)
        except Exception:
            receipt = None
        valid = receipt is not None and validate_receipt(receipt)[0]
        if receipt is not None:
            out.receipts.append(lid)
        consumed = is_target_consumed(w.common_dir, rec["target_identity"])
        if rec["burned"] is True:
            out.burned.append(lid)
            assert valid, f"{why}: {lid} is burned without a valid receipt"
            assert receipt["target_identity"] == rec["target_identity"], f"{why}: the receipt is bound to the burned target"
            assert receipt["approved_revision"] == rec["approved_revision"], f"{why}: the receipt is bound to the approved revision"
            assert consumed == "consumed", f"{why}: burned with a valid receipt is consumed"
        else:
            assert consumed != "consumed", f"{why}: {lid} is not burned, so it is never consumed (a receipt alone is inert)"
    assert len(out.burned) <= 1, f"{why}: double burn {out.burned}"
    for t, n in targets.items():
        assert n == 1, f"{why}: {n} lineages for {t}"
    return out


def assert_swept(w: World, why: str, mutated: bool) -> None:
    """After the recovery step: no temp of a dead writer survives in a lineage that has a state, and a lock left in the store root belongs
    to a dead process (a read-only restart does not take the lock, so it does not reclaim it; the next mutation does). With `mutated`, the
    restart took the store lock and so nothing may be left at all."""
    root = os.path.join(w.common_dir, "odd-plugin", "review-transactions", "v2")
    for lid in lineage_dirs(w.common_dir):
        files = os.listdir(os.path.join(root, lid))
        if "review-state.json" in files and mutated:
            assert [f for f in files if f.startswith(".atomic-")] == [], f"{why}: temps left in {lid}"
    assert_dead_locks(root, why, mutated)


def assert_dead_locks(d: str, why: str, must_be_empty: bool) -> None:
    """Locks in `d` (none when `must_be_empty`) are only the leftovers of dead processes."""
    locks = [n for n in os.listdir(d) if n.startswith("LOCK")] if os.path.exists(d) else []
    if must_be_empty:
        assert locks == [], f"{why}: a lock is left in {d}"
    for lock in locks:
        owner = json.loads(Path(d, lock, "owner.json").read_text())
        with pytest.raises(ProcessLookupError):
            os.kill(owner["pid"], 0)  # ESRCH: the owner is dead
        # (a live owner would not raise)


# ---- templates ----


@dataclass
class Template:
    w: World
    fake: FakeReviewer
    call: Call
    ack: Ack | None = None
    prepare: Callable[[World], None] | None = None  # runs on every copied world before the server starts


@pytest.fixture(autouse=True)
def cleanups():
    kept: list[Callable[[], None]] = []
    global _kept
    _kept = kept
    yield
    for f in kept:
        f()


_kept: list[Callable[[], None]] = []


def keep(t):
    _kept.append(t.cleanup)
    return t


def start_template() -> Template:
    """A candidate with a consent envelope relayed: the call that answers it."""
    w = keep(make_world())
    fake = keep(make_fake_reviewer())
    commit_high(w)
    with with_client(fake, w) as c:
        args = {**RANGE, **consent_args(relay(c), "granted")}
    return Template(w, fake, Call("review_answer_consent", args))


def capture_template() -> Template:
    """A medium-risk lineage under review, its one reviewer slot forecast: the call that runs and admits it."""
    w = keep(make_world())
    fake = keep(make_fake_reviewer())
    commit_medium(w)
    with with_client(fake, w) as c:
        grant(c, w, relay(c))
        t = status(c)["next_transition"]
        args = lit(t["collect"]["arguments"])
        forecast = good(c.call(t["collect"]["command"], args))
        call = Call(t["collect"]["command"], {**args, "reviewer_run_acknowledged": True, "reviewer_run_binding": forecast["reviewer_run_binding"]})
    return Template(w, fake, call)


def ack_template() -> Template:
    """A low-risk lineage approved and waiting for its acknowledgement."""
    w = keep(make_world())
    fake = keep(make_fake_reviewer())
    commit_low(w)
    with with_client(fake, w) as c:
        ack = relay(c)["acknowledgement"]
    return Template(w, fake, Call("review_acknowledge_approved", dict(ack)), ack)


POINTS_CAP = 80


def sweep(t: Template, check: Callable[[Crash, int, str], None]) -> dict[str, Any]:
    """Every `before` point 1..n and `after` the last call, run four at a time."""
    count = crash_at(t.w, t.fake, t.call, 0, "before", t.prepare)
    try:
        assert count.died is False
        assert count.result.is_error is False, str(count.result)
        assert 3 <= count.n <= POINTS_CAP, f"fs calls under the common dir: {count.n}"
        points = [(i + 1, "before") for i in range(count.n)] + [(count.n, "after")]
        killed: list[int] = []
        lock = threading.Lock()

        def one(p):
            k, phase = p
            c = crash_at(t.w, t.fake, t.call, k, phase, t.prepare)
            try:
                assert c.died is True, f"k={k} {phase} ({count.labels[k - 1]}): the server was not killed"
                assert c.signal == "SIGKILL"
                with lock:
                    killed.append(k)
                check(c, k, f"{phase} #{k} {count.labels[k - 1]}")
            finally:
                c.w.cleanup()

        with ThreadPoolExecutor(4) as ex:
            list(ex.map(one, points))
        return {"n": count.n, "killed": len(killed), "labels": count.labels}
    finally:
        count.w.cleanup()


# ---- the sweeps ----


def test_kill_mid_start_at_every_fs_call():
    """kill -9 mid-START at every fs call: the authority stays readable, the restart converges on exactly one lineage"""
    t = start_template()

    def check(c: Crash, k: int, why: str) -> None:
        before = assert_authority(c.w, why)
        assert len(before.lineages) <= 1, f"{why}: {len(before.lineages)} lineages after one START"
        assert before.burned == []
        # restart: the same answer again
        with with_client(t.fake, c.w) as cl:
            again = good(cl.call(t.call.tool, {**t.call.args, "cwd": c.w.repo}))
            assert again["action"] in ("created", "replayed"), f"{why}: {again['action']}"
            assert again["state"] == "reviewing"
            assert len(again["selected_lenses"]) == 4
            st = status(cl)
            assert st["next_transition"]["reason_code"] == "reviewer_results_required"
            # an abandoned directory is reported, never hidden and never mistaken for a lineage
            inspected = good(cl.call("review_inspect", {"cwd": c.w.repo}))
            assert len(inspected["lineages"]) == 1, f"{why}: inspect lists the one real lineage"
            assert len(inspected["unreadable"]) == len(before.abandoned), f"{why}: inspect reports each abandoned directory"
        after = assert_authority(c.w, f"{why} (restarted)")
        assert len(after.lineages) == 1, f"{why}: exactly one lineage after the restart"
        assert len(after.abandoned) == len(before.abandoned), f"{why}: the restart does not multiply abandoned directories"
        assert_swept(c.w, why, False)
        assert_dead_locks(os.path.join(c.w.common_dir, "odd-plugin", "start"), f"{why} (start lock)", False)
        # an abandoned directory holds at most the temp file of the dead writer, never a state
        for lid in after.abandoned:
            files = os.listdir(os.path.join(c.w.common_dir, "odd-plugin", "review-transactions", "v2", lid))
            assert all(f.startswith(".atomic-") for f in files), f"{why}: {lid} holds {files}"

    r = sweep(t, check)
    assert r["killed"] == r["n"] + 1


# ---- the abandoned-lineage sweep ----

OLD_AT = time.time() - 2 * 3600


def sweep_id(n: int) -> str:
    return f"review-{n:016x}"


SWEEP_TEMP = ".atomic-4242-0123456789abcdef"
SWEPT = {"empty": [sweep_id(1), sweep_id(2)], "temps": [sweep_id(3), sweep_id(4)]}
LIVE = LIVE_LINEAGE


def plant_abandoned(w: World) -> None:
    """A live lineage plus four old abandoned directories (two empty, two with a temp), everything backdated two hours."""
    plant_live_lineage(w.common_dir)
    root = store_root_for(w.common_dir)
    for lid in [*SWEPT["empty"], *SWEPT["temps"]]:
        os.mkdir(os.path.join(root, lid), 0o700)
    for lid in SWEPT["temps"]:
        Path(root, lid, SWEEP_TEMP).write_text("x")
    for lid in [*SWEPT["empty"], *SWEPT["temps"], LIVE]:
        for f in os.listdir(os.path.join(root, lid)):
            backdate(os.path.join(root, lid, f), OLD_AT)
        backdate(os.path.join(root, lid), OLD_AT)


def listing(root: str, lid: str) -> list[str]:
    p = os.path.join(root, lid)
    return os.listdir(p) if os.path.exists(p) else []


def test_kill_mid_sweep_at_every_fs_call_of_start():
    """kill -9 mid-sweep at every fs call of START: no live lineage is lost, abandoned dirs are only ever removed whole or left as they were, the restart completes"""
    t = start_template()
    t.prepare = plant_abandoned
    live_bytes: dict[str, str] = {}

    def check(c: Crash, k: int, why: str) -> None:
        root = os.path.join(c.w.common_dir, "odd-plugin", "review-transactions", "v2")
        before = assert_authority(c.w, why)
        assert LIVE in before.lineages, f"{why}: the live lineage is gone"
        live = Path(root, LIVE, "review-state.json").read_text()
        live_bytes[live] = why
        assert len(live_bytes) == 1, f"{why}: the live state changed"
        for lid in SWEPT["empty"]:
            assert listing(root, lid) == [], f"{why}: {lid}"
        for lid in SWEPT["temps"]:
            files = listing(root, lid)
            assert all(f == SWEEP_TEMP for f in files), f"{why}: {lid} holds {files}"
        with with_client(t.fake, c.w) as cl:
            again = good(cl.call(t.call.tool, {**t.call.args, "cwd": c.w.repo}))
            assert again["action"] in ("created", "replayed"), f"{why}: {again['action']}"
            assert again["state"] == "reviewing"
        after = assert_authority(c.w, f"{why} (restarted)")
        assert len(after.lineages) == 2, f"{why}: the live lineage and exactly one new one"
        assert LIVE in after.lineages
        assert Path(root, LIVE, "review-state.json").read_text() == live, f"{why}: the live state is untouched by the restart"
        # the restart may only REPLAY the lineage the crashed START already made (no createState, so no sweep): leftovers are as before
        for lid in SWEPT["empty"]:
            assert listing(root, lid) == [], f"{why}: {lid} after the restart"
        for lid in SWEPT["temps"]:
            assert all(f == SWEEP_TEMP for f in listing(root, lid)), f"{why}: {lid} after the restart"

    r = sweep(t, check)
    assert r["killed"] == r["n"] + 1
    assert any(label.startswith("unlink ") for label in r["labels"]) and any(label.startswith("rmdir ") for label in r["labels"]), f"the sweep's unlink/rmdir were crashed: {r['labels']}"


def test_kill_mid_capture_at_every_fs_call():
    """kill -9 mid-capture at every fs call: no burn, no receipt, the restart reaches approval (or an explicit lost-token stop) and never consumes twice"""
    t = capture_template()
    outcomes: set[str] = set()

    def check(c: Crash, k: int, why: str) -> None:
        before = assert_authority(c.w, why)
        assert [before.burned, before.receipts] == [[], []], f"{why}: a capture never burns nor writes a receipt"
        assert len(before.lineages) == 1
        closed = False
        with with_client(t.fake, c.w) as cl:
            out = run_to_outcome(cl, lineage_id=before.lineages[0], cwd=c.w.repo)
            closed = out["outcome"] == "closed"
            outcomes.add(f"stopped:{out['reason_code']}" if out["outcome"] == "stopped" else out["outcome"])
            if out["outcome"] == "closed":
                assert out["acknowledgement"]["burned"] is True
            else:
                assert [out["outcome"], out.get("reason_code")] == ["stopped", "acknowledgement_token_unavailable"], f"{why}: {json.dumps(out)[:300]}"
        after = assert_authority(c.w, f"{why} (restarted)")
        assert len(after.lineages) == 1
        assert len(after.burned) == (1 if closed else 0), f"{why}: burned exactly when the restart closed the review"
        assert_swept(c.w, why, closed)  # a lost-token stop is read-only: the dead lock stays until the next mutation

    r = sweep(t, check)
    assert r["killed"] == r["n"] + 1
    assert "closed" in outcomes, f"no crash point restarted to a closed review ({outcomes})"
    assert "stopped:acknowledgement_token_unavailable" in outcomes, f"no crash point landed after the approval commit ({outcomes})"


def test_kill_mid_acknowledge_at_every_fs_call():
    """kill -9 mid-acknowledge at every fs call: receipt first, burn second; a retry with the same token completes; never two burns"""
    t = ack_template()
    states: set[str] = set()

    def check(c: Crash, k: int, why: str) -> None:
        before = assert_authority(c.w, why)
        assert len(before.lineages) == 1
        states.add(f"{'receipt' if before.receipts else 'no-receipt'}/{'burned' if before.burned else 'unburned'}")
        assert not (len(before.burned) > 0 and len(before.receipts) == 0)
        with with_client(t.fake, c.w) as cl:
            retry = cl.call(t.call.tool, {**t.call.args, "cwd": c.w.repo})
            if len(before.burned) == 0:
                assert retry.is_error is False, f"{why}: {json.dumps(retry.body)}"
            else:
                assert error_code(retry) == "target_already_acknowledged", f"{why}: an already burned lineage is refused"
        after = assert_authority(c.w, f"{why} (retried)")
        assert [len(after.lineages), len(after.burned), len(after.receipts)] == [1, 1, 1], f"{why}: exactly one burn and one receipt"
        assert_swept(c.w, why, True)

    r = sweep(t, check)
    assert r["killed"] == r["n"] + 1
    # the sweep crossed every phase of the ordering
    assert sorted(states) == ["no-receipt/unburned", "receipt/burned", "receipt/unburned"]


def test_kill_between_receipt_write_and_burn():
    """kill -9 BETWEEN the receipt write and the burn: the receipt is inert (not consumed, the delivery hook never denies), the same-token retry completes"""
    w = keep(make_world())
    fake = keep(make_fake_reviewer())
    commit_high(w)
    with with_client(fake, w) as c:
        a = approve_through_capture(c, w)
        ack = a["ack"]
        target = a["started"]["target_identity"]
    call = Call("review_acknowledge_approved", dict(ack))
    count = crash_at(w, fake, call, 0, "before")
    count.w.cleanup()
    renames = [i + 1 for i, label in enumerate(count.labels) if label.startswith("rename ")]
    assert len(renames) == 2, f"the acknowledgement renames twice (receipt, then state): {' | '.join(count.labels)}"
    crashed = crash_at(w, fake, call, renames[0], "after")  # right after the receipt reached its final name
    try:
        assert crashed.died is True
        a2 = assert_authority(crashed.w, "between receipt and burn")
        assert [len(a2.receipts), len(a2.burned)] == [1, 0], "the receipt is there, the state is not burned"
        assert is_target_consumed(crashed.w.common_dir, target) == "not_consumed"
        set_review_mode("enable", crashed.w)

        allow_push(crashed.w)

        def push():
            return run_hook("PreToolUse", {"session_id": "s", "cwd": crashed.w.repo, "tool_name": "Bash", "tool_input": {"command": "git push"}}, crashed.w)

        assert_never_denies(push()[1], "an inert receipt never makes the delivery hook deny")
        with with_client(fake, crashed.w) as c:
            done = acknowledge(c, crashed.w, ack)
            assert done["burned"] is True
        assert is_target_consumed(crashed.w.common_dir, target) == "consumed"
        assert push() == (0, ""), "the completed acknowledgement silences the notice"
        end = assert_authority(crashed.w, "completed")
        assert [len(end.lineages), len(end.burned), len(end.receipts)] == [1, 1, 1]
    finally:
        crashed.w.cleanup()


def test_receipt_check_is_what_makes_consumed():
    """the receipt check is what makes `consumed`: a burned lineage whose receipt was removed or altered is never consumed (the delivery hook never denies)"""
    w = keep(make_world())
    fake = keep(make_fake_reviewer())
    commit_high(w)
    with with_client(fake, w) as c:
        a = approve_through_capture(c, w)
        acknowledge(c, w, a["ack"])
        target = a["started"]["target_identity"]
        lineage = a["started"]["lineage_id"]
    d = copy_world(w)
    try:
        set_review_mode("enable", d)

        allow_push(d)

        def push():
            return run_hook("PreToolUse", {"session_id": "s", "cwd": d.repo, "tool_name": "Bash", "tool_input": {"command": "git push"}}, d)

        assert push() == (0, "")
        receipt_file = os.path.join(d.common_dir, "odd-plugin", "review-transactions", "v2", lineage, "review-receipt.json")
        original = Path(receipt_file).read_text()
        altered = re.sub(r'"candidate_tree":\s*"[0-9a-f]{40}"', f'"candidate_tree":"{"e" * 40}"', original)
        assert altered != original, "the receipt really changed"
        Path(receipt_file).write_text(altered)
        assert is_target_consumed(d.common_dir, target) != "consumed", "an altered receipt does not verify"
        assert_never_denies(push()[1], "altered receipt")
        os.remove(receipt_file)
        assert is_target_consumed(d.common_dir, target) != "consumed", "no receipt, no consumption"
        assert_never_denies(push()[1], "no receipt")
    finally:
        d.cleanup()
