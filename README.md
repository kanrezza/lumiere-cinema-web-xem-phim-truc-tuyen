<div align="center">

# Lumière

**Nền tảng xem phim trực tuyến với phòng xem chung, công chiếu theo lịch và trang quản trị nội dung.**

[![CI](https://github.com/kanrezza/lumiere-cinema-web-xem-phim-truc-tuyen/actions/workflows/ci.yml/badge.svg)](https://github.com/kanrezza/lumiere-cinema-web-xem-phim-truc-tuyen/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)
![Django](https://img.shields.io/badge/Django-5.2-092E20?logo=django&logoColor=white)
![Vue](https://img.shields.io/badge/Vue-3.5-4FC08D?logo=vuedotjs&logoColor=white)
![TypeScript](https://img.shields.io/badge/TypeScript-5.9-3178C6?logo=typescript&logoColor=white)
![FFmpeg](https://img.shields.io/badge/FFmpeg-HLS-007808?logo=ffmpeg&logoColor=white)

[Tính năng](#tính-năng) · [Công nghệ](#công-nghệ) · [Kiến trúc](#kiến-trúc) · [Cài đặt](#cài-đặt-nhanh) · [Kiểm thử](#kiểm-thử) · [Triển khai](#triển-khai) · [Tài liệu](#tài-liệu)

</div>

## Giới thiệu

Lumière là ứng dụng web xem phim trực tuyến dành cho người xem Việt Nam. Người xem tìm phim, xem trailer, phát phim theo chuẩn HLS và xem tiếp từ chỗ đã dừng. Họ có thể mở phòng để xem cùng bạn bè, với hình ảnh đồng bộ, chat và gọi thoại. Nhân viên quản lý phim, tập phim, phụ đề, bình luận và doanh thu trong **Lumière Studio**.

Dự án được xây dựng cho học phần **Phân tích thiết kế phần mềm**. Ứng dụng chính nằm trong [`python_app/`](python_app/), dùng Django và Vue. Thư mục gốc vẫn giữ bản Laravel đầu tiên để đối chiếu và nhập dữ liệu cũ.

## Tính năng

### Người xem

- **Khám phá phim:** lọc theo thể loại, quốc gia, năm và tình trạng bản xem. Sắp xếp theo số lượt người xem bấm vào phim. Ô tìm kiếm gợi ý ngay khi gõ, kể cả gõ tiếng Việt không dấu. Có trang diễn viên, đạo diễn và bộ sưu tập.
- **Xem phim:** video HLS nhiều mức chất lượng, xem tiếp, chuyển tập, bỏ qua đoạn mở đầu và danh đề. Phụ đề SRT/WebVTT theo từng tập. Phụ đề tự động và bản dịch Anh ↔ Việt được tạo bằng dịch vụ chạy trên máy chủ của bạn.
- **Cá nhân hoá:** tủ phim, lịch sử xem và kệ **Dành cho bạn**, gợi ý dựa trên phim tài khoản đã lưu, đã xem và đã chấm cao. Theo dõi một phim để nhận thông báo khi có tập mới.
- **Cộng đồng:** chấm 1–5 sao và bình luận ngay trên trang xem phim. Bình luận được kiểm duyệt. Người xem có thể báo lỗi video, đề xuất phim mới và tham gia đề xuất của người khác.

### Xem chung và công chiếu

- **Phòng xem chung:** phát đồng bộ, chat, gọi thoại qua WebRTC, danh sách phát, mật khẩu phòng và duyệt người vào. Chủ phòng có thể đổi phim mà không làm mất thành viên hay lịch sử chat.
- **Công chiếu:** suất chiếu theo lịch, chạy theo đồng hồ máy chủ, có đếm ngược, chat được kiểm duyệt, nhắc lịch và trang lịch sử suất chiếu.

### Gói thành viên

| Quyền lợi | Thường | VIP |
| --- | --- | --- |
| Chất lượng tối đa | 720p | 1080p / 1440p nếu video gốc có độ phân giải đó |
| Sức chứa phòng xem chung (tính cả chủ phòng) | 3 người | 10 người |
| Chat, gọi thoại, danh sách phát, duyệt người vào | Có | Có |
| Phim VIP và suất công chiếu VIP | Không | Có |

Thanh toán qua **VNPay 2.1.0**. Kết quả thanh toán VNPay gửi về máy chủ (IPN) được xác minh bằng chữ ký HMAC-SHA512, số tiền và mã đơn vị bán hàng. Có thể mua gói năm khi đang dùng gói tháng; kỳ mới bắt đầu ngay khi kỳ hiện tại hết hạn. Nếu VNPay gửi lại cùng một kết quả, hạn VIP không bị cộng hai lần.

### Lumière Studio

- Tải video lên kho lưu trữ riêng. Trung tâm xử lý video hiển thị hàng đợi FFmpeg, tiến độ, lỗi và nút thử lại.
- Quản lý phim, tập, phụ đề, diễn viên, đạo diễn, bộ sưu tập và suất công chiếu.
- Kiểm duyệt bình luận, xử lý báo lỗi, đề xuất phim và yêu cầu xoá tài khoản.
- Báo cáo doanh thu 7, 30 và 90 ngày. Kiểm tra nội dung còn thiếu, như phim chưa có bản xem hoặc tập chưa có phụ đề. Cảnh báo khi ổ lưu trữ sắp đầy.
- Bảng điều khiển tường lửa ứng dụng (WAF): cảnh báo, sự kiện và mức độ bất thường của từng truy vấn.

### Bảo mật và giao diện

- Video gốc và HLS nằm trong kho riêng, không phục vụ trực tiếp. Mỗi lượt phát cần một vé có chữ ký, gắn với phiên đăng nhập và hết hạn sau 10 phút. Máy chủ kiểm tra quyền xem trên từng mức chất lượng và từng đoạn video.
- Chống giả mạo yêu cầu (CSRF), chính sách nội dung (CSP), giới hạn tần suất và chỉ chuyển hướng trong cùng trang web. WAF có các chế độ `monitor`, `enforce` và `off`.
- Giao diện sáng và tối, dùng tốt trên điện thoại, có tiếng Việt và tiếng Anh theo lựa chọn của từng tài khoản. Các biểu mẫu chính vẫn hoạt động khi tắt JavaScript.

## Công nghệ

| Phần | Công nghệ |
| --- | --- |
| Máy chủ | Python, Django 5.2, Gunicorn |
| Giao diện | Django Templates, Vue 3.5, TypeScript 5.9, Vite 7 |
| Video | FFmpeg / ffprobe → HLS (H.264, AAC), hls.js |
| Thời gian thực | HTTP polling để đồng bộ phát và chat, WebRTC cho gọi thoại |
| Dữ liệu | SQLite khi phát triển, MySQL khi triển khai, Redis cho cache và giới hạn tần suất |
| Thanh toán | VNPay 2.1.0 |
| Vận hành | Nginx hoặc Caddy, systemd, Docker Compose cho môi trường staging, GitHub Actions |

## Kiến trúc

```mermaid
flowchart LR
    Browser["Trình duyệt<br/>Django Templates + Vue 3"] -->|HTTPS| Django["Django<br/>cinema/"]
    Django --> DB[("SQLite / MySQL")]
    Django --> Redis[("Redis")]
    Django -->|vé HLS có chữ ký| Browser
    Worker["Worker FFmpeg<br/>process_videos"] --> Storage[("Kho riêng<br/>video gốc + HLS")]
    Worker --> DB
    Django --> Storage
    VNPay["VNPay"] -->|IPN, HMAC-SHA512| Django
    Browser <-->|WebRTC| Peer["Thành viên khác<br/>trong phòng"]
```

- **Django** tạo HTML ban đầu, quản lý phiên đăng nhập và kiểm tra mọi quyền truy cập. Các endpoint chia theo nghiệp vụ trong [`cinema/views/`](python_app/cinema/views/). Chính sách quyền, truy vấn danh mục và thao tác phòng xem nằm ngoài tầng view để dùng lại.
- **Vue và TypeScript** đảm nhận phần tương tác: trình phát, phòng xem, tìm kiếm tức thì và Studio. Vite build từng nhóm trang thành bundle riêng; Django đọc manifest để nạp đúng tệp cho mỗi trang.
- **Worker video** chuyển video tải lên thành HLS nhiều mức chất lượng, không nâng độ phân giải giả. Nó chạy tách khỏi tiến trình web.

Chi tiết về các module và quy tắc dùng lại code có trong [hướng dẫn kiến trúc](python_app/docs/ARCHITECTURE.md).

## Cấu trúc thư mục

```text
.
├── python_app/                 Ứng dụng chính
│   ├── cinema/                 Models, views, chính sách quyền, lệnh quản trị và test
│   │   ├── views/              Endpoint HTTP theo nghiệp vụ
│   │   ├── admin_components/   Các trang quản lý trong Studio
│   │   └── management/         Worker video, nhập danh mục, sao lưu và khôi phục
│   ├── config/                 Cấu hình Django và định tuyến gốc
│   ├── frontend/src/           Vue 3 + TypeScript
│   ├── templates/              Django Templates
│   ├── static/                 CSS và bundle Vite đã build
│   ├── locale/                 Bản dịch tiếng Anh
│   ├── services/               Dịch vụ phụ đề tự động và dịch (tuỳ chọn)
│   ├── deploy/                 Mẫu Nginx, systemd và staging Docker Compose
│   ├── docs/                   Tài liệu vận hành
│   └── tests/                  Test logic trình duyệt (node --test)
├── app/  routes/  database/    Bản Laravel ban đầu, dùng để nhập dữ liệu cũ
└── .github/workflows/ci.yml    Quy trình CI
```

## Cài đặt nhanh

### Yêu cầu

- Python 3.12 trở lên (CI dùng 3.14)
- Node.js 20.19+ hoặc 22.12+ (CI dùng 24)
- FFmpeg có `libx264` và `ffprobe` trong `PATH`, để xử lý video

### Chạy trên máy

Chạy các lệnh sau trong Bash hoặc Zsh:

```bash
git clone https://github.com/kanrezza/lumiere-cinema-web-xem-phim-truc-tuyen.git
cd lumiere-cinema-web-xem-phim-truc-tuyen/python_app

python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
npm --prefix frontend ci
npm --prefix frontend run build

test -f .env || cp .env.example .env
set -a; source .env; set +a

python manage.py migrate
python manage.py seed_demo
python manage.py createsuperuser
./run-local.sh
```

Mở [http://127.0.0.1:8000](http://127.0.0.1:8000) để xem trang chủ, hoặc [`/admin/`](http://127.0.0.1:8000/admin/) để vào Studio bằng tài khoản vừa tạo.

- Khi chưa đặt `DB_NAME`, ứng dụng dùng SQLite trong `python_app/db.sqlite3`.
- `seed_demo` thêm phim mẫu và các gói VIP. Lệnh không tạo tài khoản hay mật khẩu mặc định.
- `run-local.sh` nạp `.env`, mở máy chủ Django và tự chạy worker video khi máy có FFmpeg. Nếu chạy `manage.py` trực tiếp, hãy export `.env` trước, vì Django không tự đọc tệp này.
- Sau khi sửa mã trong `frontend/src/`, chạy lại `npm --prefix frontend run build`.

### Thử phát phim

Khi `DEBUG=1`, lệnh sau tạo phim bộ **Trạm ánh sáng (Demo)** gồm hai tập ngắn, có phụ đề tiếng Việt và tiếng Anh:

```bash
python manage.py make_demo_series
```

Đăng nhập rồi mở [phim demo](http://127.0.0.1:8000/movies/tram-anh-sang-demo/) để thử phát, đổi phụ đề, chấm sao, bình luận và xem tiếp. Để dùng video của bạn: thêm phim và tập trong Studio, tải video lên, rồi chờ trạng thái chuyển sang `ready`.

## Lệnh quản trị thường dùng

Chạy trong `python_app/`, khi đã kích hoạt `.venv` và nạp `.env`.

| Lệnh | Công dụng |
| --- | --- |
| `python manage.py process_videos --watch` | Chạy worker chuyển video sang HLS |
| `python manage.py process_videos --episode <id> --reencode` | Tạo lại các mức chất lượng cho một tập |
| `python manage.py seed_premiere_demo --host <tên-đăng-nhập>` | Tạo một suất công chiếu mẫu từ video đã có |
| `python manage.py process_transcriptions` | Tạo phụ đề tự động bằng dịch vụ nhận dạng giọng nói local |
| `python manage.py process_translations` | Dịch phụ đề qua máy chủ dịch đã cấu hình |
| `python manage.py sync_imdb_ratings` | Đồng bộ điểm IMDb cho các phim đã xác nhận mã |
| `python manage.py backup_lumiere` / `restore_lumiere` | Sao lưu và khôi phục database cùng kho media |
| `python manage.py import_laravel` | Kiểm tra trước khi nhập dữ liệu từ bản Laravel; thêm `--apply` để ghi |
| `python manage.py reindex_search` | Cập nhật lại dữ liệu tìm kiếm tiếng Việt |
| `python manage.py prune_security_events` | Xoá nhật ký WAF quá 30 ngày |

## Cấu hình

Danh sách đầy đủ các biến môi trường, kèm ghi chú, có trong [`python_app/.env.example`](python_app/.env.example).

| Nhóm | Biến chính |
| --- | --- |
| Ứng dụng | `DEBUG`, `DJANGO_SECRET_KEY`, `ALLOWED_HOSTS`, `PUBLIC_ORIGIN`, `CSRF_TRUSTED_ORIGINS` |
| Database và cache | `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT`, `REDIS_URL` |
| Proxy và WAF | `TRUST_PROXY`, `TRUSTED_PROXY_IPS`, `WAF_MODE`, `WAF_BEHAVIOR_MITIGATION` |
| Video và phụ đề | `MAX_VIDEO_BYTES`, `SPEECH_API_URL`, `TRANSLATION_API_URL` |
| Thanh toán | `VNPAY_TMN_CODE`, `VNPAY_HASH_SECRET`, `VNPAY_URL` |
| Email | `EMAIL_HOST`, `EMAIL_PORT`, `DEFAULT_FROM_EMAIL`, `PRIVACY_CONTACT_EMAIL` |
| Nhập dữ liệu cũ | `LEGACY_DB_*`, `LEGACY_SOURCE_ID` |

Không commit tệp `.env`. Khi `DEBUG=0`, ứng dụng bắt buộc có `REDIS_URL`.

## Kiểm thử

```bash
cd python_app
npm --prefix frontend run build
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test cinema cinema.audit_experience_cases
node --test tests/*.test.cjs
```

Bộ test backend có hơn 800 ca. Chúng kiểm tra quyền xem video và phụ đề, vé phát và thời hạn, VIP hết hạn, CSRF, chống chèn mã độc (XSS), quyền điều khiển phòng xem, thanh toán VNPay, nhập dữ liệu và bộ lọc nội dung. Các test Node kiểm tra logic tua, làm mới nguồn phát và cửa sổ xem nhanh.

[GitHub Actions](.github/workflows/ci.yml) chạy toàn bộ các bước trên khi push lên `main` và cho mỗi pull request. Sau đó, CI dựng một môi trường staging HTTPS, kiểm tra nhanh các chức năng chính và diễn tập khôi phục dữ liệu.

## Triển khai

Khi triển khai thật, cần HTTPS, `DEBUG=0`, MySQL và Redis riêng, Gunicorn chỉ nghe trên mạng nội bộ sau reverse proxy, và worker video chạy bằng tài khoản riêng. Thư mục [`deploy/`](python_app/deploy/) có mẫu Nginx, systemd và staging Docker Compose (Caddy, MySQL, Redis, VNPay giả lập).

- [Staging HTTPS và VNPay Sandbox](python_app/docs/STAGING.md)
- [Sao lưu và khôi phục](python_app/docs/BACKUP_RESTORE.md)
- [Yêu cầu quyền riêng tư và xử lý sự cố](python_app/docs/PRIVACY_INCIDENTS.md)

Trước khi khởi động dịch vụ, chạy `python manage.py check --deploy`, build frontend, rồi chạy `python manage.py collectstatic --noinput`.

## Tài liệu

| Tài liệu | Nội dung |
| --- | --- |
| [Hướng dẫn kỹ thuật](python_app/README.md) | Toàn bộ tính năng, tích hợp, VNPay, phụ đề, WAF và triển khai |
| [Kiến trúc](python_app/docs/ARCHITECTURE.md) | Các module, luồng dữ liệu và quy tắc mở rộng tính năng |
| [Lumière Studio](python_app/docs/STUDIO_HANDOFF.md) | Trạng thái và cách dùng trang quản trị |
| [Đánh giá dự án](python_app/docs/PROJECT_REVIEW.md) | Đối chiếu với các tiêu chí sẵn sàng phát hành |

Khi thêm chữ hiển thị trên giao diện, đánh dấu chuỗi Django bằng gettext và thêm chuỗi frontend qua `frontend/src/shared/i18n.ts`. Sau đó cập nhật bản dịch tiếng Anh, chạy `python manage.py compilemessages -l en` và build lại frontend.

## Giới hạn hiện tại

- HLS kèm vé phát giúp chặn truy cập trái phép, nhưng không phải DRM. Người đã có quyền xem vẫn có thể ghi lại nội dung.
- Công chiếu phát lại video đã tải lên. Ứng dụng chưa nhận luồng trực tiếp từ OBS hoặc RTMP.
- Tích hợp VNPay mới được kiểm thử bằng dữ liệu ký giả lập. Cần thử giao dịch Sandbox thật trước khi bán.
- Chưa có CDN hoặc lưu trữ đối tượng (object storage), tự động gia hạn VIP và hoàn tiền tự động.
- Phim, ảnh và giá gói do `seed_demo` tạo chỉ để minh hoạ. Kho mã không kèm video thương mại.

## Tác giả

**kanrezza** · [github.com/kanrezza](https://github.com/kanrezza)

Đồ án học phần Phân tích thiết kế phần mềm. Kho mã hiện chưa kèm giấy phép mã nguồn mở.
