"""
Admin Panel Handlers (Mục 8: ADMIN PANEL QUA TELEGRAM)
Provides comprehensive admin dashboard, broadcast, maintenance toggle, ban management, and daily limits.
"""

import asyncio
import logging
from datetime import datetime
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode, ChatAction
from telegram.ext import ContextTypes

from database import db
from config import ADMIN_IDS, PLATFORM_EMOJIS, PLATFORM_NAMES
from utils import escape_html, format_bytes

logger = logging.getLogger(__name__)


def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


def get_admin_dashboard_keyboard() -> InlineKeyboardMarkup:
    is_active = db.is_bot_active()
    toggle_btn_text = "🔴 Tắt Bot (Bảo trì)" if is_active else "🟢 Bật Bot (Hoạt động)"

    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔄 Làm mới", callback_data="admin_refresh"),
            InlineKeyboardButton(toggle_btn_text, callback_data="admin_toggle_bot"),
        ],
        [
            InlineKeyboardButton("🛠 Quản lý Chức năng", callback_data="admin_features"),
            InlineKeyboardButton("📢 Broadcast thông báo", callback_data="admin_broadcast_info"),
        ],
        [
            InlineKeyboardButton("⚙️ Giới hạn tải/ngày", callback_data="admin_limit_menu"),
            InlineKeyboardButton("🚫 Quản lý chặn", callback_data="admin_banned_list"),
        ],
        [
            InlineKeyboardButton("🏆 Top người dùng", callback_data="admin_top_users"),
            InlineKeyboardButton("📋 Lịch sử tải gần đây", callback_data="admin_recent_history"),
        ],
        [
            InlineKeyboardButton("🗑 Xóa Cache", callback_data="admin_clear_cache"),
        ]
    ])


def build_admin_features_text() -> str:
    features = db.get_all_features()
    status_icons = {
        "active": "🟢 Đang Bật (Hoạt động)",
        "paused": "🟡 Tạm Khóa (Bảo trì)",
        "locked": "🔴 Đã Khóa (Vô hiệu hóa)"
    }

    text = (
        "🛠 <b>BẢNG ĐIỀU KHIỂN QUẢN LÝ CHỨC NĂNG</b>\n"
        "────────────────────────\n\n"
        "<i>Quản trị viên có thể chọn từng tính năng để <b>Bật</b>, <b>Tạm khóa</b>, <b>Khóa hoàn toàn</b> hoặc <b>Xóa dữ liệu</b>:</i>\n\n"
    )
    for f in features:
        st_text = status_icons.get(f["status"], "⚪ Không rõ")
        text += f"• <b>{escape_html(f['name'])}</b>\n  └ Trạng thái: {st_text}\n\n"

    text += "👉 <i>Nhấn vào nút chức năng tương ứng bên dưới để quản lý:</i>"
    return text


def get_admin_features_keyboard() -> InlineKeyboardMarkup:
    features = db.get_all_features()
    buttons = []
    status_badges = {
        "active": "🟢",
        "paused": "🟡",
        "locked": "🔴"
    }
    for f in features:
        badge = status_badges.get(f["status"], "⚪")
        buttons.append([
            InlineKeyboardButton(
                f"{badge} {f['name']}",
                callback_data=f"admin_feat_view:{f['key']}"
            )
        ])

    buttons.append([
        InlineKeyboardButton("🔙 Quay lại Admin Panel", callback_data="admin_back_main")
    ])
    return InlineKeyboardMarkup(buttons)


