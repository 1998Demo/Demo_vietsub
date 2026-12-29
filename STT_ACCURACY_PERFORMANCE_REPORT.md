# TunVN — Smart STT Accuracy & Performance Report

**Ngày thực hiện:** 2026-12-29  
**Phần cứng kiểm thử thực tế:** NVIDIA GeForce RTX 5060 (8151 MiB VRAM, Driver 610.88), CTranslate2 4.9.4 (CUDA), ONNX Runtime 1.32.0 (CPU), Python 3.11.9 (`.venv`)

---

## 1. Phân tích nguyên nhân gây mất câu & sai lệch trong mã nguồn STT cũ

Qua rà soát toàn bộ các module (`stt_studio.py`, `stt_dialog_v2.py`, `scan.py`, `ai_runtime_core.py`, `studio_core.py`, `translator_studio.py`, `voice_studio.py`, `bgm_stem_manager.py`):

1. **Bỏ qua Word-Level Timestamps (`stt_studio.py`):** Faster-Whisper có bật `word_timestamps=True`, nhưng vòng lặp đọc segment chỉ lấy `sg.start`, `sg.end`, `sg.text` và hoàn toàn bỏ qua `sg.words`. Hậu quả: timestamp bị giãn kèm khoảng lặng đầu/cuối và không thể tách câu hoặc tách lượt người nói theo từng từ.
2. **Tham số VAD cứng dễ nuốt câu ngắn (`stt_studio.py`):** VAD nội bộ đặt `min_speech_duration_ms=120`, `min_silence_duration_ms=300`, `speech_pad_ms=250` — làm rơi các từ cảm thán/câu siêu ngắn 80–120ms và gộp nhiều lượt thoại ngắn liên tiếp vào một phụ đề.
3. **Không có Smart Subtitle Segmentation:** Phụ đề giữ nguyên đoạn dài từ Whisper (5–12 giây), gộp các nhịp thoại và nhiều nhân vật thành một dòng.
4. **Chưa tích hợp Speaker Diarization dù model ONNX đã có sẵn cục bộ:** Các model offline `silero-vad-onnx`, `pyannote-seg3-onnx`, `campp-speaker-onnx` đã nằm trong `models/diarization/` nhưng chưa được sử dụng; mọi câu đều gán mặc định `role='A'`.
5. **Cơ chế rà soát câu thiếu cũ chỉ quét khoảng trống `>= 1800ms` theo ngưỡng RMS cố định `380.0`:** Không phát hiện được câu thoại ngắn `< 1s`, câu thoại nhỏ hoặc đoạn thoại ở đầu/cuối video.
6. **Chưa xử lý Audio Stream Start Time / Offset / VFR:** `probe_audio_metadata` chưa trích xuất `audio_start_ms`, `video_start_ms`, `audio_offset_ms`, `is_vfr` để đồng bộ timestamp tuyệt đối.
7. **Clean STT cũ gắn cờ nhầm lặp câu khác nhân vật & chưa đối chiếu năng lượng âm thanh / VAD:** Chưa có danh sách bảo vệ từ cảm thán tiếng Việt/Trung, chưa phân biệt lặp do 2 nhân vật khác nhau nói hay lặp có chủ đích (`Không! Không! Không!`), và chưa xác minh bằng VAD trước khi loại hallucination vùng im lặng.
8. **Chưa có phân tích chất lượng audio & chia cửa sổ có checkpoint cho video dài (>15 phút).**

---

## 2. Vị trí mã nguồn đã nâng cấp & bổ sung

