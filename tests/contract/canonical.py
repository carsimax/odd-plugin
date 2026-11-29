"""Test-only reference canonical JSON and domain hash, derived independently of any implementation (sorted keys in UTF-16 code unit
order, no whitespace, JSON text for scalars; hash = sha256 of "odd-claude.<domain>/v<version>\\0<canonical text>")."""
import hashlib
import json
from typing import Any


def canonical_json(v: Any) -> str:
    if isinstance(v, list):
        return "[" + ",".join(canonical_json(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{" + ",".join(f"{json.dumps(k, ensure_ascii=False)}:{canonical_json(v[k])}" for k in sorted(v, key=lambda s: s.encode("utf-16-be"))) + "}"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))  # JSON.stringify(1.0) is "1"
    return json.dumps(v, ensure_ascii=False)


def domain_hash(domain: str, version: int, v: Any) -> str:
    return "sha256:" + hashlib.sha256(f"odd-claude.{domain}/v{version}\0{canonical_json(v)}".encode("utf-8")).hexdigest()
