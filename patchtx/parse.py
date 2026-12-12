"""两种补丁格式的解析器，统一归一成 Edit。

为什么会说话两种格式：模型厂商分两派。
- Anthropic / Aider 路线：给出 `<<<<<<< SEARCH` 块，格式好解析，但模型爱漏掉路径行；
- OpenAI / diff 路线：给 unified diff，行号是模型「数出来」的，几乎总是错的（这正是要扛的脏数据）。

两种格式都转成「搜索块 + 替换块」，行号只保留成 hint_line，不参与定位。
"""

from __future__ import annotations

import re

from patchtx.model import Edit, Patch

FENCE = "`" * 3
SR_OPEN = "<<<<<<<" + " SEARCH"
SR_MID = "======="
SR_CLOSE = ">>>>>>>" + " REPLACE"

_HUNK_RE = re.compile(r"^@@\s*-(\d+)(?:,(\d+))?\s+\+(\d+)(?:,(\d+))?\s*@@")
_STRIP_PREFIX_RE = re.compile(r"^[ab]/")


class PatchParseError(ValueError):
    """补丁文本本身不合法（不是「匹配不上」，而是根本没解析出来）。"""


_PATH_RE = re.compile(r"^[\w.\-/]+\.(py|md|json|toml|cfg|ini|txt|ya?ml)$")


def _looks_like_path(line: str) -> bool:
    """看起来像一行相对路径：无缩进、无空格、有已知扩展名。

    判断必须够严：SEARCH 块里的代码行（return self.path）也带点号，
    一旦被当成路径，后面的补丁就会指到一个根本不存在的文件上。
    """
    s = line.rstrip()
    if not s or s != s.lstrip():
        return False
    if " " in s or "\t" in s:
        return False
    return bool(_PATH_RE.match(s))


def _join(lines: list[str]) -> str:
    """把行列表拼回文本块；末尾不加空行。"""
    return "\n".join(lines)


def parse_search_replace(text: str, default_path: str | None = None) -> Patch:
    """解析 Aider 风格的 SEARCH/REPLACE 块，支持一个文本里多块。"""
    lines = text.splitlines()
    edits: list[Edit] = []
    path = default_path
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.strip() == SR_OPEN:
            j = i + 1
            search: list[str] = []
            while j < len(lines) and lines[j].rstrip() != SR_MID:
                search.append(lines[j])
                j += 1
            if j >= len(lines):
                raise PatchParseError(f"第 {i + 1} 行的 SEARCH 块没有配对的 {SR_MID}")
            k = j + 1
            replace: list[str] = []
            while k < len(lines) and lines[k].rstrip() != SR_CLOSE:
                replace.append(lines[k])
                k += 1
            if k >= len(lines):
                raise PatchParseError(f"第 {i + 1} 行的 SEARCH 块没有配对的 {SR_CLOSE}")
            if path is None:
                raise PatchParseError(f"第 {i + 1} 行的 SEARCH 块前面没有文件路径")
            edits.append(Edit(path=path, search=_join(search), replace=_join(replace)))
            i = k + 1
            continue
        if line.strip() and _looks_like_path(line) and not line.startswith(("+", "-", " ", "@")):
            path = line.strip().strip("`").strip()
            if path.startswith("---") or path.startswith("+++"):
                path = None
        i += 1
    if not edits:
        raise PatchParseError("没有找到任何 SEARCH/REPLACE 块")
    return Patch(tuple(edits), name="search-replace")


def parse_unified_diff(text: str, default_path: str | None = None) -> Patch:
    """解析统一 diff。行号只进 hint_line，不做定位依据。"""
    lines = text.splitlines()
    edits: list[Edit] = []
    path: str | None = None
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("--- "):
            old = line[4:].strip()
            nxt = lines[i + 1] if i + 1 < len(lines) else ""
            if nxt.startswith("+++ "):
                new = nxt[4:].strip()
                cand = new.split("\t")[0].strip()
                if cand != "/dev/null":
                    path = _STRIP_PREFIX_RE.sub("", cand)
                elif old != "/dev/null":
                    path = _STRIP_PREFIX_RE.sub("", old.split("\t")[0].strip())
                i += 2
                continue
        m = _HUNK_RE.match(line)
        if m:
            if path is None:
                path = default_path
            if path is None:
                raise PatchParseError(f"第 {i + 1} 行的 hunk 前面没有文件名")
            old_start = int(m.group(1))
            j = i + 1
            search: list[str] = []
            replace: list[str] = []
            while j < len(lines):
                body = lines[j]
                if body.startswith("@@") or body.startswith("--- "):
                    break
                if body.startswith("\\"):          # \ No newline at end of file
                    j += 1
                    continue
                if body.startswith("+"):
                    replace.append(body[1:])
                elif body.startswith("-"):
                    search.append(body[1:])
                elif body.startswith(" "):
                    search.append(body[1:])
                    replace.append(body[1:])
                elif body == "":
                    # 空行在 diff 里通常是「上下文空行」丢了前缀
                    search.append("")
                    replace.append("")
                else:
                    break
                j += 1
            edits.append(
                Edit(
                    path=path,
                    search=_join(search),
                    replace=_join(replace),
                    hint_line=max(0, old_start - 1),
                )
            )
            i = j
            continue
        i += 1
    if not edits:
        raise PatchParseError("没有找到任何 @@ hunk")
    return Patch(tuple(edits), name="unified-diff")


def parse_patch(text: str, default_path: str | None = None) -> Patch:
    """自动识别格式。模型经常把 diff 包在 ```diff 围栏里，先剥掉。"""
    if not text or not text.strip():
        raise PatchParseError("补丁文本为空")
    body = _strip_fences(text)
    if SR_OPEN in body:
        return parse_search_replace(body, default_path)
    if _HUNK_RE.search(body) or body.lstrip().startswith(("--- ", "diff --git")):
        return parse_unified_diff(body, default_path)
    raise PatchParseError("既不是 SEARCH/REPLACE 也不是 unified diff")


def _strip_fences(text: str) -> str:
    out: list[str] = []
    for line in text.splitlines():
        if line.strip().startswith(FENCE):
            continue
        out.append(line)
    return "\n".join(out)
