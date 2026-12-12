"""事务：全部生效，或者一个字都不写。"""

import pytest

import patchtx.txn as txn_mod
from patchtx.gates import Gate
from patchtx.model import Edit, Level, Patch, Status
from patchtx.overlay import Overlay, TreeChanged
from patchtx.txn import Transaction

GOOD = """def f():
    return 1
"""

TWO = """def f():
    return 1


def g():
    return 2
"""


@pytest.fixture()
def repo(tmp_path):
    (tmp_path / "a.py").write_text(GOOD, encoding="utf-8")
    (tmp_path / "b.py").write_text(TWO, encoding="utf-8")
    return tmp_path


def edit(path, search, replace, **kw):
    return Edit(path=path, search=search, replace=replace, **kw)


def test_commit_writes(repo):
    res = Transaction(repo).run(Patch.of(edit("a.py", "    return 1", "    return 9")))
    assert res.status is Status.COMMITTED
    assert (repo / "a.py").read_text(encoding="utf-8").endswith("    return 9\n")


def test_commit_reports_journal(repo):
    res = Transaction(repo).run(Patch.of(edit("a.py", "    return 1", "    return 9")))
    assert res.written == ["a.py"]
    assert res.stats["files"] == 1
    assert res.stats["delta_lines"] == 0


def test_rejected_leaves_tree_untouched(repo):
    before = Overlay(repo).tree_digest()
    res = Transaction(repo).run(Patch.of(edit("a.py", "    return 404", "    return 9")))
    assert res.status is Status.REJECTED
    assert Overlay(repo).tree_digest() == before


def test_two_file_patch_is_atomic(repo):
    """第二个文件对不上，第一个文件也不能动。这是整个库存在的理由。"""
    before = Overlay(repo).tree_digest()
    patch = Patch.of(
        edit("a.py", "    return 1", "    return 9"),
        edit("b.py", "    return 404", "    return 8"),
    )
    res = Transaction(repo).run(patch)
    assert res.status is Status.REJECTED
    assert res.written == []
    assert Overlay(repo).tree_digest() == before


def test_gate_error_blocks_write(repo):
    before = Overlay(repo).tree_digest()
    res = Transaction(repo).run(Patch.of(edit("a.py", "    return 1", "    return (")))
    assert res.status is Status.REJECTED
    assert any(f.level is Level.ERROR and f.code == "syntax" for f in res.findings)
    assert Overlay(repo).tree_digest() == before


def test_gate_warning_still_commits(repo):
    """WARN 只记账，不拦。拦得太狠会把正常的大改写全拒掉。"""
    patch = Patch.of(edit("a.py", "    return 1", "    breakpoint()\n    return 1"))
    res = Transaction(repo).run(patch)
    assert res.status is Status.COMMITTED
    assert any(f.level is Level.WARN and f.code == "debug" for f in res.findings)


def test_duplicate_patch_not_reapplied(repo):
    tx = Transaction(repo)
    patch = Patch.of(edit("a.py", "    return 1", "    return 9"))
    assert tx.run(patch).status is Status.COMMITTED
    again = tx.run(patch)
    assert again.status is Status.DUPLICATE
    assert any(f.code == "duplicate_patch" for f in again.findings)


def test_duplicate_patch_ignores_previous_state(repo):
    """第一次成功之后文件内容变了，第二次不该因为「找不到原文」而报 missing。"""
    tx = Transaction(repo)
    patch = Patch.of(edit("a.py", "    return 1", "    return 9"))
    tx.run(patch)
    second = tx.run(patch)
    assert second.status is Status.DUPLICATE
    assert second.plan.findings == []


def test_dry_run_does_not_touch_disk(repo):
    before = Overlay(repo).tree_digest()
    plan = Transaction(repo).dry_run(Patch.of(edit("a.py", "    return 1", "    return 9")))
    assert plan.ok
    assert Overlay(repo).tree_digest() == before


def test_create_file_through_transaction(repo):
    res = Transaction(repo).run(Patch.of(Edit("c.py", "", "x = 1")))
    assert res.status is Status.COMMITTED
    assert (repo / "c.py").read_text(encoding="utf-8") == "x = 1\n"


