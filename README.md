# 🚀 Multi-Platform Video Downloader Telegram Bot (v2.5 Pro)

Bot Telegram tải video đa nền tảng tốc độ cao, hỗ trợ tự động tải chất lượng cao (HD), tách gộp âm thanh chuẩn MP4 bằng FFmpeg, bộ nhớ đệm Cache tức thì và hệ thống Admin Panel quản trị toàn diện qua Telegram.

---

## 🌟 Tính Năng Nổi Bật

- **Đa nền tảng:**
  - 🎵 **TikTok & Douyin:** Tải video HD **không watermark** (không logo) siêu nhanh qua TikWM API & yt-dlp fallback.
  - 🎬 **YouTube:** Hỗ trợ Video thường, YouTube Shorts, tự động ghép video & audio độ nét cao thành MP4.
  - 📘 **Facebook:** Hỗ trợ Reels và video Watch công khai.
  - 📸 **Instagram:** Hỗ trợ Reels và bài viết video công khai.
  - 🐦 **Twitter / X**, 🧵 **Threads**, 🤖 **Reddit**, 📌 **Pinterest**, 📺 **Bilibili**, 🎥 **Vimeo**, 🎧 **SoundCloud** và hơn 1000+ trang web khác.
- **Tốc độ & Hiệu năng:**
  - Tải song song đa luồng (`ThreadPoolExecutor` + `asyncio.Semaphore`).
  - Hai hoặc nhiều người tải cùng lúc được xử lý độc lập trong các thư mục tạm riêng biệt, không xung đột.
  - Bộ nhớ đệm (Cache) thông minh bằng `file_id`: gửi lại video đã tải trong **0.5 giây**.
- **Bảo toàn dữ liệu & Dọn dẹp máy chủ:**
  - Cơ sở dữ liệu **SQLite WAL mode** lưu trữ vĩnh viễn: không bao giờ mất thống kê khi khởi động lại bot.
  - Tự động xóa 100% file tạm sau khi gửi thành công hoặc thất bại.
  - Tự động dọn dẹp file cũ định kỳ mỗi 5 phút.
  - Thông báo giới hạn Telegram rõ ràng khi file vượt quá 50MB.

---

## 👑 Hệ Thống Quản Trị (Admin Panel - Mục 8)

Dành riêng cho `ADMIN_ID` được cấu hình trong `.env`:

| Lệnh / Thao tác | Mô tả |
| :--- | :--- |
| `/admin` | Mở trang quản trị với giao diện nút bấm tương tác (Inline Buttons) |
| **Xem thống kê** | Tổng số người dùng, lượt tải hôm nay, tổng lượt tải, thành công/thất bại, tổng dung lượng đã xử lý (MB/GB) |
| `/toggle_bot` | **Bật / Tắt Bot (Chế độ bảo trì)**: Khi tắt, người dùng sẽ nhận thông báo bảo trì, admin vẫn thao tác bình thường |
| `/setlimit <số>` | **Giới hạn lượt tải hàng ngày**: Cài đặt số lượt tải tối đa trong 1 ngày cho mỗi user (0 = vô hạn) |
| `/ban <user_id> [lý do]` | **Chặn người dùng**: Ngăn chặn tài khoản spam hoặc vi phạm |
| `/unban <user_id>` | **Bỏ chặn người dùng** |
| `/broadcast <nội dung>` | **Gửi thông báo hàng loạt**: Gửi tin nhắn đến toàn bộ người dùng bot kèm báo cáo kết quả |

---

## 👤 Lệnh Dành Cho Người Dùng

| Lệnh | Chức năng |
| :--- | :--- |
| `/start` | Khởi động bot, hiển thị lời chào và menu hướng dẫn |
| `/help` | Xem hướng dẫn sử dụng chi tiết |
| `/about` | Xem thông tin công nghệ và phiên bản bot |
| `/stats` | Xem thống kê cá nhân (lượt tải hôm nay, hạn mức còn lại, tổng dung lượng, lịch sử 5 video gần nhất) |

---

## 🛠 Cấu Trúc Dự Án

```
E:\t\Bot Tải Video\
├── config.py              # Cấu hình hệ thống, biến môi trường, định dạng nền tảng
├── database.py            # SQLite database layer (WAL mode, lưu trữ bền vững)
├── downloader.py          # Module tải đa nền tảng (TikWM + yt-dlp + FFmpeg)
├── utils.py               # Tiện ích format dung lượng, thời gian, escape HTML, hash URL
├── handlers/
│   ├── __init__.py
│   ├── user_handlers.py   # Xử lý /start, /help, /about, /stats
│   ├── admin_handlers.py  # Xử lý /admin, /broadcast, /ban, /unban, /setlimit
│   └── video_handler.py   # Quy trình xử lý link 9 bước khi người dùng gửi URL
├── main.py                # Điểm khởi chạy chính của bot
├── test_bot_suite.py      # Bộ kiểm thử tự động 8 test cases
├── data/
│   └── bot.db             # Cơ sở dữ liệu SQLite
├── downloads/             # Thư mục chứa các file tạm thời trong quá trình tải
└── .env                   # BOT_TOKEN và ADMIN_ID
```

---

## 🚀 Hướng Dẫn Chạy Bot

1. Mở PowerShell tại thư mục dự án:
   ```powershell
   cd "E:\t\Bot Tải Video"
   ```

2. Chạy bot:
   ```powershell
   python main.py
   ```

3. Chạy bộ kiểm thử tự động:
   ```powershell
   python test_bot_suite.py
   ```
