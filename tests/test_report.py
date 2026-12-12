"""报表：给人和给 Agent 看的都是同一份结论。"""

from patchtx.model import Finding, Level, Patch, Plan, Resolution, Result, Status
from patchtx.report import render_diff, render_plan, render_result, summarize
from patchtx.model import Edit

EDIT = Edit("a.py", "old", "new")


def make_plan(ok: bool) -> Plan:
    res = Resolution(
        EDIT, start=0, end=1, score=1.0, strategy="exact", status="resolved" if ok else "missing",
        message="" if ok else "没找到",
    )
    plan = Plan(patch=Patch.of(EDIT), resolutions=[res])
    if not ok:
        plan.add(Level.ERROR, "missing", "没找到", "a.py")
    plan.stats = {"edits": 1, "resolved": 1 if ok else 0, "by_strategy": {"exact": 1}, "paths": 1, "min_score": 1.0}
    return plan


def test_render_plan_ok_shows_verdict():
    text = render_plan(make_plan(True))
    assert "可以落盘" in text and "exact" in text


def test_render_plan_reject_shows_reason():
    text = render_plan(make_plan(False))
    assert "拒绝" in text and "ERROR missing" in text


def test_render_plan_has_header():
    assert "路径" in render_plan(make_plan(True))


def test_render_result_lists_written_files():
    plan = make_plan(True)
    res = Result(
        status=Status.COMMITTED,
        patch=plan.patch,
        plan=plan,
        journal=[],
        stats={"delta_lines": 2, "elapsed_ms": 1.5},
    )
    text = render_result(res)
    assert "COMMITTED" in text and "2" in text


def test_render_result_hides_info_findings():
    plan = make_plan(True)
    res = Result(
        status=Status.REJECTED,
        patch=plan.patch,
        plan=plan,
        findings=[Finding(Level.INFO, "i", "别显示我"), Finding(Level.ERROR, "e", "要显示我")],
        stats={"elapsed_ms": 0.5},
    )
    text = render_result(res)
    assert "要显示我" in text and "别显示我" not in text


def test_render_diff_marks_changes():
    diff = render_diff("a.py", "x = 1\ny = 2\n", "x = 1\ny = 3\n")
    assert "-y = 2" in diff and "+y = 3" in diff


def test_render_diff_empty_when_same():
    assert render_diff("a.py", "same\n", "same\n") == ""


def test_summarize_counts():
    plan = make_plan(True)
    results = [
        Result(Status.COMMITTED, plan.patch, plan, stats={"elapsed_ms": 2, "by_strategy": {"exact": 1}}),
        Result(Status.REJECTED, plan.patch, plan, stats={"elapsed_ms": 4, "by_strategy": {"exact": 1}}),
        Result(Status.DUPLICATE, plan.patch, plan, stats={"elapsed_ms": 0}),
    ]
    out = summarize(results)
    assert out["total"] == 3 and out["committed"] == 1 and out["rejected"] == 1
    assert out["duplicate"] == 1
    assert out["by_strategy"] == {"exact": 2}
    assert out["avg_ms"] == 2.0


def test_summarize_empty():
    assert summarize([])["avg_ms"] == 0.0