def build_feature_detail_view(feature_key: str) -> tuple[str, InlineKeyboardMarkup]:
    features = {f["key"]: f for f in db.get_all_features()}
    feat = features.get(feature_key)
    if not feat:
        return "❌ Không tìm thấy chức năng!", InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Quay lại", callback_data="admin_features")]])

    status_desc = {
        "active": "🟢 <b>Đang hoạt động</b> (Người dùng truy cập bình thường)",
        "paused": "🟡 <b>Tạm khóa</b> (Bảo trì/nâng cấp tạm thời)",
        "locked": "🔴 <b>Đã khóa</b> (Vô hiệu hóa hoàn toàn)"
    }

    text = (
        f"⚙️ <b>QUẢN TRỊ CHỨC NĂNG: {escape_html(feat['name'])}</b>\n"
        "────────────────────────\n\n"
        f"📌 <b>Mã hệ thống:</b> <code>{feature_key}</code>\n"
        f"⚡ <b>Trạng thái:</b> {status_desc.get(feat['status'], feat['status'])}\n"
        f"🕒 <b>Cập nhật:</b> <code>{feat.get('updated_at', 'N/A')[:19].replace('T', ' ')}</code>\n\n"
    )

    if feature_key == "ai_chat":
        stats = db.get_ai_chat_stats()
        text += (
            f"📊 <b>Thống kê AI Chat:</b>\n"
            f"• Tổng tin nhắn đã trao đổi: <b>{stats['total_messages']:,}</b>\n"
            f"• Số người dùng đã chat: <b>{stats['total_users']:,}</b>\n\n"
        )
    elif feature_key == "video_download":
        cache_cnt = db.get_cache_count()
        text += f"📊 <b>Bộ nhớ đệm video:</b> <b>{cache_cnt:,} video</b>\n\n"
    elif feature_key == "fb_monitor":
        monitors = db.get_all_active_monitors()
        text += f"📊 <b>Số fanpage đang theo dõi:</b> <b>{len(monitors)} trang</b>\n\n"

    text += "👇 <b>Chọn thao tác thiết lập bên dưới:</b>"

    curr_status = feat["status"]
    action_row = []
    if curr_status != "active":
        action_row.append(InlineKeyboardButton("🟢 Mở Khóa (Bật)", callback_data=f"admin_feat_set:{feature_key}:active"))
    if curr_status != "paused":
        action_row.append(InlineKeyboardButton("🟡 Tạm Khóa", callback_data=f"admin_feat_set:{feature_key}:paused"))
    if curr_status != "locked":
        action_row.append(InlineKeyboardButton("🔴 Khóa Hẳn", callback_data=f"admin_feat_set:{feature_key}:locked"))

    clear_labels = {
        "ai_chat": "🗑 Xóa toàn bộ Lịch sử Chat AI",
        "video_download": "🗑 Xóa toàn bộ Cache Video",
        "fb_monitor": "🗑 Xóa lịch sử bài đăng quét",
        "tiktok_tool": "🗑 Đặt lại cấu hình"
    }
    clear_btn_label = clear_labels.get(feature_key, "🗑 Xóa dữ liệu chức năng")

    keyboard = InlineKeyboardMarkup([
        action_row,
        [
            InlineKeyboardButton(clear_btn_label, callback_data=f"admin_feat_clear:{feature_key}")
        ],
        [
            InlineKeyboardButton("🔙 Quay lại DS Chức Năng", callback_data="admin_features"),
            InlineKeyboardButton("🏠 Menu Chính", callback_data="admin_back_main")
        ]
    ])

    return text, keyboard


