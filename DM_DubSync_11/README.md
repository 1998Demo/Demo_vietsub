# DM DubSync 0.11 • Chỉnh trực tiếp trên màn hình chính

1. Giải nén vào thư mục mới và mở Run.cmd. Chọn Mở SRT / JSON rồi mở S01E485/session.json để thử. Nếu mở SRT tiếng Việt, chọn Có. Chọn video gốc để xem trên hình thật. Nếu chưa chọn video, bản xem trước dùng nền trơn.
2. Thanh S2 · Bản dịch luôn nằm ngay dưới danh sách câu. Chọn phông, cỡ, đậm, nghiêng, gạch chân, hiệu ứng, màu chữ, màu viền, độ dày viền, bóng và tọa độ X/Y. Thông số hợp lệ được ghi vào phiên ngay. Không cần mở hộp thoại hoặc nhấn Áp dụng. Đổi thông số tự bật S2. Bỏ dấu chọn S2 để ẩn.
3. Nhấp một lần vào ô Bản dịch để đặt con trỏ trong vùng nhập bên dưới. Sửa nội dung ở đó. Chữ chỉ đổi ở câu hiện tại, kiểu chữ áp dụng cả hàng S2. Giữ riêng lời đọc và chữ gốc. Preview bên phải là ảnh tại một mốc trong câu, tự làm mới sau khi ngừng nhập khoảng 150 ms cộng thời gian FFmpeg dựng hình. Chỉ câu đang chọn được xem trong S2.
4. Chọn Lưu JSON nếu muốn giữ lại sau khi đóng chương trình. S2 nâng cao cho phép nhập font TTF/OTF, xem mốc khác, xuất ASS hoặc MP4. Dùng Ghép giọng khi cần video lồng tiếng. SRT không lưu kiểu chữ. Cập nhật vai dành cho thông tin nhân vật.
5. Chạy python -m unittest discover để thử. Đã kiểm tra liên kết biến Tcl, giữ dữ liệu giữa các câu và kết quả FFmpeg trên Linux. Chưa thử trực tiếp GUI Windows.

# DM DubSync 0.9 • Ba kênh tạo giọng tiếng Việt

## Cài đặt trên Windows
1. Giải nén toàn bộ vào thư mục có quyền ghi. Dùng Python 3.11 64-bit có Tk, FFmpeg và ffprobe trên PATH. Với Kokoro cài thêm Git. Chạy Cai_TTS.cmd, chọn 1 Piper, 2 Kokoro hoặc 3 VieNeu. Lặp lại với kênh khác tùy nhu cầu. Tập lệnh tạo môi trường .tts riêng, tải phụ thuộc, thử tạo WAV và mở file thử nếu thành công. Cần Internet để tải thư viện và trọng số. Nếu cần quyền tải model, làm theo trang của nhà phát hành. Kiểm tra giấy phép từng model trước khi sử dụng thương mại.
2. Mở Run.cmd rồi mở S01E485/session.json hoặc bản dịch của bạn. Chọn video nếu cần xuất hình. Trong danh sách cạnh Ghép giọng, chọn kênh thay cho WAV có sẵn. Nhấn Giọng theo vai, chọn tab tương ứng, đặt preset cho từng vai và Áp dụng giọng. Ô Voice ID API dành riêng cho OpenAI. Lưu JSON để giữ preset. Mỗi lần ghép dùng một kênh. Chọn kênh ngay trong danh sách chính, tab cài đặt chỉ điều chỉnh giọng.
3. Nhấn Ghép giọng. Mở Review.html trong thư mục DM_ vừa tạo để nghe từng câu. Nếu có va chạm hoặc lệch cuối trên 120 ms, hệ thống giữ WAV và báo ID cần sửa trước khi xuất MP4. Có thể chỉnh lời đọc độc lập với chữ. Tránh dùng lại trên video đã có chữ Việt gắn vào hình. TTS cục bộ không dùng API dịch. Dịch và rà hình qua OpenAI vẫn là tính năng riêng có phí.
4. WAV gốc được lưu trên máy trong TTS_cache theo kênh, preset và nội dung. Xóa cache khi nâng cấp model hoặc muốn tạo lại. Trạng thái trong bảng chỉ kiểm tra môi trường Python, hãy nghe WAV thử để xác nhận cài thành công. Model, thư viện và video nguồn không kèm trong ZIP.

