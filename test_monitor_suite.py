"""
Automated Test Suite for Facebook / RSS Page Monitoring System
"""

import sys
import shutil
from pathlib import Path
from database import db
from handlers.monitor_handler import extract_entry_details
import feedparser

print("=" * 60)
print("🧪 TESTING FACEBOOK / RSS MONITOR SUITE")
print("=" * 60)

# Sample RSS feed representing RSS.app Facebook output
SAMPLE_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/">
  <channel>
    <title>Hóng Biến Đường Phố</title>
    <link>https://www.facebook.com/hongbienduongpho</link>
    <description>Trang tổng hợp clip hot</description>
    <item>
      <title>Clip cực gắt va chạm giao thông chiều nay</title>
      <link>https://www.facebook.com/watch/?v=9876543210</link>
      <guid>https://www.facebook.com/watch/?v=9876543210</guid>
      <pubDate>Thu, 13 Nov 2026 10:00:00 GMT</pubDate>
      <description><![CDATA[Tình huống bất ngờ được camera ghi lại <a href="https://www.facebook.com/watch/?v=9876543210">Xem clip</a>]]></description>
      <media:content url="https://video.xx.fbcdn.net/v/t2/sample.mp4" medium="video" />
    </item>
    <item>
      <title>Bài viết thông báo offline thành viên</title>
      <link>https://www.facebook.com/hongbienduongpho/posts/1122334455</link>
      <guid>https://www.facebook.com/hongbienduongpho/posts/1122334455</guid>
      <pubDate>Thu, 13 Nov 2026 08:00:00 GMT</pubDate>
      <description><![CDATA[Thông báo lịch offline cuối tuần này]]></description>
    </item>
  </channel>
</rss>"""

# ---------------- TEST 1: RSS Parsing & Extraction ----------------
print("\n[TEST 1] Testing RSS Feed Parsing & Details Extraction...")
feed = feedparser.parse(SAMPLE_RSS)
assert feed.feed.title == "Hóng Biến Đường Phố"
assert len(feed.entries) == 2

entry1 = extract_entry_details(feed.entries[0])
assert entry1 is not None
assert entry1["id"] == "https://www.facebook.com/watch/?v=9876543210"
assert entry1["is_video"] is True
assert "9876543210" in entry1["video_url"]
print(f"  ✓ Extracted Video Post: {entry1['title'][:40]} | is_video={entry1['is_video']}")

entry2 = extract_entry_details(feed.entries[1])
assert entry2 is not None
assert entry2["id"] == "https://www.facebook.com/hongbienduongpho/posts/1122334455"
assert entry2["is_video"] is False
print(f"  ✓ Extracted Text/Photo Post: {entry2['title'][:40]} | is_video={entry2['is_video']}")
print("=> TEST 1: PASS ✅")

# ---------------- TEST 2: Database Operations for Monitor ----------------
print("\n[TEST 2] Testing Database Monitor Schema & Methods...")
test_user_id = 88889999
test_chat_id = 88889999
test_rss_url = "https://rss.app/feeds/test_mock_123.xml"

# Add monitor
mon_id = db.add_monitor(
    user_id=test_user_id,
    chat_id=test_chat_id,
    target_url=test_rss_url,
    rss_url=test_rss_url,
    page_name="Hóng Biến Đường Phố",
    last_entry_id=entry1["id"],
    last_entry_title=entry1["title"]
)
assert mon_id > 0
print(f"  ✓ Monitor created with ID: #{mon_id}")

# Check user monitors
user_mons = db.get_user_monitors(test_user_id)
assert len(user_mons) == 1
assert user_mons[0]["id"] == mon_id
assert user_mons[0]["page_name"] == "Hóng Biến Đường Phố"
print(f"  ✓ User monitors retrieved: {len(user_mons)} page")

# Check active monitors
active_mons = [m for m in db.get_active_monitors() if m["id"] == mon_id]
assert len(active_mons) == 1
assert active_mons[0]["is_active"] == 1
print("  ✓ Active monitors list includes new monitor")

# Check history recording & duplicate detection
assert db.is_entry_sent(mon_id, entry1["id"]) is False
db.record_sent_entry(mon_id, entry1["id"], entry1["link"], entry1["title"])
assert db.is_entry_sent(mon_id, entry1["id"]) is True
print("  ✓ Duplicate detection (is_entry_sent): OK")

# Toggle status
new_st = db.toggle_monitor_status(mon_id, test_user_id)
assert new_st == 0
assert db.get_monitor_by_id(mon_id)["is_active"] == 0
print("  ✓ Pause monitor (is_active=0): OK")

new_st2 = db.toggle_monitor_status(mon_id, test_user_id)
assert new_st2 == 1
assert db.get_monitor_by_id(mon_id)["is_active"] == 1
print("  ✓ Resume monitor (is_active=1): OK")

# Update check info
db.update_monitor_check(mon_id, "new_entry_999", "New Hot Video", increment_sent=True)
updated_mon = db.get_monitor_by_id(mon_id)
assert updated_mon["total_sent"] == 1
assert updated_mon["last_entry_id"] == "new_entry_999"
print("  ✓ Update check & increment sent count: OK")

# Delete monitor
del_ok = db.delete_monitor(mon_id, test_user_id)
assert del_ok is True
assert db.get_monitor_by_id(mon_id) is None
assert db.is_entry_sent(mon_id, entry1["id"]) is False
print("  ✓ Delete monitor & cascade delete history: OK")

print("=> TEST 2: PASS ✅")

print("\n" + "=" * 60)
print("🎉 ALL MONITOR TESTS PASSED 100%!")
print("=" * 60)
