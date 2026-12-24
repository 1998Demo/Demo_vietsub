from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from core.audio_engine import AudioEngine
from core.audio_studio_service import validate_tts_audio_file
from core.models import GlossaryEntry, Segment, SynthesisOptions, TranslateContext
from core.subprocess_utils import no_window_kwargs
from core.subtitle_io import export_subtitle, load_subtitle
from providers.registry import ProviderRegistry

GEMINI_MODELS_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models"

# 8 vai trò bắt buộc được phân loại & đồng bộ tự động
AI_TASK_ROLES: tuple[tuple[str, str], ...] = (
    ("translate", "01. Dịch thuật"),
    ("translate_srt", "02. Dịch SRT"),
    ("context_analysis", "03. Phân tích ngữ cảnh"),
    ("review_script", "04. Tạo nội dung Review"),
    ("seo", "05. Tạo SEO"),
    ("audio_analysis", "06. Phân tích âm thanh"),
    ("video_analysis", "07. Phân tích video"),
    ("tts", "08. Tạo giọng nói TTS"),
)


@dataclass
class GeminiRoleAssignment:
    role_id: str
    role_label: str
    model_id: str
    status: str  # "READY" | "NO_TTS_PERMISSION" | "NOT CONFIGURED"
    note: str = ""


@dataclass
class GeminiAutoSetupReport:
    ok: bool
    status_code: str  # "CONNECTED" | "NEED API KEY" | "ERROR" | "QUOTA EXCEEDED"
    http_status: int | None = None
    discovered_models_count: int = 0
    discovered_models: list[str] = field(default_factory=list)
    role_assignments: dict[str, GeminiRoleAssignment] = field(default_factory=dict)
    tts_permitted: bool = False
    latency_ms: float | None = None
    message: str = ""
    error_guidance: str = ""


def _rank_gemini_model(model_id: str, *, prefer_pro: bool = False, prefer_tts: bool = False) -> int:
    """Chấm điểm ưu tiên tự động từ danh sách model thực tế trả về từ API (không hardcode model lỗi thời)."""
    low = model_id.lower()
    if prefer_tts:
        if "tts" not in low:
            return -1000
        score = 500
        if "2.5" in low:
            score += 100
        if "flash" in low:
            score += 30
        if "pro" in low:
            score += 20
        return score

    if any(bad in low for bad in ("embedding", "aqa", "imagen", "veo", "tts", "1.0", "vision", "bison", "gecko")):
        return -1000

    score = 100
    if low == "gemini-3.5-flash-lite":
        score += 360
    elif low == "gemini-flash-lite-latest":
        score += 340
    elif low == "gemini-4-hydrogen":
        score += 350 if prefer_pro else 320
    elif low.startswith("gemini-4-"):
        score += 310
    elif "3.8" in low or "3.5" in low:
        score += 300
    elif low.startswith("gemini-3"):
        score += 270
    elif "2.5" in low:
        score += 200
    elif "2.0" in low:
        score += 140
    elif "1.5" in low:
        score += 60

    if prefer_pro:
        if "pro" in low:
            score += 80
        elif "flash" in low and "lite" not in low:
            score += 40
    else:
        if "flash" in low and "lite" not in low:
            score += 80
        elif "pro" in low:
            score += 50
        elif "flash-lite" in low:
            score += 35

    if "exp" in low or "preview" in low:
        score -= 10
    return score


def classify_gemini_error(http_status: int | None, detail: str = "") -> tuple[str, str]:
    """Phân tích chuẩn xác mã lỗi 400 / 401 / 403 / 404 / 429 và hướng khắc phục an toàn."""
    if http_status == 400:
        return "ERROR", f"Lỗi 400 (Tham số không hợp lệ): kiểm tra định dạng dữ liệu hoặc tên model. {detail}"
    if http_status == 401:
        return "NEED API KEY", "Lỗi 401 (API Key không hợp lệ hoặc đã bị thu hồi): hãy tạo key mới tại https://aistudio.google.com/apikey."
    if http_status == 403:
        return "ERROR", "Lỗi 403 (Bị từ chối quyền): kiểm tra Generative Language API đã bật trên Google Cloud Project và quyền truy cập model."
    if http_status == 404:
        return "ERROR", "Lỗi 404 (Model không tồn tại hoặc sai endpoint): hãy nhấn 'Cập nhật model' để chọn model mới nhất."
    if http_status == 429:
        return "QUOTA EXCEEDED", "Lỗi 429 (Vượt hạn mức tốc độ/ngày): giữ nguyên cấu hình, chờ hồi hạn mức hoặc chuyển tạm sang nguồn Local/Miễn phí."
    if http_status is not None and 500 <= http_status < 600:
        return "ERROR", f"Lỗi máy chủ Google ({http_status}): thử lại sau ít phút."
    return "ERROR", f"Không thể kết nối Gemini API: {detail}"


