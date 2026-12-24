from __future__ import annotations

import hashlib
import json
import random
import socket
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.models import ConnectionStatus, ProviderSpec
from providers.registry import ProviderRegistry

# ==============================================================================
# 01. 5 NHÓM NGUỒN AI & 6 PRESET CẤU HÌNH KHÁCH HÀNG
# ==============================================================================
AI_SOURCE_MODES: tuple[tuple[str, str, str], ...] = (
    ("auto", "01. Auto — Tự động tối ưu", "Tự chọn nguồn tối ưu theo tác vụ, ngôn ngữ, phần cứng, ngân sách & quyền riêng tư."),
    ("free_online", "02. Free Online — Miễn phí trực tuyến", "Chỉ dùng nguồn miễn phí đã xác minh. Tuyệt đối không tự chuyển sang dịch vụ có phí."),
    ("premium_online", "03. Premium Online — Trả phí", "Ưu tiên model chất lượng cao do khách hàng cho phép, có kiểm soát ngân sách."),
    ("local_offline", "04. Local Offline — Chỉ chạy trên máy", "100% xử lý cục bộ, không gửi video/âm thanh/văn bản lên Cloud."),
    ("hybrid", "05. Hybrid — Kết hợp Local + Cloud", "Tách sub & xử lý âm thanh Local, dịch bằng Cloud API khi được phép, render GPU."),
)


@dataclass(frozen=True)
class CustomerAIPreset:
    id: str
    name: str
    source_mode: str
    allow_paid: bool
    privacy_local_only: bool
    default_paid_budget_usd: float
    translate_chain: tuple[str, ...]
    asr_chain: tuple[str, ...]
    tts_chain: tuple[str, ...]
    ocr_chain: tuple[str, ...]
    expected_quality: str
    hardware_need: str
    cloud_data_policy: str
    cost_note: str


CUSTOMER_AI_PRESETS: dict[str, CustomerAIPreset] = {
    "free": CustomerAIPreset(
        id="free",
        name="01. FREE — Miễn phí tối đa",
        source_mode="free_online",
        allow_paid=False,
        privacy_local_only=False,
        default_paid_budget_usd=0.0,
        translate_chain=("google_translate", "ollama", "llama_cpp"),
        asr_chain=("faster_whisper_small", "faster_whisper_medium", "qwen3_asr_0.6b"),
        tts_chain=("piper", "edge_tts", "google_tts"),
        ocr_chain=("paddleocr_mobile", "paddleocr_server"),
        expected_quality="Tốt cho nhu cầu phổ thông",
        hardware_need="CPU 4 nhân / RAM 8 GB (không bắt buộc GPU)",
        cloud_data_policy="Chỉ gửi văn bản phụ đề khi dùng Google Translate/Edge-TTS; KHÔNG upload video.",
        cost_note="0 đ — Chặn hoàn toàn dịch vụ phát sinh phí.",
    ),
    "offline": CustomerAIPreset(
        id="offline",
        name="02. OFFLINE — 100% Riêng tư trên máy",
        source_mode="local_offline",
        allow_paid=False,
        privacy_local_only=True,
        default_paid_budget_usd=0.0,
        translate_chain=("ollama", "llama_cpp"),
        asr_chain=("faster_whisper_medium", "faster_whisper_small", "qwen3_asr_0.6b"),
        tts_chain=("piper", "vieneu_v3", "kokoro"),
        ocr_chain=("paddleocr_mobile", "paddleocr_server"),
        expected_quality="Tốt & bảo mật tuyệt đối",
        hardware_need="RAM 8–16 GB, khuyên dùng GPU VRAM ≥ 4 GB",
        cloud_data_policy="KHÔNG gửi bất kỳ dữ liệu nào lên Cloud.",
        cost_note="Hoàn toàn Local (0 đ phí API).",
    ),
    "eco": CustomerAIPreset(
        id="eco",
        name="03. ECO — Tiết kiệm chi phí",
        source_mode="hybrid",
        allow_paid=True,
        privacy_local_only=False,
        default_paid_budget_usd=2.0,
        translate_chain=("gemini", "deepseek", "groq", "ollama"),
        asr_chain=("faster_whisper_turbo", "faster_whisper_medium", "groq_whisper"),
        tts_chain=("piper", "edge_tts", "azure_speech"),
        ocr_chain=("paddleocr_mobile", "paddleocr_server"),
        expected_quality="Rất tốt, tối ưu chi phí",
        hardware_need="RAM 8–16 GB, GPU VRAM ≥ 4 GB cho ASR/Render Local",
        cloud_data_policy="Tách âm & nhận diện trên máy; chỉ gửi văn bản cần dịch lên API.",
        cost_note="Chi phí thấp (chỉ tính phí API dịch khi vượt hạn mức miễn phí).",
    ),
    "balanced": CustomerAIPreset(
        id="balanced",
        name="04. BALANCED — Cân bằng (Mặc định)",
        source_mode="auto",
        allow_paid=False,  # Mặc định ngân sách trả phí = 0 đến khi khách chủ động bật!
        privacy_local_only=False,
        default_paid_budget_usd=0.0,
        translate_chain=("gemini", "groq", "google_translate", "ollama"),
        asr_chain=("faster_whisper_turbo", "faster_whisper_large_v3", "qwen3_asr_1.7b"),
        tts_chain=("piper", "edge_tts", "azure_speech", "elevenlabs"),
        ocr_chain=("paddleocr_server", "paddleocr_mobile"),
        expected_quality="Rất tốt, cân bằng tốc độ & ngữ nghĩa",
        hardware_need="RAM 16 GB, GPU NVIDIA 4–8 GB VRAM",
        cloud_data_policy="Hybrid: âm thanh/video xử lý Local, chỉ gửi văn bản lên Cloud khi cho phép.",
        cost_note="Ngân sách trả phí mặc định = 0 USD (chỉ dùng miễn phí/Local đến khi bạn tăng ngân sách).",
    ),
    "high_quality": CustomerAIPreset(
        id="high_quality",
        name="05. HIGH QUALITY — Chất lượng cao",
        source_mode="premium_online",
        allow_paid=True,
        privacy_local_only=False,
        default_paid_budget_usd=10.0,
        translate_chain=("gemini", "openai", "anthropic", "deepseek", "deepl"),
        asr_chain=("faster_whisper_large_v3", "qwen3_asr_1.7b", "openai_stt"),
        tts_chain=("elevenlabs", "azure_speech", "vbee", "minimax", "piper"),
        ocr_chain=("paddleocr_server", "paddleocr_mobile"),
        expected_quality="Cao cấp chuẩn phim rạp / thương mại",
        hardware_need="Internet ổn định + GPU NVIDIA để render nhanh",
        cloud_data_policy="Gửi văn bản dịch và câu thoại TTS lên nhà cung cấp khách hàng đã cấu hình.",
        cost_note="Trả phí theo mức sử dụng API (chưa xác định trước chi phí cố định; giới hạn theo ngân sách).",
    ),
    "professional": CustomerAIPreset(
        id="professional",
        name="06. PROFESSIONAL — Tùy chỉnh chuyên sâu",
        source_mode="hybrid",
        allow_paid=True,
        privacy_local_only=False,
        default_paid_budget_usd=25.0,
        translate_chain=("gemini", "openai", "anthropic", "deepseek", "openrouter", "custom_openai", "ollama"),
        asr_chain=("qwen3_asr_1.7b", "faster_whisper_large_v3", "whisperx", "groq_whisper", "openai_stt"),
        tts_chain=("vieneu_v3", "azure_speech", "elevenlabs", "fpt_ai", "vbee", "zalo_ai", "minimax", "piper"),
        ocr_chain=("paddleocr_server", "paddleocr_mobile"),
        expected_quality="Tối đa theo tùy chọn riêng từng công đoạn",
        hardware_need="RAM 16–32 GB, GPU VRAM 6–12 GB+",
        cloud_data_policy="Tùy theo cấu hình riêng từng nhà cung cấp & quyền riêng tư của dự án.",
        cost_note="Theo biểu phí thực tế của từng API Key (BYOK) hoặc gói Demo98 AI Cloud.",
    ),
}