## Chạy bằng dòng lệnh
    python channels.py install piper
    python channels.py test piper
    python cli.py S01E485/session.json --local piper --folder ketqua
    python cli.py S01E485/session.json --local kokoro --video phim.mp4 --folder ketqua
    python cli.py S01E485/session.json --local vieneu --folder ketqua

Thay piper bằng kokoro hoặc vieneu để cài và thử. Xem danh sách preset VieNeu bằng lệnh Windows dưới đây rồi gõ tên trong Giọng theo vai.

    .tts\vieneu\Scripts\python.exe channels.py voices vieneu

## Nguồn công khai và giới hạn

- Piper CPU dùng piper-tts 1.x có synthesize_wav. Hai preset vi_VN-vais1000-medium và vi_VN-vivos-x_low. https://github.com/OHF-Voice/piper1-gpl và https://huggingface.co/rhasspy/piper-voices
- Kokoro Vietnamese dùng bản tinh chỉnh qua KokoroVietnamese trên CPU. https://github.com/iamdinhthuan/Kokoro-Vietnamese và https://huggingface.co/contextboxai/Kokoro-Vietnamese
- VieNeu dùng Vieneu(backend="onnx") với model mặc định của SDK, mục tiêu v3 Turbo. https://pypi.org/project/vieneu/
- Các phụ thuộc có thể đổi khi nhà phát hành cập nhật. Đây là mã tích hợp preset, không nhân bản giọng. Đã chạy Piper vais1000 thật trên Linux, kiểm thử hai adapter còn lại bằng đối tượng mô phỏng. Chưa chạy trên Windows. Phiên mẫu dùng cho biên tập, chưa căn khớp mọi câu. Các mục 0.8 bên dưới mô tả chức năng kế thừa. Thay thao tác bật TTS qua API bằng chọn OpenAI API.

# DM DubSync 0.8 | Biên tập, dịch và lồng tiếng Trung → Việt

## Bắt đầu trên Windows

