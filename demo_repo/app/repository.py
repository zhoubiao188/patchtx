"""JSON 文件存储。每次操作重读文件，简单、不怕并发写坏、够用。"""

import json
import os

from app.models import Ticket


class TicketRepo:
    def __init__(self, path):
        self.path = path

    def _load(self):
        if not os.path.exists(self.path):
            return []
        with open(self.path, "r", encoding="utf-8") as fh:
            return [Ticket.from_dict(raw) for raw in json.load(fh)]

    def _save(self, tickets):
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump([t.to_dict() for t in tickets], fh, ensure_ascii=False, indent=2)

    def all(self):
        return self._load()

    def count(self):
        return len(self._load())

    def get(self, ticket_id):
        for ticket in self._load():
            if ticket.id == ticket_id:
                return ticket
        return None

    def upsert(self, ticket):
        tickets = self._load()
        for index, old in enumerate(tickets):
            if old.id == ticket.id:
                tickets[index] = ticket
                break
        else:
            tickets.append(ticket)
        self._save(tickets)
        return ticket

    def delete(self, ticket_id):
        tickets = [t for t in self._load() if t.id != ticket_id]
        self._save(tickets)
        return len(tickets)

    def page(self, offset, limit):
        tickets = self._load()
        return tickets[offset : offset + limit]
