"""配置项。本地有默认值，部署时用环境变量覆盖。

原则：配置只在一处读，别让每个模块自己 getenv，否则改一个默认值要翻十个文件。
"""

import os

TICKET_DB = os.environ.get("TICKET_DB", "tickets.json")
MAX_TITLE = 80
MAX_BODY = 4000
PAGE_SIZE = 20
STATUSES = ("open", "doing", "done", "closed")


def page_size():
    raw = os.environ.get("TICKET_PAGE_SIZE")
    if not raw:
        return PAGE_SIZE
    try:
        return max(1, int(raw))
    except ValueError:
        return PAGE_SIZE
