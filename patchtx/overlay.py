"""叠加文件系统：计划阶段只读 + 内存暂存，提交时才落盘，并且每一步都能回滚。

Agent 改代码最贵的错误不是「改错一行」，而是「改了一半」。
所以这里把写入拆成三段：stage（只进内存）→ commit（原子替换 + 备份）→ verify（重新读回来对 sha）。
"""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from pathlib import Path

JOURNAL_DIR = ".patchtx"
SKIP_DIRS = {JOURNAL_DIR, ".git", "__pycache__", ".pytest_cache"}


class TreeChanged(RuntimeError):
    """提交过程中磁盘和预期不一致，事务已中止并回滚。"""


class PathEscape(ValueError):
    """补丁里的路径跳出了仓库根目录。"""


def sha16(data: str) -> str:
    return hashlib.sha256(data.encode("utf-8")).hexdigest()[:16]


class Overlay:
    def __init__(self, root: str | Path, journal_dir: str | Path | None = None):
        self.root = Path(root).resolve()
        self.journal_dir = Path(journal_dir) if journal_dir else self.root / JOURNAL_DIR
        self._staged: dict[str, str] = {}
        self._journal: list = []

    # ---------- 读 ----------

    def path_of(self, rel: str) -> Path:
        rel = rel.replace("\\", "/").lstrip("/")
        target = (self.root / rel).resolve()
        if target != self.root and self.root not in target.parents:
            raise PathEscape(f"{rel} 跳出了仓库根目录")
        return target

    def exists(self, rel: str) -> bool:
        return self.path_of(rel).is_file()

    def read(self, rel: str) -> str:
        if rel in self._staged:
            return self._staged[rel]
        p = self.path_of(rel)
        if not p.is_file():
            raise FileNotFoundError(rel)
        return p.read_text(encoding="utf-8")

    def sha16(self, rel: str) -> str | None:
        try:
            return sha16(self.read(rel))
        except FileNotFoundError:
            return None

    def files(self) -> list[str]:
        out: list[str] = []
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for name in filenames:
                rel = os.path.relpath(os.path.join(dirpath, name), self.root).replace("\\", "/")
                if rel.endswith(".pyc"):
                    continue
                out.append(rel)
        return sorted(out)

    def tree_digest(self) -> str:
        """整棵树的指纹，用来判断「有没有被改动」。"""
        h = hashlib.sha256()
        for rel in self.files():
            h.update(rel.encode())
            h.update(b"\0")
            h.update(self.read(rel).encode())
            h.update(b"\0")
        return h.hexdigest()

    # ---------- 写（内存） ----------

    def stage(self, rel: str, text: str) -> None:
        self.path_of(rel)  # 顺便做一次越界检查
        self._staged[rel] = text

    @property
    def staged(self) -> dict[str, str]:
        return dict(self._staged)

    def unstage_all(self) -> None:
        self._staged.clear()

    # ---------- 提交 ----------

    def commit(self, txid: str) -> list:
        from patchtx.model import JournalEntry

        backup_root = self.journal_dir / txid
        written: list[JournalEntry] = []
        try:
            for rel, text in self._staged.items():
                target = self.path_of(rel)
                existed = target.is_file()
                before = target.read_text(encoding="utf-8") if existed else ""
                if existed:
                    bak = backup_root / rel.replace("\\", "/")
                    bak.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(target, bak)
                target.parent.mkdir(parents=True, exist_ok=True)
                fd, tmp = tempfile.mkstemp(dir=str(target.parent), prefix=".patchtx-", suffix=".tmp")
                with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
                    fh.write(text)
                os.replace(tmp, target)
                written.append(JournalEntry(rel, existed, before, text))
        except Exception as exc:  # 任何一步失败，把已经写下去的退回去
            self.rollback(written)
            raise TreeChanged(f"提交失败已回滚：{exc}") from exc
        self._journal = written
        self._staged.clear()
        return written

    def rollback(self, journal: list) -> int:
        restored = 0
        for entry in reversed(journal):
            target = self.path_of(entry.path)
            if entry.existed:
                target.write_text(entry.before, encoding="utf-8", newline="")
            elif target.exists():
                target.unlink()
            restored += 1
        return restored

    def cleanup_journal(self, txid: str) -> None:
        shutil.rmtree(self.journal_dir / txid, ignore_errors=True)
