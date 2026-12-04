"""
TikTok Stalker & Video Analysis Tool
Provides /t <username> for profile analytics and /tiktok <url> for video/photo inspection and interactive downloads.
"""

import re
import time
import shutil
import logging
from pathlib import Path
from datetime import datetime, timezone, timedelta
from typing import Optional, Dict, Any, List

import requests
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto
from telegram.constants import ParseMode, ChatAction
from telegram.ext import ContextTypes

from config import DOWNLOAD_DIR, MAX_FILE_SIZE
from database import db
from utils import escape_html, format_bytes, send_video_via_requests, send_audio_via_requests
from handlers.admin_handlers import is_admin

logger = logging.getLogger("TikTokTool")

VN_TZ = timezone(timedelta(hours=7))

# In-memory LRU-like cache for parsed video data to serve callback downloads instantly
TIKTOK_VIDEO_CACHE: Dict[str, Dict[str, Any]] = {}

COUNTRY_NAMES = {
    "VN": "Việt Nam", "US": "Hoa Kỳ", "TH": "Thái Lan", "JP": "Nhật Bản",
    "KR": "Hàn Quốc", "CN": "Trung Quốc", "ID": "Indonesia", "PH": "Philippines",
    "MY": "Malaysia", "SG": "Singapore", "GB": "Vương quốc Anh", "DE": "Đức",
    "FR": "Pháp", "RU": "Nga", "IN": "Ấn Độ", "BR": "Brazil", "CA": "Canada",
    "AU": "Úc", "TW": "Đài Loan", "HK": "Hồng Kông", "LA": "Lào", "KH": "Campuchia"
}


# ================= FORMATTING HELPERS =================
def format_number(val: Any) -> str:
    """Formats numbers with comma separators, e.g. 1,234,567"""
    if val is None or val == "":
        return "0"
    try:
        n = int(val)
        return f"{n:,}".replace(",", ".")
    except Exception:
        return str(val)


def country_flag(code: str) -> str:
    """Converts 2-letter country code into flag emoji"""
    if not code or len(code) != 2:
        return ""
    code = code.upper()
    try:
        return "".join(chr(ord(c) + 127397) for c in code)
    except Exception:
        return ""


def format_country(code: Any) -> str:
    if not code or code == "None":
        return "Không có thông tin"
    c = str(code).strip().toUpperCase() if hasattr(str(code), "toUpperCase") else str(code).strip().upper()
    name = COUNTRY_NAMES.get(c, c)
    flag = country_flag(c)
    return f"{name} {flag}".strip()


def format_date_vn(val: Any, created_time_fallback: str = "") -> str:
    """Parses timestamps or 'HH:MM:SS || DD/MM/YYYY' into Vietnamese date format"""
    if not val or val == "None":
        return created_time_fallback or "Không có thông tin"
    s = str(val).strip()
    if s in ("08:00:00 || 01/01/1970", "07:00:00 || 01/01/1970"):
        return "Chưa từng"
    m = re.match(r"^(\d{2}:\d{2}:\d{2})\s*\|\|\s*(\d{2})\/(\d{2})\/(\d{4})$", s)
    if m:
        time_part, day, month, year = m.groups()
        return f"{time_part} ngày {int(day):02d}/{int(month):02d}/{year}"
    try:
        ts = float(val)
        dt = datetime.fromtimestamp(ts, tz=VN_TZ)
        return dt.strftime("%H:%M:%S ngày %d/%m/%Y")
    except Exception:
        return s


def format_duration_vn(seconds: Any) -> str:
    try:
        sec = int(seconds)
        if sec <= 0:
            return "Không có thông tin"
        m = sec // 60
        s = sec % 60
        if m > 0:
            return f"{m} phút {s} giây"
        return f"{s} giây"
    except Exception:
        return "Không có thông tin"


