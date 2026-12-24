# OPTIMIZATION_REPORT.md — Báo cáo Tối ưu Thực tế (Đo trực tiếp)

- **Ngày đo:** 2026-12-24
- **Phần cứng kiểm thử:** NVIDIA GeForce RTX 5060 (`7.96 GB VRAM`), `15.76 GB RAM`, Python `3.11.9` (`.venv`), Node `v24.24.0`.

## 1. Số liệu đo thực tế
| Hạng mục | Kết quả đo thực tế | Trạng thái |
|---|---|---|
| Thời gian import khởi động (`app.py` + `ConfigManager`) | **`305.3 ms`** | PASS |
| Bộ nhớ Python đỉnh lúc khởi động (`tracemalloc`) | **`2.88 MB`** | PASS |
| Heavy AI modules load lúc mở app (`torch`, `faster_whisper`, `transformers`, `demucs`) | **`[]` (0 module)** — Lazy Loading 100% | PASS |
| Thời gian vẽ Splash Screen 620×360 (đo trước đó) | **`1.70 ms/frame` @ `61.3 FPS`** | PASS |
| Build Production Web Studio (`tsc && vite build`) | **`2.26 s`**, JS `98.16 kB` gzip, CSS `4.95 kB` gzip | PASS |
| Sai số tọa độ Timeline ở Zoom `25% / 48% / 100% / 200%` | **`< 0.000001 px`** (mục tiêu `≤ 1 px`) | PASS |
| FastAPI Web Studio Deprecation Warnings | **`0 warnings`** (đã chuyển sang `lifespan`) | PASS |
| Bộ kiểm thử lõi 7 module (21 tests) | **`21/21 passed` trong `11.73 s`** | PASS |

## 2. Tối ưu tài nguyên & độ ổn định đã áp dụng
- **Lazy Loading tuyệt đối:** Không nạp `torch`, `faster_whisper`, `transformers`, `demucs` khi mở ứng dụng.
- **Chống rò rỉ QTimer:** `PipelineProgressDialog._timer` tự dừng ngay khi hoàn tất, lỗi hoặc đóng hộp thoại (`closeEvent`).
- **Chống crash đa luồng Qt:** Toàn bộ tác vụ mạng/tải model đẩy cập nhật UI qua `Qt.ConnectionType.QueuedConnection`.
- **Cấu hình 3 chế độ hiệu suất:** `fast` (Nhanh), `balanced` (Cân bằng — mặc định), `high_quality` (Chất lượng cao) kèm xuất/nhập Preset cá nhân.
