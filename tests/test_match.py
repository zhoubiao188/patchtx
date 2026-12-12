"""定位器：四道归一化 + 两端锚定 + 同分拒绝。这是整个库最需要被测死的地方。"""

import pytest

from patchtx.match import Matcher, indent_of, normalize_lines, reindent, reindent_text, strip_indent
from patchtx.model import Edit

SOURCE = """class A:
    def first(self, x):
        total = x + 1
        return total

    def second(self, y):
        total = y + 1
        return total
"""


def edit(search, replace="", **kw):
    return Edit(path="a.py", search=search, replace=replace, **kw)


def locate(text, search, **kw):
    return Matcher().locate(text, edit(search, "NEW", **kw))


# ---------- 归一化工具 ----------


def test_normalize_exact_keeps_bytes():
    assert normalize_lines("a  \nb\n", "exact") == ["a  ", "b"]


def test_normalize_trailing_strips_tail():
    assert normalize_lines("a  \nb\t\n", "trailing") == ["a", "b"]


def test_normalize_unknown_mode_raises():
    with pytest.raises(ValueError):
        normalize_lines("a", "magic")


def test_indent_of_counts_spaces_and_tabs():
    assert indent_of("    x") == 4
    assert indent_of("\tx") == 4
    assert indent_of("x") == 0


def test_strip_indent_uses_first_line():
    lines = ["    def f():", "        return 1"]
    assert strip_indent(lines) == ["def f():", "    return 1"]


def test_strip_indent_keeps_blank_lines_blank():
    assert strip_indent(["    a", "", "    b"]) == ["a", "", "b"]


def test_strip_indent_all_blank():
    assert strip_indent(["", "  "]) == ["", ""]


def test_strip_indent_relative_depth_kept():
    lines = ["  if x:", "      y = 1"]
    assert strip_indent(lines) == ["if x:", "    y = 1"]


def test_reindent_adds_and_removes():
    assert reindent(["a", "  b"], 2) == ["  a", "    b"]
    assert reindent(["    a", "        b"], -4) == ["a", "    b"]


def test_reindent_never_goes_negative():
    assert reindent(["a"], -4) == ["a"]


def test_reindent_zero_is_identity():
    assert reindent(["a", "  b"], 0) == ["a", "  b"]


def test_reindent_keeps_blank_lines_empty():
    assert reindent(["a", "", "b"], 2) == ["  a", "", "  b"]


def test_reindent_text_keeps_trailing_newline():
    assert reindent_text("a\nb\n", 2) == "  a\n  b\n"
    assert reindent_text("a\nb", 2) == "  a\n  b"


# ---------- exact ----------


def test_exact_found():
    res = locate(SOURCE, "        total = x + 1")
    assert res.ok and res.strategy == "exact" and res.score == 1.0
    assert res.start == 2 and res.end == 3


def test_exact_missing():
    res = locate(SOURCE, "        total = x + 2")
    assert not res.ok and res.status == "missing"


def test_exact_is_case_and_space_strict():
    res = locate(SOURCE, "        TOTAL = x + 1")
    assert res.status in {"missing", "ambiguous"}


# ---------- trailing ----------


def test_trailing_whitespace_ignored():
    res = locate(SOURCE, "        total = x + 1   \n        return total  ")
    assert res.ok and res.strategy == "trailing"


def test_trailing_ignores_missing_tab_at_eol():
    res = locate(SOURCE, "    def first(self, x):\t")
    assert res.ok and res.strategy == "trailing"


# ---------- indent ----------


def test_indent_shift_matched():
    res = locate(SOURCE, "total = x + 1\nreturn total")
    assert res.ok and res.strategy == "indent"
    assert res.indent_delta == 8


def test_indent_shift_negative():
    res = locate(SOURCE, " " * 20 + "total = x + 1")
    assert res.ok and res.indent_delta == -12


def test_indent_does_not_match_different_relative_depth():
    """相对层次变了就不是「平移」，是另一段代码，必须拒绝。"""
    res = locate(SOURCE, "total = x + 1\n    return total")
    assert not res.ok


# ---------- fuzzy ----------


LONG = """def handler(payload):
    window = payload.get("window", 0)
    limit = payload.get("limit", 100)
    if window > limit:
        raise ValueError("超限")
    window = window * 2
    return window
"""


def test_fuzzy_accepts_one_token_change():
    res = locate(LONG, """def handler(payload):
    window = payload.get("window", 0)
    limit = payload.get("limit", 100)
    if window > limit:
        raise ValueError("超限")
    window = window * 2
    return windows""")
    assert res.ok and res.strategy == "fuzzy"
    assert 0.75 <= res.score < 1.0


def test_fuzzy_reports_score():
    res = locate(LONG, """def handler(payload):
    window = payload.get("window", 0)
    limit = payload.get("limit", 100)
    if window >= limit:
        raise ValueError("超限")
    window = window * 2
    return window""")
    assert res.ok and 0.75 <= res.score <= 0.95


def test_fuzzy_rejects_when_too_far():
    res = locate(SOURCE, "        alpha = 0\n        beta = 1")
    assert not res.ok


