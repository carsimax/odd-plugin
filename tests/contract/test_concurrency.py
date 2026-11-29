"""N independent MCP server processes (separate stdio clients) race START and the acknowledgement on the SAME candidate. Exactly one
lineage is created, exactly one burn and one receipt happen, and every loser gets a typed answer (never an internal error).
Stress is bounded: ROUNDS rounds of CLIENTS processes per race, every round on a fresh copy of a template world."""
import json
from concurrent.futures import ThreadPoolExecutor

from .harness import (
    RANGE, FakeReviewer, McpClient, World, commit_high, commit_low, consent_args, copy_world, lineage_dirs, make_fake_reviewer, make_world, store_files, with_client,
)
from .scenarios import relay
from .store import is_target_consumed, read_state

CLIENTS = 6
ROUNDS = 3


def race(template: World, fake: FakeReviewer, call):
    """Spawns CLIENTS servers on a copy of `template`, fires `call` from all of them at once, closes them and returns the answers."""
    w = copy_world(template)
    clients = [McpClient(fake, w) for _ in range(CLIENTS)]
    try:
        with ThreadPoolExecutor(CLIENTS) as ex:
            list(ex.map(lambda c: c.initialize(), clients))
            tool, args = call(w)
            answers = list(ex.map(lambda c: c.call(tool, args), clients))
        return w, answers
    finally:
        for c in clients:
            assert c.close() == 0
            assert c.stderr == "", "no server writes to stderr"


def assert_no_debris(w: World) -> None:
    left = [f for f in store_files(w.common_dir) if ".atomic-" in f]
    assert left == [], "no temp file survives a clean race"


def test_six_clients_start_same_low_risk_candidate_at_once():
    """6 clients START the same low-risk candidate at once: one lineage, one acknowledgement works, the rest are replays"""
    w = make_world()
    fake = make_fake_reviewer()
    try:
        commit_low(w)
        for rnd in range(ROUNDS):
            r, answers = race(w, fake, lambda _w: ("review_start", dict(RANGE)))
            try:
                for a in answers:
                    assert a.is_error is False, json.dumps(a.body)[:300]
                lineages = lineage_dirs(r.common_dir)
                assert len(lineages) == 1, f"round {rnd}: one lineage, got {lineages}"
                actions = sorted(a.body["action"] for a in answers)
                assert all(x in ("closed", "replayed") for x in actions), f"round {rnd}: {actions}"
                assert len([x for x in actions if x == "closed"]) >= 1, f"round {rnd}: someone created it"
                assert len({a.body["lineage_id"] for a in answers}) == 1, "every client names the same lineage"
                assert len({a.body["target_identity"] for a in answers}) == 1
                assert len([a for a in answers if "acknowledgement" in a.body]) == 1, "the one-shot token is handed out exactly once"
                assert_no_debris(r)
            finally:
                r.cleanup()
    finally:
        w.cleanup()
        fake.cleanup()


def test_six_clients_answer_same_consent_at_once():
    """6 clients answer the same consent at once: exactly one lineage for the candidate"""
    w = make_world()
    fake = make_fake_reviewer()
    try:
        commit_high(w)
        with with_client(fake, w) as c:
            args = {**RANGE, **consent_args(relay(c), "granted")}
        for rnd in range(ROUNDS):
            r, answers = race(w, fake, lambda cw: ("review_answer_consent", {**args, "cwd": cw.repo}))
            try:
                for a in answers:
                    assert a.is_error is False, json.dumps(a.body)[:300]
                lineages = lineage_dirs(r.common_dir)
                assert len(lineages) == 1, f"round {rnd}: one lineage, got {lineages}"
                actions = [a.body["action"] for a in answers]
                assert len([x for x in actions if x == "created"]) == 1, f"round {rnd}: exactly one creator: {actions}"
                assert all(x in ("created", "replayed") for x in actions)
                assert sorted({a.body["lineage_id"] for a in answers}) == [lineages[0]]
                assert read_state(r.common_dir, lineages[0])["state"] == "reviewing"
                assert_no_debris(r)
            finally:
                r.cleanup()
    finally:
        w.cleanup()
        fake.cleanup()


def test_six_clients_acknowledge_same_approval_at_once():
    """6 clients acknowledge the same approval with the same token at once: exactly one burn, one receipt, typed refusals for the rest"""
    w = make_world()
    fake = make_fake_reviewer()
    try:
        commit_low(w)
        with with_client(fake, w) as c:
            ack = relay(c)["acknowledgement"]
        for rnd in range(ROUNDS):
            r, answers = race(w, fake, lambda cw: ("review_acknowledge_approved", {**ack, "cwd": cw.repo}))
            try:
                ok = [a for a in answers if not a.is_error]
                assert len(ok) == 1, f"round {rnd}: exactly one burn, got {len(ok)}: {json.dumps([a.body.get('error', {}).get('code') or a.body.get('outcome') for a in answers])}"
                for a in [x for x in answers if x.is_error]:
                    assert a.body["error"]["code"] in ("target_already_acknowledged", "concurrent_update"), f"round {rnd}: refusal {json.dumps(a.body['error'])}"
                assert ok[0].body["burned"] is True
                lineages = lineage_dirs(r.common_dir)
                assert len(lineages) == 1
                rec = read_state(r.common_dir, lineages[0])
                assert rec["burned"] is True
                assert is_target_consumed(r.common_dir, rec["target_identity"]) == "consumed"
                assert len([f for f in store_files(r.common_dir) if f.endswith("review-receipt.json")]) == 1, "one receipt"
                assert_no_debris(r)
            finally:
                r.cleanup()
    finally:
        w.cleanup()
        fake.cleanup()


def test_start_and_acknowledge_race_on_one_low_risk_candidate():
    """START and acknowledge race on one low-risk candidate: a loser of the START never invalidates the winner's burn"""
    w = make_world()
    fake = make_fake_reviewer()
    try:
        commit_low(w)
        with with_client(fake, w) as c:
            ack = relay(c)["acknowledgement"]
        for rnd in range(ROUNDS):
            r = copy_world(w)
            clients = [McpClient(fake, r) for _ in range(CLIENTS)]
            try:
                with ThreadPoolExecutor(CLIENTS) as ex:
                    list(ex.map(lambda c: c.initialize(), clients))
                    answers = list(ex.map(
                        lambda ic: ic[1].call("review_acknowledge_approved", {**ack, "cwd": r.repo}) if ic[0] % 2 == 0 else ic[1].call("review_start", dict(RANGE)),
                        enumerate(clients),
                    ))
                burns = [a for i, a in enumerate(answers) if i % 2 == 0 and not a.is_error]
                assert len(burns) == 1, f"round {rnd}: exactly one burn"
                lineages = lineage_dirs(r.common_dir)
                assert len(lineages) == 1, f"round {rnd}: START never opens a second lineage for a candidate that has one ({lineages})"
                for i, a in enumerate(answers):
                    if i % 2 == 1 and a.is_error:
                        assert a.body["error"]["code"] == "target_already_acknowledged", f"round {rnd}: START refusal {json.dumps(a.body['error'])}"
                assert is_target_consumed(r.common_dir, read_state(r.common_dir, lineages[0])["target_identity"]) == "consumed"
                assert_no_debris(r)
            finally:
                for c in clients:
                    assert c.close() == 0
                r.cleanup()
    finally:
        w.cleanup()
        fake.cleanup()
