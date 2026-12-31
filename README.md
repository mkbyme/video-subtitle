# Video Subtitle: nhận dạng lời nói, dịch SRT, đọc tiếng Việt, trộn âm thanh

Web app chạy trên máy bạn, gồm 4 tab nối tiếp nhau: **Nhận dạng → Dịch → TTS & Video → Mixer**, và tab **Cài đặt**.

Nút ở góc trên bên phải đổi giao diện sáng/tối. Mặc định theo hệ thống.

## Cài đặt và chạy

Cần sẵn: Python >= 3.10 (có `venv`), `ffmpeg`, `git`, `curl`. Trên Ubuntu/Debian:

```bash
sudo apt install python3-venv ffmpeg git curl
```

Cài và chạy bằng một lệnh:

```bash
curl -fsSL https://raw.githubusercontent.com/mkbyme/video-subtitle/main/install.sh | bash
```

Rồi mở http://127.0.0.1:11080. Lần đầu sẽ lâu vì phải tải thư viện và model TTS. Những lần sau, chạy lại đúng lệnh này để cập nhật bản mới và mở app.

Đổi cổng hoặc thư mục cài (mặc định `~/video-subtitle`), đặt biến ngay trước `bash`:

```bash
curl -fsSL https://raw.githubusercontent.com/mkbyme/video-subtitle/main/install.sh | PORT=8080 VIDEOSUB_DIR=~/apps/video-subtitle bash
```

Hoặc làm từng bước trong thư mục đã clone:

```bash
bash setup.sh              # một lần: tải VieNeu-TTS, tạo .venv, cài thư viện, tải model TTS
bash run.sh                # mở http://127.0.0.1:11080
PORT=8080 bash run.sh      # đổi cổng
```

- `bash run.sh --skip-model`: chạy khi chưa tải model TTS.
- `bash setup.sh --no-model`: cài đặt nhưng chưa tải model.

## Chạy bằng Docker

Chỉ cần Docker, không phải cài Python hay ffmpeg. Image có sẵn cho máy Intel/AMD và ARM (Mac M1 trở lên, Raspberry Pi 64-bit).

```bash
curl -fsSLO https://raw.githubusercontent.com/mkbyme/video-subtitle/main/docker-compose.yaml
mkdir -p videos            # tạo trước, nếu không Docker sẽ tạo bằng quyền root
docker compose up -d
```

Rồi mở http://127.0.0.1:11080. Model TTS được tải khi mở tab TTS lần đầu.

| Việc | Lệnh |
| --- | --- |
| Đổi cổng | `PORT=8080 docker compose up -d` |
| Mở được từ điện thoại cùng mạng | `BIND=0.0.0.0 VIDEOSUB_PASSWORD=mat-khau docker compose up -d` |
| Dùng thư mục video có sẵn | `VIDEO_DIR=~/Videos docker compose up -d`, rồi nhập `/videos/ten-phim.mp4` trong app |
| Cập nhật | `docker compose pull && docker compose up -d` |
| Tự build từ mã nguồn | `docker compose up -d --build` |

Có thể ghi các biến này vào file `.env` cạnh `docker-compose.yaml` để khỏi gõ lại. Cấu hình, bộ name, model và file xuất nằm trong volume `data`, không mất khi cập nhật.

Ollama hoặc vLLM chạy ngoài container: dùng base URL `http://host.docker.internal:11434/v1` thay cho `localhost`. Trên Linux, Ollama cần được mở bằng `OLLAMA_HOST=0.0.0.0`.

## Dùng trên điện thoại

