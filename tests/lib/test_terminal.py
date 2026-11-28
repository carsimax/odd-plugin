"""Ported from v9 lib/terminal.spec.ts and the title case of lib/agent-status.spec.ts."""
from odd_claude.lib.terminal import CLEAR_TITLE, title_sequence


def test_title_strips_bidi_override_and_isolate_characters():
    assert title_sequence("/h/a‮b⁦c⁩d‪") == "\x1b]0;odd-claude · abcd\x07"


def test_title_strips_lrm_rlm_alm_and_line_paragraph_separators():
    assert title_sequence("/h/a‎b‏c؜d e f") == "\x1b]0;odd-claude · abcdef\x07"


def test_title_keeps_a_plain_name_and_handles_missing_cwd_and_trailing_slash():
    assert title_sequence("/h/proj") == "\x1b]0;odd-claude · proj\x07"
    assert title_sequence("/h/proj/") == "\x1b]0;odd-claude · proj\x07"
    assert title_sequence(None) == "\x1b]0;odd-claude\x07"


def test_title_is_a_plain_osc_0_with_control_characters_stripped_and_capped():
    evil = title_sequence("/x/a\x1b]52;c;AAAA\x07b\nc")
    assert evil[:4] == "\x1b]0;" and "\x1b" not in evil[4:] and evil.endswith("\x07") and "\x07" not in evil[:-1]
    assert len(title_sequence("/x/" + "p" * 500)) < 120
    assert CLEAR_TITLE == "\x1b]0;\x07"