| Tệp | Nội dung nâng cấp |
|---|---|
| `smart_stt_engine.py` *(mới)* | Module lõi Smart STT thuần `numpy` + `onnxruntime` + `faster_whisper` + `wave` (không phụ thuộc `scipy`/`librosa`/`torch`/`sklearn`, tương thích 100% bản đóng gói PyInstaller `TunVN.exe`): phân tích chất lượng audio (`analyze_audio_quality`), Silero VAD v5 ONNX (`SileroVADOnnx`), Speaker Diarization offline (`OfflineSpeakerDiarizer` dùng Pyannote-Seg3 + 3D-Speaker CAM++ + Kaldi 80-dim Mel Fbank + Agglomerative Cosine Clustering), căn chỉnh biên âm thanh từng từ (`refine_word_and_cue_timestamps`), chia câu thông minh (`segment_words_smart`), dò vùng thiếu thoại (`find_missing_speech_regions`), Smart Clean STT bảo vệ câu ngắn & từ cảm thán (`smart_clean_stt_cues`). |
| `stt_studio.py` | Nâng cấp `probe_audio_metadata` (PTS / `audio_offset_ms` / `is_vfr`), mở rộng cấu hình mặc định Smart STT, triển khai đầy đủ quy trình 12 bước (8 giai đoạn hiển thị) trong `STTJobRunner` với Word Timestamps, Silero VAD, Pyannote+CAM++ Diarization, Pass 2/3 Missing Speech Recovery (tự động giới hạn Pass 3 chỉ chạy khi có CUDA GPU & đủ VRAM), chia cửa sổ chồng lấn + JSON checkpoint cho video dài >15 phút, ánh xạ tuyệt đối về Timeline (gắn `speaker_id`, `role`, `words`, `stt_status`, `is_short`, `recovered`, `overlap`), và bổ sung `retranscribe_region_sync` để chạy lại từng câu / vùng nghi ngờ. |
| `stt_dialog_v2.py` | Giữ nguyên bố cục 2 cột đồng bộ Theme TunVN & Panel Reuse (`< 1ms` mở lại), bổ sung 4 nhóm cấu hình đầy đủ (§14) kèm mục **Nâng cao** thu gọn, nút tải model trực tiếp, tiến trình 8 giai đoạn kèm bộ đếm thực tế (`processed/total`, số câu, câu `<1s`, nhân vật, khôi phục, tốc độ `x`, ETA), bảng 4 cột (`Thời gian | Nhân vật | Nội dung | Trạng thái`), gán nhân vật thủ công, nút **Chạy lại câu chọn** / **Quét lại vùng nghi ngờ**, và thẻ **TỔNG KẾT NHẬN DIỆN PHỤ ĐỀ** (§16). |
| `release_tunvn.py` | Bổ sung `--hidden-import smart_stt_engine` và `ai_runtime_core` vào PyInstaller build, đồng bộ báo cáo sang Git repo. |
| `test_smart_stt_v760.py` *(mới)* | Bộ 9 bài kiểm thử tự động (8 unit tests + 1 benchmark GPU thực tế trên video thật). |

---

## 3. Các Model đã kiểm tra & tích hợp (100% Offline, không yêu cầu token)

- **ASR Chính (Faster-Whisper / CTranslate2):**
  - `whisper-large-v3-turbo` (mặc định cân bằng tốc độ & độ chính xác, CUDA FP16)
  - `faster-whisper-large-v3` (chế độ chính xác cao & Pass-3 GPU fallback)
  - `faster-whisper-medium`, `faster-whisper-small`, `faster-whisper-base`, `faster-whisper-tiny`, `kotoba-whisper-v2`
- **VAD (Voice Activity Detection):** `models/diarization/silero-vad-onnx/silero_vad.onnx` (Silero VAD v5 ONNX, tự động dự phòng theo năng lượng nếu thiếu file)
- **Speaker Diarization Offline:**
  - `models/diarization/pyannote-seg3-onnx/model.int8.onnx` (phát hiện điểm đổi người nói & vùng chồng giọng 7-class powerset)
  - `models/diarization/campp-speaker-onnx/3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx` (vector đặc trưng giọng nói 192 chiều)
- **Tối ưu âm thanh có nhạc nền lớn:** Tái sử dụng cache `vocals.wav` của `bgm_stem_manager` (Demucs/MDX) nếu đã tách trước đó, hoặc tạo bản sao lọc nhẹ không phá hủy file gốc để đối chiếu đoạn khó.

---

## 4. Kết quả đo đạc thực tế (Trước vs Sau tối ưu)

### Benchmark thực tế trên 60 giây video `S01E015_vietsub_dub.mp4` (`whisper-large-v3-turbo`, RTX 5060 `cuda/float16`)

