"""定位器：给定文件全文和一段「搜索块」，找出它到底落在第几行。

四道归一化（由严到宽）：
1. exact   逐字节相等 —— 一字不差才动手
2. trailing 只忽略行尾空白（编辑器自动去尾空格最常见）
3. indent  忽略整块缩进（模型把 4 空格抄成 2 空格）
4. fuzzy   逐行相似度，容忍改名/改字面量，但**行数必须一致**

一条铁律：行号只当同分时的参考，绝不当定位依据。模型数行号的能力是它最不可靠的能力。
另一条铁律：同分就拒绝。宁可选不出，也不能选错——选错的代价远比拒绝大。
"""

from __future__ import annotations

import difflib
import re

from patchtx.model import Edit, Resolution

_LEAD_WS = re.compile(r"^[ \t]*")


def normalize_lines(text: str, mode: str = "exact") -> list[str]:
    """按模式把文本切成可比的行。"""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if mode == "exact":
        return lines
    if mode == "trailing":
        return [l.rstrip() for l in lines]
    if mode == "indent":
        return strip_indent(lines)
    raise ValueError(f"未知归一化模式：{mode}")


def _lead(line: str) -> str:
    m = _LEAD_WS.match(line)
    return m.group(0) if m else ""


def indent_of(line: str) -> int:
    return len(_lead(line).replace("\t", "    "))


def strip_indent(lines: list[str]) -> list[str]:
    """以块首行的缩进为基准，把整块平移回第 0 列。

    用「首行基准」而不是「最小缩进」：模型把一段代码从函数里搬到方法里时，
    整块会均匀 +4，首行基准能一次抹平；而块内本身有相对层次（if 里再嵌一层）也不受影响。
    """
    ref = 0
    for line in lines:
        if line.strip():
            ref = indent_of(line)
            break
    out: list[str] = []
    for line in lines:
        if not line.strip():
            out.append("")
            continue
        cut = min(ref, len(_lead(line)))
        out.append(line.expandtabs(4)[cut:])
    return out


def _rstripped(lines: list[str]) -> list[str]:
    return [l.rstrip() for l in lines]


def _trim_tail(needle: list[str], repl: list[str]) -> tuple[list[str], list[str]]:
    """搜索块/替换块末尾的空行是模型的排版噪声，两侧一起剪掉，避免行数对不上。"""
    n, r = list(needle), list(repl)
    while n and not n[-1].strip():
        n.pop()
    while r and not r[-1].strip():
        r.pop()
    return n, r