# ==============================================================================
# 02. METADATA PHÂN LOẠI NHÀ CUNG CẤP (BILLING · BADGE · ASR CATALOG · GÓI LICENSE)
# ==============================================================================
PROVIDER_BILLING_META: dict[str, dict[str, Any]] = {
    "google_translate": {"billing": "free", "badge": "FREE", "is_paid": False, "is_local": False, "speed_rank": 90, "quality_rank": 70, "recommended": True},
    "gemini": {"billing": "free_tier", "badge": "FREE TIER", "is_paid": False, "is_local": False, "speed_rank": 88, "quality_rank": 94, "recommended": True},
    "gemini_web": {"billing": "free_tier", "badge": "FREE TIER", "is_paid": False, "is_local": False, "speed_rank": 65, "quality_rank": 90, "recommended": False},
    "groq": {"billing": "free_tier", "badge": "FREE TIER", "is_paid": False, "is_local": False, "speed_rank": 98, "quality_rank": 86, "recommended": True},
    "ollama": {"billing": "local", "badge": "LOCAL", "is_paid": False, "is_local": True, "speed_rank": 75, "quality_rank": 82, "recommended": True},
    "llama_cpp": {"billing": "local", "badge": "LOCAL", "is_paid": False, "is_local": True, "speed_rank": 78, "quality_rank": 82, "recommended": False},
    "openai": {"billing": "paid_usage", "badge": "PREMIUM", "is_paid": True, "is_local": False, "speed_rank": 86, "quality_rank": 96, "recommended": True},
    "anthropic": {"billing": "paid_usage", "badge": "PREMIUM", "is_paid": True, "is_local": False, "speed_rank": 82, "quality_rank": 97, "recommended": True},
    "deepseek": {"billing": "paid_usage", "badge": "API", "is_paid": True, "is_local": False, "speed_rank": 84, "quality_rank": 92, "recommended": True},
    "grok": {"billing": "paid_usage", "badge": "PREMIUM", "is_paid": True, "is_local": False, "speed_rank": 85, "quality_rank": 90, "recommended": False},
    "qwen": {"billing": "paid_usage", "badge": "API", "is_paid": True, "is_local": False, "speed_rank": 85, "quality_rank": 91, "recommended": False},
    "openrouter": {"billing": "paid_usage", "badge": "API", "is_paid": True, "is_local": False, "speed_rank": 83, "quality_rank": 93, "recommended": False},
    "deepl": {"billing": "free_tier", "badge": "FREE TIER", "is_paid": False, "is_local": False, "speed_rank": 90, "quality_rank": 91, "recommended": False},
    "microsoft_translator": {"billing": "free_tier", "badge": "FREE TIER", "is_paid": False, "is_local": False, "speed_rank": 90, "quality_rank": 84, "recommended": False},
    "custom_openai": {"billing": "paid_usage", "badge": "API", "is_paid": True, "is_local": False, "speed_rank": 80, "quality_rank": 85, "recommended": False},
    "piper": {"billing": "local", "badge": "LOCAL", "is_paid": False, "is_local": True, "speed_rank": 94, "quality_rank": 80, "recommended": True},
    "edge_tts": {"billing": "free", "badge": "FREE", "is_paid": False, "is_local": False, "speed_rank": 90, "quality_rank": 85, "recommended": True},
    "google_tts": {"billing": "free", "badge": "FREE", "is_paid": False, "is_local": False, "speed_rank": 85, "quality_rank": 75, "recommended": False},
    "azure_speech": {"billing": "free_tier", "badge": "FREE TIER", "is_paid": False, "is_local": False, "speed_rank": 92, "quality_rank": 93, "recommended": True},
    "elevenlabs": {"billing": "paid_usage", "badge": "PREMIUM", "is_paid": True, "is_local": False, "speed_rank": 85, "quality_rank": 98, "recommended": True},
    "vbee": {"billing": "paid_usage", "badge": "PREMIUM", "is_paid": True, "is_local": False, "speed_rank": 86, "quality_rank": 92, "recommended": True},
    "fpt_ai": {"billing": "paid_usage", "badge": "API", "is_paid": True, "is_local": False, "speed_rank": 85, "quality_rank": 88, "recommended": False},
    "zalo_ai": {"billing": "paid_usage", "badge": "API", "is_paid": True, "is_local": False, "speed_rank": 84, "quality_rank": 86, "recommended": False},
    "minimax": {"billing": "paid_usage", "badge": "PREMIUM", "is_paid": True, "is_local": False, "speed_rank": 84, "quality_rank": 94, "recommended": False},
    "vieneu_v3": {"billing": "local", "badge": "LOCAL", "is_paid": False, "is_local": True, "speed_rank": 82, "quality_rank": 93, "recommended": True},
    "kokoro": {"billing": "local", "badge": "LOCAL", "is_paid": False, "is_local": True, "speed_rank": 90, "quality_rank": 84, "recommended": False},
    "vits_vi": {"billing": "local", "badge": "LOCAL", "is_paid": False, "is_local": True, "speed_rank": 88, "quality_rank": 80, "recommended": False},
}

