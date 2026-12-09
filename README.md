<div align="center">

# Lumière

**Nền tảng xem phim trực tuyến với phòng xem chung, công chiếu theo lịch và trang quản trị nội dung.**

[![CI](https://github.com/kanrezza/lumiere-cinema-web-xem-phim-truc-tuyen/actions/workflows/ci.yml/badge.svg)](https://github.com/kanrezza/lumiere-cinema-web-xem-phim-truc-tuyen/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)
![Django](https://img.shields.io/badge/Django-5.2-092E20?logo=django&logoColor=white)
![Vue](https://img.shields.io/badge/Vue-3.5-4FC08D?logo=vuedotjs&logoColor=white)
![TypeScript](https://img.shields.io/badge/TypeScript-5.9-3178C6?logo=typescript&logoColor=white)

</div>

Lumière là ứng dụng web xem phim cho người xem Việt Nam. Người xem tìm phim, phát video HLS, xem tiếp từ chỗ đã dừng và mở phòng xem cùng bạn bè. Nhân viên quản lý phim, phụ đề, bình luận và doanh thu trong **Lumière Studio**. Dự án được xây dựng cho học phần Phân tích thiết kế phần mềm.

## Tính năng

- **Khám phá và xem phim:** lọc theo thể loại, quốc gia, năm; tìm kiếm tiếng Việt không dấu; video nhiều mức chất lượng; phụ đề, phụ đề tự động và dịch Anh ↔ Việt.
- **Xem chung:** phòng xem với hình đồng bộ, chat, gọi thoại WebRTC và danh sách phát. Có thêm các suất công chiếu theo lịch.
- **Cộng đồng:** chấm sao, bình luận có kiểm duyệt, theo dõi phim để nhận thông báo, đề xuất phim mới.
- **Gói VIP:** chất lượng đến 1440p, phòng 10 người, phim VIP; thanh toán qua VNPay.
- **Lumière Studio:** tải video và theo dõi hàng đợi xử lý, quản lý nội dung, kiểm duyệt, báo cáo doanh thu, tường lửa ứng dụng (WAF).
- **Bảo mật:** video nằm trong kho riêng; mỗi lượt phát cần vé có chữ ký, gắn với phiên đăng nhập và hết hạn sau 10 phút.
- **Giao diện:** sáng/tối, dùng tốt trên điện thoại, tiếng Việt và tiếng Anh.

## Công nghệ

Django 5.2 · Vue 3 + TypeScript (Vite) · FFmpeg → HLS · WebRTC · SQLite / MySQL · Redis · VNPay · GitHub Actions

```mermaid
flowchart LR
    Browser["Trình duyệt"] -->|HTTPS| Django["Django"]
    Django --> DB[("SQLite / MySQL")]
    Django --> Redis[("Redis")]
    Worker["Worker FFmpeg"] --> Storage[("Kho video riêng")]
    Django --> Storage
    VNPay["VNPay"] -->|IPN| Django
```

## Chạy trên máy

Cần Python 3.12+, Node.js 20.19+ và FFmpeg (để xử lý video).

```bash
git clone https://github.com/kanrezza/lumiere-cinema-web-xem-phim-truc-tuyen.git
cd lumiere-cinema-web-xem-phim-truc-tuyen/python_app

python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
npm --prefix frontend ci && npm --prefix frontend run build

cp .env.example .env
set -a; source .env; set +a
python manage.py migrate
python manage.py seed_demo
python manage.py createsuperuser
./run-local.sh
```

Mở [http://127.0.0.1:8000](http://127.0.0.1:8000). Trang quản trị ở [`/admin/`](http://127.0.0.1:8000/admin/). Để có phim mẫu xem được ngay, chạy `python manage.py make_demo_series` (cần `DEBUG=1`).

## Kiểm thử

```bash
cd python_app
python manage.py test cinema
node --test tests/*.test.cjs
```

CI chạy các bước này cùng bước build frontend mỗi khi push lên `main` hoặc mở pull request.

## Tài liệu

- [Hướng dẫn kỹ thuật](python_app/README.md): toàn bộ tính năng, cấu hình, VNPay, phụ đề, WAF và triển khai
- [Kiến trúc](python_app/docs/ARCHITECTURE.md): các module và quy tắc mở rộng
- [Staging HTTPS](python_app/docs/STAGING.md) · [Sao lưu và khôi phục](python_app/docs/BACKUP_RESTORE.md) · [Quyền riêng tư](python_app/docs/PRIVACY_INCIDENTS.md)

## Tác giả

**kanrezza** · [github.com/kanrezza](https://github.com/kanrezza)
