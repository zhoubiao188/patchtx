"""HTTP 层。这里故意不引框架，用最薄的函数把 service 包一层。"""

from app import service


def handle_create(payload: dict) -> dict:
    ticket = service.create_ticket(
        title=payload.get("title", ""),
        body=payload.get("body", ""),
        tags=payload.get("tags"),
    )
    return {"code": 0, "data": ticket.to_dict()}


def handle_list(payload: dict) -> dict:
    offset = int(payload.get("offset", 0))
    limit = payload.get("limit")
    items = service.list_tickets(offset, int(limit) if limit else None)
    return {"code": 0, "data": [t.to_dict() for t in items]}


def handle_status(payload: dict) -> dict:
    ticket = service.update_status(payload["id"], payload.get("status", ""))
    return {"code": 0, "data": ticket.to_dict()}


def handle_archive(payload: dict) -> dict:
    ticket = service.archive(payload["id"])
    return {"code": 0, "data": ticket.to_dict()}


def handle_restore(payload: dict) -> dict:
    ticket = service.restore(payload["id"])
    return {"code": 0, "data": ticket.to_dict()}


ROUTES = {
    "create": handle_create,
    "list": handle_list,
    "status": handle_status,
    "archive": handle_archive,
    "restore": handle_restore,
}


def dispatch(action: str, payload: dict) -> dict:
    handler = ROUTES.get(action)
    if handler is None:
        return {"code": 404, "message": f"未知动作：{action}"}
    try:
        return handler(payload)
    except LookupError as exc:
        return {"code": 404, "message": str(exc)}
    except ValueError as exc:
        return {"code": 400, "message": str(exc)}
