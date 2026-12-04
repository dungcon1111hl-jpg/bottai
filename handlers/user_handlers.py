"""
User Command Handlers: /start, /help, /about, /stats
and related callback queries.
"""

import logging
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from database import db
from utils import escape_html, format_bytes
from config import PLATFORM_EMOJIS, PLATFORM_NAMES, MAX_FILE_SIZE

logger = logging.getLogger(__name__)


def get_main_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("📊 Thống kê cá nhân", callback_data="user_stats"),
            InlineKeyboardButton("📖 Hướng dẫn", callback_data="user_help"),
        ],
        [
            InlineKeyboardButton("ℹ️ Giới thiệu bot", callback_data="user_about"),
        ]
    ])


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler for /start command"""
    user = update.effective_user
    if not user:
        return

    # Check ban
    if db.is_user_banned(user.id):
        await update.message.reply_text(
            "🚫 <b>Tài khoản của bạn đã bị quản trị viên chặn sử dụng bot.</b>",
            parse_mode=ParseMode.HTML
        )
        return

    db.add_or_update_user(user.id, user.username or "", user.first_name or "")

    welcome_text = (
        f"👋 Xin chào <b>{escape_html(user.first_name)}</b>!\n\n"
        "🚀 <b>BOT TẢI VIDEO ĐA NỀN TẢNG SIÊU TỐC ĐỘ</b>\n\n"
        "✨ <b>Cách sử dụng cực kỳ đơn giản:</b>\n"
        "👉 <i>Chỉ cần dán đường link video vào đây, bot sẽ tự động phân tích, tải về với độ phân giải cao nhất và gửi lại cho bạn ngay lập tức!</i>\n\n"
        "🌐 <b>Các nền tảng hỗ trợ mạnh mẽ:</b>\n"
        "• 🎵 <b>TikTok & Douyin</b>: Video HD <b>không watermark</b> (không logo)\n"
        "• 🎬 <b>YouTube</b>: Hỗ trợ Shorts, Video chất lượng cao ghép âm thanh chuẩn MP4\n"
        "• 📘 <b>Facebook</b>: Reels, Video Watch công khai\n"
        "• 📸 <b>Instagram</b>: Reels, Video bài viết công khai\n"
        "• 🐦 <b>Twitter / X</b>, 🧵 <b>Threads</b>, 🤖 <b>Reddit</b>, 📌 <b>Pinterest</b>\n"
        "• 📺 <b>Bilibili</b>, 🎥 <b>Vimeo</b>, 🎧 <b>SoundCloud</b> và +1000 trang khác!\n\n"
        "⚡ <b>Tính năng nổi bật:</b>\n"
        "✅ Tải song song đa luồng - Tốc độ cao\n"
        "✅ Tự động ghép Video + Audio thành MP4 chuẩn\n"
        "✅ Bộ nhớ đệm thông minh (Cache) gửi video ngay trong 0.5s\n"
        "✅ Tự động xóa file tạm bảo mật tuyệt đối\n\n"
        "🛠 <b>Lệnh công cụ tiện ích:</b>\n"
        "• <code>/gpt &lt;lời chat&gt;</code>: Trò chuyện và hỏi đáp thông minh với Trí tuệ Nhân tạo AI (Codex/GPT-6)\n"
        "• <code>/theodoi &lt;link RSS.app&gt;</code>: Tự động theo dõi Fanpage Facebook, quét mỗi 1 phút & tự tải video mới gửi ngay cho bạn\n"
        "• <code>/dstheodoi</code>: Quản lý danh sách các trang Facebook đang theo dõi\n"
        "• <code>/tiktok &lt;link video&gt;</code>: Phân tích tương tác & nút chọn tải Video HD / MP3 / Trọn bộ ảnh\n"
        "• <code>/t &lt;id kênh&gt;</code>: Quét hồ sơ TikTok, ngày tạo acc, đổi tên, quyền riêng tư\n\n"
        "👇 <b>Hãy gửi link video ngay bây giờ để trải nghiệm!</b>"
    )

    await update.message.reply_text(
        welcome_text,
        parse_mode=ParseMode.HTML,
        reply_markup=get_main_menu_keyboard(),
        disable_web_page_preview=True
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler for /help command"""
    help_text = (
        "📖 <b>HƯỚNG DẪN SỬ DỤNG BOT CHI TIẾT</b>\n\n"
        "<b>1️⃣ Trò chuyện với Trí tuệ Nhân tạo AI:</b>\n"
        "• <code>/gpt &lt;lời chat hoặc câu hỏi&gt;</code>: Trò chuyện trực tiếp với AI (viết code, giải toán, dịch thuật, thơ ca, tư vấn kiến thức...).\n"
        "• <code>/reset_gpt</code>: Xóa trí nhớ hội thoại để bắt đầu chủ đề mới.\n\n"
        "<b>2️⃣ Cách tải video đa nền tảng:</b>\n"
        "• Mở ứng dụng (TikTok, YouTube, Facebook, Instagram, Pinterest...)\n"
        "• Bấm nút <b>Chia sẻ (Share)</b> ➔ chọn <b>Sao chép liên kết (Copy Link)</b>\n"
        "• Quay lại bot này và <b>dán link vào khung chat</b> rồi bấm Gửi\n"
        "• Bot sẽ tự động nhận diện và gửi lại video chuẩn MP4 hoặc ảnh HD cho bạn!\n\n"
        "<b>3️⃣ Tự động theo dõi Fanpage Facebook:</b>\n"
        "• <code>/theodoi &lt;link RSS.app&gt;</code>: Bật theo dõi Fanpage. Bot tự quét định kỳ <b>mỗi 1 phút</b>, khi page có video mới sẽ tự động tải và gửi thẳng cho bạn.\n"
        "• <code>/dstheodoi</code>: Xem danh sách trang đang theo dõi, tạm dừng hoặc hủy theo dõi.\n\n"
        "<b>4️⃣ Công cụ chuyên biệt TikTok:</b>\n"
        "• <code>/tiktok &lt;link video&gt;</code>: Phân tích đầy đủ tương tác (views, likes, comments, shares, downloads), ngày đăng, nhạc nền kèm menu nút bấm tải Video HD, MP3 hoặc tải toàn bộ Album ảnh Slide.\n"
        "• <code>/t &lt;id kênh&gt;</code>: Quét toàn diện hồ sơ kênh (ngày tạo tài khoản, lịch sử đổi tên/username, số follower, cờ quốc gia, cài đặt quyền riêng tư Duet/Stitch/Comment).\n\n"
        "<b>5️⃣ Lưu ý cho từng nền tảng:</b>\n"
        "• <b>TikTok:</b> Tự động xóa logo watermark chất lượng gốc.\n"
        "• <b>Facebook / Instagram:</b> Chỉ tải được video ở chế độ <i>Công khai (Public)</i>. Video nhóm kín hoặc riêng tư sẽ không tải được.\n"
        "• <b>YouTube:</b> Hỗ trợ cả link thường và YouTube Shorts.\n\n"
        "<b>5️⃣ Giới hạn Telegram:</b>\n"
        f"• Dung lượng video tối đa: <b>{MAX_FILE_SIZE // (1024 * 1024)} MB</b> (theo quy định của Telegram Bot API)\n"
        "• Video có dung lượng hơi quá giới hạn sẽ được tự động nén thông minh để gửi vừa.\n\n"
        "💡 <i>Gặp sự cố? Hãy kiểm tra lại link hoặc thử lại sau vài giây!</i>"
    )

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("📊 Xem thống kê của tôi", callback_data="user_stats")],
        [InlineKeyboardButton("🔙 Menu chính", callback_data="user_start_menu")]
    ])

    if update.callback_query:
        await update.callback_query.edit_message_text(
            help_text, parse_mode=ParseMode.HTML, reply_markup=keyboard, disable_web_page_preview=True
        )
    else:
        await update.message.reply_text(
            help_text, parse_mode=ParseMode.HTML, reply_markup=keyboard, disable_web_page_preview=True
        )