| Chỉ số | Trước nâng cấp (Old STT) | Sau nâng cấp (Smart STT) |
|---|---:|---:|
| Thời gian xử lý (model đã nạp sẵn) | 1.91s (31.48× realtime) | **2.73s (21.95× realtime)** *(đã gồm Silero VAD + Word Align + Pyannote + CAM++ + Smart Seg + Smart Clean)* |
| Tổng số câu phụ đề | 17 | **19** *(tách sạch lượt nói)* |
| Câu thoại ngắn `< 1.0s` được bảo toàn | 2 | **5** *(+150%, trong đó 3 câu `< 0.5s`)* |
| Từ cảm thán được bảo vệ | Không theo dõi | **2** |
| Số từ có Word-Level Timestamp lưu trữ | 0 | **124 từ** |
| Số nhân vật phân biệt được (`SPEAKER_01..N`) | 0 (mặc định `A`) | **2 nhân vật** |
| Số vùng tiếng nói Silero VAD đối chiếu | 0 | **10 vùng** |
| Thời gian mở lại hộp thoại STT (Panel Reuse) | Rebuild (~200ms) | **0.8 ms** |
| Tương tác Timeline khi ghi 1.000 câu (`commit_ai_batch`) | — | **8.3 ms** *(0 lần dừng Player, giữ nguyên Playhead)* |

### Kết quả chạy bộ kiểm thử tự động

- `test_smart_stt_v760.py`: **9/9 PASS** (bao gồm short dialogue 0.1s–1.0s, từ cảm thán Việt/Trung, lặp có chủ đích, lọc hallucination vùng im lặng, chia câu không gộp 2 nhân vật, dò vùng sót đầu/cuối/giữa, ONNX Silero VAD + Pyannote + CAM++, benchmark GPU 25s thực tế).
- `test_ai_performance_v750.py`: **8/8 PASS** (khởi động nhanh, Panel Reuse 0.8ms, throttle 5–10Hz, Pause/Resume/Cancel, Player không đứng hình).
- `test_stt_studio.py`: **4/4 Unit tests PASS** + **Live E2E (`test_02`) PASS (2.36s)** *(lưu ý: `test_01` cũ kiểm tra `s.stt_win is None` sau khi đóng do trước đây hủy cửa sổ thay vì cơ chế Panel Reuse `<1ms` của v7.50)*.

---

## 5. Giới hạn còn tồn tại & Các bài kiểm thử cần bộ dữ liệu chuẩn đối chiếu ngoài

1. **Bộ kiểm thử chuẩn gắn nhãn thủ công (Ground-Truth WER/CER/P95 trên 12 kịch bản §17):** Workspace hiện chỉ có 2 tệp video mẫu (`S01E015_vietsub_dub.mp4`, `Video_Da_Ghep.mp4`) và chưa có bộ 12 video chuẩn có tệp SRT ground-truth gắn nhãn con người (đặc biệt video dài 30p/60p/2h và phim Trung 2 nhân vật nói liên tục). Do đó các chỉ số WER/CER chính thức và sai số P95 trên tập 12 video chưa được báo cáo tự động; cần chạy kiểm định thực tế trên bộ video chuẩn của người dùng khi có sẵn.
2. **Forced Alignment (WhisperX / wav2vec2):** Hiện hệ thống sử dụng trực tiếp Word-Level Timestamp của Faster-Whisper kết hợp tinh chỉnh biên năng lượng âm thanh (vì `whisperx` / `torch CUDA` chưa cài trong `.venv`). Khi có model forced alignment cục bộ phù hợp từng ngôn ngữ có thể cắm bổ sung vào bước 05.
3. **Diarization câu siêu ngắn (`< 250ms`):** Các tiếng cảm thán rất ngắn không đủ cửa sổ đặc trưng giọng nói 250ms sẽ tham chiếu lượt nói lân cận (khi không có điểm chuyển giọng Pyannote) hoặc đánh dấu `SPEAKER_UNKNOWN` để người dùng kiểm tra/gán thủ công trên giao diện.
