"""
AI Chat Handler (/gpt, /ai)
Integrates OpenAI-compatible API (XingChi API: GPT-6 Astra, GPT-6.1 Sol)
Features real-time progressive token streaming (typing cursor ▌),
automatic long-message pagination, continuous typing indicator, and context memory.
"""

import time
import json
import asyncio
import logging
import httpx
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode, ChatAction
from telegram.ext import ContextTypes

from database import db
import config
from handlers.admin_handlers import is_admin
from utils import escape_html

logger = logging.getLogger(__name__)


def split_message(text: str, max_length: int = 3800) -> list[str]:
    """Split long AI response into Telegram-friendly message chunks"""
    if len(text) <= max_length:
        return [text]

    chunks = []
    current_chunk = []
    current_len = 0

    lines = text.split("\n")
    for line in lines:
        line_len = len(line) + 1
        if current_len + line_len > max_length and current_chunk:
            chunks.append("\n".join(current_chunk))
            current_chunk = [line]
            current_len = line_len
        else:
            current_chunk.append(line)
            current_len += line_len

    if current_chunk:
        chunks.append("\n".join(current_chunk))

    return chunks


async def call_openai_chat(messages: list[dict], model: str | None = None) -> tuple[bool, str, str]:
    """
    Non-streaming fallback / test utility.
    """
    if not config.OPENAI_API_KEY:
        return False, "Chưa cấu hình OPENAI_API_KEY trong file .env.", ""

    selected_model = model or config.AI_DEFAULT_MODEL
    url = f"{config.OPENAI_BASE_URL}/chat/completions"
    headers = {
        "Authorization": f"Bearer {config.OPENAI_API_KEY}",
        "Content-Type": "application/json"
    }

    models_to_try = [selected_model]
    if config.AI_FALLBACK_MODEL and config.AI_FALLBACK_MODEL != selected_model:
        models_to_try.append(config.AI_FALLBACK_MODEL)

    last_error = ""
    async with httpx.AsyncClient(timeout=180.0) as client:
        for m in models_to_try:
            try:
                payload = {
                    "model": m,
                    "messages": messages,
                    "max_tokens": config.AI_MAX_OUTPUT_TOKENS,
                    "temperature": 0.7
                }
                response = await client.post(url, headers=headers, json=payload)
                if response.status_code == 200:
                    data = response.json()
                    choices = data.get("choices", [])
                    if choices and choices[0].get("message"):
                        content = choices[0]["message"].get("content", "").strip()
                        return True, content, m
                    else:
                        last_error = "API không trả về nội dung hợp lệ."
                else:
                    err_json = {}
                    try:
                        err_json = response.json()
                    except Exception:
                        pass
                    err_msg = err_json.get("error", {}).get("message") or response.text[:200]
                    last_error = f"Lỗi máy chủ AI ({response.status_code}): {err_msg}"
                    logger.warning(f"AI model {m} failed: {last_error}")
            except httpx.TimeoutException:
                last_error = "Yêu cầu đến máy chủ AI bị quá thời gian (Timeout)."
            except Exception as e:
                last_error = f"Lỗi kết nối AI: {str(e)}"
                logger.error(f"Error calling AI API with {m}: {e}")

    return False, last_error, ""


