from __future__ import annotations

import array
import hashlib
import json
import math
import os
import subprocess
import threading
import wave
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from core.models import Segment
from core.subprocess_utils import no_window_kwargs

# Bảng màu phân biệt nhân vật NV1, NV2, NV3... rõ ràng trên nền Dark Mode
SPEAKER_COLORS: list[str] = [
    "#06B6D4",  # NV1 - Cyan
    "#F59E0B",  # NV2 - Amber
    "#10B981",  # NV3 - Emerald
    "#EC4899",  # NV4 - Pink
    "#8B5CF6",  # NV5 - Violet
    "#3B82F6",  # NV6 - Blue
    "#F97316",  # NV7 - Orange
    "#84CC16",  # NV8 - Lime
]


def speaker_color_hex(speaker_id: str) -> str:
    """Trả về mã màu ổn định theo mã nhân vật NV1, NV2, NV3..."""
    sid = (speaker_id or "NV1").strip().upper()
    digits = "".join(ch for ch in sid if ch.isdigit())
    if digits:
        idx = max(0, int(digits) - 1) % len(SPEAKER_COLORS)
        return SPEAKER_COLORS[idx]
    h = int(hashlib.md5(sid.encode("utf-8")).hexdigest()[:6], 16)
    return SPEAKER_COLORS[h % len(SPEAKER_COLORS)]


def make_video_id(video_path: str | Path | None, fallback: str = "default_project") -> str:
    """Tạo video_id ổn định gắn với Source Fingerprint nội dung (chống trùng tên file khác nội dung)."""
    if not video_path:
        return fallback
    p = Path(str(video_path).strip())
    if p.exists() and p.is_file():
        from core.project_isolation import make_fingerprinted_video_id

        return make_fingerprinted_video_id(p, fallback=fallback)
    raw = str(video_path).strip().lower().replace("\\", "/")
    if not raw:
        return fallback
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]
    stem = Path(raw).stem[:24]
    safe = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in stem) or "vid"
    return f"{safe}_{digest}"


def make_cue_id(index: int, seg_id: int | None = None) -> str:
    """Tạo cue_id ổn định liên kết chặt chẽ Subtitle Clip và Audio Clip."""
    if seg_id is not None and seg_id > 0:
        return f"cue_{seg_id:05d}"
    return f"cue_idx_{int(index):05d}"


@dataclass
class SyncIssue:
    """Cảnh báo đồng bộ phát hiện tự động trên Timeline (không tự ý cắt lời thoại)."""

    cue_id: str
    index: int
    code: str  # tts_longer_than_sub | overlap | untranslated | missing_tts | missing_audio_file | exceeds_video
    severity: str  # "warning" | "error"
    message: str


