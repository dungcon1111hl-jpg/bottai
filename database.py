"""
SQLite Database Layer for Video Downloader Telegram Bot
Handles users, downloads history, statistics, settings, and media cache with persistent storage.
"""

import sqlite3
import json
import logging
from pathlib import Path
from datetime import datetime, date
from typing import Optional, Dict, Any, List, Tuple

logger = logging.getLogger(__name__)

DB_PATH = Path("data") / "bot.db"


class Database:
    def __init__(self, db_path: Path = DB_PATH):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()
        self._migrate_from_json()

    def get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=10000;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_db(self):
        with self.get_connection() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS users (
                    user_id INTEGER PRIMARY KEY,
                    username TEXT DEFAULT '',
                    first_name TEXT DEFAULT '',
                    join_date TEXT NOT NULL,
                    download_count INTEGER DEFAULT 0,
                    total_bytes INTEGER DEFAULT 0,
                    last_active TEXT NOT NULL,
                    is_banned INTEGER DEFAULT 0,
                    ban_reason TEXT DEFAULT '',
                    downloads_today INTEGER DEFAULT 0,
                    last_download_date TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS downloads (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER,
                    url TEXT NOT NULL,
                    platform TEXT DEFAULT 'unknown',
                    title TEXT DEFAULT '',
                    file_size_bytes INTEGER DEFAULT 0,
                    duration_sec INTEGER DEFAULT 0,
                    status TEXT NOT NULL,
                    error_msg TEXT DEFAULT '',
                    download_time_sec REAL DEFAULT 0.0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS cache (
                    url_hash TEXT PRIMARY KEY,
                    file_id TEXT NOT NULL,
                    media_type TEXT DEFAULT 'video',
                    platform TEXT DEFAULT 'unknown',
                    title TEXT DEFAULT '',
                    file_size_bytes INTEGER DEFAULT 0,
                    duration_sec INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS facebook_monitors (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    chat_id INTEGER NOT NULL,
                    page_name TEXT DEFAULT '',
                    target_url TEXT NOT NULL,
                    rss_url TEXT NOT NULL,
                    last_entry_id TEXT DEFAULT '',
                    last_entry_title TEXT DEFAULT '',
                    last_entry_time TEXT DEFAULT '',
                    last_checked_at TEXT DEFAULT '',
                    total_sent INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL,
                    is_active INTEGER DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS monitor_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    monitor_id INTEGER NOT NULL,
                    entry_id TEXT NOT NULL,
                    entry_url TEXT DEFAULT '',
                    entry_title TEXT DEFAULT '',
                    media_type TEXT DEFAULT 'video',
                    sent_at TEXT NOT NULL,
                    UNIQUE(monitor_id, entry_id)
                );

                CREATE TABLE IF NOT EXISTS feature_status (
                    feature_key TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    status TEXT DEFAULT 'active',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS ai_chat_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_downloads_user_id ON downloads(user_id);
                CREATE INDEX IF NOT EXISTS idx_downloads_status ON downloads(status);
                CREATE INDEX IF NOT EXISTS idx_downloads_created_at ON downloads(created_at);
                CREATE INDEX IF NOT EXISTS idx_monitors_user_id ON facebook_monitors(user_id);
                CREATE INDEX IF NOT EXISTS idx_monitors_active ON facebook_monitors(is_active);
                CREATE INDEX IF NOT EXISTS idx_history_entry ON monitor_history(monitor_id, entry_id);
                CREATE INDEX IF NOT EXISTS idx_ai_chat_user ON ai_chat_history(user_id, id DESC);
            """)

            # Default settings if not exists
            cur = conn.cursor()
            cur.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('is_bot_active', 'true')")
            cur.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('daily_limit', '0')")
            
            # Default feature status
            now_iso = datetime.now().isoformat()
            default_feats = [
                ('ai_chat', '🤖 Trợ lý AI (/gpt)', 'active', now_iso),
                ('video_download', '📹 Tải Video đa nền tảng', 'active', now_iso),
                ('fb_monitor', '📡 Theo dõi Facebook (/theodoi)', 'active', now_iso),
                ('tiktok_tool', '🎵 Tra cứu TikTok (/t)', 'active', now_iso),
            ]
            for fk, fn, fs, ft in default_feats:
                cur.execute("INSERT OR IGNORE INTO feature_status (feature_key, name, status, updated_at) VALUES (?, ?, ?, ?)",
                            (fk, fn, fs, ft))
            conn.commit()

    def _migrate_from_json(self):
        """Migrate existing JSON data to SQLite if DB is fresh and JSON exists"""
        if self.db_path != DB_PATH:
            return  # Only migrate into primary database

        users_file = Path("data") / "users.json"
        if not users_file.exists():
            return

        try:
            with self.get_connection() as conn:
                cur = conn.cursor()
                cur.execute("SELECT COUNT(*) FROM users")
                if cur.fetchone()[0] > 0:
                    return  # Already has data

                with open(users_file, "r", encoding="utf-8") as f:
                    users_data = json.load(f)

                for uid_str, u in users_data.items():
                    uid = int(uid_str)
                    conn.execute("""
                        INSERT OR IGNORE INTO users 
                        (user_id, username, first_name, join_date, download_count, total_bytes, last_active)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                    """, (
                        uid,
                        u.get("username", ""),
                        u.get("first_name", ""),
                        u.get("join_date", datetime.now().isoformat()),
                        u.get("download_count", 0),
                        int(u.get("total_size_mb", 0) * 1024 * 1024),
                        u.get("last_active", datetime.now().isoformat())
                    ))
                conn.commit()
                logger.info(f"Successfully migrated {len(users_data)} users from JSON to SQLite DB.")
        except Exception as e:
            logger.warning(f"JSON migration warning: {e}")

    # ================= USER MANAGEMENT =================
    def add_or_update_user(self, user_id: int, username: str, first_name: str) -> Dict[str, Any]:
        now_iso = datetime.now().isoformat()
        today_str = date.today().isoformat()

        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
            row = cur.fetchone()

            if not row:
                conn.execute("""
                    INSERT INTO users (user_id, username, first_name, join_date, last_active, last_download_date)
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (user_id, username or '', first_name or '', now_iso, now_iso, today_str))
                conn.commit()
                return self.get_user(user_id)
            else:
                # Reset daily counter if day changed
                downloads_today = row["downloads_today"]
                if row["last_download_date"] != today_str:
                    downloads_today = 0

                conn.execute("""
                    UPDATE users 
                    SET username = ?, first_name = ?, last_active = ?, 
                        downloads_today = ?, last_download_date = ?
                    WHERE user_id = ?
                """, (username or row["username"], first_name or row["first_name"], now_iso,
                      downloads_today, today_str, user_id))
                conn.commit()
                return self.get_user(user_id)

    def get_user(self, user_id: int) -> Optional[Dict[str, Any]]:
        today_str = date.today().isoformat()
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
            row = cur.fetchone()
            if not row:
                return None
            data = dict(row)
            if data["last_download_date"] != today_str:
                data["downloads_today"] = 0
            return data

    def get_all_users(self, limit: int = 100) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT * FROM users ORDER BY download_count DESC, join_date DESC LIMIT ?", (limit,))
            return [dict(row) for row in cur.fetchall()]

    def get_banned_users(self) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT * FROM users WHERE is_banned = 1 ORDER BY last_active DESC")
            return [dict(row) for row in cur.fetchall()]

    def set_user_ban(self, user_id: int, is_banned: bool, reason: str = "") -> bool:
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("UPDATE users SET is_banned = ?, ban_reason = ? WHERE user_id = ?",
                        (1 if is_banned else 0, reason, user_id))
            conn.commit()
            return cur.rowcount > 0

    def is_user_banned(self, user_id: int) -> bool:
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT is_banned FROM users WHERE user_id = ?", (user_id,))
            row = cur.fetchone()
            return bool(row["is_banned"]) if row else False

    # ================= DOWNLOAD RECORDING =================
    def record_download(self, user_id: int, url: str, platform: str, title: str,
                        file_size_bytes: int, duration_sec: int, status: str,
                        error_msg: str = "", download_time_sec: float = 0.0):
        now_iso = datetime.now().isoformat()
        today_str = date.today().isoformat()

        with self.get_connection() as conn:
            # 1. Insert download record
            conn.execute("""
                INSERT INTO downloads 
                (user_id, url, platform, title, file_size_bytes, duration_sec, status, error_msg, download_time_sec, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (user_id, url, platform, title[:150], file_size_bytes, duration_sec,
                  status, error_msg[:250], download_time_sec, now_iso))

            # 2. Update user stats if success
            if status == "success":
                cur = conn.cursor()
                cur.execute("SELECT downloads_today, last_download_date FROM users WHERE user_id = ?", (user_id,))
                user_row = cur.fetchone()
                if user_row:
                    current_today = user_row["downloads_today"] if user_row["last_download_date"] == today_str else 0
                    conn.execute("""
                        UPDATE users
                        SET download_count = download_count + 1,
                            total_bytes = total_bytes + ?,
                            downloads_today = ?,
                            last_download_date = ?,
                            last_active = ?
                        WHERE user_id = ?
                    """, (file_size_bytes, current_today + 1, today_str, now_iso, user_id))

            conn.commit()

    def get_user_recent_downloads(self, user_id: int, limit: int = 5) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("""
                SELECT * FROM downloads 
                WHERE user_id = ? AND status = 'success'
                ORDER BY id DESC LIMIT ?
            """, (user_id, limit))
            return [dict(row) for row in cur.fetchall()]

    def check_user_limit(self, user_id: int) -> Tuple[bool, int, int]:
        """
        Check if user has reached daily limit.
        Returns: (can_download, current_today, daily_limit)
        """
        limit = self.get_daily_limit()
        if limit <= 0:
            return True, 0, 0  # Unlimited

        user = self.get_user(user_id)
        if not user:
            return True, 0, limit

        current_today = user["downloads_today"]
        can_download = current_today < limit
        return can_download, current_today, limit

    # ================= OVERALL STATS =================
    def get_dashboard_stats(self) -> Dict[str, Any]:
        today_start = date.today().isoformat() + "T00:00:00"

        with self.get_connection() as conn:
            cur = conn.cursor()

            # Total users
            cur.execute("SELECT COUNT(*) FROM users")
            total_users = cur.fetchone()[0]

            # Active users 24h
            cur.execute("SELECT COUNT(*) FROM users WHERE datetime(last_active) >= datetime('now', '-1 day')")
            active_24h = cur.fetchone()[0]

            # Total downloads
            cur.execute("SELECT COUNT(*) FROM downloads")
            total_downloads = cur.fetchone()[0]

            # Success & Failed downloads
            cur.execute("SELECT COUNT(*) FROM downloads WHERE status = 'success'")
            successful_downloads = cur.fetchone()[0]

            cur.execute("SELECT COUNT(*) FROM downloads WHERE status = 'failed'")
            failed_downloads = cur.fetchone()[0]

            # Today downloads
            cur.execute("SELECT COUNT(*) FROM downloads WHERE created_at >= ?", (today_start,))
            today_downloads = cur.fetchone()[0]

            # Today success
            cur.execute("SELECT COUNT(*) FROM downloads WHERE created_at >= ? AND status = 'success'", (today_start,))
            today_success = cur.fetchone()[0]

            # Total bandwidth processed (from successful downloads)
            cur.execute("SELECT COALESCE(SUM(file_size_bytes), 0) FROM downloads WHERE status = 'success'")
            total_bytes = cur.fetchone()[0]

            # Banned users count
            cur.execute("SELECT COUNT(*) FROM users WHERE is_banned = 1")
            banned_users = cur.fetchone()[0]

            # Platforms breakdown
            cur.execute("""
                SELECT platform, COUNT(*) as count 
                FROM downloads 
                WHERE status = 'success'
                GROUP BY platform 
                ORDER BY count DESC 
                LIMIT 10
            """)
            platform_stats = {row["platform"]: row["count"] for row in cur.fetchall()}

            return {
                "total_users": total_users,
                "active_24h": active_24h,
                "total_downloads": total_downloads,
                "successful_downloads": successful_downloads,
                "failed_downloads": failed_downloads,
                "today_downloads": today_downloads,
                "today_success": today_success,
                "total_bytes": total_bytes,
                "banned_users": banned_users,
                "platform_stats": platform_stats,
                "is_bot_active": self.is_bot_active(),
                "daily_limit": self.get_daily_limit()
            }

    # ================= BOT SETTINGS =================
    def get_setting(self, key: str, default: str = "") -> str:
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT value FROM settings WHERE key = ?", (key,))
            row = cur.fetchone()
            return row["value"] if row else default

    def set_setting(self, key: str, value: str):
        with self.get_connection() as conn:
            conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value))
            conn.commit()

    def is_bot_active(self) -> bool:
        return self.get_setting("is_bot_active", "true").lower() == "true"

    def set_bot_active(self, active: bool):
        self.set_setting("is_bot_active", "true" if active else "false")

    def get_daily_limit(self) -> int:
        try:
            return int(self.get_setting("daily_limit", "0"))
        except ValueError:
            return 0

    def set_daily_limit(self, limit: int):
        self.set_setting("daily_limit", str(max(0, limit)))

    # ================= CACHE SYSTEM =================
    def get_cached_file(self, url_hash: str) -> Optional[Dict[str, Any]]:
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT * FROM cache WHERE url_hash = ?", (url_hash,))
            row = cur.fetchone()
            return dict(row) if row else None

    def set_cached_file(self, url_hash: str, file_id: str, media_type: str = "video",
                        platform: str = "unknown", title: str = "",
                        file_size_bytes: int = 0, duration_sec: int = 0):
        now_iso = datetime.now().isoformat()
        with self.get_connection() as conn:
            conn.execute("""
                INSERT OR REPLACE INTO cache 
                (url_hash, file_id, media_type, platform, title, file_size_bytes, duration_sec, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (url_hash, file_id, media_type, platform, title[:150],
                  file_size_bytes, duration_sec, now_iso))
            conn.commit()

    def clear_cache(self) -> int:
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("DELETE FROM cache")
            count = cur.rowcount
            conn.commit()
            return count

    def get_cache_count(self) -> int:
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM cache")
            return cur.fetchone()[0]

    # ================= FACEBOOK / RSS MONITOR SYSTEM =================
    def add_monitor(self, user_id: int, chat_id: int, target_url: str, rss_url: str,
                    page_name: str = "", last_entry_id: str = "",
                    last_entry_title: str = "", last_entry_time: str = "") -> int:
        now_iso = datetime.now().isoformat()
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("""
                SELECT id FROM facebook_monitors 
                WHERE user_id = ? AND (rss_url = ? OR target_url = ?)
            """, (user_id, rss_url, target_url))
            row = cur.fetchone()
            if row:
                mon_id = row["id"]
                conn.execute("""
                    UPDATE facebook_monitors 
                    SET page_name = ?, last_entry_id = ?, last_entry_title = ?,
                        last_entry_time = ?, is_active = 1
                    WHERE id = ?
                """, (page_name, last_entry_id, last_entry_title, last_entry_time, mon_id))
            else:
                cur.execute("""
                    INSERT INTO facebook_monitors 
                    (user_id, chat_id, page_name, target_url, rss_url, last_entry_id, 
                     last_entry_title, last_entry_time, created_at, is_active)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                """, (user_id, chat_id, page_name, target_url, rss_url, last_entry_id,
                      last_entry_title, last_entry_time, now_iso))
                mon_id = cur.lastrowid
            conn.commit()
            return mon_id

    def get_active_monitors(self) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT * FROM facebook_monitors WHERE is_active = 1")
            return [dict(row) for row in cur.fetchall()]

    def get_user_monitors(self, user_id: int) -> List[Dict[str, Any]]:
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT * FROM facebook_monitors WHERE user_id = ? ORDER BY id DESC", (user_id,))
            return [dict(row) for row in cur.fetchall()]

    def get_monitor_by_id(self, monitor_id: int) -> Optional[Dict[str, Any]]:
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT * FROM facebook_monitors WHERE id = ?", (monitor_id,))
            row = cur.fetchone()
            return dict(row) if row else None

    def delete_monitor(self, monitor_id: int, user_id: int) -> bool:
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("DELETE FROM facebook_monitors WHERE id = ? AND user_id = ?", (monitor_id, user_id))
            affected = cur.rowcount > 0
            if affected:
                cur.execute("DELETE FROM monitor_history WHERE monitor_id = ?", (monitor_id,))
            conn.commit()
            return affected

    def toggle_monitor_status(self, monitor_id: int, user_id: int) -> Optional[int]:
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT is_active FROM facebook_monitors WHERE id = ? AND user_id = ?", (monitor_id, user_id))
            row = cur.fetchone()
            if not row:
                return None
            new_status = 0 if row["is_active"] == 1 else 1
            cur.execute("UPDATE facebook_monitors SET is_active = ? WHERE id = ?", (new_status, monitor_id))
            conn.commit()
            return new_status

    def update_monitor_check(self, monitor_id: int, last_entry_id: str = "",
                             last_entry_title: str = "", last_entry_time: str = "",
                             increment_sent: bool = False):
        now_iso = datetime.now().isoformat()
        with self.get_connection() as conn:
            if increment_sent:
                conn.execute("""
                    UPDATE facebook_monitors 
                    SET last_checked_at = ?, last_entry_id = ?, last_entry_title = ?,
                        last_entry_time = ?, total_sent = total_sent + 1
                    WHERE id = ?
                """, (now_iso, last_entry_id, last_entry_title, last_entry_time, monitor_id))
            else:
                conn.execute("""
                    UPDATE facebook_monitors 
                    SET last_checked_at = ?, last_entry_id = ?, last_entry_title = ?,
                        last_entry_time = ?
                    WHERE id = ?
                """, (now_iso, last_entry_id, last_entry_title, last_entry_time, monitor_id))
            conn.commit()

    def is_entry_sent(self, monitor_id: int, entry_id: str) -> bool:
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT 1 FROM monitor_history WHERE monitor_id = ? AND entry_id = ?", (monitor_id, entry_id))
            return cur.fetchone() is not None

    def record_sent_entry(self, monitor_id: int, entry_id: str, entry_url: str = "",
                          entry_title: str = "", media_type: str = "video"):
        now_iso = datetime.now().isoformat()
        with self.get_connection() as conn:
            conn.execute("""
                INSERT OR IGNORE INTO monitor_history 
                (monitor_id, entry_id, entry_url, entry_title, media_type, sent_at)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (monitor_id, entry_id, entry_url, entry_title[:150], media_type, now_iso))
            conn.commit()

    # ================= FEATURE MANAGEMENT =================
    def get_feature_status(self, feature_key: str) -> str:
        """Returns 'active', 'paused', or 'locked' (default 'active')"""
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT status FROM feature_status WHERE feature_key = ?", (feature_key,))
            row = cur.fetchone()
            return row["status"] if row else "active"

    def set_feature_status(self, feature_key: str, status: str) -> bool:
        """Update status of a feature: 'active', 'paused', 'locked'"""
        valid_statuses = {"active", "paused", "locked"}
        if status not in valid_statuses:
            return False
        now_iso = datetime.now().isoformat()
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO feature_status (feature_key, name, status, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(feature_key) DO UPDATE SET status = excluded.status, updated_at = excluded.updated_at
            """, (feature_key, feature_key, status, now_iso))
            conn.commit()
            return True

    def get_all_features(self) -> List[Dict[str, Any]]:
        """List all managed features with their names and status"""
        default_defs = [
            ("ai_chat", "🤖 Trợ lý AI (/gpt)"),
            ("video_download", "📹 Tải Video đa nền tảng"),
            ("fb_monitor", "📡 Theo dõi Facebook (/theodoi)"),
            ("tiktok_tool", "🎵 Tra cứu TikTok (/t)")
        ]
        features = []
        with self.get_connection() as conn:
            cur = conn.cursor()
            for key, default_name in default_defs:
                cur.execute("SELECT * FROM feature_status WHERE feature_key = ?", (key,))
                row = cur.fetchone()
                if row:
                    features.append({
                        "key": row["feature_key"],
                        "name": row["name"],
                        "status": row["status"],
                        "updated_at": row["updated_at"]
                    })
                else:
                    now_iso = datetime.now().isoformat()
                    cur.execute("""
                        INSERT OR IGNORE INTO feature_status (feature_key, name, status, updated_at)
                        VALUES (?, ?, 'active', ?)
                    """, (key, default_name, now_iso))
                    conn.commit()
                    features.append({
                        "key": key,
                        "name": default_name,
                        "status": "active",
                        "updated_at": now_iso
                    })
        return features

    def check_feature_access(self, feature_key: str, user_id: int) -> Tuple[bool, str]:
        """
        Check if user can use this feature.
        Admins can always access.
        Returns: (can_access: bool, message: str)
        """
        from config import ADMIN_IDS
        if user_id in ADMIN_IDS:
            return True, ""

        status = self.get_feature_status(feature_key)
        feature_names = {
            "ai_chat": "Chat với AI (/gpt)",
            "video_download": "Tải video",
            "fb_monitor": "Theo dõi Fanpage (/theodoi)",
            "tiktok_tool": "Tra cứu TikTok (/t)"
        }
        f_name = feature_names.get(feature_key, "Chức năng này")

        if status == "paused":
            return False, (
                f"⏸ <b>CHỨC NĂNG ĐANG TẠM KHÓA!</b>\n\n"
                f"Chức năng <b>{f_name}</b> hiện đang được tạm dừng để bảo trì và nâng cấp máy chủ.\n"
                f"Vui lòng quay lại thử lại sau ít phút!"
            )
        elif status == "locked":
            return False, (
                f"🚫 <b>CHỨC NĂNG ĐÃ BỊ KHÓA!</b>\n\n"
                f"Chức năng <b>{f_name}</b> hiện đang bị vô hiệu hóa bởi Quản trị viên hệ thống."
            )
        return True, ""

    def clear_feature_data(self, feature_key: str) -> Dict[str, Any]:
        """Clear/reset data associated with a feature"""
        if feature_key == "ai_chat":
            count = self.clear_all_ai_history()
            return {"success": True, "message": f"Đã xóa toàn bộ {count} tin nhắn lịch sử AI Chat!"}
        elif feature_key == "video_download":
            count = self.clear_cache()
            return {"success": True, "message": f"Đã xóa {count} video trong bộ nhớ đệm Cache!"}
        elif feature_key == "fb_monitor":
            with self.get_connection() as conn:
                cur = conn.cursor()
                cur.execute("DELETE FROM monitor_history")
                count = cur.rowcount
                conn.commit()
            return {"success": True, "message": f"Đã xóa {count} bản ghi lịch sử bài đăng theo dõi!"}
        elif feature_key == "tiktok_tool":
            return {"success": True, "message": "Chức năng tra cứu TikTok không lưu cache nặng cần xóa."}
        return {"success": False, "message": "Không tìm thấy chức năng phù hợp!"}

    # ================= AI CHAT HISTORY =================
    def add_ai_chat_message(self, user_id: int, role: str, content: str):
        now_iso = datetime.now().isoformat()
        with self.get_connection() as conn:
            conn.execute("""
                INSERT INTO ai_chat_history (user_id, role, content, created_at)
                VALUES (?, ?, ?, ?)
            """, (user_id, role, content, now_iso))
            conn.commit()

    def get_ai_chat_history(self, user_id: int, limit: int = 6) -> List[Dict[str, str]]:
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("""
                SELECT role, content FROM ai_chat_history
                WHERE user_id = ?
                ORDER BY id DESC LIMIT ?
            """, (user_id, limit))
            rows = cur.fetchall()
            return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]

    def clear_user_ai_history(self, user_id: int) -> int:
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("DELETE FROM ai_chat_history WHERE user_id = ?", (user_id,))
            count = cur.rowcount
            conn.commit()
            return count

    def clear_all_ai_history(self) -> int:
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("DELETE FROM ai_chat_history")
            count = cur.rowcount
            conn.commit()
            return count

    def get_ai_chat_stats(self) -> Dict[str, Any]:
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) AS total_msgs, COUNT(DISTINCT user_id) AS total_users FROM ai_chat_history")
            row = cur.fetchone()
            return {
                "total_messages": row["total_msgs"] if row else 0,
                "total_users": row["total_users"] if row else 0
            }



# Global instance
db = Database()
