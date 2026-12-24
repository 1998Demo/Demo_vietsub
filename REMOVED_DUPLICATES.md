# REMOVED_DUPLICATES.md — Hợp nhất & Loại bỏ Trùng lặp

## 1. Các trùng lặp đã hợp nhất vào Single Source of Truth
1. **Luồng xử lý tự động bị tách rời (`_run_smart_dubbing` vs `start_auto_dub_pipeline` vs `_run_translation`):**
   - *Trước:* Nhiều nút kiểm tra cứng `if not self.current_segments` rồi chặn bằng hộp thoại `Chưa có dữ liệu`.
   - *Sau:* Hợp nhất toàn bộ về `AutoPipelineOrchestrator` (`core/auto_pipeline.py`) — tự nhận biết bước nào đã có dữ liệu và chỉ chạy bước còn thiếu.
2. **Hệ tọa độ Timeline & Kiểm tra vượt biên (`tracks_timeline.py` vs `SyncedTimeline.tsx` vs Render):**
   - *Trước:* Zoom slider thô không đồng bộ scroll offset, không tính phần vượt biên `bounds()` / `voice_range()`, `Dời giọng` không truyền sang bộ Render.
   - *Sau:* Hợp nhất về `core/timeline_controller.py` + `core/timeline_sync.py` + `web_studio/src/core/syncCore.ts`.
3. **Đánh giá phần cứng bị hardcode RTX 3050 (`hardware.py`):**
   - *Trước:* Đánh dấu gần như tất cả model là "Khuyên dùng" và hardcode mô tả RTX 3050 4GB.
   - *Sau:* Hợp nhất về `classify_hardware_compatibility()` 6 mức thực tế có tính bộ nhớ runtime/context.
4. **Cơ chế chạy nền QThread trùng lặp gây crash (`models_view.py` & `smart_model_source_panel.py`):**
   - *Trước:* Tạo `QThread` + closure không receiver (chạy DirectConnection trên luồng phụ gây crash).
   - *Sau:* Hợp nhất sang daemon thread + Qt Signal `QueuedConnection` chuẩn trên Main Thread.
5. **FastAPI Startup Hook cũ (`@app.on_event("startup")`):**
   - *Trước:* Phát sinh `DeprecationWarning` khi chạy `core/web_studio_server.py`.
   - *Sau:* Thay thế bằng `lifespan` context manager chuẩn FastAPI hiện đại.

## 2. Nguyên tắc bảo toàn
- Không xóa bất kỳ file model nào trong `models/`, không xóa `data/hvsub.db`, `data/licensing.db`, `data/settings.json`.
- Giữ các backend dự phòng có giá trị (`online_model_manager.py`, `auto_model_center.py`, `mdx_model_manager.py`, `vr_model_manager.py`) để bảo đảm tương thích ngược với các test và luồng nâng cao.
