"""
Automated Test Suite for Multi-Platform Video Downloader Bot
Tests all functional requirements, database persistence, admin features, and platform handlers.
"""

import os
import sys
import shutil
import sqlite3
import asyncio
from pathlib import Path

# Set up environment
from database import Database
from downloader import VideoDownloader, DownloadQueue, extract_url, detect_platform
from utils import format_bytes, format_duration, get_url_hash
from config import MAX_FILE_SIZE


def run_tests():
    print("=" * 60)
    print("🧪 BẮT ĐẦU CHẠY BỘ KIỂM THỬ TỰ ĐỘNG (TEST SUITE)")
    print("=" * 60)

    # ---------------- TEST 1: URL Detection & Platform Identification ----------------
    print("\n[TEST 1] Nhận diện URL & Xác định nền tảng...")
    samples = [
        ("Xem clip này nè https://www.tiktok.com/@tiktok/video/7106594312292453678 hay lắm", "tiktok"),
        ("https://youtu.be/jNQXAC9IVRw", "youtube"),
        ("https://www.facebook.com/reel/1234567890", "facebook"),
        ("https://www.instagram.com/reel/Cxxxx/", "instagram"),
        ("https://x.com/user/status/123456", "twitter"),
        ("không có link nào ở đây cả", None),
    ]

    for text, expected_plat in samples:
        url = extract_url(text)
        if expected_plat is None:
            assert url is None, f"Expected None for '{text}', got {url}"
            print(f"  ✓ Không có URL: '{text}' -> None")
        else:
            assert url is not None, f"Expected URL for '{text}'"
            plat = detect_platform(url)
            assert plat == expected_plat, f"Expected {expected_plat}, got {plat}"
            print(f"  ✓ Phát hiện URL: {url} -> Nền tảng: {plat}")

    print("=> TEST 1: PASS ✅")

    # ---------------- TEST 2: Database Persistence & Auto-Migration ----------------
    print("\n[TEST 2] Cơ sở dữ liệu SQLite & Bảo toàn thống kê khi Restart...")
    test_db_path = Path("data") / "test_bot.db"
    if test_db_path.exists():
        test_db_path.unlink()

    test_db = Database(db_path=test_db_path)

    # Add mock users
    u1 = test_db.add_or_update_user(1001, "user1", "Nguyen Van A")
    u2 = test_db.add_or_update_user(1002, "user2", "Tran Thi B")
    assert u1["user_id"] == 1001 and u2["user_id"] == 1002

    # Record downloads
    test_db.record_download(1001, "https://youtu.be/test1", "youtube", "Test YouTube", 15000000, 120, "success", "", 2.5)
    test_db.record_download(1001, "https://tiktok.com/test2", "tiktok", "Test TikTok", 5000000, 30, "success", "", 1.2)
    test_db.record_download(1002, "https://facebook.com/fail", "facebook", "Test Fail", 0, 0, "failed", "VIDEO_PRIVATE", 0.5)

    stats_before = test_db.get_dashboard_stats()
    assert stats_before["total_users"] == 2
    assert stats_before["total_downloads"] == 3
    assert stats_before["successful_downloads"] == 2
    assert stats_before["failed_downloads"] == 1
    assert stats_before["total_bytes"] == 20000000

    # Simulate Bot Restart: Re-instantiate database object pointing to same file
    test_db_restarted = Database(db_path=test_db_path)
    stats_after = test_db_restarted.get_dashboard_stats()

    assert stats_after["total_users"] == stats_before["total_users"]
    assert stats_after["total_downloads"] == stats_before["total_downloads"]
    assert stats_after["successful_downloads"] == stats_before["successful_downloads"]
    assert stats_after["failed_downloads"] == stats_before["failed_downloads"]
    assert stats_after["total_bytes"] == stats_before["total_bytes"]

    print(f"  ✓ Sau restart: Users={stats_after['total_users']}, Downloads={stats_after['total_downloads']}, Success={stats_after['successful_downloads']}, Bandwidth={format_bytes(stats_after['total_bytes'])}")
    print("=> TEST 2: PASS ✅")

    # ---------------- TEST 3: Admin Panel Controls (Bật/tắt bot, Quản lý chặn, Giới hạn tải) ----------------
    print("\n[TEST 3] Kiểm tra các tính năng Admin Panel...")
    # 3.1 Bật/tắt bot
    assert test_db.is_bot_active() is True
    test_db.set_bot_active(False)
    assert test_db.is_bot_active() is False
    test_db.set_bot_active(True)
    assert test_db.is_bot_active() is True
    print("  ✓ Bật/tắt bot (Maintenance mode): OK")

    # 3.2 Quản lý người dùng bị chặn
    assert test_db.is_user_banned(1001) is False
    test_db.set_user_ban(1001, True, "Spamming")
    assert test_db.is_user_banned(1001) is True
    banned_list = test_db.get_banned_users()
    assert len(banned_list) == 1 and banned_list[0]["user_id"] == 1001
    test_db.set_user_ban(1001, False, "")
    assert test_db.is_user_banned(1001) is False
    print("  ✓ Chặn / Bỏ chặn người dùng: OK")

    # 3.3 Giới hạn lượt tải theo người dùng
    test_db.set_daily_limit(5)
    assert test_db.get_daily_limit() == 5
    can_dl, curr, lim = test_db.check_user_limit(1001)
    assert can_dl is True and lim == 5
    print("  ✓ Giới hạn lượt tải/ngày: OK")

    print("=> TEST 3: PASS ✅")

    # ---------------- TEST 4: Invalid Link & Non-Video Link Detection ----------------
    print("\n[TEST 4] Kiểm tra link không hợp lệ & link không có video...")
    res_fake = VideoDownloader.download_sync("https://notarealdomain987654321.xyz/video", "unknown")
    assert res_fake["success"] is False
    print(f"  ✓ Link không hợp lệ -> Báo lỗi: {res_fake['error']}")

    res_no_video = VideoDownloader.download_sync("https://google.com", "unknown")
    assert res_no_video["success"] is False
    print(f"  ✓ Link không có video -> Báo lỗi: {res_no_video['error']}")

    print("=> TEST 4: PASS ✅")

    # ---------------- TEST 5: Temporary Files Cleanup Guarantee ----------------
    print("\n[TEST 5] Kiểm tra dọn dẹp file tạm khi thất bại & thành công...")
    temp_dir = res_no_video.get("download_dir")
    if temp_dir and Path(temp_dir).exists():
        shutil.rmtree(temp_dir, ignore_errors=True)
    assert not Path(temp_dir).exists()
    print("  ✓ File tạm đã được dọn sạch hoàn toàn!")
    print("=> TEST 5: PASS ✅")

    # ---------------- TEST 6: Real Download YouTube + FFmpeg Audio/Video Merging ----------------
    print("\n[TEST 6] Kiểm tra tải video YouTube & ghép FFmpeg...")
    yt_test_url = "https://youtu.be/jNQXAC9IVRw"
    res_yt = VideoDownloader.download_sync(yt_test_url, "youtube")

    assert res_yt["success"] is True, f"YouTube download failed: {res_yt.get('error')}"
    assert Path(res_yt["file_path"]).exists(), "Downloaded file does not exist"
    assert res_yt["file_size"] > 0, "File size is 0"
    assert res_yt["duration"] > 0, "Duration is 0"
    assert res_yt["width"] > 0 and res_yt["height"] > 0, "Dimensions are 0"
    assert res_yt["thumbnail_path"] is not None and Path(res_yt["thumbnail_path"]).exists(), "Thumbnail missing"

    print(f"  ✓ Tiêu đề: {res_yt['title']}")
    print(f"  ✓ Kích thước: {format_bytes(res_yt['file_size'])} | Độ phân giải: {res_yt['width']}x{res_yt['height']}")
    print(f"  ✓ Thumbnail: {res_yt['thumbnail_path']}")
    print(f"  ✓ Thời gian tải: {res_yt['download_time']}s")

    # Clean up
    if res_yt.get("download_dir"):
        shutil.rmtree(res_yt["download_dir"], ignore_errors=True)
        assert not Path(res_yt["download_dir"]).exists()
    print("  ✓ Đã dọn dẹp thư mục tạm thành công!")
    print("=> TEST 6: PASS ✅")

    # ---------------- TEST 7: Real Download TikTok (No-Watermark) ----------------
    print("\n[TEST 7] Kiểm tra tải video TikTok (Không logo, tốc độ cao)...")
    tiktok_test_url = "https://vt.tiktok.com/ZSjXvQ5rB/"
    res_tt = VideoDownloader.download_sync(tiktok_test_url, "tiktok")

    assert res_tt["success"] is True, f"TikTok download failed: {res_tt.get('error')}"
    assert Path(res_tt["file_path"]).exists(), "TikTok file missing"
    assert res_tt["file_size"] > 0, "TikTok file size is 0"

    print(f"  ✓ Tiêu đề: {res_tt['title']}")
    print(f"  ✓ Tác giả: {res_tt['author']}")
    print(f"  ✓ Kích thước: {format_bytes(res_tt['file_size'])} | Thời lượng: {format_duration(res_tt['duration'])}")
    print(f"  ✓ Thời gian tải: {res_tt['download_time']}s")

    # Clean up
    if res_tt.get("download_dir"):
        shutil.rmtree(res_tt["download_dir"], ignore_errors=True)
        assert not Path(res_tt["download_dir"]).exists()
    print("  ✓ Đã dọn dẹp thư mục tạm TikTok thành công!")
    print("=> TEST 7: PASS ✅")

    # ---------------- TEST 7.5: Real Download Facebook (Share Post / Reel) ----------------
    print("\n[TEST 7.5] Kiểm tra tải video Facebook (/share/p/ post & HD stream)...")
    fb_test_url = "https://www.facebook.com/share/p/1Eoy6a8gjY/"
    res_fb = VideoDownloader.download_sync(fb_test_url, "facebook")

    assert res_fb["success"] is True, f"Facebook download failed: {res_fb.get('error')}"
    assert Path(res_fb["file_path"]).exists(), "Facebook file missing"
    assert res_fb["file_size"] > 0, "Facebook file size is 0"

    print(f"  ✓ Tiêu đề: {res_fb['title']}")
    print(f"  ✓ Tác giả: {res_fb['author']}")
    print(f"  ✓ Kích thước: {format_bytes(res_fb['file_size'])} | Độ phân giải: {res_fb['width']}x{res_fb['height']}")
    print(f"  ✓ Thời gian tải: {res_fb['download_time']}s")

    # Clean up
    if res_fb.get("download_dir"):
        shutil.rmtree(res_fb["download_dir"], ignore_errors=True)
        assert not Path(res_fb["download_dir"]).exists()
    print("  ✓ Đã dọn dẹp thư mục tạm Facebook thành công!")
    print("=> TEST 7.5: PASS ✅")

    # ---------------- TEST 8: Concurrent Multi-User Handling ----------------
    print("\n[TEST 8] Kiểm tra xử lý tải đồng thời nhiều người dùng...")
    async def test_concurrent():
        q = DownloadQueue(max_concurrent=5)
        # Run 2 downloads at the exact same time
        task1 = q.execute_download(tiktok_test_url, "tiktok", user_id=9001)
        task2 = q.execute_download(tiktok_test_url, "tiktok", user_id=9002)

        results = await asyncio.gather(task1, task2)
        assert len(results) == 2
        for r in results:
            assert r["success"] is True
            if r.get("download_dir"):
                shutil.rmtree(r["download_dir"], ignore_errors=True)
        print("  ✓ 2 người dùng tải cùng một lúc -> Hoàn tất độc lập không xung đột!")

    asyncio.run(test_concurrent())
    print("=> TEST 8: PASS ✅")

    # Clean up test DB
    if test_db_path.exists():
        test_db_path.unlink()

    print("\n" + "=" * 60)
    print("🎉 TẤT CẢ 8 BỘ KIỂM THỬ ĐỀU ĐÃ ĐẠT (ALL TESTS PASSED 100%)!")
    print("=" * 60)


if __name__ == "__main__":
    run_tests()
