"""Judgment Day fix-dispatch admission: port of `rejectInvalidJudgmentDayFixDispatch` and its helpers (gentle-shell extensions/gentle-ai.ts,
lines 575-801) plus the `## Allowed edit surfaces` validity check of lib/bounded-writer-admission.ts.

`reject_invalid_fix_dispatch(tool_input)` returns None when the dispatch is admitted, else the rejection reason: the generic first line
(prefixed by the severity explanation when a severity is the problem) then one line per failed clause. Messages are upstream's verbatim, with
one host substitution: the Agent tool names the agent with `subagent_type: "odd-jd-fix"` where upstream's `subagent_run` says `agent: "jd-fix-agent"`,
and the dispatch text is the Agent tool's `prompt` (upstream: `task` and `context`)."""
import json
import re
import unicodedata

from ..js import js_stringify

FIX_AGENT_NAME = "odd-jd-fix"
ACTIVATION_HEADING = "## Judgment Day activation"
ACTIVATION_SENTENCE = "User explicitly requested Judgment Day."
SEVERE_IDS_HEADING = "## Exact authorized severe IDs"
CORRECTION_BATCH_HEADING = "## Judgment Day correction batch"
FROZEN_ROWS_HEADING = "## Exact frozen finding rows"
EDIT_SURFACES_HEADING = "## Allowed edit surfaces"
SECTION_HEADINGS = (ACTIVATION_HEADING, SEVERE_IDS_HEADING, CORRECTION_BATCH_HEADING, FROZEN_ROWS_HEADING, EDIT_SURFACES_HEADING)
ROW_FIELDS = ("id", "lens", "location", "severity", "status_at_freeze", "evidence_class", "evidence_claim")
FROZEN_SEVERITIES = ("BLOCKER", "CRITICAL", "WARNING", "SUGGESTION")

SEVERE_ID_ENTRY = re.compile(r"- `(JD-[A-Z][A-Z0-9]*-[0-9]+)`")
CORRECTION_ROUND_ENTRY = re.compile(r"Round: [12] of 2\.")
LEDGER_SHA256_ENTRY = re.compile(r"Frozen ledger SHA-256: `([0-9a-f]{64})`")
# JS multiline `^` and `$` also see \r, U+2028 and U+2029 as line ends.
_LS = "\r\n  "
_START, _END = rf"(?:(?<=[{_LS}])|\A)", rf"(?=[{_LS}]|\Z)"
_NEXT_HEADING = re.compile(_START + r" {0,3}#{1,6} ")
_MALFORMED_HEADING = re.compile(r" {0,3}#{1,6} (?:Judgment Day activation|Exact authorized severe IDs|Judgment Day correction batch|Exact frozen finding rows)[ \t]*", re.I)

REJECTION = (
    'Judgment Day fix dispatch requires exactly one `subagent_type: "odd-jd-fix"`, one exact `## Judgment Day activation` section containing only '
    "`User explicitly requested Judgment Day.`, one non-empty unique canonical `## Exact authorized severe IDs` section, one exact "
    "`## Judgment Day correction batch` section with `Round: 1 of 2.` or `Round: 2 of 2.` and the matching canonical lowercase SHA-256 of one exact "
    "`## Exact frozen finding rows` section whose BLOCKER/CRITICAL open Judgment Day rows equal the authorized IDs in the same order, and the "
    "existing exact `## Allowed edit surfaces` guard. The parent must provide the canonical bounded dispatch; do not infer activation, "
    "authorization, or frozen findings."
)


def _canonical_hash(value) -> str:
    from ...review.canonical import canonical_json  # lazy: the hook loads the canonical form only for an odd-jd-fix launch
    import hashlib

    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _json_loads(text: str):
    def refuse(c):
        raise ValueError(c)

    return json.loads(text, parse_constant=refuse)  # JSON.parse rejects NaN and Infinity


def _section_bodies(value: str, heading: str) -> list[list[str]]:
    out = []
    for m in re.finditer(_START + re.escape(heading) + _END, value):
        body = value[m.end():]
        nxt = _NEXT_HEADING.search(body)
        out.append([line for line in re.split(r"\r?\n", body[: nxt.start() if nxt else None]) if line])
    return out


def _non_empty(value) -> bool:
    return isinstance(value, str) and value.strip() != ""


def _severe_ids(entries: list[str]) -> list[str] | None:
    ids = [m.group(1) if (m := SEVERE_ID_ENTRY.fullmatch(e)) else None for e in entries]
    return ids if ids and all(i is not None for i in ids) and len(set(ids)) == len(ids) else None


def _batch_hash(entries: list[str]) -> str | None:
    if len(entries) != 2 or not CORRECTION_ROUND_ENTRY.fullmatch(entries[0]):
        return None
    m = LEDGER_SHA256_ENTRY.fullmatch(entries[1])
    return m.group(1) if m else None


