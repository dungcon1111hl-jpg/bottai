"""
Facebook & RSS Page Monitoring Handler
Monitors Facebook pages/fanpages via RSS feeds (e.g. RSS.app, RSSBridge) every 60 seconds.
Automatically downloads new videos and delivers them directly to users via Telegram.
"""

import re
import html
import time
import shutil
import logging
import asyncio
from pathlib import Path
from datetime import datetime, timezone, timedelta
from typing import Optional, Dict, Any, List, Tuple

import requests
import feedparser
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode, ChatAction
from telegram.ext import ContextTypes

from database import db
from config import DOWNLOAD_DIR, MAX_FILE_SIZE
from downloader import download_queue
from utils import escape_html, format_bytes, send_video_via_requests
from handlers.admin_handlers import is_admin

logger = logging.getLogger("MonitorHandler")

VN_TZ = timezone(timedelta(hours=7))

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/rss+xml,application/xml,text/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
}


# ================= FEED PARSING & EXTRACTION =================
def normalize_rss_url(url: str) -> str:
    """Normalizes RSS.app preview dashboard links to direct XML feed links"""
    u = url.strip()
    m = re.search(r"rss\.app/r/feed/([a-zA-Z0-9_-]+)", u)
    if m:
        return f"https://rss.app/feeds/{m.group(1)}.xml"
    m2 = re.search(r"rss\.app/feeds/([a-zA-Z0-9_-]+)$", u)
    if m2:
        return f"https://rss.app/feeds/{m2.group(1)}.xml"
    return u


def fetch_feed(rss_url: str, timeout: int = 15) -> Tuple[Optional[str], List[Dict[str, Any]]]:
    """
    Fetches and parses an RSS feed URL using requests + feedparser.
    Returns (feed_title, list_of_parsed_entries).
    """
    norm_url = normalize_rss_url(rss_url)
    try:
        resp = requests.get(norm_url, headers=HEADERS, timeout=timeout)
        if resp.status_code == 404 and "Feed not saved" in resp.text:
            return "NOT_SAVED", []
        if resp.status_code != 200:
            logger.warning(f"Failed to fetch RSS feed {norm_url}: HTTP {resp.status_code}")
            return None, []

        feed = feedparser.parse(resp.content)
        if feed.bozo and not feed.entries and not getattr(feed, "feed", None):
            logger.warning(f"feedparser bozo exception for {norm_url}: {feed.bozo_exception}")
            return None, []

        feed_title = getattr(feed.feed, "title", "Facebook Fanpage") or "Facebook Fanpage"
        clean_title = re.sub(r"\s+", " ", html.unescape(feed_title)).strip()

        parsed_entries = []
        for entry in feed.entries:
            parsed = extract_entry_details(entry)
            if parsed:
                parsed_entries.append(parsed)

        return clean_title, parsed_entries
    except Exception as e:
        logger.error(f"Exception fetching feed {norm_url}: {e}")
        return None, []


def extract_entry_details(entry: Any) -> Optional[Dict[str, Any]]:
    """
    Extracts post ID, title, direct Facebook video URL, publication date, and description from a feed entry.
    """
    entry_id = getattr(entry, "id", None) or getattr(entry, "guid", None) or getattr(entry, "link", None)
    if not entry_id:
        return None

    title = getattr(entry, "title", "") or ""
    clean_title = re.sub(r"\s+", " ", html.unescape(title)).strip()

    link = getattr(entry, "link", "") or ""
    summary = getattr(entry, "summary", "") or getattr(entry, "description", "") or ""

    # Parse published time
    published_str = ""
    if getattr(entry, "published_parsed", None):
        try:
            dt = datetime(*entry.published_parsed[:6], tzinfo=timezone.utc).astimezone(VN_TZ)
            published_str = dt.strftime("%H:%M:%S ngày %d/%m/%Y")
        except Exception:
            published_str = getattr(entry, "published", "")
    else:
        published_str = getattr(entry, "published", "")

    # Look for candidate Facebook video URLs in link or summary
    video_url = None
    is_video = False

    # Check if entry.link is a video/reel/watch URL
    if re.search(r"facebook\.com/(?:watch/\?v=\d+|[^/]+/videos/\d+|reel/\d+|videos/\d+|watch/)", link):
        video_url = link
        is_video = True
    elif "facebook.com" in link:
        # Check if summary has direct video links
        v_matches = re.findall(r'https?://(?:www\.)?facebook\.com/(?:watch/\?v=\d+|[^/]+/videos/\d+|reel/\d+|videos/\d+)', summary)
        if v_matches:
            video_url = v_matches[0]
            is_video = True
        else:
            # Check for media content enclosures
            media_content = getattr(entry, "media_content", [])
            for mc in media_content:
                if mc.get("medium") == "video" or (mc.get("url") and ".mp4" in mc["url"]):
                    video_url = mc.get("url")
                    is_video = True
                    break

            if not video_url:
                # Default candidate is the post link itself (pipeline will probe for video)
                video_url = link

    return {
        "id": str(entry_id),
        "title": clean_title,
        "link": link,
        "video_url": video_url or link,
        "published": published_str,
        "summary": summary,
        "is_video": is_video
    }


