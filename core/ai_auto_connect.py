from __future__ import annotations

import datetime
import importlib.util
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import httpx

from core.config_manager import ConfigManager
from core.google_ai_manager import (
    AI_STUDIO_APIKEYS_URL,
    CLOUD_CONSOLE_GEMINI_URL,
    GeminiModelCapability,
    GeminiPermissionError,
    GoogleAIManager,
    parse_google_http_error,
    redact_google_secrets,
)
from core.secret_store import SecretStore

# ==============================================================================
# 6 MÃ TRẠNG THÁI & MÀU SẮC CHUẨN (KHÔNG GOM CHUNG "BỊ TỪ CHỐI / CHƯA KẾT NỐI"!)
# ==============================================================================
CAPABILITY_STATE_META: dict[str, tuple[str, str]] = {
    # state: (Màu hex, Nhãn mặc định)
    "connected": ("#25D695", "Đã kết nối & xác minh"),      # XANH LÁ
    "syncing": ("#459BFF", "Đang kết nối / đồng bộ..."),     # XANH DƯƠNG
    "setup_needed": ("#FFB547", "Cần thiết lập API Key"),    # VÀNG
    "degraded": ("#FF8C00", "Tạm gián đoạn / Hết hạn mức"),  # CAM
    "denied": ("#FF003C", "Lỗi xác thực / Bị từ chối"),      # ĐỎ
    "unconfigured": ("#6B7280", "Chưa cấu hình"),            # XÁM
}

AUTO_RECONNECT_DELAYS_SEC: tuple[int, ...] = (2, 5, 10, 30, 60)

CAPABILITY_SPECS: list[tuple[str, str, str]] = [
    ("translate", "Dịch thuật & SRT", "languages"),
    ("content", "Tạo nội dung & Review", "clapperboard"),
    ("audio", "Xử lý âm thanh", "audio_lines"),
    ("video", "Phân tích video", "film_play"),
    ("tts", "Sử dụng TTS", "mic"),
]


@dataclass
class TaskModelSelection:
    task_id: str
    primary: str = ""
    fallback: str = ""
    fast: str = ""
    available: list[str] = field(default_factory=list)


@dataclass
class CapabilityStatus:
    id: str
    label: str
    icon: str
    state: str  # connected | syncing | setup_needed | degraded | denied | unconfigured
    status_text: str
    active_model: str = ""
    available_models: list[str] = field(default_factory=list)
    backend: str = ""
    error_code: str = ""
    error_detail: str = ""
    fix_url: str = ""

    @property
    def color_hex(self) -> str:
        return CAPABILITY_STATE_META.get(self.state, ("#6B7280", ""))[0]


@dataclass
class AutoConnectReport:
    ok: bool
    synced_at: str
    capabilities: dict[str, CapabilityStatus]
    gemini_models: list[GeminiModelCapability] = field(default_factory=list)
    selections: dict[str, TaskModelSelection] = field(default_factory=dict)
    error_summary: str = ""


