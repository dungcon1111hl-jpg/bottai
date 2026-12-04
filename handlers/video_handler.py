"""
Main Video Processing Pipeline
Handles URL detection, platform routing, download execution, FFmpeg merging,
Telegram Bot API video upload, caching, and cleanup.
"""

import time
import shutil
import logging
from pathlib import Path
from telegram import Update, InputMediaPhoto
from telegram.constants import ParseMode, ChatAction
from telegram.ext import ContextTypes

from database import db
from downloader import download_queue, extract_url, detect_platform, clean_ansi
from config import PLATFORM_EMOJIS, PLATFORM_NAMES, MAX_FILE_SIZE
from utils import escape_html, format_bytes, format_duration, get_url_hash
from handlers.admin_handlers import is_admin

logger = logging.getLogger(__name__)


async def handle_video_request(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Main handler for incoming user messages with URLs.
    Implements 9-step pipeline as requested.
    """
    if not update.message or not update.message.text:
        return

    text = update.message.text.strip()
    user = update.effective_user
    if not user:
        return

    # Bước 1: Bot nhận diện URL
    url = extract_url(text)
    if not url:
        # Ignore slash commands handled by CommandHandler
        if text.startswith("/"):
            return
        await update.message.reply_text(
            "🔗 <b>Vui lòng gửi cho tôi một đường link video!</b>\n\n"
            "Ví dụ:\n"
            "• TikTok: <code>https://www.tiktok.com/@user/video/123456</code>\n"
            "• YouTube: <code>https://youtu.be/jNQXAC9IVRw</code>\n"
            "• Facebook: <code>https://www.facebook.com/reel/123456</code>\n"
            "• Instagram: <code>https://www.instagram.com/reel/123456</code>\n"
            "• Threads: <code>https://www.threads.net/@user/post/123456</code>\n\n"
            "<i>Chỉ cần dán link vào đây, bot sẽ tự động tải cho bạn!</i>",
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True
        )
        return

    # Check ban status
    if db.is_user_banned(user.id):
        await update.message.reply_text(
            "🚫 <b>Tài khoản của bạn đã bị quản trị viên chặn sử dụng bot.</b>",
            parse_mode=ParseMode.HTML
        )
        return

    # Update user in DB
    db.add_or_update_user(user.id, user.username or "", user.first_name or "")

    # Check maintenance mode (Bật/tắt bot)
    if not db.is_bot_active() and not is_admin(user.id):
        await update.message.reply_text(
            "🔧 <b>HỆ THỐNG ĐANG TẠM DỪNG BẢO TRÌ!</b>\n\n"
            "Bot hiện đang được bảo trì nâng cấp máy chủ để mang lại tốc độ tải tốt hơn.\n"
            "Vui lòng quay lại sau ít phút. Xin lỗi bạn vì sự bất tiện này!",
            parse_mode=ParseMode.HTML
        )
        return

    # Check feature access (Quản lý chức năng tải video)
    can_dl, dl_access_msg = db.check_feature_access("video_download", user.id)
    if not can_dl:
        await update.message.reply_text(dl_access_msg, parse_mode=ParseMode.HTML)
        return

    # Check daily limit (Giới hạn lượt tải theo người dùng)
    if not is_admin(user.id):
        can_download, current_today, daily_limit = db.check_user_limit(user.id)
        if not can_download:
            await update.message.reply_text(
                "⚠️ <b>BẠN ĐÃ ĐẠT GIỚI HẠN TẢI HÔM NAY!</b>\n\n"
                f"📊 Đã sử dụng: <b>{current_today}/{daily_limit} lượt</b> trong ngày.\n"
                "⏰ Giới hạn sẽ được làm mới vào <b>00:00</b> ngày mai.\n"
                "Cảm ơn bạn đã sử dụng dịch vụ!",
                parse_mode=ParseMode.HTML
            )
            return

    # Bước 2: Kiểm tra URL hợp lệ và xác định nền tảng
    platform = detect_platform(url)
    emoji = PLATFORM_EMOJIS.get(platform, "🔗")
    platform_name = PLATFORM_NAMES.get(platform, "Video")

    # Send initial status feedback
    status_msg = await update.message.reply_text(
        f"⏳ <b>Đang xử lý...</b>\n"
        f"{emoji} Nền tảng: <b>{platform_name}</b>\n"
        f"🔍 Đang phân tích đường link...",
        parse_mode=ParseMode.HTML
    )

    start_time = time.time()
    url_hash = get_url_hash(url)

    # Cache hit check (Siêu tốc độ 0.5s)
    cached = db.get_cached_file(url_hash)
    if cached and cached.get("file_id"):
        try:
            cached_type = cached.get("media_type", "video")
            cached_title = escape_html(cached.get("title", "File"))
            cached_size = format_bytes(cached.get("file_size_bytes", 0))

            if cached_type == "image":
                await update.message.reply_chat_action(ChatAction.UPLOAD_PHOTO)
                caption = (
                    f"{emoji} <b>{cached_title}</b>\n"
                    f"🌐 Nền tảng: <b>{platform_name}</b>\n"
                    f"💾 Dung lượng: <b>{cached_size}</b>\n"
                    f"⚡ <b>Tải tức thì từ Cache!</b>"
                )
                await update.message.reply_photo(
                    photo=cached["file_id"],
                    caption=caption,
                    parse_mode=ParseMode.HTML
                )
            elif cached_type == "audio":
                await update.message.reply_chat_action(ChatAction.UPLOAD_VOICE)
                cached_dur = format_duration(cached.get("duration_sec", 0))
                caption = (
                    f"{emoji} <b>{cached_title}</b>\n"
                    f"🌐 Nền tảng: <b>{platform_name}</b>\n"
                    f"⏱ Thời lượng: <b>{cached_dur}</b> | 💾 Dung lượng: <b>{cached_size}</b>\n"
                    f"⚡ <b>Tải tức thì từ Cache!</b>"
                )
                await update.message.reply_audio(
                    audio=cached["file_id"],
                    caption=caption,
                    parse_mode=ParseMode.HTML,
                    duration=cached.get("duration_sec") or None
                )
            else:
                await update.message.reply_chat_action(ChatAction.UPLOAD_VIDEO)
                cached_dur = format_duration(cached.get("duration_sec", 0))
                caption = (
                    f"{emoji} <b>{cached_title}</b>\n"
                    f"🌐 Nền tảng: <b>{platform_name}</b>\n"
                    f"⏱ Thời lượng: <b>{cached_dur}</b> | 💾 Dung lượng: <b>{cached_size}</b>\n"
                    f"⚡ <b>Tải tức thì từ Cache!</b>"
                )
                await update.message.reply_video(
                    video=cached["file_id"],
                    caption=caption,
                    parse_mode=ParseMode.HTML,
                    supports_streaming=True,
                    duration=cached.get("duration_sec") or None
                )

            # Record cached download in DB
            db.record_download(
                user_id=user.id,
                url=url,
                platform=platform,
                title=cached.get("title", "Cached File"),
                file_size_bytes=cached.get("file_size_bytes", 0),
                duration_sec=cached.get("duration_sec", 0),
                status="success",
                download_time_sec=round(time.time() - start_time, 2)
            )

            try:
                await status_msg.delete()
            except Exception:
                pass
            return
        except Exception as e:
            logger.info(f"Cached file_id invalid or expired, falling back to fresh download: {e}")

    # Bước 6: Tải video / hình ảnh
    try:
        await status_msg.edit_text(
            f"⬇️ <b>Đang tải dữ liệu chất lượng cao...</b>\n"
            f"{emoji} Nền tảng: <b>{platform_name}</b>\n"
            f"⚡ Đang xử lý nội dung...",
            parse_mode=ParseMode.HTML
        )
    except Exception:
        pass

    result = None
    try:
        await update.message.reply_chat_action(ChatAction.UPLOAD_VIDEO)
        result = await download_queue.execute_download(url, platform, user.id)

        # Xử lý các trường hợp lỗi
        if not result["success"]:
            err_code = result.get("error", "UNKNOWN_ERROR")
            err_msg = ""

            if err_code == "USER_CONCURRENT_LIMIT":
                err_msg = "⚠️ <b>Bạn đang có một video khác đang tải!</b>\nVui lòng đợi video trước hoàn tất rồi gửi link tiếp nhé."
            elif err_code == "TIMEOUT":
                err_msg = "⏱ <b>Quá thời gian tải (Timeout)!</b>\nVideo có thể quá dài hoặc máy chủ nguồn phản hồi chậm. Vui lòng thử lại sau."
            elif err_code == "NO_VIDEO_FOUND":
                err_msg = "❌ <b>Không tìm thấy video!</b>\nLiên kết này không chứa video có thể tải được, hoặc video đã bị gỡ."
            elif err_code == "INVALID_URL":
                err_msg = "❌ <b>Liên kết không hợp lệ!</b>\nVui lòng kiểm tra lại đường dẫn và đảm bảo đúng định dạng URL."
            elif err_code == "VIDEO_PRIVATE":
                err_msg = "🔒 <b>Video ở chế độ riêng tư!</b>\nVideo này thuộc tài khoản riêng tư hoặc nhóm kín, bot không có quyền truy cập."
            elif err_code == "LOGIN_REQUIRED":
                err_msg = "🔒 <b>Nền tảng yêu cầu đăng nhập!</b>\nVideo này bị giới hạn độ tuổi hoặc bắt buộc đăng nhập để xem."
            elif err_code == "VIDEO_UNAVAILABLE":
                err_msg = "❌ <b>Video không khả dụng!</b>\nVideo đã bị xóa bởi tác giả hoặc vi phạm tiêu chuẩn cộng đồng."
            elif err_code == "GEO_BLOCKED":
                err_msg = "🌍 <b>Video bị chặn khu vực!</b>\nVideo này không khả dụng tại vị trí địa lý của máy chủ."
            elif err_code.startswith("VIDEO_TOO_LONG:"):
                dur = int(err_code.split(":")[-1])
                err_msg = f"⚠️ <b>Video quá dài!</b>\nThời lượng video là <b>{format_duration(dur)}</b> (Giới hạn tối đa là 60 phút)."
            elif err_code.startswith("FILE_TOO_LARGE:"):
                f_size = int(err_code.split(":")[-1])
                err_msg = (
                    f"⚠️ <b>Video quá lớn so với giới hạn Telegram!</b>\n\n"
                    f"📦 Dung lượng: <b>{format_bytes(f_size)}</b>\n"
                    f"🚫 Giới hạn Telegram Bot API: <b>50 MB</b>\n\n"
                    f"💡 <i>Gợi ý: Bạn có thể xem trực tiếp video tại đường link gốc hoặc chọn phiên bản có độ dài ngắn hơn.</i>"
                )
            elif err_code.startswith("CANNOT_EXTRACT:"):
                detail = clean_ansi(err_code.split(":", 1)[1])
                err_msg = (
                    "❌ <b>Không thể trích xuất video từ liên kết này!</b>\n\n"
                    "📝 <i>Lý do: Liên kết có thể là bài viết chỉ chứa hình ảnh/chữ, video đã bị xóa, hoặc thuộc nhóm kín yêu cầu đăng nhập.</i>\n\n"
                    "💡 <b>Gợi ý khắc phục:</b>\n"
                    "• Đảm bảo bài viết ở chế độ công khai (Public) và có chứa video có thể phát được\n"
                    "• Thử lại sau vài giây nếu nền tảng phản hồi chậm"
                )
            else:
                err_detail = clean_ansi(err_code.replace("DOWNLOAD_FAILED:", "").replace("INTERNAL_ERROR:", ""))
                err_msg = (
                    f"❌ <b>Tải video thất bại!</b>\n\n"
                    f"📝 <i>Chi tiết lỗi: {escape_html(err_detail[:120])}</i>\n\n"
                    f"💡 <b>Gợi ý khắc phục:</b>\n"
                    "• Đảm bảo liên kết công khai và có thể mở được trong trình duyệt\n"
                    "• Thử lại sau vài giây nếu mạng bị nghẽn"
                )

            # Record failed download
            db.record_download(
                user_id=user.id,
                url=url,
                platform=platform,
                title="",
                file_size_bytes=0,
                duration_sec=0,
                status="failed",
                error_msg=err_code
            )

            await status_msg.edit_text(err_msg, parse_mode=ParseMode.HTML)
            return

        # Bước 7 & Bước 8: Gửi video/hình ảnh cho người dùng bằng Telegram Bot API
        media_type = result.get("media_type", "video")
        file_path = result["file_path"]
        file_size = result["file_size"]
        title = result.get("title") or (
            "Threads Photo" if platform == "threads" and media_type == "image"
            else ("Pinterest Photo" if media_type == "image" else "Video")
        )
        author = result.get("author") or ""
        duration = result.get("duration") or 0
        width = result.get("width") or 0
        height = result.get("height") or 0
        thumb_path = result.get("thumbnail_path")
        dl_time = result.get("download_time", 0.0)
        image_urls = result.get("image_urls") or []
        direct_url = result.get("direct_url")

        # =====================================================================
        # TRƯỜNG HỢP A: HÌNH ẢNH / ALBUM (Pinterest Image / Idea Pin)
        # =====================================================================
        if media_type == "image":
            try:
                await status_msg.edit_text(
                    f"📤 <b>Đang gửi hình ảnh...</b>\n"
                    f"{emoji} <b>{escape_html(title[:45])}</b>\n"
                    f"💾 {format_bytes(file_size)}",
                    parse_mode=ParseMode.HTML
                )
            except Exception:
                pass

            caption_lines = [f"{emoji} <b>{escape_html(title[:70])}</b>"]
            if author:
                caption_lines.append(f"👤 Tác giả: <b>{escape_html(author[:35])}</b>")
            caption_lines.append(f"🌐 Nền tảng: <b>{platform_name}</b>")
            if len(image_urls) > 1:
                caption_lines.append(f"🖼 Số lượng: <b>{len(image_urls)} ảnh (Album)</b>")
            caption_lines.append(f"💾 Dung lượng: <b>{format_bytes(file_size)}</b>")
            caption_lines.append(f"⚡ Tải hoàn tất trong <b>{dl_time}s</b>")
            caption = "\n".join(caption_lines)

            await update.message.reply_chat_action(ChatAction.UPLOAD_PHOTO)

            sent_msg = None

            # 1. Album nhiều ảnh (Carousel)
            if len(image_urls) > 1:
                try:
                    media_group = [
                        InputMediaPhoto(
                            media=img_u,
                            caption=caption if idx == 0 else "",
                            parse_mode=ParseMode.HTML if idx == 0 else None
                        )
                        for idx, img_u in enumerate(image_urls[:10])
                    ]
                    msgs = await update.message.reply_media_group(media=media_group)
                    if msgs:
                        sent_msg = msgs[0]
                except Exception as e_album:
                    logger.warning(f"Failed to send media group via URLs ({e_album}), falling back to single photo...")

            # 2. Gửi nhanh qua Direct CDN URL
            if not sent_msg and direct_url:
                try:
                    sent_msg = await update.message.reply_photo(
                        photo=direct_url,
                        caption=caption,
                        parse_mode=ParseMode.HTML
                    )
                except Exception as e_direct:
                    logger.info(f"Direct photo send failed ({e_direct}), uploading local file...")

            # 3. Fallback gửi file ảnh cục bộ
            if not sent_msg and file_path and Path(file_path).exists():
                with open(file_path, "rb") as pf:
                    sent_msg = await update.message.reply_photo(
                        photo=pf,
                        caption=caption,
                        parse_mode=ParseMode.HTML
                    )

            if not sent_msg:
                raise RuntimeError("Không thể gửi ảnh lên Telegram")

            # Cache file_id
            if hasattr(sent_msg, "photo") and sent_msg.photo:
                saved_file_id = sent_msg.photo[-1].file_id
                db.set_cached_file(
                    url_hash=url_hash,
                    file_id=saved_file_id,
                    media_type="image",
                    platform=platform,
                    title=title,
                    file_size_bytes=file_size,
                    duration_sec=0
                )

            # Record success in DB
            db.record_download(
                user_id=user.id,
                url=url,
                platform=platform,
                title=title,
                file_size_bytes=file_size,
                duration_sec=0,
                status="success",
                download_time_sec=dl_time
            )

            try:
                await status_msg.delete()
            except Exception:
                pass
            return

        # =====================================================================
        # TRƯỜNG HỢP B: VIDEO / AUDIO
        # =====================================================================
        # Update status
        try:
            await status_msg.edit_text(
                f"📤 <b>Đang gửi video...</b>\n"
                f"{emoji} <b>{escape_html(title[:45])}</b>\n"
                f"💾 {format_bytes(file_size)}",
                parse_mode=ParseMode.HTML
            )
        except Exception:
            pass

        # Build caption
        caption_lines = [f"{emoji} <b>{escape_html(title[:70])}</b>"]
        if author:
            caption_lines.append(f"👤 Tác giả: <b>{escape_html(author[:35])}</b>")
        caption_lines.append(f"🌐 Nền tảng: <b>{platform_name}</b>")
        if duration:
            caption_lines.append(f"⏱ Thời lượng: <b>{format_duration(duration)}</b>")
        caption_lines.append(f"💾 Dung lượng: <b>{format_bytes(file_size)}</b>")
        caption_lines.append(f"⚡ Tải hoàn tất trong <b>{dl_time}s</b>")
        caption = "\n".join(caption_lines)

        await update.message.reply_chat_action(ChatAction.UPLOAD_VIDEO)

        sent_msg = None
        is_audio = Path(file_path).suffix.lower() in (".mp3", ".m4a", ".wav", ".ogg", ".opus")
        direct_url = result.get("direct_url")

        # ⚡ CHIẾN LƯỢC 1: Siêu tốc qua Direct CDN URL (Facebook, TikTok...)
        # Telegram Datacenter tự kéo trực tiếp từ CDN với băng thông Gigabit (chỉ mất 2-4s!)
        # Bỏ qua hoàn toàn nút thắt băng thông upload chậm của máy chủ
        candidate_urls = []
        if result.get("direct_url"):
            candidate_urls.append(result["direct_url"])
        if result.get("fallback_direct_url") and result["fallback_direct_url"] not in candidate_urls:
            candidate_urls.append(result["fallback_direct_url"])

        if candidate_urls and not is_audio:
            for c_url in candidate_urls:
                try:
                    sent_msg = await update.message.reply_video(
                        video=c_url,
                        caption=caption,
                        parse_mode=ParseMode.HTML,
                        supports_streaming=True,
                        duration=duration if duration else None,
                        width=width if width else None,
                        height=height if height else None,
                        read_timeout=60,
                        write_timeout=60,
                        connect_timeout=20
                    )
                    if sent_msg:
                        logger.info(f"Sent video via ultra-fast direct CDN URL in {round(time.time() - start_time, 2)}s")
                        break
                except Exception as e_url:
                    logger.info(f"Direct CDN URL send rejected by Telegram ({e_url}), trying fallback...")
                    sent_msg = None

        # 📁 CHIẾN LƯỢC 2: Fallback gửi file cục bộ (cho YouTube đã ghép âm thanh hoặc khi Telegram từ chối URL)
        if not sent_msg:
            # Check local file size before upload
            p_file = Path(file_path)
            if not p_file.exists():
                raise FileNotFoundError(f"Video file not found: {file_path}")

            actual_size = p_file.stat().st_size
            if actual_size > MAX_FILE_SIZE:
                from downloader import VideoDownloader
                from config import COMPRESS_THRESHOLD
                if actual_size <= COMPRESS_THRESHOLD:
                    try:
                        await status_msg.edit_text(
                            "🗜 <b>Đang nén video để phù hợp giới hạn Telegram...</b>\n"
                            f"📦 Dung lượng gốc: <b>{format_bytes(actual_size)}</b>",
                            parse_mode=ParseMode.HTML
                        )
                    except Exception:
                        pass
                    comp_path = p_file.parent / f"compressed_{p_file.name}"
                    comp_file = VideoDownloader.compress_video(p_file, comp_path)
                    if comp_file and comp_file.stat().st_size <= MAX_FILE_SIZE:
                        file_path = str(comp_file)
                        file_size = comp_file.stat().st_size
                    else:
                        raise ValueError(f"FILE_TOO_LARGE:{actual_size}")
                else:
                    raise ValueError(f"FILE_TOO_LARGE:{actual_size}")

            # Update status for upload
            try:
                await status_msg.edit_text(
                    f"📤 <b>Đang gửi video lên Telegram...</b>\n"
                    f"{emoji} <b>{escape_html(title[:45])}</b>\n"
                    f"💾 Dung lượng: <b>{format_bytes(file_size)}</b>\n"
                    "⚡ <i>Vui lòng đợi trong giây lát...</i>",
                    parse_mode=ParseMode.HTML
                )
            except Exception:
                pass

            # Try PTB upload first
            try:
                with open(file_path, "rb") as video_file:
                    if is_audio:
                        sent_msg = await update.message.reply_audio(
                            audio=video_file,
                            caption=caption,
                            parse_mode=ParseMode.HTML,
                            title=title[:60],
                            performer=author[:60] if author else None,
                            duration=duration if duration else None,
                            read_timeout=300,
                            write_timeout=300,
                            connect_timeout=60
                        )
                    else:
                        thumb_file = None
                        try:
                            if thumb_path and Path(thumb_path).exists():
                                thumb_file = open(thumb_path, "rb")

                            sent_msg = await update.message.reply_video(
                                video=video_file,
                                caption=caption,
                                parse_mode=ParseMode.HTML,
                                supports_streaming=True,
                                duration=duration if duration else None,
                                width=width if width else None,
                                height=height if height else None,
                                thumbnail=thumb_file,
                                read_timeout=300,
                                write_timeout=300,
                                connect_timeout=60
                            )
                        finally:
                            if thumb_file:
                                thumb_file.close()
            except Exception as e_ptb:
                logger.warning(f"PTB local upload failed ({e_ptb}), executing robust requests fallback in worker thread...")
                import asyncio
                from utils import send_video_via_requests, send_audio_via_requests
                if is_audio:
                    resp_dict = await asyncio.to_thread(
                        send_audio_via_requests,
                        update.effective_chat.id,
                        file_path,
                        caption,
                        title,
                        author,
                        duration,
                        300
                    )
                else:
                    resp_dict = await asyncio.to_thread(
                        send_video_via_requests,
                        update.effective_chat.id,
                        file_path,
                        caption,
                        duration,
                        width,
                        height,
                        thumb_path,
                        300
                    )
                if resp_dict:
                    saved_media = resp_dict.get("video") or resp_dict.get("audio") or {}
                    saved_file_id = saved_media.get("file_id")
                    if saved_file_id:
                        db.set_cached_file(
                            url_hash=url_hash,
                            file_id=saved_file_id,
                            media_type="audio" if is_audio else "video",
                            platform=platform,
                            title=title,
                            file_size_bytes=file_size,
                            duration_sec=duration
                        )
                    sent_msg = True
                else:
                    raise e_ptb

        # Cache file_id for instant replay
        if hasattr(sent_msg, "video") or hasattr(sent_msg, "audio"):
            saved_file_id = None
            if sent_msg.video:
                saved_file_id = sent_msg.video.file_id
            elif sent_msg.audio:
                saved_file_id = sent_msg.audio.file_id

            if saved_file_id:
                db.set_cached_file(
                    url_hash=url_hash,
                    file_id=saved_file_id,
                    media_type="audio" if is_audio else "video",
                    platform=platform,
                    title=title,
                    file_size_bytes=file_size,
                    duration_sec=duration
                )

        # Record success in DB
        db.record_download(
            user_id=user.id,
            url=url,
            platform=platform,
            title=title,
            file_size_bytes=file_size,
            duration_sec=duration,
            status="success",
            download_time_sec=dl_time
        )

        # Delete status message
        try:
            await status_msg.delete()
        except Exception:
            pass

    except Exception as e:
        logger.error(f"Error handling video request for {url}: {e}", exc_info=True)
        err_text = str(e)
        if "FILE_TOO_LARGE:" in err_text:
            try:
                f_size = int(err_text.split("FILE_TOO_LARGE:")[-1].strip())
            except Exception:
                f_size = 50 * 1024 * 1024
            user_err_msg = (
                f"⚠️ <b>Video quá lớn so với giới hạn Telegram!</b>\n\n"
                f"📦 Dung lượng: <b>{format_bytes(f_size)}</b>\n"
                f"🚫 Giới hạn Telegram Bot API: <b>50 MB</b>\n\n"
                f"💡 <i>Gợi ý: Bạn có thể xem trực tiếp video tại đường link gốc hoặc chọn phiên bản có độ dài ngắn hơn.</i>"
            )
        else:
            clean_err = clean_ansi(err_text)
            user_err_msg = (
                f"❌ <b>Đã xảy ra lỗi khi gửi video!</b>\n\n"
                f"<code>{escape_html(clean_err[:150])}</code>\n\n"
                f"Vui lòng thử lại sau hoặc gửi một link khác."
            )
        try:
            await status_msg.edit_text(
                user_err_msg,
                parse_mode=ParseMode.HTML
            )
        except Exception:
            pass

        # Record failure in DB
        db.record_download(
            user_id=user.id,
            url=url,
            platform=platform,
            title="",
            file_size_bytes=0,
            duration_sec=0,
            status="failed",
            error_msg=str(e)[:150]
        )

    finally:
        # Bước 9: Xóa file tạm sau khi gửi thành công hoặc thất bại
        if result and result.get("download_dir"):
            try:
                shutil.rmtree(result["download_dir"], ignore_errors=True)
            except Exception as e:
                logger.warning(f"Error deleting temp folder {result['download_dir']}: {e}")