1. Giải nén vào thư mục có quyền ghi. Dùng Python 3.11 hoặc 3.12 có Tkinter. Cài FFmpeg và ffprobe vào PATH. Chạy Run.cmd. Nếu cửa sổ không hiện, chạy py -3 app.py trong thư mục đã giải nén để đọc lỗi.
2. Thử ngay bằng S01E485/session.json rồi Chọn video và chọn S01E485_vietsub.mp4 ban đầu. Phiên có 20 đoạn đã biên tập và lớp chữ Việt bật sẵn. Ba giọng onyx, nova, echo là gợi ý theo vai A, B, C. Có thể thay Voice ID ở từng vai. Không dùng MP4 đã chèn thêm phụ đề Việt vì sẽ trùng chữ.
3. Với phim mới, mở SRT tiếng Trung trước, sau đó chọn video. Nếu chưa có SRT, chọn video ngay khi mở ứng dụng và nhấn Quét lời ZH. Tính năng tùy chọn này cần chạy py -3 -m pip install faster-whisper và chọn thư mục mô hình đa ngôn ngữ định dạng CTranslate2 có sẵn trên máy. Không tự tải mô hình. Quét dùng CPU, chỉ nghe âm thanh tiếng Trung, không OCR. Nhạc hoặc tiếng chồng có thể làm nhận dạng sai.
4. Khi đã có phiên, Quét lời ZH so với nguồn theo thời gian, cho chọn câu cần bổ sung. Nếu không cài mô hình, dùng Đối chiếu SRT với bản nghe độc lập. Nghe lại trước khi thêm. Gán đúng vai, người nghe, xưng hô, bối cảnh. Nhấn Áp dụng. Nếu đổi câu gốc, xác nhận xóa phần dịch cũ chưa sửa để tránh dùng sai thoại.
5. Đặt OPENAI_API_KEY trong môi trường và mở lại chương trình từ môi trường đó nếu cần gọi dịch hoặc TTS có phí. Không ghi khóa vào phiên. Dịch + soát dùng hai lượt. Rà hình AI gửi thêm ảnh trích. Dịch bù chỉ sửa ô thiếu hoặc lỗi, giữ nguyên nội dung hợp lệ đã sửa. Lưu JSON khi muốn tiếp tục sau. Phiên mẫu đánh dấu manual để giữ lời đã biên tập. Muốn thử dịch mới hãy mở S01E485_ZH.srt thay cho JSON.
6. Chọn Tạo TTS qua API và Ghép giọng. Mô hình giọng mặc định nhận gợi ý nhịp theo mốc và trường delivery tùy chọn ở từng dòng JSON. Nếu dùng WAV tự thu, bỏ chọn TTS và đặt 0001.wav, 0002.wav… theo ID cạnh JSON. Với SRT mới, mọi vai ban đầu đều là A, cần tự phân vai. Không có nhận dạng danh tính người nói tự động.
7. Xem Review.html trong thư mục DM_ mới. GUI và CLI dừng trước khi xuất MP4 nếu tiếng chồng nhau, vượt video hoặc lệch cuối quá 120 ms. WAV vẫn được giữ để nghe. Rút gọn lời đọc hoặc sửa mốc mở và ngừng môi theo video rồi ghép lại. Khi sát câu sau, phần mềm thử tăng nhịp có giới hạn, tổng hệ số đặt tối đa 1,16. Không cắt âm cuối. Giọng thay âm thanh gốc trong Review.mp4, chưa tách nhạc nền. Không chỉnh hình miệng.
8. Khi tích hợp với mã khác, gọi engine.render với strict=True để bật chặn xuất. Chạy py -3 -m unittest discover để kiểm tra. tests.txt là kết quả trên Linux với dịch vụ giả lập và WAV kiểm thử, không đánh giá chất lượng phát âm hay độ chính xác ngữ nghĩa.

## Chỉnh chữ trong v0.7

- Giải nén, chạy Run.cmd, chọn video rồi nhấn T Text ở hàng công cụ thứ hai. Có thể thử T1 ngay khi không có video. Nếu dùng SRT/JSON, mở SRT/JSON trước rồi chọn video.
- T1 là một lớp chữ riêng có nội dung và thời gian tính bằng mili giây. Mặc định 0–5000 ms. S1 và S2 khả dụng sau khi nạp câu. Chọn câu ở bảng chính trước khi mở Text. Định dạng áp dụng cả hàng, nội dung chỉ sửa câu đang chọn. Thời gian S1/S2 lấy từ SRT. Lời đọc không tự thay khi sửa chữ.
- Gõ chữ, bật Hiển thị lớp chữ, chọn phông có sẵn trên máy, cỡ từ 8 đến 240, nét đậm, nghiêng, gạch chân, viền, bóng, màu chữ, màu viền và vị trí theo %. Cỡ tính trên cạnh ngắn chuẩn 720. Nếu chữ sát mép, giảm cỡ hoặc đưa vị trí về 50%. Phông thiếu ký tự có thể bị thay thế.
- Chọn hiệu ứng Tĩnh, Mờ dần, Phóng to, Trượt lên, Trượt ngang hoặc Phát sáng. Các hiệu ứng vào thường kết thúc trong 360 ms đầu. Đặt Xem tại vào khoảng 100 ms sau đầu câu để thấy khác biệt. Preview là một khung hình, có nút ±100 ms. Màu viền ảnh hưởng màu phát sáng.
- Nhấn Áp dụng rồi Lưu JSON để giữ thiết lập. Đóng khi chưa áp dụng sẽ bỏ thay đổi. SRT thuần không lưu định dạng. Video xuất có chữ được ghi trực tiếp lên hình, không xóa được chữ đã dính sẵn vào hình gốc.
- Xuất MP4 · âm gốc tạo tệp mới ngay trong bảng Text, không yêu cầu SRT, WAV hoặc API. Nếu muốn giọng AI, áp dụng rồi đóng bảng và dùng Ghép giọng ngoài cửa sổ chính. Review.mp4 sẽ có các lớp chữ đã bật và A1. Không bật lớp chữ nào thì giữ cách xuất cũ.
- Cần FFmpeg có libass, libx264 và ffprobe. Gõ ffmpeg -filters và ffmpeg -encoders để kiểm tra. Dùng MP4 bắt đầu từ mốc 0. Chọn tên tệp đầu ra chưa tồn tại. Không ghi đè. Kiểm thử dùng FFmpeg thật và video thử trên Linux. Chưa kiểm tra thao tác Tk trực tiếp trên Windows.
## Khắc phục thiếu lời thoại Trung → Việt

