from __future__ import annotations

import asyncio
import ctypes
import json
import logging
import os
import socket
import subprocess
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from core.ai_auto_connect import AIAutoConnectEngine
from core.audio_engine import AudioEngine
from core.auto_pipeline import PIPELINE_STAGES, AutoPipelineJob, AutoPipelineOrchestrator
from core.auto_source_manager import ModelSourceManager
from core.branding import get_branding
from core.config_manager import ConfigManager
from core.database import Database
from core.gpu_manager import GPUManager
from core.model_hub import ModelHubManager
from core.model_validator import ModelValidator
from core.models import Project
from core.project_isolation import ProjectWorkspace, compute_source_fingerprint, new_job_id
from core.resource_manager import load_app_version
from core.secret_store import SecretStore
from core.subprocess_utils import no_window_kwargs
from core.task_queue import TaskCancelledError, TaskControl
from core.timeline_sync import audit_timeline_sync, retime_segment, shift_segments
from core.translate_pipeline import TranslatePipeline
from core.tts_cache import TTSCache
from core.video_merger import probe_video_clip
from core.video_stt import VideoSRTExtractor
from providers.registry import ProviderRegistry

_logger = logging.getLogger("demo98.web_studio")


def _probe_system_telemetry(gpu_manager: GPUManager) -> dict[str, Any]:
    """Đo thông số thực tế NVIDIA GPU (VRAM, tên card, mức tải) và CPU/RAM Windows."""
    ram_total_gb = 0.0
    ram_used_pct = 0.0
    try:
        class _MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]
        st = _MEMORYSTATUSEX()
        st.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            ram_total_gb = round(st.ullTotalPhys / (1024 ** 3), 1)
            ram_used_pct = float(st.dwMemoryLoad)
    except Exception:
        pass

    gpu_name = "CPU Mode"
    vram_total_mb = 0
    vram_used_mb = 0
    gpu_util_pct = 0
    cuda_available = False
    try:
        proc = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total,memory.used,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=3,
            **no_window_kwargs(),
        )
        if proc.returncode == 0 and proc.stdout.strip():
            parts = [p.strip() for p in proc.stdout.strip().splitlines()[0].split(",")]
            if len(parts) >= 4:
                gpu_name = parts[0]
                vram_total_mb = int(float(parts[1]))
                vram_used_mb = int(float(parts[2]))
                gpu_util_pct = int(float(parts[3]))
                cuda_available = True
    except Exception:
        pass

    return {
        "gpu_name": gpu_name,
        "cuda_available": cuda_available,
        "vram_total_mb": vram_total_mb,
        "vram_used_mb": vram_used_mb,
        "gpu_util_pct": gpu_util_pct,
        "cpu_cores": os.cpu_count() or 1,
        "ram_total_gb": ram_total_gb,
        "ram_used_pct": ram_used_pct,
        "compute_mode": getattr(gpu_manager, "compute_mode", "gpu"),
    }


class StartPipelineRequest(BaseModel):
    video_path: str = ""
    project_id: int | None = None
    asr_model: str = "base"
    source_language: str = "auto"
    translate_provider_id: str = ""
    translate_model_id: str = ""
    render_video: bool = True
    hardsub_enabled: bool = True
    voice_offset_ms: int = 0


class RetimeCueRequest(BaseModel):
    segment_id: int
    start_srt: str
    end_srt: str


class ShiftCuesRequest(BaseModel):
    delta_ms: int


class VoiceOffsetRequest(BaseModel):
    voice_offset_ms: int