async def about_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler for /about command"""
    about_text = (
        "ℹ️ <b>THÔNG TIN VỀ VIDEO DOWNLOADER BOT</b>\n\n"
        "🤖 <b>Tên Bot:</b> Multi-Platform Video Downloader Pro\n"
        "🚀 <b>Phiên bản:</b> 2.5 (High Performance Edition)\n"
        "Mua Bot IB @sayhello_19"
        
    )

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("📖 Hướng dẫn sử dụng", callback_data="user_help")],
        [InlineKeyboardButton("🔙 Menu chính", callback_data="user_start_menu")]
    ])

    if update.callback_query:
        await update.callback_query.edit_message_text(
            about_text, parse_mode=ParseMode.HTML, reply_markup=keyboard
        )
    else:
        await update.message.reply_text(
            about_text, parse_mode=ParseMode.HTML, reply_markup=keyboard
        )


async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler for /stats command (Personal user stats)"""
    user = update.effective_user
    if not user:
        return

    user_data = db.get_user(user.id)
    if not user_data:
        user_data = db.add_or_update_user(user.id, user.username or "", user.first_name or "")

    # Daily limit info
    daily_limit = db.get_daily_limit()
    downloads_today = user_data.get("downloads_today", 0)
    if daily_limit > 0:
        remaining = max(0, daily_limit - downloads_today)
        quota_str = f"<b>{downloads_today} / {daily_limit}</b> (Còn lại: <b>{remaining}</b> lượt)"
    else:
        quota_str = f"<b>{downloads_today}</b> (<b>Không giới hạn</b>)"

    total_bytes = user_data.get("total_bytes", 0)
    join_date = user_data.get("join_date", "")[:10]

    stats_text = (
        f"📊 <b>THỐNG KÊ CÁ NHÂN CỦA BẠN</b>\n\n"
        f"👤 <b>Tên:</b> {escape_html(user_data.get('first_name', 'Người dùng'))}\n"
        f"🆔 <b>ID:</b> <code>{user.id}</code>\n"
        f"📅 <b>Ngày tham gia:</b> {join_date}\n\n"
        f"📥 <b>Lượt tải hôm nay:</b> {quota_str}\n"
        f"🏆 <b>Tổng video đã tải:</b> <b>{user_data.get('download_count', 0)}</b> video\n"
        f"💾 <b>Tổng dung lượng đã tải:</b> <b>{format_bytes(total_bytes)}</b>\n"
    )

    # 5 recent downloads
    recent = db.get_user_recent_downloads(user.id, limit=5)
    if recent:
        stats_text += "\n📜 <b>5 lần tải gần nhất:</b>\n"
        for item in recent:
            plat = item.get("platform", "unknown")
            emoji = PLATFORM_EMOJIS.get(plat, "🔗")
            title = escape_html(item.get("title", "Video")[:35])
            size_str = format_bytes(item.get("file_size_bytes", 0))
            stats_text += f"• {emoji} {title} (<i>{size_str}</i>)\n"

    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("🔄 Làm mới", callback_data="user_stats")],
        [InlineKeyboardButton("🔙 Menu chính", callback_data="user_start_menu")]
    ])

    if update.callback_query:
        await update.callback_query.edit_message_text(
            stats_text, parse_mode=ParseMode.HTML, reply_markup=keyboard
        )
    else:
        await update.message.reply_text(
            stats_text, parse_mode=ParseMode.HTML, reply_markup=keyboard
        )


