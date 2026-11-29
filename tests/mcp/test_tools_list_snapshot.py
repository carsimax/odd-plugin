"""The full tools/list reply (names, descriptions, input schemas, annotations, key order) pinned to a recorded fixture."""
import json
from pathlib import Path

from odd_claude.mcp.review_server import ReviewServer

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "tools-list.json"


def test_tools_list_equals_the_recorded_contract_including_key_order():
    got = ReviewServer().handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]
    assert json.dumps(got, ensure_ascii=False, indent=2) + "\n" == FIXTURE.read_text(encoding="utf-8")