class GeminiAutoSetupManager:
    """Tự động kiểm tra Gemini API Key (ẩn hoàn toàn khỏi log), khám phá model thật & phân vai 8 chức năng."""

    def __init__(self, registry: ProviderRegistry) -> None:
        self.registry = registry

    def resolve_gemini_api_key(self) -> tuple[str, str]:
        """Trả về (api_key, source_label) mà KHÔNG bao giờ in key ra log/UI."""
        try:
            if self.registry.secrets is not None:
                val = (self.registry.secrets.get_secret("gemini", field="api_key") or "").strip()
                if val:
                    return val, "Windows Credential Manager"
        except Exception:
            pass
        for env_name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
            val = (os.environ.get(env_name) or "").strip()
            if val:
                return val, f"Biến môi trường {env_name}"
        return "", "Chưa cấu hình"

    def save_gemini_api_key_secure(self, api_key: str) -> bool:
        clean = (api_key or "").strip()
        if not clean or self.registry.secrets is None:
            return False
        self.registry.secrets.set_secret("gemini", clean, field="api_key")
        return True

    def discover_and_assign_8_roles(
        self,
        *,
        api_key: str | None = None,
        http_client: httpx.Client | None = None,
        save_to_config: bool = True,
    ) -> GeminiAutoSetupReport:
        key = (api_key or "").strip()
        src_label = "Tham số trực tiếp"
        if not key:
            key, src_label = self.resolve_gemini_api_key()
        if not key:
            return GeminiAutoSetupReport(
                ok=False,
                status_code="NEED API KEY",
                message="Chưa có Gemini API Key trong kho bảo mật hoặc biến môi trường.",
                error_guidance="Mở https://aistudio.google.com/apikey để tạo API Key rồi nhập vào mục Cấu hình của Google Gemini API.",
            )

        t0 = time.perf_counter()
        owned = http_client is None
        client = http_client or httpx.Client(timeout=httpx.Timeout(30.0, connect=10.0))
        try:
            resp = client.get(GEMINI_MODELS_ENDPOINT, params={"key": key})
            latency = round((time.perf_counter() - t0) * 1000.0, 1)
            if resp.status_code != 200:
                st_code, guidance = classify_gemini_error(resp.status_code, resp.text[:160])
                return GeminiAutoSetupReport(
                    ok=False,
                    status_code=st_code,
                    http_status=resp.status_code,
                    latency_ms=latency,
                    message=f"Gemini API trả về HTTP {resp.status_code} ({src_label}).",
                    error_guidance=guidance,
                )
            data = resp.json()
        except Exception as exc:
            return GeminiAutoSetupReport(
                ok=False,
                status_code="ERROR",
                message=f"Lỗi kết nối tới Gemini API: {exc}",
                error_guidance="Kiểm tra kết nối Internet hoặc tường lửa rồi thử lại.",
            )
        finally:
            if owned:
                client.close()

        raw_models = data.get("models") or []
        gen_models: list[str] = []
        for item in raw_models:
            methods = item.get("supportedGenerationMethods") or []
            name = str(item.get("name") or "").replace("models/", "").strip()
            if name and ("generateContent" in methods or not methods):
                gen_models.append(name)

        if not gen_models:
            return GeminiAutoSetupReport(
                ok=False,
                status_code="ERROR",
                http_status=200,
                latency_ms=latency,
                message="Tài khoản kết nối được nhưng không có model generateContent nào khả dụng.",
                error_guidance="Kiểm tra quyền Google Cloud Project hoặc khu vực hỗ trợ trên Google AI Studio.",
            )

        def _pick(prefer_pro: bool = False, prefer_tts: bool = False) -> str:
            scored = sorted(
                ((_rank_gemini_model(m, prefer_pro=prefer_pro, prefer_tts=prefer_tts), m) for m in gen_models),
                key=lambda x: x[0],
                reverse=True,
            )
            return scored[0][1] if (scored and scored[0][0] > 0) else ""

        fast_model = _pick(prefer_pro=False) or gen_models[0]
        pro_model = _pick(prefer_pro=True) or fast_model
        tts_model = _pick(prefer_tts=True)

        role_map_plan = {
            "translate": (fast_model, "Ưu tiên tốc độ & độ mượt dịch thoại"),
            "translate_srt": (fast_model, "Tối ưu dịch hàng loạt phụ đề giữ timestamp"),
            "context_analysis": (pro_model, "Ưu tiên suy luận sâu ngữ cảnh & xưng hô"),
            "review_script": (pro_model, "Viết kịch bản Review phim mạch lạc, cuốn hút"),
            "seo": (fast_model, "Tạo tiêu đề, mô tả & hashtag SEO nhanh"),
            "audio_analysis": (fast_model, "Hỗ trợ đa phương thức phân tích âm thanh"),
            "video_analysis": (pro_model, "Hỗ trợ đa phương thức phân tích khung hình video"),
        }

        assignments: dict[str, GeminiRoleAssignment] = {}
        for role_id, role_label in AI_TASK_ROLES:
            if role_id == "tts":
                if tts_model:
                    assignments[role_id] = GeminiRoleAssignment(role_id, role_label, tts_model, "READY", "Tài khoản hỗ trợ Gemini TTS.")
                else:
                    assignments[role_id] = GeminiRoleAssignment(
                        role_id,
                        role_label,
                        "",
                        "NO_TTS_PERMISSION",
                        "Tài khoản chưa có model Gemini TTS — tự động dùng Piper Local / Edge-TTS / Azure Speech.",
                    )
            else:
                m_id, note = role_map_plan[role_id]
                assignments[role_id] = GeminiRoleAssignment(role_id, role_label, m_id, "READY", note)

        if save_to_config and self.registry.config is not None:
            for r_id, asg in assignments.items():
                self.registry.config.set(f"ai_center.role_models.{r_id}", asg.model_id, save=False)
            self.registry.config.set("default_translate_provider", "gemini", save=False)
            self.registry.config.set("default_translate_model", fast_model, save=True)

        return GeminiAutoSetupReport(
            ok=True,
            status_code="CONNECTED",
            http_status=200,
            discovered_models_count=len(gen_models),
            discovered_models=gen_models,
            role_assignments=assignments,
            tts_permitted=bool(tts_model),
            latency_ms=latency,
            message=f"Đã kết nối Gemini API ({src_label}) · {len(gen_models)} model khả dụng ({latency} ms) · đã phân vai 8 chức năng.",
        )