def build_admin_dashboard_text() -> str:
    stats = db.get_dashboard_stats()

    total_users = stats["total_users"]
    active_24h = stats["active_24h"]
    total_dl = stats["total_downloads"]
    today_dl = stats["today_downloads"]
    today_success = stats["today_success"]
    success_dl = stats["successful_downloads"]
    failed_dl = stats["failed_downloads"]
    total_bytes = stats["total_bytes"]
    banned_users = stats["banned_users"]
    is_active = stats["is_bot_active"]
    daily_limit = stats["daily_limit"]

    # Calculate success rate
    rate_str = f"{(success_dl / max(1, total_dl) * 100):.1f}%" if total_dl > 0 else "100%"

    status_str = "🟢 <b>ĐANG BẬT</b> (Bình thường)" if is_active else "🔴 <b>ĐANG TẮT</b> (Bảo trì)"
    limit_str = "<b>Không giới hạn</b>" if daily_limit <= 0 else f"<b>{daily_limit} lượt/ngày</b>"

    text = (
        "👑 <b>TRANG QUẢN TRỊ ADMIN PANEL</b>\n"
        "────────────────────────\n\n"
        f"⚡ <b>Trạng thái Bot:</b> {status_str}\n"
        f"⚙️ <b>Giới hạn tải:</b> {limit_str}\n\n"
        f"👥 <b>Tổng số người dùng:</b> <b>{total_users:,}</b>\n"
        f"🟢 <b>Hoạt động 24h qua:</b> <b>{active_24h:,}</b>\n"
        f"🚫 <b>Người dùng bị chặn:</b> <b>{banned_users:,}</b>\n\n"
        f"📥 <b>Lượt tải hôm nay:</b> <b>{today_dl:,}</b> (Thành công: <i>{today_success:,}</i>)\n"
        f"📊 <b>Tổng số lượt tải:</b> <b>{total_dl:,}</b>\n"
        f"✅ <b>Thành công:</b> <b>{success_dl:,}</b> ({rate_str})\n"
        f"❌ <b>Thất bại:</b> <b>{failed_dl:,}</b>\n"
        f"💾 <b>Tổng dung lượng đã xử lý:</b> <b>{format_bytes(total_bytes)}</b>\n"
    )

    # Platforms breakdown
    platforms = stats.get("platform_stats", {})
    if platforms:
        text += "\n🌐 <b>Lượt tải theo nền tảng:</b>\n"
        for p, count in platforms.items():
            emoji = PLATFORM_EMOJIS.get(p, "🔗")
            name = PLATFORM_NAMES.get(p, p.title())
            text += f"  {emoji} {name}: <b>{count:,}</b> lượt\n"

    cache_count = db.get_cache_count()
    text += f"\n📦 <b>Video trong Cache:</b> <b>{cache_count:,}</b>"
    return text


async def admin_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler for /admin command"""
    user_id = update.effective_user.id
    if not is_admin(user_id):
        await update.message.reply_text("⛔ <b>Bạn không có quyền truy cập trang quản trị!</b>", parse_mode=ParseMode.HTML)
        return

    text = build_admin_dashboard_text()
    await update.message.reply_text(
        text,
        parse_mode=ParseMode.HTML,
        reply_markup=get_admin_dashboard_keyboard()
    )


async def toggle_bot_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler for /toggle_bot command"""
    if not is_admin(update.effective_user.id):
        return

    new_state = not db.is_bot_active()
    db.set_bot_active(new_state)
    status_str = "🟢 ĐÃ BẬT BOT (Hoạt động bình thường)" if new_state else "🔴 ĐÃ TẮT BOT (Chế độ bảo trì)"
    await update.message.reply_text(f"⚙️ <b>{status_str}</b>", parse_mode=ParseMode.HTML)


async def set_limit_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler for /setlimit <number>"""
    if not is_admin(update.effective_user.id):
        return

    if not context.args:
        current = db.get_daily_limit()
        await update.message.reply_text(
            f"ℹ️ Giới hạn tải hiện tại: <b>{current if current > 0 else 'Vô hạn'}</b>\n"
            f"Cú pháp: <code>/setlimit &lt;số_lượt&gt;</code> (0 = Không giới hạn)",
            parse_mode=ParseMode.HTML
        )
        return

    try:
        limit = int(context.args[0])
        db.set_daily_limit(limit)
        limit_display = "Không giới hạn" if limit <= 0 else f"{limit} lượt/ngày"
        await update.message.reply_text(
            f"✅ <b>Đã cập nhật giới hạn tải:</b> {limit_display}",
            parse_mode=ParseMode.HTML
        )
    except ValueError:
        await update.message.reply_text("❌ Vui lòng nhập số nguyên hợp lệ!")


async def ban_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler for /ban <user_id> [lý do]"""
    if not is_admin(update.effective_user.id):
        return

    if not context.args:
        await update.message.reply_text(
            "Cú pháp: <code>/ban &lt;user_id&gt; [lý do]</code>",
            parse_mode=ParseMode.HTML
        )
        return

    try:
        target_id = int(context.args[0])
        reason = " ".join(context.args[1:]) if len(context.args) > 1 else "Vi phạm quy định"
        success = db.set_user_ban(target_id, True, reason)
        if success:
            await update.message.reply_text(
                f"🚫 <b>Đã chặn người dùng:</b> <code>{target_id}</code>\n"
                f"📝 <b>Lý do:</b> {escape_html(reason)}",
                parse_mode=ParseMode.HTML
            )
        else:
            await update.message.reply_text(f"❌ Không tìm thấy user ID <code>{target_id}</code> trong hệ thống.", parse_mode=ParseMode.HTML)
    except ValueError:
        await update.message.reply_text("❌ User ID không hợp lệ!")


