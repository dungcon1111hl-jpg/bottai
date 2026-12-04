"""
Test Suite for Threads Download (Video, Single Image, Carousel Album & Share URLs)
"""

import sys
import shutil
from pathlib import Path
from downloader import detect_platform, VideoDownloader

def test_threads_suite():
    print("=" * 60)
    print("🧪 BẮT ĐẦU KIỂM THỬ TÍNH NĂNG TẢI THREADS (VIDEO & ẢNH & SHARE LINKS)")
    print("=" * 60)

    # Test 1: URL Detection
    print("\n[TEST 1] Nhận diện định dạng URL Threads...")
    urls = [
        ("https://www.threads.net/@emilycschwartz/post/DfsoRN8kYEk", "threads"),
        ("https://www.threads.com/@taylorswift/post/Dee3kRJmSTW", "threads"),
        ("https://threads.net/t/DfsoRN8kYEk", "threads"),
        ("https://threads.com/t/Dee3kRJmSTW", "threads"),
        ("https://www.threads.com/share/DfsoRN8kYEk", "threads"),
        ("https://www.threads.net/share/post/DfsoRN8kYEk", "threads"),
        ("https://threads.com/share/Dee3kRJmSTW", "threads"),
    ]
    for u, expected in urls:
        p = detect_platform(u)
        assert p == expected, f"Failed URL detection: {u} -> {p}"
        print(f"  ✓ {u} -> {p}")
    print("=> TEST 1: PASS ✅")

    # Test 2: Video Post
    print("\n[TEST 2] Tải Video từ Threads (MP4 chất lượng cao & Thumbnail)...")
    url_vid = "https://www.threads.net/@emilycschwartz/post/DfsoRN8kYEk"
    res_v = VideoDownloader.download_sync(url_vid, "threads")
    try:
        assert res_v.get("success") is True, f"Video download failed: {res_v.get('error')}"
        assert res_v.get("media_type") == "video", f"Wrong media_type: {res_v.get('media_type')}"
        assert res_v.get("file_path") and Path(res_v["file_path"]).exists(), "Video file does not exist"
        assert res_v.get("file_size", 0) > 10000, "Video file too small"
        print(f"  ✓ Tiêu đề: {res_v.get('title')[:60]}...")
        print(f"  ✓ Tác giả: @{res_v.get('author')}")
        print(f"  ✓ Kích thước: {res_v.get('file_size')} bytes | Thời lượng: {res_v.get('duration')}s")
        print(f"  ✓ Độ phân giải: {res_v.get('width')}x{res_v.get('height')}")
        print("=> TEST 2: PASS ✅")
    finally:
        if res_v.get("download_dir"):
            shutil.rmtree(res_v["download_dir"], ignore_errors=True)

    # Test 3: Carousel Album
    print("\n[TEST 3] Tải Album Ảnh (Carousel) từ Threads...")
    url_album = "https://www.threads.net/@taylorswift/post/Dee3kRJmSTW"
    res_a = VideoDownloader.download_sync(url_album, "threads")
    try:
        assert res_a.get("success") is True, f"Album download failed: {res_a.get('error')}"
        assert res_a.get("media_type") == "image", f"Wrong media_type: {res_a.get('media_type')}"
        assert res_a.get("file_path") and Path(res_a["file_path"]).exists(), "Image file does not exist"
        assert len(res_a.get("image_urls", [])) >= 2, f"Expected carousel images, got {res_a.get('image_urls')}"
        print(f"  ✓ Tiêu đề: {res_a.get('title')[:60]}...")
        print(f"  ✓ Tác giả: @{res_a.get('author')}")
        print(f"  ✓ Số lượng ảnh album: {len(res_a.get('image_urls', []))} ảnh")
        print(f"  ✓ Kích thước ảnh bìa: {res_a.get('file_size')} bytes")
        print("=> TEST 3: PASS ✅")
    finally:
        if res_a.get("download_dir"):
            shutil.rmtree(res_a["download_dir"], ignore_errors=True)

    # Test 4: Share URL (threads.com/share/code)
    print("\n[TEST 4] Tải từ định dạng Link Share (threads.com/share/code)...")
    url_share = "https://www.threads.com/share/DfsoRN8kYEk"
    res_s = VideoDownloader.download_sync(url_share, "threads")
    try:
        assert res_s.get("success") is True, f"Share URL download failed: {res_s.get('error')}"
        assert res_s.get("file_path") and Path(res_s["file_path"]).exists(), "Downloaded file does not exist"
        print(f"  ✓ Link: {url_share}")
        print(f"  ✓ Thành công: {res_s.get('title')[:50]} | Tác giả: @{res_s.get('author')}")
        print("=> TEST 4: PASS ✅")
    finally:
        if res_s.get("download_dir"):
            shutil.rmtree(res_s["download_dir"], ignore_errors=True)

    print("\n" + "=" * 60)
    print("🎉 TẤT CẢ KIỂM THỬ THREADS ĐỀU ĐẠT 100%!")
    print("=" * 60)

if __name__ == "__main__":
    test_threads_suite()