class Matcher:
    def __init__(self, threshold: float = 0.75, epsilon: float = 0.02, max_seeds: int = 6):
        self.threshold = threshold
        self.epsilon = epsilon
        self.max_seeds = max_seeds

    # ---------- 对外入口 ----------

    def locate(self, text: str, edit: Edit) -> Resolution:
        res = Resolution(edit=edit)
        raw_needle = edit.search.split("\n")
        if raw_needle and raw_needle[-1] == "":
            raw_needle.pop()
        raw_repl = edit.replace.split("\n")
        if raw_repl and raw_repl[-1] == "":
            raw_repl.pop()
        needle, repl = _trim_tail(raw_needle, raw_repl)

        hay_exact = text.split("\n")
        if hay_exact and hay_exact[-1] == "":
            hay_exact.pop()

        # 空搜索块 = 纯插入，位置只能听 hint（或者追加到末尾）
        if not needle:
            pos = len(hay_exact) if edit.hint_line is None else max(0, min(edit.hint_line, len(hay_exact)))
            res.start, res.end, res.score, res.strategy, res.status = pos, pos, 1.0, "insert", "resolved"
            res.new_text = "\n".join(repl)
            return res

        if len(needle) > len(hay_exact):
            res.message = f"搜索块 {len(needle)} 行，文件只有 {len(hay_exact)} 行"
            return res

        # 三道结构化比对。注意：缩进必须在**窗口**上归一，不能拿整个文件去归一——
        # 文件的公共缩进是 0，整篇 strip 等于没做，只有逐窗口比才看得出「整块被平移」。
        candidates = (
            ("exact", 1.0, self._span_eq(hay_exact, needle)),
            ("trailing", 0.99, self._span_eq(_rstripped(hay_exact), _rstripped(needle))),
            ("indent", 0.97, self._span_indent(hay_exact, needle)),
        )
        for strategy, base, span in candidates:
            if not span:
                continue
            picked, msg = self._pick(span, edit)
            if picked is None:
                res.status = "ambiguous"
                res.message = msg
                return res
            res.start, res.end = picked, picked + len(needle)
            res.score, res.strategy, res.status = base, strategy, "resolved"
            res.indent_delta = self._indent_delta(hay_exact, needle, res.start)
            res.new_text = "\n".join(repl)
            res.message = msg
            return res

        # 模糊比对（行数必须一致）
        best, cands = self._span_fuzzy(hay_exact, needle)
        if best is None:
            res.message = "四道归一化都没匹配上（内容漂移超过容忍度）"
            return res
        ranked = sorted(cands, key=lambda c: (-c[1], c[0]))
        top = ranked[0]
        rivals = [c for c in ranked[1:] if top[1] - c[1] <= self.epsilon and c[0] != top[0]]
        if top[1] < self.threshold:
            res.score = round(top[1], 4)
            res.message = f"最相似窗口只有 {top[1]:.2f}，低于阈值 {self.threshold}"
            return res
        if rivals and edit.occurrence is None:
            res.status = "ambiguous"
            res.score = round(top[1], 4)
            res.message = f"{len(rivals) + 1} 处相似度并列（最高 {top[1]:.2f}），拒绝猜"
            return res
        if edit.occurrence is not None:
            ordered, _ = self._pick([c[0] for c in ranked], edit)
            if ordered is None:
                res.status = "ambiguous"
                res.message = f"要求第 {edit.occurrence} 处，实际只有 {len(ranked)} 处"
                return res
            res.start = ordered
        else:
            res.start = top[0]
        res.end = res.start + len(needle)
        res.score = round(top[1], 4)
        res.strategy = "fuzzy"
        res.status = "resolved"
        res.indent_delta = self._indent_delta(hay_exact, needle, res.start)
        res.new_text = "\n".join(repl)
        return res

    # ---------- 内部 ----------

    @staticmethod
    def _span_eq(hay: list[str], need: list[str]) -> list[int]:
        if not need or len(need) > len(hay):
            return []
        head = need[0]
        width = len(need)
        return [
            i
            for i in range(len(hay) - width + 1)
            if hay[i] == head and hay[i : i + width] == need
        ]

    @staticmethod
    def _span_indent(hay: list[str], need: list[str]) -> list[int]:
        """忽略整块缩进：逐窗口把两边都平移回第 0 列再比。"""
        if not need or len(need) > len(hay) or not need[0].strip():
            return []
        width = len(need)
        ref = strip_indent(need)
        key = need[0].strip()
        out: list[int] = []
        for i in range(len(hay) - width + 1):
            if hay[i].strip() != key:
                continue
            if strip_indent(hay[i : i + width]) == ref:
                out.append(i)
        return out

    def _span_fuzzy(self, hay: list[str], need: list[str]) -> tuple[tuple[int, float] | None, list[tuple[int, float]]]:
        width = len(need)
        if width == 0 or width > len(hay):
            return None, []
        stripped_need = strip_indent(need)
        seeds = [i for i, l in enumerate(need) if len(l.strip()) >= 8]
        seeds.sort(key=lambda i: len(need[i]), reverse=True)
        seeds = seeds[: self.max_seeds]
        if not seeds:
            seeds = [i for i in range(width) if need[i].strip()][: self.max_seeds]
        starts: set[int] = set()
        for j in seeds:
            target = stripped_need[j]
            for p in range(len(hay)):
                if hay[p].strip() != target:
                    continue
                start = p - j
                if 0 <= start <= len(hay) - width:
                    starts.add(start)
        if not starts and not need[0].strip():
            starts = set(range(len(hay) - width + 1))
        scored: list[tuple[int, float]] = []
        for start in starts:
            window = strip_indent(hay[start : start + width])
            # 两端必须对得上。少这一条，模糊匹配会「滑」一行：整体对得很像，
            # 但落点错了位，替换之后结构就散架了。宁可放弃这一处候选。
            if not self._ends_ok(stripped_need, window):
                continue
            sm = difflib.SequenceMatcher(None, stripped_need, window)
            if sm.quick_ratio() < self.threshold:
                continue
            scored.append((start, sm.ratio()))
        if not scored:
            return None, []
        scored.sort(key=lambda c: (-c[1], c[0]))
        return scored[0], scored

    @staticmethod
    def _ends_ok(need: list[str], window: list[str]) -> bool:
        if len(need) != len(window):
            return False
        for a, b in ((need[0], window[0]), (need[-1], window[-1])):
            if a == b:
                continue
            if difflib.SequenceMatcher(None, a, b).ratio() < 0.8:
                return False
        return True

    def _pick(self, positions: list[int], edit: Edit) -> tuple[int | None, str]:
        if len(positions) == 1:
            return positions[0], ""
        if edit.occurrence is not None:
            if 0 <= edit.occurrence < len(positions):
                return positions[edit.occurrence], f"按 occurrence={edit.occurrence} 取第 {edit.occurrence + 1} 处"
            return None, f"文件里有 {len(positions)} 处，但要求第 {edit.occurrence} 处（0 起）"
        # 不给 occurrence 就不猜。这一档最容易犯错的地方在于：越是想拿行号提示凑答案，
        # 越可能凑错——行号本身就是它在你写到的那一版里数出来的，早就过期了。
        where = "、".join(str(p + 1) for p in positions[:5])
        more = " 等" if len(positions) > 5 else ""
        return None, f"同一段内容出现在 {len(positions)} 处（第 {where}{more} 行），请补几行上下文或给出 occurrence"

    @staticmethod
    def _indent_delta(hay: list[str], needle: list[str], start: int) -> int:
        """文件里那块的实际缩进 减去 模型写的缩进。落盘时要按差值把替换块缩回去。"""
        def first_indent(lines: list[str]) -> int:
            for l in lines:
                if l.strip():
                    return indent_of(l)
            return 0

        return first_indent(hay[start : start + len(needle)]) - first_indent(needle)


def reindent(lines: list[str], delta: int) -> list[str]:
    """按 indent_delta 调整替换块的缩进。"""
    if delta == 0:
        return list(lines)
    out: list[str] = []
    for line in lines:
        if not line.strip():
            out.append("")
            continue
        if delta > 0:
            out.append(" " * delta + line)
        else:
            cut = min(-delta, len(_lead(line)))
            out.append(line[cut:])
    return out


def reindent_text(text: str, delta: int) -> str:
    lines = text.split("\n")
    tail = ""
    if lines and lines[-1] == "":
        lines.pop()
        tail = "\n"
    return "\n".join(reindent(lines, delta)) + tail
