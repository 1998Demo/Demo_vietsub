from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, QRectF, QUrl, Signal
from PySide6.QtGui import QColor, QPainter, QPaintEvent
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import QWidget

from core.hv_tracks import AutoTrackCue, extract_audio_waveform_peaks


class VUMeterBar(QWidget):
    """Đồng hồ mức tín hiệu âm thanh VU Meter thực tế (xanh lá → vàng → đỏ) có giữ đỉnh mượt."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._level: float = 0.0
        self._peak: float = 0.0
        self.setFixedSize(64, 10)
        self.setToolTip("Mức tín hiệu âm thanh thực tế (VU Meter)")

    def set_level(self, level: float) -> None:
        lv = max(0.0, min(1.0, float(level)))
        self._level = lv
        if lv >= self._peak:
            self._peak = lv
        else:
            self._peak = max(lv, self._peak - 0.06)
        self.update()

    def level(self) -> float:
        return self._level

    def paintEvent(self, _event: QPaintEvent) -> None:  # type: ignore[override]
        p = QPainter(self)
        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, QColor("#181920"))

        segs = 12
        gap = 1
        sw = max(2.0, (w - (segs + 1) * gap) / segs)
        lit = int(round(self._level * segs))
        peak_idx = int(round(self._peak * (segs - 1))) if self._peak > 0.04 else -1

        for i in range(segs):
            x = gap + i * (sw + gap)
            rect = QRectF(x, 1.5, sw, h - 3.0)
            if i < 7:
                col = QColor("#22C55E")
            elif i < 10:
                col = QColor("#F59E0B")
            else:
                col = QColor("#EF4444")

            if i < lit:
                p.fillRect(rect, col)
            elif i == peak_idx:
                col.setAlpha(200)
                p.fillRect(rect, col)
            else:
                p.fillRect(rect, QColor("#262834"))
        p.end()


class TimelineDubAudioSyncer(QObject):
    """Bộ đồng bộ phát giọng lồng AI & nhạc nền theo thời gian thực với VideoTimelinePlayer.

    - Phát đúng Audio Clip từ Timeline khi Video đang Play, dừng ngay khi Pause/Stop/Seek.
    - Không phát trùng giọng đọc và không yêu cầu xuất video trước khi nghe thử.
    - Tính toán mức tín hiệu âm thanh thực tế (RMS/peak) cho 3 đồng hồ VU Meter.
    """

    active_cue_changed = Signal(str)  # cue_id đang phát ("" nếu không có)
    vu_levels_updated = Signal(float, float, float)  # (orig_level, dub_level, bgm_level)
    player_error = Signal(str)  # thông báo lỗi khi bộ phát âm thanh gặp sự cố

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._cues: list[AutoTrackCue] = []
        self._peaks_cache: dict[str, list[float]] = {}
        self._active_cue_id: str = ""
        self._active_source: str = ""
        self._is_playing: bool = False
        self._last_pos_ms: int = 0
        self._baked_video_mode: bool = False
        self._merged_dub_path: str = ""
        self._merged_dub_mtime: float = 0.0
        self._playback_rate: float = 1.0
        self._pending_seek_ms: int | None = None
        self._last_player_error: str = ""

        # Trạng thái mixer
        self._listen_mode: str = "combined"  # combined | orig_only | dub_only
        self._orig_vol_pct: int = 20
        self._dub_vol_pct: int = 100
        self._bgm_vol_pct: int = 15
        self._orig_muted: bool = False
        self._dub_muted: bool = False
        self._bgm_muted: bool = False
        self._solo_speaker: str = ""
        self._dub_track_muted: bool = False

        # Bộ phát riêng cho giọng lồng AI
        self.dub_audio_out = QAudioOutput(self)
        self.dub_audio_out.setMuted(False)
        self.dub_player = QMediaPlayer(self)
        self.dub_player.setAudioOutput(self.dub_audio_out)
        self.dub_player.mediaStatusChanged.connect(self._on_dub_status)
        self.dub_player.errorOccurred.connect(self._on_dub_error)

        # Bộ phát riêng cho nhạc nền (BGM)
        self.bgm_audio_out = QAudioOutput(self)
        self.bgm_player = QMediaPlayer(self)
        self.bgm_player.setAudioOutput(self.bgm_audio_out)
        self.bgm_player.mediaStatusChanged.connect(self._on_bgm_status)
        self._bgm_path: str = ""
        self._bgm_loop: bool = True

    def set_baked_video_mode(self, enabled: bool) -> None:
        """Bật khi Video Player đang phát video thành phẩm đã trộn sẵn giọng lồng (chống phát chồng 2 giọng!)."""
        self._baked_video_mode = bool(enabled)
        if self._baked_video_mode:
            self.stop_dub_audio()

    def _on_dub_error(self, _err, err_str: str) -> None:
        msg = (err_str or "Lỗi bộ phát âm thanh giọng AI").strip()
        self._last_player_error = msg
        self.player_error.emit(msg)

    def reset_player(self) -> None:
        """Khởi tạo lại bộ phát giọng AI khi Preview bị lỗi mà không cần gọi lại AI."""
        self.stop_dub_audio()
        self._last_player_error = ""
        self.dub_player.setSource(QUrl())
        self.dub_audio_out.setMuted(False)
        self._apply_volumes()
        if self._merged_dub_path and Path(self._merged_dub_path).is_file():
            self.dub_player.setSource(QUrl.fromLocalFile(self._merged_dub_path))

    def set_playback_rate(self, rate: float) -> None:
        self._playback_rate = max(0.5, min(2.0, float(rate)))
        if self._active_source == self._merged_dub_path:
            self.dub_player.setPlaybackRate(self._playback_rate)

    def is_preview_audio_ready(self) -> tuple[bool, str]:
        """Xác nhận thực tế rằng Preview đã nhận nguồn giọng lồng hợp lệ trước khi báo Sẵn sàng."""
        if self._last_player_error:
            return False, f"Lỗi Preview: {self._last_player_error}"
        if self._baked_video_mode:
            return True, "Video đã trộn giọng lồng"
        if self._merged_dub_path:
            p = Path(self._merged_dub_path)
            if p.is_file() and p.stat().st_size > 44:
                return True, f"Đã nạp track lồng tiếng ({p.name})"
        valid_cues = sum(1 for c in self._cues if c.has_valid_audio())
        if valid_cues > 0:
            return True, f"Đã nạp {valid_cues} clip giọng AI trên Timeline"
        return False, "Chưa có tệp giọng lồng hợp lệ được nạp vào Preview"

    def set_merged_dub_audio(self, path: str | Path | None) -> None:
        """Gán file WAV lồng tiếng đã ghép liền mạch cả Timeline; tự phát hiện file mới ghi đè để tránh cache cũ."""
        p_obj = Path(path).resolve() if (path and Path(path).is_file()) else None
        p = str(p_obj) if p_obj else ""
        mtime = float(p_obj.stat().st_mtime) if p_obj else 0.0
        changed = (p != self._merged_dub_path) or (p and abs(mtime - self._merged_dub_mtime) > 1e-6)
        if changed:
            self._merged_dub_path = p
            self._merged_dub_mtime = mtime
            self._last_player_error = ""
            # Dừng & nạp lại nguồn mới ngay để không bao giờ phát nhầm bản WAV cũ
            self.stop_dub_audio()
            if p:
                self.dub_audio_out.setMuted(False)
                self._apply_volumes()
                self.dub_player.setSource(QUrl.fromLocalFile(p))
            else:
                self.dub_player.setSource(QUrl())

    def set_cues(self, cues: list[AutoTrackCue]) -> None:
        self._cues = list(cues)
        # Nạp sẵn waveform đã tính (nếu có) để không bao giờ đọc ổ đĩa trên UI Thread khi đang phát
        for c in self._cues:
            peaks = getattr(c, "waveform_peaks", None) or getattr(c, "waveform", None)
            if c.audio_path and peaks and c.audio_path not in self._peaks_cache:
                self._peaks_cache[c.audio_path] = list(peaks)
        # Nếu cue đang phát đã bị xóa -> dừng ngay lập tức!
        if (
            self._active_cue_id
            and self._active_cue_id != "__merged__"
            and not any(c.cue_id == self._active_cue_id and c.has_valid_audio() for c in self._cues)
        ):
            self.stop_dub_audio()

    def set_bgm_path(self, path: str | Path | None, loop: bool = True) -> None:
        self._bgm_loop = bool(loop)
        p = str(path) if path else ""
        if p != self._bgm_path:
            self._bgm_path = p
            if p and Path(p).is_file():
                self.bgm_player.setSource(QUrl.fromLocalFile(str(Path(p).resolve())))
            else:
                self.bgm_player.stop()

    def set_mixer_state(
        self,
        *,
        listen_mode: str | None = None,
        orig_vol_pct: int | None = None,
        dub_vol_pct: int | None = None,
        bgm_vol_pct: int | None = None,
        orig_muted: bool | None = None,
        dub_muted: bool | None = None,
        bgm_muted: bool | None = None,
        solo_speaker: str | None = None,
        dub_track_muted: bool | None = None,
    ) -> None:
        if listen_mode is not None:
            self._listen_mode = listen_mode
        if orig_vol_pct is not None:
            self._orig_vol_pct = max(0, min(200, int(orig_vol_pct)))
        if dub_vol_pct is not None:
            self._dub_vol_pct = max(0, min(200, int(dub_vol_pct)))
        if bgm_vol_pct is not None:
            self._bgm_vol_pct = max(0, min(200, int(bgm_vol_pct)))
        if orig_muted is not None:
            self._orig_muted = bool(orig_muted)
        if dub_muted is not None:
            self._dub_muted = bool(dub_muted)
        if bgm_muted is not None:
            self._bgm_muted = bool(bgm_muted)
        if solo_speaker is not None:
            self._solo_speaker = solo_speaker
        if dub_track_muted is not None:
            self._dub_track_muted = bool(dub_track_muted)
        self._apply_volumes()

    def effective_orig_volume(self) -> float:
        if self._orig_muted or self._listen_mode == "dub_only":
            return 0.0
        return max(0.0, min(1.0, self._orig_vol_pct / 100.0))

    def effective_dub_volume(self, clip_vol: float = 1.0) -> float:
        if self._dub_muted or self._dub_track_muted or self._listen_mode == "orig_only":
            return 0.0
        return max(0.0, min(1.0, (self._dub_vol_pct / 100.0) * max(0.0, clip_vol)))

    def effective_bgm_volume(self) -> float:
        if self._bgm_muted or self._listen_mode == "orig_only":
            return 0.0
        return max(0.0, min(1.0, self._bgm_vol_pct / 100.0))

    def _apply_volumes(self) -> None:
        clip_v = 1.0
        for c in self._cues:
            if c.cue_id == self._active_cue_id:
                clip_v = c.volume
                break
        dv = self.effective_dub_volume(clip_v)
        self.dub_audio_out.setMuted(dv <= 0.0)
        self.dub_audio_out.setVolume(dv)
        bv = self.effective_bgm_volume()
        self.bgm_audio_out.setMuted(bv <= 0.0)
        self.bgm_audio_out.setVolume(bv)

    def stop_dub_audio(self) -> None:
        self._pending_seek_ms = None
        if self.dub_player.playbackState() != QMediaPlayer.PlaybackState.StoppedState:
            self.dub_player.stop()
        self._active_source = ""
        if self._active_cue_id:
            self._active_cue_id = ""
            self.active_cue_changed.emit("")

    def on_playback_state_changed(self, state: QMediaPlayer.PlaybackState) -> None:
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        self._is_playing = playing
        if not playing:
            self.stop_dub_audio()
            self.bgm_player.pause()
            self.vu_levels_updated.emit(0.0, 0.0, 0.0)
        else:
            if self._bgm_path and Path(self._bgm_path).is_file() and self.effective_bgm_volume() > 0.0:
                self.bgm_audio_out.setVolume(self.effective_bgm_volume())
                self.bgm_player.play()
            self.sync_to_position(self._last_pos_ms, force_seek=True)

    def find_active_cue(self, pos_ms: int) -> AutoTrackCue | None:
        for c in self._cues:
            if not c.has_valid_audio():
                continue
            if self._solo_speaker and c.speaker_id != self._solo_speaker:
                continue
            s = c.effective_audio_start_ms
            e = c.effective_audio_end_ms
            if s <= pos_ms < e:
                return c
        return None

    def _sample_peak(self, audio_path: str, rel_ms: int, dur_ms: int) -> float:
        if not audio_path or dur_ms <= 0:
            return 0.0
        peaks = self._peaks_cache.get(audio_path)
        if not peaks:
            # Không giải mã ổ đĩa đồng bộ trên UI Thread khi đang phát để tránh khựng hình/tiếng
            return 0.42
        frac = max(0.0, min(0.999, rel_ms / max(1.0, float(dur_ms))))
        return peaks[int(frac * len(peaks))]

    def _on_dub_status(self, status: QMediaPlayer.MediaStatus) -> None:
        if status in (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia):
            if self._pending_seek_ms is not None:
                target = max(0, int(self._pending_seek_ms))
                self._pending_seek_ms = None
                if target > 0:
                    self.dub_player.setPosition(target)
            if self._is_playing and self.dub_player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
                self.dub_player.play()

    def sync_to_position(self, pos_ms: int, orig_peak: float = 0.0, force_seek: bool = False) -> None:
        """Đồng bộ chính xác giọng lồng AI và VU Meter theo vị trí phát video hiện tại."""
        jumped = abs(pos_ms - self._last_pos_ms) > 380
        self._last_pos_ms = pos_ms

        cue = self.find_active_cue(pos_ms)
        if not self._is_playing:
            self.vu_levels_updated.emit(0.0, 0.0, 0.0)
            return

        # Nếu Video Player đang phát file thành phẩm đã trộn sẵn giọng lồng -> KHÔNG phát chồng thêm dub_player!
        if self._baked_video_mode:
            self.stop_dub_audio()
            dub_lv = 0.0
            if cue is not None:
                offset_ms = max(0, pos_ms - cue.effective_audio_start_ms)
                dur = max(100, cue.effective_audio_end_ms - cue.effective_audio_start_ms)
                dub_lv = min(1.0, self._sample_peak(cue.audio_path, offset_ms, dur) * 0.9)
            orig_lv = min(1.0, orig_peak * 0.85)
            self.vu_levels_updated.emit(orig_lv, dub_lv, 0.0)
            return

        dub_lv = 0.0
        # Chế độ phát liền mạch 1 file WAV đã ghép cả Timeline (không setSource lặp lại -> 0 khựng giữa các câu)
        if (
            self._merged_dub_path
            and not self._solo_speaker
            and self.effective_dub_volume(1.0) > 0.0
            and Path(self._merged_dub_path).is_file()
        ):
            vol = self.effective_dub_volume(1.0)
            self.dub_audio_out.setMuted(False)
            self.dub_audio_out.setVolume(vol)
            if self._active_source != self._merged_dub_path:
                self._active_source = self._merged_dub_path
                self._active_cue_id = cue.cue_id if cue is not None else "__merged__"
                self._pending_seek_ms = max(0, pos_ms)
                self.dub_player.setPlaybackRate(self._playback_rate)
                cur_src = self.dub_player.source().toLocalFile()
                if not cur_src or Path(cur_src).resolve() != Path(self._merged_dub_path).resolve():
                    self.dub_player.setSource(QUrl.fromLocalFile(self._merged_dub_path))
                self.dub_player.setPosition(max(0, pos_ms))
                self.dub_player.play()
            else:
                drift = abs(self.dub_player.position() - pos_ms)
                if force_seek or jumped or drift > 220:
                    self.dub_player.setPosition(max(0, pos_ms))
                if self.dub_player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
                    self.dub_player.play()
                new_cid = cue.cue_id if cue is not None else "__merged__"
                if new_cid != self._active_cue_id:
                    self._active_cue_id = new_cid
                    self.active_cue_changed.emit(cue.cue_id if cue is not None else "")
            if cue is not None:
                offset_ms = max(0, pos_ms - cue.effective_audio_start_ms)
                dur = max(100, cue.effective_audio_end_ms - cue.effective_audio_start_ms)
                dub_lv = min(1.0, self._sample_peak(cue.audio_path, offset_ms, dur) * max(0.4, vol * 1.4))
        elif cue is not None and self.effective_dub_volume(cue.volume) > 0.0:
            offset_ms = max(0, pos_ms - cue.effective_audio_start_ms)
            vol = self.effective_dub_volume(cue.volume)
            self.dub_audio_out.setVolume(vol)

            if cue.cue_id != self._active_cue_id or cue.audio_path != self._active_source:
                self._active_cue_id = cue.cue_id
                self._active_source = cue.audio_path
                self._pending_seek_ms = offset_ms if offset_ms > 40 else None
                self.dub_player.setSource(QUrl.fromLocalFile(str(Path(cue.audio_path).resolve())))
                self.dub_player.setPlaybackRate(max(0.5, min(2.0, cue.speed)))
                if offset_ms > 40:
                    self.dub_player.setPosition(offset_ms)
                self.dub_player.play()
                self.active_cue_changed.emit(cue.cue_id)
            elif force_seek or jumped:
                self.dub_player.setPosition(offset_ms)
                if self.dub_player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
                    self.dub_player.play()

            dur = max(100, cue.effective_audio_end_ms - cue.effective_audio_start_ms)
            dub_lv = min(1.0, self._sample_peak(cue.audio_path, offset_ms, dur) * max(0.4, vol * 1.4))
        else:
            # Không cắt đột ngột đuôi câu đang phát tự nhiên trong khoảng trống nhỏ
            if self._active_cue_id:
                self.stop_dub_audio()

        orig_lv = min(1.0, orig_peak * self.effective_orig_volume() * 1.5)
        bgm_lv = 0.0
        if self._bgm_path and self.effective_bgm_volume() > 0.0 and self.bgm_player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            bgm_dur = max(1000, self.bgm_player.duration())
            bgm_lv = min(1.0, self._sample_peak(self._bgm_path, self.bgm_player.position(), bgm_dur) * self.effective_bgm_volume() * 1.4)

        self.vu_levels_updated.emit(orig_lv, dub_lv, bgm_lv)

    def _on_bgm_status(self, status: QMediaPlayer.MediaStatus) -> None:
        if status == QMediaPlayer.MediaStatus.EndOfMedia and self._bgm_loop and self._is_playing:
            self.bgm_player.setPosition(0)
            self.bgm_player.play()
