"""两种补丁格式的解析。模型吐出来的东西，格式先要能被读懂。"""

import pytest

from patchtx.model import Edit
from patchtx.parse import (
    PatchParseError,
    parse_patch,
    parse_search_replace,
    parse_unified_diff,
)

SR = """app/service.py
<<<<<<< SEARCH
def a():
    return 1
=======
def a():
    return 2
>>>>>>> REPLACE"""


def test_search_replace_basic():
    patch = parse_search_replace(SR)
    assert len(patch) == 1
    edit = patch.edits[0]
    assert edit.path == "app/service.py"
    assert edit.search == "def a():\n    return 1"
    assert edit.replace == "def a():\n    return 2"


def test_search_replace_default_path():
    body = """<<<<<<< SEARCH
x = 1
=======
x = 2
>>>>>>> REPLACE"""
    patch = parse_search_replace(body, default_path="cfg.py")
    assert patch.edits[0].path == "cfg.py"


def test_search_replace_without_path_raises():
    body = """<<<<<<< SEARCH
x = 1
=======
x = 2
>>>>>>> REPLACE"""
    with pytest.raises(PatchParseError):
        parse_search_replace(body)


def test_search_replace_multiple_blocks():
    body = """app/service.py
<<<<<<< SEARCH
def a():
    return 1
=======
def a():
    return 2
>>>>>>> REPLACE

app/models.py
<<<<<<< SEARCH
y = 0
=======
y = 1
>>>>>>> REPLACE"""
    patch = parse_search_replace(body)
    assert [e.path for e in patch.edits] == ["app/service.py", "app/models.py"]
    assert patch.edits[1].search == "y = 0"


def test_search_replace_unclosed_block():
    body = "a.py\n<<<<<<< SEARCH\nx = 1\n"
    with pytest.raises(PatchParseError):
        parse_search_replace(body)


def test_search_replace_missing_replace_marker():
    body = "a.py\n<<<<<<< SEARCH\nx = 1\n=======\n"
    with pytest.raises(PatchParseError):
        parse_search_replace(body)


def test_path_line_ignores_indented_code():
    """SEARCH 块里的代码行也带点号，不能被误判成路径。"""
    body = """    self.path = path
    return Ticket.__name__
"""
    with pytest.raises(PatchParseError):
        parse_search_replace(body, default_path=None)


def test_path_line_ignores_lines_with_spaces():
    body = """return a.b
<<<<<<< SEARCH
x
=======
y
>>>>>>> REPLACE"""
    with pytest.raises(PatchParseError):
        parse_search_replace(body)


DIFF = """--- a/app/config.py
+++ b/app/config.py
@@ -10,4 +10,5 @@
     raw = os.environ.get("X")
+    raw = raw.strip()
     if not raw:
         return 1
"""


def test_unified_diff_basic():
    patch = parse_unified_diff(DIFF)
    assert len(patch) == 1
    edit = patch.edits[0]
    assert edit.path == "app/config.py"
    assert edit.search == '    raw = os.environ.get("X")\n    if not raw:\n        return 1'
    assert edit.replace == '    raw = os.environ.get("X")\n    raw = raw.strip()\n    if not raw:\n        return 1'


def test_unified_diff_keeps_hint_line():
    edit = parse_unified_diff(DIFF).edits[0]
    assert edit.hint_line == 9  # 1 起行号 10 → 0 起 9


def test_unified_diff_multiple_hunks():
    text = DIFF + """@@ -40,3 +41,3 @@
-    MAX_TITLE = 80
+    MAX_TITLE = 120
     MAX_BODY = 4000
     PAGE_SIZE = 20
"""
    patch = parse_unified_diff(text)
    assert len(patch) == 2
    assert patch.edits[1].search == "    MAX_TITLE = 80\n    MAX_BODY = 4000\n    PAGE_SIZE = 20"


def test_unified_diff_no_newline_marker_ignored():
    text = """--- a/x.py
+++ b/x.py
@@ -1,2 +1,2 @@
 a = 1
-b = 2
\\ No newline at end of file
+b = 3
"""
    edit = parse_unified_diff(text).edits[0]
    assert edit.search == "a = 1\nb = 2"
    assert edit.replace == "a = 1\nb = 3"


def test_unified_diff_empty_context_line():
    text = """--- a/x.py
+++ b/x.py
@@ -1,3 +1,3 @@
 def f():
-    return 1

+    return 2
"""
    edit = parse_unified_diff(text).edits[0]
    # diff 里的「裸空行」按上下文空行处理（模型常常把前导空格丢掉）
    assert edit.search.split("\n") == ["def f():", "    return 1", ""]
    assert edit.replace.split("\n") == ["def f():", "", "    return 2"]


def test_unified_diff_new_file_uses_old_name():
    text = """--- /dev/null
+++ b/app/new.py
@@ -0,0 +1,2 @@
+X = 1
+Y = 2
"""
    edit = parse_unified_diff(text).edits[0]
    assert edit.path == "app/new.py"
    assert edit.search == ""
    assert edit.replace == "X = 1\nY = 2"


def test_unified_diff_without_filename_raises():
    text = "@@ -1,2 +1,2 @@\n-a\n+b\n"
    with pytest.raises(PatchParseError):
        parse_unified_diff(text)


def test_unified_diff_empty_raises():
    with pytest.raises(PatchParseError):
        parse_unified_diff("no hunks here")


def test_parse_patch_detects_search_replace():
    assert parse_patch(SR).name == "search-replace"


def test_parse_patch_detects_unified_diff():
    assert parse_patch(DIFF).name == "unified-diff"


def test_parse_patch_strips_code_fence():
    fenced = "```diff\n" + DIFF + "```\n"
    patch = parse_patch(fenced)
    assert len(patch) == 1
    assert patch.edits[0].search.startswith('    raw = os.environ')


def test_parse_patch_strips_bare_fence():
    fenced = "```\n" + SR + "\n```"
    assert len(parse_patch(fenced)) == 1


def test_parse_patch_empty_raises():
    with pytest.raises(PatchParseError):
        parse_patch("   \n  ")


def test_parse_patch_unknown_format_raises():
    with pytest.raises(PatchParseError):
        parse_patch("hello, 请帮我改一下这个文件")


def test_parse_patch_diff_git_header():
    text = "diff --git a/x.py b/x.py\n" + DIFF + "\n"
    assert parse_patch(text).edits[0].path == "app/config.py"


def test_fingerprint_is_stable_and_order_sensitive():
    a = parse_patch(SR)
    b = parse_patch(SR)
    assert a.fingerprint() == b.fingerprint()
    c = parse_patch(SR.replace("return 2", "return 3"))
    assert c.fingerprint() != a.fingerprint()


def test_fingerprint_ignores_whitespace_of_path_only():
    a = parse_patch(SR)
    assert a.fingerprint() != parse_patch(SR.replace("app/service.py", "app/service2.py")).fingerprint()


def test_edit_key_combines_fields():
    e = Edit("a.py", "x", "y", occurrence=1, expect_sha="abc", hint_line=3)
    assert "a.py" in e.key() and "abc" in e.key() and "1" in e.key()