async def gpt_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Handler for /gpt <lời chat> or /ai <lời chat>
    Progressive real-time streaming with live typing cursor.
    """
    if not update.message:
        return

    user = update.effective_user
    if not user:
        return

    # Update user in DB
    db.add_or_update_user(user.id, user.username or "", user.first_name or "")

    # Check ban status
    if db.is_user_banned(user.id):
        await update.message.reply_text(
            "🚫 <b>Tài khoản của bạn đã bị quản trị viên chặn sử dụng bot.</b>",
            parse_mode=ParseMode.HTML
        )
        return

    # Check maintenance mode
    if not db.is_bot_active() and not is_admin(user.id):
        await update.message.reply_text(
            "🔧 <b>HỆ THỐNG ĐANG TẠM DỪNG BẢO TRÌ!</b>\n\n"
            "Vui lòng quay lại sau ít phút. Xin lỗi bạn vì sự bất tiện này!",
            parse_mode=ParseMode.HTML
        )
        return

    # Check feature access
    can_access, access_msg = db.check_feature_access("ai_chat", user.id)
    if not can_access:
        await update.message.reply_text(access_msg, parse_mode=ParseMode.HTML)
        return

    if not config.OPENAI_API_KEY:
        await update.message.reply_text(
            "⚠️ <b>Tính năng AI chưa được cấu hình API Key!</b>\n"
            "Vui lòng chạy <code>python main.py --setup</code> để nhập <code>OPENAI_API_KEY</code>.",
            parse_mode=ParseMode.HTML
        )
        return

    # Extract user prompt
    prompt = ""
    if context.args:
        prompt = " ".join(context.args).strip()
    else:
        text = update.message.text.strip()
        parts = text.split(maxsplit=1)
        if len(parts) > 1:
            prompt = parts[1].strip()

    if not prompt:
        await update.message.reply_text(
            "🤖 <b>TRỢ LÝ TRÍ TUỆ NHÂN TẠO (AI CHAT)</b>\n\n"
            "Tôi có thể giải đáp thắc mắc, viết code, dịch thuật, tóm tắt và sáng tạo nội dung cho bạn!\n\n"
            "📌 <b>Cách sử dụng:</b>\n"
            "<code>/gpt &lt;nội dung câu hỏi hoặc lời chat&gt;</code>\n\n"
            "💡 <b>Ví dụ:</b>\n"
            "• <code>/gpt Bạn có thể giúp gì cho tôi?</code>\n"
            "• <code>/gpt Viết một bài thơ ngắn về mùa thu Hà Nội</code>\n"
            "• <code>/gpt Viết hàm Python tính số nguyên tố nhanh nhất</code>\n"
            "• <code>/gpt Lên kế hoạch du lịch Đà Lạt 3 ngày 2 đêm</code>\n\n"
            "🔄 <i>Mẹo: Bot tự động nhớ ngữ cảnh hội thoại trước đó. Gõ <code>/reset_gpt</code> để xóa trí nhớ và bắt đầu chủ đề mới!</i>",
            parse_mode=ParseMode.HTML
        )
        return

    # Initial status message
    status_msg = await update.message.reply_text(
        "🧠 <i>AI đang kết nối và phân tích...</i>",
        parse_mode=ParseMode.HTML
    )

    # Continuous background typing action task
    typing_active = True
    async def keep_typing():
        while typing_active:
            try:
                await update.message.reply_chat_action(ChatAction.TYPING)
                await asyncio.sleep(4.0)
            except asyncio.CancelledError:
                break
            except Exception:
                break

    typing_task = asyncio.create_task(keep_typing())

    try:
        # Retrieve conversation history
        history = db.get_ai_chat_history(user.id, limit=config.AI_CONTEXT_LIMIT)

        # Build messages payload
        system_instruction = (
            "Bạn là Codex / GPT, một chuyên gia và trợ lý trí tuệ nhân tạo thông minh, nhiệt tình, lịch sự và hữu ích trên Telegram. "
            "Hãy trả lời người dùng một cách chính xác, mạch lạc, có cấu trúc rõ ràng, chuyên sâu và dễ hiểu bằng tiếng Việt (trừ khi người dùng yêu cầu ngôn ngữ khác). "
            "Sử dụng định dạng văn bản Markdown đẹp mắt, có gạch đầu dòng và tiêu đề rõ ràng."
        )

        messages = [{"role": "system", "content": system_instruction}]
        for turn in history:
            messages.append({"role": turn["role"], "content": turn["content"]})
        messages.append({"role": "user", "content": prompt})

        # Try models with streaming
        models_to_try = [config.AI_DEFAULT_MODEL]
        if config.AI_FALLBACK_MODEL and config.AI_FALLBACK_MODEL != config.AI_DEFAULT_MODEL:
            models_to_try.append(config.AI_FALLBACK_MODEL)

        success = False
        full_answer = ""
        used_model = config.AI_DEFAULT_MODEL
        last_error = ""

        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("🗑 Xóa cuộc trò chuyện (Reset)", callback_data="ai_clear_history")
            ]
        ])

        url = f"{config.OPENAI_BASE_URL}/chat/completions"
        headers = {
            "Authorization": f"Bearer {config.OPENAI_API_KEY}",
            "Content-Type": "application/json"
        }

        async with httpx.AsyncClient(timeout=180.0) as client:
            for model_name in models_to_try:
                try:
                    payload = {
                        "model": model_name,
                        "messages": messages,
                        "max_tokens": config.AI_MAX_OUTPUT_TOKENS,
                        "temperature": 0.7,
                        "stream": True
                    }

                    accumulated_tokens = []
                    last_edit_time = time.time()
                    current_msg = status_msg
                    chunk_text = ""

                    async with client.stream("POST", url, headers=headers, json=payload) as stream_resp:
                        if stream_resp.status_code != 200:
                            last_error = f"HTTP {stream_resp.status_code}"
                            continue

                        async for line in stream_resp.aiter_lines():
                            if line.startswith("data: "):
                                data_str = line[6:].strip()
                                if data_str == "[DONE]":
                                    break
                                try:
                                    json_data = json.loads(data_str)
                                    delta = json_data["choices"][0].get("delta", {})
                                    token = delta.get("content", "")
                                    if token:
                                        accumulated_tokens.append(token)
                                        chunk_text += token

                                        # Progressive real-time edit every ~1.5s
                                        now = time.time()
                                        if now - last_edit_time >= 1.5:
                                            last_edit_time = now
                                            # If chunk is getting too long for one Telegram message (> 3500 chars)
                                            if len(chunk_text) > 3500:
                                                # Finalize previous message
                                                try:
                                                    await current_msg.edit_text(
                                                        f"🤖 <b>Codex AI ({model_name}):</b>\n\n{escape_html(chunk_text)}",
                                                        parse_mode=ParseMode.HTML
                                                    )
                                                except Exception:
                                                    pass
                                                # Open a new message to continue streaming
                                                current_msg = await update.message.reply_text(
                                                    "<i>...đang viết tiếp...</i>",
                                                    parse_mode=ParseMode.HTML
                                                )
                                                chunk_text = ""
                                            else:
                                                display_text = f"🤖 <b>Codex AI ({model_name}):</b>\n\n{escape_html(chunk_text)} ▌"
                                                try:
                                                    await current_msg.edit_text(display_text, parse_mode=ParseMode.HTML)
                                                except Exception:
                                                    pass
                                except Exception:
                                    pass

                    full_answer = "".join(accumulated_tokens).strip()
                    if full_answer:
                        used_model = model_name
                        success = True

                        # Final edit of current message without cursor and with reset button
                        try:
                            final_text = f"🤖 <b>Codex AI ({model_name}):</b>\n\n{escape_html(chunk_text)}"
                            await current_msg.edit_text(
                                final_text,
                                parse_mode=ParseMode.HTML,
                                reply_markup=keyboard
                            )
                        except Exception:
                            pass
                        break

                except Exception as e_stream:
                    logger.warning(f"Streaming error on model {model_name}: {e_stream}")
                    last_error = str(e_stream)

        # Cancel typing loop
        typing_active = False
        typing_task.cancel()

        if not success:
            await status_msg.edit_text(
                f"❌ <b>Không thể kết nối đến máy chủ AI!</b>\n\n"
                f"📝 <i>Chi tiết lỗi: {escape_html(last_error)}</i>\n\n"
                f"💡 Vui lòng thử lại sau vài giây hoặc liên hệ Quản trị viên.",
                parse_mode=ParseMode.HTML
            )
            return

        # Record conversation turn in DB
        db.add_ai_chat_message(user.id, "user", prompt)
        db.add_ai_chat_message(user.id, "assistant", full_answer)

    except Exception as e:
        logger.error(f"Error in gpt_command: {e}", exc_info=True)
        typing_active = False
        typing_task.cancel()
        try:
            await status_msg.edit_text(
                f"❌ <b>Đã xảy ra lỗi khi xử lý câu hỏi!</b>\n\n<code>{escape_html(str(e)[:150])}</code>",
                parse_mode=ParseMode.HTML
            )
        except Exception:
            pass


async def reset_gpt_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Handler for /reset_gpt or /gpt_clear
    Clears conversation memory for current user.
    """
    user = update.effective_user
    if not user:
        return

    count = db.clear_user_ai_history(user.id)
    await update.message.reply_text(
        f"🧹 <b>Đã xóa sạch bộ nhớ cuộc trò chuyện ({count} tin nhắn)!</b>\n\n"
        "AI giờ đã quên các câu hỏi trước đó và sẵn sàng cho chủ đề mới.\n"
        "Hãy gõ <code>/gpt &lt;câu hỏi mới&gt;</code> để tiếp tục!",
        parse_mode=ParseMode.HTML
    )


async def ai_callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles inline callbacks related to AI (e.g. ai_clear_history)"""
    query = update.callback_query
    if not query:
        return

    user = query.from_user
    data = query.data

    if data == "ai_clear_history":
        count = db.clear_user_ai_history(user.id)
        await query.answer(f"🧹 Đã xóa {count} tin nhắn lịch sử!", show_alert=False)
        try:
            await query.edit_message_reply_markup(reply_markup=None)
            await query.message.reply_text(
                "🧹 <i>Đã reset ngữ cảnh thành công! Bạn có thể hỏi chủ đề mới bằng /gpt.</i>",
                parse_mode=ParseMode.HTML
            )
        except Exception:
            pass
