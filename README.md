# Dịch Video (Trung → Việt)

    ./run.sh        # tự mở http://127.0.0.1:8765

1. **Cài đặt LLM**: mặc định dùng gói Claude tháng của bạn qua lệnh `claude` (Claude Code) đã đăng nhập trên máy, không cần key.
   Chưa đăng nhập thì chạy `claude`, gõ `/login`. Hoặc chọn nhà cung cấp khác rồi dán API key.
   Có tài khoản ChatGPT (kể cả gói Free và Go) thì chọn nhà cung cấp ChatGPT: app gọi lệnh `codex` chính thức của OpenAI, đăng nhập bằng `codex login`.
   Hai cách này chỉ dành cho chính bạn dùng trên máy mình; nếu phát hành app cho người khác thì hãy dùng API key.
2. **Tải video lên** hoặc dán link (Bilibili, TikTok, YouTube, Weibo, Douyin...): app tự đọc phụ đề trên hình (OCR), nghe lời thoại (Whisper), tìm logo/watermark rồi dịch.
   Video kể chuyện bằng chữ đặt khắp hình cũng được: app đọc cả lời thoại, lời kể, bảng tên, tiêu đề, xóa chữ gốc rồi viết chữ Việt vào đúng chỗ đó, cùng màu.
   App tự nhận ra loại video này; nếu nhận nhầm thì vào thẻ Bối cảnh, mục "Nhận diện lại từ đầu", chọn "Đọc mọi chữ trên hình" hoặc "Chỉ đọc dải phụ đề".
3. Muốn có **thuyết minh** thì bật ở trang chính (cho video mới) hoặc trong thẻ Thuyết minh của từng video: Ngọc Huyền, Quỳnh Như, Miu hoặc Adam đọc phụ đề đã dịch,
   tiếng gốc tự nhỏ lại trong lúc đọc. Lần đầu dùng, app tải bộ giọng về máy (400 MB); sau đó đọc ngay trên máy, không cần mạng.
4. Người kể trong video gốc nói quá nhanh thì chỉnh **tốc độ** (×0,5 tới ×2) ở thẻ Cắt, tốc độ: hình, tiếng gốc, phụ đề và thuyết minh cùng chậm lại, tiếng không bị méo.
   Khi có nhiều câu bị đọc vội, thẻ Thuyết minh tự gợi ý nên chạy chậm lại còn bao nhiêu.
5. Muốn có **nhạc nền** thì bật ở trang chính hoặc trong thẻ Nhạc nền: có sẵn 10 bản, hoặc thêm nhạc của bạn từ máy hay từ link. Chỉnh được độ to của nhạc và của tiếng gốc
   (kéo tiếng gốc về 0 nếu video đã có nhạc sẵn).
6. Muốn có **khung tiêu đề** ngoài hình như các video review phim thì bật ở trang chính hoặc trong thẻ Tiêu đề: hình được đặt vào khung dọc 1080×1920, tiêu đề nằm phía trên,
   không che phim. AI viết sẵn vài tiêu đề để chọn; có sáu kiểu màu, bốn phông chữ; dải đen có sẵn trong phim được tự cắt. Nút **TikTok: Điện thoại, Máy tính** dưới video
   cho xem trước video nằm trên màn hình TikTok ra sao, chỗ nào bị nút bấm và dòng mô tả che.
7. Duyệt phụ đề và khung che, cắt đoạn nếu cần, bấm **Xuất video**. Chữ Việt nằm trên hình thì bấm vào để kéo đi chỗ khác, kéo nút ở góc để đổi cỡ.
   Nhân vật bị gọi sai thì sửa ở thẻ Bối cảnh rồi dịch lại. Bật "Dịch xong thì xuất video luôn" ở trang chính nếu không cần duyệt.

Trong trang sửa: `Phím cách` phát/dừng, `←` `→` lùi/tới 1 giây, `Enter` sang câu sau, `Ctrl+Z` `Ctrl+Y` hoàn tác/làm lại, `Ctrl+S` lưu ngay.
Đã có sẵn file .srt thì nạp ở thẻ Bối cảnh. Tắt app giữa chừng cũng không sao: mở lại là app làm tiếp việc đang dở.

Cần: Python 3.13, Node, ffmpeg từ 7.1 có libass. GPU NVIDIA (driver 610+, CUDA 12) giúp nghe và xuất nhanh hơn, không có thì chạy CPU.
Phần đọc chữ trên hình và phần thuyết minh chạy trên CPU bằng OpenVINO. Thuyết minh cần khoảng 2 GB RAM trống; càng trống nhiều thì đọc càng nhanh.

