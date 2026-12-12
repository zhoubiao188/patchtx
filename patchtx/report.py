"""给人看的报表。Agent 也要看——把拒绝理由说清楚，它下一轮才知道该怎么改。"""

from __future__ import annotations

import difflib

from patchtx.model import Level, Plan, Result


def render_plan(plan: Plan) -> str:
    rows = []
    head = f"{'#':>2}  {'路径':<28}{'手法':<9}{'相似度':>7}{'行区间':>12}  {'状态':<10}说明"
    rows.append(head)
    rows.append("-" * len(head))
    for i, res in enumerate(plan.resolutions, 1):
        span = f"{res.start + 1}-{res.end}" if res.start >= 0 else "-"
        rows.append(
            f"{i:>2}  {res.edit.path:<28}{res.strategy:<9}{res.score:>7.2f}{span:>12}  "
            f"{res.status:<10}{res.message}"
        )
    verdict = "可以落盘" if plan.ok else "拒绝（磁盘未改动）"
    rows.append("-" * len(head))
    rows.append(f"结论：{verdict}")
    for f in plan.findings:
        rows.append(f"  {f}")
    return "\n".join(rows)


def render_result(result: Result) -> str:
    lines = [f"补丁 {result.patch_id} → {result.status.value}"]
    if result.written:
        lines.append(f"  落盘 {len(result.written)} 个文件，行数变化 {result.stats.get('delta_lines', 0):+d}")
        for path in result.written:
            lines.append(f"    · {path}")
    for f in result.findings:
        if f.level is not Level.INFO:
            lines.append(f"  {f}")
    lines.append(f"  耗时 {result.stats.get('elapsed_ms', 0)} ms")
    return "\n".join(lines)


def render_diff(path: str, before: str, after: str, context: int = 2) -> str:
    diff = difflib.unified_diff(
        before.splitlines(), after.splitlines(), fromfile=f"a/{path}", tofile=f"b/{path}", lineterm="", n=context
    )
    return "\n".join(diff)


def summarize(results: list[Result]) -> dict:
    """一批补丁的统计，用于 demo / bench 出数。"""
    out = {
        "total": len(results),
        "committed": sum(1 for r in results if r.status.value == "COMMITTED"),
        "rejected": sum(1 for r in results if r.status.value == "REJECTED"),
        "rolled_back": sum(1 for r in results if r.status.value == "ROLLED_BACK"),
        "duplicate": sum(1 for r in results if r.status.value == "DUPLICATE"),
        "by_strategy": {},
        "avg_ms": 0.0,
    }
    strat: dict[str, int] = {}
    for r in results:
        for k, v in r.stats.get("by_strategy", {}).items():
            strat[k] = strat.get(k, 0) + v
    out["by_strategy"] = dict(sorted(strat.items()))
    if results:
        out["avg_ms"] = round(sum(r.stats.get("elapsed_ms", 0) for r in results) / len(results), 3)
    return out
