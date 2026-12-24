# PROJECT_AUDIT.md — Demo98 VietSub Pro

Ngày kiểm toán: 2026-12-24  
Thư mục gốc: `d:\Demo98_Vietsub`

## 1. Kiến trúc hiện tại
- **Ngôn ngữ & Runtime:** Python 3.11.9 (`.venv`), PySide6 (Qt6 Fusion Dark/Light), SQLite (`core/database.py`), FFmpeg/FFprobe, ONNX Runtime, Faster-Whisper / CTranslate2, httpx.
- **Quy mô mã nguồn:** 201 tệp Python (`core/`: 63, `ui/`: 47, `providers/`: 28, `connectors/`: 10, `tests/`: 51, `app.py`, `download_all_models.py`).
- **Entry point:** `app.py` → `ui/main_window.py:run_app()` → `Demo98PixelSplashScreen` (hoặc `SafeSimpleSplashScreen` với `--safe-mode`) → `HVSubMainWindow`.
- **Phần cứng kiểm thử thực tế:** NVIDIA GeForce RTX 5060 (8151 MiB VRAM, Driver 610.88, `h264_nvenc` / `hevc_nvenc` hoạt động), FFmpeg sẵn sàng, dung lượng thư mục `models/` thực tế trên đĩa ~11.65 GB.

## 2. Đường đi dữ liệu hiện tại
```
Video / URL / SRT
  → ProjectWorkspace (SHA-256 Fingerprint + Job ID riêng — core/project_isolation.py)
  → FFmpeg Audio Extract 16kHz + Optional UVR Audio Separation (core/uvr_engine.py, core/mdx_model_manager.py, core/vr_model_manager.py)
  → Faster-Whisper STT + ModelValidator/AutoRepair (core/video_stt.py, core/model_validator.py)
  → Speaker Diarization (core/speaker_diarizer.py)
  → Context-Aware Translation: Gemini API (OAuth 2.0 PKCE / API Key Manager — core/google_ai_manager.py) hoặc Ollama Offline
  → TTS Multi-Voice Synthesis + RMS/Peak Audio Validation (core/dubbing.py, core/audio_engine.py)
  → Timeline Absolute Timestamp Sync (merge_segments_to_timeline) + Audio Mixer
  → libass Unicode HardSub (core/hardsub_ass.py) + NVENC/x264 Render & FFprobe Verification
```

## 3. Các vấn đề tồn tại & Điểm cần tái thiết kế
1. **Điều hướng & Trang chủ:** Chưa có màn hình **Trang chủ (Home Dashboard)** tinh gọn cho người mới; thanh tiêu đề phía trên còn nhiều nút pill rời rạc thay vì thanh công cụ biên tập thống nhất (Tên dự án, Trạng thái lưu, Hoàn tác/Làm lại, Thêm video, Lưu, Thông báo, Xuất video).
2. **Design System & Tùy biến giao diện:** Đã có Dark Black–Red và Black–Orange nhưng chưa có bộ **Demo98 Pro Dark (`#0D1017` / `#3478F6` / `#22C7D9`)** & **Pro Light (`#F3F5F9` / `#2563EB`)**, chưa có **4 Workspace Presets** (*Cơ bản, Biên tập, Dịch thuật, Lồng tiếng*) và cơ chế lưu/khôi phục bố cục cá nhân theo độ phân giải.
3. **Tài khoản khách hàng & Bản quyền thương mại:** Chưa có hệ thống quản lý tài khoản khách hàng, 7 gói bản quyền (3d/7d/30d/90d/180d/365d/Vĩnh viễn), đếm ngược thời hạn, **Account Card** cố định cuối Sidebar, màn hình Đăng nhập/Kích hoạt/Quản trị và migration SQL Supabase.
4. **Cửa sổ Xuất video riêng & Trung tâm thông báo:** Chưa tách cửa sổ Xuất video tối giản (6 preset, mặc định MP4 H.264 CRF 18 AAC 192k 48kHz, kiểm tra hậu kỳ bằng FFprobe) và Trung tâm thông báo lỗi tiếng Việt có mã lỗi + hướng khắc phục.
5. **Tải video:** Mục *Tải Video* trên Sidebar đang bị vô hiệu hóa ("Đang phát triển") — cần kích hoạt thành module hoạt động thực tế.
