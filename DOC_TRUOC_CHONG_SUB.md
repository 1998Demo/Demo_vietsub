# Sửa chồng phụ đề · TunVN Editor 2.3

Giải nén riêng, chạy Run.cmd theo README. Không chép đè bản có chế độ Ghi đè S1. Bản 2.3 giữ S1 nguồn và S2 đích. Chọn Phụ đề → Chỉ hiện bản dịch S2. Ctrl+Z để hoàn tác. Sau khi dịch hoặc sửa thành công, S1 tự ẩn, kể cả khi chỉ dịch được một phần. Kiểm tra các câu thiếu trước khi xuất vì các khoảng thiếu S2 sẽ trống. Bật lại S1 khi cần đối chiếu.

Ở dự án cũ bật cả hai lớp, nếu thời điểm đầu và cuối trùng nhau cùng nội dung sau chuẩn hóa hoa thường, khoảng trắng và dấu câu cuối, trình xuất bỏ qua lớp S1 trùng. Chữ khác nghĩa hoặc khác thời gian không bị tự xóa. Khi hai lớp khác nhau vẫn đè lên nhau, dùng nút Chỉ hiện bản dịch S2.

Nếu S1 đã bị ghi đè, khôi phục từ SRT gốc hoặc xác minh từng câu bằng audio và chữ trên phim. Ở S01E166.mp4 khoảng 00:18, kiểm tra lại điểm vào và ra trước khi sửa. Câu nguồn trong ảnh là 剩下的多是伤马. Cách dịch đề xuất là “Số còn lại phần lớn là ngựa bị thương.” Không thay thế toàn phim theo một khung hình.

## Yêu cầu cho Antigravity ở đúng mã nguồn bản trong ảnh

Kiểm tra mọi lớp Preview và filter graph xuất của S01E166.mp4 ở 00:18. Ghi ID, nội dung, khoảng thời gian, visibility và đường render của S1, S2, overlay đang sửa, ASS và chữ có sẵn trong video. Bật Xem gốc để phân biệt chữ cứng. Tắt lần lượt S1, S2. Nếu một lớp vẫn vẽ hai lần, kiểm tra chữ đã burn trong proxy/ASS rồi được vẽ lần nữa trên Canvas. Tái tạo proxy sạch nếu cần.

Ghi đè S1 phải lưu nguồn bất biến theo cue ID, cập nhật đúng clip S1, loại bản sao S2 liên kết khỏi đường render mà không xóa dữ liệu. Tạo S2 phải giữ nguồn S1 nguyên văn và mặc định chỉ hiện S2. Dùng một bộ chọn lớp cho Preview, Play, Pause, ảnh chụp và Export. Không làm thay đổi T1, Audio, Blur, timecode, clip độc lập hoặc câu sửa tay. Không tự viết hoa từng từ trong nội dung dịch. Khi người dùng bật Song ngữ, hiển thị hai ngôn ngữ ở vùng riêng và bỏ lớp giống nhau. Vô hiệu hóa cache overlay cũ sau dịch lại, Undo và tải dự án.

Nếu S1 đã mất bản gốc, không dùng S1 tiếng Việt để dịch Trung–Việt. Phục hồi từ bản sao, OCR vùng sub hoặc nghe lại đoạn cần sửa. Hiển thị cảnh báo tại chỗ khi chưa đủ dữ liệu. Kiểm tra 33 dòng khi dịch thiếu 1 dòng, dịch lại riêng, chuyển chế độ, lưu mở lại và xuất MP4. So sánh ảnh tại cùng timestamp. Không tự mở bảng kết quả AI. Báo rõ phiên bản, thay đổi, kết quả trước/sau và giới hạn chưa xác minh.