ASR_PROVIDER_CATALOG: tuple[dict[str, Any], ...] = (
    {"id": "qwen3_asr_1.7b", "name": "Qwen3-ASR 1.7B", "kind": "local", "vram_gb": 4.0, "diarization": False, "languages": "Đa ngôn ngữ + Việt/Trung", "cost": "Local (0 đ)"},
    {"id": "qwen3_asr_0.6b", "name": "Qwen3-ASR 0.6B", "kind": "local", "vram_gb": 2.0, "diarization": False, "languages": "Đa ngôn ngữ nhẹ", "cost": "Local (0 đ)"},
    {"id": "faster_whisper_large_v3", "name": "Faster-Whisper Large-v3", "kind": "local", "vram_gb": 4.5, "diarization": False, "languages": "99 ngôn ngữ (chuẩn nhất)", "cost": "Local (0 đ)"},
    {"id": "faster_whisper_turbo", "name": "Faster-Whisper Large-v3 Turbo", "kind": "local", "vram_gb": 3.0, "diarization": False, "languages": "99 ngôn ngữ (rất nhanh)", "cost": "Local (0 đ)"},
    {"id": "faster_whisper_medium", "name": "Faster-Whisper Medium", "kind": "local", "vram_gb": 2.5, "diarization": False, "languages": "99 ngôn ngữ", "cost": "Local (0 đ)"},
    {"id": "faster_whisper_small", "name": "Faster-Whisper Small", "kind": "local", "vram_gb": 1.2, "diarization": False, "languages": "99 ngôn ngữ (nhẹ CPU)", "cost": "Local (0 đ)"},
    {"id": "funasr_paraformer_zh", "name": "FunASR Paraformer-ZH", "kind": "local", "vram_gb": 1.8, "diarization": False, "languages": "Chuyên tiếng Trung", "cost": "Local (0 đ)"},
    {"id": "whisperx", "name": "WhisperX (Word Timestamp)", "kind": "local", "vram_gb": 4.5, "diarization": True, "languages": "Đa ngôn ngữ + căn từ", "cost": "Local (0 đ)"},
    {"id": "silero_vad", "name": "Silero VAD", "kind": "local", "vram_gb": 0.2, "diarization": False, "languages": "Lọc khoảng lặng chính xác", "cost": "Local (0 đ)"},
    {"id": "pyannote_community_1", "name": "Pyannote Community-1", "kind": "local", "vram_gb": 1.5, "diarization": True, "languages": "Phân biệt nhiều người nói", "cost": "Local (0 đ)"},
    {"id": "groq_whisper", "name": "Groq Whisper API", "kind": "online", "vram_gb": 0.0, "diarization": False, "languages": "Đa ngôn ngữ siêu nhanh", "cost": "Free tier / Theo phút"},
    {"id": "openai_stt", "name": "OpenAI Speech-to-Text API", "kind": "online", "vram_gb": 0.0, "diarization": False, "languages": "Đa ngôn ngữ", "cost": "Trả phí theo phút"},
    {"id": "google_cloud_stt", "name": "Google Cloud Speech-to-Text", "kind": "online", "vram_gb": 0.0, "diarization": True, "languages": "Đa ngôn ngữ", "cost": "Free tier / Trả phí"},
    {"id": "azure_speech_stt", "name": "Azure AI Speech STT", "kind": "online", "vram_gb": 0.0, "diarization": True, "languages": "Đa ngôn ngữ + Việt", "cost": "Free tier / Trả phí"},
)

