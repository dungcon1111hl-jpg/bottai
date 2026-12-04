"""
Comprehensive Automated Test Suite for AI Chat (/gpt) & Feature Management
"""

import asyncio
from database import db
from config import ADMIN_ID
from handlers.ai_handler import call_openai_chat, split_message

async def run_tests():
    print("=" * 60)
    print("🧪 BẮT ĐẦU CHẠY BỘ KIỂM THỬ AI CHAT & QUẢN LÝ CHỨC NĂNG")
    print("=" * 60)

    # TEST 1: Feature access control
    print("\n[TEST 1] Kiểm tra Quản lý Chức năng (Bật / Tạm khóa / Khóa)...")
    test_user_id = 99999999

    # Default is active
    db.set_feature_status("ai_chat", "active")
    can_user, _ = db.check_feature_access("ai_chat", test_user_id)
    assert can_user, "Active status should allow user access"
    print("  ✓ Trạng thái 'active' -> User truy cập bình thường: OK")

    # Set to paused
    db.set_feature_status("ai_chat", "paused")
    can_user, msg_user = db.check_feature_access("ai_chat", test_user_id)
    assert not can_user and "TẠM KHÓA" in msg_user, "Paused should block normal user"
    can_admin, _ = db.check_feature_access("ai_chat", ADMIN_ID)
    assert can_admin, "Admin should always have access even when paused"
    print("  ✓ Trạng thái 'paused' -> User bị chặn với thông báo tạm khóa, Admin vẫn truy cập: OK")

    # Set to locked
    db.set_feature_status("ai_chat", "locked")
    can_user, msg_user = db.check_feature_access("ai_chat", test_user_id)
    assert not can_user and "ĐÃ BỊ KHÓA" in msg_user, "Locked should block normal user"
    print("  ✓ Trạng thái 'locked' -> User bị chặn với thông báo khóa hẳn: OK")

    # Reset back to active
    db.set_feature_status("ai_chat", "active")
    print("=> TEST 1: PASS ✅")

    # TEST 2: AI History & SQLite storage
    print("\n[TEST 2] Kiểm tra Lưu trữ Lịch sử Hội thoại & Reset Context...")
    db.clear_user_ai_history(test_user_id)
    db.add_ai_chat_message(test_user_id, "user", "Xin chào AI")
    db.add_ai_chat_message(test_user_id, "assistant", "Chào bạn, tôi có thể giúp gì?")
    db.add_ai_chat_message(test_user_id, "user", "Tôi đang học Python")
    db.add_ai_chat_message(test_user_id, "assistant", "Python là ngôn ngữ rất tuyệt vời!")

    hist = db.get_ai_chat_history(test_user_id, limit=4)
    assert len(hist) == 4, f"Expected 4 history items, got {len(hist)}"
    assert hist[0]["content"] == "Xin chào AI", "Chronological order preserved"
    assert hist[-1]["content"] == "Python là ngôn ngữ rất tuyệt vời!"
    print(f"  ✓ Lịch sử chat được lưu trữ & truy xuất theo thứ tự thời gian ({len(hist)} turns): OK")

    # Clear user history
    cleared_count = db.clear_user_ai_history(test_user_id)
    assert cleared_count == 4, f"Expected 4 cleared, got {cleared_count}"
    assert len(db.get_ai_chat_history(test_user_id)) == 0
    print("  ✓ Lệnh xóa lịch sử (/reset_gpt) làm sạch bộ nhớ: OK")
    print("=> TEST 2: PASS ✅")

    # TEST 3: Admin Clear Feature Data
    print("\n[TEST 3] Kiểm tra Chức năng Xóa Dữ liệu của Admin...")
    db.add_ai_chat_message(test_user_id, "user", "Tin nhắn rác 1")
    db.add_ai_chat_message(test_user_id, "assistant", "Trả lời rác 1")
    res_clear = db.clear_feature_data("ai_chat")
    assert res_clear["success"], "Clear feature should succeed"
    print(f"  ✓ Admin clear_feature_data: {res_clear['message']}")
    print("=> TEST 3: PASS ✅")

    # TEST 4: Message Chunking
    print("\n[TEST 4] Kiểm tra Chia nhỏ tin nhắn dài (Split Message)...")
    long_text = "Dòng chữ kiểm thử\n" * 300  # ~5400 chars
    chunks = split_message(long_text, max_length=2000)
    assert len(chunks) > 1, "Long message should be chunked"
    for c in chunks:
        assert len(c) <= 2000, "Chunk should not exceed limit"
    print(f"  ✓ Tin nhắn {len(long_text)} ký tự chia thành {len(chunks)} phần an toàn: OK")
    print("=> TEST 4: PASS ✅")

    # TEST 5: Real API Call (XingChi / OpenAI GPT-6 Astra)
    print("\n[TEST 5] Kiểm tra Gọi API AI thực tế (XingChi API - GPT-6 Astra)...")
    messages = [
        {"role": "system", "content": "Bạn là trợ lý AI. Trả lời cực kỳ ngắn gọn."},
        {"role": "user", "content": "Thủ đô của Việt Nam là gì?"}
    ]
    success, reply, used_model = await call_openai_chat(messages)
    assert success, f"AI call failed: {reply}"
    assert "Hà Nội" in reply or "Ha Noi" in reply or "hà nội" in reply.lower(), f"Unexpected answer: {reply}"
    print(f"  ✓ Model: {used_model}")
    print(f"  ✓ Câu trả lời từ AI: {reply.strip()}")
    print("=> TEST 5: PASS ✅")

    print("\n" + "=" * 60)
    print("🎉 TẤT CẢ 5 BỘ KIỂM THỬ AI & QUẢN TRỊ ĐỀU ĐẠT (100% PASS)!")
    print("=" * 60)

if __name__ == "__main__":
    asyncio.run(run_tests())
