from __future__ import annotations

import hashlib
import json
import re
import subprocess
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.audio_engine import AudioEngine
from core.models import Segment
from core.review_studio.models import ReviewProConfig
from core.subprocess_utils import no_window_kwargs
from core.task_queue import TaskControl


@dataclass
class DetectedScene:
    index: int
    start_ms: int
    end_ms: int
    score: float = 0.0
    keyframe_path: str = ""

    @property
    def duration_ms(self) -> int:
        return max(0, self.end_ms - self.start_ms)


def estimate_tokens(text: str) -> int:
    """Ước tính nhanh số token đầu vào (xấp xỉ ~3.2 ký tự/token cho tiếng Việt/Trung)."""
    cleaned = (text or "").strip()
    if not cleaned:
        return 0
    return max(1, int(round(len(cleaned) / 3.2)))


def detect_video_scenes(
    video_path: Path,
    audio_engine: AudioEngine,
    *,
    sensitivity: int = 35,
    min_scene_sec: float = 2.0,
    max_scene_sec: float = 8.0,
) -> list[DetectedScene]:
    """Phát hiện chuyển cảnh thực tế bằng FFmpeg (select='gt(scene,thr)') theo đúng trình tự thời gian."""
    vp = Path(video_path)
    if not vp.is_file():
        return []
    ff = audio_engine._resolve_ffmpeg()
    dur_ms = audio_engine.get_duration_ms(vp)
    if dur_ms <= 0:
        dur_ms = 60_000
    if not ff:
        return _fallback_uniform_scenes(dur_ms, min_scene_sec, max_scene_sec)

    thr = max(0.10, min(0.80, (100 - max(10, min(90, sensitivity))) / 100.0))
    cmd = [
        ff, "-hide_banner", "-i", str(vp),
        "-vf", f"select='gt(scene,{thr:.2f})',showinfo",
        "-an", "-f", "null", "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, **no_window_kwargs())
    cuts_ms: list[int] = [0]
    for m in re.finditer(r"pts_time:(\d+(?:\.\d+)?)", proc.stderr or ""):
        t_ms = int(round(float(m.group(1)) * 1000))
        if t_ms - cuts_ms[-1] >= int(min_scene_sec * 1000):
            cuts_ms.append(t_ms)
    if dur_ms - cuts_ms[-1] >= int(min_scene_sec * 1000 * 0.5):
        cuts_ms.append(dur_ms)
    elif len(cuts_ms) == 1:
        cuts_ms.append(dur_ms)

    # Tách thêm các đoạn dài hơn max_scene_sec để tránh cảnh bị kéo lê quá dài
    max_ms = max(2000, int(max_scene_sec * 1000))
    scenes: list[DetectedScene] = []
    idx = 1
    for i in range(len(cuts_ms) - 1):
        s_ms, e_ms = cuts_ms[i], cuts_ms[i + 1]
        cur = s_ms
        while cur < e_ms:
            nxt = min(e_ms, cur + max_ms)
            if nxt - cur >= 400:
                scenes.append(DetectedScene(index=idx, start_ms=cur, end_ms=nxt, score=1.0))
                idx += 1
            cur = nxt
    return scenes or _fallback_uniform_scenes(dur_ms, min_scene_sec, max_scene_sec)


def _fallback_uniform_scenes(dur_ms: int, min_sec: float, max_sec: float) -> list[DetectedScene]:
    step_ms = max(2000, int(((min_sec + max_sec) / 2.0) * 1000))
    out: list[DetectedScene] = []
    cur = 0
    idx = 1
    while cur < dur_ms:
        nxt = min(dur_ms, cur + step_ms)
        out.append(DetectedScene(index=idx, start_ms=cur, end_ms=nxt))
        cur = nxt
        idx += 1
    return out


class ReviewAnalysisCache:
    """Cache kết quả phân tích theo hash(nội dung + cấu hình) để tối ưu token & không gọi lại AI thừa."""

    def __init__(self, cache_dir: Path | None = None) -> None:
        self.cache_dir = Path(cache_dir) if cache_dir else (Path(__file__).resolve().parent.parent.parent / "data" / "review_cache")

    @staticmethod
    def compute_hash(text: str, config_sig: dict[str, Any]) -> str:
        payload = json.dumps({"text": text, "cfg": config_sig}, ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]

    def get(self, key: str) -> dict[str, Any] | None:
        p = self.cache_dir / f"{key}.json"
        if p.is_file():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                return None
        return None

    def put(self, key: str, data: dict[str, Any]) -> Path:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        p = self.cache_dir / f"{key}.json"
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return p


class ReviewProCoordinator:
    """Điều phối phân tích phân đoạn tích lũy / song song có checkpoint khôi phục & ghép theo đúng trình tự thời gian."""

    def __init__(self, data_dir: Path | None = None) -> None:
        base = Path(data_dir) if data_dir else (Path(__file__).resolve().parent.parent.parent / "data")
        self.progress_dir = base / "review_progress"
        self.cache = ReviewAnalysisCache(base / "review_cache")

    @staticmethod
    def split_segments_by_minutes(segments: list[Segment], chunk_minutes: int) -> list[list[Segment]]:
        if not segments:
            return []
        chunk_ms = max(60_000, int(chunk_minutes) * 60_000)
        chunks: list[list[Segment]] = []
        current: list[Segment] = []
        bucket_end = (segments[0].start_ms // chunk_ms + 1) * chunk_ms
        for seg in segments:
            if current and seg.start_ms >= bucket_end:
                chunks.append(current)
                current = []
                bucket_end = (seg.start_ms // chunk_ms + 1) * chunk_ms
            current.append(seg)
        if current:
            chunks.append(current)
        return chunks

    def run_chunked_analysis(
        self,
        project_key: str,
        segments: list[Segment],
        cfg: ReviewProConfig,
        analyze_chunk_fn: Callable[[int, list[Segment], str], dict[str, Any]],
        *,
        control: TaskControl | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
    ) -> list[dict[str, Any]]:
        """Chạy phân tích theo phân đoạn (tuần tự hoặc song song có kiểm soát), lưu tiến trình từng phần & dùng cache."""
        chunks = self.split_segments_by_minutes(segments, cfg.chunk_minutes)
        total = len(chunks)
        if total == 0:
            return []

        self.progress_dir.mkdir(parents=True, exist_ok=True)
        ckpt_file = self.progress_dir / f"{re.sub(r'[^a-zA-Z0-9_-]', '_', project_key)}.json"
        saved_results: dict[str, dict[str, Any]] = {}
        if ckpt_file.is_file():
            try:
                saved_results = json.loads(ckpt_file.read_text(encoding="utf-8"))
            except Exception:
                saved_results = {}

        cfg_sig = {
            "style": cfg.style_id,
            "genre": cfg.content_genre,
            "lang": cfg.voice.language,
            "provider": cfg.provider_id,
            "model": cfg.model_id,
            "dur": cfg.target_duration,
        }

        def _exec_one(idx: int, segs: list[Segment], prev_summary: str) -> tuple[int, dict[str, Any]]:
            if control is not None:
                control.check_point()
            raw_txt = "\n".join(s.translated_text or s.source_text for s in segs)
            ckey = self.cache.compute_hash(raw_txt, {**cfg_sig, "idx": idx})
            cached = self.cache.get(ckey)
            if cached is not None:
                return (idx, cached)
            if str(idx) in saved_results:
                return (idx, saved_results[str(idx)])
            res = analyze_chunk_fn(idx, segs, prev_summary)
            self.cache.put(ckey, res)
            return (idx, res)

        results: dict[int, dict[str, Any]] = {}
        use_parallel = cfg.parallel_enabled and cfg.execution_mode in ("parallel", "auto") and total > 1
        workers = max(1, min(8, int(cfg.max_concurrent_tasks))) if use_parallel else 1

        if workers == 1:
            prev_ctx = ""
            for i, ch in enumerate(chunks):
                if on_progress:
                    on_progress(i, total, f"Đang phân tích phân đoạn {i + 1}/{total}...")
                _, res = _exec_one(i, ch, prev_ctx)
                results[i] = res
                prev_ctx = str(res.get("summary", ""))[:300]
                saved_results[str(i)] = res
                ckpt_file.write_text(json.dumps(saved_results, ensure_ascii=False, indent=2), encoding="utf-8")
        else:
            done_cnt = 0
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futs = {pool.submit(_exec_one, i, ch, ""): i for i, ch in enumerate(chunks)}
                for fut in as_completed(futs):
                    i, res = fut.result()
                    results[i] = res
                    saved_results[str(i)] = res
                    ckpt_file.write_text(json.dumps(saved_results, ensure_ascii=False, indent=2), encoding="utf-8")
                    done_cnt += 1
                    if on_progress:
                        on_progress(done_cnt, total, f"Đã phân tích song song {done_cnt}/{total} phân đoạn...")

        if on_progress:
            on_progress(total, total, f"Hoàn tất phân tích {total}/{total} phân đoạn.")
        return [results[i] for i in range(total)]


def build_pro_export_filters(cfg: ReviewProConfig, resolution_h: int = 1080) -> tuple[list[str], list[str]]:
    """Tạo danh sách filter (-vf) và cờ FPS (-r / -vsync) từ ReviewProConfig (FPS, Làm mượt, Tỷ lệ khung hình)."""
    vf: list[str] = []
    extra_args: list[str] = []

    # 1. Tỷ lệ khung hình (7 chế độ)
    ar = cfg.aspect_ratio
    ratio_dims = {
        "16:9": (int(round(resolution_h * 16 / 9)), resolution_h),
        "9:16": (resolution_h, int(round(resolution_h * 16 / 9))),
        "1:1": (resolution_h, resolution_h),
        "4:5": (int(round(resolution_h * 4 / 5)), resolution_h),
        "21:9": (int(round(resolution_h * 21 / 9)), resolution_h),
        "custom": (max(128, int(cfg.custom_aspect_w)), max(128, int(cfg.custom_aspect_h))),
    }
    if ar in ratio_dims:
        w, h = ratio_dims[ar]
        w = w - (w % 2)
        h = h - (h % 2)
        vf.append(f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2")

    # 2. FPS & Làm mượt chuyển động
    fps = int(cfg.export_fps or 0)
    smooth = cfg.motion_smooth
    if fps > 0:
        if smooth == "frame_blend":
            vf.append(f"minterpolate=fps={fps}:mi_mode=blend")
        elif smooth == "optical_flow":
            vf.append(f"minterpolate=fps={fps}:mi_mode=mci:mc_mode=aobmc:vsbmc=1")
        else:
            # cfr_standard / original / ai_rife fallback
            vf.append(f"fps={fps}")
            extra_args.extend(["-vsync", "cfr"])

    return vf, extra_args
