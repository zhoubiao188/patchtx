"""把「补丁 + 文件」变成「新文件内容」，外加冲突检测。

关键顺序问题：同一个文件里的多个 hunk 必须**自下而上**应用，否则上面的改动会把下面
hunk 的行号全部推偏。这类 bug 很隐蔽——只有当一个文件里有两处以上改动时才会冒出来。
"""

from __future__ import annotations

from patchtx.match import Matcher, reindent
from patchtx.model import Edit, Level, Patch, Plan, Resolution
from patchtx.overlay import Overlay, PathEscape


def _split(text: str) -> tuple[list[str], bool]:
    lines = text.split("\n")
    tail = False
    if lines and lines[-1] == "":
        lines.pop()
        tail = True
    return lines, tail


def apply_edits(text: str, resolutions: list[Resolution]) -> str:
    """在原文上应用若干已定位的替换。resolutions 的坐标都在**原始**文本里。"""
    lines, tail = _split(text)
    ordered = sorted(resolutions, key=lambda r: (r.start, r.end), reverse=True)
    for res in ordered:
        repl, _ = _split(res.new_text)
        repl = reindent(repl, res.indent_delta)
        lines[res.start : res.end] = repl
    body = "\n".join(lines)
    return body + ("\n" if tail else "")


def plan_patch(patch: Patch, overlay: Overlay, matcher: Matcher | None = None) -> Plan:
    """完整预演：定位、查陈旧、查冲突。全程只读，磁盘一个字不动。"""
    matcher = matcher or Matcher()
    plan = Plan(patch=patch)
    seen: dict[tuple, Resolution] = {}

    for edit in patch.edits:
        try:
            overlay.path_of(edit.path)
        except PathEscape as exc:
            plan.resolutions.append(Resolution(edit, status="missing", message=str(exc)))
            plan.add(Level.ERROR, "path_escape", f"路径非法：{edit.path}", edit.path)
            continue

        if not overlay.exists(edit.path):
            if not edit.search.strip():
                res = Resolution(edit, start=0, end=0, score=1.0, strategy="create", status="resolved")
                res.new_text = edit.replace.rstrip("\n")
                plan.resolutions.append(res)
                plan.add(Level.INFO, "create_file", "新建文件", edit.path)
                continue
            plan.resolutions.append(Resolution(edit, status="missing", message="文件不存在"))
            plan.add(Level.ERROR, "missing_file", "补丁指向的文件不存在", edit.path)
            continue

        text = overlay.read(edit.path)

        if edit.expect_sha:
            actual = overlay.sha16(edit.path)
            if actual != edit.expect_sha:
                plan.resolutions.append(
                    Resolution(
                        edit,
                        status="stale",
                        message=f"文件已被改动（看到 {edit.expect_sha} / 现在 {actual}），补丁基线过期",
                    )
                )
                plan.add(Level.ERROR, "stale_base", f"基线过期：{edit.expect_sha} → {actual}", edit.path)
                continue

        res = matcher.locate(text, edit)
        if not res.ok:
            plan.add(Level.ERROR, res.status, res.message or res.status, edit.path)
        plan.resolutions.append(res)

        if res.ok:
            key = (edit.path, res.start, res.end)
            if key in seen:
                first = seen[key]
                if first.new_text == res.new_text:
                    plan.add(Level.WARN, "duplicate_hunk", "同一处重复提交，已合并", edit.path)
                    res.status = "resolved"
                    res.message = "重复提交，合并"
                    plan.resolutions.pop()  # 丢弃后一个
                    continue
                plan.add(Level.ERROR, "conflict", "同一区间被两处不同的改动命中", edit.path)
                res.status = "conflict"
                res.message = "与前一 hunk 冲突"
                continue
            seen[key] = res

    _check_overlap(plan)
    plan.stats = _stats(plan)
    return plan


def _check_overlap(plan: Plan) -> None:
    by_path: dict[str, list[Resolution]] = {}
    for res in plan.resolutions:
        if res.ok and res.status == "resolved":
            by_path.setdefault(res.edit.path, []).append(res)
    for path, group in by_path.items():
        group.sort(key=lambda r: (r.start, r.end))
        for prev, cur in zip(group, group[1:]):
            if cur.start < prev.end:
                for res in (prev, cur):
                    if res.status == "resolved":
                        res.status = "conflict"
                        res.message = "hunk 区间重叠"
                plan.add(
                    Level.ERROR,
                    "overlap",
                    f"两处改动落在同一区间（{prev.start}-{prev.end} 与 {cur.start}-{cur.end}）",
                    path,
                )


def _stats(plan: Plan) -> dict:
    by_strategy: dict[str, int] = {}
    for res in plan.resolutions:
        by_strategy[res.strategy] = by_strategy.get(res.strategy, 0) + 1
    return {
        "edits": len(plan.resolutions),
        "resolved": sum(1 for r in plan.resolutions if r.ok),
        "by_strategy": dict(sorted(by_strategy.items())),
        "paths": len(plan.paths),
        "min_score": min((r.score for r in plan.resolutions if r.ok), default=0.0),
    }


def preview(patch: Patch, overlay: Overlay, matcher: Matcher | None = None) -> dict[str, tuple[str, str]]:
    """返回 {路径: (旧内容, 新内容)}，用于 dry-run 展示 diff。"""
    plan = plan_patch(patch, overlay, matcher)
    out: dict[str, tuple[str, str]] = {}
    for path in plan.paths:
        group = [r for r in plan.resolutions if r.edit.path == path and r.ok]
        if not group:
            continue
        try:
            old = overlay.read(path)
        except FileNotFoundError:
            old = ""
        if group[0].strategy == "create":
            out[path] = (old, group[0].new_text + "\n")
            continue
        out[path] = (old, apply_edits(old, group))
    return out


def describe(plan: Plan) -> dict:
    return plan.stats
