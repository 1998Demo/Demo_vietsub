from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal

from core.hv_tracks import (
    AutoTrackCue,
    AutoTrackProjectStore,
    SyncIssue,
    detect_sync_issues,
    make_cue_id,
)
from core.models import Segment


class AutoTracksBridge(QObject):
    """Cầu nối luồng an toàn (Thread-Safe Bridge) từ Pipeline Dịch & TTS sang Timeline UI.

    Mọi tín hiệu Qt tự động chuyển sang UI Thread (QueuedConnection) khi được gọi từ worker nền,
    đảm bảo cập nhật từng Clip tăng dần mà không render lại toàn bộ Timeline và không dừng video.
    """

    subtitle_cue_ready = Signal(str, object)  # (video_id, AutoTrackCue)
    audio_cue_ready = Signal(str, object)     # (video_id, AutoTrackCue)
    cue_updated = Signal(str, object)         # (video_id, AutoTrackCue)
    sync_issues_updated = Signal(str, list)   # (video_id, list[SyncIssue])

    def __init__(self, store: AutoTrackProjectStore | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.store = store or AutoTrackProjectStore()

    def on_segment_translated(
        self,
        video_id: str,
        seg: Segment,
        auto_save: bool = True,
    ) -> AutoTrackCue:
        """Gọi ngay khi dịch xong 1 câu -> tạo/cập nhật Subtitle Clip trên Timeline và tự lưu ngay."""
        cid = make_cue_id(seg.index, seg.id)
        if self.store.is_deleted(video_id, cid):
            return None  # Không tự khôi phục câu người dùng đã chủ động xóa
        cue = self.store.get_cue(video_id, cid)
        if cue is None:
            cue = AutoTrackCue.from_segment(video_id, seg)
        else:
            old_text = (cue.translated_text or "").strip()
            new_text = (seg.translated_text or "").strip()
            cue.source_text = seg.source_text or cue.source_text
            cue.translated_text = seg.translated_text or ""
            cue.speaker_id = seg.speaker_id or cue.speaker_id
            cue.orig_start_ms = seg.start_ms
            cue.orig_end_ms = seg.end_ms
            if old_text and new_text and old_text != new_text and cue.has_valid_audio():
                cue.dirty_tts = True
        self.store.upsert_cue(cue, auto_save=auto_save)
        issues = detect_sync_issues(self.store.get_cues(video_id), self.store.get_video_duration(video_id))
        self.subtitle_cue_ready.emit(video_id, cue)
        self.sync_issues_updated.emit(video_id, issues)
        return cue

    def on_segment_synthesized(
        self,
        video_id: str,
        seg: Segment,
        voice_id: str = "",
        provider_id: str = "",
        auto_save: bool = True,
    ) -> AutoTrackCue:
        """Gọi ngay khi TTS tạo xong 1 câu -> đưa Audio Clip + Waveform xuống Timeline ngay lập tức.
        Bảo toàn vị trí người dùng đã kéo thủ công (manual_audio_pos) và xóa cờ dirty_tts."""
        cid = make_cue_id(seg.index, seg.id)
        if self.store.is_deleted(video_id, cid):
            return None  # Không tự khôi phục câu người dùng đã chủ động xóa
        cue = self.store.get_cue(video_id, cid)
        if cue is None:
            cue = AutoTrackCue.from_segment(video_id, seg, voice_id=voice_id, provider_id=provider_id)
        else:
            cue.speaker_id = seg.speaker_id or cue.speaker_id
            cue.source_text = seg.source_text or cue.source_text
            if (seg.translated_text or "").strip():
                cue.translated_text = seg.translated_text
            cue.audio_path = seg.tts_audio_path or cue.audio_path
            if seg.tts_duration_ms > 0:
                cue.audio_duration_ms = seg.tts_duration_ms
            if voice_id:
                cue.voice_id = voice_id
            if provider_id:
                cue.provider_id = provider_id
            if seg.tts_speed_applied > 0:
                cue.speed = seg.tts_speed_applied
            if not cue.manual_audio_pos:
                cue.audio_start_ms = cue.sub_start_ms
            dur = cue.audio_duration_ms if cue.audio_duration_ms > 0 else max(100, cue.sub_end_ms - cue.sub_start_ms)
            cue.audio_end_ms = cue.audio_start_ms + dur
            cue.align_subtitle_to_audio_tail()
            cue.dirty_tts = False

        self.store.upsert_cue(cue, auto_save=auto_save)
        self.subtitle_cue_ready.emit(video_id, cue)
        issues = detect_sync_issues(self.store.get_cues(video_id), self.store.get_video_duration(video_id))
        self.audio_cue_ready.emit(video_id, cue)
        self.sync_issues_updated.emit(video_id, issues)
        return cue

    def mark_translation_edited(self, video_id: str, cue_id: str, new_text: str) -> AutoTrackCue | None:
        """Đánh dấu câu thoại đã chỉnh sửa bản dịch -> bật cờ cần 'Tạo lại giọng' mà không mất câu khác."""
        cue = self.store.get_cue(video_id, cue_id)
        if cue is None:
            return None
        cue.translated_text = new_text
        cue.manual_text_edited = True
        if cue.has_valid_audio():
            cue.dirty_tts = True
        self.store.upsert_cue(cue, auto_save=True)
        issues = detect_sync_issues(self.store.get_cues(video_id), self.store.get_video_duration(video_id))
        self.cue_updated.emit(video_id, cue)
        self.sync_issues_updated.emit(video_id, issues)
        return cue

    def update_cue_timing(
        self,
        video_id: str,
        cue_id: str,
        is_audio: bool,
        start_ms: int,
        end_ms: int,
    ) -> AutoTrackCue | None:
        """Cập nhật thời điểm bắt đầu/kết thúc khi kéo Clip trên Timeline (tôn trọng liên kết linked)."""
        cue = self.store.get_cue(video_id, cue_id)
        if cue is None:
            return None
        start_ms = max(0, int(start_ms))
        end_ms = max(start_ms + 100, int(end_ms))
        if is_audio:
            delta = start_ms - cue.audio_start_ms
            cue.audio_start_ms = start_ms
            cue.audio_end_ms = end_ms
            cue.manual_audio_pos = True
            if cue.linked:
                sub_dur = cue.sub_duration_ms
                cue.sub_start_ms = max(0, cue.sub_start_ms + delta)
                cue.sub_end_ms = cue.sub_start_ms + sub_dur
        else:
            delta = start_ms - cue.sub_start_ms
            cue.sub_start_ms = start_ms
            cue.sub_end_ms = end_ms
            if cue.linked:
                aud_dur = max(100, cue.audio_end_ms - cue.audio_start_ms)
                cue.audio_start_ms = max(0, cue.audio_start_ms + delta)
                cue.audio_end_ms = cue.audio_start_ms + aud_dur
                cue.manual_audio_pos = True

        self.store.upsert_cue(cue, auto_save=True)
        issues = detect_sync_issues(self.store.get_cues(video_id), self.store.get_video_duration(video_id))
        self.cue_updated.emit(video_id, cue)
        self.sync_issues_updated.emit(video_id, issues)
        return cue

    def restore_original_timing(self, video_id: str, cue_id: str) -> AutoTrackCue | None:
        cue = self.store.get_cue(video_id, cue_id)
        if cue is None:
            return None
        cue.sub_start_ms = cue.orig_start_ms
        cue.sub_end_ms = cue.orig_end_ms
        cue.audio_start_ms = cue.orig_start_ms
        dur = cue.audio_duration_ms if cue.audio_duration_ms > 0 else max(100, cue.orig_end_ms - cue.orig_start_ms)
        cue.audio_end_ms = cue.orig_start_ms + dur
        cue.delay_ms = 0
        cue.manual_audio_pos = False
        self.store.upsert_cue(cue, auto_save=True)
        issues = detect_sync_issues(self.store.get_cues(video_id), self.store.get_video_duration(video_id))
        self.cue_updated.emit(video_id, cue)
        self.sync_issues_updated.emit(video_id, issues)
        return cue

    def fit_audio_to_subtitle(self, video_id: str, cue_id: str) -> AutoTrackCue | None:
        cue = self.store.get_cue(video_id, cue_id)
        if cue is None:
            return None
        cue.audio_start_ms = cue.sub_start_ms
        cue.delay_ms = 0
        if cue.audio_duration_ms > 0 and cue.sub_duration_ms > 0:
            ratio = cue.audio_duration_ms / cue.sub_duration_ms
            cue.speed = round(max(0.6, min(1.8, ratio)), 2)
        cue.audio_end_ms = cue.sub_end_ms
        self.store.upsert_cue(cue, auto_save=True)
        issues = detect_sync_issues(self.store.get_cues(video_id), self.store.get_video_duration(video_id))
        self.cue_updated.emit(video_id, cue)
        self.sync_issues_updated.emit(video_id, issues)
        return cue

    def load_video_timeline(
        self,
        video_id: str,
        segments: list[Segment],
        voice_map: dict[str, Any] | None = None,
        video_duration_ms: int = 0,
    ) -> list[AutoTrackCue]:
        cues = self.store.sync_with_segments(video_id, segments, voice_map=voice_map, video_duration_ms=video_duration_ms)
        issues = detect_sync_issues(cues, self.store.get_video_duration(video_id))
        self.sync_issues_updated.emit(video_id, issues)
        return cues
