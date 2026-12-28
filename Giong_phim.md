# TunVN • Giọng phim tiếng Việt

Giải nén vào thư mục mới trên Windows có quyền ghi. Dùng Python 3.11 với Tk, FFmpeg và FFplay trong PATH. Chạy Cai_TTS.cmd chọn 4. Cần Internet để cài SDK và tải trọng số lần đầu. Nếu thành công, trình cài mở Thu_v3turbo.wav. Kênh v3turbo dùng Vieneu() mặc định theo SDK, cần kiểm tra phiên bản và giọng có sẵn trên máy.

Chạy Run.cmd, mở video có bản dịch S2, chọn Lồng tiếng → v3turbo → Giọng. Sửa câu mẫu và nhấn Nghe thử. Mỗi lượt thử mở tiến trình riêng, có thể cần chờ nạp model. Để phối nhiều vai, chọn các câu S2 cùng vai và chạy phạm vi Đang chọn, rồi lặp lại với vai khác. Không chọn Toàn bộ nếu cần giữ các vai trước.

Tên vai là gợi ý của TunVN. Tám cấu hình dùng các giọng khác nhau, chỉnh tốc độ, cao độ và độ ấm bằng FFmpeg. Không chứa bản ghi diễn viên. Câu ngắn trên Timeline có thể được điều chỉnh thời lượng nên hãy nghe lại. Nếu thiếu giọng trong SDK hãy chọn cấu hình khác.

Model https://huggingface.co/pnnbao-ump/VieNeu-TTS-v3-Turbo
