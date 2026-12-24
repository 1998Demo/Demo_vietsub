# REFACTOR_PLAN.md — Kế hoạch Tái cấu trúc Demo98 VietSub Pro

## Mục tiêu
Tái thiết kế giao diện & hợp nhất các module còn phân tán mà **không phá vỡ** 201 file mã nguồn, dữ liệu người dùng, model AI đã tải hay cấu hình NVIDIA/CUDA/FFmpeg đang chạy tốt.

## Các chặng triển khai
1. **P0 — Ổn định cốt lõi & Hậu kiểm Render (`core/video_export_service.py`):**
   - Chuẩn hóa lệnh FFmpeg xuất video (MP4 H.264 CRF 18, AAC 192kbps 48kHz, giữ nguyên FPS/độ phân giải nguồn, hỗ trợ NVENC/QSV/AMF/CPU fallback, KHÔNG dùng `-shortest` gây cắt mất nội dung).
   - Bắt buộc chạy hậu kiểm FFprobe sau khi xuất (`exists`, `has_video`, `has_audio`, `duration_delta <= 1.0s`, `decodable`).
2. **P1 — Design System Pro & Giao diện linh hoạt (`ui/theme.py`, `core/workspace_layout.py`, `ui/views/home_view.py`, `ui/views/video_download_view.py`):**
   - Thêm theme **Demo98 Pro Dark (`#0D1017`, Primary `#3478F6`, Accent `#22C7D9`)** và **Demo98 Pro Light (`#F3F5F9`, Primary `#2563EB`)** cùng tùy chọn đổi màu nhấn & tỷ lệ chữ.
   - Tạo **4 Workspace Presets** (*Cơ bản*, *Biên tập*, *Dịch thuật*, *Lồng tiếng*) lưu tự động vào cấu hình và tự thích ứng từ 1366×768 tới 4K.
   - Xây mới **Trang chủ (`HomeView`)** và **Tải Video (`VideoDownloadView`)** kết nối trực tiếp vào pipeline Dịch & Lồng tiếng.
3. **P1 — Hệ thống Tài khoản khách hàng & Bản quyền thương mại (`core/license_manager.py`, `ui/widgets/account_card.py`, `ui/dialogs/account_license_dialog.py`, `database/migrations/001_licensing_schema.sql`):**
   - Tách biệt hoàn toàn License Key phần mềm khỏi Gemini API Key.
   - Hỗ trợ 7 gói (3d, 7d, 30d, 90d, 180d, 365d, Vĩnh viễn), khóa thiết bị theo Machine Fingerprint, đếm ngược, cảnh báo hết hạn (7d/3d/24h/1h), Account Card cố định cuối Sidebar và màn hình Quản trị (tạo key hàng loạt, gia hạn, khóa/thu hồi, reset thiết bị).
4. **P2 — Thanh công cụ thống nhất, Cửa sổ Xuất video & Trung tâm thông báo (`ui/dialogs/export_video_dialog.py`, `core/notification_center.py`, `ui/main_window.py`):**
   - Thanh công cụ phía trên gọn gàng (Tên dự án, Trạng thái lưu, Workspace Preset, Thêm video, Lưu, Thông báo có badge, nút Xuất video nổi bật).
5. **P3 — Kiểm thử toàn diện, chụp ảnh xác minh thực tế & đẩy lên GitHub.**