def _canonical_row(row) -> bool:
    return (
        isinstance(row, dict) and len(row) == len(ROW_FIELDS) and all(f in row for f in ROW_FIELDS)
        and _non_empty(row["id"]) and SEVERE_ID_ENTRY.fullmatch(f"- `{row['id']}`") is not None
        and row["lens"] == "judgment-day" and _non_empty(row["location"]) and row["severity"] in ("BLOCKER", "CRITICAL")
        and row["status_at_freeze"] == "open" and _non_empty(row["evidence_class"]) and _non_empty(row["evidence_claim"])
    )


def _parse_rows(entries: list[str], authorized_ids: list[str]) -> list[dict] | None:
    if len(entries) != len(authorized_ids):
        return None
    rows = []
    for entry in entries:
        try:
            row = _json_loads(entry)
        except ValueError:
            return None
        if not _canonical_row(row):
            return None
        rows.append(row)
    ids = [r["id"] for r in rows]
    return rows if len(set(ids)) == len(ids) and ids == authorized_ids else None


def _has_section_order(dispatch: str) -> bool:
    previous = -1
    for heading in SECTION_HEADINGS:
        matches = list(re.finditer(_START + re.escape(heading) + _END, dispatch))
        if len(matches) != 1 or matches[0].start() <= previous:
            return False
        previous = matches[0].start()
    return True


def _has_canonical_activation(dispatch: str) -> bool:
    malformed = any(
        _MALFORMED_HEADING.fullmatch(line) and line not in (ACTIVATION_HEADING, SEVERE_IDS_HEADING, CORRECTION_BATCH_HEADING, FROZEN_ROWS_HEADING)
        for line in re.split(r"\r?\n", dispatch)
    )
    activation = _section_bodies(dispatch, ACTIVATION_HEADING)
    ids_b = _section_bodies(dispatch, SEVERE_IDS_HEADING)
    batch_b = _section_bodies(dispatch, CORRECTION_BATCH_HEADING)
    rows_b = _section_bodies(dispatch, FROZEN_ROWS_HEADING)
    ids = _severe_ids(ids_b[0]) if len(ids_b) == 1 else None
    declared = _batch_hash(batch_b[0]) if len(batch_b) == 1 else None
    rows = _parse_rows(rows_b[0], ids) if ids is not None and len(rows_b) == 1 else None
    return (
        not malformed and _has_section_order(dispatch) and len(activation) == 1 and activation[0] == [ACTIVATION_SENTENCE]
        and ids is not None and declared is not None and rows is not None and declared == _canonical_hash(rows)
    )


def _severity_rejection(dispatch: str) -> str | None:
    """Explain a denied classification; never rewrite rows or change admission."""
    bodies = _section_bodies(dispatch, FROZEN_ROWS_HEADING)
    if len(bodies) != 1:
        return None
    for entry in bodies[0]:
        try:
            row = _json_loads(entry)
        except ValueError:
            return None
        if not isinstance(row, dict) or not isinstance(row.get("severity"), str):
            return None
        if row["severity"] in ("BLOCKER", "CRITICAL"):
            continue
        severity = js_stringify(row["severity"][:64])
        classification = (
            f"Judgment Day severity {severity} is informational and not eligible for fix dispatch."
            if row["severity"] in FROZEN_SEVERITIES
            else f"Unsupported Judgment Day severity {severity}. Allowed judge severities: {', '.join(FROZEN_SEVERITIES)}."
        )
        return f"{classification} Fix dispatch accepts only BLOCKER or CRITICAL. Re-evaluate through the authorized Judgment Day flow; never rename or promote a severity to gain admission."
    return None


def _row_shape_diagnostic(index: int) -> str:
    return (
        f"Frozen finding row {index} is not canonical: it must be one JSON object per line with exactly the fields {', '.join(ROW_FIELDS)}, "
        "lens `judgment-day`, severity BLOCKER or CRITICAL, status_at_freeze `open`, and non-empty text fields."
    )


