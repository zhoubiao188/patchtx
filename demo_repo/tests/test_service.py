"""service 层的冒烟测试。不碰网络、不碰真实文件。"""

import os
import tempfile

from app import config, service


def fresh_repo(monkeypatch):
    tmp = tempfile.mkdtemp()
    path = os.path.join(tmp, "tickets.json")
    from app.repository import TicketRepo

    monkeypatch.setattr(service, "REPO", TicketRepo(path))
    return path


def test_create_and_get(monkeypatch):
    fresh_repo(monkeypatch)
    ticket = service.create_ticket("打印机坏了", "三楼那台", ["硬件"])
    assert ticket.status == "open"
    assert service.get_ticket(ticket.id).title == "打印机坏了"


def test_title_required(monkeypatch):
    fresh_repo(monkeypatch)
    try:
        service.create_ticket("   ")
    except ValueError as exc:
        assert "标题" in str(exc)
    else:
        raise AssertionError("空标题应当报错")


def test_archive_then_restore(monkeypatch):
    fresh_repo(monkeypatch)
    ticket = service.create_ticket("VPN 连不上")
    assert service.archive(ticket.id).status == "done"
    assert service.restore(ticket.id).status == "open"


def test_page_size_from_env(monkeypatch):
    monkeypatch.setenv("TICKET_PAGE_SIZE", "5")
    assert config.page_size() == 5