# ================= API CLIENTS =================
def fetch_tiktok_profile(identifier: str) -> Optional[Dict[str, Any]]:
    """
    Fetches detailed TikTok profile from tuantuprov API.
    Input can be a username, @username, or profile URL.
    """
    cleaned = identifier.strip()
    # If URL, extract username
    url_match = re.search(r"@([a-zA-Z0-9_.-]+)", cleaned)
    if url_match:
        cleaned = url_match.group(1)
    else:
        cleaned = cleaned.lstrip("@").split("?")[0].rstrip("/")

    api_url = f"https://tuantuprov.eu.org/api/other/tiktok_api.php?input={requests.utils.quote(cleaned)}"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    }
    try:
        resp = requests.get(api_url, headers=headers, timeout=15)
        if resp.status_code != 200:
            return None
        data = resp.json()
        if not data.get("success") or not data.get("data"):
            return None
        user_info = data["data"].get("userInfo")
        if not user_info or not user_info.get("user"):
            return None
        return {
            "user": user_info["user"],
            "stats": user_info.get("statsV2") or {}
        }
    except Exception as e:
        logger.error(f"Error fetching TikTok profile for {identifier}: {e}")
        return None


def fetch_tiktok_video(url: str) -> Optional[Dict[str, Any]]:
    """
    Fetches TikTok video metadata, statistics, and direct media URLs from TikWM API.
    """
    api_url = "https://www.tikwm.com/api/"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "application/json"
    }
    try:
        resp = requests.post(api_url, data={"url": url.strip(), "hd": "1"}, headers=headers, timeout=15)
        if resp.status_code != 200:
            return None
        payload = resp.json()
        if payload.get("code") != 0 or not payload.get("data"):
            return None
        return payload["data"]
    except Exception as e:
        logger.error(f"Error fetching TikTok video for {url}: {e}")
        return None


