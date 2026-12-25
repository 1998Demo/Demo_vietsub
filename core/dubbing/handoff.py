from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.dubbing.cue_audit import CueAuditSummary


@dataclass
class DubbingHandoffSession:
    """Phiên biên tập dùng chung bàn giao từ Xử lý AI sang tab 'Review phim AI'."""

    session_id: str
    batch_id: str
    video_path: Path | None
    segments: list[Any] = field(default_factory=list)
    cues: list[Any] = field(default_factory=list)
    voice_map: dict[str, Any] = field(default_factory=dict)
    dubbed_audio_path: Path | None = None
    output_video_path: Path | None = None
    audit_summary: CueAuditSummary | None = None
    orig_vol_pct: int = 20
    dub_vol_pct: int = 100
    bgm_vol_pct: int = 15
    listen_mode: str = "combined"
    text_layers: list[Any] = field(default_factory=list)
    s2_default_style: dict[str, Any] = field(default_factory=dict)
    s1_default_style: dict[str, Any] = field(default_factory=dict)
    is_partial_retry: bool = False
    cancelled: bool = False


class HandoffCoordinator:
    """Bộ điều phối chuyển tab 1 lần duy nhất cho mỗi cặp (session_id, batch_id).

    - Chống chuyển lặp khi sự kiện hoàn tất phát nhiều lần.
    - Bỏ qua lượt bị hủy hoặc kết quả đến muộn của video cũ.
    - Không chuyển tab khi là lượt chạy lại 1 câu / nhóm câu (cập nhật tại chỗ).
    - Không chuyển tab khi toàn bộ lượt thất bại hoàn toàn (0 dữ liệu biên tập).
    """

    TARGET_ROUTE_ID: str = "review_ai"

    def __init__(self) -> None:
        self._active_session_id: str = ""
        self._handed_off_keys: set[tuple[str, str]] = set()
        self._last_session: DubbingHandoffSession | None = None

    def set_active_session(self, session_id: str) -> None:
        self._active_session_id = str(session_id or "")

    @property
    def last_session(self) -> DubbingHandoffSession | None:
        return self._last_session

    def should_navigate(self, session: DubbingHandoffSession) -> tuple[bool, str]:
        """Trả về (should_switch_tab, reason) theo đúng quy tắc Ưu tiên số 1."""
        if session.cancelled:
            return False, "cancelled"
        if self._active_session_id and session.session_id != self._active_session_id:
            return False, "stale_session"
        if not session.segments and not session.cues:
            return False, "total_failure_no_data"
        if session.is_partial_retry:
            self._last_session = session
            return False, "partial_retry_inplace"
        key = (session.session_id, session.batch_id)
        if key in self._handed_off_keys:
            return False, "duplicate_batch"
        self._handed_off_keys.add(key)
        self._last_session = session
        return True, "handoff_ok"
