"""计划与合并：定位结果怎么变成新文件内容，冲突怎么被发现。"""

import pytest

from patchtx.apply import apply_edits, plan_patch, preview
from patchtx.model import Edit, Level, Patch, Resolution
from patchtx.overlay import Overlay

BASE = """def alpha():
    a = 1
    b = 2
    return a + b


def beta():
    c = 3
    return c
"""


@pytest.fixture()
def repo(tmp_path):
    (tmp_path / "m.py").write_text(BASE, encoding="utf-8")
    return tmp_path


def edit(search, replace, **kw):
    return Edit(path="m.py", search=search, replace=replace, **kw)


def test_apply_single_edit():
    out = apply_edits(BASE, [Resolution(edit("    a = 1", "    a = 10"), start=1, end=2, status="resolved", new_text="    a = 10")])
    assert "    a = 10" in out and "    b = 2" in out


def test_apply_uses_new_text_not_raw_replace():
    res = Resolution(edit("    a = 1", "WRONG"), start=1, end=2, status="resolved", new_text="    a = 99")
    assert "    a = 99" in apply_edits(BASE, [res])


def test_apply_bottom_up_keeps_offsets():
    """上面一笔先改会把下面 hunk 的行号推偏，所以必须自下而上。"""
    text = "a\nb\nc\nd\ne\n"
    r1 = Resolution(edit("a", "A1\nA2\nA3"), start=0, end=1, status="resolved", new_text="A1\nA2\nA3")
    r2 = Resolution(edit("d", "D"), start=3, end=4, status="resolved", new_text="D")
    out = apply_edits(text, [r1, r2])
    assert out.split("\n")[:6] == ["A1", "A2", "A3", "b", "c", "D"]


def test_apply_deletion():
    res = Resolution(edit("    b = 2\n", ""), start=2, end=3, status="resolved", new_text="")
    assert "b = 2" not in apply_edits(BASE, [res])


def test_apply_restores_indent_delta():
    res = Resolution(
        edit("a = 1", "a = 7"), start=1, end=2, status="resolved", new_text="a = 7", indent_delta=4
    )
    assert "    a = 7" in apply_edits(BASE, [res])


def test_apply_keeps_trailing_newline():
    res = Resolution(edit("    c = 3", "    c = 4"), start=7, end=8, status="resolved", new_text="    c = 4")
    assert apply_edits(BASE, [res]).endswith("\n")


def test_apply_without_trailing_newline_keeps_it_absent():
    text = "a = 1"
    res = Resolution(edit("a = 1", "a = 2"), start=0, end=1, status="resolved", new_text="a = 2")
    assert apply_edits(text, [res]) == "a = 2"


def test_plan_ok(repo):
    plan = plan_patch(Patch.of(edit("    a = 1", "    a = 5")), Overlay(repo))
    assert plan.ok and not plan.findings


def test_plan_missing_file(tmp_path):
    (tmp_path / "m.py").write_text(BASE, encoding="utf-8")
    patch = Patch.of(Edit("nope.py", "x", "y"))
    plan = plan_patch(patch, Overlay(tmp_path))
    assert not plan.ok
    assert any(f.code == "missing_file" for f in plan.findings)


def test_plan_path_escape(tmp_path):
    (tmp_path / "m.py").write_text(BASE, encoding="utf-8")
    plan = plan_patch(Patch.of(Edit("../out.py", "x", "y")), Overlay(tmp_path))
    assert any(f.code == "path_escape" for f in plan.findings)


def test_plan_create_file(repo):
    patch = Patch.of(Edit("new.py", "", "print('hi')"))
    plan = plan_patch(patch, Overlay(repo))
    assert plan.ok
    assert plan.resolutions[0].strategy == "create"
    assert any(f.code == "create_file" for f in plan.findings)


def test_plan_stale_base(repo):
    patch = Patch.of(edit("    a = 1", "    a = 5", expect_sha="deadbeefdeadbeef"))
    plan = plan_patch(patch, Overlay(repo))
    assert not plan.ok
    assert plan.resolutions[0].status == "stale"
    assert any(f.code == "stale_base" for f in plan.findings)


def test_plan_fresh_base_passes(repo):
    sha = Overlay(repo).sha16("m.py")
    plan = plan_patch(Patch.of(edit("    a = 1", "    a = 5", expect_sha=sha)), Overlay(repo))
    assert plan.ok


def test_plan_missing_content(repo):
    plan = plan_patch(Patch.of(edit("    zzz = 9", "    zzz = 8")), Overlay(repo))
    assert not plan.ok
    assert plan.resolutions[0].status == "missing"


def test_plan_overlap_detected(repo):
    """两个 hunk 区间交叠 → 整个补丁拒绝，而不是"谁后写谁赢"。"""
    patch = Patch.of(
        edit("    a = 1\n    b = 2", "    a = 1\n    flag = True\n    b = 2"),
        edit("    b = 2\n    return a + b", "    b = 2\n    extra = 1\n    return a + b"),
    )
    plan = plan_patch(patch, Overlay(repo))
    assert not plan.ok
    assert any(f.code == "overlap" for f in plan.findings)


def test_plan_duplicate_same_hunk_merged(repo):
    hunk = edit("    a = 1", "    a = 5")
    plan = plan_patch(Patch.of(hunk, hunk), Overlay(repo))
    assert plan.ok
    assert len(plan.resolutions) == 1
    assert any(f.code == "duplicate_hunk" for f in plan.findings)


def test_plan_duplicate_conflicting_rejected(repo):
    plan = plan_patch(
        Patch.of(edit("    a = 1", "    a = 5"), edit("    a = 1", "    a = 6")), Overlay(repo)
    )
    assert not plan.ok
    assert any(f.code == "conflict" for f in plan.findings)


def test_plan_adjacent_hunks_allowed(repo):
    patch = Patch.of(
        edit("    a = 1", "    a = 1\n    a2 = 2"),
        edit("    b = 2", "    b = 3"),
    )
    plan = plan_patch(patch, Overlay(repo))
    assert plan.ok, [str(f) for f in plan.findings]


def test_plan_stats(repo):
    plan = plan_patch(Patch.of(edit("    a = 1", "    a = 5")), Overlay(repo))
    assert plan.stats["edits"] == 1 and plan.stats["resolved"] == 1
    assert plan.stats["by_strategy"] == {"exact": 1}


def test_plan_min_score_zero_when_all_failed(repo):
    plan = plan_patch(Patch.of(edit("    q = 1", "    q = 2")), Overlay(repo))
    assert plan.stats["min_score"] == 0.0


def test_plan_paths_unique(repo):
    patch = Patch.of(edit("    a = 1", "    a = 5"), edit("    c = 3", "    c = 4"))
    assert plan_patch(patch, Overlay(repo)).paths == ["m.py"]


def test_preview_returns_before_after(repo):
    out = preview(Patch.of(edit("    a = 1", "    a = 5")), Overlay(repo))
    before, after = out["m.py"]
    assert "    a = 1" in before and "    a = 5" in after


def test_preview_create(repo):
    out = preview(Patch.of(Edit("n.py", "", "x = 1")), Overlay(repo))
    assert out["n.py"][0] == "" and out["n.py"][1] == "x = 1\n"


def test_preview_skips_unresolved(repo):
    out = preview(Patch.of(edit("    zzz = 1", "    zzz = 2")), Overlay(repo))
    assert out == {}