@dataclass
class AutoTrackCue:
    """Đơn vị liên kết 1-1 giữa Subtitle Clip (phụ đề) và Audio Clip (giọng lồng) trên Timeline."""

    cue_id: str
    video_id: str
    index: int
    speaker_id: str = "NV1"

    orig_start_ms: int = 0
    orig_end_ms: int = 1000

    sub_start_ms: int = 0
    sub_end_ms: int = 1000

    audio_start_ms: int = 0
    audio_end_ms: int = 1000

    source_text: str = ""
    translated_text: str = ""
    dubbing_text: str = ""
    listener_id: str = ""
    translate_status: str = "pending"
    review_status: str = "pending"
    tts_status: str = "pending"
    quality_flags: list[str] = field(default_factory=list)

    audio_path: str = ""
    audio_duration_ms: int = 0
    voice_id: str = ""
    provider_id: str = ""

    speed: float = 1.0
    volume: float = 1.0
    delay_ms: int = 0
    linked: bool = False  # Mặc định cho phép chỉnh sửa độc lập (§08); bật Link (Ctrl+L) để kéo đồng bộ
    dirty_tts: bool = False
    manual_audio_pos: bool = False
    manual_text_edited: bool = False
    content_locked: bool = False
    style_locked: bool = False
    timing_locked: bool = False
    style_overridden: bool = False
    s2_visible: bool = True
    s1_visible: bool = True
    s2_style: dict[str, Any] = field(default_factory=dict)
    s1_style: dict[str, Any] = field(default_factory=dict)
    revision: int = 1
    # Bảo vệ chỉnh sửa thủ công theo từng trường & lưu đề xuất AI không ghi đè (§11)
    manual_fields: list[str] = field(default_factory=list)
    user_confirmed_fields: list[str] = field(default_factory=list)
    ai_suggestions: dict[str, str] = field(default_factory=dict)

    warnings: list[str] = field(default_factory=list)

    def mark_field_manual(self, field_name: str) -> None:
        fn = (field_name or "").strip()
        if fn and fn not in self.manual_fields:
            self.manual_fields.append(fn)

    def is_field_protected(self, field_name: str) -> bool:
        fn = (field_name or "").strip()
        if fn in self.manual_fields or fn in self.user_confirmed_fields:
            return True
        if fn == "translated_text" and (self.manual_text_edited or self.content_locked):
            return True
        if fn in ("s2_style", "s1_style") and (self.style_locked or self.style_overridden):
            return True
        if fn in ("audio_timing", "sub_timing") and (self.manual_audio_pos or self.timing_locked):
            return True
        return False

    def store_ai_suggestion(self, field_name: str, value: str) -> None:
        """Lưu kết quả AI đến sau khi người dùng đã chỉnh sửa thủ công dưới dạng đề xuất (không ghi đè)."""
        fn = (field_name or "").strip()
        if fn and (value or "").strip():
            self.ai_suggestions[fn] = str(value).strip()

    def accept_ai_suggestion(self, field_name: str) -> bool:
        fn = (field_name or "").strip()
        val = self.ai_suggestions.pop(fn, None)
        if val is None:
            return False
        if fn == "translated_text":
            self.translated_text = val
        elif fn == "dubbing_text":
            self.dubbing_text = val
        elif fn == "source_text":
            self.source_text = val
        self.revision += 1
        return True

    @property
    def effective_audio_start_ms(self) -> int:
        return max(0, int(self.audio_start_ms) + int(self.delay_ms))

    @property
    def effective_audio_end_ms(self) -> int:
        dur = self.audio_duration_ms if self.audio_duration_ms > 0 else max(100, self.audio_end_ms - self.audio_start_ms)
        return self.effective_audio_start_ms + max(100, int(round(dur / max(0.25, self.speed))))

    def align_subtitle_to_audio_tail(self, tail_pad_ms: int = 180, min_excess_ms: int = 350, *, ignore_link: bool = False) -> bool:
        """Cắt bớt đuôi im lặng/vỗ tay thừa trên khung phụ đề S1/S2 để khớp gọn với clip giọng lồng A1.
        Giữ nguyên orig_start_ms / orig_end_ms để có thể khôi phục mốc gốc bất cứ lúc nào."""
        if (not ignore_link and not self.linked) or self.manual_audio_pos or self.timing_locked or self.audio_duration_ms <= 0:
            return False
        audio_end = self.effective_audio_end_ms
        if self.sub_end_ms > audio_end + min_excess_ms:
            cap = self.orig_end_ms if self.orig_end_ms > self.sub_start_ms else self.sub_end_ms
            new_end = max(self.sub_start_ms + 250, min(cap, audio_end + tail_pad_ms))
            if new_end < self.sub_end_ms:
                self.sub_end_ms = new_end
                return True
        return False

    @property
    def sub_duration_ms(self) -> int:
        return max(100, int(self.sub_end_ms) - int(self.sub_start_ms))

    @property
    def color_hex(self) -> str:
        return speaker_color_hex(self.speaker_id)

    def has_valid_audio(self) -> bool:
        return bool(self.audio_path and Path(self.audio_path).is_file() and Path(self.audio_path).stat().st_size > 44)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AutoTrackCue":
        valid = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**valid)

    @classmethod
    def from_segment(cls, video_id: str, seg: Segment, voice_id: str = "", provider_id: str = "") -> "AutoTrackCue":
        cue_id = make_cue_id(seg.index, seg.id)
        dur = seg.tts_duration_ms if seg.tts_duration_ms > 0 else max(100, seg.end_ms - seg.start_ms)
        cue = cls(
            cue_id=cue_id,
            video_id=video_id,
            index=seg.index,
            speaker_id=seg.speaker_id or "NV1",
            orig_start_ms=seg.start_ms,
            orig_end_ms=seg.end_ms,
            sub_start_ms=seg.start_ms,
            sub_end_ms=seg.end_ms,
            audio_start_ms=seg.start_ms,
            audio_end_ms=seg.start_ms + dur,
            source_text=seg.source_text or "",
            translated_text=seg.translated_text or "",
            dubbing_text=getattr(seg, "dubbing_text", "") or "",
            listener_id=getattr(seg, "listener_id", "") or "",
            translate_status=getattr(seg, "translate_status", "pending") or "pending",
            review_status=getattr(seg, "review_status", "pending") or "pending",
            tts_status=getattr(seg, "tts_status", "pending") or "pending",
            manual_text_edited=bool(getattr(seg, "manual_edited", False)),
            quality_flags=list(getattr(seg, "quality_flags", []) or []),
            audio_path=seg.tts_audio_path or "",
            audio_duration_ms=seg.tts_duration_ms or 0,
            voice_id=voice_id,
            provider_id=provider_id,
            speed=seg.tts_speed_applied if seg.tts_speed_applied > 0 else 1.0,
        )
        cue.align_subtitle_to_audio_tail(ignore_link=True)
        return cue


