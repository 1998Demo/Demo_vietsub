# TunVN — Smart STT Speech Recovery & Anomaly Detection Report

**Ngày thực hiện:** 2026-12-29  
**Phiên bản:** v5.29.0  
**Phần cứng kiểm thử:** NVIDIA GeForce RTX 5060 (8GB VRAM), CTranslate2 4.9.4 CUDA, ONNX Runtime 1.32.0

---

## 1. Nguyên nhân thực tế gây lỗi "1 ký tự kéo dài 25 giây" & thiếu phụ đề

1. **Kéo giãn timestamp Whisper khi gặp vùng nhiễu/nhạc nền:** Khi Faster-Whisper (đặc biệt qua `BatchedInferencePipeline`) gặp đoạn 20–30s có nhạc nền hoặc thoại nhanh/nhỏ, căn chỉnh cross-attention DTW có thể gắn 1 token duy nhất (VD: `优`) trải dài toàn bộ `00:18.000 → 00:43.000` (25 giây). Hàm cắt biên cũ chỉ tỉa tối đa `450ms` nên giữ nguyên clip 25 giây đó.
2. **Clip lỗi 25 giây che khuất toàn bộ bản đồ Silero VAD (`smart_stt_engine.py:find_missing_speech_regions`):** Cơ chế dò vùng thiếu trước đây trừ thẳng khoảng `[start_ms, end_ms]` của *mọi* clip Pass 1 khỏi `vad_regions`. Do đó clip lỗi `18000 → 43000` che kín toàn bộ các vùng tiếng nói thật trong 25 giây đó, khiến Pass 2 & Pass 3 không bao giờ quét lại.
3. **Chưa có `SubtitleQualityValidator` & chia cửa sổ nhỏ cho vùng bất thường:** Thiếu quy tắc bắt buộc phát hiện 1 ký tự > 2.5s, 2 ký tự > 3.0s, mật độ chữ thấp, khoảng im lặng nội tại >= 1.2s; và khi quét lại vùng dài 25s mà đưa nguyên 25s vào Whisper lần nữa sẽ dễ tái diễn cùng lỗi thay vì tách cửa sổ 8–9s có chồng lấn.
4. **Chưa chặn lưu Cache cho kết quả bất thường & thiếu nút quét lại trực tiếp theo vùng lỗi / vùng chọn trên giao diện STT.**

---

## 2. Tệp và hàm đã chỉnh sửa

| Tệp | Hàm / Lớp đã bổ sung & sửa |
|---|---|
| `smart_stt_engine.py` | Bổ sung `SubtitleQualityValidator` (`STT_ABNORMAL_DURATION`, `STT_LOW_TEXT_DENSITY`, `STT_POSSIBLE_MISSING_SPEECH`, `STT_INTERNAL_SILENCE`, `STT_INVALID_TIMESTAMP`, `STT_OVERLAP_TIMESTAMP`); `split_recovery_windows` (tách cửa sổ 8–9s có `absolute_start_ms`, `decode_start_ms`, `overlap_before_ms`, `overlap_after_ms`); nâng cấp `find_missing_speech_regions` không để clip bất thường che khuất VAD; bổ sung `STTResultCache` (từ chối lưu kết quả bất thường, hỗ trợ `bypass=True`); bổ sung `probe_hardsub_changes_in_region` (đối chiếu OCR vùng đáy loại trừ watermark góc trên). |
| `stt_studio.py` | Nâng cấp `_run_missing_speech_recovery` xử lý `abnormal_cue` theo từng cửa sổ chồng lấn 8–9s, thay thế clip lỗi bằng nhiều câu thật (Pass 2 no-VAD + Pass 3 Large-v3 GPU khi đủ VRAM + đối chiếu OCR khi bật); nâng cấp `retranscribe_region_sync` tự động chia cửa sổ cho đoạn dài > 9s; bổ sung `scan_track_anomalies(m, track='S1')`. |
| `stt_dialog_v2.py` | Bổ sung 3 nút trực tiếp: **`Kiểm tra toàn bộ`**, **`Quét đoạn đang chọn`**, **`↻ Quét lại câu thiếu`** (hiển thị số vùng lỗi & tiến trình khôi phục `k/N`, thay thế theo giao dịch Undo nguyên tử); thêm tùy chọn **`Đối chiếu OCR phụ đề gốc khi khả dụng`**. |
| `test_stt_recovery_v800.py` | Bộ kiểm thử tự động tái hiện chính xác lỗi `00:18 → 00:43` 1 ký tự `优`, bảo vệ câu ngắn `< 500ms`, phát hiện im lặng nội tại, chặn cache kết quả bất thường, `scan_track_anomalies`, và kiểm tra `probe_hardsub_changes_in_region` trên video thật. |

---

## 3. Kết quả kiểm thử thực tế

- `test_stt_recovery_v800.py` + `test_smart_stt_v760.SmartSTTUnitTests`: **15/15 PASS** (1.87s):
  - **TEST 01 (Tái hiện lỗi 1 ký tự kéo dài 25s `00:18 → 00:43` `优`):** `SubtitleQualityValidator` bắt ngay 3 mã `STT_ABNORMAL_DURATION`, `STT_LOW_TEXT_DENSITY`, `STT_POSSIBLE_MISSING_SPEECH`; `find_missing_speech_regions` không cho che khuất VAD và tách thành 3+ cửa sổ chồng lấn `<= 9s`.
  - **TEST 02–03 (Câu ngắn `< 500ms` & 1 ký tự cảm thán `啊`, `嗯`, `走!`, `Ừ!`, `Hả?`):** Không bị gắn cờ lỗi và không bị xóa (100% bảo toàn).
  - **TEST 04 (Khoảng im lặng nội tại 1.92s trong clip 5s):** Phát hiện chính xác `STT_INTERNAL_SILENCE`.
  - **TEST 05 (Cache chống lặp lỗi):** Từ chối lưu kết quả 25s 1 ký tự; `bypass=True` bỏ qua cache cũ.
  - **TEST 06–07 (`scan_track_anomalies` + đối chiếu hardsub vùng đáy trên `S01E015_vietsub_dub.mp4`):** PASS.
- Benchmark thực tế 60s video `S01E015_vietsub_dub.mp4` (RTX 5060 `cuda/float16`, `whisper-large-v3-turbo`): tốc độ **21.95× realtime** (`2.73s`), bảo toàn 5 câu `< 1s` (+150% so với trước), 124 từ có Word Timestamp, 2 nhân vật.

---

## 4. Giới hạn còn tồn tại & bài kiểm thử cần bộ dữ liệu đối chiếu ngoài

- **Tập video dài 10p / 30p / 60p & video gốc chứa đúng lỗi `00:18–00:43` có file SRT chuẩn con người gắn nhãn:** Chưa có sẵn trong thư mục kiểm thử của máy để đo CER/WER định lượng trên từng độ dài video; cơ chế chia cửa sổ, phát hiện bất thường và quét lại theo vùng đã được kiểm chứng bằng unit/integration test và sẵn sàng chạy trực tiếp trên video thực tế của người dùng bằng nút **`Kiểm tra toàn bộ`** → **`↻ Quét lại câu thiếu`**.
- **Forced Alignment (WhisperX):** Chưa cài `whisperx` trong `.venv`; hệ thống dùng Word-Level Timestamp của Faster-Whisper kết hợp tinh chỉnh biên năng lượng âm thanh.