- Dữ liệu, video, nhạc bạn thêm, model và API key nằm trong `data/` (key ở `data/settings.json`, đừng chia sẻ file này).
- App chỉ nghe trên máy này (127.0.0.1). Đổi cổng: `PORT=9000 ./run.sh`.
- Kiểm thử: `for t in detect app video voice sound canvas spots; do .venv/bin/python -m pytest -q tests/test_$t.py & done; wait`. Sửa giao diện: `cd frontend && npm run build`.
- Đọc chữ khắp hình: `app/scan.py` xem từng khung hình để biết chữ nào hiện lúc nào, ở đâu; `app/spots.py` gộp chữ thành câu, đoán vai của câu (lời thoại, lời kể, bảng tên, tiêu đề),
  màu chữ và chỗ trống để viết; `app/lettering.py` xếp chữ Việt vào chỗ đó. Trình duyệt xếp chữ y như vậy bằng `frontend/src/lettering.js`: sửa một bên thì phải sửa cả hai, `tests/test_spots.py` so hai bên với nhau.
- Các font (Be Vietnam Pro, Montserrat, Anton, Baloo 2, Bangers) theo giấy phép SIL OFL (`app/fonts/OFL.txt`). Emoji trong tiêu đề lấy từ font của máy:
  `sudo apt install fonts-noto-color-emoji`; không có gói này thì tiêu đề bỏ qua emoji.
- Màn hình TikTok trong phần xem trước là hình mô phỏng. Bản máy tính đo theo trang tiktok.com ngày 25/12/2026, cửa sổ 1440×900; bản điện thoại dựng theo máy 390×844 nên chỉ gần đúng.
- Nhạc nền có sẵn (`app/nhac/`) đều là CC0, dùng tự do kể cả video kiếm tiền; tác giả và nơi lấy ghi trong `app/nhac/NGUON.md`.
  Nhạc bạn tự thêm mà có bản quyền thì TikTok, YouTube có thể tắt tiếng hoặc chặn video. App đưa mọi bản về cùng độ to, nên đổi bản không phải chỉnh lại.
- Video đổi tốc độ được xuất ở 23 tới 60 hình mỗi giây vì TikTok chỉ nhận trong khoảng này; chậm quá thì mỗi hình được lặp đôi.
- Giọng thuyết minh: KorvaTTS (huggingface.co/dogenthq/KorvaTTS), tác giả phát hành theo Apache-2.0. Một phần dữ liệu luyện giọng (PhoAudiobook)
  chỉ cho nghiên cứu và học tập, nên hãy cân nhắc nếu bạn dùng giọng này cho việc kinh doanh lớn.
  Các giọng của app được chỉnh từ bộ giọng đó, công thức nằm trong `app/config.py`; đổi số thì video cũ tự đọc lại:
  - Ngọc Huyền (`SOFT`): hạ thấp, làm ấm tiếng. Video toàn câu ngắn thì tạo giọng này lâu hơn các giọng khác khoảng 2 lần.
  - Miu (`KIDS`): Quỳnh Như nâng cao lên.
  - Adam (`MOODS`): pha từ các giọng nam, đổi sắc thái theo từng câu (thường, buồn, căng, vui). Đây không phải giọng Adam của ElevenLabs.
  - Ngọc Huyền và Adam (`TELLERS`) đọc liền cả câu dù phụ đề chẻ nhỏ, hết câu thì lấy hơi. LLM dùng để dịch sẽ đọc trước lời thuyết minh
    để chỉ ra dòng nào còn nói tiếp và chọn sắc thái cho Adam (`app/mood.py`), mỗi 150 dòng một lượt hỏi ngắn; không có LLM thì dựa vào dấu câu.
- Đọc xong, app đo độ dài thật của từng câu rồi xếp lại nhịp cho khớp hình. Chỗ nào lời quá dày thì thẻ Thuyết minh liệt kê những câu nên viết ngắn lại.
- Có tài khoản ElevenLabs thì nhập API key trong Cài đặt (quyền Text to Speech và Voices Read), thẻ Thuyết minh sẽ có thêm mọi giọng trong tài khoản đó (`app/eleven.py`).
  Giọng ở Voice Library phải được thêm vào My Voices trước.
  Lời thuyết minh được gửi tới ElevenLabs và tính ký tự vào gói của bạn; gói miễn phí không cho dùng để kinh doanh.
- Trang web hay đổi nên khi link bỗng không tải được, hãy cập nhật: `.venv/bin/pip install -U "yt-dlp[default]"`.
- Douyin đòi cookie trình duyệt: nạp file cookies.txt trong Cài đặt (lưu ở `data/cookies.txt`, đừng chia sẻ).
