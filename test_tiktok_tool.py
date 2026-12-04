import sys
from pathlib import Path
from handlers.tiktok_tool import (
    fetch_tiktok_profile, fetch_tiktok_video,
    format_number, format_country, format_date_vn, format_duration_vn
)

print("=" * 60)
print("🧪 TESTING TIKTOK TOOL SUITE")
print("=" * 60)

# Test 1: Formatters
print("\n[TEST 1] Testing Formatters...")
assert format_number(1234567) == "1.234.567"
assert "Việt Nam" in format_country("VN")
assert "Hoa Kỳ" in format_country("US")
assert "ngày" in format_date_vn("08:29:41 || 05/07/2018")
assert format_date_vn("08:00:00 || 01/01/1970") == "Chưa từng"
assert format_duration_vn(84) == "1 phút 24 giây"
print("  ✓ Formatters test passed!")

# Test 2: Profile Fetch API
print("\n[TEST 2] Testing Profile Fetch (tuantuprov API)...")
p_data = fetch_tiktok_profile("tiktok")
assert p_data is not None, "Profile fetch failed"
assert "user" in p_data, "No user object"
assert "stats" in p_data, "No stats object"
u = p_data["user"]
print(f"  ✓ Fetched: @{u.get('uniqueId')} - Nickname: {u.get('nickname')}")
print(f"  ✓ Followers: {format_number(p_data['stats'].get('followerCount'))}")
print(f"  ✓ Created Date: {format_date_vn(u.get('createTime'))}")

# Test 3: Video Fetch API (TikWM)
print("\n[TEST 3] Testing Video Fetch (TikWM API)...")
v_data = fetch_tiktok_video("https://vt.tiktok.com/ZSjXvQ5rB/")
assert v_data is not None, "Video fetch failed"
assert "play" in v_data or "wmplay" in v_data, "No video URL"
print(f"  ✓ Fetched Video: {v_data.get('title')[:40]}...")
print(f"  ✓ Views: {format_number(v_data.get('play_count'))} | Likes: {format_number(v_data.get('digg_count'))}")
print(f"  ✓ Music: {v_data.get('music_info', {}).get('title')}")
print(f"  ✓ Has HD: {bool(v_data.get('hdplay'))}")

print("\n" + "=" * 60)
print("🎉 ALL TIKTOK TOOL TESTS PASSED 100%!")
print("=" * 60)
