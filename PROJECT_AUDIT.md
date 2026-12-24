# PROJECT_AUDIT.md — Demo98 VietSub (Full System Audit)

- **Ngày kiểm toán:** 2026-12-24
- **Git Backup Checkpoint:** tag `backup-pre-audit-20261224` (commit `594c003`)
- **Thư mục gốc:** `d:\Demo98_Vietsub`
- **Entry Point chính:** `app.py` → `launch_application()` → Splash 620×360 (`ui/widgets/splash_screen.py`) → `HVSubMainWindow` (`ui/main_window.py`)
- **Web Studio Entry Point:** `core/web_studio_server.py` (`WebStudioServer` FastAPI + WebSocket) phục vụ bundle `web_studio/dist` (React 18 + TypeScript + Zustand + Framer Motion + Lucide React)

## 1. Quy mô mã nguồn thực tế
| Khu vực | Số tệp | Ghi chú |
|---|---|---|
| `core/` | 49 tệp `.py` (+ subpackages) | Pipeline, Timeline, Auto Source, AI Connect, License, Audio/Video, Web Server |
| `ui/` | 47+ tệp `.py` | PySide6 Desktop Views, Widgets, Dialogs, Themes |
| `providers/` & `connectors/` | 38 tệp `.py` | Dịch thuật Online/Offline, TTS, Browser/OAuth |
| `tests/` | 55+ tệp `.py` | Unit tests, Integration tests, FFmpeg E2E tests |
| `web_studio/src/` | 8 tệp `.ts`/`.tsx` | React Web Studio + `syncCore.ts` + Zustand Store |
| **Tổng Python** | **225 tệp `.py`** | Python 3.11.9 (`.venv`) |

## 2. Sơ đồ liên kết kiến trúc thống nhất (Single Source of Truth)
```
[Launcher: app.py (305ms, 0 heavy AI imports)]
       │
       ├── ConfigManager (config/defaults.json + data/settings.json + Presets)
       ├── LicenseManager (data/licensing.db) & SecretStore (Windows Credential Manager)
       ├── HardwareProfile (NVIDIA RTX 5060 7.96GB VRAM · 15.76GB RAM)
       │
       ├── Desktop UI (PySide6 HVSubMainWindow) ◄──► Web Studio (FastAPI + WS :17898)
       │        │                                            │
       │        ▼                                            ▼
       │   TracksTimelineWidget ◄── TimelineController + timeline_sync.py ──► SyncedTimeline.tsx
       │        │                                            │
       │        ▼                                            ▼
       └── AutoPipelineOrchestrator (core/auto_pipeline.py — 5 công đoạn / 10 ensure_* steps)
                │
                ├── ProjectWorkspace (SHA-256 Fingerprint + Job ID cô lập)
                ├── VideoSRTExtractor (FFmpeg + Faster-Whisper + ModelValidator)
                ├── TranslatePipeline (Gemini API / Ollama / HuggingFace Offline)
                ├── SmartDubbingEngine + AudioEngine (TTS + RMS/Peak + Absolute Timestamp Sync)
                └── DubExporter (FFmpeg NVENC/x264 + libass HardSub + FFprobe Verify)
```

## 3. Các vấn đề cốt lõi đã phát hiện & xử lý
1. **Lỗi "Chưa có dữ liệu" khi xử lý video mới:** Đã hợp nhất vào `AutoPipelineOrchestrator` — tự động chạy công đoạn còn thiếu, bỏ qua công đoạn đã hợp lệ.
2. **Lỗi văng native Qt khi tải/kiểm tra nguồn model:** Đã thay `QThread` + closure không receiver bằng daemon thread + `Qt.ConnectionType.QueuedConnection` trên Main Thread.
3. **Lỗi phụ đề/giọng vượt thời lượng video & lệch Zoom:** Đã tích hợp `core/timeline_sync.py` + `web_studio/src/core/syncCore.ts` (sai số `< 0.000001 px`), vạch ranh giới cuối video và kiểm định `audit_timeline_sync()`.
4. **Cấu hình mặc định rời rạc & cảnh báo FastAPI deprecated:** Đã chuẩn hóa `config/defaults.json` (3 chế độ hiệu suất + Export/Import Preset) và chuyển FastAPI sang `lifespan` (0 warnings).