def _clause_diagnostics(dispatch: str) -> list[str]:
    """One line per failed clause; read-only explanation, never changes admission."""
    lines: list[str] = []
    if not _has_section_order(dispatch):
        lines.append("Dispatch sections are missing, duplicated, malformed or out of order; required exact headings in order: " + ", ".join(f"`{h}`" for h in SECTION_HEADINGS) + ".")
    activation = _section_bodies(dispatch, ACTIVATION_HEADING)
    if len(activation) == 1 and activation[0] != [ACTIVATION_SENTENCE]:
        lines.append(f"The `{ACTIVATION_HEADING}` section must contain only `{ACTIVATION_SENTENCE}`.")
    id_b = _section_bodies(dispatch, SEVERE_IDS_HEADING)
    id_entries = id_b[0] if len(id_b) == 1 else None
    authorized = _severe_ids(id_entries) if id_entries is not None else None
    if id_entries is not None:
        invalid = [e for e in id_entries if not SEVERE_ID_ENTRY.fullmatch(e)]
        if invalid:
            shown = ", ".join(f"`{re.sub(r'^- `?|`$', '', e)[:64]}`" for e in invalid)
            lines.append(f"Invalid authorized ID(s) {shown}: IDs must match `JD-[A-Z][A-Z0-9]*-\\d+` (the lens-letter segment is mandatory), for example `JD-A-001`.")
        elif authorized is None:
            lines.append("Authorized IDs must be a non-empty list of unique IDs.")
    batch = _section_bodies(dispatch, CORRECTION_BATCH_HEADING)
    declared = _batch_hash(batch[0]) if len(batch) == 1 else None
    if len(batch) == 1 and declared is None:
        lines.append(f"The `{CORRECTION_BATCH_HEADING}` section must be exactly `Round: 1 of 2.` or `Round: 2 of 2.` followed by `Frozen ledger SHA-256: \\`<64 lowercase hex>\\``.")
    row_b = _section_bodies(dispatch, FROZEN_ROWS_HEADING)
    if len(row_b) != 1:
        return lines
    usable, parsed = True, []
    for index, entry in enumerate(row_b[0]):
        try:
            row = _json_loads(entry)
        except ValueError:
            row = None
        parsed.append(row)
        if not _canonical_row(row):
            usable = False
            lines.append(_row_shape_diagnostic(index + 1))
    if not usable or authorized is None:
        return lines
    row_ids = [str(r["id"]) for r in parsed]
    rows = _parse_rows(row_b[0], authorized)
    if rows is None:
        lines.append(f"Authorized IDs ({', '.join(authorized)}) must equal the BLOCKER/CRITICAL open frozen row IDs ({', '.join(row_ids)}) in the same order, one row per ID, no duplicates.")
    elif declared is not None and declared != _canonical_hash(rows):
        lines.append(
            f"Frozen ledger SHA-256 mismatch: declared `{declared}`, expected `{_canonical_hash(rows)}`. The digest is the lowercase SHA-256 of the canonical JSON "
            "(compact, sorted keys) of the parsed frozen rows ARRAY of this dispatch, not of the row text and not of the full ledger."
        )
    return lines


# --- `## Allowed edit surfaces`: the validity check of upstream parseAllowedEditSurfaces (the diagnostic text of its rejections is not part of this admission).
_SURFACES_HEADING = re.compile(_START + r"## Allowed edit surfaces[ \t]*" + _END, re.I)
_HEADING_LINE = re.compile(r" {0,3}#{1,6} ")
_LIST_MARKER = re.compile(r"(?:[-*+]|[0-9]+[.)]) +")
_MARKER_ONLY = re.compile(r"(?:[-*+]|[0-9]+[.)])")
_QUOTED = re.compile(r"`([^`]+)`")


def _invisible(text: str) -> bool:
    return any(unicodedata.category(c) in ("Cc", "Zl", "Zp") for c in text)


def _task_scoped_path(value: str, backticked: bool) -> bool:
    normalized = value.replace("\\", "/")
    if not normalized or value.startswith("/") or re.match(r"[A-Za-z]:|/|~", normalized) or _invisible(normalized) or (any(c.isspace() for c in normalized) and not backticked):
        return False
    path = re.sub(r"^(?:\./)+", "", normalized)
    if not path or path == "." or path.startswith("/") or ".." in path.split("/"):
        return False
    return re.search(r"[?*\[\]{}]", path.split("/")[0]) is None


def _surface_entry_valid(source: str) -> tuple[str, bool]:
    line = re.sub(r"^ {0,3}", "", source)
    unlisted = _LIST_MARKER.sub("", line, count=1) if _LIST_MARKER.match(line) else line
    quoted = _QUOTED.fullmatch(unlisted)
    path = quoted.group(1) if quoted else unlisted
    bad = _MARKER_ONLY.fullmatch(line) or ("`" in unlisted and not quoted) or _invisible(source) or not _task_scoped_path(path, bool(quoted))
    return path, not bad


def has_allowed_edit_surfaces(value: str) -> bool:
    """True when every `## Allowed edit surfaces` section holds at least one valid narrow repository-relative entry and the sections agree."""
    expected: list[str] | None = None
    for heading in _SURFACES_HEADING.finditer(value):
        lines = re.split(r"\r?\n", value[heading.end():])
        end = next((i for i, line in enumerate(lines) if _HEADING_LINE.match(line)), None)
        entries = [line.rstrip(" ") for line in (lines if end is None else lines[:end]) if line.rstrip(" ")]
        parsed = [_surface_entry_valid(e) for e in entries]
        if not parsed or not all(ok for _, ok in parsed):
            return False
        unique = sorted({p for p, _ in parsed})
        if expected is not None and unique != expected:
            return False
        expected = unique
    return expected is not None


def reject_invalid_fix_dispatch(tool_input) -> str | None:
    """None when `tool_input` is not an `odd-jd-fix` launch or its dispatch is canonical; otherwise the rejection reason."""
    if not isinstance(tool_input, dict) or tool_input.get("subagent_type") != FIX_AGENT_NAME:
        return None
    prompt = tool_input.get("prompt")
    dispatch = prompt if isinstance(prompt, str) else ""
    if _has_canonical_activation(dispatch) and has_allowed_edit_surfaces(dispatch):
        return None
    severity = _severity_rejection(dispatch)
    generic = f"{severity} {REJECTION}" if severity else REJECTION
    clauses = _clause_diagnostics(dispatch)
    return "\n".join([generic, *clauses]) if clauses else generic