# ================= TELEGRAM COMMAND: /theodoi =================
async def theodoi_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Handles /theodoi <RSS link or Fanpage link>
    """
    if not update.message:
        return

    user = update.effective_user
    chat = update.effective_chat
    if not user or not chat:
        return

    if db.is_user_banned(user.id):
        await update.message.reply_text("🚫 <b>Tài khoản của bạn đã bị chặn.</b>", parse_mode=ParseMode.HTML)
        return

    if not db.is_bot_active() and not is_admin(user.id):
        await update.message.reply_text("🔧 <b>Hệ thống đang tạm bảo trì. Vui lòng quay lại sau!</b>", parse_mode=ParseMode.HTML)
        return

    can_mon, mon_access_msg = db.check_feature_access("fb_monitor", user.id)
    if not can_mon:
        await update.message.reply_text(mon_access_msg, parse_mode=ParseMode.HTML)
        return

    args = context.args
    if not args:
        # Show help and current active monitors
        monitors = db.get_user_monitors(user.id)
        count_active = sum(1 for m in monitors if m.get("is_active") == 1)

        guide_msg = (
            "📡 <b>TỰ ĐỘNG THEO DÕI FANPAGE & TẢI VIDEO MỚI</b>\n\n"
            "📖 <b>Cách kích hoạt theo dõi:</b>\n"
            "<code>/theodoi &lt;đường link RSS.app hoặc link Fanpage&gt;</code>\n\n"
            "💡 <b>Ví dụ:</b>\n"
            "• <code>/theodoi https://rss.app/feeds/abcdef123456.xml</code>\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "❓ <b>TẠI SAO DÙNG PHƯƠNG ÁN RSS.APP?</b>\n"
            "• Facebook chặn bot quét tự động bằng Login Wall & Anti-Bot.\n"
            "• <b>RSS.app</b> giúp chuyển toàn bộ bài đăng/video của Fanpage thành nguồn RSS chuẩn XML cực kỳ ổn định.\n"
            "• Bot sẽ quét định kỳ <b>mỗi 1 phút</b>. Khi page đăng video mới, bot lập tức phát hiện, tải video độ phân giải cao và gửi thẳng vào đây cho bạn!\n\n"
            f"📊 <b>Trạng thái của bạn:</b> Đang theo dõi <b>{count_active}/{len(monitors)} trang</b>\n"
            "👉 Gõ lệnh <code>/dstheodoi</code> để quản lý danh sách các trang đang theo dõi."
        )

        buttons = [
            [InlineKeyboardButton("📋 Danh sách trang đang theo dõi", callback_data="mon_list")],
            [InlineKeyboardButton("🌐 Tạo RSS Facebook miễn phí trên RSS.app", url="https://rss.app/rss-feed/create-facebook-rss-feed")]
        ]
        await update.message.reply_text(
            guide_msg,
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(buttons),
            disable_web_page_preview=True
        )
        return

    input_url = args[0].strip()

    # Case 1: User pasted a direct Facebook link instead of an RSS feed
    is_fb_direct = ("facebook.com" in input_url or "fb.com" in input_url or "fb.watch" in input_url) and not (".xml" in input_url or "rss" in input_url)

    if is_fb_direct:
        help_text = (
            "⚠️ <b>BẠN VỪA GỬI LINK FACEBOOK TRỰC TIẾP!</b>\n\n"
            "Để bot có thể quét tự động <b>mỗi 1 phút mà không bị Facebook chặn</b>, bạn cần dùng nguồn RSS do <b>RSS.app</b> tạo:\n\n"
            "🛠 <b>HƯỚNG DẪN TẠO RSS FEED (30 GIÂY):</b>\n"
            "1️⃣ Bấm vào nút bên dưới để mở trang tạo RSS của RSS.app\n"
            f"2️⃣ Dán link Fanpage của bạn: <code>{escape_html(input_url)}</code>\n"
            "3️⃣ Bấm nút <b>Generate</b> để nhận link RSS\n"
            "4️⃣ Sao chép link RSS (dạng: <code>https://rss.app/feeds/xxxx.xml</code>)\n"
            "5️⃣ Gửi lại cho bot theo cú pháp:\n"
            "👉 <code>/theodoi https://rss.app/feeds/xxxx.xml</code>\n\n"
            "⚡ <i>Sau khi thêm, bot sẽ tự động tải video mới nhất và gửi ngay cho bạn khi page đăng bài!</i>"
        )
        buttons = [
            [InlineKeyboardButton("🌐 Mở RSS.app Tạo Feed Ngay", url="https://rss.app/rss-feed/create-facebook-rss-feed")]
        ]
        await update.message.reply_text(
            help_text,
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(buttons),
            disable_web_page_preview=True
        )
        return

    # Case 2: User provided an RSS feed URL
    norm_url = normalize_rss_url(input_url)
    status_msg = await update.message.reply_text(
        f"⏳ <b>Đang kiểm tra kết nối nguồn RSS:</b>\n<code>{escape_html(norm_url[:60])}</code>...\n"
        "⚡ <i>Vui lòng đợi giây lát...</i>",
        parse_mode=ParseMode.HTML
    )

    feed_title, entries = fetch_feed(norm_url)
    if feed_title == "NOT_SAVED":
        feed_id_m = re.search(r"rss\.app/feeds/([a-zA-Z0-9_-]+)\.xml", norm_url)
        feed_id = feed_id_m.group(1) if feed_id_m else ""
        dashboard_url = f"https://rss.app/r/feed/{feed_id}" if feed_id else "https://rss.app"
        not_saved_msg = (
            "⚠️ <b>FEED NÀY CHƯA ĐƯỢC LƯU TRÊN RSS.APP!</b>\n\n"
            "Bạn đang ở trang xem trước (Preview) của RSS.app. Để bot có thể đọc được XML, bạn chỉ cần <b>lưu feed vào tài khoản</b>:\n\n"
            "👉 <b>Cách kích hoạt cực kỳ nhanh (30 giây):</b>\n"
            f"1️⃣ Mở trang Dashboard của feed: <a href='{dashboard_url}'>{dashboard_url}</a>\n"
            "2️⃣ Bấm nút <b>Sign Up</b> (hoặc đăng nhập bằng Google miễn phí)\n"
            "3️⃣ Bấm nút <b>Save Feed</b> (Lưu feed)\n"
            "4️⃣ Sau khi lưu xong, quay lại đây gửi lại link:\n"
            f"👉 <code>/theodoi {norm_url}</code>\n\n"
            "⚡ <i>Ngay khi bạn lưu, bot sẽ kết nối ngay lập tức và tự động tải video mới mỗi 1 phút!</i>"
        )
        buttons = [
            [InlineKeyboardButton("🌐 Mở Trang RSS.app Để Lưu Feed", url=dashboard_url)]
        ]
        await status_msg.edit_text(
            not_saved_msg,
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(buttons),
            disable_web_page_preview=True
        )
        return

    if not feed_title or not entries:
        await status_msg.edit_text(
            "❌ <b>Không thể đọc nguồn RSS này!</b>\n\n"
            "📝 <b>Nguyên nhân có thể:</b>\n"
            "• Đường link RSS không đúng định dạng XML hoặc chưa được kích hoạt\n"
            "• Trang Fanpage có thể ở chế độ riêng tư hoặc chưa có bài viết nào\n"
            "• Vui lòng kiểm tra lại link trên trình duyệt hoặc tạo lại tại <a href='https://rss.app'>RSS.app</a>",
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True
        )
        return

    # Find the newest entry to set as baseline (prevent spamming past posts)
    newest_entry = entries[0]
    last_id = newest_entry["id"]
    last_title = newest_entry["title"]
    last_time = newest_entry["published"]

    # Save to database
    monitor_id = db.add_monitor(
        user_id=user.id,
        chat_id=chat.id,
        target_url=input_url,
        rss_url=norm_url,
        page_name=feed_title,
        last_entry_id=last_id,
        last_entry_title=last_title,
        last_entry_time=last_time
    )

    # Mark all currently existing entries in history so only FUTURE posts trigger downloads
    for ent in entries:
        db.record_sent_entry(
            monitor_id=monitor_id,
            entry_id=ent["id"],
            entry_url=ent["link"],
            entry_title=ent["title"]
        )

    success_msg = (
        "✅ <b>ĐÃ KÍCH HOẠT THEO DÕI FANPAGE THÀNH CÔNG!</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"📌 <b>Tên trang:</b> <b>{escape_html(feed_title)}</b>\n"
        f"🆔 Mã theo dõi: <code>#{monitor_id}</code>\n"
        f"📡 Nguồn RSS: <code>{escape_html(input_url[:40])}...</code>\n"
        "⏱ <b>Tần suất quét:</b> <code>1 phút / lần</code>\n\n"
        f"📝 <b>Bài viết mới nhất hiện tại:</b>\n"
        f"• <i>{escape_html(last_title[:100])}</i>\n"
        f"• ⏰ {last_time or 'Vừa xong'}\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "⚡ <b>Cơ chế hoạt động:</b>\n"
        "• Bot sẽ kiểm tra nguồn RSS tự động sau mỗi <b>60 giây</b>.\n"
        "• Ngay khi Fanpage đăng bài hoặc video mới, bot sẽ tự động tải video chất lượng cao và gửi trực tiếp vào đây cho bạn!\n"
        "• Bạn có thể gõ <code>/dstheodoi</code> để xem và quản lý danh sách."
    )

    buttons = [
        [
            InlineKeyboardButton("📋 Quản lý danh sách", callback_data="mon_list"),
            InlineKeyboardButton("🗑 Hủy theo dõi", callback_data=f"mon_del:{monitor_id}")
        ]
    ]

    await status_msg.edit_text(
        success_msg,
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(buttons),
        disable_web_page_preview=True
    )


# ================= TELEGRAM COMMAND: /dstheodoi =================
async def dstheodoi_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Displays the list of monitored pages for the current user.
    """
    user = update.effective_user
    if not user:
        return

    monitors = db.get_user_monitors(user.id)
    if not monitors:
        msg = (
            "📋 <b>DANH SÁCH THEO DÕI CỦA BẠN</b>\n\n"
            "Hiện tại bạn chưa đăng ký theo dõi Fanpage nào!\n\n"
            "👉 Hãy dùng lệnh:\n"
            "<code>/theodoi &lt;link RSS do RSS.app tạo&gt;</code>\n"
            "để bắt đầu theo dõi tự động."
        )
        buttons = [
            [InlineKeyboardButton("🌐 Tạo RSS Facebook trên RSS.app", url="https://rss.app/rss-feed/create-facebook-rss-feed")]
        ]
        if update.callback_query:
            await update.callback_query.edit_message_text(
                msg, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(buttons)
            )
        else:
            await update.message.reply_text(
                msg, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(buttons)
            )
        return

    text_lines = [
        "📋 <b>DANH SÁCH FANPAGE ĐANG THEO DÕI</b>",
        f"Tổng cộng: <b>{len(monitors)} trang</b> | Quét mỗi <b>1 phút/lần</b>\n"
    ]

    keyboard = []
    for m in monitors:
        status_icon = "🟢 Đang quét" if m.get("is_active") == 1 else "⏸ Tạm dừng"
        page_name = m.get("page_name") or "Fanpage"
        total_sent = m.get("total_sent", 0)
        last_check = m.get("last_checked_at")
        last_check_str = last_check.split("T")[-1][:8] if last_check and "T" in last_check else "Chờ quét"

        text_lines.append(
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"🆔 <b>#{m['id']}</b> | <b>{escape_html(page_name)}</b>\n"
            f"📊 Trạng thái: <b>{status_icon}</b>\n"
            f"📥 Đã tự động gửi: <b>{total_sent} video/bài</b>\n"
            f"⏱ Lần quét gần nhất: <code>{last_check_str}</code>"
        )

        toggle_btn_text = "⏸ Tạm dừng" if m.get("is_active") == 1 else "▶️ Bật lại"
        keyboard.append([
            InlineKeyboardButton(f"{toggle_btn_text} #{m['id']}", callback_data=f"mon_tog:{m['id']}"),
            InlineKeyboardButton(f"🔄 Quét ngay #{m['id']}", callback_data=f"mon_chk:{m['id']}"),
            InlineKeyboardButton(f"🗑 Hủy #{m['id']}", callback_data=f"mon_del:{m['id']}")
        ])

    keyboard.append([
        InlineKeyboardButton("🔄 Làm mới danh sách", callback_data="mon_list"),
        InlineKeyboardButton("➕ Thêm trang mới", callback_data="mon_add_guide")
    ])

    final_text = "\n".join(text_lines)

    if update.callback_query:
        await update.callback_query.edit_message_text(
            final_text,
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(keyboard),
            disable_web_page_preview=True
        )
    else:
        await update.message.reply_text(
            final_text,
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(keyboard),
            disable_web_page_preview=True
        )


