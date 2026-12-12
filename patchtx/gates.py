"""落盘前的校验闸门。

补丁「能应用」和「能跑」是两件事。语法编译一次只要几毫秒，比让 Agent 在下一轮
拿到一堆 ImportError 再猜一遍便宜得多。所以凡是能确定性判定的，一律在写盘前拦。
"""

from __future__ import annotations

import ast
import json
import re
from dataclasses import dataclass
from typing import Callable

from patchtx.model import Finding, Level

StagedView = Callable[[], dict[str, str]]

_MARKER_RE = re.compile(r"^(<{7}|={7}|>{7})", re.M)
_DEBUG_RE = re.compile(r"\b(pdb\.set_trace|breakpoint)\s*\(")


@dataclass
class Gate:
    name: str
    fn: Callable[[dict[str, str], dict[str, str]], list[Finding]]
    level: Level = Level.ERROR

    def run(self, staged: dict[str, str], original: dict[str, str]) -> list[Finding]:
        return self.fn(staged, original)


def gate_syntax(staged: dict[str, str], original: dict[str, str]) -> list[Finding]:
    out: list[Finding] = []
    for path, text in staged.items():
        if not path.endswith(".py"):
            continue
        try:
            compile(text, path, "exec")
        except SyntaxError as exc:
            out.append(
                Finding(Level.ERROR, "syntax", f"语法错误：第 {exc.lineno} 行 {exc.msg}", path)
            )
    return out


def gate_json(staged: dict[str, str], original: dict[str, str]) -> list[Finding]:
    out: list[Finding] = []
    for path, text in staged.items():
        if not path.endswith(".json"):
            continue
        try:
            json.loads(text)
        except json.JSONDecodeError as exc:
            out.append(Finding(Level.ERROR, "json", f"JSON 非法：第 {exc.lineno} 行 {exc.msg}", path))
    return out


def gate_markers(staged: dict[str, str], original: dict[str, str]) -> list[Finding]:
    out: list[Finding] = []
    for path, text in staged.items():
        hit = _MARKER_RE.search(text)
        if hit:
            line = text[: hit.start()].count("\n") + 1
            out.append(Finding(Level.ERROR, "marker", f"残留冲突标记：第 {line} 行", path))
    return out


def gate_debug(staged: dict[str, str], original: dict[str, str]) -> list[Finding]:
    out: list[Finding] = []
    for path, text in staged.items():
        if not path.endswith(".py"):
            continue
        hit = _DEBUG_RE.search(text)
        if hit:
            out.append(Finding(Level.WARN, "debug", f"残留调试断点：{hit.group(0)}", path))
    return out


def gate_shrink(staged: dict[str, str], original: dict[str, str]) -> list[Finding]:
    """整段被吞掉是最贵的事故：文件小了 50% 以上，先停下来问一句。"""
    out: list[Finding] = []
    for path, text in staged.items():
        before = original.get(path)
        if not before:
            continue
        if len(before) >= 200 and len(text) < len(before) * 0.5:
            pct = 100 - int(len(text) * 100 / len(before))
            out.append(Finding(Level.WARN, "shrink", f"文件缩水 {pct}%（{len(before)} → {len(text)} 字符）", path))
    return out


def gate_ast_shape(staged: dict[str, str], original: dict[str, str]) -> list[Finding]:
    """顶层定义数量突变，通常意味着 hunk 边界算错了，把相邻函数卷进来了。"""
    out: list[Finding] = []
    for path, text in staged.items():
        if not path.endswith(".py") or path not in original:
            continue
        try:
            new_n = len([n for n in ast.parse(text).body if isinstance(n, (ast.FunctionDef, ast.ClassDef))])
            old_n = len(
                [n for n in ast.parse(original[path]).body if isinstance(n, (ast.FunctionDef, ast.ClassDef))]
            )
        except SyntaxError:
            continue  # 交给 syntax 闸门
        if new_n < old_n - 1:
            out.append(
                Finding(Level.WARN, "ast", f"顶层定义从 {old_n} 个降到 {new_n} 个，确认不是误删", path)
            )
    return out


def default_gates() -> list[Gate]:
    return [
        Gate("syntax", gate_syntax),
        Gate("json", gate_json),
        Gate("markers", gate_markers),
        Gate("ast", gate_ast_shape),
        Gate("shrink", gate_shrink),
        Gate("debug", gate_debug),
    ]