# 6 gói dịch vụ phân biệt rõ Bản quyền phần mềm vs Hạn mức dịch vụ AI Cloud
LICENSE_AI_POLICIES: dict[str, dict[str, Any]] = {
    "free": {"allow_local": True, "allow_cloud_byok": True, "allow_demo98_cloud": False, "translate_chars_limit": 0, "tts_chars_limit": 0, "asr_min_limit": 0, "max_parallel": 1, "max_devices": 1, "monthly_cost_cap_usd": 0.0},
    "basic": {"allow_local": True, "allow_cloud_byok": True, "allow_demo98_cloud": True, "translate_chars_limit": 200_000, "tts_chars_limit": 50_000, "asr_min_limit": 60, "max_parallel": 1, "max_devices": 1, "monthly_cost_cap_usd": 5.0},
    "standard": {"allow_local": True, "allow_cloud_byok": True, "allow_demo98_cloud": True, "translate_chars_limit": 1_000_000, "tts_chars_limit": 250_000, "asr_min_limit": 300, "max_parallel": 2, "max_devices": 2, "monthly_cost_cap_usd": 15.0},
    "pro": {"allow_local": True, "allow_cloud_byok": True, "allow_demo98_cloud": True, "translate_chars_limit": 5_000_000, "tts_chars_limit": 1_000_000, "asr_min_limit": 1200, "max_parallel": 3, "max_devices": 3, "monthly_cost_cap_usd": 40.0},
    "premium": {"allow_local": True, "allow_cloud_byok": True, "allow_demo98_cloud": True, "translate_chars_limit": 15_000_000, "tts_chars_limit": 3_000_000, "asr_min_limit": 3600, "max_parallel": 4, "max_devices": 5, "monthly_cost_cap_usd": 100.0},
    "lifetime": {"allow_local": True, "allow_cloud_byok": True, "allow_demo98_cloud": False, "translate_chars_limit": 0, "tts_chars_limit": 0, "asr_min_limit": 0, "max_parallel": 4, "max_devices": 3, "monthly_cost_cap_usd": 0.0, "note": "Bản quyền phần mềm trọn đời tách riêng khỏi hạn mức API trả phí."},
}


# ==============================================================================
# 03. QUOTA & COST MANAGER (AI USAGE LEDGER + CẢNH BÁO 50/80/90/100%)
# ==============================================================================
@dataclass
class ProviderUsageRecord:
    provider_id: str
    plan_label: str = "BYOK"
    model: str = ""
    remaining_quota: str = "Chưa xác định"
    tokens_in: int = 0
    tokens_out: int = 0
    tts_chars: int = 0
    asr_minutes: float = 0.0
    requests: int = 0
    estimated_cost_usd: float | None = None
    recorded_cost_usd: float = 0.0
    updated_at: str = ""


@dataclass
class BudgetLimits:
    per_video_usd: float = 0.0
    per_day_usd: float = 0.0
    per_month_usd: float = 0.0
    per_provider_usd: dict[str, float] = field(default_factory=dict)