async def id_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler for /id command to display current User ID and Chat/Group/Channel ID"""
    if not update.message:
        return
    user = update.effective_user
    chat = update.effective_chat
    lines = ["🆔 <b>THÔNG TIN ĐỊNH DANH TELEGRAM</b>\n"]
    if user:
        lines.append(f"👤 <b>User ID của bạn:</b> <code>{user.id}</code>")
    if chat:
        chat_title = escape_html(chat.title or chat.first_name or "Chat")
        lines.append(f"💬 <b>Chat ID ({escape_html(chat.type)} - {chat_title}):</b> <code>{chat.id}</code>")
        if chat.username:
            lines.append(f"🔗 <b>Username:</b> @{escape_html(chat.username)}")
    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


async def user_callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles user menu callbacks"""
    query = update.callback_query
    if not query:
        return

    data = query.data
    await query.answer()

    if data == "user_stats":
        await stats_command(update, context)
    elif data == "user_help":
        await help_command(update, context)
    elif data == "user_about":
        await about_command(update, context)
    elif data == "user_start_menu":
        user = update.effective_user
        welcome_text = (
            f"👋 Xin chào <b>{escape_html(user.first_name)}</b>!\n\n"
            "🚀 <b>BOT TẢI VIDEO ĐA NỀN TẢNG SIÊU TỐC ĐỘ</b>\n\n"
            "👉 <i>Hãy gửi đường link video bất kỳ để tải ngay chất lượng cao!</i>\n"
            "Hỗ trợ: TikTok, YouTube, Facebook, Instagram, Twitter/X, Douyin..."
        )
        await query.edit_message_text(
            welcome_text,
            parse_mode=ParseMode.HTML,
            reply_markup=get_main_menu_keyboard()
        )
