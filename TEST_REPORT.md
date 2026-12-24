# TEST_REPORT.md — Báo cáo Kiểm thử Hồi quy Thực tế (Demo98 VietSub)

- **Ngày kiểm thử:** 2026-12-24
- **Môi trường:** Windows, Python `3.11.9` (`.venv`), PySide6, FFmpeg, Node `v24.24.0`, GPU `NVIDIA GeForce RTX 5060 (7.96 GB VRAM)`.

## 1. Bảng kết quả kiểm thử thực tế theo nhóm chức năng
| Nhóm | Hạng mục kiểm thử | Tệp kiểm thử / Công cụ | Kết quả đo | Trạng thái |
|---|---|---|---|---|
| Nhóm 1 | Khởi động nhanh & Lazy Loading | `app.py` + `tracemalloc` | `305.3 ms`, peak `2.88 MB`, `0` heavy AI imports | **PASS** |
| Nhóm 2 | Cấu hình mặc định, 3 chế độ hiệu suất & Preset | `tests/test_system_audit_refactor.py` | `1/1 passed` | **PASS** |
| Nhóm 3–6 | Auto Pipeline 5 công đoạn (Video mới / Có Sub / Có Dịch / Cô lập video cũ / Không audio) | `tests/test_auto_pipeline.py` (FFmpeg MP4 thật) | `6/6 passed` | **PASS** |
| Nhóm 9–10 | Timeline Redesign + Zoom 25%–500% + Playhead + Filmstrip | `tests/test_timeline_redesign.py`, `tests/test_tracks_timeline.py` | `5/5 passed` | **PASS** |
| Nhóm 10–12 | Đồng bộ vượt biên 96s/114s/99s, Dời giọng Preview & Render | `tests/test_timeline_sync.py` + Node 24 `test.mjs` | `4/4 Python passed` · `22/22 Node passed` | **PASS** |
| Nhóm 14 | Quản lý Model AI, 6 mức phần cứng, lọc lỗi HTTP/SSL, Main-thread UI | `tests/test_auto_source_manager.py` + live API | `4/4 passed` · HF `2/2 OK`, GitHub `v6.0.3 OK`, Ollama local detected | **PASS** |
| Nhóm 15 | Web Studio React + TypeScript + Zustand + FastAPI/WS | `tests/test_web_studio_integration.py` + `tsc && vite build` | `1/1 passed` (`0` warnings) · Build `2.26 s` | **PASS** |
| Nhóm 16 | Chạy toàn bộ 55+ file `tests/` trong 1 tiến trình | `pytest tests/` (baseline) | Ghi nhận lỗi handle `0xc0000008` do `timeline_media.py` background thread chạy chồng giữa các test liên tiếp | **PARTIAL** |

## 2. Tổng kết bộ kiểm thử lõi sau tái cấu trúc
- **Lệnh chạy:** `.venv\Scripts\python.exe -m pytest tests/test_system_audit_refactor.py tests/test_auto_pipeline.py tests/test_timeline_sync.py tests/test_timeline_redesign.py tests/test_tracks_timeline.py tests/test_web_studio_integration.py tests/test_auto_source_manager.py -v`
- **Kết quả:** **`21 passed, 0 failed, 0 warnings in 11.73s`**.
- **Hạng mục cần theo dõi thêm:** Chạy đóng gói EXE PyInstaller trên máy đích khi chuẩn bị phát hành bản cài đặt mới (`packaging/build_windows.ps1` giữ nguyên không ghi đè bản ổn định).
