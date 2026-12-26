# DM Tool Editor 2.3

Editor độc lập theo ảnh tham chiếu. Mở thẳng vào không gian dựng. Gói này không có Classic, trình khởi động cũ hoặc bảng quy trình bảy bước. Phần đọc, kết xuất media và các bộ xử lý phụ đề, tiếng nói dùng lại mã Python đã có.

## Khởi chạy

- Trên Windows, giải nén toàn bộ vào thư mục có quyền ghi. Cài Python 3.11 có Tcl/Tk, thêm thư mục bin của FFmpeg có libass, H.264 và AAC vào PATH. Kiểm tra bằng `py -3 -m tkinter`, `ffmpeg -version`, `ffprobe -version`, `ffplay -version`. Mở Run.cmd hoặc chạy `py -3 app.py`.
- Trên Linux dùng `python3 app.py` với Tk và FFmpeg. ffplay phát âm thanh khi xem trước.
- Build_Windows.cmd là lệnh tùy chọn, cài PyInstaller từ mạng vào môi trường riêng và tạo dist/DMStudio/DMStudio.exe. Giữ cả thư mục dist/DMStudio. FFmpeg cài ngoài. Bản EXE chưa thử nghiệm trên Windows.

## Thao tác

1. Trong Media, nhập tệp hoặc quét một thư mục. Nhập tệp mở video đầu tiên khi chưa có video chính. Chọn thẻ hình rồi bấm Thêm vào Timeline. Video khác thay video chính sau khi xác nhận. Để nối nhiều video dùng Công cụ → Ghép video. Âm thanh thêm tại đầu phát vào A1 hoặc A3. Ảnh tạo lớp phủ tĩnh.
2. Phụ đề mở các công cụ nhập SRT, thêm chữ, tách lời, dịch và tạo giọng. Khi nhập SRT chọn No cho nguồn, Yes cho dịch. Nhập nguồn trước để ghép cặp theo thời gian. Chọn clip để sửa trực tiếp trong Inspector. Chữ có sẵn trong ảnh video cần được che trước khi đặt chữ mới. Nhấn Vẽ blur rồi kéo khung trên Player. Lưới căn chỉ hiện khi xem. Ảnh bìa lưu khung hiện tại ra PNG.
3. Ba hàng gọn hiển thị phụ đề, video và audio. Chi tiết mở các lớp riêng. Chấm tròn ở đầu track bật hoặc tắt cả khi xuất. Tắt âm tác động lên track âm thanh đang chọn hoặc A2 nếu đang chọn hình. A2 giữ âm nguồn khi đã tạo A1. Giảm hoặc tắt A2 để tránh nghe hai giọng.
4. Kéo clip hoặc mép clip để chỉnh thời gian. Ctrl + nhấn chọn nhiều clip. Chọn clip, nhấn thước ở vị trí cần cắt rồi Ctrl+B. Ctrl+Z và Ctrl+Y hoàn tác và làm lại trên timeline. Chỉnh video và âm thanh độc lập. Khoảng trống trên V1 là khung đen. Độ dài phiên bằng video chính. Lưu phiên là tùy chọn, giữ nguyên các tệp nguồn vì phiên tham chiếu đường dẫn. Chỉ mở phiên đáng tin cậy.
5. AI Edit → Mẫu lệnh chèn lệnh cục bộ, nhấn Gửi để thực hiện. Lệnh ngoài danh sách là câu hỏi AI. Chọn API, nhập nhà cung cấp, ID model và key. Câu hỏi và lời S1/S2 hiện hành sẽ gửi tới nhà cung cấp. Dịch và kiểm duyệt gửi các câu kèm ngữ cảnh. API có thể tính phí. Key nhập chỉ giữ trong bộ nhớ. Không nhập key vào câu hỏi.
6. Xuất mở thiết lập tên, kích thước cạnh ngắn, FPS, CRF. Hàng đợi → + Bản hiện tại lưu bản sao cấu hình ở thời điểm thêm để xuất tuần tự theo kích thước và FPS gốc. Chọn đường dẫn mới cho từng bản rồi bấm Chạy hàng đợi. Giữ ứng dụng mở và tệp nguồn tại chỗ đến khi hoàn tất. Hàng đợi chỉ tồn tại trong phiên.