async def unban_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler for /unban <user_id>"""
    if not is_admin(update.effective_user.id):
        return

    if not context.args:
        await update.message.reply_text("Cú pháp: <code>/unban &lt;user_id&gt;</code>", parse_mode=ParseMode.HTML)
        return

    try:
        target_id = int(context.args[0])
        success = db.set_user_ban(target_id, False, "")
        if success:
            await update.message.reply_text(
                f"✅ <b>Đã bỏ chặn người dùng:</b> <code>{target_id}</code>",
                parse_mode=ParseMode.HTML
            )
        else:
            await update.message.reply_text(f"❌ Không tìm thấy user ID <code>{target_id}</code> trong hệ thống.", parse_mode=ParseMode.HTML)
    except ValueError:
        await update.message.reply_text("❌ User ID không hợp lệ!")


async def broadcast_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler for /broadcast <message>"""
    if not is_admin(update.effective_user.id):
        return

    if not context.args:
        await update.message.reply_text(
            "📢 <b>Cú pháp gửi thông báo:</b>\n"
            "<code>/broadcast &lt;nội dung thông báo&gt;</code>\n\n"
            "Ví dụ: <code>/broadcast Bot vừa cập nhật tính năng tải video 4K siêu nhanh!</code>",
            parse_mode=ParseMode.HTML
        )
        return

    broadcast_text = " ".join(context.args)
    status_msg = await update.message.reply_text("⏳ <b>Đang chuẩn bị gửi thông báo đến toàn bộ người dùng...</b>", parse_mode=ParseMode.HTML)

    users = db.get_all_users(limit=10000)
    total_targets = len(users)
    sent_success = 0
    sent_failed = 0

    formatted_msg = (
        "📢 <b>THÔNG BÁO TỪ QUẢN TRỊ VIÊN:</b>\n"
        "────────────────────────\n\n"
        f"{broadcast_text}\n\n"
        "────────────────────────\n"
        "🚀 <i>Bot Tải Video Đa Nền Tảng</i>"
    )

    for i, u in enumerate(users, 1):
        uid = u["user_id"]
        # Skip banned users
        if u.get("is_banned"):
            continue

        try:
            await context.bot.send_message(
                chat_id=uid,
                text=formatted_msg,
                parse_mode=ParseMode.HTML,
                disable_web_page_preview=True
            )
            sent_success += 1
        except Exception:
            sent_failed += 1

        # Rate-limiting: sleep 0.04s (approx 25 msg/s max)
        await asyncio.sleep(0.04)

        # Update progress every 25 users
        if i % 25 == 0 or i == total_targets:
            try:
                await status_msg.edit_text(
                    f"📤 <b>Đang gửi broadcast... ({i}/{total_targets})</b>\n"
                    f"✅ Thành công: <b>{sent_success}</b> | ❌ Thất bại: <b>{sent_failed}</b>",
                    parse_mode=ParseMode.HTML
                )
            except Exception:
                pass

    await status_msg.edit_text(
        "🎉 <b>HOÀN TẤT BROADCAST THÔNG BÁO!</b>\n\n"
        f"👥 Tổng người nhận: <b>{total_targets}</b>\n"
        f"✅ Gửi thành công: <b>{sent_success}</b>\n"
        f"❌ Gửi thất bại: <b>{sent_failed}</b> (User chặn bot/xóa tài khoản)",
        parse_mode=ParseMode.HTML
    )


