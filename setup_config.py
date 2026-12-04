"""
Minimal interactive CLI setup for Video Downloader Telegram Bot.
Prompts only for BOT_TOKEN, ADMIN_ID, and optional Group/Channel/Page IDs,
saving them into .env outside the source code.
"""

import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import config

TOKEN_PATTERN = re.compile(r"^\d{6,15}:[A-Za-z0-9_-]{20,}$")
USERNAME_PATTERN = re.compile(r"^@[A-Za-z0-9_]{4,}$")


def mask_secret(value: str, prefix: int = 8, suffix: int = 4) -> str:
    """Mask sensitive tokens/keys for safe console display."""
    val = (value or "").strip()
    if not val:
        return "(Trống)"
    if len(val) <= prefix + suffix + 3:
        return "***"
    return f"{val[:prefix]}...{val[-suffix:]}"


def is_valid_bot_token(token: str) -> bool:
    """Validate Telegram BotFather token format."""
    return bool(TOKEN_PATTERN.match((token or "").strip()))


def parse_admin_ids_input(raw: str) -> Optional[List[int]]:
    """Parse comma/space-separated positive integer Telegram user IDs."""
    tokens = [t.strip() for t in (raw or "").replace(",", " ").split() if t.strip()]
    if not tokens:
        return None
    ids: List[int] = []
    seen = set()
    for token in tokens:
        try:
            uid = int(token)
        except ValueError:
            return None
        if uid <= 0:
            return None
        if uid not in seen:
            seen.add(uid)
            ids.append(uid)
    return ids


def parse_chat_targets_input(raw: str) -> Tuple[List[str], bool]:
    """
    Parse comma/space-separated Telegram group/channel/page IDs (-100...) or @usernames.
    Returns (normalized_items, is_valid).
    """
    tokens = [t.strip() for t in (raw or "").replace(",", " ").split() if t.strip()]
    if not tokens:
        return [], True
    items: List[str] = []
    seen = set()
    for token in tokens:
        if USERNAME_PATTERN.match(token):
            norm = token.lower()
        else:
            try:
                cid = int(token)
                if cid == 0:
                    return [], False
                norm = str(cid)
            except ValueError:
                return [], False
        if norm not in seen:
            seen.add(norm)
            items.append(norm)
    return items, True


def save_env_config(updates: Dict[str, str], env_path: Optional[Path] = None) -> None:
    """Persist key-value pairs to .env while preserving unrelated existing entries."""
    target_path = env_path or config.ENV_FILE
    existing_lines: List[str] = []
    if target_path.exists():
        existing_lines = target_path.read_text(encoding="utf-8").splitlines()

    remaining = dict(updates)
    new_lines: List[str] = []

    for line in existing_lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            new_lines.append(line)
            continue
        key = line.split("=", 1)[0].strip()
        if key in remaining:
            new_lines.append(f"{key}={remaining.pop(key)}")
        else:
            new_lines.append(line)

    for key, value in remaining.items():
        new_lines.append(f"{key}={value}")

    content = "\n".join(new_lines).rstrip() + "\n"
    target_path.write_text(content, encoding="utf-8")


def _prompt_bot_token() -> str:
    while True:
        raw = input("1. Token Bot: ").strip()
        if is_valid_bot_token(raw):
            return raw
        print("❌ Token không hợp lệ (VD: 123456789:ABCdef...).")


def _prompt_admin_ids() -> str:
    while True:
        raw = input("2. ID Admin: ").strip()
        parsed = parse_admin_ids_input(raw)
        if parsed:
            return ",".join(str(uid) for uid in parsed)
        print("❌ ID Admin phải là số nguyên dương (nhiều ID cách nhau dấu phẩy).")


def _prompt_group_or_page_ids() -> str:
    while True:
        raw = input("3. ID Nhóm/Trang (Enter để bỏ qua): ").strip()
        if not raw:
            return ""
        parsed, ok = parse_chat_targets_input(raw)
        if ok:
            return ",".join(parsed)
        print("❌ ID Nhóm/Trang không hợp lệ (VD: -1001234567890 hoặc @ten_trang).")


def run_interactive_wizard() -> None:
    """Run compact 3-step setup and save to .env."""
    print("\n=== THIẾT LẬP BOT (.env) ===")
    bot_token = _prompt_bot_token()
    admin_ids = _prompt_admin_ids()
    allowed_chats = _prompt_group_or_page_ids()

    save_env_config(
        {
            "BOT_TOKEN": bot_token,
            "ADMIN_ID": admin_ids,
            "ALLOWED_CHAT_IDS": allowed_chats,
        }
    )
    config.reload_config()
    print("✅ Đã lưu cấu hình vào .env!\n")


def ensure_bot_configured(force_setup: bool = False, no_prompt: bool = False) -> bool:
    """
    Ensure BOT_TOKEN and ADMIN_ID are configured before starting the bot.
    Returns True if interactive wizard was run.
    """
    config.reload_config()
    missing_required = not config.BOT_TOKEN or not config.ADMIN_IDS
    interactive = sys.stdin is not None and sys.stdin.isatty()

    if force_setup:
        if not interactive:
            print("❌ Không thể chạy --setup khi không có terminal tương tác.")
            sys.exit(1)
        run_interactive_wizard()
        return True

    if missing_required:
        if not interactive:
            print("❌ LỖI: Thiếu BOT_TOKEN hoặc ADMIN_ID trong .env!")
            sys.exit(1)
        run_interactive_wizard()
        return True

    if interactive and not no_prompt:
        choice = input(
            "⚙️ Đã có cấu hình (.env). Nhấn [Enter] để chạy bot, hoặc gõ 'y' để setup lại: "
        ).strip().lower()
        if choice in {"y", "yes", "setup", "s", "1", "c", "co"}:
            run_interactive_wizard()
            return True

    return False