# ================= COMMAND: /t <ID KÊNH> =================
async def tiktok_profile_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Handles /t <username> to stalk and analyze TikTok channels.
    """
    if not update.message:
        return

    user = update.effective_user
    if user and db.is_user_banned(user.id):
        await update.message.reply_text("🚫 <b>Tài khoản của bạn đã bị chặn.</b>", parse_mode=ParseMode.HTML)
        return

    # Check maintenance mode
    if user and not db.is_bot_active() and not is_admin(user.id):
        await update.message.reply_text("🔧 <b>Hệ thống đang tạm bảo trì. Vui lòng quay lại sau!</b>", parse_mode=ParseMode.HTML)
        return

    if user:
        can_tt, tt_access_msg = db.check_feature_access("tiktok_tool", user.id)
        if not can_tt:
            await update.message.reply_text(tt_access_msg, parse_mode=ParseMode.HTML)
            return

    if user:
        can_tt, tt_access_msg = db.check_feature_access("tiktok_tool", user.id)
        if not can_tt:
            await update.message.reply_text(tt_access_msg, parse_mode=ParseMode.HTML)
            return

    args = context.args
    if not args:
        await update.message.reply_text(
            "👤 <b>TRA CỨU THÔNG TIN KÊNH TIKTOK</b>\n\n"
            "📖 <b>Cách dùng:</b>\n"
            "<code>/t &lt;ID kênh hoặc link profile&gt;</code>\n\n"
            "💡 <b>Ví dụ:</b>\n"
            "• <code>/t hoaa.hanassii</code>\n"
            "• <code>/t @tiktok</code>\n"
            "• <code>/t https://www.tiktok.com/@tiktok</code>\n\n"
            "⚡ <i>Bot sẽ quét toàn bộ dữ liệu thống kê, ngày tạo acc, lịch sử đổi tên và quyền riêng tư của tài khoản!</i>",
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True
        )
        return

    target = " ".join(args).strip()
    status_msg = await update.message.reply_text(
        f"🔍 <b>Đang tra cứu dữ liệu kênh:</b> <code>{escape_html(target)}</code>...\n"
        "⚡ <i>Vui lòng đợi giây lát...</i>",
        parse_mode=ParseMode.HTML
    )

    data = fetch_tiktok_profile(target)
    if not data:
        await status_msg.edit_text(
            f"❌ <b>Không tìm thấy thông tin tài khoản TikTok!</b>\n\n"
            f"ID/Link tìm kiếm: <code>{escape_html(target)}</code>\n\n"
            "💡 <b>Gợi ý:</b>\n"
            "• Kiểm tra lại chính xác username TikTok (không dấu, đúng ký tự)\n"
            "• Tài khoản có thể đã bị cấm, xóa hoặc đang bị khóa.",
            parse_mode=ParseMode.HTML
        )
        return

    u = data["user"]
    s = data["stats"]
    tabs = u.get("profileTab") or {}

    username = u.get("uniqueId") or u.get("id") or "unknown"
    nickname = u.get("nickname") or username
    user_id = u.get("id") or "Không rõ"
    signature = u.get("signature") or "Tài khoản chưa có tiểu sử."
    avatar = u.get("avatarLarger") or u.get("avatarMedium") or u.get("avatarThumb") or ""

    is_verified = u.get("verified", False)
    is_live = bool(u.get("roomId"))
    is_private = u.get("privateAccount", False)
    is_seller = u.get("ttSeller", False)
    is_ad_virtual = u.get("isADVirtual", False)

    verified_badge = " ☑️ (Tick Xanh)" if is_verified else ""
    live_badge = " 🔴 [ĐANG LIVE]" if is_live else ""

    created_time = format_date_vn(u.get("createTime"))
    nick_modify = format_date_vn(u.get("nickNameModifyTime"), created_time)
    unique_modify = format_date_vn(u.get("uniqueIdModifyTime"), created_time)

    # Privacy maps
    comment_map = {0: "Mọi người", 1: "Bạn bè", 2: "Không ai cả"}
    duet_map = {0: "Mọi người", 1: "Bạn bè", 2: "Không cho phép"}
    stitch_map = {0: "Mọi người", 1: "Bạn bè", 2: "Không cho phép"}
    download_map = {0: "Không cho phép", 1: "Cho phép"}
    following_map = {1: "Có thể xem", 2: "Đã bị ẩn"}

    comment_st = comment_map.get(u.get("commentSetting"), "Mặc định")
    duet_st = duet_map.get(u.get("duetSetting"), "Mặc định")
    stitch_st = stitch_map.get(u.get("stitchSetting"), "Mặc định")
    dl_st = download_map.get(u.get("downloadSetting"), "Mặc định")
    following_st = following_map.get(u.get("followingVisibility"), "Có thể xem")
    liked_st = "Hiện" if u.get("openFavorite") else "Ẩn"

    account_type = "Tài khoản Nghệ Sĩ" if tabs.get("showMusicTab") else ("Tài khoản Seller / Shop" if is_seller else "Người dùng Cá Nhân")
    privacy_status = "🔒 Tài khoản Riêng Tư" if is_private else "🌐 Tài khoản Công Khai"

    # Stats
    followers = format_number(s.get("followerCount", 0))
    following = format_number(s.get("followingCount", 0))
    hearts = format_number(s.get("heartCount") or s.get("heart") or 0)
    videos = format_number(s.get("videoCount", 0))
    friends = format_number(s.get("friendCount", 0))

    caption = (
        f"👤 <b>HỒ SƠ KÊNH TIKTOK</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"📛 <b>{escape_html(nickname)}</b>{verified_badge}{live_badge}\n"
        f"🆔 Username: <b>@{escape_html(username)}</b> (ID: <code>{user_id}</code>)\n"
        f"📝 <i>{escape_html(signature[:200])}</i>\n\n"
        f"📊 <b>Chỉ số tương tác:</b>\n"
        f"• 👥 Follower: <b>{followers}</b>\n"
        f"• ➕ Đang follow: <b>{following}</b>\n"
        f"• ❤️ Lượt thích: <b>{hearts}</b>\n"
        f"• 🎬 Số video: <b>{videos}</b>\n"
        f"• 🤝 Bạn bè: <b>{friends}</b>\n\n"
        f"ℹ️ <b>Thông tin tài khoản:</b>\n"
        f"• 📅 Ngày tạo Acc: <b>{created_time}</b>\n"
        f"• 🌍 Khu vực: <b>{format_country(u.get('region'))}</b> | Ngôn ngữ: <b>{u.get('language', 'vi')}</b>\n"
        f"• 🏷 Loại tài khoản: <b>{account_type}</b>\n"
        f"• 🛡 Trạng thái: <b>{privacy_status}</b>\n"
        f"• ✏️ Lần cuối đổi tên: <b>{nick_modify}</b>\n"
        f"• ✏️ Lần cuối đổi ID: <b>{unique_modify}</b>\n\n"
        f"🔒 <b>Quyền riêng tư:</b>\n"
        f"• 💬 Bình luận: <b>{comment_st}</b>\n"
        f"• 👥 Duet: <b>{duet_st}</b> | ✂️ Stitch: <b>{stitch_st}</b>\n"
        f"• 📥 Cho phép tải: <b>{dl_st}</b>\n"
        f"• 👁 Danh sách following: <b>{following_st}</b>\n"
        f"• ❤️ Video đã thích: <b>{liked_st}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━"
    )

    markup = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🌐 Mở Kênh TikTok", url=f"https://www.tiktok.com/@{username}"),
            InlineKeyboardButton("🔄 Làm Mới", callback_data=f"tt_profile:{username}")
        ]
    ])

    try:
        await status_msg.delete()
    except Exception:
        pass

    if avatar:
        try:
            await update.message.reply_photo(
                photo=avatar,
                caption=caption,
                parse_mode=ParseMode.HTML,
                reply_markup=markup
            )
            return
        except Exception as e_photo:
            logger.info(f"Send photo failed, falling back to text: {e_photo}")

    await update.message.reply_text(
        caption,
        parse_mode=ParseMode.HTML,
        reply_markup=markup,
        disable_web_page_preview=True
    )


# ================= COMMAND: /tiktok <LINK VIDEO> =================
async def tiktok_video_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Handles /tiktok <video link> to analyze video details and offer interactive download buttons.
    """
    if not update.message:
        return

    user = update.effective_user
    if user and db.is_user_banned(user.id):
        await update.message.reply_text("🚫 <b>Tài khoản của bạn đã bị chặn.</b>", parse_mode=ParseMode.HTML)
        return

    if user and not db.is_bot_active() and not is_admin(user.id):
        await update.message.reply_text("🔧 <b>Hệ thống đang tạm bảo trì. Vui lòng quay lại sau!</b>", parse_mode=ParseMode.HTML)
        return

    if user:
        can_tt, tt_access_msg = db.check_feature_access("tiktok_tool", user.id)
        if not can_tt:
            await update.message.reply_text(tt_access_msg, parse_mode=ParseMode.HTML)
            return

    args = context.args
    if not args:
        await update.message.reply_text(
            "🎬 <b>PHÂN TÍCH & TẢI VIDEO TIKTOK</b>\n\n"
            "📖 <b>Cách dùng:</b>\n"
            "<code>/tiktok &lt;đường link video TikTok&gt;</code>\n\n"
            "💡 <b>Ví dụ:</b>\n"
            "• <code>/tiktok https://vt.tiktok.com/ZSjXvQ5rB/</code>\n"
            "• <code>/tiktok https://www.tiktok.com/@tiktok/video/7106594312292453678</code>\n\n"
            "⚡ <i>Bot sẽ quét thông số tương tác (views, likes, shares, downloads), ngày đăng, nhạc nền và cung cấp các nút tải video không logo, video HD, tải nhạc MP3 hoặc trọn bộ ảnh slide!</i>",
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True
        )
        return

    target_url = args[0].strip()
    status_msg = await update.message.reply_text(
        f"🔍 <b>Đang phân tích liên kết TikTok:</b> <code>{escape_html(target_url[:50])}</code>...\n"
        "⚡ <i>Vui lòng đợi giây lát...</i>",
        parse_mode=ParseMode.HTML
    )

    data = fetch_tiktok_video(target_url)
    if not data:
        await status_msg.edit_text(
            "❌ <b>Không thể phân tích video TikTok này!</b>\n\n"
            "📝 <b>Nguyên nhân có thể:</b>\n"
            "• Đường link không hợp lệ hoặc video đã bị tác giả xóa\n"
            "• Video ở chế độ riêng tư hoặc bị giới hạn độ tuổi / vị trí địa lý\n"
            "• Máy chủ TikWM tạm thời bận, vui lòng thử lại sau vài giây.",
            parse_mode=ParseMode.HTML
        )
        return

    # Cache video data by ID
    video_id = str(data.get("id") or int(time.time()))
    TIKTOK_VIDEO_CACHE[video_id] = data

    author = data.get("author") or {}
    author_name = author.get("nickname") or "Không xác định"
    author_user = author.get("unique_id") or ""
    title = data.get("title") or "Video TikTok"

    music = data.get("music_info") or {}
    music_title = music.get("title") or "Âm thanh gốc"
    music_author = music.get("author") or author_name

    images = data.get("images") or []
    is_slide = len(images) > 0

    views = format_number(data.get("play_count", 0))
    likes = format_number(data.get("digg_count", 0))
    comments = format_number(data.get("comment_count", 0))
    shares = format_number(data.get("share_count", 0))
    downloads = format_number(data.get("download_count", 0))
    favorites = format_number(data.get("collect_count", 0))

    duration = format_duration_vn(data.get("duration", 0))
    size_str = format_bytes(data.get("size", 0))
    created_time = format_date_vn(data.get("create_time"))
    region_str = format_country(data.get("region"))

    preview_img = images[0] if is_slide else (data.get("cover") or data.get("origin_cover"))

    caption = (
        f"🎬 <b>PHÂN TÍCH VIDEO TIKTOK</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"📌 <b>{escape_html(title[:120])}</b>\n\n"
        f"👤 Tác giả: <b>{escape_html(author_name)}</b> (@{escape_html(author_user)})\n"
        f"🌍 Khu vực: <b>{region_str}</b> | 📅 Đăng: <b>{created_time}</b>\n\n"
        f"📊 <b>Chỉ số tương tác:</b>\n"
        f"• 👁 Lượt xem: <b>{views}</b>\n"
        f"• ❤️ Lượt tim: <b>{likes}</b>\n"
        f"• 💬 Bình luận: <b>{comments}</b>\n"
        f"• 🔁 Lượt chia sẻ: <b>{shares}</b>\n"
        f"• 📥 Lượt tải về: <b>{downloads}</b>\n"
        f"• ⭐ Lượt yêu thích: <b>{favorites}</b>\n\n"
        f"⏱ Thời lượng: <b>{duration}</b> | 💾 Dung lượng: <b>{size_str}</b>\n"
        f"🎵 Nhạc nền: <b>{escape_html(music_title[:50])}</b> ({escape_html(music_author[:30])})\n"
    )

    if is_slide:
        caption += f"🖼 <b>Bài đăng Slide Ảnh:</b> <code>{len(images)} ảnh HD</code>\n"

    caption += (
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"👇 <b>Chọn thao tác bạn muốn tải bên dưới:</b>"
    )

    # Build interactive buttons
    keyboard = []

    if is_slide:
        keyboard.append([
            InlineKeyboardButton(f"🖼 Tải Trọn Bộ ({len(images)} Ảnh)", callback_data=f"tt_dl:images:{video_id}")
        ])
    else:
        dl_row = [
            InlineKeyboardButton("📥 Tải Video (Gốc)", callback_data=f"tt_dl:play:{video_id}")
        ]
        if data.get("hdplay"):
            dl_row.append(InlineKeyboardButton("🚀 Tải Video HD", callback_data=f"tt_dl:hd:{video_id}"))
        keyboard.append(dl_row)

    row2 = []
    if data.get("music") or music.get("play_url"):
        row2.append(InlineKeyboardButton("🎵 Tải Nhạc MP3", callback_data=f"tt_dl:music:{video_id}"))
    if author_user:
        row2.append(InlineKeyboardButton(f"👤 Xem Kênh @{author_user[:12]}", callback_data=f"tt_profile:{author_user}"))
    if row2:
        keyboard.append(row2)

    # TikTok URL button
    orig_url = f"https://www.tiktok.com/@{author_user}/video/{video_id}" if author_user else target_url
    keyboard.append([
        InlineKeyboardButton("🌐 Mở Trên TikTok", url=orig_url)
    ])

    markup = InlineKeyboardMarkup(keyboard)

    try:
        await status_msg.delete()
    except Exception:
        pass

    if preview_img:
        try:
            await update.message.reply_photo(
                photo=preview_img,
                caption=caption,
                parse_mode=ParseMode.HTML,
                reply_markup=markup
            )
            return
        except Exception as ep:
            logger.info(f"Send preview photo failed: {ep}")

    await update.message.reply_text(
        caption,
        parse_mode=ParseMode.HTML,
        reply_markup=markup,
        disable_web_page_preview=True
    )