1. Sao lưu phiên cũ. Chạy Run.cmd hoặc python app.py. Mở JSON đang sửa. Nếu chỉ có SRT gốc, mở SRT rồi chọn Dịch + soát. Đừng mở bản dịch tiếng Việt làm nguồn.
2. Câu cần kiểm tra chuyển qua các dòng có vấn đề. Đỏ là ô bản dịch hoặc lời đọc thiếu, còn chữ Hán, lẫn nhãn nhân vật hay chỉ có dấu câu. Vàng là dấu hiệu cần xem lại, không tự kết luận sai. “Đủ hai ô” không có nghĩa là đúng hết ý hay đã tìm thấy mọi câu trong video.
3. Đối chiếu SRT dùng một bản ghi độc lập bằng tiếng gốc từ cùng bản phim, cùng mốc bắt đầu. Các dòng trống mốc hoặc khác văn bản là gợi ý. Nghe lại video, chỉ chọn những dòng thực sự thiếu. Dòng khác lời cùng mốc có thể do cách tách câu khác nhau. Nên chỉnh trực tiếp câu hiện có nếu chỉ sai một phần. Thêm xong kiểm tra lại vai và thời gian. Hệ thống giữ ID cũ và cấp ID mới cho câu thêm. Lưu JSON để giữ liên kết WAV, không đánh lại số theo thứ tự dòng.
4. Dịch bù chỉ gửi yêu cầu dịch các ID lỗi kèm ngữ cảnh văn bản. Giữ ô hợp lệ còn lại. Ô chứa chữ Hán có thể bị thay ngay cả khi sửa tay, nên sao lưu trước. Không dùng Dịch bù để sửa sắc thái khi cả hai ô đã đủ. Sửa hai ô bằng tay hoặc dùng Dịch + soát để duyệt lại. Trường hợp bản dịch viết tay, kiểm tra gợi ý trong Review.html sau khi ghép. Không gõ NV1 vào lời tiếng Việt, đặt vai ở ô riêng.
5. Không ghép khi còn lỗi thiếu ô. Một nhóm dịch hoặc duyệt có tối đa ba lượt API tính cả hai lần thử lại. Lỗi mạng/quyền/hạn mức cần khắc phục riêng. Dịch bù không tự dựng lại các WAV có sẵn. Bật TTS qua API hoặc thu lại đúng ID. Không dùng lại WAV của phim khác.
6. Thử ngoại tuyến bằng kiem_tra/phien.json và bấm Đối chiếu SRT, chọn kiem_tra/doi_chieu.srt. Dự kiến có câu 嗯 ở 2,100–3,150 giây. Câu 1 cần xem lại sắc thái và câu 2 thiếu lời đọc. Đây là dữ liệu dựng để kiểm tra, không phải nội dung trích xuất từ phim người dùng.

### Nếu nguồn không có SRT độc lập