class AutoReconnectRunner:
    """Thực thi yêu cầu mạng với lịch thử lại [2, 5, 10, 30, 60]s, tôn trọng Retry-After và KHÔNG retry 401/403."""

    def __init__(
        self,
        delays: tuple[int, ...] = AUTO_RECONNECT_DELAYS_SEC,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.delays = delays
        self._sleep = sleep_fn

    def execute(self, fn: Callable[[], Any], *, enabled: bool = True) -> Any:
        attempts = (len(self.delays) + 1) if enabled else 1
        last_exc: Exception | None = None
        for idx in range(attempts):
            try:
                return fn()
            except GeminiPermissionError:
                # Tuyệt đối KHÔNG retry khi bị từ chối quyền 401/403!
                raise
            except httpx.HTTPStatusError as exc:
                code = exc.response.status_code
                if code in (400, 401, 403, 404):
                    raise
                last_exc = exc
                if idx >= attempts - 1:
                    raise
                retry_after = exc.response.headers.get("Retry-After")
                wait_s = float(retry_after) if (retry_after and retry_after.isdigit()) else float(self.delays[idx])
                self._sleep(min(wait_s, 120.0))
            except (httpx.TimeoutException, httpx.ConnectError, httpx.NetworkError, OSError) as exc:
                last_exc = exc
                if idx >= attempts - 1:
                    raise
                self._sleep(float(self.delays[idx]))
        if last_exc is not None:
            raise last_exc
        raise RuntimeError("AutoReconnectRunner kết thúc không rõ nguyên nhân.")


def auto_select_models_for_tasks(gemini_models: list[GeminiModelCapability]) -> dict[str, TaskModelSelection]:
    """Tự động chọn Model chính / Model dự phòng / Model tốc độ cao cho từng nhiệm vụ từ danh sách model thực tế."""
    ids = [m.id for m in gemini_models]
    if not ids:
        return {}

    def _rank_quality(mid: str) -> tuple[int, str]:
        low = mid.lower()
        if low == "gemini-4-hydrogen":
            return (0, mid)
        if low == "gemini-3.5-flash-lite":
            return (1, mid)
        if low == "gemini-flash-lite-latest":
            return (2, mid)
        if "3.8-flash" in low or "3.5-flash" in low:
            return (3, mid)
        if low.startswith("gemini-4-") or low.startswith("gemini-3"):
            return (4, mid)
        if "2.5-pro" in low:
            return (5, mid)
        if "2.5-flash" in low and "lite" not in low:
            return (6, mid)
        if "2.0-flash" in low:
            return (7, mid)
        if "pro" in low:
            return (8, mid)
        if "flash" in low:
            return (9, mid)
        return (10, mid)

    def _rank_speed(mid: str) -> tuple[int, str]:
        low = mid.lower()
        if low == "gemini-3.5-flash-lite":
            return (0, mid)
        if low == "gemini-flash-lite-latest":
            return (1, mid)
        if low == "gemini-4-hydrogen":
            return (2, mid)
        if "flash-lite" in low or "flash-8b" in low:
            return (3, mid)
        if "3.8-flash" in low or "3.5-flash" in low:
            return (4, mid)
        if "2.5-flash" in low:
            return (5, mid)
        if "2.0-flash" in low:
            return (6, mid)
        if "flash" in low:
            return (7, mid)
        return (8, mid)

    by_quality = sorted(ids, key=_rank_quality)
    by_speed = sorted(ids, key=_rank_speed)

    audio_ids = [m.id for m in gemini_models if m.supports_audio]
    video_ids = [m.id for m in gemini_models if m.supports_video]
    tts_ids = [m.id for m in gemini_models if m.supports_tts]

    def _make(task_id: str, pool: list[str], prefer_speed: bool = False) -> TaskModelSelection:
        if not pool:
            return TaskModelSelection(task_id=task_id)
        ranked = sorted(pool, key=_rank_speed if prefer_speed else _rank_quality)
        fast_ranked = sorted(pool, key=_rank_speed)
        primary = ranked[0]
        fallback = ranked[1] if len(ranked) > 1 else primary
        fast = fast_ranked[0]
        return TaskModelSelection(task_id=task_id, primary=primary, fallback=fallback, fast=fast, available=ranked)

    return {
        "translate": _make("translate", by_quality, prefer_speed=True),
        "content": _make("content", by_quality, prefer_speed=False),
        "audio": _make("audio", audio_ids, prefer_speed=True),
        "video": _make("video", video_ids, prefer_speed=False),
        "tts": _make("tts", tts_ids, prefer_speed=True),
    }


class AIAutoConnectEngine:
    """Hệ thống tự động kết nối, kiểm tra độc lập 5 nhóm chức năng AI và đồng bộ model thực tế."""

    def __init__(
        self,
        config: ConfigManager,
        secrets: SecretStore,
        models_root: Path | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.config = config
        self.secrets = secrets
        self.models_root = Path(models_root or "models")
        self.google_mgr = GoogleAIManager(config, secrets, http_client=http_client)
        self._http_client = http_client

    # ------------------------------------------------------------------
    # Cài đặt Auto Connect / Auto Select / Auto Reconnect
    # ------------------------------------------------------------------
    def get_preferences(self) -> dict[str, Any]:
        return {
            "auto_connect_startup": bool(self.config.get("ai_auto_connect_startup", True)),
            "auto_select_model": bool(self.config.get("ai_auto_select_model", True)),
            "auto_reconnect": bool(self.config.get("ai_auto_reconnect", True)),
            "last_sync_at": str(self.config.get("ai_last_sync_at", "") or ""),
            "task_models": dict(self.config.get("ai_task_models", {}) or {}),
        }

    def save_preferences(
        self,
        *,
        auto_connect_startup: bool | None = None,
        auto_select_model: bool | None = None,
        auto_reconnect: bool | None = None,
        task_models: dict[str, str] | None = None,
    ) -> None:
        if auto_connect_startup is not None:
            self.config.set("ai_auto_connect_startup", bool(auto_connect_startup), save=False)
        if auto_select_model is not None:
            self.config.set("ai_auto_select_model", bool(auto_select_model), save=False)
        if auto_reconnect is not None:
            self.config.set("ai_auto_reconnect", bool(auto_reconnect), save=False)
        if task_models is not None:
            self.config.set("ai_task_models", dict(task_models), save=False)
        self.config.save()

    def _detect_ollama_models_fast(self) -> list[str]:
        try:
            with httpx.Client(timeout=0.8) as c:
                r = c.get("http://127.0.0.1:11434/api/tags")
                if r.status_code == 200:
                    return [str(m.get("name") or "") for m in (r.json().get("models") or []) if m.get("name")]
        except Exception:
            pass
        return []

    def _detect_local_whisper_models(self) -> list[str]:
        wdir = self.models_root / "stt_whisper"
        if not wdir.is_dir():
            return []
        found: list[str] = []
        for child in sorted(wdir.iterdir()):
            if child.is_dir() and (child / "model.bin").is_file():
                found.append(child.name)
        return found

    def _detect_local_uvr_models(self) -> list[str]:
        found: list[str] = []
        for pat in ("*.onnx", "*.pth", "*.ckpt"):
            for f in self.models_root.rglob(pat):
                low = str(f).lower()
                if any(k in low for k in ("uvr", "mdx", "demucs", "vocal", "roformer")):
                    found.append(f.name)
        return sorted(set(found))[:12]

    def _detect_local_tts_voices(self) -> list[str]:
        voices: list[str] = []
        if importlib.util.find_spec("edge_tts") is not None:
            voices.extend(["Edge-TTS: Hoài My (vi-VN)", "Edge-TTS: Nam Minh (vi-VN)"])
        for f in self.models_root.rglob("*.onnx"):
            if "piper" in str(f).lower() or "vi_vn" in f.name.lower():
                voices.append(f"Piper Offline: {f.stem}")
        return voices

    # ------------------------------------------------------------------
    # KIỂM TRA ĐỘC LẬP TỪNG NHÓM CHỨC NĂNG (KHÔNG ĐỔ LỖI CHUNG!)
    # ------------------------------------------------------------------
    def check_all_capabilities(self, *, use_reconnect: bool = False) -> AutoConnectReport:
        prefs = self.get_preferences()
        saved_models: dict[str, str] = prefs["task_models"]
        auto_sel = prefs["auto_select_model"]

        # 1. Kiểm tra Gemini API (nếu có API Key) — không làm sụp đổ các nhóm local khi thiếu key!
        key_res = self.google_mgr.resolve_active_api_key()
        gemini_models: list[GeminiModelCapability] = []
        gemini_state = "setup_needed"
        gemini_err_code = ""
        gemini_err_detail = "Chưa thiết lập Gemini API Key. Bấm 'Thiết lập API Key' hoặc dùng AI Offline."
        gemini_fix_url = AI_STUDIO_APIKEYS_URL

        if key_res.active_key:
            runner = AutoReconnectRunner()
            try:
                gemini_models, latency_ms = runner.execute(
                    lambda: self.google_mgr.list_authorized_models(key_res.active_key),
                    enabled=use_reconnect and prefs["auto_reconnect"],
                )
                gemini_state = "connected"
                gemini_err_detail = f"Kết nối Gemini API thành công ({len(gemini_models)} model · {latency_ms} ms)."
            except GeminiPermissionError as pe:
                d = pe.diagnosis
                gemini_state = "denied"
                gemini_err_code = d.reason or f"HTTP_{d.http_status}"
                gemini_err_detail = f"{d.vi_title}: {d.vi_explanation}"
                gemini_fix_url = d.console_url or CLOUD_CONSOLE_GEMINI_URL
            except httpx.HTTPStatusError as he:
                code = he.response.status_code
                diag = parse_google_http_error(code, he.response.text)
                gemini_state = "degraded" if code in (429, 500, 502, 503, 504) else "denied"
                gemini_err_code = f"HTTP_{code}"
                gemini_err_detail = f"{diag.vi_title}: {diag.vi_explanation}"
                gemini_fix_url = diag.console_url
            except Exception as exc:
                gemini_state = "degraded"
                gemini_err_code = "NETWORK_ERROR"
                gemini_err_detail = f"Tạm mất kết nối tới Google API: {redact_google_secrets(str(exc))}"

        selections = auto_select_models_for_tasks(gemini_models)
        ollama_models = self._detect_ollama_models_fast()
        whisper_models = self._detect_local_whisper_models()
        uvr_models = self._detect_local_uvr_models()
        tts_voices = self._detect_local_tts_voices()
        has_ffmpeg = bool(shutil.which("ffmpeg"))
        has_onnx = importlib.util.find_spec("onnxruntime") is not None

        caps: dict[str, CapabilityStatus] = {}

        # --- NHÓM 1: DỊCH THUẬT & SRT (Gemini API hoặc Ollama Offline) ---
        tr_avail = [m.id for m in gemini_models] + [f"ollama/{t}" for t in ollama_models]
        if gemini_state == "connected" and selections.get("translate"):
            chosen = saved_models.get("translate") if (not auto_sel and saved_models.get("translate") in tr_avail) else selections["translate"].primary
            caps["translate"] = CapabilityStatus(
                id="translate",
                label="Dịch thuật & SRT",
                icon="languages",
                state="connected",
                status_text="Đã kết nối (Gemini API)",
                active_model=chosen,
                available_models=tr_avail,
                backend="gemini",
            )
        elif ollama_models:
            caps["translate"] = CapabilityStatus(
                id="translate",
                label="Dịch thuật & SRT",
                icon="languages",
                state="connected",
                status_text="Sẵn sàng (AI Offline Ollama)",
                active_model=f"ollama/{ollama_models[0]}",
                available_models=tr_avail,
                backend="ollama",
                error_detail=gemini_err_detail,
            )
        else:
            caps["translate"] = CapabilityStatus(
                id="translate",
                label="Dịch thuật & SRT",
                icon="languages",
                state=gemini_state,
                status_text=CAPABILITY_STATE_META[gemini_state][1],
                active_model="",
                available_models=[],
                backend="gemini",
                error_code=gemini_err_code,
                error_detail=gemini_err_detail,
                fix_url=gemini_fix_url,
            )

        # --- NHÓM 2: TẠO NỘI DUNG & REVIEW ---
        if gemini_state == "connected" and selections.get("content"):
            c_avail = selections["content"].available
            chosen_c = saved_models.get("content") if (not auto_sel and saved_models.get("content") in c_avail) else selections["content"].primary
            caps["content"] = CapabilityStatus(
                id="content",
                label="Tạo nội dung & Review",
                icon="clapperboard",
                state="connected",
                status_text="Đã kết nối (Gemini API)",
                active_model=chosen_c,
                available_models=c_avail,
                backend="gemini",
            )
        else:
            caps["content"] = CapabilityStatus(
                id="content",
                label="Tạo nội dung & Review",
                icon="clapperboard",
                state=gemini_state,
                status_text=CAPABILITY_STATE_META[gemini_state][1],
                active_model="",
                available_models=[],
                backend="gemini",
                error_code=gemini_err_code,
                error_detail=gemini_err_detail,
                fix_url=gemini_fix_url,
            )

        # --- NHÓM 3: XỬ LÝ ÂM THANH (ĐỘC LẬP: FFmpeg + ONNX/UVR + tùy chọn Gemini Audio) ---
        aud_avail = list(uvr_models) + [m.id for m in gemini_models if m.supports_audio]
        if has_ffmpeg and (uvr_models or has_onnx):
            chosen_a = uvr_models[0] if uvr_models else (selections["audio"].primary if selections.get("audio") and selections["audio"].primary else "FFmpeg + ONNX Local")
            caps["audio"] = CapabilityStatus(
                id="audio",
                label="Xử lý âm thanh",
                icon="audio_lines",
                state="connected",
                status_text=f"Sẵn sàng ({'UVR/ONNX Local' if uvr_models else 'FFmpeg + ONNX'})",
                active_model=chosen_a,
                available_models=aud_avail or ["FFmpeg + ONNX Local"],
                backend="local_audio",
            )
        elif gemini_state == "connected" and selections.get("audio") and selections["audio"].primary:
            caps["audio"] = CapabilityStatus(
                id="audio",
                label="Xử lý âm thanh",
                icon="audio_lines",
                state="connected",
                status_text="Đã kết nối (Gemini Audio)",
                active_model=selections["audio"].primary,
                available_models=selections["audio"].available,
                backend="gemini",
            )
        else:
            caps["audio"] = CapabilityStatus(
                id="audio",
                label="Xử lý âm thanh",
                icon="audio_lines",
                state="setup_needed",
                status_text="Thiếu FFmpeg hoặc ONNX Runtime",
                active_model="",
                available_models=[],
                backend="local_audio",
                error_code="MISSING_LOCAL_AUDIO",
                error_detail="Cần cài đặt FFmpeg và ONNX Runtime trong Trung tâm Tài nguyên.",
            )

        # --- NHÓM 4: PHÂN TÍCH VIDEO (Gemini Vision/Video hoặc Local FFprobe + Whisper) ---
        vid_avail = [m.id for m in gemini_models if m.supports_video] + [f"local/{w}" for w in whisper_models]
        if gemini_state == "connected" and selections.get("video") and selections["video"].primary:
            chosen_v = saved_models.get("video") if (not auto_sel and saved_models.get("video") in vid_avail) else selections["video"].primary
            caps["video"] = CapabilityStatus(
                id="video",
                label="Phân tích video",
                icon="film_play",
                state="connected",
                status_text="Đã kết nối (Gemini Multimodal + Local)",
                active_model=chosen_v,
                available_models=vid_avail,
                backend="gemini",
            )
        elif has_ffmpeg and whisper_models:
            caps["video"] = CapabilityStatus(
                id="video",
                label="Phân tích video",
                icon="film_play",
                state="connected",
                status_text="Sẵn sàng (FFprobe + Whisper Local)",
                active_model=f"local/{whisper_models[0]}",
                available_models=vid_avail,
                backend="local_video",
                error_detail=gemini_err_detail,
            )
        else:
            caps["video"] = CapabilityStatus(
                id="video",
                label="Phân tích video",
                icon="film_play",
                state=gemini_state,
                status_text=CAPABILITY_STATE_META[gemini_state][1],
                active_model="",
                available_models=[],
                backend="gemini",
                error_code=gemini_err_code,
                error_detail=gemini_err_detail,
                fix_url=gemini_fix_url,
            )

        # --- NHÓM 5: SỬ DỤNG TTS (ĐỘC LẬP: Edge-TTS / Piper Offline / Gemini TTS) ---
        tts_avail = list(tts_voices) + [m.id for m in gemini_models if m.supports_tts]
        if tts_avail:
            chosen_t = saved_models.get("tts") if (not auto_sel and saved_models.get("tts") in tts_avail) else tts_avail[0]
            caps["tts"] = CapabilityStatus(
                id="tts",
                label="Sử dụng TTS",
                icon="mic",
                state="connected",
                status_text=f"Sẵn sàng ({len(tts_avail)} giọng tiếng Việt)",
                active_model=chosen_t,
                available_models=tts_avail,
                backend="tts_engine",
            )
        else:
            caps["tts"] = CapabilityStatus(
                id="tts",
                label="Sử dụng TTS",
                icon="mic",
                state="setup_needed",
                status_text="Cần cài giọng đọc Piper hoặc Edge-TTS",
                active_model="",
                available_models=[],
                backend="tts_engine",
                error_code="NO_TTS_VOICE",
                error_detail="Chưa tìm thấy giọng đọc tiếng Việt. Mở Trung tâm Tài nguyên → Lồng tiếng để tải Piper TTS.",
            )

        now_str = datetime.datetime.now().strftime("%d/%m/%Y - %H:%M:%S")
        self.config.set("ai_last_sync_at", now_str, save=True)

        any_connected = any(c.state == "connected" for c in caps.values())
        return AutoConnectReport(
            ok=any_connected,
            synced_at=now_str,
            capabilities=caps,
            gemini_models=gemini_models,
            selections=selections,
            error_summary="" if gemini_state == "connected" else gemini_err_detail,
        )

    def check_single_capability(self, cap_id: str) -> CapabilityStatus:
        rep = self.check_all_capabilities(use_reconnect=False)
        return rep.capabilities[cap_id]