# ================= TELEGRAM COMMAND: /huytheodoi =================
async def huytheodoi_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Handles /huytheodoi <id>
    """
    if not update.message:
        return

    user = update.effective_user
    if not user:
        return

    args = context.args
    if not args:
        await update.message.reply_text(
            "📖 <b>Cách dùng:</b> <code>/huytheodoi &lt;Mã ID trang&gt;</code>\n"
            "Ví dụ: <code>/huytheodoi 1</code>\n\n"
            "Gõ <code>/dstheodoi</code> để xem mã ID các trang đang theo dõi.",
            parse_mode=ParseMode.HTML
        )
        return

    try:
        mon_id = int(args[0].replace("#", ""))
    except ValueError:
        await update.message.reply_text("❌ Mã ID không hợp lệ. Vui lòng nhập số nguyên (Ví dụ: /huytheodoi 1).")
        return

    success = db.delete_monitor(mon_id, user.id)
    if success:
        await update.message.reply_text(f"✅ Đã hủy theo dõi trang <b>#{mon_id}</b> thành công!", parse_mode=ParseMode.HTML)
    else:
        await update.message.reply_text(f"❌ Không tìm thấy trang với mã <b>#{mon_id}</b> trong danh sách của bạn.", parse_mode=ParseMode.HTML)


# ================= CALLBACK ROUTER FOR MONITORS =================
async def monitor_callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Handles inline button actions for monitored pages.
    """
    query = update.callback_query
    if not query or not query.data:
        return

    data = query.data
    user = update.effective_user
    if not user:
        return

    if data == "mon_list":
        await query.answer("🔄 Đang tải danh sách...")
        await dstheodoi_command(update, context)
        return

    if data == "mon_add_guide":
        await query.answer()
        guide = (
            "➕ <b>CÁCH THÊM TRANG THEO DÕI MỚI</b>\n\n"
            "1️⃣ Truy cập: <a href='https://rss.app/rss-feed/create-facebook-rss-feed'>RSS.app Facebook Generator</a>\n"
            "2️⃣ Dán link Fanpage cần theo dõi và bấm <b>Generate</b>\n"
            "3️⃣ Lấy link RSS (dạng <code>https://rss.app/feeds/xxxx.xml</code>)\n"
            "4️⃣ Gửi cho bot: <code>/theodoi &lt;link_rss&gt;</code>"
        )
        await query.message.reply_text(
            guide,
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True
        )
        return

    if data.startswith("mon_tog:"):
        mon_id = int(data.split(":")[1])
        new_status = db.toggle_monitor_status(mon_id, user.id)
        if new_status is not None:
            status_text = "🟢 Đã bật lại quét" if new_status == 1 else "⏸ Đã tạm dừng quét"
            await query.answer(f"{status_text} cho #{mon_id}!", show_alert=True)
            await dstheodoi_command(update, context)
        else:
            await query.answer("❌ Không tìm thấy trang.", show_alert=True)
        return

    if data.startswith("mon_del:"):
        mon_id = int(data.split(":")[1])
        db.delete_monitor(mon_id, user.id)
        await query.answer(f"🗑 Đã hủy theo dõi #{mon_id}!", show_alert=True)
        await dstheodoi_command(update, context)
        return

    if data.startswith("mon_chk:"):
        mon_id = int(data.split(":")[1])
        await query.answer("⏳ Đang quét kiểm tra bài mới...")
        mon = db.get_monitor_by_id(mon_id)
        if mon:
            sent_count = await check_single_monitor(context.application, mon)
            if sent_count > 0:
                await query.message.reply_text(
                    f"🎉 <b>Phát hiện & đã gửi {sent_count} bài viết/video mới từ #{mon_id}!</b>",
                    parse_mode=ParseMode.HTML
                )
            else:
                await query.message.reply_text(
                    f"ℹ️ Trang <b>#{mon_id}</b> chưa có bài viết mới nào kể từ lần quét trước.",
                    parse_mode=ParseMode.HTML
                )
            await dstheodoi_command(update, context)


