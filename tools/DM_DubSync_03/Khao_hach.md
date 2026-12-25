# Kết quả kiểm tra DM DubSync 0.3

## Phạm vi

So sánh ghép WAV cục bộ cùng thiết bị với v0.2. Xem baseline.json và current.json. Mỗi lượt dùng 24 tín hiệu điều biên mono 24 kHz PCM 16 bit, độ dài đích 920 và 1740 ms, tỷ lệ gốc 0,74–1,30, khoảng im lặng hai đầu 50/70 ms. Tạo trước dữ liệu, đo toàn bộ engine.render không gọi API hay xuất MP4. Mỗi bản chạy ba lần liên tiếp. Thời gian có thể thay đổi theo máy và tải hệ thống.

| Phép đo | 0.2 | 0.3 |
|---|---:|---:|
| Thời gian trung vị | 4,779 s | 1,997 s |
| Sai số tuyệt đối trung bình ở cuối clip | 58,42 ms | 57,71 ms |
| Sai số cuối lớn nhất | 340 ms | 324 ms |
| Độ trễ đầu lớn nhất theo ngưỡng tín hiệu | 10,04 ms | 4 ms |
| Số clip trong ngưỡng ±120 ms | 19/24 | 19/24 |

Thời gian giảm 58,2% trên bộ đo này. Đầu vào PCM chuẩn được đọc trực tiếp, không gọi FFmpeg để đổi định dạng thừa. Chỉ trộn theo mẫu khi có đoạn chồng. So sánh chồng lấn chỉ xét các đoạn còn hoạt động. Kết quả không thể suy ra tốc độ tạo giọng qua mạng. Năm đoạn vượt ngưỡng vẫn cần can thiệp. Một số đoạn riêng lẻ lệch nhiều hơn trước. Giới hạn tốc độ 0,90–1,10 được giữ để tránh kéo giọng quá mức.

Độ lệch cuối bằng thời điểm cuối tệp sau căn chỉnh trừ thời điểm đích. Độ trễ đầu đo từ vị trí đã đặt tới mẫu đầu có trị tuyệt đối lớn hơn 90. Cả hai đều không đo độ khớp môi người thật.

## Khảo hạch ngôn ngữ

13 kiểm thử trong tests.txt gồm FFmpeg đọc lại MP4, tách mẫu hình, bảo vệ sửa tay, từ điển, số, đơn vị, đại từ, phủ định, giữ lời đã chọn và lỗi dữ liệu. Dùng phản hồi giả lập cho AI. Không có kết quả đánh giá người nghe, kiểm thử API trực tiếp hay giao diện Windows. Bộ lọc quy tắc không thể chấm độ tự nhiên.

Để so sánh model trên phim thật, chọn cùng các câu có nhiều vai, số tiền, phủ định, nói nhanh, cảnh khuất miệng. Cố định SRT, cặp vai, từ điển và video. Lưu từng phương án ở thư mục riêng. Phát ngẫu nhiên cho người duyệt song ngữ, che tên model. Ghi riêng số câu sai nghĩa, sai quan hệ, thiếu chữ, chồng tiếng, đánh giá tự nhiên từ 1 đến 5, chi phí và thời gian. Ưu tiên sửa sai nghĩa trước khi so thời lượng. Chỉ kết luận model tốt hơn cho bộ phim đã thử.

## Lặp lại

Chạy python bench.py để đo 0.3. Khi có thư mục 0.2 bên cạnh, chạy python bench.py ../DM_DubSync_02 bằng cùng Python và FFmpeg. Dùng python -m unittest -v để chạy các bài kiểm thử.
