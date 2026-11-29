"""Tiny dependency-free JSON Schema (draft 2020-12 subset) validator. Supports only the keywords the vendored review contract schemas
use. A schema that uses any other validation keyword raises SchemaError instead of silently passing."""
import json
import os
import re
from dataclasses import dataclass, field, replace
from typing import Any, Callable
from urllib.parse import unquote

from .canonical import canonical_json


class SchemaError(Exception):
    pass


ANNOTATIONS = {"$schema", "$id", "$comment", "$defs", "title", "description", "examples", "default", "maxContains", "minContains"}
KEYWORDS = ANNOTATIONS | {
    "$ref", "type", "enum", "const", "pattern", "minLength", "maxLength", "minimum", "maximum", "required", "properties",
    "additionalProperties", "dependentRequired", "items", "prefixItems", "minItems", "maxItems", "uniqueItems", "contains", "allOf",
    "anyOf", "oneOf", "not", "if", "then", "else",
}


@dataclass
class Ctx:
    doc: Any
    base: str
    load: Callable[[str], Any]
    docs: dict[str, Any]
    regex: dict[str, "re.Pattern[str]"] = field(default_factory=dict)


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def type_of(v: Any) -> str:
    if v is None:
        return "null"
    if isinstance(v, list):
        return "array"
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, int) or (isinstance(v, float) and v.is_integer()):
        return "integer"
    if isinstance(v, float):
        return "number"
    if isinstance(v, str):
        return "string"
    return "object"


def matches_type(v: Any, t: str) -> bool:
    actual = type_of(v)
    return actual == t or (t == "number" and actual == "integer")


def same(a: Any, b: Any) -> bool:
    return canonical_json(a) == canonical_json(b)


def pointer(doc: Any, ptr: str) -> Any:
    if ptr == "":
        return doc
    if not ptr.startswith("/"):
        raise SchemaError(f'Unsupported $ref fragment "#{ptr}"')
    cur = doc
    for raw in ptr[1:].split("/"):
        seg = unquote(raw).replace("~1", "/").replace("~0", "~")
        if isinstance(cur, list):
            cur = cur[int(seg)] if seg.isdigit() and int(seg) < len(cur) else None
        elif isinstance(cur, dict):
            cur = cur.get(seg)
        else:
            cur = None
        if cur is None:
            raise SchemaError(f'Unresolvable $ref pointer "#{ptr}"')
    return cur


def resolve_ref(ref: str, ctx: Ctx) -> tuple[Any, Ctx]:
    file, _, frag = ref.partition("#")
    nxt = ctx
    if file != "":
        ident = os.path.normpath(os.path.join(os.path.dirname(ctx.base), file))
        if ident not in ctx.docs:
            ctx.docs[ident] = ctx.load(ident)
        nxt = replace(ctx, doc=ctx.docs[ident], base=ident)
    return pointer(nxt.doc, frag), nxt


def compile_re(pattern: str, ctx: Ctx) -> "re.Pattern[str]":
    if pattern not in ctx.regex:
        ctx.regex[pattern] = re.compile(pattern)
    return ctx.regex[pattern]


