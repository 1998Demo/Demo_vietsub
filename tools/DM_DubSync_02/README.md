# DM DubSync 0.2 | Rà soát lời thoại theo cảnh

## Dùng với phim thật

1. Giải nén. Cần Python 3.10+ có Tk, ffmpeg và ffprobe trong PATH. Mở Run.cmd trên Windows hoặc chạy python app.py.
2. Mở SRT UTF-8 đúng bản phim trước rồi chọn MP4. Điền bối cảnh, tên riêng, quan hệ hai chiều, gán người nói và người nghe từng câu. A và B ban đầu chỉ là giá trị tạm. Sau khi đổi vai nhấn Áp dụng trước khi nhập giọng và quan hệ. Thời gian mở và ngừng môi nhập theo mili giây tuyệt đối, để trống nếu muốn thử rà tự động.
3. Để xử lý trực tuyến cần OPENAI_API_KEY trong môi trường. Dịch + soát chạy lượt dịch và lượt duyệt riêng. Bật Rà hình AI trước khi chạy để gửi thêm ảnh theo mỗi câu cho model hỗ trợ ảnh và JSON. Kiểm tra quyền sử dụng dữ liệu và chi phí trước khi đồng ý. Có thể chọn DM_REVIEW_MODEL riêng. Không gửi nguyên bộ phim hay âm thanh. Không bật thì chỉ soát văn bản.
4. Bấm chọn từng câu để kiểm tra ghi chú và khoảng ước lượng. Để thay thế, điền mốc tay và bấm Áp dụng. Đổi video làm mất gợi ý hình cũ, hãy rà lại. Nhấn Lưu JSON để giữ bản đã soát trong thư mục phim.
5. Bật Tạo TTS qua API và bấm Ghép giọng. Tùy chọn này gửi văn bản và có thể tính phí cho nhiều lượt. Nếu dùng WAV tự thu thì bỏ chọn. Sau khi đổi lời nhớ thay đúng tệp WAV.
6. Mở Review.html trong thư mục kết quả để xem bản nháp, bản đã duyệt, lời thực đọc, nghe từng câu và kiểm tra chênh lệch. Đối chiếu với Review.mp4 để sửa các câu chưa đạt. Giữ nguyên vị trí của HTML cạnh WAV.

## Phạm vi và chi phí

- Lượt dịch xử lý tối đa 16 câu/lần. Lượt duyệt đọc lại các câu lân cận, mỗi lần tối đa 10 câu văn bản hoặc 2 câu kèm hình. Lỗi ID hoặc dữ liệu thiếu sẽ hủy cập nhật cả lượt. Gợi ý cho câu đã sửa thủ công chỉ hiển thị trong báo cáo.
- Rà hình dùng FFmpeg lấy tối đa 30 ảnh nhỏ mỗi câu, có phần đệm khoảng 200 ms hai bên. Model ước lượng vùng có người phát âm. Chỉ dùng khi bước lấy mẫu không quá 125 ms, kết quả nằm bên trong bảng và hai biên lệch tối đa 200 ms so với SRT. Nếu khuất mặt hoặc mốc thiếu tin cậy theo phản hồi model thì dùng SRT. Đây là ước lượng theo câu, model có thể nhận nhầm. Không dò từng âm vị, không phân tích tiếng gốc hay tái tạo môi. Không xác nhận khớp tuyệt đối.
- Với TTS, khi quá dài có thể thử bản ngắn. Nếu vẫn lệch trên 120 ms ở câu đã duyệt tự động, chương trình thử biên tập thêm tối đa một lần theo thời lượng đo được, rồi đo lại nếu lời thay đổi. Giữ phương án có độ lệch nhỏ hơn. Đây không phải bảo đảm đúng nghĩa. Duyệt lại nội dung trước khi phát hành. Không viết lại lời sửa tay. Tối đa ba phương án giọng mỗi câu trong một lượt.
- Ví dụ chạy dòng lệnh có gửi dữ liệu và có thể phát sinh chi phí

      python cli.py session.json --video phim.mp4 --translate --frames --tts

- Kiểm thử bằng python -m unittest -v. Dùng video và tín hiệu tổng hợp, phản hồi API mô phỏng. Chưa đánh giá trực tiếp trên phim thật, dịch vụ API hoặc máy Windows.


Tiện ích độc lập cho phụ đề SRT UTF-8, dịch theo bối cảnh, chỉnh lời đọc và ghép giọng vào mốc thời gian tuyệt đối. Chạy trên máy có Python 3.10+ kèm Tk và FFmpeg/ffprobe trong PATH. Không cần pip. Tải từ https://www.python.org/downloads/ và https://ffmpeg.org/download.html nếu thiếu. Kiểm tra bằng python --version, ffmpeg -version và ffprobe -version.

## Chạy thử không cần mạng

