# Dịch Video (Trung → Việt)

    ./run.sh        # tự mở http://127.0.0.1:8765

1. **Cài đặt LLM**: mặc định dùng gói Claude tháng của bạn qua lệnh `claude` (Claude Code) đã đăng nhập trên máy, không cần key.
   Chưa đăng nhập thì chạy `claude`, gõ `/login`. Hoặc chọn nhà cung cấp khác rồi dán API key.
   Cách này chỉ dành cho chính bạn dùng trên máy mình; nếu phát hành app cho người khác thì hãy dùng API key.
2. **Tải video lên** hoặc dán link (Bilibili, TikTok, YouTube, Weibo, Douyin...): app tự đọc phụ đề trên hình (OCR), nghe lời thoại (Whisper), tìm logo/watermark rồi dịch.
3. Muốn có **thuyết minh** thì bật ở trang chính (cho video mới) hoặc trong thẻ Thuyết minh của từng video: một trong 14 giọng Việt (có 4 giọng trẻ con, hồn nhiên) đọc phụ đề đã dịch,
   tiếng gốc tự nhỏ lại trong lúc đọc. Lần đầu dùng, app tải bộ giọng về máy (400 MB); sau đó đọc ngay trên máy, không cần mạng.
4. Duyệt phụ đề và khung che, cắt đoạn nếu cần, bấm **Xuất video**. Bật "Dịch xong thì xuất video luôn" ở trang chính nếu không cần duyệt.

Trong trang sửa: `Phím cách` phát/dừng, `←` `→` lùi/tới 1 giây, `Enter` sang câu sau, `Ctrl+Z` `Ctrl+Y` hoàn tác/làm lại, `Ctrl+S` lưu ngay.
Đã có sẵn file .srt thì nạp ở thẻ Bối cảnh. Tắt app giữa chừng cũng không sao: mở lại là app làm tiếp việc đang dở.

Cần: Python 3.13, Node, ffmpeg từ 7.1 có libass. GPU NVIDIA (driver 610+, CUDA 12) giúp nghe và xuất nhanh hơn, không có thì chạy CPU.
Phần đọc chữ trên hình và phần thuyết minh chạy trên CPU bằng OpenVINO. Thuyết minh cần khoảng 2 GB RAM trống; càng trống nhiều thì đọc càng nhanh.

- Dữ liệu, video, model và API key nằm trong `data/` (key ở `data/settings.json`, đừng chia sẻ file này).
- App chỉ nghe trên máy này (127.0.0.1). Đổi cổng: `PORT=9000 ./run.sh`.
- Kiểm thử: `for t in detect app video voice; do .venv/bin/python -m pytest -q tests/test_$t.py & done; wait`. Sửa giao diện: `cd frontend && npm run build`.
- Font Be Vietnam Pro theo giấy phép SIL OFL (`app/fonts/OFL.txt`).
- Giọng thuyết minh: KorvaTTS (huggingface.co/dogenthq/KorvaTTS), tác giả phát hành theo Apache-2.0. Một phần dữ liệu luyện giọng (PhoAudiobook)
  chỉ cho nghiên cứu và học tập, nên hãy cân nhắc nếu bạn dùng giọng này cho việc kinh doanh lớn.
  Giọng trẻ con là các giọng người lớn đó pha với nhau rồi nâng cao lên (`KIDS` trong `app/config.py`), không thu từ trẻ em thật.
- Trang web hay đổi nên khi link bỗng không tải được, hãy cập nhật: `.venv/bin/pip install -U "yt-dlp[default]"`.
- Douyin đòi cookie trình duyệt: nạp file cookies.txt trong Cài đặt (lưu ở `data/cookies.txt`, đừng chia sẻ).