class StudioBackendContext:
    """Ngữ cảnh backend dùng chung giữa Desktop PySide6 và Web Studio React (không tạo module trùng lặp)."""

    def __init__(
        self,
        *,
        root_dir: Path | None = None,
        config: ConfigManager | None = None,
        db: Database | None = None,
        secrets: SecretStore | None = None,
        gpu_manager: GPUManager | None = None,
        registry: ProviderRegistry | None = None,
        model_hub: ModelHubManager | None = None,
        audio_engine: AudioEngine | None = None,
        video_extractor: VideoSRTExtractor | None = None,
        translate_pipeline: TranslatePipeline | None = None,
        cache: TTSCache | None = None,
    ) -> None:
        self.config = config or ConfigManager(root_dir)
        self.secrets = secrets or SecretStore()
        self.db = db or Database(self.config.resolve_path("db_path"))
        self.gpu_manager = gpu_manager or GPUManager(
            compute_mode=str(self.config.get("compute_mode", "gpu")),
            vram_limit_gb=float(self.config.get("gpu_vram_limit_gb", 4.0)),
        )
        self.registry = registry or ProviderRegistry(self.config, self.secrets, self.gpu_manager)
        self.model_hub = model_hub or ModelHubManager(self.config)
        self.audio_engine = audio_engine or AudioEngine()
        self.video_extractor = video_extractor or VideoSRTExtractor(
            self.audio_engine,
            self.gpu_manager,
            models_root=self.model_hub.models_root,
        )
        self.translate_pipeline = translate_pipeline or TranslatePipeline()
        self.cache = cache or TTSCache(self.config.resolve_path("cache_dir"))
        self.ai_connect = AIAutoConnectEngine(self.config, self.secrets, models_root=self.model_hub.models_root)
        self.model_validator = ModelValidator()
        self.source_mgr = ModelSourceManager(models_root=self.model_hub.models_root)
        self._last_ai_report: Any | None = None
        self._project_voice_offsets: dict[int, int] = {}

        # Trạng thái job đang chạy & kết nối WebSocket
        self._job_lock = threading.Lock()
        self._active_control: TaskControl | None = None
        self._active_job_state: dict[str, Any] = {
            "running": False,
            "job_id": "",
            "project_id": 0,
            "video_name": "",
            "percent": 0,
            "summary": "Sẵn sàng",
            "stages": [
                {"index": i, "code": code, "title": title, "status": "pending", "detail": "Đang chờ..."}
                for i, (code, title) in enumerate(PIPELINE_STAGES)
            ],
            "logs": [],
            "output_video": "",
            "output_srt": "",
            "error": "",
        }
        self._ws_clients: set[WebSocket] = set()
        self._event_loop: asyncio.AbstractEventLoop | None = None

    def attach_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._event_loop = loop

    def broadcast_threadsafe(self, event_type: str, payload: dict[str, Any]) -> None:
        if self._event_loop is None or not self._ws_clients:
            return
        msg = json.dumps({"type": event_type, "data": payload}, ensure_ascii=False)

        async def _send() -> None:
            dead: list[WebSocket] = []
            for ws in list(self._ws_clients):
                try:
                    await ws.send_text(msg)
                except Exception:
                    dead.append(ws)
            for ws in dead:
                self._ws_clients.discard(ws)

        try:
            asyncio.run_coroutine_threadsafe(_send(), self._event_loop)
        except Exception:
            pass

    def get_job_snapshot(self) -> dict[str, Any]:
        with self._job_lock:
            return json.loads(json.dumps(self._active_job_state, ensure_ascii=False))

    def list_checkpoints(self) -> list[dict[str, Any]]:
        export_dir = self.config.resolve_path("export_dir")
        items: list[dict[str, Any]] = []
        if not export_dir.is_dir():
            return items
        for cp in sorted(export_dir.glob("**/project_checkpoint_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:20]:
            try:
                raw = json.loads(cp.read_text(encoding="utf-8"))
                items.append({
                    "path": str(cp),
                    "job_id": raw.get("job_id", ""),
                    "project_id": raw.get("project_id", 0),
                    "video_path": raw.get("video_path", ""),
                    "segments_count": len(raw.get("segments", [])),
                    "stage_states": raw.get("stage_states", {}),
                    "updated_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(cp.stat().st_mtime)),
                })
            except Exception:
                continue
        return items

    def start_pipeline_background(self, req: StartPipelineRequest) -> dict[str, Any]:
        with self._job_lock:
            if self._active_job_state["running"]:
                raise RuntimeError("Đang có tác vụ xử lý AI chạy nền. Vui lòng đợi hoặc hủy tác vụ hiện tại.")

            vid = Path(req.video_path) if req.video_path.strip() else None
            if vid is not None and not vid.is_file():
                raise ValueError(f"Không tìm thấy tệp video: {vid}")

            project: Project | None = None
            if req.project_id:
                for p in self.db.list_projects():
                    if p.id == req.project_id:
                        project = p
                        break

            if project is None and vid is not None:
                fp = compute_source_fingerprint(vid)
                marker = f"::fp={fp}"
                for p in self.db.list_projects():
                    if marker in (p.source_path or ""):
                        project = p
                        break
                if project is None:
                    project = self.db.create_project(
                        Project(
                            name=f"{vid.stem}_{fp[:6]}",
                            source_path=f"{vid}{marker}",
                            source_format="srt",
                            ass_header="",
                        )
                    )

            if project is None or project.id is None:
                raise ValueError("Chưa chọn video nguồn và chưa có dự án hợp lệ.")

            segs = self.db.list_segments(project.id)
            if vid is None and not segs:
                raise ValueError("Chưa chọn video và chưa có phụ đề. Vui lòng chọn tệp video trước khi bắt đầu.")

            job_id = new_job_id()
            ws = ProjectWorkspace.create(self.config.resolve_path("export_dir"), project.id, vid, job_id=job_id)
            voice_map = self.db.list_character_voices(project.id)
            tr_pid = req.translate_provider_id or str(self.config.get("translate_provider", "gemini_api") or "gemini_api")
            tr_mid = req.translate_model_id or str(self.config.get("translate_model", "") or "")

            job = AutoPipelineJob(
                project_id=project.id,
                job_id=job_id,
                video_path=vid,
                workspace=ws,
                segments=segs,
                voice_map=voice_map,
                compute_mode=str(self.config.get("compute_mode", "gpu")),
                asr_model_ref=req.asr_model or "base",
                source_language=req.source_language or "auto",
                translate_provider_id=tr_pid,
                translate_model_id=tr_mid,
                render_video=bool(req.render_video and vid is not None),
                hardsub_enabled=req.hardsub_enabled,
                voice_offset_ms=req.voice_offset_ms or self._project_voice_offsets.get(project.id, 0),
            )
            control = TaskControl()
            self._active_control = control
            self._active_job_state = {
                "running": True,
                "job_id": job_id,
                "project_id": project.id,
                "video_name": vid.name if vid else project.name,
                "percent": 2,
                "summary": "Đang khởi chạy Auto Pipeline 5 công đoạn...",
                "stages": [
                    {"index": i, "code": code, "title": title, "status": "pending", "detail": "Đang chờ..."}
                    for i, (code, title) in enumerate(PIPELINE_STAGES)
                ],
                "logs": [f"[{time.strftime('%H:%M:%S')}] Khởi tạo Job {job_id} (Project #{project.id})"],
                "output_video": "",
                "output_srt": "",
                "error": "",
            }

        def _worker() -> None:
            orch = AutoPipelineOrchestrator(
                audio_engine=self.audio_engine,
                video_extractor=self.video_extractor,
                translate_pipeline=self.translate_pipeline,
                provider_registry=self.registry,
                cache=self.cache,
                db=self.db,
                glossary_fn=self.db.list_glossary,
                pronouns_fn=self.db.list_pronouns,
                speed_min=float(self.config.get("tts_speed_min", 0.95)),
                speed_max=float(self.config.get("tts_speed_max", 1.15)),
            )

            def _on_stage(idx: int, status: str, pct: int, detail: str) -> None:
                with self._job_lock:
                    if 0 <= idx < len(self._active_job_state["stages"]):
                        self._active_job_state["stages"][idx]["status"] = status
                        self._active_job_state["stages"][idx]["detail"] = detail
                    self._active_job_state["percent"] = max(0, min(100, int(pct)))
                    self._active_job_state["summary"] = detail
                    self._active_job_state["logs"].append(
                        f"[{time.strftime('%H:%M:%S')}] {PIPELINE_STAGES[idx][1]} [{status}]: {detail}"
                    )
                    self._active_job_state["logs"] = self._active_job_state["logs"][-200:]
                self.broadcast_threadsafe("pipeline_update", self.get_job_snapshot())

            def _on_data(stage_code: str, seg_list: list[Any]) -> None:
                self.broadcast_threadsafe("segments_updated", {
                    "project_id": job.project_id,
                    "stage_code": stage_code,
                    "segments": job.to_unified_segment_dicts(),
                })

            try:
                report = orch.run_auto_pipeline(
                    job,
                    control=control,
                    on_stage_update=_on_stage,
                    on_stage_data=_on_data,
                )
                with self._job_lock:
                    self._active_job_state["running"] = False
                    self._active_job_state["percent"] = 100
                    self._active_job_state["output_video"] = report.get("output_video", "")
                    self._active_job_state["output_srt"] = report.get("output_srt", "")
                    self._active_job_state["summary"] = f"Hoàn tất {len(job.segments)} câu thoại."
                self.broadcast_threadsafe("pipeline_update", self.get_job_snapshot())
            except TaskCancelledError:
                with self._job_lock:
                    self._active_job_state["running"] = False
                    self._active_job_state["error"] = "Người dùng đã hủy tác vụ."
                    self._active_job_state["summary"] = "Đã hủy tác vụ."
                self.broadcast_threadsafe("pipeline_update", self.get_job_snapshot())
            except Exception as exc:
                with self._job_lock:
                    self._active_job_state["running"] = False
                    self._active_job_state["error"] = str(exc)
                    self._active_job_state["summary"] = f"Lỗi: {exc}"
                    self._active_job_state["logs"].append(f"[{time.strftime('%H:%M:%S')}] LỖI: {exc}")
                self.broadcast_threadsafe("pipeline_update", self.get_job_snapshot())

        threading.Thread(target=_worker, name=f"d98-web-pipe-{job.job_id}", daemon=True).start()
        self.broadcast_threadsafe("pipeline_update", self.get_job_snapshot())
        return self.get_job_snapshot()

    def cancel_pipeline(self) -> dict[str, Any]:
        if self._active_control is not None:
            self._active_control.cancel()
        return self.get_job_snapshot()


def create_web_studio_app(ctx: StudioBackendContext, dist_dir: Path | None = None) -> FastAPI:
    brand = get_branding()
    app_ver = str(load_app_version(ctx.config.root_dir).get("version", "2.4.0"))

    @asynccontextmanager
    async def _lifespan(_app: FastAPI):
        ctx.attach_loop(asyncio.get_running_loop())
        yield

    app = FastAPI(title=f"{brand.app_name} Web Studio API", version=app_ver, lifespan=_lifespan)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    def api_health() -> dict[str, Any]:
        return {
            "ok": True,
            "brand": brand.app_name,
            "short_name": brand.short_name,
            "slogan": brand.slogan,
            "version": app_ver,
            "hardware": _probe_system_telemetry(ctx.gpu_manager),
            "pipeline": ctx.get_job_snapshot(),
        }

    @app.get("/api/projects")
    def api_projects() -> dict[str, Any]:
        rows = []
        for p in ctx.db.list_projects():
            segs = ctx.db.list_segments(p.id) if p.id is not None else []
            raw_src = (p.source_path or "").split("::fp=")[0]
            rows.append({
                "id": p.id,
                "name": p.name,
                "source_path": raw_src,
                "segments_count": len(segs),
                "translated_count": sum(1 for s in segs if (s.translated_text or "").strip()),
                "dubbed_count": sum(1 for s in segs if s.tts_audio_path and Path(s.tts_audio_path).is_file()),
            })
        return {"projects": rows}

    def _build_project_state_payload(project_id: int) -> dict[str, Any]:
        proj = next((p for p in ctx.db.list_projects() if p.id == project_id), None)
        if proj is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy dự án.")
        segs = ctx.db.list_segments(project_id)
        vmap = ctx.db.list_character_voices(project_id)
        raw_src = (proj.source_path or "").split("::fp=")[0]

        video_duration_ms = 0
        if raw_src and Path(raw_src).is_file():
            try:
                vinfo = probe_video_clip(Path(raw_src), ffmpeg_path=str(ctx.audio_engine._resolve_ffmpeg() or "ffmpeg"))
                if vinfo.probe_ok and vinfo.duration_sec > 0:
                    video_duration_ms = int(round(vinfo.duration_sec * 1000.0))
            except Exception:
                pass

        voice_offset_ms = ctx._project_voice_offsets.get(project_id, 0)
        sync_audit = audit_timeline_sync(
            segs,
            video_duration_ms,
            voice_offset_ms=voice_offset_ms,
        )
        duration_ms = max(10_000, sync_audit.display_extent_ms)
        unified_segs = []
        for s in segs:
            vcfg = vmap.get(s.speaker_id)
            has_audio = bool(s.tts_audio_path and Path(s.tts_audio_path).is_file())
            has_tr = bool((s.translated_text or "").strip())
            unified_segs.append({
                "segment_id": s.index,
                "start_ms": s.start_ms,
                "end_ms": s.end_ms,
                "original_text": s.source_text,
                "translated_text": s.translated_text,
                "speaker_id": s.speaker_id or "NV1",
                "voice_id": vcfg.voice_id if vcfg else "",
                "audio_path": s.tts_audio_path or "",
                "tts_duration_ms": s.tts_duration_ms,
                "status": "dubbed" if has_audio else ("translated" if has_tr else "transcribed"),
            })
        return {
            "project": {"id": proj.id, "name": proj.name, "source_path": raw_src},
            "video_duration_ms": video_duration_ms,
            "duration_ms": duration_ms,
            "voice_offset_ms": voice_offset_ms,
            "sync_audit": sync_audit.to_dict(),
            "segments": unified_segs,
        }

    @app.get("/api/projects/{project_id}/state")
    def api_project_state(project_id: int) -> dict[str, Any]:
        return _build_project_state_payload(project_id)

    @app.post("/api/projects/{project_id}/sync/retime")
    def api_sync_retime(project_id: int, req: RetimeCueRequest) -> dict[str, Any]:
        state = _build_project_state_payload(project_id)
        segs = ctx.db.list_segments(project_id)
        target = next((s for s in segs if s.index == req.segment_id), None)
        if target is None:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy câu #{req.segment_id}.")
        try:
            updated = retime_segment(target, req.start_srt, req.end_srt, state["video_duration_ms"])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        ctx.db.update_segment(updated)
        return _build_project_state_payload(project_id)

    @app.post("/api/projects/{project_id}/sync/shift")
    def api_sync_shift(project_id: int, req: ShiftCuesRequest) -> dict[str, Any]:
        state = _build_project_state_payload(project_id)
        segs = ctx.db.list_segments(project_id)
        try:
            shifted = shift_segments(segs, req.delta_ms, state["video_duration_ms"])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        for s in shifted:
            ctx.db.update_segment(s)
        return _build_project_state_payload(project_id)

    @app.post("/api/projects/{project_id}/sync/voice-offset")
    def api_sync_voice_offset(project_id: int, req: VoiceOffsetRequest) -> dict[str, Any]:
        ctx._project_voice_offsets[project_id] = int(req.voice_offset_ms)
        return _build_project_state_payload(project_id)

    @app.get("/api/pipeline/status")
    def api_pipeline_status() -> dict[str, Any]:
        return ctx.get_job_snapshot()

    @app.post("/api/pipeline/start")
    def api_pipeline_start(req: StartPipelineRequest) -> dict[str, Any]:
        try:
            return ctx.start_pipeline_background(req)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/pipeline/cancel")
    def api_pipeline_cancel() -> dict[str, Any]:
        return ctx.cancel_pipeline()

    @app.get("/api/pipeline/checkpoints")
    def api_pipeline_checkpoints() -> dict[str, Any]:
        return {"checkpoints": ctx.list_checkpoints()}

    @app.get("/api/models")
    def api_models() -> dict[str, Any]:
        models_out: list[dict[str, Any]] = []
        for asset in ctx.model_hub.list_assets():
            local_dir = ctx.model_hub.asset_dir(asset)
            installed = ctx.model_hub.is_installed(asset)
            vocab_ok: bool | None = None
            vocab_msg = ""
            if installed and local_dir.is_dir() and "whisper" in asset.id.lower():
                vr = ctx.model_validator.validate_whisper_dir(local_dir)
                vocab_ok = vr.valid
                vocab_msg = vr.reason or ("Vocabulary hợp lệ" if vr.valid else "Thiếu file Vocabulary")
            models_out.append({
                "id": asset.id,
                "name": asset.name,
                "category": asset.category,
                "size_mb": getattr(asset, "size_mb", 0),
                "installed": installed,
                "local_path": str(local_dir) if installed else "",
                "vocab_ok": vocab_ok,
                "vocab_message": vocab_msg,
            })
        return {"models": models_out}

    @app.post("/api/models/{model_id}/validate")
    def api_validate_model(model_id: str) -> dict[str, Any]:
        try:
            asset = ctx.model_hub.get_asset(model_id)
        except Exception as exc:
            raise HTTPException(status_code=404, detail=f"Không tìm thấy model '{model_id}'.") from exc
        local_dir = ctx.model_hub.asset_dir(asset)
        if not ctx.model_hub.is_installed(asset):
            raise HTTPException(status_code=404, detail=f"Model '{model_id}' chưa được cài đặt trên máy.")
        vr = ctx.model_validator.validate_whisper_dir(local_dir)
        return {
            "model_id": model_id,
            "valid": vr.valid,
            "summary": vr.reason or ("Vocabulary hợp lệ" if vr.valid else "Thiếu file Vocabulary"),
            "missing_files": list(vr.missing_files),
            "corrupted_files": list(vr.corrupted_files),
        }

    @app.get("/api/sources/models")
    def api_sources_models() -> dict[str, Any]:
        return {
            "sources": dict(ctx.source_mgr.source_health),
            "models": [r.to_dict() for r in ctx.source_mgr.records.values()],
            "ready_offline_translation": ctx.source_mgr.list_ready_offline_translation_models(),
        }

    @app.post("/api/sources/check")
    def api_sources_check() -> dict[str, Any]:
        return ctx.source_mgr.check_all_sources(check_remote_hf=True, check_github_uvr=True)

    @app.post("/api/sources/models/{model_id:path}/test-translate")
    def api_sources_test_translate(model_id: str) -> dict[str, Any]:
        try:
            return ctx.source_mgr.test_translate(model_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    def _has_secret_key() -> bool:
        try:
            return bool(ctx.secrets.get("gemini_api_key"))
        except Exception:
            return False

    def _serialize_ai_report(rep: Any) -> dict[str, Any]:
        caps = []
        for c in getattr(rep, "capabilities", []) or []:
            caps.append({
                "code": getattr(c, "cap_id", ""),
                "title": getattr(c, "title", ""),
                "status": getattr(c, "status", ""),
                "model_id": getattr(c, "model_id", ""),
                "detail": getattr(c, "detail", ""),
            })
        return {
            "checked": True,
            "has_api_key": _has_secret_key(),
            "capabilities": caps,
            "models_count": len(getattr(rep, "gemini_models", []) or []),
            "summary": getattr(rep, "summary", "Đã kiểm tra quyền & Model."),
        }

    @app.get("/api/ai/status")
    def api_ai_status() -> dict[str, Any]:
        """Trả về trạng thái kết nối Gemini & 5 quyền truy cập (KHÔNG bao giờ lộ API Key sang frontend!)."""
        if ctx._last_ai_report is None:
            return {
                "checked": False,
                "has_api_key": _has_secret_key(),
                "capabilities": [],
                "models_count": 0,
                "summary": "Chưa kiểm tra kết nối. Nhấn 'Kiểm tra quyền & Model' để xác thực.",
            }
        return _serialize_ai_report(ctx._last_ai_report)

    @app.post("/api/ai/check")
    def api_ai_check() -> dict[str, Any]:
        report = ctx.ai_connect.check_all_capabilities(use_reconnect=False)
        ctx._last_ai_report = report
        return _serialize_ai_report(report)

    @app.websocket("/ws/studio")
    async def ws_studio(websocket: WebSocket) -> None:
        await websocket.accept()
        ctx._ws_clients.add(websocket)
        try:
            await websocket.send_text(
                json.dumps({"type": "pipeline_update", "data": ctx.get_job_snapshot()}, ensure_ascii=False)
            )
            while True:
                raw = await websocket.receive_text()
                if raw == "ping":
                    await websocket.send_text(json.dumps({"type": "pong", "data": _probe_system_telemetry(ctx.gpu_manager)}))
        except WebSocketDisconnect:
            ctx._ws_clients.discard(websocket)
        except Exception:
            ctx._ws_clients.discard(websocket)

    # Phục vụ giao diện React Web Studio đã build (web_studio/dist)
    static_root = dist_dir or (ctx.config.root_dir / "web_studio" / "dist")
    if static_root.is_dir():
        assets_dir = static_root / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}")
        def serve_spa(full_path: str):
            if full_path.startswith("api/") or full_path.startswith("ws/"):
                return JSONResponse({"detail": "Not found"}, status_code=404)
            target = static_root / full_path
            if full_path and target.is_file():
                return FileResponse(str(target))
            index_file = static_root / "index.html"
            if index_file.is_file():
                return FileResponse(str(index_file))
            return JSONResponse({"detail": "Web Studio chưa được build."}, status_code=404)

    return app


def _pick_free_port(preferred: int = 17898) -> int:
    for p in (preferred, preferred + 1, preferred + 2, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", p))
                return int(s.getsockname()[1])
            except OSError:
                continue
    return preferred


class WebStudioServer:
    """Quản lý vòng đời máy chủ cục bộ Demo98 Web Studio chạy nền không làm đơ giao diện chính."""

    def __init__(self, ctx: StudioBackendContext, preferred_port: int = 17898) -> None:
        self.ctx = ctx
        self.preferred_port = preferred_port
        self.port: int = preferred_port
        self._thread: threading.Thread | None = None
        self._server: Any = None
        self._started = False

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> str:
        if self._started and self._thread and self._thread.is_alive():
            return self.url
        import uvicorn

        self.port = _pick_free_port(self.preferred_port)
        app = create_web_studio_app(self.ctx)
        cfg = uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="warning")
        server = uvicorn.Server(cfg)
        self._server = server

        def _run() -> None:
            try:
                server.run()
            except Exception as exc:
                _logger.error("WebStudioServer error: %s", exc)

        self._thread = threading.Thread(target=_run, name="d98-web-studio-server", daemon=True)
        self._thread.start()
        self._started = True
        return self.url

    def stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
        self._started = False
