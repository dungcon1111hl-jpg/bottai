"""
Ultra-fast Multi-Platform Video Downloader
Integrates TikWM API for TikTok (watermark-free), curl_cffi direct extractor for Facebook,
plus yt-dlp + FFmpeg for YouTube, Instagram, Twitter, Douyin, etc.
"""

import os
import re
import json
import time
import shutil
import uuid
import logging
import asyncio
import subprocess
from pathlib import Path
from typing import Optional, Dict, Any, Tuple
from concurrent.futures import ThreadPoolExecutor

import requests
import yt_dlp
from bs4 import BeautifulSoup

try:
    from curl_cffi import requests as c_requests
except ImportError:
    c_requests = None

from config import (
    DOWNLOAD_DIR, MAX_FILE_SIZE, COMPRESS_THRESHOLD,
    MAX_DURATION, DOWNLOAD_TIMEOUT, MAX_CONCURRENT_DOWNLOADS,
    PLATFORM_PATTERNS
)

logger = logging.getLogger(__name__)

# Dedicated thread pool for concurrent downloads
thread_pool = ThreadPoolExecutor(max_workers=MAX_CONCURRENT_DOWNLOADS)


def clean_ansi(text: str) -> str:
    """Removes ANSI escape codes from error strings"""
    if not text:
        return ""
    clean = re.sub(r'\x1b\[[0-9;]*[a-zA-Z]', '', text)
    clean = re.sub(r'[\r\n]+', ' ', clean).strip()
    return clean


def extract_url(text: str) -> Optional[str]:
    """Extract first valid HTTP/HTTPS URL from text"""
    if not text:
        return None
    url_pattern = r'https?://[^\s<>"{}|\\^`\[\]]+'
    match = re.search(url_pattern, text.strip())
    if match:
        url = match.group(0).rstrip('.,;:!?)')
        return url
    return None


def detect_platform(url: str) -> str:
    """Identify video platform from URL"""
    for platform, patterns in PLATFORM_PATTERNS.items():
        for pattern in patterns:
            if re.search(pattern, url, re.IGNORECASE):
                return platform
    return "unknown"