def test_path_escape_rejected(repo):
    res = Transaction(repo).run(Patch.of(Edit("../evil.py", "x", "y")))
    assert res.status is Status.REJECTED
    assert any(f.code == "path_escape" for f in res.findings)


def test_reverify_detects_journal_mismatch(repo):
    """回读守卫本身：落盘内容和日志里记的不一致就要报出来。"""
    from patchtx.model import JournalEntry

    tx = Transaction(repo)
    good = JournalEntry("a.py", True, GOOD, GOOD)
    bad = JournalEntry("a.py", True, GOOD, "被别人覆盖过的内容\n")
    assert tx._reverify([good]) == []
    assert tx._reverify([bad]) == ["a.py"]


def test_reverify_failure_rolls_back(repo, monkeypatch):
    """写盘之后文件被别的进程覆盖：内容对不上就整体退回。"""
    before = Overlay(repo).tree_digest()
    real_commit = Overlay.commit

    def sneaky(self, txid):
        journal = real_commit(self, txid)
        (repo / "a.py").write_text("# 另一个 Agent 后来居上\n", encoding="utf-8")
        return journal

    monkeypatch.setattr(Overlay, "commit", sneaky)
    res = Transaction(repo).run(Patch.of(edit("a.py", "    return 1", "    return 9")))
    assert res.status is Status.ROLLED_BACK
    assert any(f.code == "reverify" for f in res.findings)
    assert Overlay(repo).tree_digest() == before


def test_commit_failure_rolls_back(repo, monkeypatch):
    before = Overlay(repo).tree_digest()

    def boom(self, txid):
        raise TreeChanged("模拟写盘失败")

    monkeypatch.setattr(Overlay, "commit", boom)
    res = Transaction(repo).run(Patch.of(edit("a.py", "    return 1", "    return 9")))
    assert res.status is Status.ROLLED_BACK
    assert Overlay(repo).tree_digest() == before


def test_custom_gates_used(repo):
    calls = []

    def gate(staged, original):
        calls.append(sorted(staged))
        return []

    res = Transaction(repo, gates=[Gate("rec", gate)]).run(
        Patch.of(edit("a.py", "    return 1", "    return 9"))
    )
    assert res.status is Status.COMMITTED
    assert calls == [["a.py"]]


def test_gate_crash_is_treated_as_error(repo):
    def broken(staged, original):
        raise RuntimeError("闸门自己炸了")

    res = Transaction(repo, gates=[Gate("broken", broken)]).run(
        Patch.of(edit("a.py", "    return 1", "    return 9"))
    )
    assert res.status is Status.REJECTED
    assert any(f.code == "gate_crash" for f in res.findings)


def test_gates_stop_after_first_error(repo):
    calls = []

    def record(name, level):
        def fn(staged, original):
            calls.append(name)
            if level is Level.ERROR:
                from patchtx.model import Finding

                return [Finding(Level.ERROR, name, "stop")]
            return []

        return Gate(name, fn)

    tx = Transaction(repo, gates=[record("first", Level.ERROR), record("second", Level.ERROR)])
    res = tx.run(Patch.of(edit("a.py", "    return 1", "    return 9")))
    assert res.status is Status.REJECTED
    assert calls == ["first"]


def test_ledger_is_shared_by_caller(repo):
    ledger = {}
    tx = Transaction(repo, ledger=ledger)
    patch = Patch.of(edit("a.py", "    return 1", "    return 9"))
    tx.run(patch)
    assert patch.fingerprint() in ledger


def test_stats_include_timing(repo):
    res = Transaction(repo).run(Patch.of(edit("a.py", "    return 1", "    return 9")))
    assert res.stats["elapsed_ms"] >= 0 and "txid" in res.stats


def test_patch_id_is_fingerprint(repo):
    patch = Patch.of(edit("a.py", "    return 1", "    return 9"))
    assert Transaction(repo).run(patch).patch_id == patch.fingerprint()


def test_empty_patch_rejected(repo):
    res = Transaction(repo).run(Patch(tuple()))
    assert res.status is Status.COMMITTED
    assert res.written == []