def test_fuzzy_threshold_is_configurable():
    needle = """def handler(payload):
    window = payload.get("window", 0)
    limit = payload.get("limit", 100)
    if window >= limit:
        raise ValueError("超限")
    window = window * 2
    return window"""
    assert Matcher().locate(LONG, edit(needle)).ok
    assert not Matcher(threshold=0.999).locate(LONG, edit(needle)).ok


def test_fuzzy_requires_first_and_last_line_anchor():
    """窗口整体很像，但两头对不上 —— 那是「滑了一行」，不是这段代码。"""
    text = "a1 = 1\na2 = 2\na3 = 3\na4 = 4\na5 = 5\n"
    res = locate(text, "a2 = 2\nb3 = 3\na4 = 4")
    assert not res.ok


def test_fuzzy_line_count_must_match():
    text = "x1\ny2\nz3\nw4\n"
    res = locate(text, "x1\ny2\nz3")
    assert not res.ok or res.lines == 3


def test_fuzzy_no_seed_lines_in_short_block():
    text = "a\nb\nc\n"
    res = locate(text, "a\nb\nc")
    assert res.ok and res.strategy == "exact"


# ---------- 空搜索块 ----------


def test_empty_search_appends_at_end():
    res = locate(SOURCE, "")
    assert res.ok and res.strategy == "insert"
    assert res.start == res.end == len(SOURCE.rstrip("\n").split("\n"))


def test_empty_search_uses_hint_line():
    res = locate(SOURCE, "", hint_line=3)
    assert res.ok and res.start == 3


def test_empty_search_hint_clamped_to_file():
    res = locate(SOURCE, "", hint_line=9999)
    assert res.ok and res.start == len(SOURCE.rstrip("\n").split("\n"))


# ---------- 歧义 ----------


def test_ambiguous_when_block_appears_twice():
    text = "total = x + 1\nreturn total\n\n\ntotal = x + 1\nreturn total\n"
    res = locate(text, "total = x + 1\nreturn total")
    assert res.status == "ambiguous"
    assert "2 处" in res.message


def test_ambiguous_message_lists_line_numbers():
    text = "x = 1\n\n\n\nx = 1\n"
    res = locate(text, "x = 1")
    assert res.status == "ambiguous"
    assert "第 1、5 行" in res.message


def test_occurrence_picks_nth():
    text = "x = 1\ny = 0\nx = 1\n"
    res = locate(text, "x = 1", occurrence=1)
    assert res.ok and res.start == 2


def test_occurrence_out_of_range_is_ambiguous():
    text = "x = 1\ny = 0\nx = 1\n"
    res = locate(text, "x = 1", occurrence=5)
    assert res.status == "ambiguous"
    assert "0 起" in res.message


def test_hint_line_does_not_break_ties():
    """行号提示不能用来消歧：它恰恰是在过期的那一版里数出来的。"""
    text = "total = x + 1\n\n\n\n\ntotal = x + 1\n"
    res = locate(text, "total = x + 1", hint_line=5)
    assert res.status == "ambiguous"


def test_hint_line_not_needed_for_unique_block():
    res = locate(SOURCE, "    def second(self, y):", hint_line=0)
    assert res.ok and res.start == 5


def test_three_occurrences_reported():
    text = "z = 1\n\nz = 1\n\nz = 1\n"
    res = locate(text, "z = 1")
    assert res.status == "ambiguous" and "3 处" in res.message


def test_fuzzy_ambiguity_also_rejects():
    text = "aaa1 = 1\nbbb2 = 2\nccc3 = 3\nddd4 = 4\n\naaa1 = 1\nbbb2 = 2\nccc3 = 3\nddd4 = 5\n"
    res = locate(text, "aaa1 = 1\nbbb2 = 2\nccc3 = 3\nddd4 = 6")
    assert res.status == "ambiguous"


# ---------- 边界 ----------


def test_needle_longer_than_file():
    res = locate("a\nb\n", "a\nb\nc\nd")
    assert not res.ok
    assert "只有" in res.message


def test_trailing_blank_line_in_search_trimmed():
    res = locate(SOURCE, "        total = x + 1\n        return total\n\n")
    assert res.ok


def test_new_text_reflects_trimmed_replacement():
    res = Matcher().locate(
        SOURCE, Edit("a.py", "    def first(self, x):\n", "    def first_v2(self, x):\n\n")
    )
    assert res.ok and res.new_text == "    def first_v2(self, x):"


def test_crlf_does_not_crash():
    text = "a = 1\r\nb = 2\r\n"
    res = locate(text, "a = 1\r\nb = 2")
    assert res.ok or res.status == "missing"


def test_empty_file_is_not_matchable():
    res = locate("", "x = 1")
    assert not res.ok


def test_indent_delta_zero_for_exact_hit():
    res = locate(SOURCE, "        return total")
    assert res.indent_delta == 0


def test_strategy_names_are_stable():
    allowed = {"exact", "trailing", "indent", "fuzzy", "insert", "none"}
    assert locate(SOURCE, "        return total").strategy in allowed
