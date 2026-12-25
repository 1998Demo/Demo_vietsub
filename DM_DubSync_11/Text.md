## Chỉnh chữ trong v0.7

- Giải nén, chạy Run.cmd, chọn video rồi nhấn T Text ở hàng công cụ thứ hai. Có thể thử T1 ngay khi không có video. Nếu dùng SRT/JSON, mở SRT/JSON trước rồi chọn video.
- T1 là một lớp chữ riêng có nội dung và thời gian tính bằng mili giây. Mặc định 0–5000 ms. S1 và S2 khả dụng sau khi nạp câu. Chọn câu ở bảng chính trước khi mở Text. Định dạng áp dụng cả hàng, nội dung chỉ sửa câu đang chọn. Thời gian S1/S2 lấy từ SRT. Lời đọc không tự thay khi sửa chữ.
- Gõ chữ, bật Hiển thị lớp chữ, chọn phông có sẵn trên máy, cỡ từ 8 đến 240, nét đậm, nghiêng, gạch chân, viền, bóng, màu chữ, màu viền và vị trí theo %. Cỡ tính trên cạnh ngắn chuẩn 720. Nếu chữ sát mép, giảm cỡ hoặc đưa vị trí về 50%. Phông thiếu ký tự có thể bị thay thế.
- Chọn hiệu ứng Tĩnh, Mờ dần, Phóng to, Trượt lên, Trượt ngang hoặc Phát sáng. Các hiệu ứng vào thường kết thúc trong 360 ms đầu. Đặt Xem tại vào khoảng 100 ms sau đầu câu để thấy khác biệt. Preview là một khung hình, có nút ±100 ms. Màu viền ảnh hưởng màu phát sáng.
- Nhấn Áp dụng rồi Lưu JSON để giữ thiết lập. Đóng khi chưa áp dụng sẽ bỏ thay đổi. SRT thuần không lưu định dạng. Video xuất có chữ được ghi trực tiếp lên hình, không xóa được chữ đã dính sẵn vào hình gốc.
- Xuất MP4 · âm gốc tạo tệp mới ngay trong bảng Text, không yêu cầu SRT, WAV hoặc API. Nếu muốn giọng AI, áp dụng rồi đóng bảng và dùng Ghép giọng ngoài cửa sổ chính. Review.mp4 sẽ có các lớp chữ đã bật và A1. Không bật lớp chữ nào thì giữ cách xuất cũ.
- Cần FFmpeg có libass, libx264 và ffprobe. Gõ ffmpeg -filters và ffmpeg -encoders để kiểm tra. Dùng MP4 bắt đầu từ mốc 0. Chọn tên tệp đầu ra chưa tồn tại. Không ghi đè. Kiểm thử dùng FFmpeg thật và video thử trên Linux. Chưa kiểm tra thao tác Tk trực tiếp trên Windows.
