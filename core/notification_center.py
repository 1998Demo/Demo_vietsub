from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from typing import Callable


@dataclass
class AppNotification:
    id: str
    code: str
    level: str  # info | success | warning | error
    title: str
    message: str
    cause: str = ""
    fix_hint: str = ""
    details: str = ""
    timestamp: str = field(default_factory=lambda: datetime.datetime.now().strftime("%H:%M:%S"))
    read: bool = False


class NotificationCenter:
    """Trung tâm thông báo & quản lý lỗi tiếng Việt tập trung — không ném traceback dài lên UI chính."""

    def __init__(self, max_items: int = 80) -> None:
        self._items: list[AppNotification] = []
        self._max_items = max(20, int(max_items))
        self._listeners: list[Callable[[AppNotification], None]] = []
        self._seq = 0

    def subscribe(self, fn: Callable[[AppNotification], None]) -> None:
        if fn not in self._listeners:
            self._listeners.append(fn)

    def push(
        self,
        *,
        level: str,
        title: str,
        message: str,
        code: str = "D98-INFO",
        cause: str = "",
        fix_hint: str = "",
        details: str = "",
    ) -> AppNotification:
        self._seq += 1
        item = AppNotification(
            id=f"ntf_{self._seq}",
            code=code,
            level=level,
            title=title,
            message=message,
            cause=cause,
            fix_hint=fix_hint,
            details=details,
        )
        self._items.insert(0, item)
        if len(self._items) > self._max_items:
            self._items = self._items[: self._max_items]
        for cb in list(self._listeners):
            try:
                cb(item)
            except Exception:
                pass
        return item

    def list_all(self) -> list[AppNotification]:
        return list(self._items)

    def unread_count(self) -> int:
        return sum(1 for x in self._items if not x.read)

    def mark_all_read(self) -> None:
        for x in self._items:
            x.read = True

    def clear(self) -> None:
        self._items.clear()


_GLOBAL_CENTER: NotificationCenter | None = None


def get_notification_center() -> NotificationCenter:
    global _GLOBAL_CENTER
    if _GLOBAL_CENTER is None:
        _GLOBAL_CENTER = NotificationCenter()
    return _GLOBAL_CENTER