class AIUsageLedger:
    """Theo dõi mức sử dụng & ngân sách thực tế từng nhà cung cấp (lưu data/ai_usage_ledger.json)."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path or (Path("data") / "ai_usage_ledger.json"))
        self._lock = threading.Lock()
        self.records: dict[str, ProviderUsageRecord] = {}
        self.limits = BudgetLimits()
        self.reload()

    def reload(self) -> None:
        with self._lock:
            if self.path.is_file():
                try:
                    raw = json.loads(self.path.read_text(encoding="utf-8"))
                    self.records = {
                        k: ProviderUsageRecord(**v)
                        for k, v in (raw.get("records") or {}).items()
                        if isinstance(v, dict)
                    }
                    lim = raw.get("limits") or {}
                    self.limits = BudgetLimits(
                        per_video_usd=float(lim.get("per_video_usd", 0.0)),
                        per_day_usd=float(lim.get("per_day_usd", 0.0)),
                        per_month_usd=float(lim.get("per_month_usd", 0.0)),
                        per_provider_usd={str(k): float(v) for k, v in (lim.get("per_provider_usd") or {}).items()},
                    )
                    return
                except Exception:
                    pass
            self.records = {}
            self.limits = BudgetLimits()

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "records": {k: asdict(v) for k, v in self.records.items()},
                "limits": asdict(self.limits),
            }
            self.path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def record_usage(
        self,
        provider_id: str,
        *,
        model: str = "",
        tokens_in: int = 0,
        tokens_out: int = 0,
        tts_chars: int = 0,
        asr_minutes: float = 0.0,
        cost_usd: float | None = None,
        remaining_quota: str | None = None,
    ) -> ProviderUsageRecord:
        with self._lock:
            rec = self.records.get(provider_id) or ProviderUsageRecord(provider_id=provider_id)
            if model:
                rec.model = model
            rec.tokens_in += max(0, int(tokens_in))
            rec.tokens_out += max(0, int(tokens_out))
            rec.tts_chars += max(0, int(tts_chars))
            rec.asr_minutes = round(rec.asr_minutes + max(0.0, float(asr_minutes)), 3)
            rec.requests += 1
            if cost_usd is not None:
                rec.recorded_cost_usd = round(rec.recorded_cost_usd + max(0.0, float(cost_usd)), 6)
            if remaining_quota is not None:
                rec.remaining_quota = remaining_quota
            rec.updated_at = datetime.now(timezone.utc).isoformat()
            self.records[provider_id] = rec
        self.save()
        return rec

    def total_recorded_cost_usd(self) -> float:
        with self._lock:
            return round(sum(r.recorded_cost_usd for r in self.records.values()), 6)

    def check_budget_for_paid_task(self, provider_id: str, projected_cost_usd: float = 0.01) -> dict[str, Any]:
        """Kiểm tra ngân sách + cảnh báo ngưỡng 50/80/90/100%. Chặn tác vụ trả phí nếu vượt ngân sách."""
        total = self.total_recorded_cost_usd()
        cap = self.limits.per_month_usd or self.limits.per_day_usd
        prov_cap = self.limits.per_provider_usd.get(provider_id, 0.0)
        eff_cap = min(x for x in (cap, prov_cap) if x > 0) if any(x > 0 for x in (cap, prov_cap)) else 0.0

        if eff_cap <= 0.0:
            return {
                "allowed": False,
                "threshold": 100,
                "reason": "Ngân sách trả phí hiện đang là 0 USD. Đề xuất chuyển sang nguồn Miễn phí hoặc Local Offline, hoặc chủ động tăng ngân sách.",
                "suggested_fallback": ["google_translate", "ollama", "piper"],
            }
        ratio = (total + max(0.0, projected_cost_usd)) / eff_cap
        if ratio > 1.0:
            return {
                "allowed": False,
                "threshold": 100,
                "reason": f"Đã vượt ngân sách ({total:.3f}/{eff_cap:.2f} USD). Đã lưu checkpoint — đề xuất chuyển sang Miễn phí hoặc Local Offline.",
                "suggested_fallback": ["google_translate", "ollama", "piper"],
            }
        warn = 90 if ratio >= 0.90 else (80 if ratio >= 0.80 else (50 if ratio >= 0.50 else 0))
        return {"allowed": True, "threshold": warn, "ratio": round(ratio, 3), "reason": "Trong ngân sách cho phép."}


# ==============================================================================
# 04. HTTP RESILIENCE (BACKOFF + JITTER · CIRCUIT BREAKER · DEDUPLICATION)
# ==============================================================================
class HttpResilienceManager:
    """Điều phối độ bền kết nối Online: timeout 10s/120s, max retry 3, circuit breaker, chống gửi trùng."""

    CONNECT_TIMEOUT_SEC = 10.0
    READ_TIMEOUT_SEC = 120.0
    MAX_RETRIES = 3
    CONCURRENT_TRANSLATION = 2
    CONCURRENT_TTS = 2
    CONCURRENT_GPU_WORKER = 1

    def __init__(self) -> None:
        self._failures: dict[str, int] = {}
        self._open_until: dict[str, float] = {}
        self._inflight: set[str] = set()
        self._lock = threading.Lock()

    def is_circuit_open(self, provider_id: str) -> bool:
        with self._lock:
            return time.monotonic() < self._open_until.get(provider_id, 0.0)

    def record_success(self, provider_id: str) -> None:
        with self._lock:
            self._failures[provider_id] = 0
            self._open_until.pop(provider_id, None)

    def record_failure(self, provider_id: str, cooldown_sec: float = 45.0) -> None:
        with self._lock:
            n = self._failures.get(provider_id, 0) + 1
            self._failures[provider_id] = n
            if n >= 3:
                self._open_until[provider_id] = time.monotonic() + cooldown_sec

    def compute_backoff_sec(self, attempt: int, retry_after_header: str | None = None) -> float:
        if retry_after_header and retry_after_header.strip().isdigit():
            return min(60.0, float(retry_after_header.strip()))
        base = min(30.0, 1.2 * (2 ** max(0, attempt)))
        return round(base + random.uniform(0.1, 0.6), 2)

    def acquire_dedup_key(self, payload_signature: str) -> bool:
        digest = hashlib.sha1(payload_signature.encode("utf-8", errors="ignore")).hexdigest()
        with self._lock:
            if digest in self._inflight:
                return False
            self._inflight.add(digest)
            return True

    def release_dedup_key(self, payload_signature: str) -> None:
        digest = hashlib.sha1(payload_signature.encode("utf-8", errors="ignore")).hexdigest()
        with self._lock:
            self._inflight.discard(digest)

    @staticmethod
    def classify_http_error(status_code: int) -> tuple[str, bool]:
        """Trả về (hướng dẫn xử lý tiếng Việt, có_nên_retry_hay_không)."""
        if status_code == 400:
            return "Lỗi tham số yêu cầu (HTTP 400) — kiểm tra dữ liệu đầu vào.", False
        if status_code == 401:
            return "API Key không hợp lệ hoặc đã hết hạn (HTTP 401).", False
        if status_code == 403:
            return "Không đủ quyền truy cập model hoặc dự án (HTTP 403).", False
        if status_code == 404:
            return "Endpoint hoặc tên model không tồn tại / đã ngừng hỗ trợ (HTTP 404).", False
        if status_code == 429:
            return "Vượt giới hạn tốc độ / hạn mức (HTTP 429) — chờ Retry-After.", True
        if 500 <= status_code < 600:
            return f"Lỗi máy chủ nhà cung cấp (HTTP {status_code}) — thử lại có giới hạn.", True
        return f"Lỗi HTTP {status_code}.", False


# ==============================================================================
# 05. SMART MODEL ROUTER & FALLBACK MANAGER (10 TIÊU CHÍ + BẢO VỆ GIỌNG TTS)
# ==============================================================================
@dataclass
class RouteRequest:
    task: str  # "translate" | "tts" | "asr" | "ocr"
    source_lang: str = "auto"
    target_lang: str = "vi"
    preset_id: str = "balanced"
    source_mode: str = "auto"
    allow_paid: bool = False
    privacy_local_only: bool = False
    available_vram_gb: float = 4.0
    preferred_provider_id: str = ""
    current_tts_voice_id: str = ""


@dataclass
class RouteDecision:
    selected_provider_id: str
    selected_model: str
    reason: str
    fallback_chain: list[str] = field(default_factory=list)
    requires_user_confirmation: bool = False
    user_prompt: str = ""


class AIProviderCenter:
    """
    Hệ thống điều phối AI tập trung của Demo98 VietSub.
    Hợp nhất ProviderRegistry, Smart ModelRouter, Quota/Cost Ledger, FallbackManager,
    AutoConnect 1 chạm, Kiểm tra toàn bộ kết nối & Demo98 AI Cloud (BYOK vs Cloud).
    """

    def __init__(
        self,
        registry: ProviderRegistry,
        *,
        usage_ledger_path: Path | None = None,
        root_dir: Path | None = None,
    ) -> None:
        self.registry = registry
        self.root_dir = Path(root_dir or Path.cwd())
        self.usage_ledger = AIUsageLedger(usage_ledger_path)
        self.resilience = HttpResilienceManager()
        self._last_health: dict[str, dict[str, Any]] = {}

    # ------------------------------------------------------------------
    # TRẠNG THÁI DEMO98 AI CLOUD (TRUNG THỰC — KHÔNG BÁO GIẢ)
    # ------------------------------------------------------------------
    def get_demo98_cloud_status(self) -> dict[str, Any]:
        endpoint = str(self.registry.config.get("demo98_cloud.endpoint", "") or "").strip()
        if not endpoint:
            return {
                "status": "NOT CONFIGURED",
                "connected": False,
                "message": "Chưa triển khai/cấu hình máy chủ trung gian Demo98 AI Cloud. Bạn có thể dùng ngay API cá nhân (BYOK) hoặc model Local Offline.",
            }
        return {
            "status": "READY",
            "connected": False,
            "endpoint": endpoint,
            "message": f"Đã cấu hình endpoint {endpoint} — cần đăng nhập tài khoản bản quyền để xác thực hạn mức.",
        }

    # ------------------------------------------------------------------
    # SMART MODEL ROUTER (10 TIÊU CHÍ + CHẶN FREE->PAID & LOCAL->CLOUD)
    # ------------------------------------------------------------------
    def select_provider(
        self,
        req: RouteRequest,
        *,
        connected_ids: set[str] | None = None,
        available_local_ids: set[str] | None = None,
    ) -> RouteDecision:
        preset = CUSTOMER_AI_PRESETS.get(req.preset_id, CUSTOMER_AI_PRESETS["balanced"])
        eff_mode = req.source_mode or preset.source_mode
        privacy_local = bool(req.privacy_local_only or eff_mode == "local_offline" or preset.privacy_local_only)
        allow_paid = bool(req.allow_paid and eff_mode != "free_online" and not privacy_local)

        if req.task == "translate":
            base_chain = list(preset.translate_chain)
        elif req.task == "tts":
            base_chain = list(preset.tts_chain)
        elif req.task == "asr":
            base_chain = list(preset.asr_chain)
        else:
            base_chain = list(preset.ocr_chain)

        if req.preferred_provider_id and req.preferred_provider_id not in base_chain:
            base_chain.insert(0, req.preferred_provider_id)

        eligible: list[str] = []
        for pid in base_chain:
            meta = PROVIDER_BILLING_META.get(pid, {"is_paid": False, "is_local": pid.startswith(("faster_whisper", "qwen3_asr", "paddleocr", "piper", "vieneu", "kokoro", "ollama", "llama_cpp"))})
            is_local = bool(meta.get("is_local", False))
            is_paid = bool(meta.get("is_paid", False))

            # 1. Chính sách riêng tư: KHÔNG tự chuyển Local -> Cloud
            if privacy_local and not is_local:
                continue
            # 2. Chính sách ngân sách: KHÔNG tự chuyển Free -> Paid
            if is_paid and not allow_paid:
                continue
            if is_paid:
                bud = self.usage_ledger.check_budget_for_paid_task(pid)
                if not bud["allowed"]:
                    continue
            # 3. Kiểm tra tài nguyên VRAM cho ASR Local
            if req.task == "asr" and is_local:
                asr_info = next((a for a in ASR_PROVIDER_CATALOG if a["id"] == pid), None)
                if asr_info and float(asr_info.get("vram_gb", 0.0)) > max(1.5, req.available_vram_gb + 0.5):
                    continue
            # 4. Kiểm tra Circuit Breaker
            if self.resilience.is_circuit_open(pid):
                continue
            # 5. Kiểm tra khả dụng thực tế nếu caller truyền tập kết nối
            if connected_ids is not None and not is_local and pid not in connected_ids:
                continue
            if available_local_ids is not None and is_local and pid not in available_local_ids:
                continue
            eligible.append(pid)

        if not eligible:
            fallback_hint = "ollama / piper (Local Offline)" if privacy_local else "google_translate / piper (Miễn phí)"
            return RouteDecision(
                selected_provider_id="",
                selected_model="",
                reason=f"Không có nhà cung cấp nào đáp ứng chính sách hiện tại. Đề xuất thiết lập {fallback_hint}.",
                fallback_chain=[],
                requires_user_confirmation=True,
                user_prompt="Không tìm thấy nguồn khả dụng theo giới hạn ngân sách/riêng tư hiện tại.",
            )

        chosen = eligible[0]
        return RouteDecision(
            selected_provider_id=chosen,
            selected_model="",
            reason=f"Đã chọn '{chosen}' theo mục tiêu {preset.name} (riêng tư Local={privacy_local}, cho phép trả phí={allow_paid}).",
            fallback_chain=eligible[1:],
        )

    def resolve_tts_fallback(
        self,
        failed_provider_id: str,
        current_voice_id: str,
        req: RouteRequest,
        *,
        equivalent_voices_map: dict[str, str] | None = None,
    ) -> RouteDecision:
        """Khi nguồn TTS lỗi giữa video: KHÔNG tự ý đổi giọng khác; tạm dừng hỏi người dùng nếu không có giọng tương đương."""
        decision = self.select_provider(req)
        next_candidates = [p for p in ([decision.selected_provider_id] + decision.fallback_chain) if p and p != failed_provider_id]
        eq_map = equivalent_voices_map or {}
        for cand in next_candidates:
            if cand in eq_map and eq_map[cand]:
                return RouteDecision(
                    selected_provider_id=cand,
                    selected_model=eq_map[cand],
                    reason=f"Chuyển dự phòng TTS sang '{cand}' với giọng tương đương '{eq_map[cand]}'.",
                    fallback_chain=[c for c in next_candidates if c != cand],
                    requires_user_confirmation=False,
                )
        return RouteDecision(
            selected_provider_id="",
            selected_model="",
            reason=f"Nguồn TTS '{failed_provider_id}' (giọng '{current_voice_id}') bị gián đoạn và không có giọng tương đương. Tạm dừng để bảo vệ đồng nhất giọng nhân vật.",
            fallback_chain=next_candidates,
            requires_user_confirmation=True,
            user_prompt=f"Nguồn TTS '{failed_provider_id}' đang lỗi. Không tự đổi giọng giữa video — vui lòng chọn giọng thay thế trong: {', '.join(next_candidates) or 'Local TTS'}.",
        )

    # ------------------------------------------------------------------
    # KIỂM TRA INTERNET & KIỂM TRA TẤT CẢ KẾT NỐI (9 TRẠNG THÁI TRUNG THỰC)
    # ------------------------------------------------------------------
    @staticmethod
    def check_internet(timeout_sec: float = 2.0) -> bool:
        for host, port in (("1.1.1.1", 443), ("8.8.8.8", 53)):
            try:
                with socket.create_connection((host, port), timeout=timeout_sec):
                    return True
            except OSError:
                continue
        return False

    def check_single_provider_status(self, spec: ProviderSpec, *, online_ok: bool = True, active_probe: bool = False) -> dict[str, Any]:
        """Trả trạng thái thực tế theo đúng 9 nhãn chuẩn — KHÔNG giả lập, 1 lỗi không ảnh hưởng provider khác."""
        meta = PROVIDER_BILLING_META.get(spec.id, {"badge": "API", "is_paid": False, "is_local": spec.auth_type == "local"})
        if not spec.implemented:
            return {"id": spec.id, "status": "NOT CONFIGURED", "models_count": 0, "latency_ms": None, "message": "Chờ đường dẫn model / chưa kích hoạt.", "badge": meta["badge"]}

        if spec.auth_type == "api_key":
            try:
                has_key = bool(self.registry.secrets and self.registry.secrets.has_secret(spec.id, field="api_key"))
            except Exception:
                has_key = False
            if not has_key:
                return {"id": spec.id, "status": "NEED API KEY", "models_count": 0, "latency_ms": None, "message": "Chưa nhập API Key.", "badge": "SETUP REQUIRED"}
            if not online_ok:
                return {"id": spec.id, "status": "UNAVAILABLE", "models_count": 0, "latency_ms": None, "message": "Không có kết nối Internet.", "badge": "OFFLINE"}
            if not active_probe:
                return {"id": spec.id, "status": "READY", "models_count": 0, "latency_ms": None, "message": "Đã lưu API Key (chưa chạy kiểm thử mạng).", "badge": meta["badge"]}
        elif spec.auth_type == "browser_session":
            if not online_ok:
                return {"id": spec.id, "status": "UNAVAILABLE", "models_count": 0, "latency_ms": None, "message": "Không có Internet.", "badge": "OFFLINE"}
            if not active_probe:
                return {"id": spec.id, "status": "NEED LOGIN", "models_count": 0, "latency_ms": None, "message": "Cần kiểm tra phiên đăng nhập.", "badge": "SETUP REQUIRED"}
        elif spec.auth_type == "local":
            if not active_probe:
                return {"id": spec.id, "status": "READY", "models_count": 0, "latency_ms": None, "message": "Chạy cục bộ trên máy (bấm Kiểm tra để xác minh dịch vụ Local).", "badge": "LOCAL"}
        elif spec.auth_type == "none":
            if not online_ok and not meta.get("is_local", False) and not spec.id.startswith("mock_"):
                return {"id": spec.id, "status": "UNAVAILABLE", "models_count": 0, "latency_ms": None, "message": "Cần Internet.", "badge": "OFFLINE"}
            if not active_probe:
                return {"id": spec.id, "status": "READY", "models_count": 0, "latency_ms": None, "message": "Sẵn sàng (không cần API Key).", "badge": meta["badge"]}

        # Kiểm thử thực tế tới adapter
        try:
            adapter = self.registry.get_translate_provider(spec.id) if spec.kind == "translate" else self.registry.get_tts_provider(spec.id)
            res = adapter.check_connection()
            m_count = 0
            if res.ok:
                try:
                    m_count = len(adapter.list_models()) if spec.kind == "translate" else len(adapter.list_voices())
                except Exception:
                    m_count = 0
                st_code = "CONNECTED"
                self.resilience.record_success(spec.id)
            else:
                low_msg = (res.message or "").lower()
                if "429" in low_msg or "hạn mức" in low_msg or "quota" in low_msg:
                    st_code = "QUOTA EXCEEDED"
                elif "đăng nhập" in low_msg or "login" in low_msg:
                    st_code = "NEED LOGIN"
                elif "api key" in low_msg or "chưa nhập" in low_msg:
                    st_code = "NEED API KEY"
                elif res.status == ConnectionStatus.DISCONNECTED:
                    st_code = "NOT CONFIGURED"
                else:
                    st_code = "ERROR"
                self.resilience.record_failure(spec.id)
            return {
                "id": spec.id,
                "status": st_code,
                "models_count": m_count,
                "latency_ms": res.latency_ms,
                "message": res.message,
                "badge": "CONNECTED" if st_code == "CONNECTED" else meta["badge"],
            }
        except Exception as exc:
            return {"id": spec.id, "status": "ERROR", "models_count": 0, "latency_ms": None, "message": str(exc), "badge": meta["badge"]}

    def run_full_system_check(self, *, active_probe: bool = True) -> dict[str, Any]:
        """Kiểm tra riêng từng provider (Dịch & TTS) + Internet + Local models + Demo98 Cloud."""
        online_ok = self.check_internet()
        results: dict[str, dict[str, Any]] = {}
        for kind in ("translate", "tts"):
            for spec in self.registry.list_specs(kind):
                if spec.id.startswith("mock_"):
                    continue
                results[spec.id] = self.check_single_provider_status(spec, online_ok=online_ok, active_probe=active_probe)
        self._last_health = results
        connected_cnt = sum(1 for r in results.values() if r["status"] in ("CONNECTED", "READY"))
        return {
            "internet_ok": online_ok,
            "providers": results,
            "connected_count": connected_cnt,
            "total_count": len(results),
            "demo98_cloud": self.get_demo98_cloud_status(),
        }

    def run_one_click_auto_connect(self) -> dict[str, Any]:
        """Nút 'KẾT NỐI AI TỰ ĐỘNG': kiểm tra Internet, API đã lưu, Local models, đề xuất cấu hình tối ưu."""
        report = self.run_full_system_check(active_probe=True)
        connected_ids = {pid for pid, r in report["providers"].items() if r["status"] in ("CONNECTED", "READY")}
        if not report["internet_ok"]:
            recommended_preset = "offline"
            note = "Không có kết nối Internet — đề xuất chuyển sang Preset OFFLINE (chạy hoàn toàn trên máy)."
        elif any(p in connected_ids for p in ("gemini", "groq", "openai", "anthropic", "deepseek")):
            recommended_preset = "balanced"
            note = "Đã phát hiện API sẵn sàng — đề xuất Preset BALANCED (Hybrid: tách sub Local + dịch Cloud)."
        else:
            recommended_preset = "free"
            note = "Chưa có API Key cá nhân — đề xuất Preset FREE (Google Translate + Piper/Edge-TTS + Whisper Local)."
        self.registry.config.set("ai_center.recommended_preset", recommended_preset, save=True)
        report["recommended_preset"] = recommended_preset
        report["recommendation_note"] = note
        return report
