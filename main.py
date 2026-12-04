#!/usr/bin/env python3
"""
🚀 Multi-Platform Video Downloader Telegram Bot
Supports TikTok (No-Watermark), YouTube, Facebook, Instagram, Twitter/X, Douyin, Reddit, Pinterest, and 1000+ sites.
High-speed parallel downloads, FFmpeg auto-merging, persistent SQLite storage, and Telegram Admin Panel.
"""

import sys
import time
import shutil
import logging
import argparse
from pathlib import Path
from datetime import datetime

from telegram import Update, BotCommand
from telegram.request import HTTPXRequest
from telegram.ext import (
    Application, ApplicationHandlerStop, CommandHandler, MessageHandler,
    CallbackQueryHandler, TypeHandler, ContextTypes, filters
)

import config
from setup_config import ensure_bot_configured, mask_secret
from database import db
from downloader import extract_url
from handlers.user_handlers import (
    start_command, help_command, about_command, stats_command, id_command, user_callback_handler
)
from handlers.tiktok_tool import (
    tiktok_profile_command, tiktok_video_command, tiktok_callback_handler
)
from handlers.monitor_handler import (
    theodoi_command, dstheodoi_command, huytheodoi_command,
    monitor_callback_handler, scan_monitored_feeds
)
from handlers.admin_handlers import (
    admin_command, broadcast_command, ban_command, unban_command,
    set_limit_command, toggle_bot_command, admin_callback_handler,
    admin_features_command, admin_feature_set_command, admin_feature_clear_command
)
from handlers.ai_handler import gpt_command, reset_gpt_command, ai_callback_handler
from handlers.video_handler import handle_video_request

# ================= LOGGING SETUP =================
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)
logger = logging.getLogger("VideoBot")

# Suppress excessive network polling logs from libraries
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logging.getLogger("telegram").setLevel(logging.INFO)
logging.getLogger("yt_dlp").setLevel(logging.WARNING)


# ================= PERIODIC CLEANUP TASK =================
async def cleanup_old_files(context: ContextTypes.DEFAULT_TYPE):
    """Periodically purges orphaned temporary directories in downloads/"""
    try:
        if config.DOWNLOAD_DIR.exists():
            now = time.time()
            for item in config.DOWNLOAD_DIR.iterdir():
                try:
                    if item.is_dir():
                        age = now - item.stat().st_mtime
                        if age > 300:  # Older than 5 minutes
                            shutil.rmtree(item, ignore_errors=True)
                    elif item.is_file():
                        age = now - item.stat().st_mtime
                        if age > 300:
                            item.unlink(missing_ok=True)
                except Exception:
                    pass
    except Exception as e:
        logger.warning(f"Periodic cleanup warning: {e}")