class VideoDownloader:
    @staticmethod
    def get_video_metadata(video_path: Path) -> Tuple[int, int, int]:
        """
        Use ffprobe to extract (duration, width, height)
        Returns: (duration_sec, width, height)
        """
        duration = 0
        width = 0
        height = 0
        try:
            cmd = [
                "ffprobe", "-v", "quiet",
                "-print_format", "json",
                "-show_format", "-show_streams",
                str(video_path)
            ]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
            if res.returncode == 0:
                data = json.loads(res.stdout)
                # Duration
                if "format" in data and "duration" in data["format"]:
                    duration = int(float(data["format"]["duration"]))
                # Width & Height from first video stream
                for stream in data.get("streams", []):
                    if stream.get("codec_type") == "video":
                        width = stream.get("width", 0)
                        height = stream.get("height", 0)
                        if not duration and "duration" in stream:
                            duration = int(float(stream["duration"]))
                        break
        except Exception as e:
            logger.debug(f"ffprobe extraction skipped/failed: {e}")

        # Fallback to ffmpeg -i if ffprobe is missing or incomplete
        if width == 0 or height == 0 or duration == 0:
            try:
                cmd_ffmpeg = ["ffmpeg", "-i", str(video_path)]
                res_ffmpeg = subprocess.run(cmd_ffmpeg, capture_output=True, text=True, timeout=10)
                stderr = res_ffmpeg.stderr or ""
                dur_match = re.search(r'Duration:\s*(\d+):(\d+):(\d+\.?\d*)', stderr)
                if dur_match and not duration:
                    h, m, s = dur_match.groups()
                    duration = int(int(h) * 3600 + int(m) * 60 + float(s))
                dim_match = re.search(r'Stream #.*Video:.*?\b(\d{2,5})x(\d{2,5})\b', stderr)
                if dim_match:
                    width = int(dim_match.group(1))
                    height = int(dim_match.group(2))
            except Exception as fe:
                logger.debug(f"ffmpeg fallback metadata extraction failed: {fe}")

        return duration, width, height

    @staticmethod
    def generate_thumbnail(video_path: Path, output_thumb: Path) -> Optional[Path]:
        """Generate thumbnail from video using FFmpeg"""
        try:
            cmd = [
                "ffmpeg", "-y",
                "-ss", "00:00:01",
                "-i", str(video_path),
                "-vframes", "1",
                "-q:v", "2",
                str(output_thumb)
            ]
            res = subprocess.run(cmd, capture_output=True, timeout=15)
            if res.returncode == 0 and output_thumb.exists() and output_thumb.stat().st_size > 0:
                return output_thumb
        except Exception as e:
            logger.warning(f"Thumbnail generation failed: {e}")
        return None

    @staticmethod
    def compress_video(input_path: Path, output_path: Path) -> Optional[Path]:
        """Compress video using FFmpeg to reduce file size under Telegram limit"""
        try:
            cmd = [
                "ffmpeg", "-y",
                "-i", str(input_path),
                "-vcodec", "libx264",
                "-crf", "26",
                "-preset", "veryfast",
                "-vf", "scale='min(1080,iw)':-2",
                "-acodec", "aac",
                "-b:a", "128k",
                "-movflags", "+faststart",
                str(output_path)
            ]
            res = subprocess.run(cmd, capture_output=True, timeout=90)
            if res.returncode == 0 and output_path.exists() and output_path.stat().st_size > 0:
                return output_path
        except Exception as e:
            logger.warning(f"Video compression failed: {e}")
        return None

    @staticmethod
    def ensure_mp4_faststart(input_path: Path, output_path: Path) -> Path:
        """Remux/faststart video into Telegram-compatible MP4 container"""
        if input_path.suffix.lower() == ".mp4":
            return input_path
        try:
            cmd = [
                "ffmpeg", "-y",
                "-i", str(input_path),
                "-c", "copy",
                "-movflags", "+faststart",
                str(output_path)
            ]
            res = subprocess.run(cmd, capture_output=True, timeout=30)
            if res.returncode == 0 and output_path.exists() and output_path.stat().st_size > 0:
                return output_path
        except Exception as e:
            logger.warning(f"Remux to MP4 failed: {e}")
        return input_path

    @staticmethod
    def download_tiktok_tikwm(url: str, output_dir: Path) -> Optional[Dict[str, Any]]:
        """
        Fast no-watermark TikTok download using TikWM API
        """
        try:
            api_url = "https://www.tikwm.com/api/"
            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Accept": "application/json",
            }
            resp = requests.post(api_url, data={"url": url}, headers=headers, timeout=15)
            if resp.status_code != 200:
                return None
            data = resp.json()
            if data.get("code") != 0 or not data.get("data"):
                return None

            v_data = data["data"]
            video_url = v_data.get("play") or v_data.get("wmplay")
            if not video_url:
                return None

            title = v_data.get("title", "TikTok Video") or "TikTok Video"
            author = v_data.get("author", {}).get("nickname") or v_data.get("author", {}).get("unique_id", "")
            duration = v_data.get("duration", 0)

            # Stream download the video file
            output_file = output_dir / "tiktok_video.mp4"
            v_resp = requests.get(video_url, headers=headers, stream=True, timeout=120)
            if v_resp.status_code != 200:
                return None

            total_size = 0
            with open(output_file, "wb") as f:
                for chunk in v_resp.iter_content(chunk_size=1024 * 512):
                    if chunk:
                        f.write(chunk)
                        total_size += len(chunk)

            if total_size == 0 or not output_file.exists():
                return None

            # Check file size & compress if needed
            if total_size > MAX_FILE_SIZE:
                if total_size <= COMPRESS_THRESHOLD:
                    comp_path = output_dir / "compressed_tiktok.mp4"
                    compressed = VideoDownloader.compress_video(output_file, comp_path)
                    if compressed and compressed.stat().st_size <= MAX_FILE_SIZE:
                        output_file = compressed
                        total_size = output_file.stat().st_size
                if total_size > MAX_FILE_SIZE:
                    return {
                        "file_path": str(output_file),
                        "file_size": total_size,
                        "error": f"FILE_TOO_LARGE:{total_size}"
                    }

            # Thumbnail from cover
            thumb_path = None
            cover_url = v_data.get("cover") or v_data.get("origin_cover")
            if cover_url:
                try:
                    c_resp = requests.get(cover_url, headers=headers, timeout=10)
                    if c_resp.status_code == 200:
                        t_file = output_dir / "thumbnail.jpg"
                        with open(t_file, "wb") as tf:
                            tf.write(c_resp.content)
                        if t_file.exists() and t_file.stat().st_size > 0:
                            thumb_path = t_file
                except Exception:
                    pass

            # Metadata probe
            probe_dur, width, height = VideoDownloader.get_video_metadata(output_file)
            if not duration:
                duration = probe_dur

            return {
                "file_path": str(output_file),
                "direct_url": video_url,
                "title": title[:100],
                "author": author,
                "duration": duration,
                "width": width,
                "height": height,
                "file_size": total_size,
                "thumbnail_path": str(thumb_path) if thumb_path else None
            }
        except Exception as e:
            logger.info(f"TikWM download skipped/failed: {e}")
            return None

    @staticmethod
    def download_facebook_fast(url: str, output_dir: Path) -> Optional[Dict[str, Any]]:
        """
        Ultra-fast direct Facebook video downloader using browser impersonation (curl_cffi).
        Bypasses Facebook login walls, redirects, and 400/404 errors on share/p/, share/v/, share/r/, reels, posts.
        Extracts both HD and SD URLs for ultra-fast Telegram direct delivery.
        """
        import html as html_lib
        try:
            desktop_headers = {
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
                "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
                "Sec-Fetch-Site": "none",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-User": "?1",
                "Sec-Fetch-Dest": "document",
            }
            mobile_headers = {
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
                "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1",
            }

            def _clean(u_raw):
                if not u_raw:
                    return None
                u_clean = u_raw.replace(r"\/", "/").replace(r"\u0025", "%")
                try:
                    u_clean = u_clean.encode().decode("unicode_escape", errors="ignore")
                except Exception:
                    pass
                return u_clean

            def _find_streams(page_html: str):
                if not page_html:
                    return None, None
                hd_pats = [
                    r'"browser_native_hd_url":\s*"([^"]+)"',
                    r'"playable_url_quality_hd":\s*"([^"]+)"',
                    r'"hd_src":\s*"([^"]+)"',
                    r'hd_src:\s*"([^"]+)"',
                    r'"hd_src_no_ratelimit":\s*"([^"]+)"',
                ]
                sd_pats = [
                    r'"browser_native_sd_url":\s*"([^"]+)"',
                    r'"playable_url":\s*"([^"]+)"',
                    r'"sd_src":\s*"([^"]+)"',
                    r'sd_src:\s*"([^"]+)"',
                    r'"sd_src_no_ratelimit":\s*"([^"]+)"',
                    r'"playback_url":\s*"([^"]+)"',
                    r'"progressive_download_url":\s*"([^"]+)"',
                ]
                hd_raw = None
                for pat in hd_pats:
                    m = re.findall(pat, page_html)
                    if m:
                        hd_raw = m[0]
                        break

                sd_raw = None
                for pat in sd_pats:
                    m = re.findall(pat, page_html)
                    if m:
                        sd_raw = m[0]
                        break

                if not hd_raw and not sd_raw:
                    fbcdn_mp4s = re.findall(r'https?:[a-zA-Z0-9_.\-\\/~%?&=+#]+\.mp4[a-zA-Z0-9_.\-\\/~%?&=+#]*', page_html)
                    valid_fbcdn = [
                        u for u in fbcdn_mp4s
                        if not any(k in u.lower() for k in ["_audio_", "dashinit", "preview", "thumbnail"])
                    ]
                    if valid_fbcdn:
                        sd_raw = valid_fbcdn[0]

                return _clean(hd_raw), _clean(sd_raw)

            html = ""
            hd_url = None
            sd_url = None

            # Attempt 1: Direct curl_cffi with desktop impersonation
            if c_requests:
                try:
                    r = c_requests.get(url, impersonate="chrome120", headers=desktop_headers, allow_redirects=True, timeout=30)
                    if r.status_code == 200:
                        html = r.text
                        hd_url, sd_url = _find_streams(html)
                except Exception as ce:
                    logger.debug(f"curl_cffi FB direct attempt warning: {ce}")

            # Attempt 2: If no streams found, probe canonical URL via facebookexternalhit
            canonical_url = None
            meta_title = None
            meta_desc = None
            if not hd_url and not sd_url:
                try:
                    r_meta = requests.get(
                        url,
                        headers={"User-Agent": "facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)"},
                        timeout=15,
                        allow_redirects=True
                    )
                    if r_meta.status_code == 200:
                        meta_html = r_meta.text
                        soup_meta = BeautifulSoup(meta_html, "html.parser")
                        og_url_tag = soup_meta.find("meta", property="og:url")
                        if og_url_tag and og_url_tag.get("content"):
                            canonical_url = og_url_tag["content"]

                        og_t = soup_meta.find("meta", property="og:title")
                        if og_t and og_t.get("content"):
                            meta_title = og_t["content"]
                        og_d = soup_meta.find("meta", property="og:description")
                        if og_d and og_d.get("content"):
                            meta_desc = og_d["content"]

                        if not html:
                            html = meta_html

                        if canonical_url and canonical_url != url and c_requests:
                            r_c = c_requests.get(canonical_url, impersonate="chrome120", headers=desktop_headers, allow_redirects=True, timeout=25)
                            if r_c.status_code == 200:
                                html = r_c.text
                                hd_url, sd_url = _find_streams(html)
                except Exception as e_meta:
                    logger.debug(f"Facebook canonical probe skipped: {e_meta}")

            # Attempt 3: Mobile Facebook URL fallback
            if not hd_url and not sd_url and c_requests:
                try:
                    m_url = (canonical_url or url).replace("www.facebook.com", "m.facebook.com").replace("facebook.com", "m.facebook.com")
                    r_m = c_requests.get(m_url, impersonate="chrome120", headers=mobile_headers, allow_redirects=True, timeout=25)
                    if r_m.status_code == 200:
                        hd_url, sd_url = _find_streams(r_m.text)
                        if hd_url or sd_url:
                            html = r_m.text
                except Exception as e_m:
                    logger.debug(f"Facebook mobile fallback skipped: {e_m}")

            # Attempt 4: Standard requests if curl_cffi was not available or gave empty html
            if not hd_url and not sd_url and not html:
                try:
                    r_std = requests.get(
                        url,
                        headers={"User-Agent": "facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)"},
                        timeout=25
                    )
                    if r_std.status_code == 200:
                        html = r_std.text
                        hd_url, sd_url = _find_streams(html)
                except Exception:
                    pass

            if not hd_url and not sd_url:
                return None

            # Probe file sizes via HEAD requests (Telegram direct URL limit is 20MB)
            hd_size = None
            if hd_url:
                try:
                    h_hd = requests.head(hd_url, headers={"User-Agent": "Mozilla/5.0"}, timeout=5)
                    if h_hd.status_code == 200 and h_hd.headers.get("content-length"):
                        hd_size = int(h_hd.headers["content-length"])
                except Exception:
                    pass

            sd_size = None
            if sd_url:
                try:
                    h_sd = requests.head(sd_url, headers={"User-Agent": "Mozilla/5.0"}, timeout=5)
                    if h_sd.status_code == 200 and h_sd.headers.get("content-length"):
                        sd_size = int(h_sd.headers["content-length"])
                except Exception:
                    pass

            # Determine best direct URL for Telegram instant send (<= 20MB)
            direct_url = None
            fallback_direct_url = None

            if hd_url and hd_size and hd_size <= 20 * 1024 * 1024:
                direct_url = hd_url
                if sd_url:
                    fallback_direct_url = sd_url
            elif sd_url and sd_size and sd_size <= 20 * 1024 * 1024:
                direct_url = sd_url
                if hd_url and (not hd_size or hd_size <= MAX_FILE_SIZE):
                    fallback_direct_url = hd_url
            else:
                direct_url = hd_url or sd_url
                if hd_url and sd_url:
                    fallback_direct_url = sd_url

            # Determine download target for local fallback
            if hd_url and hd_size and hd_size > MAX_FILE_SIZE and sd_url:
                download_target = sd_url
            else:
                download_target = hd_url or sd_url

            # Extract title & author
            title = meta_desc or meta_title or "Facebook Video"
            author = meta_title or ""
            if html:
                soup = BeautifulSoup(html, "html.parser")
                og_desc = soup.find("meta", property="og:description")
                og_title = soup.find("meta", property="og:title")
                if og_desc and og_desc.get("content"):
                    title = og_desc["content"]
                elif og_title and og_title.get("content"):
                    title = og_title["content"]
                elif soup.title and "Facebook" not in soup.title.text:
                    title = soup.title.text

                if og_title and og_title.get("content"):
                    author = og_title["content"]

            title = html_lib.unescape(title).strip()
            author = html_lib.unescape(author).strip()

            # Stream download the video file for local fallback
            output_file = output_dir / "fb_video.mp4"
            dl_headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                "Referer": "https://www.facebook.com/",
            }
            v_resp = requests.get(download_target, headers=dl_headers, stream=True, timeout=120)
            if v_resp.status_code != 200 and sd_url and download_target != sd_url:
                download_target = sd_url
                v_resp = requests.get(sd_url, headers=dl_headers, stream=True, timeout=120)

            if v_resp.status_code != 200:
                return None

            total_size = 0
            with open(output_file, "wb") as f:
                for chunk in v_resp.iter_content(chunk_size=1024 * 512):
                    if chunk:
                        f.write(chunk)
                        total_size += len(chunk)

            if total_size == 0 or not output_file.exists():
                return None

            # Check file size & compress if needed
            if total_size > MAX_FILE_SIZE:
                if total_size <= COMPRESS_THRESHOLD:
                    comp_path = output_dir / "compressed_fb_video.mp4"
                    compressed = VideoDownloader.compress_video(output_file, comp_path)
                    if compressed and compressed.stat().st_size <= MAX_FILE_SIZE:
                        output_file = compressed
                        total_size = output_file.stat().st_size

                # If still over 50MB and we downloaded HD, try SD if available
                if total_size > MAX_FILE_SIZE and sd_url and download_target != sd_url:
                    v_sd = requests.get(sd_url, headers=dl_headers, stream=True, timeout=120)
                    if v_sd.status_code == 200:
                        sd_file = output_dir / "fb_video_sd.mp4"
                        sd_size_val = 0
                        with open(sd_file, "wb") as sf:
                            for chunk in v_sd.iter_content(1024 * 512):
                                sf.write(chunk)
                                sd_size_val += len(chunk)
                        if sd_file.exists() and sd_size_val <= MAX_FILE_SIZE:
                            output_file = sd_file
                            total_size = sd_size_val

                if total_size > MAX_FILE_SIZE:
                    return {
                        "file_path": str(output_file),
                        "file_size": total_size,
                        "error": f"FILE_TOO_LARGE:{total_size}"
                    }

            # Metadata probe
            duration, width, height = VideoDownloader.get_video_metadata(output_file)

            # Generate video thumbnail
            thumb_path = output_dir / "thumb.jpg"
            if VideoDownloader.generate_thumbnail(output_file, thumb_path):
                thumbnail_path_str = str(thumb_path)
            else:
                thumbnail_path_str = None

            return {
                "file_path": str(output_file),
                "direct_url": direct_url,
                "fallback_direct_url": fallback_direct_url,
                "title": title[:100],
                "author": author[:50],
                "duration": duration,
                "width": width,
                "height": height,
                "file_size": total_size,
                "thumbnail_path": thumbnail_path_str
            }
        except Exception as e:
            logger.info(f"Facebook fast download skipped/failed: {e}")
            return None

    @staticmethod
    def download_pinterest(url: str, output_dir: Path) -> Optional[Dict[str, Any]]:
        """
        Specialized Pinterest downloader for both high-resolution images and videos.
        Supports pin.it shortlinks, carousel albums, original resolution photos, and MP4 videos.
        """
        try:
            clean_url = url.strip()
            headers = {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0.0.0 Safari/537.36"
                ),
                "X-Pinterest-PWS-Handler": "www/[username].js",
                "Accept": "application/json, text/javascript, */*, q=0.01",
            }

            # 1. Resolve shortlink if pin.it
            if "pin.it" in clean_url:
                try:
                    r_head = requests.head(clean_url, headers=headers, allow_redirects=True, timeout=10)
                    clean_url = r_head.url
                except Exception:
                    try:
                        r_get = requests.get(clean_url, headers=headers, allow_redirects=True, timeout=10)
                        clean_url = r_get.url
                    except Exception:
                        pass

            # 2. Extract numeric pin ID
            pin_id = None
            m = re.search(r"/pin/(?:[\w-]+--)?(\d+)", clean_url)
            if m:
                pin_id = m.group(1)

            data = None
            # 3. Call Pinterest PinResource API
            if pin_id:
                query_data = json.dumps({"options": {"field_set_key": "unauth_react_main_pin", "id": pin_id}})
                api_url = "https://www.pinterest.com/resource/PinResource/get/"
                try:
                    resp = requests.get(api_url, params={"data": query_data}, headers=headers, timeout=12)
                    if resp.status_code == 200:
                        data = resp.json().get("resource_response", {}).get("data")
                except Exception as e_api:
                    logger.info(f"Pinterest PinResource API call error: {e_api}")

            # 4. Fallback: Parse HTML if API didn't return data
            html_text = ""
            if not data:
                try:
                    r_html = requests.get(clean_url, headers=headers, timeout=12)
                    if r_html.status_code == 200:
                        html_text = r_html.text
                        pws_match = re.search(r'<script id="__PWS_DATA__"[^>]*>(.*?)</script>', html_text, re.DOTALL)
                        if pws_match:
                            pws_json = json.loads(pws_match.group(1))
                            pins_dict = pws_json.get("props", {}).get("initialReduxState", {}).get("pins", {})
                            if pin_id and pin_id in pins_dict:
                                data = pins_dict[pin_id]
                except Exception as e_html:
                    logger.info(f"Pinterest HTML fallback error: {e_html}")

            # 5. Extract metadata and media
            title = ""
            author = ""
            if data:
                title = data.get("title") or data.get("grid_title") or ""
                pinner = data.get("pinner", {})
                author = pinner.get("full_name") or pinner.get("username") or ""

            if not title and html_text:
                soup = BeautifulSoup(html_text, "html.parser")
                og_title = soup.find("meta", property="og:title")
                if og_title:
                    title = og_title.get("content", "")
            if not title:
                title = "Pinterest Pin"

            # Check if this pin is a VIDEO
            is_video = False
            video_url = None
            duration = 0
            width = 0
            height = 0

            if data:
                is_video = bool(data.get("is_video"))
                video_obj = data.get("videos") or {}
                video_list = video_obj.get("video_list") or {}

                # Check story_pin_data for video
                if not video_list and data.get("story_pin_data"):
                    pages = data["story_pin_data"].get("pages", [])
                    for page in pages:
                        blocks = page.get("blocks", [])
                        for b in blocks:
                            if b.get("video") and b["video"].get("video_list"):
                                video_list = b["video"]["video_list"]
                                is_video = True
                                break

                if video_list:
                    is_video = True
                    best_v = None
                    max_h = 0
                    for k, v in video_list.items():
                        v_u = v.get("url")
                        if v_u and ".mp4" in v_u:
                            h = v.get("height") or 0
                            if h >= max_h:
                                max_h = h
                                best_v = v
                    if not best_v and video_list:
                        best_v = list(video_list.values())[0]

                    if best_v:
                        video_url = best_v.get("url")
                        duration = int(best_v.get("duration", 0) / 1000) if best_v.get("duration") else 0
                        width = best_v.get("width") or 0
                        height = best_v.get("height") or 0

            # If HTML fallback for video
            if not video_url and html_text:
                soup = BeautifulSoup(html_text, "html.parser")
                og_vid = soup.find("meta", property=lambda x: x and "og:video" in x)
                if og_vid and og_vid.get("content"):
                    video_url = og_vid["content"]
                    is_video = True

            # Resolve direct MP4 from HLS/m3u8 if applicable
            direct_mp4 = None
            if video_url:
                if ".mp4" in video_url.lower() and ".m3u8" not in video_url.lower():
                    direct_mp4 = video_url
                elif ".m3u8" in video_url.lower() or "/hls/" in video_url.lower():
                    # Pinterest stores high-res MP4 at matching path hashes
                    candidates = [
                        video_url.replace("/hls/", "/720p/").replace(".m3u8", ".mp4"),
                        video_url.replace("/iht/hls/", "/iht/720p/").replace(".m3u8", ".mp4"),
                        video_url.replace("/iht/hls/", "/mc/720p/").replace(".m3u8", ".mp4"),
                        video_url.replace("/hls/", "/exp7/").replace(".m3u8", ".mp4"),
                    ]
                    for cand in candidates:
                        try:
                            r_cand = requests.head(cand, headers=headers, timeout=5)
                            if r_cand.status_code == 200:
                                direct_mp4 = cand
                                break
                        except Exception:
                            pass

            # ================= CASE A: VIDEO PIN =================
            if is_video and video_url:
                output_file = output_dir / "pinterest_video.mp4"
                downloaded_ok = False

                # 1. Tải trực tiếp file MP4 nếu có
                target_dl_url = direct_mp4 or (video_url if ".mp4" in video_url.lower() and ".m3u8" not in video_url.lower() else None)
                if target_dl_url:
                    try:
                        v_resp = requests.get(target_dl_url, stream=True, timeout=120)
                        if v_resp.status_code == 200:
                            total_size = 0
                            with open(output_file, "wb") as vf:
                                for chunk in v_resp.iter_content(chunk_size=1024 * 512):
                                    if chunk:
                                        vf.write(chunk)
                                        total_size += len(chunk)
                            if output_file.exists() and total_size > 10000:
                                downloaded_ok = True
                    except Exception as e_dl:
                        logger.info(f"Pinterest direct MP4 download failed ({e_dl}), falling back to FFmpeg...")

                # 2. Nếu chưa tải được hoặc nguồn là m3u8, dùng FFmpeg tải và ghép trực tiếp
                if not downloaded_ok and (".m3u8" in video_url.lower() or not output_file.exists() or output_file.stat().st_size <= 10000):
                    try:
                        cmd = [
                            "ffmpeg", "-y",
                            "-i", video_url,
                            "-c", "copy",
                            "-movflags", "+faststart",
                            str(output_file)
                        ]
                        res = subprocess.run(cmd, capture_output=True, timeout=120)
                        if res.returncode == 0 and output_file.exists() and output_file.stat().st_size > 10000:
                            downloaded_ok = True
                    except Exception as e_ff:
                        logger.warning(f"Pinterest FFmpeg m3u8 download error: {e_ff}")

                # 3. Đảm bảo file video thực sự hợp lệ (> 10KB)
                if downloaded_ok and output_file.exists() and output_file.stat().st_size > 10000:
                    total_size = output_file.stat().st_size
                    p_dur, p_w, p_h = VideoDownloader.get_video_metadata(output_file)
                    if p_dur: duration = p_dur
                    if p_w: width = p_w
                    if p_h: height = p_h

                    thumb_path = output_dir / "thumb.jpg"
                    if VideoDownloader.generate_thumbnail(output_file, thumb_path):
                        thumb_str = str(thumb_path)
                    else:
                        thumb_str = None

                    # Chỉ gán direct_url nếu là file MP4 hợp lệ cho Telegram
                    safe_direct_url = direct_mp4 if (direct_mp4 and ".mp4" in direct_mp4) else None

                    return {
                        "media_type": "video",
                        "file_path": str(output_file),
                        "direct_url": safe_direct_url,
                        "title": title[:100],
                        "author": author[:50],
                        "duration": duration,
                        "width": width,
                        "height": height,
                        "file_size": total_size,
                        "thumbnail_path": thumb_str
                    }

            # ================= CASE B: IMAGE PIN / CAROUSEL =================
            image_urls = []
            if data and data.get("story_pin_data"):
                pages = data["story_pin_data"].get("pages", [])
                for page in pages:
                    blocks = page.get("blocks", [])
                    for b in blocks:
                        img = b.get("image")
                        if img and img.get("images"):
                            u = img["images"].get("orig", {}).get("url") or img["images"].get("736x", {}).get("url")
                            if u and u not in image_urls:
                                image_urls.append(u)

            if not image_urls and data and data.get("images"):
                images = data["images"]
                best_img = images.get("orig", {}).get("url") or images.get("736x", {}).get("url") or images.get("564x", {}).get("url")
                if best_img:
                    image_urls.append(best_img)

            if not image_urls and html_text:
                soup = BeautifulSoup(html_text, "html.parser")
                og_img = soup.find("meta", property="og:image")
                if og_img and og_img.get("content"):
                    c_img = og_img["content"]
                    c_img_orig = re.sub(r"/(?:736|564|474|236)x/", "/originals/", c_img)
                    image_urls.append(c_img_orig)

            if not image_urls:
                return None

            primary_img_url = image_urls[0]
            ext = ".jpg"
            if ".png" in primary_img_url.lower(): ext = ".png"
            elif ".gif" in primary_img_url.lower(): ext = ".gif"
            elif ".webp" in primary_img_url.lower(): ext = ".webp"

            output_file = output_dir / f"pinterest_image{ext}"
            img_resp = requests.get(primary_img_url, timeout=30)
            if img_resp.status_code != 200:
                if "/originals/" in primary_img_url:
                    fallback_u = primary_img_url.replace("/originals/", "/736x/")
                    img_resp = requests.get(fallback_u, timeout=30)
                    if img_resp.status_code == 200:
                        primary_img_url = fallback_u

            if img_resp.status_code != 200:
                return None

            with open(output_file, "wb") as f:
                f.write(img_resp.content)

            file_size = output_file.stat().st_size
            return {
                "media_type": "image",
                "file_path": str(output_file),
                "image_urls": image_urls,
                "direct_url": primary_img_url,
                "title": title[:100],
                "author": author[:50],
                "duration": 0,
                "width": 0,
                "height": 0,
                "file_size": file_size,
                "thumbnail_path": None
            }

        except Exception as e:
            logger.info(f"Pinterest downloader error for {url}: {e}")
            return None

    @classmethod
    def download_threads(cls, url: str, output_dir: Path) -> Optional[Dict[str, Any]]:
        """
        Specialized extractor for Threads (threads.net / threads.com).
        Supports:
          - Video posts: high-resolution MP4 stream download + thumbnail + metadata.
          - Single image & Carousel albums (multi-photo).
        """
        try:
            output_dir.mkdir(parents=True, exist_ok=True)
            slug_match = re.search(r"/(?:post|t|share/post|share/t|share)/([a-zA-Z0-9_-]+)", url)
            target_slug = slug_match.group(1) if slug_match else None

            # Fallback: if not matched directly, follow redirect in case of short links
            if not target_slug:
                try:
                    s_check = c_requests.Session(impersonate="chrome120") if c_requests else requests.Session()
                    r_check = s_check.get(url, timeout=10, allow_redirects=True)
                    if r_check.url and r_check.url != url:
                        m_check = re.search(r"/(?:post|t|share/post|share/t|share)/([a-zA-Z0-9_-]+)", r_check.url)
                        if m_check:
                            target_slug = m_check.group(1)
                except Exception:
                    pass

            if not target_slug:
                return {"error": "INVALID_URL"}

            fetch_urls = [
                f"https://www.threads.com/t/{target_slug}",
                f"https://www.threads.net/t/{target_slug}",
                f"https://www.threads.com/share/post/{target_slug}",
                f"https://www.threads.net/share/post/{target_slug}",
                url
            ]

            headers = {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/120.0.0.0 Safari/537.36"
                ),
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9,vi;q=0.8",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Site": "none",
                "Sec-Fetch-Dest": "document",
            }

            session = c_requests.Session(impersonate="chrome120") if c_requests else requests.Session()

            html_text = ""
            for f_url in fetch_urls:
                try:
                    resp = session.get(f_url, headers=headers, timeout=25, allow_redirects=True)
                    if resp.status_code == 200 and len(resp.text) > 10000:
                        html_text = resp.text
                        break
                except Exception as e:
                    logger.warning(f"Failed to fetch Threads URL {f_url}: {e}")

            if not html_text:
                return {"error": "CANNOT_EXTRACT:Không thể truy cập máy chủ Threads"}

            scripts = re.findall(r'<script[^>]*data-sjs[^>]*>(.*?)</script>', html_text, re.DOTALL)

            target_post = None
            all_posts = []

            def walk(obj):
                nonlocal target_post
                if isinstance(obj, dict):
                    if obj.get("code") == target_slug:
                        target_post = obj
                        return
                    if "post" in obj and isinstance(obj["post"], dict):
                        p = obj["post"]
                        if p.get("code") == target_slug:
                            target_post = p
                            return
                        all_posts.append(p)
                    for v in obj.values():
                        if target_post:
                            return
                        walk(v)
                elif isinstance(obj, list):
                    for item in obj:
                        if target_post:
                            return
                        walk(item)

            for s in scripts:
                try:
                    data = json.loads(s)
                    walk(data)
                    if target_post:
                        break
                except Exception:
                    pass

            if not target_post and all_posts:
                target_post = all_posts[0]

            # HTML Fallback if json not parsed
            if not target_post:
                soup = BeautifulSoup(html_text, "html.parser")
                og_img = soup.find("meta", property="og:image")
                og_desc = soup.find("meta", property="og:description")
                if og_img and og_img.get("content"):
                    img_u = og_img["content"]
                    output_file = output_dir / "threads_image.jpg"
                    img_resp = session.get(img_u, timeout=30)
                    if img_resp.status_code == 200:
                        with open(output_file, "wb") as f:
                            f.write(img_resp.content)
                        return {
                            "media_type": "image",
                            "file_path": str(output_file),
                            "image_urls": [img_u],
                            "direct_url": img_u,
                            "title": (og_desc.get("content") if og_desc else "Threads Photo")[:100],
                            "author": "",
                            "duration": 0,
                            "width": 0,
                            "height": 0,
                            "file_size": output_file.stat().st_size,
                            "thumbnail_path": None
                        }
                return {"error": "NO_VIDEO_FOUND"}

            user = target_post.get("user") or {}
            author = user.get("username") or user.get("full_name") or ""
            caption_obj = target_post.get("caption")
            caption = caption_obj.get("text") if isinstance(caption_obj, dict) else ""
            title = caption.strip() if caption else "Threads Post"

            video_versions = target_post.get("video_versions") or []
            carousel_media = target_post.get("carousel_media") or []
            image_versions = (target_post.get("image_versions2") or {}).get("candidates") or []

            # ================= CASE 1: VIDEO POST =================
            if video_versions:
                best_vid = max(video_versions, key=lambda v: (v.get("width") or 0) * (v.get("height") or 0))
                video_url = best_vid.get("url")
                if not video_url:
                    return {"error": "NO_VIDEO_FOUND"}

                output_file = output_dir / "threads_video.mp4"
                thumb_path = output_dir / "thumb.jpg"

                try:
                    v_resp = session.get(video_url, stream=True, timeout=90)
                    if v_resp.status_code == 200:
                        with open(output_file, "wb") as f:
                            for chunk in v_resp.iter_content(chunk_size=1024 * 512):
                                if chunk:
                                    f.write(chunk)
                except Exception as e_dl:
                    logger.warning(f"Threads video direct stream failed: {e_dl}")

                if not output_file.exists() or output_file.stat().st_size == 0:
                    return {"error": "DOWNLOAD_FAILED:Không thể tải tệp video Threads"}

                file_size = output_file.stat().st_size

                # Probe metadata
                duration, width, height = cls.get_video_metadata(output_file)
                if not width:
                    width = best_vid.get("width") or 0
                if not height:
                    height = best_vid.get("height") or 0

                thumb_str = None
                if cls.generate_thumbnail(output_file, thumb_path):
                    thumb_str = str(thumb_path)

                return {
                    "media_type": "video",
                    "file_path": str(output_file),
                    "thumbnail_path": thumb_str,
                    "direct_url": video_url,
                    "title": title[:100],
                    "author": author[:50],
                    "duration": duration,
                    "width": width,
                    "height": height,
                    "file_size": file_size,
                }

            # ================= CASE 2: CAROUSEL (ALBUM) OR SINGLE IMAGE =================
            image_urls = []
            if carousel_media:
                for c in carousel_media:
                    c_imgs = (c.get("image_versions2") or {}).get("candidates") or []
                    if c_imgs:
                        best_c_img = max(c_imgs, key=lambda im: (im.get("width") or 0) * (im.get("height") or 0))
                        c_url = best_c_img.get("url")
                        if c_url and c_url not in image_urls:
                            image_urls.append(c_url)
            elif image_versions:
                best_img = max(image_versions, key=lambda im: (im.get("width") or 0) * (im.get("height") or 0))
                img_u = best_img.get("url")
                if img_u:
                    image_urls.append(img_u)

            if not image_urls:
                return {"error": "NO_VIDEO_FOUND"}

            primary_url = image_urls[0]
            output_file = output_dir / "threads_image.jpg"

            try:
                img_resp = session.get(primary_url, timeout=30)
                if img_resp.status_code == 200:
                    with open(output_file, "wb") as f:
                        f.write(img_resp.content)
            except Exception as e_img:
                logger.warning(f"Failed to download primary Threads image: {e_img}")

            if not output_file.exists() or output_file.stat().st_size == 0:
                return {"error": "DOWNLOAD_FAILED:Không thể tải ảnh Threads"}

            file_size = output_file.stat().st_size

            return {
                "media_type": "image",
                "file_path": str(output_file),
                "image_urls": image_urls,
                "direct_url": primary_url,
                "title": title[:100],
                "author": author[:50],
                "duration": 0,
                "width": 0,
                "height": 0,
                "file_size": file_size,
                "thumbnail_path": None,
            }

        except Exception as e:
            logger.info(f"Threads downloader exception for {url}: {e}")
            return {"error": f"DOWNLOAD_FAILED:{str(e)[:100]}"}

    @classmethod
    def download_sync(cls, url: str, platform: str) -> Dict[str, Any]:
        """
        Synchronous download execution intended to run in worker thread.
        """
        start_time = time.time()
        download_id = f"{uuid.uuid4().hex[:12]}_{int(time.time())}"
        output_dir = DOWNLOAD_DIR / download_id
        output_dir.mkdir(parents=True, exist_ok=True)

        result: Dict[str, Any] = {
            "success": False,
            "media_type": "video",
            "file_path": None,
            "image_urls": [],
            "thumbnail_path": None,
            "direct_url": None,
            "title": "",
            "author": "",
            "duration": 0,
            "width": 0,
            "height": 0,
            "file_size": 0,
            "platform": platform,
            "error": None,
            "download_dir": str(output_dir),
            "download_time": 0.0
        }

        try:
            # 1. Specialized fast path for TikTok
            if platform in ("tiktok", "douyin"):
                tikwm_result = cls.download_tiktok_tikwm(url, output_dir)
                if tikwm_result:
                    if tikwm_result.get("error"):
                        result["error"] = tikwm_result["error"]
                        return result
                    result["success"] = True
                    result["file_path"] = tikwm_result["file_path"]
                    result["thumbnail_path"] = tikwm_result["thumbnail_path"]
                    result["direct_url"] = tikwm_result.get("direct_url")
                    result["title"] = tikwm_result["title"]
                    result["author"] = tikwm_result["author"]
                    result["duration"] = tikwm_result["duration"]
                    result["width"] = tikwm_result["width"]
                    result["height"] = tikwm_result["height"]
                    result["file_size"] = tikwm_result["file_size"]
                    result["download_time"] = round(time.time() - start_time, 2)
                    return result

            # 2. Specialized fast path for Facebook
            if platform == "facebook":
                fb_result = cls.download_facebook_fast(url, output_dir)
                if fb_result:
                    if fb_result.get("error"):
                        result["error"] = fb_result["error"]
                        return result
                    result["success"] = True
                    result["file_path"] = fb_result["file_path"]
                    result["thumbnail_path"] = fb_result["thumbnail_path"]
                    result["direct_url"] = fb_result.get("direct_url")
                    result["fallback_direct_url"] = fb_result.get("fallback_direct_url")
                    result["title"] = fb_result["title"]
                    result["author"] = fb_result["author"]
                    result["duration"] = fb_result["duration"]
                    result["width"] = fb_result["width"]
                    result["height"] = fb_result["height"]
                    result["file_size"] = fb_result["file_size"]
                    result["download_time"] = round(time.time() - start_time, 2)
                    return result

            # 3. Specialized fast path for Pinterest (Images & Videos)
            if platform == "pinterest":
                pin_result = cls.download_pinterest(url, output_dir)
                if pin_result:
                    if pin_result.get("error"):
                        result["error"] = pin_result["error"]
                        return result
                    result["success"] = True
                    result["media_type"] = pin_result.get("media_type", "image")
                    result["file_path"] = pin_result["file_path"]
                    result["image_urls"] = pin_result.get("image_urls", [])
                    result["thumbnail_path"] = pin_result.get("thumbnail_path")
                    result["direct_url"] = pin_result.get("direct_url")
                    result["title"] = pin_result["title"]
                    result["author"] = pin_result["author"]
                    result["duration"] = pin_result.get("duration", 0)
                    result["width"] = pin_result.get("width", 0)
                    result["height"] = pin_result.get("height", 0)
                    result["file_size"] = pin_result["file_size"]
                    result["download_time"] = round(time.time() - start_time, 2)
                    return result

            # 4. Specialized fast path for Threads (Images, Carousels & Videos)
            if platform == "threads":
                threads_result = cls.download_threads(url, output_dir)
                if threads_result:
                    if threads_result.get("error"):
                        result["error"] = threads_result["error"]
                        return result
                    result["success"] = True
                    result["media_type"] = threads_result.get("media_type", "video")
                    result["file_path"] = threads_result["file_path"]
                    result["image_urls"] = threads_result.get("image_urls", [])
                    result["thumbnail_path"] = threads_result.get("thumbnail_path")
                    result["direct_url"] = threads_result.get("direct_url")
                    result["title"] = threads_result["title"]
                    result["author"] = threads_result["author"]
                    result["duration"] = threads_result.get("duration", 0)
                    result["width"] = threads_result.get("width", 0)
                    result["height"] = threads_result.get("height", 0)
                    result["file_size"] = threads_result["file_size"]
                    result["download_time"] = round(time.time() - start_time, 2)
                    return result

            # 5. General yt-dlp path (YouTube, Facebook fallback, Instagram, Twitter, etc.)
            output_template = str(output_dir / "%(title).60s.%(ext)s")

            # If Facebook share/pfbid link reached yt-dlp, resolve canonical URL first
            if platform == "facebook" and any(x in url for x in ("/share/", "pfbid", "fb.watch")):
                try:
                    r_res = requests.get(
                        url,
                        headers={"User-Agent": "facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)"},
                        timeout=10,
                        allow_redirects=True
                    )
                    if r_res.status_code == 200:
                        soup_res = BeautifulSoup(r_res.text, "html.parser")
                        og_canonical = soup_res.find("meta", property="og:url")
                        if og_canonical and og_canonical.get("content"):
                            url = og_canonical["content"]
                        elif r_res.url and r_res.url != url:
                            url = r_res.url
                except Exception:
                    pass

            ydl_opts: Dict[str, Any] = {
                "outtmpl": output_template,
                "quiet": True,
                "no_warnings": True,
                "socket_timeout": 20,
                "retries": 3,
                "fragment_retries": 3,
                "concurrent_fragment_downloads": 8,
                "buffersize": 1024 * 1024,
                "http_chunk_size": 10485760,
                "noprogress": True,
                "no_check_certificates": True,
                "geo_bypass": True,
                "merge_output_format": "mp4",
                "js_runtimes": {"node": {}},
                "http_headers": {
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/131.0.0.0 Safari/537.36"
                    ),
                    "Accept-Language": "en-US,en;q=0.9,vi;q=0.8",
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                }
            }

            # Optimal format priority: try to get highest quality video under Telegram limit
            if platform == "youtube":
                ydl_opts["format"] = (
                    "bestvideo[ext=mp4][height<=720][filesize<?40M]+bestaudio[ext=m4a]/"
                    "best[height<=720][ext=mp4][filesize<?40M]/"
                    "bestvideo[ext=mp4][filesize<?48M]+bestaudio[ext=m4a]/"
                    "best[ext=mp4][filesize<?48M]/"
                    "best[height<=720]/"
                    "best"
                )
            elif platform == "facebook":
                ydl_opts["http_headers"]["Referer"] = "https://www.facebook.com/"
                ydl_opts["format"] = "best[ext=mp4]/bestvideo[ext=mp4]+bestaudio[ext=m4a]/best"
            elif platform == "instagram":
                ydl_opts["http_headers"]["Referer"] = "https://www.instagram.com/"
                ydl_opts["format"] = "best[ext=mp4]/best"
            elif platform in ("tiktok", "douyin"):
                ydl_opts["format"] = "best[ext=mp4]/download_addr-0/play_addr-0/best"
            else:
                ydl_opts["format"] = (
                    "bestvideo[ext=mp4][filesize<?48M]+bestaudio[ext=m4a]/"
                    "best[ext=mp4][filesize<?48M]/"
                    "best[height<=720][ext=mp4]/"
                    "best"
                )

            # Step A: Extract info first
            info_opts = ydl_opts.copy()
            info_opts["skip_download"] = True
            with yt_dlp.YoutubeDL(info_opts) as ydl:
                info = ydl.extract_info(url, download=False)
                if not info:
                    result["error"] = "NO_VIDEO_FOUND"
                    return result

                # Check duration limit
                duration = info.get("duration", 0) or 0
                if duration > MAX_DURATION:
                    result["error"] = f"VIDEO_TOO_LONG:{duration}"
                    return result

                result["title"] = info.get("title", "Video")[:100]
                result["author"] = info.get("uploader") or info.get("channel") or info.get("artist") or ""
                result["duration"] = duration

            # Step B: Perform actual download
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([url])

            # Step C: Locate downloaded file
            all_files = list(output_dir.glob("*.*"))
            media_files = [
                f for f in all_files
                if f.suffix.lower() in (
                    ".mp4", ".mkv", ".webm", ".avi", ".mov",
                    ".flv", ".wmv", ".m4v", ".3gp", ".mp3",
                    ".m4a", ".wav", ".ogg", ".opus"
                )
            ]

            if not media_files:
                result["error"] = "NO_VIDEO_FOUND"
                return result

            # Pick primary media file
            chosen_file = max(media_files, key=lambda f: f.stat().st_size)
            file_size = chosen_file.stat().st_size

            # Ensure MP4 faststart for streaming playback
            if chosen_file.suffix.lower() != ".mp4" and chosen_file.suffix.lower() not in (
                ".mp3", ".m4a", ".wav", ".ogg", ".opus"
            ):
                mp4_file = output_dir / f"{chosen_file.stem}.mp4"
                chosen_file = cls.ensure_mp4_faststart(chosen_file, mp4_file)
                file_size = chosen_file.stat().st_size

            # Check file size & try compression if slightly over limit
            if file_size > MAX_FILE_SIZE:
                if file_size <= COMPRESS_THRESHOLD:
                    comp_path = output_dir / f"compressed_{chosen_file.name}"
                    compressed = cls.compress_video(chosen_file, comp_path)
                    if compressed and compressed.stat().st_size <= MAX_FILE_SIZE:
                        chosen_file = compressed
                        file_size = chosen_file.stat().st_size
                    else:
                        result["error"] = f"FILE_TOO_LARGE:{file_size}"
                        return result
                else:
                    result["error"] = f"FILE_TOO_LARGE:{file_size}"
                    return result

            if file_size == 0:
                result["error"] = "EMPTY_FILE"
                return result

            # Probe video metadata
            duration, width, height = cls.get_video_metadata(chosen_file)
            if not result["duration"]:
                result["duration"] = duration
            result["width"] = width
            result["height"] = height

            # Generate video thumbnail
            thumb_path = output_dir / "thumb.jpg"
            if cls.generate_thumbnail(chosen_file, thumb_path):
                result["thumbnail_path"] = str(thumb_path)

            result["success"] = True
            result["file_path"] = str(chosen_file)
            result["file_size"] = file_size
            result["download_time"] = round(time.time() - start_time, 2)

        except yt_dlp.utils.DownloadError as e:
            err_raw = str(e)
            err_clean = clean_ansi(err_raw)
            err_str = err_clean.lower()
            if "private" in err_str:
                result["error"] = "VIDEO_PRIVATE"
            elif "login" in err_str or "sign in" in err_str:
                result["error"] = "LOGIN_REQUIRED"
            elif "unavailable" in err_str or "deleted" in err_str:
                result["error"] = "VIDEO_UNAVAILABLE"
            elif "geo" in err_str or "country" in err_str:
                result["error"] = "GEO_BLOCKED"
            elif "unsupported url" in err_str or "not a valid url" in err_str:
                result["error"] = "INVALID_URL"
            elif "cannot parse data" in err_str or "unable to download" in err_str or "404" in err_str:
                result["error"] = f"CANNOT_EXTRACT:{err_clean[:120]}"
            else:
                result["error"] = f"DOWNLOAD_FAILED:{err_clean[:140]}"
        except Exception as e:
            err_clean = clean_ansi(str(e))
            logger.error(f"Download exception: {err_clean}", exc_info=True)
            result["error"] = f"INTERNAL_ERROR:{err_clean[:140]}"

        return result


class DownloadQueue:
    """Manages concurrent downloads across users and prevents race conditions"""

    def __init__(self, max_concurrent: int = MAX_CONCURRENT_DOWNLOADS):
        self.semaphore = asyncio.Semaphore(max_concurrent)
        self.active_users: Dict[int, str] = {}  # user_id -> current_url

    async def execute_download(self, url: str, platform: str, user_id: int) -> Dict[str, Any]:
        # Enforce 1 active download per user at a time
        if user_id in self.active_users:
            return {
                "success": False,
                "error": "USER_CONCURRENT_LIMIT",
                "download_dir": None
            }

        async with self.semaphore:
            self.active_users[user_id] = url
            try:
                loop = asyncio.get_running_loop()
                result = await asyncio.wait_for(
                    loop.run_in_executor(
                        thread_pool,
                        VideoDownloader.download_sync,
                        url,
                        platform
                    ),
                    timeout=DOWNLOAD_TIMEOUT
                )
                return result
            except asyncio.TimeoutError:
                return {
                    "success": False,
                    "error": "TIMEOUT",
                    "download_dir": None
                }
            finally:
                self.active_users.pop(user_id, None)


download_queue = DownloadQueue()