Có thể dùng script tùy chọn với thư viện faster-whisper và thư mục mô hình đã có trên máy. Cần cài thêm gói này trong môi trường Python riêng nếu muốn dùng. Không bắt buộc khi đã có SRT đối chiếu.

    python transcript.py phim.mp4 thu_muc_model doi_chieu.srt --language zh

Script đọc âm thanh, không đọc chữ dính vào hình. Nhận dạng có thể sai hoặc thiếu, nhất là nhạc lớn và lời chồng. Hãy đối chiếu với bản phim gốc. Các bài kiểm thử dùng phản hồi AI giả lập, chưa chạy nhận dạng thực, API trực tiếp hoặc giao diện Windows.
## Thương hiệu cá nhân

1. Giải nén toàn bộ. Chạy Preview.cmd trên Windows hoặc python preview.py. Chế độ xem thử lặp lại mỗi 4 giây, mô phỏng các mốc tiến độ và không gọi API. Bấm Esc để đóng.
2. Mặc định dùng chữ DM được vẽ trong identity.py. Để thay bằng logo cá nhân, đặt PNG nền trong suốt vào brand/logo.png và mở lại. Khuyên dùng ảnh 432 × 336 px với nội dung nằm giữa, hoặc ảnh vuông 336 × 336 px. Ảnh được thu nhỏ theo hệ số nguyên trong khung 108 × 84 px, giữ tỷ lệ. Tệp thiếu, không hợp lệ hoặc vượt 2048 px mỗi chiều sẽ dùng lại biểu trưng DM.
3. Sửa brand/identity.json bằng trình soạn thảo UTF-8. Trường name là thương hiệu, tagline là dòng phụ, hotline là số điện thoại và accent là màu dạng #RRGGBB. Giữ nguyên dấu ngoặc kép. Khởi động lại sau khi sửa.
4. Mở Run.cmd để sử dụng thật. Không cần video minh họa để chương trình hoạt động. Thời gian khởi động phụ thuộc thiết bị và tiến độ thực. Chạy python -m unittest -v để kiểm tra mã nguồn.
## Khởi động nhanh

Giải nén toàn bộ rồi mở Run.cmd trên Windows. Cần Python 3.10+ có Tk. Thử python -m tkinter để kiểm tra Tk. Có thể chạy python app.py từ terminal để xem lỗi. Trình khởi động không tải hoặc cài phần mềm và không gửi dữ liệu mạng.

- Kéo cửa sổ để di chuyển. Esc để đóng khi khởi động. Sau khi nạp trình biên tập, chương trình thử chạy ffmpeg và ffprobe với -version, tối đa 6 giây mỗi lệnh. Hai kiểm tra này không kiểm chứng tất cả codec hoặc API.
- Thiếu công cụ thì xem Chi tiết và chọn Chỉ sửa lời để biên tập hoặc dịch văn bản. Khi đã cài công cụ, chọn Thử lại. Nếu vừa thay PATH hệ thống, thoát và chạy lại từ cửa sổ mới để nhận PATH mới.
- Thanh phần trăm dùng trọng số từng phần, không dự báo thời gian. Vạch dừng khi chưa có kết quả. Sóng âm tiếp tục chạy trong lúc chờ. 100% sau khi bộ biên tập dựng xong. Không chèn thời gian chờ để kéo dài hoạt ảnh.
- Để giảm chuyển động, mở Command Prompt trong thư mục, gõ set DM_REDUCED_MOTION=1 rồi chạy python app.py. Sóng đứng yên, tiến độ nhảy theo mốc.
- startup.py giữ cửa sổ Tk, hàng đợi và lịch vẽ theo đồng hồ đơn điệu, hướng tới 60 lần/giây. editor.py dựng giao diện theo từng phần trên luồng Tk. Khi ghép với ứng dụng Tk khác, chỉ dùng một Tk và một mainloop. Thay editor.build bằng hàm tạo widget từng bước, yield số tăng dần trong khoảng 0–1. Không chạy tác vụ I/O dài trong hàm dựng giao diện.
- Chạy python -m unittest -v để chạy bộ kiểm thử. tests.txt ghi kết quả trên Linux, có kiểm tra thật FFmpeg và ffprobe, phần vẽ dùng đối tượng mô phỏng Canvas. Chưa đo FPS hay thử bản Windows thực. Video minh họa dựng từ lệnh vẽ của Artwork, thời gian bước mô phỏng. Bản này tích hợp với DubSync Python độc lập.

