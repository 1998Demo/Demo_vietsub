# FUNCTION_INVENTORY.md — Kiểm kê Chức năng & Phân loại Tối ưu

| Nhóm chức năng | File / Module chính | Vị trí giao diện | Trạng thái | Phân loại |
|---|---|---|---|---|
| Khởi động nhanh & Splash 620×360 | `app.py`, `core/single_instance.py` | Launcher | Đang dùng | `KEEP` |
| Quản lý cấu hình & Preset | `core/config_manager.py`, `config/defaults.json` | Cài đặt | Đã nâng cấp 3 chế độ + Preset | `OPTIMIZE` |
| Quản lý dự án & Cô lập Job | `core/database.py`, `core/project_isolation.py`, `core/job_manager.py` | Trang chủ / Dự án | Đang dùng | `KEEP` |
| Quy trình xử lý AI tự động | `core/auto_pipeline.py` | Nút Bắt đầu xử lý / Web Studio | Đã hợp nhất 5 công đoạn | `MERGE` |
| Bảng tiến trình 5 công đoạn | `ui/widgets/pipeline_progress_dialog.py` | Popup tiến trình chung | Đã thêm Elapsed/ETA/Copy/Pause | `OPTIMIZE` |
| Đồng bộ Timeline & Zoom | `core/timeline_controller.py`, `core/timeline_sync.py`, `ui/widgets/tracks_timeline.py` | Lồng tiếng / Review / Web Studio | Đã hợp nhất hệ tọa độ | `MERGE` |
| Tách phụ đề & Kiểm định Vocab | `core/video_stt.py`, `core/model_validator.py` | Tách phụ đề / Auto Pipeline | Đang dùng | `KEEP` |
| Dịch thuật (Gemini + Offline) | `core/translate_pipeline.py`, `core/google_ai_manager.py`, `core/ai_auto_connect.py` | Dịch thuật / Cài đặt AI | Đã hợp nhất 5 quyền | `OPTIMIZE` |
| Nguồn tải Model thông minh | `core/auto_source_manager.py`, `ui/widgets/smart_model_source_panel.py` | Quản lý tài nguyên | Đã sửa crash Qt Thread | `OPTIMIZE` |
| Tách âm thanh AI (UVR/MDX/VR) | `core/uvr_engine.py`, `core/mdx_model_manager.py`, `core/vr_model_manager.py` | Lồng tiếng AI | Đang dùng | `KEEP` |
| Ghép & Xuất Video FFmpeg | `core/video_merger.py`, `core/video_export_service.py`, `core/hardsub_ass.py` | Ghép video / Xuất video | Đang dùng | `KEEP` |
| Tài khoản & Bản quyền Admin | `core/license_manager.py`, `ui/dialogs/account_license_dialog.py` | Cuối Sidebar / Admin | Đang dùng (bảo toàn DB) | `KEEP` |
| Web Studio (React + Zustand) | `core/web_studio_server.py`, `web_studio/src/*` | Nút Web Studio (Header) | Đã nâng cấp `lifespan` + `syncCore` | `OPTIMIZE` |
