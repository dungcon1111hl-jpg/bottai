"""
Configuration module for Video Downloader Telegram Bot
Loads environment variables and platform definitions.
"""

import os
from pathlib import Path
from dotenv import load_dotenv

# ================= PATHS =================
BASE_DIR = Path(__file__).resolve().parent
ENV_FILE = BASE_DIR / ".env"
DOWNLOAD_DIR = BASE_DIR / "downloads"
DATA_DIR = BASE_DIR / "data"

DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
DATA_DIR.mkdir(parents=True, exist_ok=True)

# ================= AUTH & IDENTIFIERS =================
BOT_TOKEN = ""
ADMIN_IDS: set[int] = set()
ADMIN_ID = 0

# Group / Channel / Page IDs allowed to use the bot (empty = allow everywhere)
ALLOWED_CHAT_IDS: set[int] = set()
ALLOWED_CHAT_USERNAMES: set[str] = set()
ALLOW_PRIVATE_CHAT = True

# Optional Group / Channel / Page ID for startup notifications
NOTIFY_CHAT_ID = ""

# ================= AI CHAT CONFIGURATION =================
OPENAI_BASE_URL = "https://api.xingchiapi.com/v1"
OPENAI_API_KEY = ""
AI_DEFAULT_MODEL = "gpt-6-astra"
AI_FALLBACK_MODEL = "gpt-6.1-sol"
AI_CONTEXT_LIMIT = 6
AI_MAX_OUTPUT_TOKENS = 3000


def parse_chat_targets(raw: str) -> tuple[set[int], set[str]]:
    """Parse comma/space-separated Telegram chat IDs (-100...) and @usernames."""
    ids: set[int] = set()
    usernames: set[str] = set()
    for token in (raw or "").replace(",", " ").split():
        item = token.strip()
        if not item:
            continue
        if item.startswith("@"):
            usernames.add(item.lower())
            continue
        try:
            ids.add(int(item))
        except ValueError:
            pass
    return ids, usernames


def reload_config() -> None:
    """Load/reload configuration from .env and environment variables."""
    global BOT_TOKEN, ADMIN_ID, ALLOW_PRIVATE_CHAT, NOTIFY_CHAT_ID
    global OPENAI_BASE_URL, OPENAI_API_KEY, AI_DEFAULT_MODEL, AI_FALLBACK_MODEL
    global AI_CONTEXT_LIMIT, AI_MAX_OUTPUT_TOKENS

    load_dotenv(dotenv_path=ENV_FILE, override=True)

    BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()

    admin_raw = os.getenv("ADMIN_ID", "").replace(",", " ").split()
    parsed_admins: set[int] = set()
    for item in admin_raw:
        try:
            uid = int(item)
            if uid > 0:
                parsed_admins.add(uid)
        except ValueError:
            pass

    ADMIN_IDS.clear()
    ADMIN_IDS.update(parsed_admins)
    ADMIN_ID = next(iter(ADMIN_IDS), 0)

    allowed_ids, allowed_usernames = parse_chat_targets(os.getenv("ALLOWED_CHAT_IDS", ""))
    ALLOWED_CHAT_IDS.clear()
    ALLOWED_CHAT_IDS.update(allowed_ids)
    ALLOWED_CHAT_USERNAMES.clear()
    ALLOWED_CHAT_USERNAMES.update(allowed_usernames)

    ALLOW_PRIVATE_CHAT = os.getenv("ALLOW_PRIVATE_CHAT", "true").strip().lower() in (
        "1", "true", "yes", "y", "on"
    )
    NOTIFY_CHAT_ID = os.getenv("NOTIFY_CHAT_ID", "").strip()

    OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "https://api.xingchiapi.com/v1").rstrip("/")
    OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
    AI_DEFAULT_MODEL = os.getenv("AI_DEFAULT_MODEL", "gpt-6-astra").strip()
    AI_FALLBACK_MODEL = os.getenv("AI_FALLBACK_MODEL", "gpt-6.1-sol").strip()
    AI_CONTEXT_LIMIT = int(os.getenv("AI_CONTEXT_LIMIT", "6"))
    AI_MAX_OUTPUT_TOKENS = int(os.getenv("AI_MAX_OUTPUT_TOKENS", "3000"))