# ==============================================================================
# KIỂM KÊ 7 NGUỒN LOCAL KHÔNG CẦN API KEY
# ==============================================================================
def audit_no_key_local_sources(root_dir: Path | None = None) -> list[dict[str, Any]]:
    """Kiểm tra thực tế 7 nguồn AI Local không cần API Key (không load model vào RAM/VRAM)."""
    base = Path(root_dir or Path.cwd())
    models_dir = base / "models"

    def _has_dir_items(sub: str) -> int:
        p = models_dir / sub
        return len(list(p.iterdir())) if p.is_dir() else 0

    def _has_pkg(name: str) -> bool:
        try:
            return importlib.util.find_spec(name) is not None
        except Exception:
            return False

    fw_ok = _has_pkg("faster_whisper") and _has_dir_items("stt_whisper") > 0
    piper_ok = _has_pkg("piper") and _has_dir_items("tts") > 0
    qwen_asr_ok = any("qwen" in p.name.lower() for p in (models_dir / "stt_whisper").iterdir()) if (models_dir / "stt_whisper").is_dir() else False
    vieneu_ok = any("vieneu" in p.name.lower() for p in (models_dir / "tts").iterdir()) if (models_dir / "tts").is_dir() else False
    paddle_ok = _has_pkg("paddleocr")
    funasr_ok = _has_pkg("funasr")
    demucs_ok = _has_pkg("demucs") or _has_dir_items("Demucs") > 0 or _has_dir_items("MDX-Net") > 0
    ollama_ok = shutil.which("ollama") is not None or shutil.which("llama-server") is not None

    return [
        {"name": "Faster Whisper", "category": "ASR Local", "status": "READY" if fw_ok else "NOT CONFIGURED", "detail": f"Thư viện: {'Có' if _has_pkg('faster_whisper') else 'Thiếu'} · {_has_dir_items('stt_whisper')} model cục bộ"},
        {"name": "Qwen3-ASR", "category": "ASR Local", "status": "READY" if qwen_asr_ok else "NOT CONFIGURED", "detail": "Đã có trọng số" if qwen_asr_ok else "Chưa tải trọng số Qwen3-ASR"},
        {"name": "VieNeu-TTS v3 Turbo / Piper", "category": "TTS Local", "status": "READY" if (vieneu_ok or piper_ok) else "NOT CONFIGURED", "detail": f"Piper: {'Sẵn sàng' if piper_ok else 'Chưa cài'} · VieNeu: {'Sẵn sàng' if vieneu_ok else 'Chưa tải'}"},
        {"name": "PaddleOCR", "category": "OCR Local", "status": "READY" if paddle_ok else "NOT CONFIGURED", "detail": "Đã cài paddleocr" if paddle_ok else "Chưa cài thư viện paddleocr"},
        {"name": "FunASR", "category": "ASR Tiếng Trung", "status": "READY" if funasr_ok else "NOT CONFIGURED", "detail": "Đã cài funasr" if funasr_ok else "Chưa cài thư viện funasr"},
        {"name": "Demucs / MDX-Net", "category": "Tách nhạc nền Local", "status": "READY" if demucs_ok else "NOT CONFIGURED", "detail": f"MDX-Net: {_has_dir_items('MDX-Net')} · Demucs: {_has_dir_items('Demucs')}"},
        {"name": "Qwen Local (Ollama / llama.cpp)", "category": "Dịch thuật Offline", "status": "READY" if ollama_ok else "NOT CONFIGURED", "detail": "Đã cài Ollama/llama-server" if ollama_ok else "Chưa cài Ollama hoặc llama-server"},
    ]


