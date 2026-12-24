# FUNCTION_INVENTORY.md — Kiểm kê chức năng Demo98 VietSub Pro

| # | Tên chức năng | Vị trí UI | File xử lý chính | Trạng thái | Phân loại | Phương án tối ưu |
|---|---|---|---|---|---|---|
| 1 | Trang chủ (Home Dashboard) | Sidebar #1 (Mới) | `ui/views/home_view.py` | Chưa có | **REBUILD** | Xây dựng mới: Tạo dự án, Thêm video, Tải video, Dự án gần đây & Trạng thái hệ thống thật |
| 2 | Tải Video | Sidebar #2 | `ui/views/video_download_view.py` | Đang vô hiệu hóa | **REBUILD** | Kích hoạt đầy đủ: Dán link/nhiều link, kéo thả file, chọn chất lượng, hàng đợi, chuyển sang Lồng tiếng |
| 3 | Tách phụ đề (Whisper/OCR) | `ProjectsView` | `ui/views/projects_view.py`, `core/video_stt.py`, `core/model_validator.py` | Hoạt động tốt | **KEEP / OPTIMIZE** | Giữ nguyên Validator + AutoRepair vocabulary, kết nối trực tiếp vào Home & Export |
| 4 | Dịch SRT đa ngôn ngữ | `TranslateView` | `ui/views/translate_view.py`, `providers/translate/gemini.py` | Hoạt động tốt | **OPTIMIZE** | Giữ 2 cột đồng bộ, thêm khóa câu & giữ checkpoint khi lỗi 403 |
| 5 | Dịch & Lồng tiếng AI | `TTSView` | `ui/views/tts_view.py`, `core/dubbing.py`, `core/audio_engine.py` | Hoạt động tốt | **OPTIMIZE** | Giữ Project Isolation & Timeline sync, tích hợp Workspace Presets & Export Dialog |
| 6 | Review Phim AI & Video Editor | `ReviewView` | `ui/views/review_view.py` | Hoạt động tốt | **KEEP** | Giữ đầy đủ Text/Filter/Che Sub/Timeline |
| 7 | Ghép Video 2D | `VideoMergeView` | `ui/views/video_merge_view.py`, `core/video_merger.py` | Hoạt động tốt | **KEEP** | Giữ FFprobe deep check + VFR sync + NVENC |
| 8 | Quản lý AI & Tài nguyên | `ModelsView` | `ui/views/models_view.py`, `core/auto_model_center.py` | Hoạt động tốt | **OPTIMIZE** | Giữ Dashboard 4 thẻ + 1-click Auto Download + 5 gói đề xuất |
| 9 | Tài khoản Google & Gemini API | `SettingsView` | `core/google_ai_manager.py`, `ui/widgets/google_ai_settings_panel.py` | Hoạt động tốt | **KEEP** | Giữ OAuth 2.0 PKCE + 3-tier Key Priority + 12-Step Diagnostic |
| 10 | Tài khoản khách hàng & Bản quyền | Sidebar Footer + Dialog | `core/license_manager.py`, `ui/widgets/account_card.py`, `ui/dialogs/account_license_dialog.py` | Chưa có | **REBUILD** | Xây mới toàn diện: 7 gói, đếm ngược, ràng buộc thiết bị, Admin & Supabase SQL |
| 11 | Xuất Video chuẩn FFprobe | Top Toolbar | `ui/dialogs/export_video_dialog.py`, `core/video_export_service.py` | Phân tán | **MERGE / REBUILD** | Hợp nhất thành cửa sổ Xuất Video 6 preset + hậu kiểm FFprobe bắt buộc |
| 12 | Trung tâm Thông báo & Lỗi | Top Toolbar | `core/notification_center.py` | Chưa có | **REBUILD** | Thống nhất thông báo lỗi tiếng Việt có mã lỗi, nguyên nhân & nút Thử lại |
| 13 | Workspace Presets & Layout | Top Toolbar + Settings | `core/workspace_layout.py` | Chưa có | **REBUILD** | 4 preset (Cơ bản / Biên tập / Dịch thuật / Lồng tiếng) + lưu/khôi phục bố cục |