reload_config()

# ================= LIMITS =================
# Telegram Bot API hard limit for file uploads is 50MB (52,428,800 bytes)
MAX_FILE_SIZE = 50 * 1024 * 1024
# If video is slightly above 50MB (e.g. up to 75MB), attempt FFmpeg compression to fit 50MB
COMPRESS_THRESHOLD = 75 * 1024 * 1024

MAX_DURATION = 3600  # 60 minutes
MAX_CONCURRENT_DOWNLOADS = 8
DOWNLOAD_TIMEOUT = 180  # 3 minutes
CLEANUP_INTERVAL = 300  # 5 minutes

# ================= PLATFORM RECOGNITION =================
PLATFORM_PATTERNS = {
    "tiktok": [
        r"(tiktok\.com|vm\.tiktok\.com|vt\.tiktok\.com)",
    ],
    "douyin": [
        r"(douyin\.com|iesdouyin\.com|v\.douyin\.com)",
    ],
    "youtube": [
        r"(youtube\.com|youtu\.be)",
    ],
    "facebook": [
        r"(facebook\.com|fb\.watch|fb\.com|fbcdn\.net)",
    ],
    "instagram": [
        r"(instagram\.com|instagr\.am)",
    ],
    "twitter": [
        r"(twitter\.com|x\.com|(?:^|://|\.)t\.co/)",
    ],
    "threads": [
        r"(threads\.net|threads\.com)",
    ],
    "reddit": [
        r"(reddit\.com|redd\.it)",
    ],
    "bilibili": [
        r"(bilibili\.com|b23\.tv)",
    ],
    "pinterest": [
        r"(pinterest\.com|pin\.it)",
    ],
    "vimeo": [
        r"(vimeo\.com)",
    ],
    "dailymotion": [
        r"(dailymotion\.com|dai\.ly)",
    ],
    "twitch": [
        r"(twitch\.tv|clips\.twitch\.tv)",
    ],
    "snapchat": [
        r"(snapchat\.com|story\.snapchat\.com)",
    ],
    "soundcloud": [
        r"(soundcloud\.com)",
    ],
    "xiaohongshu": [
        r"(xiaohongshu\.com|xhslink\.com)",
    ],
    "weibo": [
        r"(weibo\.com|weibo\.cn)",
    ],
    "capcut": [
        r"(capcut\.com)",
    ],
}

PLATFORM_EMOJIS = {
    "tiktok": "🎵",
    "douyin": "🇨🇳",
    "youtube": "🎬",
    "facebook": "📘",
    "instagram": "📸",
    "twitter": "🐦",
    "threads": "🧵",
    "reddit": "🤖",
    "bilibili": "📺",
    "pinterest": "📌",
    "vimeo": "🎥",
    "dailymotion": "📹",
    "twitch": "🟣",
    "snapchat": "👻",
    "soundcloud": "🎧",
    "xiaohongshu": "📕",
    "weibo": "🌐",
    "capcut": "✂️",
    "unknown": "🔗",
}

PLATFORM_NAMES = {
    "tiktok": "TikTok",
    "douyin": "Douyin",
    "youtube": "YouTube",
    "facebook": "Facebook",
    "instagram": "Instagram",
    "twitter": "Twitter / X",
    "threads": "Threads",
    "reddit": "Reddit",
    "bilibili": "Bilibili",
    "pinterest": "Pinterest",
    "vimeo": "Vimeo",
    "dailymotion": "Dailymotion",
    "twitch": "Twitch",
    "snapchat": "Snapchat",
    "soundcloud": "SoundCloud",
    "xiaohongshu": "Xiaohongshu",
    "weibo": "Weibo",
    "capcut": "CapCut",
    "unknown": "Đa Nền Tảng",
}

