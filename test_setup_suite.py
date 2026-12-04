"""
Automated tests for interactive setup, config reload, and group/channel access control.
"""

import asyncio
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from telegram.ext import ApplicationHandlerStop

import config
import setup_config
import main as bot_main


def test_validators_and_masking():
    assert setup_config.is_valid_bot_token("123456789:AAHbcdefghijklmnopqrstuvwxyz12345")
    assert not setup_config.is_valid_bot_token("invalid-token")
    assert not setup_config.is_valid_bot_token("")

    assert setup_config.parse_admin_ids_input("6447744159") == [6447744159]
    assert setup_config.parse_admin_ids_input("111, 222 111") == [111, 222]
    assert setup_config.parse_admin_ids_input("0") is None
    assert setup_config.parse_admin_ids_input("-100123") is None
    assert setup_config.parse_admin_ids_input("abc") is None

    targets, ok = setup_config.parse_chat_targets_input("-1001234567890, @MyChannel")
    assert ok and targets == ["-1001234567890", "@mychannel"]
    targets_empty, ok_empty = setup_config.parse_chat_targets_input("")
    assert ok_empty and targets_empty == []
    _, bad_ok = setup_config.parse_chat_targets_input("not_an_id")
    assert not bad_ok

    assert setup_config.mask_secret("1234567890:AAHbcdefghijkl", prefix=6, suffix=4) == "123456...ijkl"
    print("✓ Validators & masking tests passed")


def test_wizard_and_reload_in_temp_env():
    import os
    original_env_file = config.ENV_FILE
    env_backup = dict(os.environ)
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_env = Path(tmpdir) / ".env"
            config.ENV_FILE = tmp_env
            config.BOT_TOKEN = ""
            config.ADMIN_IDS.clear()
            config.ALLOWED_CHAT_IDS.clear()
            config.ALLOWED_CHAT_USERNAMES.clear()

            admin_ids_ref = config.ADMIN_IDS
            allowed_ids_ref = config.ALLOWED_CHAT_IDS

            inputs = iter([
                "987654321:AAHTestTokenForUnitTesting1234567",  # 1. Token Bot
                "111222333, 444555666",                        # 2. ID Admin
                "-1001234567890, @TestChannel",                # 3. ID Nhóm/Trang
            ])

            with patch("builtins.input", lambda _prompt="": next(inputs)):
                setup_config.run_interactive_wizard()

            assert tmp_env.exists()
            env_text = tmp_env.read_text(encoding="utf-8")
            assert "BOT_TOKEN=987654321:AAHTestTokenForUnitTesting1234567" in env_text
            assert "ADMIN_ID=111222333,444555666" in env_text
            assert "ALLOWED_CHAT_IDS=-1001234567890,@testchannel" in env_text

            # Verify in-place mutation preserved set references
            assert admin_ids_ref == {111222333, 444555666}
            assert allowed_ids_ref == {-1001234567890}
            assert config.ALLOWED_CHAT_USERNAMES == {"@testchannel"}
            print("✓ Interactive wizard & config reload tests passed")
    finally:
        config.ENV_FILE = original_env_file
        os.environ.clear()
        os.environ.update(env_backup)
        config.reload_config()


async def test_access_control_middleware():
    orig_admins = set(config.ADMIN_IDS)
    orig_allowed_ids = set(config.ALLOWED_CHAT_IDS)
    orig_allowed_users = set(config.ALLOWED_CHAT_USERNAMES)
    orig_allow_dm = config.ALLOW_PRIVATE_CHAT

    try:
        config.ADMIN_IDS.clear()
        config.ADMIN_IDS.add(1001)
        config.ALLOWED_CHAT_IDS.clear()
        config.ALLOWED_CHAT_IDS.add(-100111)
        config.ALLOWED_CHAT_USERNAMES.clear()
        config.ALLOWED_CHAT_USERNAMES.add("@allowed_chan")
        config.ALLOW_PRIVATE_CHAT = False

        def make_update(user_id, chat_id, chat_type, text="/start", username=None):
            msg = SimpleNamespace(text=text, reply_text=AsyncMock())
            return SimpleNamespace(
                effective_user=SimpleNamespace(id=user_id),
                effective_chat=SimpleNamespace(id=chat_id, type=chat_type, username=username),
                effective_message=msg,
                callback_query=None,
            )

        # 1. Allowed group passes
        await bot_main.check_chat_access(make_update(2002, -100111, "supergroup"), None)

        # 2. Allowed channel username passes
        await bot_main.check_chat_access(make_update(2002, -100222, "channel", username="Allowed_Chan"), None)

        # 3. Unauthorized group blocks normal user and replies with chat ID
        unauth_update = make_update(2002, -100999, "supergroup", text="/start")
        blocked = False
        try:
            await bot_main.check_chat_access(unauth_update, None)
        except ApplicationHandlerStop:
            blocked = True
        assert blocked
        unauth_update.effective_message.reply_text.assert_awaited_once()

        # 4. Admin passes even in unauthorized group or DM
        await bot_main.check_chat_access(make_update(1001, -100999, "supergroup"), None)
        await bot_main.check_chat_access(make_update(1001, 1001, "private"), None)

        # 5. /id passes in unauthorized group
        await bot_main.check_chat_access(make_update(2002, -100999, "supergroup", text="/id"), None)

        # 6. Private chat blocked when ALLOW_PRIVATE_CHAT is False
        dm_update = make_update(2002, 2002, "private", text="/start")
        dm_blocked = False
        try:
            await bot_main.check_chat_access(dm_update, None)
        except ApplicationHandlerStop:
            dm_blocked = True
        assert dm_blocked
        print("✓ Access control middleware tests passed")
    finally:
        config.ADMIN_IDS.clear()
        config.ADMIN_IDS.update(orig_admins)
        config.ALLOWED_CHAT_IDS.clear()
        config.ALLOWED_CHAT_IDS.update(orig_allowed_ids)
        config.ALLOWED_CHAT_USERNAMES.clear()
        config.ALLOWED_CHAT_USERNAMES.update(orig_allowed_users)
        config.ALLOW_PRIVATE_CHAT = orig_allow_dm


if __name__ == "__main__":
    test_validators_and_masking()
    test_wizard_and_reload_in_temp_env()
    asyncio.run(test_access_control_middleware())
    print("ALL SETUP SUITE TESTS PASSED ✅")
