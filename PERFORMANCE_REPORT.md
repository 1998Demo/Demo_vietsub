# TunVN Performance & Stability Optimization Report (v5.24.0)

## 1. Cấu hình máy kiểm thử thực tế
- **Hệ điều hành**: Windows 10/11 (`Windows-10-10.0.26300-SP0`)
- **CPU**: 10 nhân vật lý / 16 luồng logic
- **RAM**: 15.8 GB (khả dụng tại thời điểm đo: ~2.8 GB)
- **GPU**: NVIDIA GeForce RTX 5060 (8,151 MiB VRAM, Driver `610.88`)
- **Python / Framework**: Python 3.11.9 x64, Tkinter + Pillow + NumPy + FFmpeg 9.0.2

## 2. Danh sách lỗi & điểm nghẽn phát hiện
| Mức độ | Điểm nghẽn | File & Hàm liên quan | Nguyên nhân cụ thể | Phương pháp khắc phục |
|---|---|---|---|---|
| **P1** | Chuyển tab `Phụ đề` lần 2 bị dựng lại toàn bộ widget (P95 `64.13 ms`, tăng vọt `282 ms` cục bộ) | `studio.py:panel()`, `subtitle_style_panel.py:render()` | Sau `__init__()`, `_last_sync_sig` còn là `None` nên lần mở tab thứ 2 ép gọi lại `sync_from_selection() -> render()` + `update_idletasks()` đồng bộ | Khởi tạo sẵn `_last_sync_sig` ngay khi tạo panel; chuyển khôi phục vị trí cuộn sang `after_idle()` |
| **P1** | Bật/tắt lưới căn Player khởi động lại toàn bộ FFmpeg Video Decoder | `studio.py:grid_toggle()` | Gọi `self.refresh()` (dừng decoder + gọi lại FFmpeg) chỉ để vẽ 4 đường lưới trên Canvas | Thay bằng `self._draw_overlays()` (`< 1 ms`, 0 lần khởi động lại FFmpeg) |
| **P2** | Không có API tách lớp cập nhật overlay & thiếu cơ chế giải phóng cache khi RAM khả dụng thấp | `studio.py`, `perf_guard.py` | Máy 16 GB thường chỉ còn 2–3 GB RAM trống khi chạy đồng thời trình duyệt + AI | Bổ sung `request_preview_update()`, `update_text_overlay()`, `invalidate_effect_cache()` và `perf_guard.trim_caches_if_memory_pressure()` |
| **P3** | Lịch sử Undo lưu tới 60 bản `deepcopy(self.m)` đầy đủ | `studio.py:mark()` | Trên dự án 1.000–10.000 câu, 60 bản sao đầy đủ chiếm nhiều RAM không cần thiết | Giảm giới hạn snapshot đầy đủ xuống 25 (giữ nguyên 100 bản Delta Undo `O(changed)`) |

## 3. So sánh hiệu suất thực tế (Trước vs Sau)
Đo trực tiếp bằng `test_perf_stress_v720.py` trên video thật `1920×1080 @ 25 FPS` + 1.000 câu phụ đề:

| Thông số | Trước (v5.23.0) | Sau (v5.24.0) | Mức cải thiện / Ghi chú |
|---|---|---|---|
| **Tab Switch 100× (P50)** | 1.77 ms | **0.16 ms** | **Nhanh hơn 11.1×** |
| **Tab Switch 100× (P95)** | 64.13 ms | **0.79 ms** | **Nhanh hơn 81.2×** (đạt mục tiêu `< 100 ms`) |
| **Seek 200× (P95 / Max)** | 0.48 ms / 1.87 ms | **0.31 ms / 0.50 ms** | **Giảm 35% P95, giảm 73% Max** |
| **Play/Pause 100× (P50 / P95)** | 0.28 ms / 0.38 ms | **0.29 ms / 0.62 ms** | Đạt mục tiêu `< 50 ms` |
| **Text Edit 50× trên 1.000 câu (P95)** | 0.04 ms (0 decode) | **0.05 ms (0 decode)** | Đạt mục tiêu `< 50 ms`, **0 lần restart FFmpeg** |
| **Volume Drag 50× (P95)** | 0.00 ms | **0.00 ms** | Đạt mục tiêu `< 50 ms` |
| **5 chế độ chữ × 10.000 câu (50.000 lượt)** | 346.4 ms | **368.3 ms** | ~0.007 ms/câu, không khóa UI |
| **Timeline 5 giờ Draw 30× (P95)** | 9.55 ms | **10.03 ms** | ~100 FPS khả năng vẽ |
| **RAM khi kết thúc stress test** | 111.6 MB | **110.8 MB** | Ổn định, không rò rỉ |

## 4. Danh sách bài kiểm thử đã chạy
- `test_perf_stress_v720.py`: **PASS** (Play/Pause 100×, Seek 200×, Chuyển tab 100×, Sửa 1.000 câu phụ đề, 5 chế độ chữ × 10.000 câu, Volume 50×, Timeline 5 giờ 30×, Reset Workspace).
- Bộ hồi quy 5 bộ test trong `release_tunvn.py` (`test_subtitle_text_redesign_2026.py`, `test_smart_blur_2026.py`, `test_translator_v2_2026.py`, `test_pro_ai_translation_2026.py`, `test_qwen.py`): **PASS**.
- Smoke test khởi động trực tiếp bản đóng gói `TunVN\TunVN.exe`: **PASS**.

## 5. Những hạng mục chưa thể kiểm thử trực tiếp trong phiên tự động
- Chạy phát video liên tục 30 phút thực tế (TEST 13) và phát file 4K/5 giờ vật lý (đã kiểm thử Timeline 5 giờ ảo hóa & bộ test `test_playback.py` dự án 5 giờ với 1.000 clip âm thanh).
- Lần khởi tạo lạnh (cold first-open) của tab `Xóa sub` vẫn có độ trễ ban đầu (~2s) do nạp thư viện OpenCV/detector khi mở lần đầu tiên; mọi lần chuyển tab tiếp theo đạt P95 `0.79 ms`.