Tiện ích Python độc lập. Dùng Python 3.10+ có Tk và FFmpeg kèm ffprobe trên PATH. Không cần cài thêm thư viện pip. Tải công cụ từ https://www.python.org/downloads/ và https://ffmpeg.org/download.html nếu cần.

## Chạy thử không mất phí

1. Giải nén cả thư mục, mở Run.cmd trên Windows hoặc chạy python app.py.
2. Mở example/demo.json và nhấn Ghép giọng. Để trống hai ô tùy chọn AI. Hai WAV là tiếng thử để kiểm tra mốc thời gian, không phải giọng người.
3. Mở Review.html trong thư mục DM_... được tạo bên cạnh tệp. Các WAV cần nằm cùng thư mục với báo cáo. Câu đầu cố ý dài để thử cảnh báo.

Có thể chạy dòng lệnh trong thư mục đã giải nén

    python cli.py example/demo.json
    python -m unittest -v
    python bench.py

## Quy trình khuyến nghị cho từng phim

1. Mở SRT gốc UTF-8. Chọn video MP4 có trục thời gian bắt đầu từ 0. SRT đánh số nội bộ theo thứ tự, bắt đầu từ 1. A và B là giá trị tạm. Chọn từng câu, điền người nói và người nghe, nhấn Áp dụng, sau đó điền Voice ID và quy tắc xưng hô theo chiều người nói → người nghe. Ví dụ chị gọi em và em gọi chị là hai quan hệ khác nhau. Chỉ định thủ công các vai. Không có tự phân vai, OCR hay tách giọng từ phim.
2. Điền bối cảnh và tên riêng. Chọn Từ điển để mở bản JSON do bạn soạn theo example/terms.json, mỗi cụm gốc ứng với một bản dịch chuẩn. Nạp từ điển sẽ thay toàn bộ từ điển hiện có.
3. Dịch + soát dùng hai lượt. Lượt đầu dịch theo nhóm có các câu lân cận. Lượt sau đối chiếu câu gốc, bản nháp và cảnh báo. Kiểm tra các cảnh báo bằng cách chọn từng câu. Tiếng Việt có thể lược đại từ hoặc viết số bằng chữ, nên cảnh báo chỉ là gợi ý. Việc đổi chủ thể hoặc sai nghĩa vẫn có thể lọt qua. Thay đổi thủ công Bản dịch hoặc Lời đọc sẽ bảo vệ cả cặp. Muốn dịch lại, xóa cả hai và bấm Áp dụng. Luôn điền đủ hai trường trước khi ghép.
4. Rà hình AI là tùy chọn khi dịch với video. Mỗi câu trích tối đa 30 ảnh 240 × 240, có khoảng đệm 200 ms hai bên, gửi kèm văn bản đến dịch vụ AI. Khoảng phát âm ước lượng chỉ dùng khi đạt điều kiện trong review.hints. Nếu thiếu căn cứ sẽ dùng SRT hoặc mốc nhập tay. Điền mốc mở và ngừng theo mili giây tuyệt đối để ưu tiên chỉnh thủ công. Sau khi đổi video nên rà lại. Không đo từng âm vị hoặc sửa hình môi. Xem kỹ cảnh cắt nhanh, nói ngoài hình và nhiều người cùng xuất hiện.
5. Lưu JSON trước khi tạo giọng để tránh dịch lại. Dùng thư mục riêng cho từng phim. Để tạo TTS, chọn Tạo TTS qua API rồi bấm Ghép giọng. Khi tắt, phải đặt sẵn WAV từng câu như 0001.wav, 0002.wav... cạnh phiên đã mở. Sau khi sửa lời cần tự thay WAV tương ứng nếu ở chế độ này.
6. Xem Review.html, nghe từng câu, so với Review.mp4 nếu có. Không cắt mất cuối câu để đạt chỉ số. Nếu vượt 120 ms, ưu tiên biên tập lại lời, giữ đủ nghĩa và kiểm tra mốc trước khi ghép lại. Câu nhiều nghĩa cần người duyệt. Đổi mốc miệng chỉ tác động A1, giữ mốc S1/S2. Điều chỉnh timecode phụ đề trong SRT đầu vào nếu cần.

