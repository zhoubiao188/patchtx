"""业务逻辑。所有入口都在这里，api 层只负责搬参数和拼返回值。"""

import uuid

from app import config
from app.models import Ticket
from app.repository import TicketRepo
from app.validators import validate_body, validate_status, validate_title

REPO = TicketRepo(config.TICKET_DB)


def create_ticket(title: str, body: str = "", tags=None) -> Ticket:
    ticket = Ticket(
        id=uuid.uuid4().hex[:12],
        title=validate_title(title),
        body=validate_body(body),
        tags=list(tags or []),
    )
    REPO.upsert(ticket)
    return ticket


def list_tickets(offset: int = 0, limit: int | None = None):
    size = limit or config.page_size()
    return REPO.page(offset, size)


def get_ticket(ticket_id: str) -> Ticket:
    ticket = REPO.get(ticket_id)
    if ticket is None:
        raise LookupError(f"工单不存在：{ticket_id}")
    return ticket


def update_status(ticket_id: str, status: str) -> Ticket:
    ticket = get_ticket(ticket_id)
    ticket.status = validate_status(status)
    ticket.touch()
    REPO.upsert(ticket)
    return ticket


def archive(ticket_id: str) -> Ticket:
    ticket = REPO.get(ticket_id)
    if ticket is None:
        raise LookupError(f"工单不存在：{ticket_id}")
    ticket.status = "done"
    ticket.touch()
    REPO.upsert(ticket)
    return ticket


def restore(ticket_id: str) -> Ticket:
    ticket = REPO.get(ticket_id)
    if ticket is None:
        raise LookupError(f"工单不存在：{ticket_id}")
    ticket.status = "open"
    ticket.touch()
    REPO.upsert(ticket)
    return ticket


def delete_ticket(ticket_id: str) -> int:
    return REPO.delete(ticket_id)
