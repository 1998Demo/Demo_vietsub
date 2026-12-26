from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

VALID_STAGES = (0, 1, 2, 3, 4, 5, 6)  # 01 Đọc video .. 07 Render (tương thích ngược 0..3)
VALID_MODES = ("idle", "preparing", "running", "paused", "error", "warning", "needs_check", "retrying", "review", "complete", "cancelled")
STAGE_STATUS_LABELS: dict[str, str] = {
    "pending": "Chờ xử lý",
    "preparing": "Đang chuẩn bị",
    "running": "Đang xử lý",
    "active": "Đang xử lý",
    "paused": "Tạm dừng",
    "done": "Đã hoàn thành",
    "done_warning": "Hoàn thành có cảnh báo",
    "needs_check": "Cần kiểm tra",
    "retrying": "Đang thử lại",
    "failed": "Thất bại",
    "error": "Thất bại",
    "cancelled": "Đã hủy",
    "skipped": "Đã hoàn thành",
}


@dataclass
class DMProgressState:
    video_id: str = ""
    generation: int = 0
    last_seq: int = -1
    stage: int = 0
    mode: str = "idle"
    done: int = 0
    total: int = 0
    unit: str = "câu"
    detail: str = ""
    completed_ids: set[str] = field(default_factory=set)
    failed_ids: list[str] = field(default_factory=list)

    @property
    def percent(self) -> int | None:
        """Trả về phần trăm làm tròn (0..100), hoặc None nếu chưa biết tổng (total <= 0)."""
        if self.total <= 0:
            return None
        return max(0, min(100, int(round((self.done / self.total) * 100.0))))


class DMProgressController:
    """Bộ điều phối sự kiện tiến độ chuẩn §6.2:
    - bind(video_id, generation): gắn phiên video & thế hệ mới (tăng generation khi đổi video / bắt đầu / hủy).
    - update(event): lọc chặt sự kiện sai phiên, sai thế hệ (epoch), lặp hoặc ngược thứ tự (seq <= last_seq).
    - record_cue_done(cue_id): đếm duy nhất mỗi ID thành công, không đếm trùng khi thử lại.
    - dispose(): ngắt bộ điều phối mà KHÔNG xóa audio, clip hay phiên chỉnh sửa.
    """

    def __init__(self) -> None:
        self._state = DMProgressState()
        self._disposed = False

    @property
    def state(self) -> DMProgressState:
        return self._state

    def bind(self, video_id: str, generation: int) -> None:
        self._disposed = False
        self._state = DMProgressState(
            video_id=str(video_id or ""),
            generation=int(generation),
            last_seq=-1,
            stage=0,
            mode="idle",
            done=0,
            total=0,
            unit="câu",
        )

    def bump_generation(self) -> int:
        """Tăng generation khi hủy để tự động loại mọi kết quả về muộn."""
        self._state.generation += 1
        self._state.last_seq = -1
        return self._state.generation

    def record_cue_done(self, cue_id: str) -> int:
        """Đếm duy nhất mỗi cue_id thành công, không bao giờ đếm trùng khi retry."""
        cid = str(cue_id or "").strip()
        if cid:
            self._state.completed_ids.add(cid)
            if cid in self._state.failed_ids:
                self._state.failed_ids.remove(cid)
        self._state.done = len(self._state.completed_ids)
        return self._state.done

    def update(self, event: dict[str, Any]) -> bool:
        if self._disposed or not isinstance(event, dict):
            return False
        ev_vid = str(event.get("videoId", ""))
        ev_epoch = event.get("epoch")
        ev_seq = event.get("seq")
        ev_stage = event.get("stage")
        ev_mode = str(event.get("mode", ""))

        if ev_vid != self._state.video_id:
            return False
        if not isinstance(ev_epoch, int) or ev_epoch != self._state.generation:
            return False
        if not isinstance(ev_seq, int) or ev_seq <= self._state.last_seq:
            return False
        if not isinstance(ev_stage, int) or ev_stage not in VALID_STAGES:
            return False
        if ev_mode not in VALID_MODES:
            return False

        raw_total = int(event.get("total", 0) or 0)
        raw_done = int(event.get("done", 0) or 0)
        if raw_total < 0 or raw_done < 0:
            return False
        if raw_total > 0 and raw_done > raw_total:
            raw_done = raw_total

        self._state.last_seq = ev_seq
        self._state.stage = ev_stage
        self._state.mode = ev_mode
        self._state.done = raw_done
        self._state.total = raw_total
        self._state.unit = str(event.get("unit") or "câu")
        if "detail" in event:
            self._state.detail = str(event.get("detail") or "")
        return True

    def dispose(self) -> None:
        self._disposed = True
