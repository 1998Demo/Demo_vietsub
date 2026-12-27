# DM Tun VN — Quy Trình Phát Hành Chính Thức (Always-On Release Policy)

Kể từ thời điểm này, **MỌI yêu cầu chỉnh sửa, sửa lỗi, bổ sung chức năng hoặc nâng cấp giao diện** của dự án **DM Tun VN** bắt buộc tuân thủ quy trình phát hành chuẩn sau mà **không cần người dùng nhắc lại**:

```
Chỉnh sửa mã nguồn
  → Kiểm tra lỗi (cú pháp, import, tài nguyên, không lộ API Key)
  → Kiểm thử chức năng (unit tests & kiểm thử thực tế)
  → Tăng số phiên bản (PATCH / MINOR / MAJOR trong version.json + changelog.txt)
  → Build bản phát hành vào thư mục tạm (PyInstaller → TunVN.exe)
  → Kiểm tra bản build (EXE, DLL, assets/fonts, assets/branding, bin/ffmpeg)
  → Đồng bộ & Commit Git (không commit API Key / file tạm / video cá nhân)
  → Push lên nhánh origin/main (KHÔNG force push)
  → Xác nhận remote main đã khớp Commit ID
  → Kiểm tra TunVN.exe có đang chạy không (không ép tắt tác vụ đang chạy)
  → Sao lưu dự phòng tạm bản TunVN cũ → Thay thế an toàn toàn bộ file ứng dụng trong duy nhất thư mục `TunVN`
  → Bảo toàn 100% dữ liệu cá nhân (`%USERPROFILE%\.dm_editor`, `models/`, dự án/video/SRT)
  → Tự động khôi phục (rollback) nếu phát hiện lỗi khi thay thế hoặc khởi động
  → Kiểm tra khởi động trực tiếp từ `TunVN\TunVN.exe`
  → Dọn thư mục tạm & Trả báo cáo hoàn thành đầy đủ.
```

## Lệnh phát hành tự động duy nhất
```powershell
.\release_tunvn.bat --bump patch -m "fix: mô tả ngắn gọn thay đổi"
# hoặc --bump minor (tính năng mới) / --bump major (kiến trúc lớn)
```

## Quy tắc bất biến
1. **Duy nhất 1 thư mục phát hành**: `D:\Demo98_Vietsub\TunVN` và **duy nhất 1 tệp thực thi**: `D:\Demo98_Vietsub\TunVN\TunVN.exe`. Cấm tạo `TunVN_New`, `TunVN_Final`, `TunVN_v3.x.x`…
2. **Bảo toàn dữ liệu người dùng 100%**: API Keys (DPAPI trong `%USERPROFILE%\.dm_editor`), cấu hình, presets, font cá nhân, `models/`, video & SRT của người dùng không bao giờ bị xóa hoặc ghi đè.
3. **Chỉ cập nhật `TunVN` sau khi `origin/main` đã nhận đúng Commit ID**. Nếu Push thất bại → giữ nguyên bản `TunVN` cũ.
4. **Không báo hoàn thành nếu chưa kiểm tra khởi động trực tiếp `TunVN\TunVN.exe`**.

## Bản đồ mở nhanh các bảng điều khiển chính
- **Bóc phụ đề thủ công (STT)** (`stt_studio.ManualSTTDialog`): mở bằng cách **chuột phải vào clip Video trên Timeline → chọn `Bóc phụ đề (STT)...`** (`timeline_context.py:1536` → `stt_studio.open_manual_stt`).
- **Dịch phụ đề thủ công v2** (`translator_dialog_v2.ManualTranslatorDialog`): mở từ chuột phải phụ đề hoặc nút `Dịch toàn bộ N dòng` sau khi bóc STT.
- **Lồng tiếng phụ đề thủ công** (`voice_studio.AdvancedVoiceStudioDialog`): mở từ chuột phải phụ đề hoặc thanh công cụ TTS.
- **Che phụ đề gốc — DM Smart Blur** (`blur_panel.SmartBlurPanel`): mở từ nút `Blur` trên thanh công cụ bên trái hoặc nhấp chọn vùng `C1` trên Timeline/Player.
- **Phụ đề & Văn bản** (`subtitle_style_panel.LiveSubtitleStylePanel`): mở từ nút `Phụ đề` trên thanh công cụ bên trái hoặc nhấp trực tiếp vào phụ đề trên Player.
