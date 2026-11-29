"""Test-only, read-only view of the persisted review store, as files on disk: <git-common-dir>/odd-plugin/review-transactions/v2/<lineage>/
{review-state.json, review-receipt.json}. It re-derives what the contract says about those files (state revision, receipt hash,
consumption = burned state + a valid matching receipt) without importing any product module."""
import json
import os
import re
from datetime import datetime
from typing import Any

from .canonical import canonical_json, domain_hash

LINEAGE_RE = re.compile(r"^review-[0-9a-f]{16}$")
SHA_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
TREE_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
TIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$")
LENSES = ["risk", "resilience", "readability", "reliability"]
RECEIPT_SCHEMA = "odd-claude.review-receipt/v1"


class StoreNotFoundError(Exception):
    pass


def store_root_for(common_dir: str) -> str:
    return os.path.join(common_dir, "odd-plugin", "review-transactions", "v2")


def read_state(common_dir: str, lineage: str) -> dict[str, Any]:
    """The decoded state of a lineage; raises StoreNotFoundError when it has none, a plain Exception when the record does not verify."""
    file = os.path.join(store_root_for(common_dir), lineage, "review-state.json")
    if not os.path.exists(file):
        raise StoreNotFoundError(file)
    with open(file, encoding="utf-8") as f:
        record = json.load(f)
    if record.get("lineage_id") != lineage:
        raise Exception(f"{file}: record belongs to {record.get('lineage_id')}")
    rest = {k: v for k, v in record.items() if k != "revision"}
    if record.get("revision") != domain_hash("review-state", 2, rest):
        raise Exception(f"{file}: revision does not match the record content")
    return record


def read_receipt(common_dir: str, lineage: str) -> dict[str, Any]:
    file = os.path.join(store_root_for(common_dir), lineage, "review-receipt.json")
    if not os.path.exists(file):
        raise StoreNotFoundError(file)
    with open(file, encoding="utf-8") as f:
        return json.load(f)


def list_lineages(common_dir: str) -> list[str]:
    root = store_root_for(common_dir)
    if not os.path.exists(root):
        return []
    return sorted(n for n in os.listdir(root) if LINEAGE_RE.match(n) and os.path.isdir(os.path.join(root, n)) and not os.path.islink(os.path.join(root, n)))


RECEIPT_KEYS = [
    "schema", "lineage_id", "target_identity", "projection", "base_tree", "candidate_tree", "approved_revision",
    "burned_at", "selected_lenses", "risk_level", "ledger_hash", "evidence_hash", "burn_receipt", "receipt_hash",
]


def validate_receipt(inp: Any) -> tuple[bool, Any]:
    """Strict structural validation plus recomputation of `receipt_hash`: (True, receipt) or (False, errors)."""
    if not isinstance(inp, dict):
        return False, ["receipt must be an object"]
    o = inp
    errors = [f"unknown field {k}" for k in o if k not in RECEIPT_KEYS] + [f"missing field {k}" for k in RECEIPT_KEYS if k not in o]
    if errors:
        return False, errors

    def sha(k: str) -> bool:
        return isinstance(o[k], str) and SHA_RE.match(o[k]) is not None

    if o["schema"] != RECEIPT_SCHEMA:
        errors.append(f"schema must be {RECEIPT_SCHEMA}")
    if not isinstance(o["lineage_id"], str) or not LINEAGE_RE.match(o["lineage_id"]):
        errors.append("lineage_id must match review-<16 hex>")
    for k in ["target_identity", "approved_revision", "ledger_hash", "evidence_hash", "burn_receipt", "receipt_hash"]:
        if not sha(k):
            errors.append(f"{k} must be sha256:<64 hex>")
    if o["projection"] not in ("workspace", "staged"):
        errors.append("projection must be workspace or staged")
    for k in ["base_tree", "candidate_tree"]:
        if not isinstance(o[k], str) or not TREE_RE.match(o[k]):
            errors.append(f"{k} must be a tree id")
    if not isinstance(o["burned_at"], str) or not TIME_RE.match(o["burned_at"]) or not _parses(o["burned_at"]):
        errors.append("burned_at must be a UTC RFC 3339 timestamp")
    if o["risk_level"] not in ("low", "medium", "high"):
        errors.append("risk_level must be low, medium or high")
    if not isinstance(o["selected_lenses"], list) or not all(isinstance(x, str) and x in LENSES for x in o["selected_lenses"]):
        errors.append("selected_lenses must be a list of known lenses")
    if not errors:
        body = {k: v for k, v in o.items() if k != "receipt_hash"}
        if o["receipt_hash"] != domain_hash("review-receipt", 1, body):
            errors.append("receipt_hash does not match the receipt content")
    return (False, errors) if errors else (True, o)


