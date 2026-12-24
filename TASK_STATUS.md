# TASK_STATUS.md — Tiến độ Nâng cấp Demo98 VietSub Pro

| Mã | Nhiệm vụ | Mức ưu tiên | Trạng thái | Ghi chú kiểm chứng |
|---|---|---|---|---|
| T01 | Full Project Audit (`PROJECT_AUDIT.md`, `FUNCTION_INVENTORY.md`, `REFACTOR_PLAN.md`, `UI_UX_AUDIT.md`) | P0 | PASS | Đã kiểm kê 201 file Python, đo thực tế import & 11.66 GB models |
| T02 | P0 Core Stability: Project Isolation, Whisper Vocab Validator, Audio/Video Sync, FFprobe Export Service (`core/video_export_service.py`) | P0 | PASS | Xuất MP4 thật bằng FFmpeg + hậu kiểm FFprobe (đủ hình/tiếng, lệch < 0.5s) |
| T03 | P1 Design System (Pro Dark `#0D1017/#3478F6`, Pro Light `#F3F5F9/#2563EB`) & 4 Workspace Presets (`core/workspace_layout.py`) | P1 | PASS | Đã kiểm thử chuyển theme Dark/Light & thích ứng viewport |
| T04 | P1 Home Dashboard (`ui/views/home_view.py`) & Video Downloader (`ui/views/video_download_view.py`) | P1 | PASS | Đã kích hoạt mục Trang chủ & Tải Video trên Sidebar, kết nối sang Lồng tiếng |
| T05 | P1 Account & Commercial License System (`core/license_manager.py`, `AccountCard`, `AccountLicenseDialog`, `001_licensing_schema.sql`) | P1 | PASS | Kiểm thử đủ 7 gói, đếm ngược, nhắc 24h/hết hạn, gia hạn, thu hồi, reset thiết bị |
| T06 | P2 Unified Top Toolbar, Export Video Dialog (6 presets) & Notification Center (`core/notification_center.py`) | P2 | PASS | Nút Bố cục (4 preset), Thông báo & Xuất video nổi bật trên Header |
| T07 | P3 End-to-End Testing (29/29 pytest PASS), Real Screenshots & Git Push | P3 | PASS | 29/29 kiểm thử đạt + chụp ảnh xác minh thực tế trên Windows |
