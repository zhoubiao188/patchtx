"""端到端：在 demo_repo 的真实副本上跑补丁，落盘之后必须还能编译。"""

import shutil
from pathlib import Path

import pytest

from patchtx.model import Edit, Patch, Status
from patchtx.overlay import Overlay
from patchtx.parse import parse_patch
from patchtx.txn import Transaction

DEMO = Path(__file__).resolve().parent.parent / "demo_repo"


@pytest.fixture()
def repo(tmp_path):
    dst = tmp_path / "repo"
    shutil.copytree(DEMO, dst)
    return dst


def all_compile(root: Path) -> bool:
    for path in root.rglob("*.py"):
        try:
            compile(path.read_text(encoding="utf-8"), str(path), "exec")
        except SyntaxError:
            return False
    return True


def test_patch_real_file(repo):
    patch = Patch.of(
        Edit(
            "app/validators.py",
            '    if len(text) > config.MAX_TITLE:\n        raise ValueError(f"标题不能超过 {config.MAX_TITLE} 个字符")',
            '    if len(text) > config.MAX_TITLE:\n        raise ValueError(f"标题不能超过 {config.MAX_TITLE} 个字符，当前 {len(text)}")',
        )
    )
    res = Transaction(repo).run(patch)
    assert res.status is Status.COMMITTED
    assert "当前 {len(text)}" in (repo / "app" / "validators.py").read_text(encoding="utf-8")
    assert all_compile(repo)


def test_three_file_patch_commits_together(repo):
    patch = Patch.of(
        Edit("app/config.py", "MAX_BODY = 4000", "MAX_BODY = 8000"),
        Edit("app/models.py", 'status: str = "open"', 'status: str = "open"  # 待处理'),
        Edit("app/service.py", "    size = limit or config.page_size()", "    size = limit or config.PAGE_SIZE"),
    )
    res = Transaction(repo).run(patch)
    assert res.status is Status.COMMITTED
    assert res.stats["files"] == 3
    assert all_compile(repo)


def test_one_bad_hunk_blocks_everything(repo):
    before = Overlay(repo).tree_digest()
    patch = Patch.of(
        Edit("app/config.py", "MAX_BODY = 4000", "MAX_BODY = 8000"),
        Edit("app/service.py", "def not_here():", "def still_not_here():"),
    )
    res = Transaction(repo).run(patch)
    assert res.status is Status.REJECTED
    assert Overlay(repo).tree_digest() == before


def test_unified_diff_end_to_end(repo):
    text = """--- a/app/validators.py
+++ b/app/validators.py
@@ -14,3 +14,5 @@
 def validate_status(status: str) -> str:
     value = (status or "").strip().lower()
+    if value == "closed":
+        raise ValueError("已关闭的工单不能改状态")
     if value not in config.STATUSES:
"""
    patch = parse_patch(text)
    res = Transaction(repo).run(patch)
    assert res.status is Status.COMMITTED
    body = (repo / "app" / "validators.py").read_text(encoding="utf-8")
    assert "已关闭的工单不能改状态" in body
    assert all_compile(repo)


def test_reindent_keeps_file_valid(repo):
    """搜索块整块反缩进，落盘后必须回到正确缩进，否则语法就崩了。"""
    patch = Patch.of(
        Edit(
            "app/service.py",
            "ticket = get_ticket(ticket_id)\nticket.status = validate_status(status)\nticket.touch()",
            "ticket = get_ticket(ticket_id)\nticket.status = validate_status(status)\nif ticket.status == \"closed\":\n    raise ValueError(\"已关闭\")\nticket.touch()",
        )
    )
    res = Transaction(repo).run(patch)
    assert res.status is Status.COMMITTED
    body = (repo / "app" / "service.py").read_text(encoding="utf-8")
    assert "\n    if ticket.status == \"closed\":" in body
    assert all_compile(repo)