## Tùy chọn

- OCR cần Tesseract và gói ngôn ngữ phù hợp, mặc định chi_sim. Quét 3 hình/giây ở 36% dưới khung. Phụ đề nhúng đọc luồng chữ đầu. Whisper tiếng Trung cần bản Python, `py -3 -m pip install faster-whisper` và thư mục model CTranslate2 cục bộ. Kiểm tra thủ công các câu thiếu.
- Cai_TTS.cmd tải và cài từng kênh Piper, Kokoro hoặc VieNeu qua mạng với Python. Xem nguồn và điều kiện sử dụng model trước khi cài. Chọn nhóm câu của từng vai rồi chạy TTS. WAV và cache nằm trong DMStudioAudio tại thư mục người dùng. Căn thời lượng không thay đổi chuyển động miệng.
- AI trả lời câu hỏi bằng văn bản. Chưa hỗ trợ MCP, tải từ URL, nhập dự án CapCut, đăng nhập tài khoản, đăng tải lên nền tảng hoặc tự thực thi chuỗi lệnh AI. Video dài và nhiều clip có thể cần chờ trộn tiếng hoặc chạm giới hạn dòng lệnh trên Windows.

## Kiểm thử

Chạy `python -m unittest discover -v` trong thư mục ứng dụng. Kiểm thử GUI cần màn hình, FFmpeg và ffprobe. Bộ kiểm thử dùng WAV mẫu cho phần cache, không gọi dịch vụ trả phí.

## Điều chỉnh trong bản 2.2

- Rê chuột lên nút biểu tượng để xem tên. Hai mũi tên cong trên timeline hoàn tác và làm lại. Chọn clip để mở Inspector, kéo thanh trượt hoặc nhập số. Đặt lại khôi phục thông số của clip đang chọn và giữ nguyên nội dung, thời gian.
- V1 cho phép phóng hình từ 100 đến 250%. Khi đã phóng, Tâm X và Tâm Y điều khiển vị trí vùng cắt. Lật ngang và ba mẫu màu tác động riêng lên clip. Kiểm tra lại vùng che sau khi phóng hoặc lật vì lớp che nằm theo tọa độ của khung xuất.
- S1, S2 và T1 có căn trái, giữa, phải, đặt trên hoặc dưới, giãn chữ và độ đục. Nút sao chép kiểu áp dụng lên cả track. Đặt lại không xóa lời thoại.
- Âm thanh có thời gian tăng và giảm âm lượng từ 0 đến 5000 mili giây ở hai đầu clip. Nếu hai khoảng giao nhau, cả hai cùng tác động. Cường độ mờ được chỉnh khi chọn vùng Blur trong chế độ làm mờ.
- Trên màn hình hẹp có thể kéo vạch phân cách, cuộn Inspector và mở Chi tiết để chọn từng lớp.
Bản 2.2 kèm 40 biểu tượng SVG trong assets và ảnh PNG nhúng trong icons.py. Thanh bên tự thu nhỏ khi thiếu chiều cao. Rê chuột lên biểu tượng để đọc tên.

## Giao diện 2.3

Bấm tên theme có chấm màu trên thanh tiêu đề bên phải. Menu có 13 theme tối và 3 theme sáng, mặc định Gruvbox Material. Bấm tên để đổi ngay, nhấn Esc hoặc bấm ngoài để đóng. Chọn Tùy chỉnh màu & phong cách để chọn màu nhấn, nền, thanh công cụ, bảng điều khiển, ô nhập và hai màu chữ. Đặt lại rồi Áp dụng để khôi phục bảng màu gốc. Chọn theme khác sẽ thay phần tùy chỉnh trước đó.

Tùy chọn được ghi trên máy ở ~/.dm_editor/theme.json (Windows dùng thư mục người dùng). Theme chỉ thay đổi giao diện. Màu phụ đề, nội dung video, hình icon và màu phân biệt clip được giữ riêng. Bảng màu được phối theo ảnh tham chiếu. Panel và timeline khởi tạo theo kích thước cửa sổ, có thể kéo thanh phân cách để chỉnh.