def check(schema: Any, value: Any, path: str, ctx: Ctx, errs: list[str]) -> None:
    if schema is True:
        return
    if schema is False:
        errs.append(f"{path}: schema is false")
        return
    if not isinstance(schema, dict):
        raise SchemaError(f"Invalid schema at {path or '/'}")
    for k in schema:
        if k not in KEYWORDS:
            raise SchemaError(f'Unsupported schema keyword "{k}"')

    def fail(msg: str) -> None:
        errs.append(f"{path}: {msg}")

    def valid(s: Any, v: Any = value) -> bool:
        sub: list[str] = []
        check(s, v, path, ctx, sub)
        return len(sub) == 0

    if isinstance(schema.get("$ref"), str):
        target, rctx = resolve_ref(schema["$ref"], ctx)
        check(target, value, path, rctx, errs)
    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(matches_type(value, t) for t in types):
            fail(f"expected type {'|'.join(types)}, got {type_of(value)}")
    if isinstance(schema.get("enum"), list) and not any(same(e, value) for e in schema["enum"]):
        fail("not one of the allowed values")
    if "const" in schema and not same(schema["const"], value):
        fail("does not equal the required constant")

    if isinstance(value, str):
        n = len(value)
        if _is_num(schema.get("minLength")) and n < schema["minLength"]:
            fail(f"shorter than {schema['minLength']}")
        if _is_num(schema.get("maxLength")) and n > schema["maxLength"]:
            fail(f"longer than {schema['maxLength']}")
        if isinstance(schema.get("pattern"), str) and not compile_re(schema["pattern"], ctx).search(value):
            fail(f"does not match pattern {schema['pattern']}")
    if _is_num(value):
        if _is_num(schema.get("minimum")) and value < schema["minimum"]:
            fail(f"below minimum {schema['minimum']}")
        if _is_num(schema.get("maximum")) and value > schema["maximum"]:
            fail(f"above maximum {schema['maximum']}")

    if isinstance(value, dict):
        for key in schema.get("required") or []:
            if key not in value:
                fail(f'missing required property "{key}"')
        props = schema["properties"] if isinstance(schema.get("properties"), dict) else {}
        for key, sub in props.items():
            if key in value:
                check(sub, value[key], f"{path}/{key}", ctx, errs)
        if "additionalProperties" in schema:
            for key in value:
                if key in props:
                    continue
                if schema["additionalProperties"] is False:
                    errs.append(f"{path}/{key}: additional property not allowed")
                else:
                    check(schema["additionalProperties"], value[key], f"{path}/{key}", ctx, errs)
        if isinstance(schema.get("dependentRequired"), dict):
            for key, needed in schema["dependentRequired"].items():
                if key not in value:
                    continue
                for n in needed:
                    if n not in value:
                        fail(f'"{key}" requires "{n}"')

    if isinstance(value, list):
        if _is_num(schema.get("minItems")) and len(value) < schema["minItems"]:
            fail(f"fewer than {schema['minItems']} items")
        if _is_num(schema.get("maxItems")) and len(value) > schema["maxItems"]:
            fail(f"more than {schema['maxItems']} items")
        if schema.get("uniqueItems") is True:
            seen: set[str] = set()
            for item in value:
                key = canonical_json(item)
                if key in seen:
                    fail("items are not unique")
                    break
                seen.add(key)
        prefix = schema["prefixItems"] if isinstance(schema.get("prefixItems"), list) else []
        for i, sub in enumerate(prefix):
            if i < len(value):
                check(sub, value[i], f"{path}/{i}", ctx, errs)
        if "items" in schema:
            for i in range(len(prefix), len(value)):
                check(schema["items"], value[i], f"{path}/{i}", ctx, errs)
        if "contains" in schema:
            lo = schema["minContains"] if _is_num(schema.get("minContains")) else 1
            hi = schema["maxContains"] if _is_num(schema.get("maxContains")) else float("inf")
            n = sum(1 for item in value if valid(schema["contains"], item))
            if n < lo:
                fail(f'fewer than {lo} items match "contains"')
            if n > hi:
                fail(f'more than {hi} items match "contains"')

    if isinstance(schema.get("allOf"), list):
        for s in schema["allOf"]:
            check(s, value, path, ctx, errs)
    if isinstance(schema.get("anyOf"), list) and not any(valid(s) for s in schema["anyOf"]):
        fail("matches none of anyOf")
    if isinstance(schema.get("oneOf"), list):
        n = sum(1 for s in schema["oneOf"] if valid(s))
        if n != 1:
            fail(f"matches {n} of oneOf, expected exactly 1")
    if "not" in schema and valid(schema["not"]):
        fail('matches a "not" schema')
    if "if" in schema:
        if valid(schema["if"]):
            if "then" in schema:
                check(schema["then"], value, path, ctx, errs)
        elif "else" in schema:
            check(schema["else"], value, path, ctx, errs)


def validate(schema: Any, value: Any, base: str, load: Callable[[str], Any]) -> list[str]:
    """The list of violations ("<instance path>: <message>"); empty means valid."""
    errs: list[str] = []
    check(schema, value, "", Ctx(doc=schema, base=base, load=load, docs={base: schema}), errs)
    return errs


def validate_file(schema_file: str, value: Any) -> list[str]:
    file = os.path.abspath(schema_file)

    def load(ident: str) -> Any:
        with open(ident, encoding="utf-8") as f:
            return json.load(f)

    return validate(load(file), value, file, load)