1. Giải nén ZIP vào thư mục có quyền ghi, chạy Run.cmd trên Windows hoặc python app.py.
2. Mở example/demo.json. Không bật Tạo TTS qua API. Bấm Ghép giọng. Hai WAV là tiếng bíp thử thời gian, không phải người đọc. Câu 1 cố ý quá dài để hiện cảnh báo trong A1.json.
3. Cách chạy tương đương bằng dòng lệnh trong thư mục đã giải nén

       python cli.py example/demo.json
       python -m unittest -v

## Dùng với phim thật

- Mỗi phim dùng một thư mục riêng. Mở SRT gốc. Thứ tự câu trong SRT sinh ID từ 1. Chọn dòng, nhập vai và người nghe, bấm Áp dụng rồi gán Voice ID và cách xưng hô cho cặp vai vừa chọn. Ví dụ A>B là “chị gọi em”, B>A là “em gọi chị”. Voice ID dùng chung cho một vai. Nhập bối cảnh chung trước khi dịch. Nhấn Áp dụng sau khi đổi vai trước khi chỉnh quan hệ.
- Không cần API khi tự nhập cả Bản dịch và Lời đọc, rồi đặt các WAV 0001.wav, 0002.wav… cùng thư mục SRT, mỗi WAV chỉ chứa giọng của một câu. Sửa lời trong chế độ này cần tự thay WAV tương ứng. Lưu JSON để mở lại. Không dùng một tệp trộn toàn phim làm WAV từng câu.
- Dùng AI tùy chọn qua biến môi trường OPENAI_API_KEY của tiến trình. Không ghi khóa vào mã nguồn, JSON hay Git. Dịch + soát gửi câu, bối cảnh và quan hệ đến OpenAI. Bật Tạo TTS qua API rồi Ghép giọng gửi lời từng câu để tổng hợp. Có thể phát sinh phí, kể cả lượt thử câu rút gọn. Chỉ bật khi có quyền gửi nội dung. Kiểm tra model được cấp quyền. Mặc định cấu hình gpt-4o-mini và gpt-4o-mini-tts. Đổi DM_TRANSLATE_MODEL và DM_TTS_MODEL nếu cần model tương thích. Chọn Voice ID hợp lệ với model. Chưa kiểm thử API trực tuyến. Cache âm thanh nằm tại cache/ trong thư mục làm việc. Xóa khi không cần.
- Sửa Bản dịch hoặc Lời đọc sẽ bảo vệ cả cặp khi Dịch + soát. Điền đủ hai trường. Xóa cả hai và Áp dụng để cho phép dịch lại. Chỉnh phụ đề gốc không tự dịch lại. Mốc mở/ngừng môi là mili giây tuyệt đối tính từ đầu phim, bỏ trống để dùng giờ SRT. S1 và S2 giữ thời gian SRT. Mốc môi chỉ áp dụng cho A1. Không có định danh khuôn mặt, ASR/OCR, tự phân vai, đo khẩu hình bằng hình ảnh hoặc biến đổi môi.
- Có thể chọn video MP4 có thời lượng luồng hình hợp lệ, bắt đầu từ 0. Review.mp4 chỉ giữ hình gốc và giọng mới, không trộn nhạc hoặc âm gốc, không chèn chữ. Nếu câu vượt video, kiểm tra A1.json và chỉnh mốc trước khi xuất lại. Không dùng cho video có độ lệch PTS chưa xử lý. Khi không kèm video, có thể xuất riêng WAV và SRT.

## Tích hợp vào ứng dụng có sẵn

Gọi engine.parse(text) hoặc đọc JSON theo example/demo.json. Cấu hình vai, context, relations và voices trước khi gọi engine.translate(project) nếu cần. Gọi engine.render(project, folder, online=False, video=None, log=callback) ở worker. Kết quả là đường dẫn thư mục mới chứa session.json, S1.srt, S2.srt, A1.wav mono 24 kHz, WAV từng câu và A1.json. Dùng ID để nối lại từng clip A1 với câu tương ứng. Khi chuyển sang Review phim AI chỉ phát các clip riêng hoặc A1.wav, không phát chồng hai nguồn. Giữ riêng sessionId và revision tại ứng dụng chủ để loại phản hồi cũ.

Căn âm bằng FFmpeg atempo trong khoảng 0,90–1,10. Chỉ loại im lặng ở biên theo ngưỡng biên độ. Khi dùng TTS, câu tự dịch dài quá 120 ms có thể thử lời ngắn hơn. Kiểm tra text thực tế trong A1.json. Các đoạn chồng vẫn được trộn và cảnh báo. end_delta_ms so sánh kết thúc âm thanh với đích, không phải kết quả đo khẩu hình. Cần nghe lại những câu bị đánh dấu. Chưa có mã desktop gốc để gắn tự động, chưa kiểm thử cửa sổ Windows. Kiểm thử tự động dùng tín hiệu tổng hợp và phản hồi dịch mô phỏng.