# ================= PERIODIC BACKGROUND SCANNER (EVERY 1 MINUTE) =================
async def scan_monitored_feeds(context: ContextTypes.DEFAULT_TYPE):
    """
    Scheduled job running every 60 seconds.
    Iterates through all active monitors, parses RSS feeds, and automatically downloads & sends new posts.
    """
    try:
        active_monitors = db.get_active_monitors()
        if not active_monitors:
            return

        for mon in active_monitors:
            try:
                await check_single_monitor(context.application, mon)
            except Exception as e_mon:
                logger.error(f"Error checking monitor #{mon.get('id')}: {e_mon}")
    except Exception as e:
        logger.error(f"Error in scan_monitored_feeds scheduled job: {e}")


async def check_single_monitor(application, mon: Dict[str, Any]) -> int:
    """
    Checks a single monitor feed, downloads new videos, and sends them to the subscribed user.
    Returns the number of new entries sent.
    """
    mon_id = mon["id"]
    rss_url = mon["rss_url"]
    chat_id = mon["chat_id"]
    user_id = mon["user_id"]
    page_name = mon.get("page_name") or "Facebook Fanpage"

    feed_title, entries = await asyncio.to_thread(fetch_feed, rss_url)
    if not entries:
        return 0

    # Reverse entries to process from oldest to newest
    entries_to_process = list(reversed(entries))
    sent_count = 0

    for ent in entries_to_process:
        ent_id = ent["id"]
        if db.is_entry_sent(mon_id, ent_id):
            continue

        # Found a NEW entry!
        title = ent["title"] or "Bài viết mới từ Fanpage"
        video_url = ent["video_url"]
        published = ent["published"] or "Vừa xong"
        is_video_flag = ent["is_video"]

        logger.info(f"[Monitor #{mon_id}] Detected NEW post: {title[:40]} ({video_url})")

        # Mark as sent immediately to avoid duplicates in case of slow downloads
        db.record_sent_entry(
            monitor_id=mon_id,
            entry_id=ent_id,
            entry_url=video_url,
            entry_title=title,
            media_type="video" if is_video_flag else "post"
        )
        db.update_monitor_check(
            monitor_id=mon_id,
            last_entry_id=ent_id,
            last_entry_title=title,
            last_entry_time=published,
            increment_sent=True
        )

        # Attempt video download & delivery
        sent_success = False
        try:
            # Send notification typing / action
            try:
                await application.bot.send_chat_action(chat_id=chat_id, action=ChatAction.UPLOAD_VIDEO)
            except Exception:
                pass

            # Call our high-speed video download queue
            dl_res = await download_queue.execute_download(video_url, "facebook", user_id)

            caption = (
                f"🔔 <b>VIDEO MỚI TỪ FANPAGE!</b>\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"📌 Trang: <b>{escape_html(page_name)}</b>\n"
                f"🎬 <b>{escape_html(title[:80])}</b>\n"
                f"⏰ Đăng lúc: <b>{published}</b>\n"
                f"🔗 Link gốc: <a href='{escape_html(video_url)}'>Xem trên Facebook</a>\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"⚡ <i>Tự động tải & gửi bởi @{application.bot.username or 'Bot'}</i>"
            )

            if dl_res.get("success"):
                file_path = dl_res.get("file_path")
                direct_url = dl_res.get("direct_url")
                fallback_url = dl_res.get("fallback_direct_url")
                file_size = dl_res.get("file_size", 0)
                duration = dl_res.get("duration")

                # Strategy 1: Instant direct CDN URL
                candidate_urls = [u for u in [direct_url, fallback_url] if u]
                for c_url in candidate_urls:
                    try:
                        await application.bot.send_video(
                            chat_id=chat_id,
                            video=c_url,
                            caption=caption,
                            parse_mode=ParseMode.HTML,
                            supports_streaming=True,
                            duration=duration if duration else None,
                            read_timeout=60,
                            write_timeout=60
                        )
                        sent_success = True
                        break
                    except Exception as e_cdn:
                        logger.info(f"Monitor direct CDN send rejected ({e_cdn}), falling back to file...")

                # Strategy 2: Local upload
                if not sent_success and file_path and Path(file_path).exists():
                    p_file = Path(file_path)
                    if p_file.stat().st_size <= MAX_FILE_SIZE:
                        try:
                            with open(file_path, "rb") as vf:
                                await application.bot.send_video(
                                    chat_id=chat_id,
                                    video=vf,
                                    caption=caption,
                                    parse_mode=ParseMode.HTML,
                                    supports_streaming=True,
                                    duration=duration if duration else None,
                                    read_timeout=300,
                                    write_timeout=300
                                )
                            sent_success = True
                        except Exception as e_up:
                            logger.warning(f"PTB send_video failed ({e_up}), using requests fallback...")
                            res_req = await asyncio.to_thread(
                                send_video_via_requests,
                                chat_id,
                                file_path,
                                caption,
                                duration
                            )
                            if res_req:
                                sent_success = True

                # Clean temp directory
                if dl_res.get("download_dir"):
                    shutil.rmtree(dl_res["download_dir"], ignore_errors=True)

        except Exception as e_dl:
            logger.warning(f"Error auto-downloading video for {video_url}: {e_dl}")

        # If video download was not possible (e.g. photo post, text status, or restricted video), send alert message!
        if not sent_success:
            post_alert = (
                f"🔔 <b>BÀI ĐĂNG MỚI TỪ FANPAGE!</b>\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"📌 Trang: <b>{escape_html(page_name)}</b>\n"
                f"📝 <b>{escape_html(title[:120])}</b>\n"
                f"⏰ Đăng lúc: <b>{published}</b>\n"
                f"🔗 Link bài viết: <a href='{escape_html(video_url)}'>Xem trên Facebook</a>\n"
                f"━━━━━━━━━━━━━━━━━━━━\n"
                f"💡 <i>Bài viết dạng hình ảnh hoặc văn bản cập nhật từ Fanpage.</i>"
            )
            buttons = [
                [InlineKeyboardButton("🌐 Mở Bài Viết Trên Facebook", url=video_url)]
            ]
            try:
                await application.bot.send_message(
                    chat_id=chat_id,
                    text=post_alert,
                    parse_mode=ParseMode.HTML,
                    reply_markup=InlineKeyboardMarkup(buttons),
                    disable_web_page_preview=False
                )
            except Exception as e_msg:
                logger.error(f"Error sending monitor post alert: {e_msg}")

        sent_count += 1
        # Sleep briefly between posts to avoid Telegram rate limits
        await asyncio.sleep(2)

    return sent_count
