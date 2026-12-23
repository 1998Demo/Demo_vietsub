from __future__ import annotations

import json
import shutil
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from core.project_isolation import compute_source_fingerprint
from core.video_merger import probe_video_clip


JOB_SUBDIRS: tuple[str, ...] = (
    "input",
    "audio",
    "separated",
    "transcription",
    "translation",
    "speakers",
    "tts",
    "subtitles",
    "render",
    "output",
    "logs",
)


@dataclass
class JobManifest:
    """Thông tin định danh & theo dõi từng công đoạn của một Job độc lập (UUID)."""

    job_id: str
    source_video_path: str
    video_name: str
    fingerprint: str
    size_bytes: int = 0
    duration_sec: float = 0.0
    fps: float = 0.0
    resolution: str = ""
    has_audio: bool = False
    source_lang: str = "auto"
    target_lang: str = "vi"
    models_used: dict[str, str] = field(default_factory=dict)
    config_snapshot: dict[str, Any] = field(default_factory=dict)
    created_at: str = ""
    stages: dict[str, str] = field(default_factory=dict)  # stage_name -> pending|running|done|failed


class DubJobContext:
    """Không gian làm việc độc lập theo từng JOB_ID tại `workspace/jobs/{job_id}/`."""

    def __init__(self, root_dir: Path, manifest: JobManifest) -> None:
        self.root_dir = root_dir
        self.manifest = manifest

    @property
    def job_id(self) -> str:
        return self.manifest.job_id

    @property
    def input_dir(self) -> Path:
        return self.root_dir / "input"

    @property
    def audio_dir(self) -> Path:
        return self.root_dir / "audio"

    @property
    def separated_dir(self) -> Path:
        return self.root_dir / "separated"

    @property
    def transcription_dir(self) -> Path:
        return self.root_dir / "transcription"

    @property
    def translation_dir(self) -> Path:
        return self.root_dir / "translation"

    @property
    def speakers_dir(self) -> Path:
        return self.root_dir / "speakers"

    @property
    def tts_dir(self) -> Path:
        return self.root_dir / "tts"

    @property
    def subtitles_dir(self) -> Path:
        return self.root_dir / "subtitles"

    @property
    def render_dir(self) -> Path:
        return self.root_dir / "render"

    @property
    def output_dir(self) -> Path:
        return self.root_dir / "output"

    @property
    def logs_dir(self) -> Path:
        return self.root_dir / "logs"

    @property
    def manifest_path(self) -> Path:
        return self.root_dir / "manifest.json"

    def save_manifest(self) -> None:
        self.manifest_path.write_text(
            json.dumps(asdict(self.manifest), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def set_stage(self, stage_name: str, status: str, detail: str = "") -> None:
        self.manifest.stages[stage_name] = status
        self.save_manifest()
        self.append_log(f"[{stage_name}] {status}" + (f" — {detail}" if detail else ""))

    def append_log(self, msg: str) -> None:
        try:
            self.logs_dir.mkdir(parents=True, exist_ok=True)
            with (self.logs_dir / "job.log").open("a", encoding="utf-8") as fh:
                fh.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
        except OSError:
            pass

    def cleanup_temp_dirs(self) -> None:
        """Xóa các thư mục trung gian của job sau khi xuất thành công (giữ nguyên output/ & manifest.json)."""
        for name in ("input", "audio", "separated", "tts", "render"):
            d = self.root_dir / name
            if d.exists():
                shutil.rmtree(d, ignore_errors=True)


class JobManager:
    """Quản lý tạo mới, cô lập, tìm kiếm hợp lệ và dọn dẹp các Job xử lý video."""

    def __init__(self, workspace_root: Path | None = None) -> None:
        self.workspace_root = Path(workspace_root or Path("workspace"))
        self.jobs_root = self.workspace_root / "jobs"
        self.jobs_root.mkdir(parents=True, exist_ok=True)

    def create_job(
        self,
        video_path: Path,
        source_lang: str = "auto",
        target_lang: str = "vi",
        models_used: dict[str, str] | None = None,
        config_snapshot: dict[str, Any] | None = None,
        always_fresh: bool = True,
        ffmpeg_path: str = "ffmpeg",
    ) -> DubJobContext:
        """Tạo Job ID UUID độc lập cho video hiện tại.

        - Nếu `always_fresh=True` (mặc định): luôn tạo Job UUID mới tinh, không lấy lại dữ liệu cũ.
        - Nếu `always_fresh=False`: chỉ tái sử dụng job cũ khi khớp ĐÚNG fingerprint + ngôn ngữ + model + cấu hình.
        """
        vp = Path(video_path)
        fp = compute_source_fingerprint(vp)
        models_map = dict(models_used or {})
        cfg_map = dict(config_snapshot or {})

        if not always_fresh:
            reused = self._find_matching_job(fp, source_lang, target_lang, models_map)
            if reused is not None:
                return reused

        job_id = str(uuid.uuid4())
        jdir = self.jobs_root / job_id
        for sub in JOB_SUBDIRS:
            (jdir / sub).mkdir(parents=True, exist_ok=True)

        vinfo = probe_video_clip(vp, ffmpeg_path=ffmpeg_path) if vp.is_file() else None
        manifest = JobManifest(
            job_id=job_id,
            source_video_path=str(vp.resolve()) if vp.exists() else str(vp),
            video_name=vp.name,
            fingerprint=fp,
            size_bytes=vinfo.size_bytes if vinfo else 0,
            duration_sec=vinfo.duration_sec if vinfo else 0.0,
            fps=vinfo.fps if vinfo else 0.0,
            resolution=f"{vinfo.width}x{vinfo.height}" if (vinfo and vinfo.width > 0) else "",
            has_audio=bool(vinfo.has_audio) if vinfo else False,
            source_lang=source_lang,
            target_lang=target_lang,
            models_used=models_map,
            config_snapshot=cfg_map,
            created_at=time.strftime("%Y-%m-%dT%H:%M:%S"),
        )
        ctx = DubJobContext(jdir, manifest)
        ctx.save_manifest()
        ctx.append_log(f"Khởi tạo Job mới {job_id} cho video '{vp.name}' (fp={fp})")
        return ctx

    def _find_matching_job(
        self,
        fingerprint: str,
        source_lang: str,
        target_lang: str,
        models_used: dict[str, str],
    ) -> DubJobContext | None:
        if not self.jobs_root.exists():
            return None
        for d in sorted(self.jobs_root.iterdir(), reverse=True):
            mf = d / "manifest.json"
            if not mf.is_file():
                continue
            try:
                data = json.loads(mf.read_text(encoding="utf-8"))
                if (
                    data.get("fingerprint") == fingerprint
                    and data.get("source_lang") == source_lang
                    and data.get("target_lang") == target_lang
                    and data.get("models_used", {}) == models_used
                ):
                    return DubJobContext(d, JobManifest(**data))
            except Exception:
                continue
        return None