# ================= ADMIN CALLBACK QUERIES =================
async def admin_callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not query or not is_admin(query.from_user.id):
        await query.answer("⛔ Bạn không có quyền quản trị!", show_alert=True)
        return

    data = query.data
    await query.answer()

    if data == "admin_refresh":
        text = build_admin_dashboard_text()
        await query.edit_message_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=get_admin_dashboard_keyboard()
        )

    elif data == "admin_toggle_bot":
        new_state = not db.is_bot_active()
        db.set_bot_active(new_state)
        text = build_admin_dashboard_text()
        await query.edit_message_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=get_admin_dashboard_keyboard()
        )

    elif data == "admin_limit_menu":
        current_limit = db.get_daily_limit()
        limit_text = (
            "⚙️ <b>CÀI ĐẶT GIỚI HẠN LƯỢT TẢI HÀNG NGÀY</b>\n\n"
            f"Hiện tại: <b>{current_limit if current_limit > 0 else 'Không giới hạn'}</b> lượt/ngày cho mỗi người dùng.\n\n"
            "Chọn mức giới hạn bên dưới hoặc gõ lệnh: <code>/setlimit &lt;số&gt;</code>"
        )
        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("♾ Vô hạn (0)", callback_data="admin_setlimit_0"),
                InlineKeyboardButton("5 lượt", callback_data="admin_setlimit_5"),
                InlineKeyboardButton("10 lượt", callback_data="admin_setlimit_10"),
            ],
            [
                InlineKeyboardButton("20 lượt", callback_data="admin_setlimit_20"),
                InlineKeyboardButton("50 lượt", callback_data="admin_setlimit_50"),
                InlineKeyboardButton("100 lượt", callback_data="admin_setlimit_100"),
            ],
            [
                InlineKeyboardButton("🔙 Quay lại Admin Panel", callback_data="admin_back_main")
            ]
        ])
        await query.edit_message_text(limit_text, parse_mode=ParseMode.HTML, reply_markup=keyboard)

    elif data.startswith("admin_setlimit_"):
        limit_val = int(data.split("_")[-1])
        db.set_daily_limit(limit_val)
        display = "Không giới hạn" if limit_val <= 0 else f"{limit_val} lượt/ngày"
        await query.answer(f"✅ Đã đặt giới hạn: {display}", show_alert=True)
        text = build_admin_dashboard_text()
        await query.edit_message_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=get_admin_dashboard_keyboard()
        )

    elif data == "admin_banned_list":
        banned = db.get_banned_users()
        if not banned:
            banned_text = (
                "🚫 <b>DANH SÁCH NGƯỜI DÙNG BỊ CHẶN</b>\n\n"
                "<i>Hiện tại không có người dùng nào bị chặn!</i>\n\n"
                "• Chặn người dùng: <code>/ban &lt;user_id&gt; [lý do]</code>\n"
                "• Bỏ chặn: <code>/unban &lt;user_id&gt;</code>"
            )
        else:
            banned_text = f"🚫 <b>DANH SÁCH NGƯỜI DÙNG BỊ CHẶN ({len(banned)} users)</b>\n\n"
            for b in banned:
                name = escape_html(b.get("first_name", "N/A"))
                uname = f"@{b['username']}" if b.get("username") else "Không username"
                reason = escape_html(b.get("ban_reason", "Không lý do"))
                banned_text += (
                    f"• <b>{name}</b> ({uname})\n"
                    f"  ID: <code>{b['user_id']}</code> | Lý do: <i>{reason}</i>\n"
                    f"  Gỡ chặn: <code>/unban {b['user_id']}</code>\n\n"
                )

        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("🔙 Quay lại Admin Panel", callback_data="admin_back_main")]
        ])
        await query.edit_message_text(banned_text, parse_mode=ParseMode.HTML, reply_markup=keyboard)

    elif data == "admin_top_users":
        top_users = db.get_all_users(limit=15)
        top_text = "🏆 <b>TOP 15 NGƯỜI DÙNG TẢI NHIỀU NHẤT</b>\n\n"
        medals = ["🥇", "🥈", "🥉"]

        for i, u in enumerate(top_users):
            medal = medals[i] if i < 3 else f"#{i+1}"
            name = escape_html(u.get("first_name", "N/A"))
            uname = f"@{u['username']}" if u.get("username") else ""
            dl_count = u.get("download_count", 0)
            bytes_str = format_bytes(u.get("total_bytes", 0))

            top_text += f"{medal} <b>{name}</b> {uname} [<code>{u['user_id']}</code>]\n"
            top_text += f"   📥 <b>{dl_count:,}</b> video | 💾 <b>{bytes_str}</b>\n\n"

        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("🔙 Quay lại Admin Panel", callback_data="admin_back_main")]
        ])
        await query.edit_message_text(top_text, parse_mode=ParseMode.HTML, reply_markup=keyboard)

    elif data == "admin_recent_history":
        with db.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("""
                SELECT d.*, u.first_name, u.username
                FROM downloads d
                LEFT JOIN users u ON d.user_id = u.user_id
                ORDER BY d.id DESC LIMIT 10
            """)
            recent_rows = [dict(r) for r in cur.fetchall()]

        if not recent_rows:
            history_text = "📋 <b>LỊCH SỬ TẢI GẦN ĐÂY</b>\n\n<i>Chưa có lượt tải nào được ghi nhận.</i>"
        else:
            history_text = "📋 <b>10 LƯỢT TẢI GẦN ĐÂY NHẤT</b>\n\n"
            for row in recent_rows:
                status_icon = "✅" if row["status"] == "success" else "❌"
                plat = row.get("platform", "unknown")
                emoji = PLATFORM_EMOJIS.get(plat, "🔗")
                user_display = escape_html(row.get("first_name", "User"))
                title = escape_html(row.get("title", "Video")[:30])
                time_str = row.get("created_at", "")[11:19]
                size_str = format_bytes(row.get("file_size_bytes", 0))

                history_text += (
                    f"{status_icon} {emoji} <b>{title}</b>\n"
                    f"   👤 {user_display} | 💾 {size_str} | ⏰ {time_str}\n"
                )

        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("🔄 Làm mới", callback_data="admin_recent_history")],
            [InlineKeyboardButton("🔙 Quay lại Admin Panel", callback_data="admin_back_main")]
        ])
        await query.edit_message_text(history_text, parse_mode=ParseMode.HTML, reply_markup=keyboard)

    elif data == "admin_clear_cache":
        deleted = db.clear_cache()
        await query.answer(f"🗑 Đã xóa sạch {deleted} video trong cache!", show_alert=True)
        text = build_admin_dashboard_text()
        await query.edit_message_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=get_admin_dashboard_keyboard()
        )

    elif data == "admin_features":
        text = build_admin_features_text()
        keyboard = get_admin_features_keyboard()
        await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=keyboard)

    elif data.startswith("admin_feat_view:"):
        feat_key = data.split(":", 1)[1]
        text, keyboard = build_feature_detail_view(feat_key)
        await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=keyboard)

    elif data.startswith("admin_feat_set:"):
        _, feat_key, new_status = data.split(":", 2)
        db.set_feature_status(feat_key, new_status)
        status_labels = {"active": "🟢 BẬT", "paused": "🟡 TẠM KHÓA", "locked": "🔴 KHÓA HẲN"}
        await query.answer(f"✅ Đã đổi trạng thái: {status_labels.get(new_status, new_status)}", show_alert=True)
        text, keyboard = build_feature_detail_view(feat_key)
        await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=keyboard)

    elif data.startswith("admin_feat_clear:"):
        feat_key = data.split(":", 1)[1]
        res = db.clear_feature_data(feat_key)
        await query.answer(res["message"], show_alert=True)
        text, keyboard = build_feature_detail_view(feat_key)
        await query.edit_message_text(text, parse_mode=ParseMode.HTML, reply_markup=keyboard)

    elif data == "admin_broadcast_info":
        info_text = (
            "📢 <b>HƯỚNG DẪN GỬI THÔNG BÁO (BROADCAST)</b>\n\n"
            "Để gửi tin nhắn thông báo đến <b>toàn bộ người dùng bot</b>, sử dụng lệnh:\n\n"
            "<code>/broadcast &lt;nội dung thông báo&gt;</code>\n\n"
            "Ví dụ:\n"
            "<code>/broadcast Hệ thống vừa hoàn tất bảo trì, nâng cấp tốc độ tải video!</code>"
        )
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("🔙 Quay lại Admin Panel", callback_data="admin_back_main")]
        ])
        await query.edit_message_text(info_text, parse_mode=ParseMode.HTML, reply_markup=keyboard)

    elif data == "admin_back_main":
        text = build_admin_dashboard_text()
        await query.edit_message_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=get_admin_dashboard_keyboard()
        )


