"""Differential test: Python lib/terminal.py against compiled v9."""
from odd_claude.lib.terminal import title_sequence

from .v9_oracle import needs_v9, v9_many

pytestmark = needs_v9

CWDS = [
    "/h/proj", "/h/proj/", "/h/proj//", "/", "", "proj", "a/b/c", "/h/a‮b⁦c⁩d‪", "/h/a‎b‏c؜d e f", "/x/a\x1b]52;c;AAAA\x07b\nc",
    "/x/" + "p" * 500, "/x/" + "\U0001f600" * 40, "/x/" + "a" * 59 + "\U0001f600", "/x/" + "a" * 60 + " ", "/x/  spaced  ", "/x/ nb ", "/x/﻿bom", "/x/\u0085nel\u009f",
    "/x/é中", "/x/\t", "/x/ ", "/x/..", "/x/.", "/x/a\\b", " /x/ y ", "/x/　y", "/x/\x7f\x80y", "/x/" + " " * 59 + "z", "/x/" + "\x01" * 80 + "ab",
]


def test_title_sequence_matches_v9():
    assert [title_sequence(c) for c in CWDS] == v9_many("terminal", "titleSequence", [[c] for c in CWDS])


def test_title_sequence_without_cwd_matches_v9():
    assert title_sequence(None) == v9_many("terminal", "titleSequence", [[None]])[0]
