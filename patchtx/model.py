"""数据结构。全部用 dataclass，方便测试里直接比较。"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from enum import Enum


class Level(str, Enum):
    ERROR = "error"
    WARN = "warn"
    INFO = "info"


class Status(str, Enum):
    COMMITTED = "COMMITTED"      # 全部落地并校验通过
    REJECTED = "REJECTED"        # 计划阶段就否了，磁盘一个字没动
    ROLLED_BACK = "ROLLED_BACK"  # 写盘中途/校验失败，已回滚
    DUPLICATE = "DUPLICATE"      # 同一份补丁重复投递，直接返回上次结果


@dataclass(frozen=True)
class Edit:
    """一个「把 search 换成 replace」的最小单元。

    这是统一表示：unified diff 和 SEARCH/REPLACE 都会先归一到它。
    - path：仓库相对路径
    - search / replace：不含 diff 前缀的原文块
    - occurrence：search 在文件里出现多次时，指定取第几个（0 起）
    - expect_sha：Agent 读文件时看到的 sha256 前 16 位，用于发现「文件已经被人改过」
    - hint_line：Agent 以为的行号（仅当同分时的加权参考，绝不当真）
    """

    path: str
    search: str
    replace: str
    occurrence: int | None = None
    expect_sha: str | None = None
    hint_line: int | None = None
    note: str = ""

    def key(self) -> str:
        return f"{self.path}::{self.occurrence}::{self.expect_sha}::{self.hint_line}"


@dataclass
class Resolution:
    """一个 Edit 在具体文件里的落点。"""

    edit: Edit
    start: int = -1          # 0 起行号，-1 表示没找到
    end: int = -1            # 不含
    score: float = 0.0
    strategy: str = "none"   # exact / trailing / indent / fuzzy / none
    status: str = "missing"  # resolved / ambiguous / missing / stale / conflict
    message: str = ""
    indent_delta: int = 0
    new_text: str = ""      # 归一化后的替换块（已剪掉排版空行），落盘时按它写

    @property
    def ok(self) -> bool:
        return self.status == "resolved"

    @property
    def lines(self) -> int:
        return max(0, self.end - self.start)


@dataclass
class Finding:
    level: Level
    code: str
    message: str
    path: str = ""

    def __str__(self) -> str:
        where = f"[{self.path}] " if self.path else ""
        return f"{self.level.value.upper()} {self.code} {where}{self.message}"


@dataclass
class Plan:
    """一次补丁的完整预演结果。这一步不碰磁盘。"""

    patch: Patch
    resolutions: list[Resolution] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)

    @property
    def errors(self) -> list[Finding]:
        return [f for f in self.findings if f.level is Level.ERROR]

    @property
    def ok(self) -> bool:
        return not self.errors and all(r.ok for r in self.resolutions)

    def add(self, level: Level, code: str, message: str, path: str = "") -> None:
        self.findings.append(Finding(level, code, message, path))

    @property
    def paths(self) -> list[str]:
        seen: list[str] = []
        for r in self.resolutions:
            if r.edit.path not in seen:
                seen.append(r.edit.path)
        return seen


@dataclass(frozen=True)
class Patch:
    edits: tuple[Edit, ...]
    name: str = ""

    @staticmethod
    def of(*edits: Edit, name: str = "") -> "Patch":
        return Patch(tuple(edits), name)

    def fingerprint(self) -> str:
        payload = [
            {
                "path": e.path,
                "search": hashlib.sha256(e.search.encode()).hexdigest(),
                "replace": hashlib.sha256(e.replace.encode()).hexdigest(),
                "occurrence": e.occurrence,
                "expect_sha": e.expect_sha,
            }
            for e in self.edits
        ]
        raw = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(raw.encode()).hexdigest()[:16]

    def __len__(self) -> int:
        return len(self.edits)


@dataclass
class JournalEntry:
    """一行日志 = 一个可回滚的动作。"""

    path: str
    existed: bool
    before: str      # 原始内容（文件不存在时为空串）
    after: str

    @property
    def delta_lines(self) -> int:
        return len(self.after.splitlines()) - len(self.before.splitlines())


@dataclass
class Result:
    status: Status
    patch: Patch
    plan: Plan
    findings: list[Finding] = field(default_factory=list)
    journal: list[JournalEntry] = field(default_factory=list)
    stats: dict = field(default_factory=dict)

    @property
    def patch_id(self) -> str:
        return self.patch.fingerprint()

    @property
    def written(self) -> list[str]:
        return [j.path for j in self.journal]