# ================= CALLBACK QUERY ROUTER =================
async def tiktok_callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Handles inline button clicks for TikTok video/audio/images downloads and profile navigation.
    """
    query = update.callback_query
    if not query or not query.data:
        return

    data = query.data

    # Callback: View profile
    if data.startswith("tt_profile:"):
        await query.answer("🔍 Đang tải thông tin kênh...")
        username = data.split(":", 1)[1]
        context.args = [username]
        await tiktok_profile_command(update, context)
        return

    # Callback: Download actions
    if data.startswith("tt_dl:"):
        parts = data.split(":")
        if len(parts) < 3:
            await query.answer("❌ Lỗi dữ liệu yêu cầu.")
            return

        action_type = parts[1]
        video_id = parts[2]
        video_info = TIKTOK_VIDEO_CACHE.get(video_id)

        if not video_info:
            await query.answer("⚠️ Dữ liệu phiên tải đã hết hạn! Vui lòng gửi lại link video bằng /tiktok", show_alert=True)
            return

        await query.answer("⏳ Đang xử lý tải xuống...")

        title = video_info.get("title") or "TikTok Video"
        author = (video_info.get("author") or {}).get("nickname") or ""
        duration = video_info.get("duration", 0)

        # 1. Download Video (play or hd)
        if action_type in ("play", "hd"):
            target_url = video_info.get("hdplay") if action_type == "hd" and video_info.get("hdplay") else (video_info.get("play") or video_info.get("wmplay"))
            if not target_url:
                await query.message.reply_text("❌ Không tìm thấy đường link video tải về.")
                return

            await query.message.reply_chat_action(ChatAction.UPLOAD_VIDEO)
            caption = (
                f"🎬 <b>{escape_html(title[:80])}</b>\n"
                f"👤 Tác giả: <b>{escape_html(author)}</b>\n"
                f"⚡ Chất lượng: <b>{'HD Siêu Nét' if action_type == 'hd' else 'Gốc (Không Watermark)'}</b>"
            )

            # Try direct CDN URL send first (instant 2-3s!)
            sent = False
            try:
                await query.message.reply_video(
                    video=target_url,
                    caption=caption,
                    parse_mode=ParseMode.HTML,
                    supports_streaming=True,
                    duration=duration if duration else None,
                    read_timeout=60,
                    write_timeout=60
                )
                sent = True
            except Exception as e_url:
                logger.info(f"Direct CDN send failed for TikTok button ({e_url}), streaming file locally...")

            if not sent:
                # Download to temp file and upload
                temp_dir = DOWNLOAD_DIR / f"btn_{video_id}_{int(time.time())}"
                temp_dir.mkdir(parents=True, exist_ok=True)
                temp_file = temp_dir / "tiktok_btn.mp4"
                try:
                    r = requests.get(target_url, stream=True, timeout=120)
                    if r.status_code == 200:
                        with open(temp_file, "wb") as f:
                            for chunk in r.iter_content(chunk_size=1024 * 512):
                                f.write(chunk)
                        if temp_file.exists() and temp_file.stat().st_size > 0:
                            with open(temp_file, "rb") as vf:
                                await query.message.reply_video(
                                    video=vf,
                                    caption=caption,
                                    parse_mode=ParseMode.HTML,
                                    supports_streaming=True,
                                    duration=duration if duration else None,
                                    read_timeout=300,
                                    write_timeout=300
                                )
                except Exception as e_dl:
                    logger.error(f"Fallback local upload failed: {e_dl}")
                    await query.message.reply_text(f"❌ Tải video thất bại: {escape_html(str(e_dl)[:100])}")
                finally:
                    shutil.rmtree(temp_dir, ignore_errors=True)
            return

        # 2. Download Music (MP3)
        if action_type == "music":
            music_info = video_info.get("music_info") or {}
            music_url = video_info.get("music") or music_info.get("play_url")
            m_title = music_info.get("title") or "TikTok Sound"
            m_author = music_info.get("author") or author

            if not music_url:
                await query.message.reply_text("❌ Không tìm thấy âm thanh của video này.")
                return

            await query.message.reply_chat_action(ChatAction.UPLOAD_DOCUMENT)
            caption = f"🎵 <b>{escape_html(m_title)}</b>\n👤 Nghệ sĩ: <b>{escape_html(m_author)}</b>"

            temp_dir = DOWNLOAD_DIR / f"btn_music_{video_id}_{int(time.time())}"
            temp_dir.mkdir(parents=True, exist_ok=True)
            temp_file = temp_dir / "music.mp3"
            try:
                r = requests.get(music_url, stream=True, timeout=60)
                if r.status_code == 200:
                    with open(temp_file, "wb") as f:
                        for chunk in r.iter_content(chunk_size=1024 * 256):
                            f.write(chunk)
                    if temp_file.exists() and temp_file.stat().st_size > 0:
                        with open(temp_file, "rb") as af:
                            await query.message.reply_audio(
                                audio=af,
                                caption=caption,
                                parse_mode=ParseMode.HTML,
                                title=m_title[:60],
                                performer=m_author[:60],
                                read_timeout=120,
                                write_timeout=120
                            )
            except Exception as e_m:
                logger.error(f"Music download error: {e_m}")
                await query.message.reply_text(f"❌ Tải âm thanh thất bại: {escape_html(str(e_m)[:100])}")
            finally:
                shutil.rmtree(temp_dir, ignore_errors=True)
            return

        # 3. Download All Images (Slide)
        if action_type == "images":
            images = video_info.get("images") or []
            if not images:
                await query.message.reply_text("❌ Bài đăng này không chứa ảnh slide.")
                return

            await query.message.reply_chat_action(ChatAction.UPLOAD_PHOTO)
            temp_dir = DOWNLOAD_DIR / f"btn_imgs_{video_id}_{int(time.time())}"
            temp_dir.mkdir(parents=True, exist_ok=True)

            try:
                media_group = []
                for idx, img_url in enumerate(images[:10]):  # Telegram allows max 10 photos in media group
                    cap = f"🖼 Ảnh {idx + 1}/{len(images)} - {escape_html(title[:50])}" if idx == 0 else ""
                    media_group.append(InputMediaPhoto(media=img_url, caption=cap, parse_mode=ParseMode.HTML))

                if media_group:
                    await query.message.reply_media_group(media=media_group)
            except Exception as e_imgs:
                logger.error(f"Images slide error: {e_imgs}")
                await query.message.reply_text(f"❌ Tải ảnh slide thất bại: {escape_html(str(e_imgs)[:100])}")
            finally:
                shutil.rmtree(temp_dir, ignore_errors=True)
            return