# ================= ACCESS CONTROL MIDDLEWARE =================
async def check_chat_access(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Enforces ALLOWED_CHAT_IDS / ALLOW_PRIVATE_CHAT when configured.
    Admins and /id command are always allowed.
    """
    msg = update.effective_message
    if msg and msg.text:
        cmd_head = msg.text.strip().split()[0].split("@")[0].lower()
        if cmd_head == "/id":
            return

    if not config.ALLOWED_CHAT_IDS and not config.ALLOWED_CHAT_USERNAMES:
        return

    user = update.effective_user
    if user and user.id in config.ADMIN_IDS:
        return

    chat = update.effective_chat
    if not chat:
        return

    if chat.type == "private":
        if config.ALLOW_PRIVATE_CHAT:
            return
        if update.callback_query:
            await update.callback_query.answer(
                "⛔ Bot hiện chỉ hoạt động trong Nhóm / Kênh được cấp phép!",
                show_alert=True
            )
        elif msg:
            await msg.reply_text(
                "⛔ <b>Bot hiện chỉ hoạt động trong các Nhóm / Kênh đã được Admin cấp phép.</b>",
                parse_mode="HTML"
            )
        raise ApplicationHandlerStop

    if chat.type in ("group", "supergroup", "channel"):
        username_key = f"@{chat.username.lower()}" if chat.username else ""
        is_allowed = (
            chat.id in config.ALLOWED_CHAT_IDS
            or (username_key and username_key in config.ALLOWED_CHAT_USERNAMES)
        )
        if is_allowed:
            return

        if update.callback_query:
            await update.callback_query.answer(
                "⛔ Nhóm / Kênh này chưa được cấp phép sử dụng bot!",
                show_alert=True
            )
        elif msg and msg.text and (msg.text.strip().startswith("/") or extract_url(msg.text)):
            await msg.reply_text(
                "⛔ <b>Nhóm / Kênh này chưa được cấp quyền sử dụng bot!</b>\n"
                f"🆔 Chat ID: <code>{chat.id}</code>",
                parse_mode="HTML"
            )
        raise ApplicationHandlerStop


# ================= CALLBACK ROUTER =================
async def callback_router(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Routes callback queries to appropriate user or admin handlers"""
    query = update.callback_query
    if not query or not query.data:
        return

    data = query.data
    if data.startswith("admin_"):
        await admin_callback_handler(update, context)
    elif data.startswith("tt_"):
        await tiktok_callback_handler(update, context)
    elif data.startswith("mon_"):
        await monitor_callback_handler(update, context)
    elif data.startswith("ai_"):
        await ai_callback_handler(update, context)
    else:
        await user_callback_handler(update, context)


# ================= ERROR HANDLER =================
async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    """Global error handler for uncaught exceptions"""
    logger.error(f"Uncaught exception: {context.error}", exc_info=context.error)
    if isinstance(update, Update) and update.effective_message:
        try:
            await update.effective_message.reply_text(
                "❌ <b>Đã có sự cố xảy ra khi xử lý yêu cầu. Vui lòng thử lại sau!</b>",
                parse_mode="HTML"
            )
        except Exception:
            pass


# ================= MAIN RUNNER =================
def parse_cli_args():
    parser = argparse.ArgumentParser(description="Multi-Platform Video Downloader Telegram Bot")
    parser.add_argument(
        "--setup",
        action="store_true",
        help="Chạy trình cài đặt Token, Admin ID, Nhóm/Kênh trước khi khởi động bot"
    )
    parser.add_argument(
        "--setup-only",
        action="store_true",
        help="Chỉ chạy trình cài đặt cấu hình (.env) rồi thoát"
    )
    parser.add_argument(
        "--no-prompt",
        action="store_true",
        help="Khởi động thẳng bằng cấu hình .env hiện có mà không hỏi lại"
    )
    return parser.parse_args()


def main():
    args = parse_cli_args()
    ensure_bot_configured(
        force_setup=args.setup or args.setup_only,
        no_prompt=args.no_prompt
    )
    if args.setup_only:
        print("👋 Hoàn tất thiết lập. Chạy `python main.py` để khởi động bot.")
        return

    if not config.BOT_TOKEN:
        print("\n❌ LỖI: Chưa cấu hình BOT_TOKEN trong file .env!")
        sys.exit(1)

    allowed_targets = [str(cid) for cid in sorted(config.ALLOWED_CHAT_IDS)] + sorted(config.ALLOWED_CHAT_USERNAMES)
    allowed_display = ", ".join(allowed_targets) if allowed_targets else "Tất cả (Không giới hạn)"

    print("=" * 60)
    print("🚀 MULTI-PLATFORM VIDEO DOWNLOADER TELEGRAM BOT")
    print("=" * 60)
    print(f"📦 Token: {mask_secret(config.BOT_TOKEN, prefix=10, suffix=4)}")
    print(f"👑 Admin ID(s): {sorted(config.ADMIN_IDS)}")
    print(f"👥 Nhóm/Kênh được phép: {allowed_display}")
    if config.NOTIFY_CHAT_ID:
        print(f"📢 Kênh thông báo: {config.NOTIFY_CHAT_ID}")
    print(f"📁 Download Cache Dir: {config.DOWNLOAD_DIR.resolve()}")
    print(f"💾 Persistent DB: {db.db_path.resolve()}")
    stats = db.get_dashboard_stats()
    print(f"👥 Total Users in DB: {stats['total_users']}")
    print(f"📊 Total Downloads Recorded: {stats['total_downloads']}")
    print(f"🟢 Bot Active Status: {'BẬT (Online)' if stats['is_bot_active'] else 'TẮT (Maintenance)'}")
    print("=" * 60)

    # Initialize Telegram Application with high-speed connection settings
    req = HTTPXRequest(
        connection_pool_size=128,
        read_timeout=300,
        write_timeout=300,
        connect_timeout=60,
        pool_timeout=60,
        media_write_timeout=300,
        http_version="1.1"
    )
    application = (
        Application.builder()
        .token(config.BOT_TOKEN)
        .request(req)
        .concurrent_updates(True)
        .build()
    )

    # Access Control Middleware (runs before all handlers)
    application.add_handler(TypeHandler(Update, check_chat_access), group=-1)

    # User Commands
    application.add_handler(CommandHandler("start", start_command))
    application.add_handler(CommandHandler("id", id_command))
    application.add_handler(CommandHandler("gpt", gpt_command))
    application.add_handler(CommandHandler("ai", gpt_command))
    application.add_handler(CommandHandler("reset_gpt", reset_gpt_command))
    application.add_handler(CommandHandler("gpt_clear", reset_gpt_command))
    application.add_handler(CommandHandler("theodoi", theodoi_command))
    application.add_handler(CommandHandler("dstheodoi", dstheodoi_command))
    application.add_handler(CommandHandler("huytheodoi", huytheodoi_command))
    application.add_handler(CommandHandler("tiktok", tiktok_video_command))
    application.add_handler(CommandHandler("t", tiktok_profile_command))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("about", about_command))
    application.add_handler(CommandHandler("stats", stats_command))

    # Admin Commands
    application.add_handler(CommandHandler("admin", admin_command))
    application.add_handler(CommandHandler("broadcast", broadcast_command))
    application.add_handler(CommandHandler("ban", ban_command))
    application.add_handler(CommandHandler("unban", unban_command))
    application.add_handler(CommandHandler("setlimit", set_limit_command))
    application.add_handler(CommandHandler("toggle_bot", toggle_bot_command))
    application.add_handler(CommandHandler("features", admin_features_command))
    application.add_handler(CommandHandler("chucnang", admin_features_command))
    application.add_handler(CommandHandler("feature_set", admin_feature_set_command))
    application.add_handler(CommandHandler("feature_clear", admin_feature_clear_command))

    # Callback Query Handler
    application.add_handler(CallbackQueryHandler(callback_router))

    # Video Link Message Handler (Text messages that are not commands)
    application.add_handler(MessageHandler(
        filters.TEXT & ~filters.COMMAND,
        handle_video_request
    ))

    # Global Error Handler
    application.add_error_handler(error_handler)

    # Background Scheduled Jobs
    application.job_queue.run_repeating(
        cleanup_old_files,
        interval=config.CLEANUP_INTERVAL,
        first=60
    )
    application.job_queue.run_repeating(
        scan_monitored_feeds,
        interval=60,
        first=15
    )

    # Set Bot Command Menu in Telegram UI
    async def post_init(app: Application):
        commands = [
            BotCommand("start", "🚀 Bắt đầu sử dụng bot"),
            BotCommand("gpt", "🤖 Trò chuyện với Trí tuệ Nhân tạo AI"),
            BotCommand("theodoi", "📡 Theo dõi Fanpage & tự động tải video"),
            BotCommand("dstheodoi", "📋 Quản lý trang đang theo dõi"),
            BotCommand("tiktok", "🎬 Phân tích & tải video TikTok"),
            BotCommand("t", "👤 Tra cứu thông tin kênh TikTok"),
            BotCommand("id", "🆔 Xem User ID & Chat ID nhóm/kênh"),
            BotCommand("help", "📖 Hướng dẫn sử dụng chi tiết"),
            BotCommand("stats", "📊 Thống kê cá nhân"),
            BotCommand("about", "ℹ️ Giới thiệu thông tin bot"),
            BotCommand("admin", "👑 Quản trị viên (Admin Only)")
        ]
        await app.bot.set_my_commands(commands)
        bot_user = await app.bot.get_me()
        print(f"✅ Bot kết nối thành công: @{bot_user.username} ({bot_user.first_name})")
        print("⚡ Bot đang lắng nghe tin nhắn... (Nhấn Ctrl+C để dừng)\n")

        if config.NOTIFY_CHAT_ID:
            try:
                notify_target = (
                    int(config.NOTIFY_CHAT_ID)
                    if config.NOTIFY_CHAT_ID.lstrip("-").isdigit()
                    else config.NOTIFY_CHAT_ID
                )
                await app.bot.send_message(
                    chat_id=notify_target,
                    text=(
                        f"🟢 <b>Bot @{bot_user.username} đã khởi động trực tuyến!</b>\n"
                        f"🕒 Thời gian: <code>{datetime.now().strftime('%d/%m/%Y %H:%M:%S')}</code>"
                    ),
                    parse_mode="HTML"
                )
            except Exception as notify_err:
                logger.warning(f"Không thể gửi thông báo tới NOTIFY_CHAT_ID ({config.NOTIFY_CHAT_ID}): {notify_err}")

    application.post_init = post_init

    # Run polling
    application.run_polling(
        allowed_updates=Update.ALL_TYPES,
        drop_pending_updates=True
    )


if __name__ == "__main__":
    main()
