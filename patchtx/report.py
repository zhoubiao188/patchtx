"""给人看的报表。Agent 也要看——把拒绝理由说清楚，它下一轮才知道该怎么改。"""

from __future__ import annotations

import difflib
import unicodedata

from patchtx.model import Level, Plan, Result


def _width(text: str) -> int:
    """中文按两列算。不这么算，表格在终端里必然错位。"""
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)


def _pad(text: str, width: int, right: bool = False) -> str:
    gap = max(0, width - _width(text))
    return (" " * gap + text) if right else (text + " " * gap)


def render_plan(plan: Plan) -> str:
    cols = [(4, "#", True), (26, "路径", False), (8, "手法", False), (7, "相似度", True),
            (9, "行区间", True), (10, "状态", False)]
    head = "  ".join(_pad(name, w, r) for w, name, r in cols) + "  说明"
    rule = "-" * _width(head)
    rows = [head, rule]
    for i, res in enumerate(plan.resolutions, 1):
        span = f"{res.start + 1}-{res.end}" if res.start >= 0 else "-"
        rows.append(
            "  ".join(
                [
                    _pad(str(i), 4, True),
                    _pad(res.edit.path, 26),
                    _pad(res.strategy, 8),
                    _pad(f"{res.score:.2f}", 7, True),
                    _pad(span, 9, True),
                    _pad(res.status, 10),
                ]
            )
            + "  "
            + res.message
        )
    rows.append(rule)
    rows.append("结论：" + ("可以落盘" if plan.ok else "拒绝（磁盘未改动）"))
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