**Android, chạy ngay trên máy (Termux):** cài [Termux từ F-Droid](https://f-droid.org/packages/com.termux/), mở lên và chạy:

```bash
curl -fsSL https://raw.githubusercontent.com/mkbyme/video-subtitle/main/install.sh | bash
```

Những lần sau không cần tải lại, chỉ cần chạy:

```bash
bash ~/video-subtitle.sh
```

App nằm trong Ubuntu của Termux nên thư mục nhà của Termux chỉ có file chạy này. Muốn xem thư mục app: `proot-distro login ubuntu`, rồi `cd ~/video-subtitle`. Muốn cập nhật app, chạy lại lệnh `curl` ở trên.

Script tự cài Ubuntu bên trong Termux (không cần root) rồi cài app. Sau đó mở http://127.0.0.1:11080 bằng trình duyệt trên máy. Cần Android 64-bit, khoảng 8 GB trống và nên có từ 6 GB RAM. Trên điện thoại hãy chọn model **v3 Nano**, vì v3 Turbo rất chậm và tốn RAM. Docker không chạy được trong Termux thông thường.

**Termux không gọi được AI trên máy khác trong mạng** (báo "Không nối được tới http://192.168…", dù trình duyệt trên điện thoại vào được): chạy lệnh sau ở Termux thường, rồi chạy lại sau khi vào `proot-distro login ubuntu`:

```bash
curl -v -m 10 http://192.168.1.10:8085/v1/models      # thay bằng Base URL của bạn
```

- Cả hai nơi đều hết giờ: Android, VPN hoặc cài đặt của hãng máy có thể đang chặn riêng Termux. Xem quyền "Thiết bị ở gần" và quyền dùng Wi-Fi của Termux, rồi tắt thử VPN.
- Chỉ Ubuntu bị: lỗi nằm ở Ubuntu trong Termux.
- Có mã trả về (kể cả 401): mạng đã thông, hãy xem lại key, model và Timeout trong Cài đặt.

Trong lúc chờ, chọn **Google miễn phí** ở Cài đặt > Cách dịch; cách này chỉ cần Internet.

**iPhone, iPad, hoặc Android yếu:** iOS không chạy được app này hay Docker. Hãy chạy app trên máy tính hoặc server rồi mở bằng trình duyệt điện thoại:

```bash
BIND=0.0.0.0 VIDEOSUB_PASSWORD=mat-khau docker compose up -d      # bằng Docker
HOST=0.0.0.0 VIDEOSUB_PASSWORD=mat-khau bash run.sh               # không dùng Docker
```

Trên điện thoại cùng Wi-Fi, mở `http://<IP máy tính>:11080`; tên đăng nhập nhập gì cũng được, mật khẩu như đã đặt. Kết nối này không mã hóa, nên chỉ dùng trong mạng nhà. Muốn truy cập qua Internet, hãy dùng VPN như Tailscale hoặc đặt sau proxy HTTPS.

## Nguồn mở sử dụng

| Dự án | Dùng để | Giấy phép | Phiên bản |
| --- | --- | --- | --- |
| [pnnbao97/VieNeu-TTS](https://github.com/pnnbao97/VieNeu-TTS) | Đọc tiếng Việt (thư viện Python) | Apache 2.0 | [`63aead5`](https://github.com/pnnbao97/VieNeu-TTS/commit/63aead5deb7b21c1301c6e4dcd6be1edf19a1bbb) |
| [TinyASR](https://huggingface.co/TelegramMessenger/TinyASR) ([mã nguồn](https://github.com/dkaraush/tinyasr)) | Nhận dạng lời nói (WebAssembly và model) | [Apache 2.0](licenses/TinyASR.txt) | [`c2e03f2`](https://github.com/dkaraush/tinyasr/commit/c2e03f26442ab2e4b9e14c3919a85eede2f86d84) |
| [Silero VAD](https://github.com/snakers4/silero-vad) | Tìm đoạn có tiếng nói | [MIT](licenses/Silero-VAD.txt) | bản kèm TinyASR |
| [HachimiMT-60-QT](https://huggingface.co/ngocdang83/HachimiMT-60-QT) của ngocdang83 | Dịch offline Trung → Việt | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) | [`82ec4ff`](https://huggingface.co/ngocdang83/HachimiMT-60-QT/tree/82ec4ffda804adf4b4f7eaab63f1a34f4ec84a93) |
| [opus-mt-en-vi](https://huggingface.co/Helsinki-NLP/opus-mt-en-vi) của Helsinki-NLP, [bản CTranslate2](https://huggingface.co/Younicorn/opus-mt-en-vi-CT2) của Younicorn | Dịch offline Anh → Việt | [Apache 2.0](https://www.apache.org/licenses/LICENSE-2.0) | [`9771011`](https://huggingface.co/Younicorn/opus-mt-en-vi-CT2/tree/97710114a9cc951a4ed18a709ced6a9b11217aee) |

`setup.sh` tải VieNeu-TTS về thư mục gốc, đúng phiên bản đã kiểm thử; mã nguồn của nó không nằm trong repo này. Phần dịch là code riêng của app, dựa theo cách làm của [rockbenben/subtitle-translator](https://github.com/rockbenben/subtitle-translator) ([giấy phép MIT](licenses/subtitle-translator.txt)). Máy đã cài bản cũ có thể xóa hai thư mục `subtitle-translator/` và `.tools/`, app không dùng nữa.

Muốn dùng phiên bản khác: đổi mã commit trong `modules.txt`, xóa thư mục module rồi chạy lại `bash setup.sh`.

## Nhận dạng lời nói

Chưa có phụ đề thì bắt đầu ở tab **Nhận dạng**: chọn video hoặc file audio, chọn đúng ngôn ngữ đang nói, bấm **Nhận dạng**. Kết quả là phụ đề `.srt` có mốc thời gian; xem lại, sửa nếu cần, rồi bấm **Chuyển sang Dịch**. Video đã chọn được mở sẵn ở tab TTS và Mixer.

| | Trong trình duyệt (mặc định) | Xử lý trên server |
| --- | --- | --- |
| Máy nhận dạng | Máy đang mở trang web | Máy chạy app |
| Hợp khi | Server yếu, hoặc nhiều việc khác đang chạy | Mở bằng điện thoại hoặc máy yếu |

- Hai cách dùng cùng bộ nhận dạng và model. Server luôn là nơi tách âm thanh bằng ffmpeg, nên file chọn từ máy khác vẫn phải upload lên app.
- Hỗ trợ khoảng 75 ngôn ngữ. Model tải theo ngôn ngữ, mỗi gói 30–40 MB. Server chỉ tải **một lần**, giữ trong `.cache/stt` (Docker: volume `data`) và dùng chung cho mọi trình duyệt. Xóa thư mục này để lấy lại dung lượng.
- Tốc độ đo trên Ryzen 7 5825U: khoảng 9 lần thời gian thực với một luồng CPU, tức phim 90 phút mất chừng 10 phút.
- App không tự đoán ngôn ngữ. Chọn sai thì ra chữ vô nghĩa. Nhạc nền to hoặc nhiều người nói chồng nhau cũng làm giảm độ chính xác.

## Cách dịch

Chọn ở ô **Dịch bằng** trong tab Dịch, hoặc ở tab Cài đặt > **Cách dịch**. Khi chưa khai báo AI, app tự dùng Google.

**Google miễn phí** không cần key hay model, chỉ cần Internet. Nội dung phụ đề được gửi tới Google. Đây là cổng không chính thức nên có thể bị giới hạn hoặc ngừng bất cứ lúc nào. Tên trong bộ name được giữ đúng; nếu câu gốc không phải tiếng Trung, Nhật, Hàn thì hãy chọn ngôn ngữ nguồn thay vì để "Tự nhận".

| Thông số | Mặc định | Ý nghĩa |
| --- | --- | --- |
| Chunk size | 500 | Số ký tự tối đa mỗi lần gọi |
| Concurrent lines | 100 | Tổng số câu đang dịch cùng lúc; đặt 1 để gọi lần lượt |
| Delay time (ms) | 200 | Thời gian nghỉ giữa hai lần gọi |

**AI** dịch theo ngữ cảnh và theo prompt của bạn. Dùng được mọi API theo chuẩn OpenAI chat completions:

| Dịch vụ | Base URL |
| --- | --- |
| OpenAI | `https://api.openai.com/v1` |
| OpenRouter | `https://openrouter.ai/api/v1` |
| Ollama | `http://localhost:11434/v1` |
| vLLM | `http://localhost:8000/v1` |

API key (server local thường không cần) lấy theo thứ tự:

1. Key nhập trên giao diện, lưu trong `config.local.json` (chỉ tài khoản của bạn đọc được, không bị commit).
2. Biến môi trường `VIDEOSUB_API_KEY`, rồi `OPENAI_API_KEY`.

Key không hiện lại đầy đủ trên giao diện và không ghi vào log.

**AI Offline** dịch ngay trên máy chạy app, không cần key và không gửi phụ đề ra ngoài. Mỗi model chỉ dịch một chiều sang tiếng Việt:

| Chiều | Model | Dung lượng | Đo trên Ryzen 7 5825U |
| --- | --- | --- | --- |
| Trung (giản thể) → Việt | HachimiMT-60-QT | 60 MB | khoảng 140 câu/giây |
| Anh → Việt | opus-mt-en-vi | 75 MB | khoảng 35 câu/giây |

- Chọn ngôn ngữ nào thì dùng model đó. Bấm **Tải model**, hoặc bấm **Dịch** thì app tự tải. Mỗi model chỉ tải một lần, giữ trong `.cache/translate-models`; sau đó không cần Internet.
- Model Trung → Việt theo văn phong truyện, luôn xưng ta, ngươi, hắn, nàng, kể cả phim hiện đại.
- Model dịch từng câu riêng, không nhìn câu trước sau và không nhận prompt, nên lời thoại khó sẽ kém Google hoặc AI.
- Bộ name vẫn dùng được. Câu nào không áp dụng được tên thì app báo số câu để bạn sửa. Thẻ định dạng nằm giữa câu (ví dụ chỉ in nghiêng một từ) bị bỏ, thẻ bao cả dòng thì được giữ.

## Biên tập lại bản dịch bằng AI

Sau khi dịch bằng Google, AI Offline hoặc AI khác, bấm **AI biên tập lại bản dịch** dưới ô **Bản dịch**. AI đọc bản gốc, bản dịch hiện có, bộ name đang chọn và 10 câu trước, 10 câu sau mỗi lô, rồi sửa chỗ sai nghĩa, xưng hô không nhất quán và tên chưa đúng.

- Cần khai báo AI ở Cài đặt > **Kết nối AI**, kể cả khi dịch bằng Google hay AI Offline. Bước này dùng chung model, Temperature và số câu mỗi lần gọi với dịch bằng AI. Phụ đề được gửi tới endpoint đó.
- Cần bản gốc có cùng số câu. Mở file đã dịch sẵn thì đưa bản gốc vào ô Nội dung trước. Đã tách câu thì hoàn tác tách rồi mới biên tập.
- Số câu và mốc thời gian giữ nguyên. Câu nào AI không trả lời được thì giữ bản dịch cũ.
- **Hoàn tác biên tập** trả lại bản trước đó, nhưng mất khi tải lại trang.
- Ba prompt (dịch, biên tập, gợi ý name) sửa được ở Cài đặt > **Prompt AI**.

## Bộ name (map tên riêng)

Mỗi bộ là một file `name/<ngôn ngữ đích>/<chủ đề>.txt`, ví dụ `name/vi/lich_su.txt`:

```
# dòng bắt đầu bằng # là ghi chú
Jin=Lý
Tang=Đường
```

Bấm **Quản lý name** để tạo và sửa (dạng bảng hoặc text), nhập từ file. Sau khi dịch, **AI gợi ý name từ bản dịch** nhờ AI rút ra tên người, địa danh, tổ chức và danh xưng; bạn duyệt rồi mới lưu. Tính năng này cần khai báo AI, kể cả khi dịch bằng Google. Prompt sửa được trong Cài đặt; dòng trông như câu thoại luôn bị loại, dù prompt viết thế nào.

## Tách câu dài

Bản dịch có câu quá dài thì đặt số ký tự mong muốn mỗi câu (mặc định 42) dưới ô **Bản dịch** rồi bấm **Tách câu**. Câu dài được chia thành nhiều phụ đề ngắn nối tiếp nhau, thời gian chia theo độ dài chữ. Câu đủ ngắn giữ nguyên nội dung và mốc thời gian.

- Ưu tiên ngắt ở dấu câu: hết câu (`.` `?` `!` `…`) trước, rồi tới `,` `;` `:`, gạch ngang và ngoặc đóng. Chỉ ngắt giữa cụm từ khi không còn cách nào khác.
- Để khỏi bị cụt, một đoạn có thể dài hơn số đã đặt khoảng một phần ba, nhiều nhất 15 ký tự (đặt 42 thì tối đa 56). Câu nằm trong mức này mà không có dấu câu thì giữ nguyên.

- TTS đọc từng đoạn riêng nên có thể ngắt giọng ở chỗ tách.
- Sau khi tách, số câu không còn khớp bản gốc nên chưa dùng được **Dịch lại nhanh**. Bấm **Hoàn tác tách** để trở về bản trước khi tách.

## Bỏ thoại gốc

Ở tab Mixer, tích **Bỏ thoại gốc, giữ nhạc và tiếng động** để giọng nhân vật không chen vào giọng đọc. Kéo **Mức giảm thoại** xuống nếu muốn còn nghe nhỏ giọng gốc; 40 là bỏ hẳn. Áp dụng cho cả lồng tiếng trực tiếp, nghe thử và xuất file.

- Dùng model Spleeter chạy ngay trên máy chạy app. Lần đầu tải khoảng 40 MB, giữ trong `.cache/separate`.
- Đo trên Ryzen 7 5825U: khoảng 0,35 giây cho mỗi 9 giây video.
- Model được huấn luyện với bài hát, nên có thể còn sót chút giọng, và lời bài hát trong phim cũng bị bỏ theo.

## Lồng tiếng trong khi xem

Có phụ đề tiếng Việt và video rồi thì không cần chờ tạo xong track: ở tab Mixer bấm **Xem và lồng tiếng ngay**. App đọc tới đâu nghe tới đó, tua tới đâu thì đọc từ đó trước. Xem nhanh hơn phần đã đọc thì video tự dừng rồi tự phát tiếp.

- Âm lượng nền, hạ nền khi có giọng đọc, âm lượng TTS, lọc tiếng ù và bỏ thoại gốc đổi được ngay lúc đang nghe. Giọng đọc bị chìm thì hạ âm nền và tăng âm lượng TTS.
- Giảm noise nền chỉ có trong bản nghe thử và bản xuất. Lồng tiếng trực tiếp chỉ chạy ở tốc độ 1x.
- Đọc xong toàn bộ thì có luôn track TTS để xuất. Nếu đã tua, vài câu trong bản xuất có thể lệch nhẹ so với lúc nghe trực tiếp, vì bản xuất xếp câu lại từ đầu phim.

## Khớp giọng đọc với video

| Chế độ | Khi câu đọc dài hơn khung thời gian |
| --- | --- |
| Tăng tốc rồi mới lùi | Dùng khoảng lặng, tăng tốc đến mức tối đa, còn thừa thì lùi câu sau |
| Tăng tốc rồi cắt | Như trên, nhưng cắt phần thừa thay vì lùi |
| Không tăng tốc, chỉ lùi | Giữ giọng tự nhiên, có thể lệch dần |
| Auto | Mỗi câu tự nhanh vừa đủ theo khung của phụ đề, tối đa 3x |

File xuất ra nằm trong `output/`, không ghi đè file cũ.

## Lưu ý khi chạy local

- Không có GPU NVIDIA thì TTS chạy bằng CPU: đo trên Ryzen 7 5825U, v3 Turbo render phụ đề mất khoảng 0,45 giây cho mỗi giây giọng đọc và dùng gần 4 core. v3 Nano nhẹ hơn nhưng kém hay hơn. Clip đã đọc được cache, nên sửa vài câu rồi tạo lại sẽ nhanh.
- Render đọc nhiều câu song song, mặc định dùng nửa số CPU và tối đa 4 core. Đổi ở tab Cài đặt, nơi cũng chỉnh được số lượt gọi AI cùng lúc. Ô để trống sẽ lấy biến môi trường `VIDEOSUB_TTS_CORES` và `VIDEOSUB_TTS_WORKERS` nếu có. Trên máy đo ở trên, 8 core không nhanh hơn 4 core đáng kể.
- Model TTS chiếm khoảng 1,5–2 GB RAM.
- WAV và FLAC dài đúng từng mẫu so với video. MP3 và M4A có thể dài hơn vài chục mili giây do bộ mã hóa.
- **Bỏ thoại gốc** cần thêm khoảng 21 MB đĩa cho mỗi phút video trong `.cache/work`, và vài trăm MB RAM trong lúc xử lý.
- Video định dạng trình duyệt không phát được (HEVC, MKV, AVI…) sẽ được tạo bản xem trước. File xuất vẫn dùng hình gốc, không nén lại.
- Video lớn: dán đường dẫn file thay vì upload để khỏi tốn thêm dung lượng.
- App dành cho một người dùng. Mặc định chỉ nhận truy cập từ chính máy này; muốn mở từ máy khác phải đặt `VIDEOSUB_PASSWORD`.
- Danh sách video và track mất khi tắt app; phụ đề được trình duyệt nhớ lại. Đóng trang khi đang nhận dạng thì phải làm lại. File tạm trong `.cache/work` tự xóa sau 24 giờ, tính từ lần mở app kế tiếp.

## Phát triển

`.venv/bin/pytest` chạy toàn bộ test (phần dịch dùng server giả, ffmpeg chạy thật).

---

# Yêu cầu xây dựng Web Tool dịch SRT, TTS tiếng Việt và Mixer âm thanh

> Đây là yêu cầu ban đầu. Từ 12/2026, phần dịch được viết lại bằng Python và không còn dùng module `subtitle-translator`.

Hãy xây dựng một ứng dụng web chạy bằng Python qua terminal (khởi chạy bằng `bash run.sh`, bên trong gọi `app.py`), tận dụng và tích hợp sẵn hai module đang có trong workspace hiện tại:
- Thư mục gốc: `~/Desktop/temp/video-subtitle/`
- Module dịch phụ đề: `subtitle-translator/`
- Module TTS tiếng Việt: `VieNeu-TTS/`

Trước khi code, hãy kiểm tra cấu trúc, dependencies và cách gọi API/CLI của `subtitle-translator` và `VieNeu-TTS` để tái sử dụng thay vì viết lại từ đầu.

## Kiến trúc giao diện (3 Tab chính)

### 1. Tab Dịch (Subtitle Translator + OpenAI-Compatible AI + Name Map)
- **Input:** Nhập text trực tiếp hoặc upload file `.srt`.
- **Cài đặt dịch AI (OpenAI-compatible):**
  - Cho phép cấu hình **Endpoint / Base URL** (hỗ trợ mọi API chuẩn OpenAI-compatible như OpenAI, OpenRouter, Ollama, vLLM, proxy local...).
  - Cho phép nhập **API Key** (mask trên UI, hỗ trợ đọc từ env/local config an toàn, không commit/log key).
  - Cho phép nhập/chọn **Model**, `temperature`, `timeout`, số dòng/batch mỗi lần gọi và nút **Test kết nối**.
  - Cho phép chỉnh **System Prompt** ở role dịch (giữ nguyên index & timestamp `.srt`, tuân thủ bảng map tên riêng), kèm nút khôi phục prompt mặc định.
- **Bộ map tên riêng (ưu tiên áp dụng):**
  - Hỗ trợ định dạng `Key=Value` (ví dụ: `Jin=Lý`, `Tang=Đường`).
  - Cho phép upload/chỉnh sửa `map.txt` hoặc chọn bộ từ điển có sẵn qua **dropdown** trên UI.
  - Quét thư mục từ điển local theo ngôn ngữ đích và chủ đề, ví dụ:
    - `name/vi/lich_su.txt`
    - `name/vi/huyen_ao.txt`
  - Hỗ trợ lưu/cập nhật map sau khi dịch qua AI để tái sử dụng cho các lần sau.
- **Output:** File/nội dung `.srt` đã dịch, có thể chuyển thẳng sang Tab TTS hoặc tải về.

### 2. Tab TTS & Video Sync Preview
- **Input phụ đề:** Nhận trực tiếp output từ Tab Dịch hoặc upload file `.srt` đã dịch.
- **Chọn voice & nghe thử realtime (VieNeu-TTS):**
  - Tự động quét/liệt kê danh sách voice/speaker có sẵn của `VieNeu-TTS` (kèm nút refresh).
  - Cho phép nhập câu mẫu hoặc chọn 1 dòng từ `.srt` để **nghe thử realtime** trước khi render toàn bộ.
  - **Cache nhẹ cho preview voice:** Lưu cache theo key (`hash(voice_id + text + params)`) vào thư mục cache riêng (kèm nút xóa cache preview).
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
- Tổ chức code gọn theo module (dịch / OpenAI-compatible client, dictionary/map, TTS wrapper + preview cache, timeline aligner, mixer, UI).
- Tạo `run.sh` (kiểm tra môi trường/venv nếu có, báo lỗi rõ ràng nếu thiếu `ffmpeg` hoặc model, chạy `python app.py`).
- Cập nhật `.gitignore` bỏ qua 2 module tham khảo `subtitle-translator/` và `VieNeu-TTS/` (cùng cache, output, venv).
- Ghi chú ngắn gọn cách cài đặt, cấu trúc thư mục `name/<lang>/<domain>.txt`, cách cấu hình endpoint/API key và các giới hạn/điểm cần lưu ý khi chạy local.