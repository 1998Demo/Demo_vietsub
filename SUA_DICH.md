# Sửa bản dịch Trung → Việt trên TunVN 2.3

Giải nén riêng. Đừng chép đè ứng dụng có tùy chọn Ghi đè S1. Bản mã nguồn này giữ tiếng Trung ở S1 và ghi tiếng Việt sang S2. Cần Python 3 có Tk, FFmpeg, Ollama đang chạy trên Windows và Qwen3 8B hoặc 4B. Không kèm model hoặc file EXE.

1. Nếu chưa có Qwen3, chạy Cai_Qwen3.cmd. Chạy Cai_SuaDich.cmd để tải translategemma:4b từ Ollama. Cần mạng khi tải, xem điều khoản model tại https://ollama.com/library/translategemma:4b.
2. Mở Run.cmd, chọn Phụ đề → Dịch. Chọn Model sửa → TranslateGemma 4B + Qwen3. Chế độ Tự động chỉ dùng model đối chiếu khi đã tải và gặp chữ Hán. Chỉ chọn đối chiếu cho nguồn Trung văn. Nếu máy thiếu RAM, chọn Chỉ Qwen3.
3. Bấm Dịch lại câu lỗi để xử lý các ID thiếu, sai cấu trúc, còn chữ Hán, lệch chữ số hoặc vượt 19 ký tự/giây. Chọn câu ở Timeline rồi bấm Dịch lại câu đang chọn để rà câu sai nghĩa nhưng không bị gắn cờ. Kiểm tra số câu được cập nhật và cảnh báo ngay trong tab. Không tự mở bảng kết quả.
4. Nếu thấy lời gốc không giống đoạn nghe được, sửa S1 hoặc nhận dạng lại từ audio trước. Đổi model dịch không khôi phục được nguồn đã mất. Câu sửa tay được bảo vệ. Bản dịch không đổi không được tính là bản sửa mới. Câu ngắn mới khôi phục có thể vẫn bị cảnh báo CPS.
5. Kiểm tra lại tên riêng, số liệu và phủ định. Ctrl+Z để hoàn tác. Lời đọc riêng được giữ, cần tạo lại giọng nếu lời đọc theo bản dịch đã đổi.

## Lệnh cho Antigravity trên đúng repository có Ghi đè S1

Trực tiếp rà luồng sửa lỗi trong bản TunVN có cửa sổ Đối chiếu phụ đề. Dùng qwen_local.py, studio.py, Cai_SuaDich.cmd và test_dual.py trong gói này làm tham khảo. Giữ kiến trúc hiện hành, không thay nguyên file từ bản 2.3.

- Tái hiện S01E166.mp4 nếu có. Đối chiếu 33 ID, 32 bản dịch, 18 cảnh báo, 15 câu bị đánh dấu và 1 câu được chọn. Ghi số liệu thật từng bước. Tách rõ số bản dịch, số ID có lỗi, số cảnh báo, số khóa tay và số ID đủ điều kiện sửa.
- Khi Ghi đè S1, lưu bản gốc bất biến theo project_id, source_revision và cue_id trước lần dịch đầu tiên. Lưu cả mốc thời gian, vai và ngôn ngữ. Nếu bản gốc đã mất, khôi phục từ snapshot, phụ đề nguồn hoặc nhận dạng lại đúng đoạn. Không dịch ngược tiếng Việt để giả lập tiếng Trung.
- Tạo một danh sách ID lỗi dùng chung cho Badge và tác vụ. Bấm Dịch lại tất cả câu lỗi phải bỏ qua bộ lọc, lựa chọn hiện thời và phân trang. Bấm Dịch lại câu đang chọn chỉ xử lý ID chọn. Không gộp cảnh báo STT, Audio hay thiếu TTS vào lỗi dịch. Bảo vệ câu khóa tay và nêu lý do bỏ qua.
- Thêm Model sửa độc lập với Model dịch. Với tiếng Trung, chạy translategemma:4b qua Ollama cục bộ để lấy bản dịch tham khảo thuần văn bản cho từng câu. Sau đó gửi cho Qwen3 câu nguồn, bản tham khảo, lý do lỗi, thời lượng, vai và ba câu hai bên làm ngữ cảnh. Không lẫn nội dung lân cận vào câu đích. Ưu tiên ngắn gọn đúng nghĩa. Khi nguồn rời rạc, đánh dấu Nghe lại gốc và cho nghe ±2 giây. Không bịa lời.
- Chỉ ghi đúng ID, bảo vệ timestamp, kiểu chữ và audio. Không để ép 19 CPS làm mất câu. Hiển thị lý do cụ thể khi câu không đổi, bị từ chối, thiếu model, khóa tay hoặc sai nguồn. Không tính bấm nút là thành công. Tối đa hai lượt Qwen3 mỗi câu. Hủy hoặc đổi dự án thì bỏ kết quả cũ.
- Dùng worker nền và thanh loading có sẵn. Không tự mở bảng kết quả AI. Tránh nạp luân phiên hai model theo từng câu. Lưu kết quả đạt khi lỗi kết nối nhưng phải kiểm tra phiên và revision trước khi ghi. Không chủ động gửi dữ liệu lên cloud.
- Test 33 câu gồm 18 cảnh báo thuộc 15 ID, 1 ID được chọn, không khóa. Nút sửa tất cả phải nhận 15 ID duy nhất và nút sửa riêng nhận 1 ID. Kiểm tra lại khi bật Ghi đè S1, lọc danh sách, chạy lần hai, mở lại dự án, mất kết nối và khi câu sai nghĩa vẫn đúng CPS. Kiểm tra trực tiếp Ollama và Windows. Báo cáo các bước chưa test. Chỉ build và cập nhật bản đang dùng sau khi xác minh.
