"""叠加文件系统：只读 + 内存暂存 + 原子提交 + 回滚。"""

import os

import pytest

from patchtx.overlay import JOURNAL_DIR, Overlay, PathEscape, TreeChanged, sha16


@pytest.fixture()
def repo(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("hi\n", encoding="utf-8")
    return tmp_path


def test_read_returns_text(repo):
    assert Overlay(repo).read("app/a.py") == "x = 1\n"


def test_read_missing_raises(repo):
    with pytest.raises(FileNotFoundError):
        Overlay(repo).read("nope.py")


def test_exists(repo):
    ov = Overlay(repo)
    assert ov.exists("app/a.py") and not ov.exists("app/b.py")


def test_sha16_matches_hash(repo):
    assert Overlay(repo).sha16("app/a.py") == sha16("x = 1\n")


def test_sha16_missing_returns_none(repo):
    assert Overlay(repo).sha16("nope.py") is None


def test_stage_does_not_touch_disk(repo):
    ov = Overlay(repo)
    ov.stage("app/a.py", "x = 2\n")
    assert (repo / "app" / "a.py").read_text(encoding="utf-8") == "x = 1\n"
    assert ov.read("app/a.py") == "x = 2\n"


def test_staged_view_is_a_copy(repo):
    ov = Overlay(repo)
    ov.stage("app/a.py", "x = 2\n")
    ov.staged["app/a.py"] = "tampered"
    assert ov.read("app/a.py") == "x = 2\n"


def test_commit_writes_and_journals(repo):
    ov = Overlay(repo)
    ov.stage("app/a.py", "x = 2\n")
    journal = ov.commit("t1")
    assert (repo / "app" / "a.py").read_text(encoding="utf-8") == "x = 2\n"
    assert journal[0].existed and journal[0].before == "x = 1\n"
    assert journal[0].delta_lines == 0


def test_commit_new_file_creates_dirs(repo):
    ov = Overlay(repo)
    ov.stage("app/sub/b.py", "y = 0\n")
    journal = ov.commit("t1")
    assert (repo / "app" / "sub" / "b.py").read_text(encoding="utf-8") == "y = 0\n"
    assert journal[0].existed is False


def test_commit_backs_up_original(repo):
    ov = Overlay(repo)
    ov.stage("app/a.py", "x = 3\n")
    ov.commit("t1")
    bak = repo / JOURNAL_DIR / "t1" / "app" / "a.py"
    assert bak.read_text(encoding="utf-8") == "x = 1\n"


def test_rollback_restores(repo):
    ov = Overlay(repo)
    ov.stage("app/a.py", "x = 3\n")
    journal = ov.commit("t1")
    ov.rollback(journal)
    assert (repo / "app" / "a.py").read_text(encoding="utf-8") == "x = 1\n"


def test_rollback_removes_created_file(repo):
    ov = Overlay(repo)
    ov.stage("app/new.py", "z = 1\n")
    journal = ov.commit("t1")
    ov.rollback(journal)
    assert not (repo / "app" / "new.py").exists()


def test_rollback_returns_count(repo):
    ov = Overlay(repo)
    ov.stage("app/a.py", "x = 3\n")
    ov.stage("README.md", "bye\n")
    assert ov.rollback(ov.commit("t1")) == 2


def test_path_escape_blocked(repo):
    with pytest.raises(PathEscape):
        Overlay(repo).read("../outside.py")


def test_absolute_path_is_rebased(repo):
    ov = Overlay(repo)
    assert ov.path_of("/app/a.py") == (repo / "app" / "a.py").resolve()


def test_windows_separator_normalised(repo):
    assert Overlay(repo).read("app\\a.py") == "x = 1\n"


def test_tree_digest_changes_with_content(repo):
    ov = Overlay(repo)
    before = ov.tree_digest()
    (repo / "app" / "a.py").write_text("x = 9\n", encoding="utf-8")
    assert Overlay(repo).tree_digest() != before


def test_tree_digest_ignores_journal(repo):
    ov = Overlay(repo)
    before = ov.tree_digest()
    ov.stage("app/a.py", "x = 3\n")
    journal = ov.commit("t1")
    ov.rollback(journal)
    assert Overlay(repo).tree_digest() == before


def test_tree_digest_ignores_git_dir(repo):
    ov = Overlay(repo)
    before = ov.tree_digest()
    git = repo / ".git"
    git.mkdir()
    (git / "HEAD").write_text("ref\n", encoding="utf-8")
    assert Overlay(repo).tree_digest() == before


def test_tree_digest_ignores_pyc(repo):
    before = Overlay(repo).tree_digest()
    (repo / "app" / "a.pyc").write_text("junk", encoding="utf-8")
    assert Overlay(repo).tree_digest() == before


def test_files_lists_sorted(repo):
    assert Overlay(repo).files() == ["README.md", "app/a.py"]


def test_commit_rolls_back_on_write_error(repo, monkeypatch):
    ov = Overlay(repo)
    ov.stage("app/a.py", "x = 3\n")
    ov.stage("app/c.py", "c = 1\n")

    import patchtx.overlay as mod

    calls = {"n": 0}
    real_replace = os.replace

    def flaky(src, dst):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("磁盘满了")
        return real_replace(src, dst)

    monkeypatch.setattr(mod.os, "replace", flaky)
    with pytest.raises(TreeChanged):
        ov.commit("t1")
    assert (repo / "app" / "a.py").read_text(encoding="utf-8") == "x = 1\n"
    assert not (repo / "app" / "c.py").exists()


def test_unstage_all_clears(repo):
    ov = Overlay(repo)
    ov.stage("app/a.py", "x = 3\n")
    ov.unstage_all()
    assert ov.read("app/a.py") == "x = 1\n"


def test_cleanup_journal(repo):
    ov = Overlay(repo)
    ov.stage("app/a.py", "x = 3\n")
    ov.commit("t1")
    ov.cleanup_journal("t1")
    assert not (repo / JOURNAL_DIR / "t1").exists()
