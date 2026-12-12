"""闸门：能确定性判死的，一律在写盘前判死。"""

from patchtx.gates import (
    Gate,
    default_gates,
    gate_ast_shape,
    gate_debug,
    gate_json,
    gate_markers,
    gate_shrink,
    gate_syntax,
)
from patchtx.model import Level

GOOD = '"""ok"""\n\n\ndef f():\n    return 1\n'


def test_syntax_ok():
    assert gate_syntax({"a.py": GOOD}, {}) == []


def test_syntax_error_reported_with_line():
    bad = "def f(:\n    return 1\n"
    found = gate_syntax({"a.py": bad}, {})
    assert len(found) == 1
    assert found[0].level is Level.ERROR and found[0].code == "syntax"
    assert "第 1 行" in found[0].message


def test_syntax_skips_non_python():
    assert gate_syntax({"a.md": "def f(:\n"}, {}) == []


def test_json_valid():
    assert gate_json({"a.json": '{"a": 1}'}, {}) == []


def test_json_invalid():
    found = gate_json({"a.json": '{"a": '}, {})
    assert found and found[0].code == "json"


def test_markers_detected():
    text = GOOD + "<<<<<<< HEAD\nx = 1\n"
    found = gate_markers({"a.py": text}, {})
    assert found and found[0].code == "marker"


def test_markers_accepts_long_operators():
    """`=======` 单独一行是标记，但 `a ===== b` 不是。"""
    assert gate_markers({"a.py": "a = b\n"}, {}) == []


def test_markers_reports_line_number():
    text = "x = 1\n<<<<<<< HEAD\n"
    assert "第 2 行" in gate_markers({"a.py": text}, {})[0].message


def test_debug_breakpoint_is_warning():
    found = gate_debug({"a.py": "def f():\n    breakpoint()\n"}, {})
    assert found and found[0].level is Level.WARN and found[0].code == "debug"


def test_debug_clean():
    assert gate_debug({"a.py": GOOD}, {}) == []


def test_shrink_warning():
    before = "x = 1\n" * 60
    found = gate_shrink({"a.py": "x = 1\n"}, {"a.py": before})
    assert found and found[0].level is Level.WARN and "%" in found[0].message


def test_shrink_ignores_small_files():
    assert gate_shrink({"a.py": "x"}, {"a.py": "x = 1\n"}) == []


def test_shrink_ignores_new_file():
    assert gate_shrink({"a.py": "x = 1\n"}, {}) == []


def test_ast_shape_warns_on_mass_delete():
    before = "def a():\n    pass\n\n\ndef b():\n    pass\n\n\ndef c():\n    pass\n"
    after = "def a():\n    pass\n"
    found = gate_ast_shape({"a.py": after}, {"a.py": before})
    assert found and found[0].code == "ast"


def test_ast_shape_ok_for_same_count():
    assert gate_ast_shape({"a.py": GOOD}, {"a.py": GOOD}) == []


def test_default_gates_order():
    assert [g.name for g in default_gates()] == ["syntax", "json", "markers", "ast", "shrink", "debug"]


def test_gate_runs_callable():
    gate = Gate("noop", lambda staged, original: [])
    assert gate.run({"a": "1"}, {}) == []


def test_syntax_gate_finds_error_in_second_file():
    found = gate_syntax({"a.py": GOOD, "b.py": "x = (\n"}, {})
    assert len(found) == 1 and found[0].path == "b.py"
