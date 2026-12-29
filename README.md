# Yêu cầu xây dựng Web Tool dịch SRT, TTS tiếng Việt và Mixer âm thanh

Hãy xây dựng một ứng dụng web chạy bằng Python qua terminal (khởi chạy bằng `bash run.sh`, bên trong gọi `app.py`), tận dụng và tích hợp sẵn hai module đang có trong workspace hiện tại:
- Thư mục gốc: `~/Desktop/temp/video-subtitle/`
- Module dịch phụ đề: `subtitle-translator/`
- Module TTS tiếng Việt: `VieNeu-TTS/`

Trước khi code, hãy kiểm tra cấu trúc, dependencies và cách gọi API/CLI của `subtitle-translator` và `VieNeu-TTS` để tái sử dụng thay vì viết lại từ đầu.

## Kiến trúc giao diện (3 Tab chính)

### 1. Tab Dịch (Subtitle Translator + Name Map)
- **Input:** Nhập text trực tiếp hoặc upload file `.srt`.
- **Bộ map tên riêng (ưu tiên áp dụng trước/khi dịch):**
  - Hỗ trợ định dạng `Key=Value` (ví dụ: `Jin=Lý`, `Tang=Đường`).
  - Cho phép upload/chỉnh sửa `map.txt` hoặc chọn bộ từ điển có sẵn qua **dropdown** trên UI.
  - Quét thư mục từ điển local theo ngôn ngữ đích và chủ đề, ví dụ:
    - `name/vi/lich_su.txt`
    - `name/vi/huyen_ao.txt`
  - Hỗ trợ lưu/cập nhật map sau khi dịch qua dịch vụ Online/AI để tái sử dụng cho các lần sau.
- **Output:** File/nội dung `.srt` đã dịch, có thể chuyển thẳng sang Tab TTS hoặc tải về.

### 2. Tab TTS & Video Sync Preview
- **Input phụ đề:** Nhận trực tiếp output từ Tab Dịch hoặc upload file `.srt` đã dịch.
- **Chọn voice có sẵn từ `VieNeu-TTS`:**
  - Tự động quét/liệt kê danh sách voice/speaker có sẵn của thư viện (và cho phép refresh nếu có voice mới).
  - Hỗ trợ chọn voice mặc định hoặc gán voice theo từng đoạn/nhân vật nếu cần.
- **Nghe thử realtime (Preview Voice) & Cache nhẹ:**
  - Cho phép nhập câu mẫu ngắn (hoặc chọn nhanh 1 dòng từ `.srt` đang mở) để nghe thử ngay lập tức trước khi render toàn bộ file.
  - Lưu cache audio nghe thử theo key (ví dụ: `hash(voice_id + text + speed/params)`) vào thư mục tạm/cache local (kèm nút **Xóa cache preview** nếu cần) để không phải tổng hợp lại nhiều lần khi bấm nghe thử cùng nội dung/giọng.
- **Tổng hợp giọng nói:** Dùng `VieNeu-TTS` đọc từng dòng `.srt` sang tiếng Việt.
- **Đối chiếu video gốc & sửa lỗi dịch:**
  - Cho phép chọn video gốc để phát và kiểm tra độ khớp phụ đề.
  - Cho phép chọn lại map từ điển `name` để dịch lại nhanh (đặc biệt cho các trường hợp sub tiếng Trung dịch sang tiếng Việt bị sai tên/nghĩa).
- **Preview thời gian thực:** Hiển thị video kèm phụ đề vẽ chồng (overlay) theo timeline để kiểm tra trực quan.
- **Convert / Export âm thanh:** Có nút xuất audio (`.wav`, `.mp3`, ...) **đúng thời lượng video gốc** (pad/trim/align theo timestamp `.srt`) và cho phép gán/chọn ngay track audio này để nghe thử cùng video.

### 3. Tab Mixer (Trộn âm nền + TTS)
- Tách/lấy âm thanh gốc của video và âm thanh TTS tiếng Việt.
- Có thiết lập **giảm noise / lọc tạp âm / hạ âm lượng (ducking)** trên track gốc trước khi trộn.
- Trộn (mix) track gốc đã xử lý với track TTS tiếng Việt để vẫn giữ được âm thanh nền nhưng giọng đọc tiếng Việt rõ ràng, dễ nghe.
- Cho phép nghe thử và xuất file audio/video hoàn chỉnh.

## Yêu cầu kỹ thuật & bàn giao
- Tổ chức code gọn theo module (dịch, dictionary/map, TTS wrapper, cache preview, timeline aligner, mixer, UI).
- Tách riêng thư mục `preview_cache/` (hoặc `.cache/tts_preview/`) và đưa vào `.gitignore` (nếu có dùng git), có giới hạn/dọn dẹp cơ bản để tránh phình dung lượng.
- Khi đọc mã nguồn `VieNeu-TTS`, tự map đúng tên tham số voice/speaker và cơ chế trả về audio/sample rate của thư viện.
- Tạo `run.sh` (kiểm tra môi trường/venv nếu có, báo lỗi rõ ràng nếu thiếu `ffmpeg` hoặc model, chạy `python app.py`).
- Ghi chú ngắn gọn cách cài đặt, cấu trúc thư mục `name/<lang>/<domain>.txt` và các giới hạn/điểm cần lưu ý khi chạy local.