"""Cases ported from gentle-shell's guard tests (tests/destructive-command-guard.test.ts, autonomous-guard.test.ts, sensitive-path-tools.test.ts).
The case lists were evaluated from the upstream TypeScript literals into fixtures/upstream_cases.json, so every string is the upstream one."""
import json
from pathlib import Path

CASES = json.loads((Path(__file__).parent / "fixtures" / "upstream_cases.json").read_text(encoding="utf-8"))