## Dịch vụ tùy chọn và chi phí

Đặt OPENAI_API_KEY trong môi trường của tiến trình, không đưa khóa vào mã hoặc JSON. Tên cấu hình mặc định DM_TRANSLATE_MODEL=gpt-4o-mini, DM_REVIEW_MODEL theo model dịch, DM_TTS_MODEL=gpt-4o-mini-tts là lựa chọn cấu hình kế thừa, chưa xếp hạng. Cần model tương thích chat/completions với JSON, hỗ trợ ảnh nếu bật rà hình và audio/speech xuất WAV cho TTS. Kiểm tra quyền truy cập trước khi chạy. Mỗi lượt có thể phát sinh phí. Chỉ gửi dữ liệu bạn được phép sử dụng.

Dịch gửi lời thoại, bản nháp, thuật ngữ, bối cảnh, thông tin vai. Mỗi lượt tối đa 16 câu khi dịch, 10 câu khi soát chữ hoặc 2 câu khi rà ảnh. Tạo giọng gửi lời đọc, có thể gọi biên tập thêm với câu gốc, từ điển và ngữ cảnh nếu lệch thời lượng. Tối đa ba phương án giọng mỗi câu mỗi lượt. Cache WAV nằm trong cache/ cạnh phiên. Hãy xóa khi không cần. Mỗi nhóm dịch và duyệt có thể thử lại tối đa hai lần cho ID thiếu hoặc nội dung không hợp lệ. Không tự thử lại với lỗi mạng hoặc lỗi HTTP. Thiếu mạng, model, khóa hoặc hạn mức có thể làm gián đoạn lượt chính.

Ví dụ CLI có phí, bước đầu chỉ lưu bản dịch để duyệt trước. Xóa --frames nếu không gửi ảnh.

    python cli.py session.json --glossary terms.json --translate --frames --video phim.mp4 --text-only ban_duyet.json
    python cli.py ban_duyet.json --tts --video phim.mp4

## Tích hợp DM Tool

Gọi engine.parse(srt_text), thiết lập context, relations, voices, glossary và speaker/listener theo từng dòng. Chạy review.detailed(project,video=None) để chỉ gửi văn bản, hoặc truyền đường dẫn video khi được phép gửi ảnh. Dùng engine.render(project,folder,online=False,video=None,log=callback) trên worker. Kết quả trả về là thư mục mới chứa S1.srt, S2.srt, A1.wav mono 24 kHz, các clip WAV, A1.json, session.json và Review.html. Nạp session.json kết quả để dùng đúng lời đã chọn. original_dub giữ lời trước khi thay. Chỉ phát một trong hai nguồn A1 tổng hoặc clip theo ID. Chuyển tab bằng phiên và revision của ứng dụng chủ. Không phát kết quả cũ khi người dùng đổi phim.

Review.mp4 được tạo nếu video có luồng hình tương thích và không có câu vượt thời lượng. Đây là bản đối chiếu hình và giọng A1, không bao gồm tiếng nền, âm thanh gốc hay chữ mới. Kiểm tra PTS nguồn, chỉnh dữ liệu về điểm bắt đầu 0 trước khi đưa vào. Nếu file dài, để đủ dung lượng cho thư mục tạm và WAV đầu ra. Chưa có tích hợp trực tiếp với desktop của người dùng.
