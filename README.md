# Hikari Studio — Dịch thuật & Lồng tiếng TTS

Ứng dụng desktop Windows (**Python 3.11, PySide6, Playwright, SQLite, FFmpeg**) cho quy trình **Dịch thuật** và **Lồng tiếng TTS**, tối ưu cho máy đích **Windows + GPU RTX 3050 (4 GB VRAM)**.

## Kiến trúc 4 lớp + Trình kết nối Chrome
- `ui/`: Giao diện tiếng Việt nền Tối / Sáng (Thanh bên: Dự án, Dịch, Lồng tiếng, Kết nối, Cài đặt; hộp thoại Cấu hình Giọng theo ID; thanh tác vụ nền hỗ trợ Tạm dừng / Chạy tiếp / Hủy).
- `core/`: Hàng đợi nền (`QThreadPool`), SQLite, parser `SRT/ASS/TXT` bảo toàn mốc thời gian & thứ tự dòng, pipeline dịch theo lô kèm ngữ cảnh + từ điển khóa + bảng xưng hô + kiểm tra lệch số dòng, pipeline TTS + cache theo `sha256` + khớp thời lượng FFmpeg + cảnh báo câu quá dài + xác nhận quyền clone giọng, `GPUManager` (khóa tối đa 1 model local trên GPU + chế độ CPU), lưu bí mật bằng **Windows Credential Manager (`keyring`)**.
- `providers/translate/` & `providers/tts/`: Các adapter độc lập khai báo động qua `config/providers.json` (thêm nguồn mới không sửa `core/` hay `ui/`, không hardcode danh sách model).
- `connectors/browser/`: Trình kết nối Google Chrome thật cô lập bằng Playwright (`channel="chrome"`, profile riêng trong `%LOCALAPPDATA%\HikariStudio\browser_profiles\`), không đọc/lưu mật khẩu, không vượt CAPTCHA/2FA; chế độ phiên web mặc định **TẮT** kèm cảnh báo điều khoản.

## Trạng thái các nguồn
- **Dịch (9/9 đã triển khai):** Gemini API, OpenAI, Anthropic, DeepSeek, Grok (xAI), Qwen (DashScope), OpenRouter, Ollama (3B–7B `Q4_K_M`), Google Translate (dự phòng).
- **TTS Cloud & Local lõi (8 đã triển khai):** Edge-TTS, Piper (ONNX local), ElevenLabs, Google TTS, Vbee, FPT.AI, Zalo AI, MiniMax (+ Mock TTS).
- **TTS Local tùy chỉnh (chờ đường dẫn model/tài liệu):** Local V1, Local V2, VieNeu v3, OmniVoice, Kokoro, VITS Việt, ZeroTTS, Ngoại ngữ.
- **CapCut TTS:** Chưa bật do hạn chế điều khoản tự động hóa phiên web (mặc định TẮT).

## Chạy từ mã nguồn & kiểm thử
```powershell
.\.venv\Scripts\python.exe app.py
.\.venv\Scripts\python.exe -m pytest -v
```

## Đóng gói Windows
```powershell
powershell -ExecutionPolicy Bypass -File packaging\build_windows.ps1
```
- Bản chạy độc lập: `dist\HikariStudio\HikariStudio.exe`
- Bộ cài Windows (khi cài thêm Inno Setup 6): `dist\installer\HikariStudioSetup-0.1.0.exe`
