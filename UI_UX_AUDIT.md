# UI_UX_AUDIT.md — Đánh giá & Nâng cấp UI/UX Demo98 VietSub Pro

## Điểm mạnh hiện có (Giữ lại)
- Hệ thống Icon Vector 2D đồng bộ (`ui/icons.py`), không dùng emoji thay icon.
- Dashboard Trung tâm Tài nguyên 4 thẻ sống động + 1-click Download Manager Drawer.
- Bảng Dịch SRT 2 cột đồng bộ + Undo/Redo.
- Splash Screen nền đặc 60 FPS không trong suốt xuyên Desktop.

## Điểm yếu cần khắc phục ngay trong đợt nâng cấp này
1. **Thiếu điểm khởi đầu trực quan (Trang chủ):** Người dùng mới mở app vào thẳng bảng dự án kỹ thuật → **Giải pháp:** Thêm `HomeView` gọn sạch với 4 nút tác vụ chính, danh sách dự án gần đây có nút *Tiếp tục*, và dải trạng thái hệ thống thật.
2. **Thanh Header phía trên quá nhiều nút trùng lặp với Sidebar:** Header có 8 nút pill lặp lại Lịch sử/Tài nguyên/Cấu hình chung → **Giải pháp:** Tinh gọn thành thanh công cụ chuẩn biên tập: `[Tên dự án · Đã lưu] | [Preset bố cục] | [+ Thêm video] [Lưu] [Thông báo] [Xuất video]`.
3. **Thiếu Account Card & Bản quyền ở chân Sidebar:** Người dùng không thấy thông tin tài khoản, gói bản quyền hay thời hạn còn lại → **Giải pháp:** Gắn `AccountCard` cố định ở đáy `HVSubSidebar` với Avatar, tên, gói, key che, đếm ngược, thanh tiến trình và nút *Gia hạn*.
4. **Thiếu Theme Pro Dark (Xanh công nghệ `#3478F6`) & Pro Light (`#F3F5F9`):** Bổ sung vào `ThemeManager` để người dùng chuyển đổi mượt giữa 4 theme (*Demo98 Pro Dark*, *Demo98 Black & Red*, *Black Orange*, *Pro Light*).
5. **Thiếu Workspace Presets & Cửa sổ Xuất video tập trung:** Bổ sung 4 Preset bố cục và `ExportVideoDialog` tối giản + hậu kiểm FFprobe.