def _parses(ts: str) -> bool:
    try:
        datetime.fromisoformat(ts)
        return True
    except ValueError:
        return False


def is_target_consumed(common_dir: str, target_identity: str) -> str:
    """`consumed`: a burned, approved lineage for the target has a valid receipt matching its burned state. `unknown`: no such receipt,
    and some lineage could not be proven. A receipt alone, without a burned state, never counts. Returns the status."""
    receipts = 0
    problems = 0
    for lineage in list_lineages(common_dir):
        try:
            state = read_state(common_dir, lineage)
        except StoreNotFoundError:
            continue
        except Exception:
            problems += 1
            continue
        if state.get("target_identity") != target_identity or state.get("state") != "approved" or not state.get("burned"):
            continue
        try:
            raw = read_receipt(common_dir, lineage)
        except Exception:
            problems += 1
            continue
        ok, r = validate_receipt(raw)
        if not ok:
            problems += 1
            continue
        same = (
            r["lineage_id"] == lineage and r["target_identity"] == state["target_identity"] and r["burn_receipt"] == state.get("burn_receipt")
            and r["burned_at"] == state.get("updated_at") and r["candidate_tree"] == state.get("candidate_tree") and r["base_tree"] == state.get("base_tree")
            and r["projection"] == state.get("projection") and r["risk_level"] == state.get("risk_level")
            and canonical_json(r["selected_lenses"]) == canonical_json(state.get("selected_lenses"))
            and r["ledger_hash"] == state.get("ledger_hash") and r["evidence_hash"] == state.get("evidence_hash")
            and r["approved_revision"] == state.get("approved_revision")
        )
        if same:
            receipts += 1
        else:
            problems += 1
    return "consumed" if receipts > 0 else "unknown" if problems > 0 else "not_consumed"


# ---- planting (crash sweep fixtures) ----

# `review-state.json` of a medium-risk `reviewing` lineage `review-000000000000feed`, byte for byte what the store writes (captured from the v9 implementation).
LIVE_LINEAGE = "review-000000000000feed"
LIVE_STATE = (
    '{"admitted_role_results":[],"base_tree":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb","burned":false,"candidate_tree":"cccccccccccccccccccccccccccccccccccccccc",'
    '"correction_attempts":0,"correction_budget":4,"correction_budget_policy":"floor_two","created_at":"2026-11-19T10:00:00.000Z","findings":[],'
    '"fix_finding_ids":[],"lineage_id":"review-000000000000feed","original_changed_lines":8,"projection":"workspace","revision":"sha256:402a9e3e167bccfd234188bc234eb19f88a5ad786e0745a0aed19555f4bdc91f",'
    '"risk_level":"medium","schema":"odd-claude.review-state/v2","selected_lenses":["reliability"],"state":"reviewing",'
    '"target_identity":"sha256:7777777777777777777777777777777777777777777777777777777777777777","updated_at":"2026-11-19T10:00:00.000Z"}\n'
)


def plant_live_lineage(common_dir: str) -> None:
    """Creates the store directories (0700) and the live lineage as the store lays them out."""
    path = common_dir
    for part in ["odd-plugin", "review-transactions", "v2"]:
        path = os.path.join(path, part)
        if not os.path.exists(path):
            os.mkdir(path, 0o700)
    d = os.path.join(path, LIVE_LINEAGE)
    os.mkdir(d, 0o700)
    fd = os.open(os.path.join(d, "review-state.json"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(LIVE_STATE)


def backdate(path: str, at: float) -> None:
    os.utime(path, (at, at))
