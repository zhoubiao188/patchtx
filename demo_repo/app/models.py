"""工单实体。只用标准库 dataclass，不引第三方 ORM。"""

from dataclasses import dataclass, field
from datetime import datetime, timezone


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Ticket:
    id: str
    title: str
    body: str = ""
    status: str = "open"
    tags: list = field(default_factory=list)
    created_at: str = field(default_factory=now)
    updated_at: str = field(default_factory=now)

    def touch(self):
        self.updated_at = now()

    def to_dict(self):
        return {
            "id": self.id,
            "title": self.title,
            "body": self.body,
            "status": self.status,
            "tags": list(self.tags),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @staticmethod
    def from_dict(raw):
        return Ticket(
            id=raw["id"],
            title=raw["title"],
            body=raw.get("body", ""),
            status=raw.get("status", "open"),
            tags=list(raw.get("tags", [])),
            created_at=raw.get("created_at", now()),
            updated_at=raw.get("updated_at", now()),
        )