async def admin_features_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler for /features or /chucnang command"""
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("⛔ <b>Bạn không có quyền quản trị!</b>", parse_mode=ParseMode.HTML)
        return

    text = build_admin_features_text()
    keyboard = get_admin_features_keyboard()
    await update.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=keyboard)


async def admin_feature_set_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler for /feature_set <key> <active|paused|locked>"""
    if not is_admin(update.effective_user.id):
        return

    if len(context.args) < 2:
        await update.message.reply_text(
            "ℹ️ <b>Cú pháp:</b> <code>/feature_set &lt;mã_chức_năng&gt; &lt;active|paused|locked&gt;</code>\n\n"
            "Ví dụ:\n"
            "• <code>/feature_set ai_chat paused</code> (Tạm khóa chat AI)\n"
            "• <code>/feature_set ai_chat active</code> (Bật chat AI)\n"
            "• <code>/feature_set video_download locked</code> (Khóa tải video)\n\n"
            "Mã chức năng: <code>ai_chat</code>, <code>video_download</code>, <code>fb_monitor</code>, <code>tiktok_tool</code>",
            parse_mode=ParseMode.HTML
        )
        return

    key = context.args[0].strip().lower()
    if key in ("gpt", "ai"): key = "ai_chat"
    elif key in ("video", "download"): key = "video_download"
    elif key in ("monitor", "theodoi", "fb"): key = "fb_monitor"
    elif key in ("tiktok", "t"): key = "tiktok_tool"

    status = context.args[1].strip().lower()
    if status in ("bật", "bat", "on"): status = "active"
    elif status in ("tamkhoa", "pause"): status = "paused"
    elif status in ("khoa", "lock", "off"): status = "locked"

    ok = db.set_feature_status(key, status)
    if ok:
        status_labels = {"active": "🟢 BẬT (HOẠT ĐỘNG)", "paused": "🟡 TẠM KHÓA (BẢO TRÌ)", "locked": "🔴 ĐÃ KHÓA"}
        await update.message.reply_text(
            f"✅ <b>Đã cập nhật trạng thái chức năng:</b> <code>{key}</code> -> <b>{status_labels.get(status, status.upper())}</b>",
            parse_mode=ParseMode.HTML
        )
    else:
        await update.message.reply_text("❌ Trạng thái không hợp lệ! Dùng: <code>active</code>, <code>paused</code>, hoặc <code>locked</code>", parse_mode=ParseMode.HTML)


async def admin_feature_clear_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler for /feature_clear <key>"""
    if not is_admin(update.effective_user.id):
        return

    if not context.args:
        await update.message.reply_text(
            "ℹ️ <b>Cú pháp:</b> <code>/feature_clear &lt;mã_chức_năng&gt;</code>\n\n"
            "Mã chức năng: <code>ai_chat</code> (Xóa chat history), <code>video_download</code> (Xóa cache), <code>fb_monitor</code> (Xóa lịch sử quét)",
            parse_mode=ParseMode.HTML
        )
        return

    key = context.args[0].strip().lower()
    if key in ("gpt", "ai"): key = "ai_chat"
    elif key in ("video", "download"): key = "video_download"
    elif key in ("monitor", "theodoi", "fb"): key = "fb_monitor"

    res = db.clear_feature_data(key)
    await update.message.reply_text(f"🧹 <b>{res['message']}</b>", parse_mode=ParseMode.HTML)