def detect_sync_issues(cues: list[AutoTrackCue], video_duration_ms: int = 0) -> list[SyncIssue]:
    """Phát hiện lỗi đồng bộ thực tế vs trạng thái chờ xử lý trên toàn Timeline (§11).

    Phân biệt rõ:
    - Trạng thái chờ: 'waiting_translation' (chưa dịch), 'waiting_api' (đang chờ API), 'waiting_tts' (chưa tạo giọng)
      -> severity='info', KHÔNG bị tính là 'cảnh báo lệch khẩu hình/đồng bộ'!
    - Lỗi đồng bộ thực tế (CHỈ tính khi đã có file âm thanh hợp lệ):
      'missing_audio_file', 'tts_longer_than_sub', 'exceeds_video', 'overlap'.
    """
    issues: list[SyncIssue] = []
    for c in cues:
        c.warnings = []

    ordered = sorted(cues, key=lambda x: (x.effective_audio_start_ms, x.index))

    for i, c in enumerate(ordered):
        # 1. Câu chưa được dịch / đang chờ API (trạng thái chờ severity='info', KHÔNG phải lỗi lệch đồng bộ)
        if (c.source_text or "").strip() and not (c.translated_text or "").strip():
            st_tr = str(getattr(c, "translate_status", "pending") or "pending")
            if st_tr == "waiting_api":
                issues.append(SyncIssue(c.cue_id, c.index, "waiting_api", "info", f"Câu #{c.index} đang chờ API dịch"))
            else:
                issues.append(SyncIssue(c.cue_id, c.index, "untranslated", "info", f"Câu #{c.index} chưa dịch"))
            continue

        # 2. File âm thanh bị hỏng/mất vs Chưa tạo giọng
        if c.audio_path:
            if not c.has_valid_audio():
                msg = f"Câu #{c.index}: File âm thanh bị thiếu hoặc hỏng"
                c.warnings.append(msg)
                issues.append(SyncIssue(c.cue_id, c.index, "missing_audio_file", "error", msg))
        elif (c.translated_text or "").strip():
            issues.append(SyncIssue(c.cue_id, c.index, "missing_tts", "info", f"Câu #{c.index} đang chờ tạo giọng"))

        # 3. CHỈ đo lệch thời gian & chồng tiếng sau khi đã có file âm thanh hợp lệ (§11)
        if c.has_valid_audio() and c.audio_duration_ms > 0:
            nxt_cue = ordered[i + 1] if (i + 1 < len(ordered)) else None
            allowed_end_ms = c.sub_end_ms
            if nxt_cue is not None and nxt_cue.effective_audio_start_ms > c.sub_end_ms:
                allowed_end_ms = max(c.sub_end_ms, nxt_cue.effective_audio_start_ms - 20)
            elif nxt_cue is None and video_duration_ms > c.sub_end_ms:
                allowed_end_ms = min(video_duration_ms, c.sub_end_ms + 800)

            if c.effective_audio_end_ms > allowed_end_ms + 80:
                over_ms = c.effective_audio_end_ms - allowed_end_ms
                msg = f"Câu #{c.index}: Giọng đọc vượt khung khả dụng +{over_ms}ms"
                c.warnings.append(msg)
                issues.append(SyncIssue(c.cue_id, c.index, "tts_longer_than_sub", "warning", msg))

            # 4. Giọng đọc vượt quá thời lượng video
            if video_duration_ms > 0 and c.effective_audio_end_ms > video_duration_ms + 50:
                msg = f"Câu #{c.index}: Giọng đọc vượt quá thời lượng video"
                c.warnings.append(msg)
                issues.append(SyncIssue(c.cue_id, c.index, "exceeds_video", "error", msg))

            # 5. Hai câu thoại bị chồng lấn thực sự (> 35ms)
            if nxt_cue is not None:
                if nxt_cue.has_valid_audio() and c.effective_audio_end_ms > nxt_cue.effective_audio_start_ms + 35:
                    ov = c.effective_audio_end_ms - nxt_cue.effective_audio_start_ms
                    msg = f"Câu #{c.index} chồng lấn với câu #{nxt_cue.index} ({ov}ms)"
                    c.warnings.append(msg)
                    issues.append(SyncIssue(c.cue_id, c.index, "overlap", "error", msg))

    return issues


