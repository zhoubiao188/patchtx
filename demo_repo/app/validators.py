"""入参校验。错误信息会直接回给用户，所以写具体一点。"""

from app import config


def validate_title(title: str) -> str:
    text = (title or "").strip()
    if not text:
        raise ValueError("标题不能为空")
    if len(text) > config.MAX_TITLE:
        raise ValueError(f"标题不能超过 {config.MAX_TITLE} 个字符")
    return text


def validate_body(body: str) -> str:
    text = (body or "").strip()
    if len(text) > config.MAX_BODY:
        raise ValueError(f"内容不能超过 {config.MAX_BODY} 个字符")
    return text


def validate_status(status: str) -> str:
    value = (status or "").strip().lower()
    if value not in config.STATUSES:
        raise ValueError(f"未知状态：{status}")
    return value