# ==============================================================================
# KIỂM THỬ ĐƯỜNG ỐNG THỰC TẾ: DỊCH TRUNG->VIỆT · SRT · TTS · AUDIO · VIDEO
# ==============================================================================
def run_real_pipeline_smoke_test(
    registry: ProviderRegistry,
    *,
    translate_provider_id: str = "mock_translate",
    tts_provider_id: str = "mock_tts",
    audio_engine: AudioEngine | None = None,
) -> dict[str, dict[str, Any]]:
    """Chạy kiểm thử thật 6 công đoạn (không phát sinh phí nếu dùng nguồn miễn phí/Local/Mock)."""
    ae = audio_engine or AudioEngine()
    ff = str(ae._resolve_ffmpeg() or "ffmpeg")
    results: dict[str, dict[str, Any]] = {}

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td_str:
        td = Path(td_str)

        # 1. Dịch 1 câu tiếng Trung -> Tiếng Việt
        try:
            tr = registry.get_translate_provider(translate_provider_id)
            seg = Segment(index=1, start_ms=0, end_ms=2500, source_text="你好，欢迎使用Demo98字幕工具")
            out_lines = tr.translate([seg], TranslateContext(source_lang="zh", target_lang="vi"), [])
            ok_tr = bool(out_lines and out_lines[0].strip())
            results["translate_sentence"] = {"status": "PASS" if ok_tr else "FAIL", "detail": out_lines[0] if ok_tr else "Không có bản dịch."}
        except Exception as exc:
            results["translate_sentence"] = {"status": "FAIL", "detail": str(exc)}

        # 2. Dịch thử 1 file SRT giữ nguyên timestamp
        try:
            srt_in = td / "sample_zh.srt"
            srt_in.write_text(
                "1\n00:00:00,500 --> 00:00:02,500\n你好世界\n\n2\n00:00:03,000 --> 00:00:05,000\n谢谢大家\n",
                encoding="utf-8",
            )
            doc = load_subtitle(srt_in)
            tr = registry.get_translate_provider(translate_provider_id)
            translated = tr.translate(doc.segments, TranslateContext(source_lang="zh", target_lang="vi"), [])
            for seg, txt in zip(doc.segments, translated):
                seg.translated_text = txt
            srt_out = td / "sample_vi.srt"
            export_subtitle(doc, srt_out, use_translated=True)
            doc2 = load_subtitle(srt_out)
            ok_srt = len(doc2.segments) == 2 and doc2.segments[0].start_ms == 500 and doc2.segments[1].end_ms == 5000
            results["translate_srt"] = {"status": "PASS" if ok_srt else "FAIL", "detail": f"Xuất {len(doc2.segments)} câu SRT khớp timestamp."}
        except Exception as exc:
            results["translate_srt"] = {"status": "FAIL", "detail": str(exc)}

        # 3. Nhận diện lời thoại (kiểm tra Faster-Whisper sẵn sàng)
        fw_ready = importlib.util.find_spec("faster_whisper") is not None
        results["asr_check"] = {
            "status": "PASS" if fw_ready else "NOT CONFIGURED",
            "detail": "Faster-Whisper đã sẵn sàng trên môi trường Python." if fw_ready else "Chưa cài faster-whisper.",
        }

        # 4 & 5. Tạo thử giọng tiếng Việt + kiểm định file âm thanh chống mất tiếng
        tts_wav = td / "voice_vi.wav"
        try:
            tts = registry.get_tts_provider(tts_provider_id)
            voices = tts.list_voices()
            vid = voices[0].id if voices else "default"
            raw_audio, ext = tts.synthesize("Xin chào, đây là giọng tiếng Việt kiểm thử.", vid, SynthesisOptions(speed=1.0))
            tts_wav = td / f"voice_vi{ext}"
            tts_wav.write_bytes(raw_audio)
            vr = validate_tts_audio_file(tts_wav, job_id="smoke", segment_id=1, audio_engine=ae)
            results["tts_synthesize"] = {"status": "PASS" if vr.valid else "FAIL", "detail": f"Thời lượng {vr.duration_sec:.2f}s · RMS {vr.rms_dbfs:.1f} dBFS."}
            results["audio_validate"] = {"status": "PASS" if vr.valid else "FAIL", "detail": vr.reason}
        except Exception as exc:
            results["tts_synthesize"] = {"status": "FAIL", "detail": str(exc)}
            results["audio_validate"] = {"status": "FAIL", "detail": "Chưa có file âm thanh hợp lệ."}

        # 6. Ghép giọng vào video thật & kiểm định video đầu ra
        try:
            src_vid = td / "base.mp4"
            out_vid = td / "dubbed_out.mp4"
            p1 = subprocess.run(
                [ff, "-y", "-f", "lavfi", "-i", "color=c=#17171F:s=320x180:d=2.5:r=24", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src_vid)],
                capture_output=True, text=True, check=False, **no_window_kwargs(),
            )
            assert p1.returncode == 0 and src_vid.is_file()
            p2 = subprocess.run(
                [ff, "-y", "-i", str(src_vid), "-i", str(tts_wav), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-shortest", str(out_vid)],
                capture_output=True, text=True, check=False, **no_window_kwargs(),
            )
            ok_vid = p2.returncode == 0 and out_vid.is_file() and out_vid.stat().st_size > 2048
            results["mux_and_verify_video"] = {
                "status": "PASS" if ok_vid else "FAIL",
                "detail": f"Xuất video lồng tiếng thành công ({out_vid.stat().st_size // 1024} KB)." if ok_vid else (p2.stderr or "")[-200:],
            }
        except Exception as exc:
            results["mux_and_verify_video"] = {"status": "FAIL", "detail": str(exc)}

    return results