def extract_audio_waveform_peaks(audio_path: str | Path, num_bars: int = 80, ffmpeg_bin: str | None = None) -> list[float]:
    """Trích xuất sóng âm thực tế (0.0..1.0) cho từng Audio Clip trên Timeline.
    Đọc trực tiếp PCM WAV siêu nhanh bằng Python stdlib (không spawn tiến trình), fallback FFmpeg nếu là MP3."""
    p = Path(audio_path)
    if not p.is_file() or p.stat().st_size <= 44:
        return []
    bars = max(8, min(240, int(num_bars)))

    # Đường nhanh cho file WAV chuẩn (16-bit PCM)
    if p.suffix.lower() == ".wav":
        try:
            with wave.open(str(p), "rb") as wf:
                sampwidth = wf.getsampwidth()
                n_frames = wf.getnframes()
                n_ch = wf.getnchannels()
                if sampwidth == 2 and n_frames > 0:
                    raw = wf.readframes(n_frames)
                    samples = array.array("h")
                    samples.frombytes(raw)
                    total = len(samples)
                    step = max(1, total // bars)
                    peaks: list[float] = []
                    for b in range(bars):
                        s0 = b * step
                        s1 = min(total, s0 + step)
                        if s0 >= total:
                            peaks.append(0.05)
                            continue
                        # Lấy mẫu thưa để siêu nhanh kể cả câu dài 20 giây
                        stride = max(1, (s1 - s0) // 64)
                        mx = 0
                        for k in range(s0, s1, stride):
                            v = abs(samples[k])
                            if v > mx:
                                mx = v
                        peaks.append(round(min(1.0, mx / 32768.0), 3))
                    return peaks
        except Exception:
            pass

    # Fallback FFmpeg (MP3 / OGG / WAV nén)
    if ffmpeg_bin:
        try:
            cmd = [
                str(ffmpeg_bin),
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(p),
                "-ac",
                "1",
                "-ar",
                "4000",
                "-f",
                "s16le",
                "-",
            ]
            res = subprocess.run(cmd, capture_output=True, check=False, timeout=8, **no_window_kwargs())
            if res.returncode == 0 and res.stdout:
                samples = array.array("h")
                samples.frombytes(res.stdout[: len(res.stdout) - (len(res.stdout) % 2)])
                total = len(samples)
                if total > 0:
                    step = max(1, total // bars)
                    peaks = []
                    for b in range(bars):
                        s0 = b * step
                        s1 = min(total, s0 + step)
                        mx = max((abs(samples[k]) for k in range(s0, s1, max(1, (s1 - s0) // 32))), default=0)
                        peaks.append(round(min(1.0, mx / 32768.0), 3))
                    return peaks
        except Exception:
            pass
    return []


class AutoTrackProjectStore:
    """Kho lưu trữ & khôi phục Timeline độc lập cho từng video trong hàng đợi.
    Tự động lưu sau mỗi câu dịch / TTS, bảo toàn vị trí đã chỉnh thủ công và dùng chung cho Preview & Export."""

    def __init__(self, storage_dir: Path | None = None) -> None:
        self.storage_dir = Path(storage_dir) if storage_dir else (Path(__file__).resolve().parent.parent / "data" / "auto_tracks")
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self._mem: dict[str, dict[str, AutoTrackCue]] = {}
        self._deleted: dict[str, set[str]] = {}
        self._video_durations: dict[str, int] = {}
        self._s2_default_styles: dict[str, dict[str, Any]] = {}
        self._s1_default_styles: dict[str, dict[str, Any]] = {}
        self._text_layers_by_video: dict[str, list[dict[str, Any]]] = {}
        self._lock = threading.RLock()

    def get_default_sub_style(self, video_id: str, track_kind: str = "S2") -> dict[str, Any]:
        with self._lock:
            store = self._s1_default_styles if str(track_kind).upper() in ("S1", "SUB_ORIG") else self._s2_default_styles
            return dict(store.get(video_id) or {})

    def set_default_sub_style(self, video_id: str, style: dict[str, Any], track_kind: str = "S2", auto_save: bool = True) -> None:
        with self._lock:
            store = self._s1_default_styles if str(track_kind).upper() in ("S1", "SUB_ORIG") else self._s2_default_styles
            store[video_id] = dict(style or {})
            if auto_save:
                self.save_video_state(video_id)

    def get_text_layers(self, video_id: str) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._text_layers_by_video.get(video_id) or [])

    def set_text_layers(self, video_id: str, layers: list[dict[str, Any]], auto_save: bool = True) -> None:
        with self._lock:
            self._text_layers_by_video[video_id] = list(layers or [])
            if auto_save:
                self.save_video_state(video_id)

    def _file_for(self, video_id: str) -> Path:
        safe = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in video_id) or "default"
        return self.storage_dir / f"{safe}.json"

    def set_video_duration(self, video_id: str, duration_ms: int) -> None:
        self._video_durations[video_id] = max(0, int(duration_ms))

    def get_video_duration(self, video_id: str) -> int:
        return self._video_durations.get(video_id, 0)

    def get_cues(self, video_id: str) -> list[AutoTrackCue]:
        with self._lock:
            bucket = self._mem.get(video_id)
            if bucket is None:
                self.load_video_state(video_id)
                bucket = self._mem.get(video_id, {})
            return sorted(list(bucket.values()), key=lambda c: (c.index, c.sub_start_ms))

    def get_cue(self, video_id: str, cue_id: str) -> AutoTrackCue | None:
        with self._lock:
            bucket = self._mem.get(video_id)
            if bucket is None:
                self.load_video_state(video_id)
                bucket = self._mem.get(video_id, {})
            return bucket.get(cue_id)

    def upsert_cue(self, cue: AutoTrackCue, auto_save: bool = True) -> AutoTrackCue:
        with self._lock:
            bucket = self._mem.setdefault(cue.video_id, {})
            bucket[cue.cue_id] = cue
            if auto_save:
                self.save_video_state(cue.video_id)
            return cue

    def is_deleted(self, video_id: str, cue_id: str) -> bool:
        with self._lock:
            return cue_id in self._deleted.get(video_id, set())

    def restore_deleted(self, video_id: str, cue_id: str) -> None:
        with self._lock:
            self._deleted.get(video_id, set()).discard(cue_id)

    def remove_cue(self, video_id: str, cue_id: str, auto_save: bool = True, mark_deleted: bool = True) -> bool:
        with self._lock:
            bucket = self._mem.get(video_id, {})
            removed = False
            if cue_id in bucket:
                del bucket[cue_id]
                removed = True
            if mark_deleted:
                self._deleted.setdefault(video_id, set()).add(cue_id)
            if auto_save and (removed or mark_deleted):
                self.save_video_state(video_id)
            return removed

    def save_video_state(self, video_id: str) -> Path:
        with self._lock:
            path = self._file_for(video_id)
            cues = self.get_cues(video_id)
            payload = {
                "schema_version": 3,
                "video_id": video_id,
                "video_duration_ms": self._video_durations.get(video_id, 0),
                "deleted_cue_ids": sorted(self._deleted.get(video_id, set())),
                "s2_default_style": dict(self._s2_default_styles.get(video_id) or {}),
                "s1_default_style": dict(self._s1_default_styles.get(video_id) or {}),
                "text_layers": list(self._text_layers_by_video.get(video_id) or []),
                "cues": [c.to_dict() for c in cues],
            }
            tmp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
            try:
                tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
                tmp.replace(path)
            except OSError:
                try:
                    tmp.unlink(missing_ok=True)
                except Exception:
                    pass
            return path

    def load_video_state(self, video_id: str) -> list[AutoTrackCue]:
        with self._lock:
            path = self._file_for(video_id)
            bucket: dict[str, AutoTrackCue] = {}
            deleted: set[str] = set()
            if path.is_file():
                try:
                    raw = json.loads(path.read_text(encoding="utf-8"))
                    self._video_durations[video_id] = int(raw.get("video_duration_ms", 0) or 0)
                    deleted = {str(x) for x in raw.get("deleted_cue_ids", [])}
                    if isinstance(raw.get("s2_default_style"), dict):
                        self._s2_default_styles[video_id] = dict(raw["s2_default_style"])
                    if isinstance(raw.get("s1_default_style"), dict):
                        self._s1_default_styles[video_id] = dict(raw["s1_default_style"])
                    if isinstance(raw.get("text_layers"), list):
                        self._text_layers_by_video[video_id] = list(raw["text_layers"])
                    for item in raw.get("cues", []):
                        cue = AutoTrackCue.from_dict(item)
                        cue.video_id = video_id
                        cue.align_subtitle_to_audio_tail()
                        if cue.cue_id not in deleted:
                            bucket[cue.cue_id] = cue
                except Exception:
                    pass
            self._mem[video_id] = bucket
            self._deleted[video_id] = deleted
            return self.get_cues(video_id)

    def sync_with_segments(
        self,
        video_id: str,
        segments: list[Segment],
        voice_map: dict[str, Any] | None = None,
        video_duration_ms: int = 0,
    ) -> list[AutoTrackCue]:
        """Khôi phục trạng thái đã lưu của video, gộp với danh sách Segment mới mà KHÔNG làm mất vị trí đã chỉnh thủ công."""
        with self._lock:
            self.load_video_state(video_id)
            if video_duration_ms > 0:
                self._video_durations[video_id] = video_duration_ms
            bucket = self._mem.setdefault(video_id, {})
            vmap = voice_map or {}

            for seg in segments:
                cid = make_cue_id(seg.index, seg.id)
                if self.is_deleted(video_id, cid):
                    continue  # KHÔNG tự khôi phục Clip người dùng đã chủ động xóa!
                vcfg = vmap.get(seg.speaker_id)
                vid = getattr(vcfg, "voice_id", "") if vcfg else ""
                pid = getattr(vcfg, "provider_id", "") if vcfg else ""
                existing = bucket.get(cid)
                if existing is None:
                    bucket[cid] = AutoTrackCue.from_segment(video_id, seg, voice_id=vid, provider_id=pid)
                else:
                    existing.index = seg.index
                    existing.speaker_id = seg.speaker_id or existing.speaker_id
                    existing.orig_start_ms = seg.start_ms
                    existing.orig_end_ms = seg.end_ms
                    existing.source_text = seg.source_text or existing.source_text
                    if (seg.translated_text or "").strip() and not existing.manual_text_edited and not existing.content_locked:
                        existing.translated_text = seg.translated_text
                    if seg.tts_audio_path and Path(seg.tts_audio_path).is_file():
                        existing.audio_path = seg.tts_audio_path
                        if seg.tts_duration_ms > 0:
                            existing.audio_duration_ms = seg.tts_duration_ms
                            existing.audio_end_ms = existing.audio_start_ms + seg.tts_duration_ms
                            existing.align_subtitle_to_audio_tail()
                    if vid:
                        existing.voice_id = vid
                    if pid:
                        existing.provider_id = pid

            cues = self.get_cues(video_id)
            detect_sync_issues(cues, self._video_durations.get(video_id, 0))
            self.save_video_state(video_id)
            return cues

    def build_export_audio_clips(self, video_id: str) -> list[tuple[int, Path, int]]:
        """Trả về danh sách (start_ms, audio_path, index) đúng theo vị trí Timeline để Preview & Export dùng chung 1 nguồn dữ liệu."""
        out: list[tuple[int, Path, int]] = []
        for c in self.get_cues(video_id):
            if c.has_valid_audio():
                out.append((c.effective_audio_start_ms, Path(c.audio_path), c.index))
        return out
