"""
Utility helper functions for formatting, hashing, and HTML escaping.
"""

import html
import hashlib
from typing import Union


def escape_html(text: str) -> str:
    """Escapes HTML special characters for Telegram HTML parse mode"""
    if not text:
        return ""
    return html.escape(str(text))


def format_bytes(size_bytes: Union[int, float]) -> str:
    """Formats bytes into human readable string (KB, MB, GB)"""
    if not size_bytes or size_bytes <= 0:
        return "0 B"

    size = float(size_bytes)
    units = ["B", "KB", "MB", "GB", "TB"]
    unit_index = 0
    while size >= 1024.0 and unit_index < len(units) - 1:
        size /= 1024.0
        unit_index += 1

    if unit_index == 0:
        return f"{int(size)} {units[unit_index]}"
    return f"{size:.2f} {units[unit_index]}"


def format_duration(seconds: Union[int, float]) -> str:
    """Formats seconds into MM:SS or HH:MM:SS"""
    if not seconds or seconds <= 0:
        return "00:00"

    total_sec = int(seconds)
    hours = total_sec // 3600
    minutes = (total_sec % 3600) // 60
    secs = total_sec % 60

    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def get_url_hash(url: str) -> str:
    """Generates normalized MD5 hash for URL caching"""
    cleaned = url.strip().split("?")[0].rstrip("/")
    # For youtube, keep video ID
    if "youtu" in url:
        cleaned = url.strip().split("&")[0]
    return hashlib.md5(cleaned.encode("utf-8")).hexdigest()


def send_video_via_requests(
    chat_id: int,
    file_path: str,
    caption: str = "",
    duration: Union[int, None] = None,
    width: Union[int, None] = None,
    height: Union[int, None] = None,
    thumb_path: Union[str, None] = None,
    timeout: int = 300
):
    """
    Robust synchronous upload via requests (urllib3) to bypass asyncio SSL stream drops on Windows.
    """
    import requests
    from pathlib import Path
    from config import BOT_TOKEN
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendVideo"
    data = {
        "chat_id": chat_id,
        "caption": caption,
        "parse_mode": "HTML",
        "supports_streaming": "true"
    }
    if duration:
        data["duration"] = duration
    if width:
        data["width"] = width
    if height:
        data["height"] = height

    vf = None
    tf = None
    try:
        vf = open(file_path, "rb")
        files = {
            "video": (Path(file_path).name, vf, "video/mp4")
        }
        if thumb_path and Path(thumb_path).exists():
            tf = open(thumb_path, "rb")
            files["thumbnail"] = (Path(thumb_path).name, tf, "image/jpeg")

        resp = requests.post(url, data=data, files=files, timeout=timeout)
        if resp.status_code == 200:
            res_json = resp.json()
            if res_json.get("ok"):
                return res_json.get("result")
    except Exception as e:
        import logging
        logging.getLogger("VideoBot").error(f"send_video_via_requests failed: {e}")
    finally:
        if vf:
            vf.close()
        if tf:
            tf.close()
    return None


def send_audio_via_requests(
    chat_id: int,
    file_path: str,
    caption: str = "",
    title: str = "",
    performer: str = "",
    duration: Union[int, None] = None,
    timeout: int = 300
):
    """Robust synchronous audio upload via requests."""
    import requests
    from pathlib import Path
    from config import BOT_TOKEN
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendAudio"
    data = {
        "chat_id": chat_id,
        "caption": caption,
        "parse_mode": "HTML",
        "title": title[:64] if title else "",
        "performer": performer[:64] if performer else ""
    }
    if duration:
        data["duration"] = duration

    af = None
    try:
        af = open(file_path, "rb")
        files = {
            "audio": (Path(file_path).name, af, "audio/mpeg")
        }
        resp = requests.post(url, data=data, files=files, timeout=timeout)
        if resp.status_code == 200:
            res_json = resp.json()
            if res_json.get("ok"):
                return res_json.get("result")
    except Exception as e:
        import logging
        logging.getLogger("VideoBot").error(f"send_audio_via_requests failed: {e}")
    finally:
        if af:
            af.close()
    return None

