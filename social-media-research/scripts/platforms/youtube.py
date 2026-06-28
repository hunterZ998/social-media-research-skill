"""
youtube.py  –  YouTube 评论/简介采集模块

Strategy
--------
1. 用 Playwright 在 YouTube 搜索关键词。
2. 采集搜索结果中的视频 URL。
3. 逐一点击进入视频页，展开评论区（点击 "Comments" 区域）。
4. 提取视频简介 + 顶层评论 + 嵌套回复，保留 thread 关系。
5. 返回规范化样本列表。

注意事项
--------
- YouTube 评论区是惰性加载，需要多次滚动。
- 评论有嵌套回复（replies），需点击 "Show replies" 展开。
- 推荐区（右侧 Watch next）严格过滤，不采集。
"""

from __future__ import annotations

import re
import time
import random
from typing import Any
from datetime import datetime, timezone
from urllib.parse import quote

from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

# Import shared utilities
from platforms import polite_delay, now_iso, clean_text, safe_int, launch_stealth_browser

# ── Constants ──────────────────────────────────────────────────────────────

PLATFORM = "youtube"
YOUTUBE_SEARCH_URL = "https://www.youtube.com/results?search_query={query}"
YOUTUBE_VIDEO_URL = "https://www.youtube.com/watch?v={video_id}"

COMMENT_SELECTOR = "ytd-comment-thread-renderer"
COMMENT_TEXT_SELECTOR = "#content-text"
COMMENT_AUTHOR_SELECTOR = "#author-text > span"
COMMENT_LIKE_SELECTOR = "#vote-count-middle"
REPLY_BUTTON_SELECTOR = "#more-replies > yt-button-shape > button"
REPLY_THREAD_SELECTOR = "ytd-comment-replies-renderer"

# ── Helper Functions ───────────────────────────────────────────────────────


def _extract_video_urls(page, max_videos: int = 5) -> list[str]:
    """从 YouTube 搜索结果页提取视频 URL 列表。"""
    urls = []
    seen = set()

    # 滚动几次以加载更多结果
    for _ in range(3):
        # 提取当前可见的视频链接
        links = page.query_selector_all("a#video-title")
        for link in links:
            href = link.get_attribute("href")
            if href and "/watch?v=" in href:
                vid = re.search(r"v=([a-zA-Z0-9_-]+)", href)
                if vid:
                    video_id = vid.group(1)
                    full_url = YOUTUBE_VIDEO_URL.format(video_id=video_id)
                    if full_url not in seen:
                        seen.add(full_url)
                        urls.append(full_url)
        if len(urls) >= max_videos:
            break
        # 向下滚动加载更多
        page.evaluate("window.scrollBy(0, 800)")
        polite_delay(1.5)

    return urls[:max_videos]


def _parse_relative_time(time_text: str) -> str:
    """将 YouTube 相对时间转换为 ISO 格式近似值。"""
    if not time_text:
        return now_iso()

    now = datetime.now(timezone.utc)
    time_text = time_text.lower().strip()

    # 匹配 "X days ago", "X months ago", "X years ago" 等
    match = re.match(r"(\d+)\s+(second|minute|hour|day|week|month|year)s?\s+ago", time_text)
    if match:
        num = int(match.group(1))
        unit = match.group(2)
        if unit == "second":
            dt = now.replace(second=max(0, now.second - num))
        elif unit == "minute":
            dt = now.replace(minute=max(0, now.minute - num))
        elif unit == "hour":
            dt = now.replace(hour=max(0, now.hour - num))
        elif unit == "day":
            from datetime import timedelta
            dt = now - timedelta(days=num)
        elif unit == "week":
            from datetime import timedelta
            dt = now - timedelta(weeks=num)
        elif unit == "month":
            from datetime import timedelta
            dt = now - timedelta(days=num * 30)
        elif unit == "year":
            from datetime import timedelta
            dt = now - timedelta(days=num * 365)
        else:
            dt = now
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    # 匹配绝对日期如 "Jan 15, 2024"
    try:
        dt = datetime.strptime(time_text, "%b %d, %Y")
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        pass

    return now_iso()


def _extract_video_metadata(page) -> dict:
    """提取视频标题、简介、作者等元数据。"""
    metadata = {
        "title": "",
        "description": "",
        "author": "",
        "published_at": "",
        "view_count": 0,
        "like_count": 0,
    }

    try:
        # 标题
        title_el = page.query_selector("h1.ytd-watch-metadata yt-formatted-string")
        if title_el:
            metadata["title"] = clean_text(title_el.inner_text(), max_length=200)

        # 作者
        author_el = page.query_selector("ytd-video-owner-renderer #text > a")
        if author_el:
            metadata["author"] = clean_text(author_el.inner_text(), max_length=100)

        # 观看数
        view_el = page.query_selector("ytd-watch-metadata .ytd-video-view-count-renderer")
        if view_el:
            view_text = view_el.inner_text()
            match = re.search(r"([\d,]+)", view_text)
            if match:
                metadata["view_count"] = safe_int(match.group(1).replace(",", ""))

        # 点赞数
        like_el = page.query_selector("#top-level-buttons-computed ytd-toggle-button-renderer:first-child button")
        if like_el:
            like_text = like_el.inner_text()
            match = re.search(r"([\d,.]+)([KM]?)", like_text)
            if match:
                num = float(match.group(1).replace(",", ""))
                suffix = match.group(2)
                if suffix == "K":
                    num *= 1000
                elif suffix == "M":
                    num *= 1_000_000
                metadata["like_count"] = int(num)

        # 发布时间
        time_el = page.query_selector("#info-container yt-formatted-string#text")
        if time_el:
            metadata["published_at"] = _parse_relative_time(time_el.inner_text())

    except Exception:
        pass

    return metadata


def _extract_comments(page, max_comments: int = 10) -> list[dict]:
    """提取评论区内容，包括嵌套回复。"""
    comments = []

    try:
        # 等待评论区加载
        page.wait_for_selector(COMMENT_SELECTOR, timeout=15_000)
    except PWTimeout:
        return comments

    # 滚动评论区以加载更多
    for _ in range(3):
        comment_threads = page.query_selector_all(COMMENT_SELECTOR)
        if len(comment_threads) >= max_comments:
            break
        page.evaluate("window.scrollBy(0, 600)")
        polite_delay(1.5)

    comment_threads = page.query_selector_all(COMMENT_SELECTOR)[:max_comments]

    for thread in comment_threads:
        try:
            # 提取主评论文本
            text_el = thread.query_selector(COMMENT_TEXT_SELECTOR)
            text = clean_text(text_el.inner_text() if text_el else "", max_length=500)
            if not text:
                continue

            # 作者
            author_el = thread.query_selector(COMMENT_AUTHOR_SELECTOR)
            author = clean_text(author_el.inner_text() if author_el else "Anonymous", max_length=100)

            # 点赞数
            like_el = thread.query_selector(COMMENT_LIKE_SELECTOR)
            likes = 0
            if like_el:
                likes = safe_int(like_el.inner_text().replace(",", ""))

            # 发布时间（从 tooltip 或相对时间提取）
            time_el = thread.query_selector("#header-author > yt-formatted-string > a")
            published = now_iso()
            if time_el:
                published = _parse_relative_time(time_el.inner_text())

            comment_data = {
                "text": text,
                "author": author,
                "likes": likes,
                "published_at": published,
                "replies": [],
            }

            # 提取嵌套回复
            try:
                reply_section = thread.query_selector(REPLY_THREAD_SELECTOR)
                if reply_section:
                    # 点击展开回复（如果有 "Show replies" 按钮）
                    show_replies_btn = reply_section.query_selector("button")
                    if show_replies_btn and "show" in (show_replies_btn.inner_text() or "").lower():
                        show_replies_btn.click()
                        polite_delay(1.5)

                    reply_els = reply_section.query_selector_all("ytd-comment-renderer")
                    for reply in reply_els[:3]:  # 最多取3条回复
                        reply_text_el = reply.query_selector(COMMENT_TEXT_SELECTOR)
                        reply_author_el = reply.query_selector(COMMENT_AUTHOR_SELECTOR)
                        if reply_text_el:
                            reply_data = {
                                "text": clean_text(reply_text_el.inner_text(), max_length=300),
                                "author": clean_text(
                                    reply_author_el.inner_text() if reply_author_el else "Anonymous",
                                    max_length=100,
                                ),
                            }
                            comment_data["replies"].append(reply_data)
            except Exception:
                pass

            comments.append(comment_data)

        except Exception:
            continue

    return comments


# ── Public API ──────────────────────────────────────────────────────────────


def smoke_test(config: dict) -> dict:
    """YouTube 平台冒烟测试。"""
    result = {
        "platform": PLATFORM,
        "readiness": "ready",
        "search_works": False,
        "detail_page_works": False,
        "comments_or_transcript_works": False,
        "login_required": False,
        "anti_bot_detected": False,
        "notes": "",
    }

    try:
        with sync_playwright() as p:
            browser, context, page = launch_stealth_browser(p)
            try:
                # 测试搜索页
                test_query = "AI video generator"
                search_url = YOUTUBE_SEARCH_URL.format(query=quote(test_query))
                page.goto(search_url)
                polite_delay(2)

                # 检查是否有搜索结果
                if page.query_selector("a#video-title"):
                    result["search_works"] = True

                # 检查是否遇到验证页
                page_title = page.title()
                if "verify" in page_title.lower() or "captcha" in page_title.lower():
                    result["anti_bot_detected"] = True
                    result["readiness"] = "blocked"
                    result["notes"] = f"Bot detection triggered: {page_title}"
                    return result

                # 测试详情页
                video_urls = _extract_video_urls(page, max_videos=1)
                if video_urls:
                    page.goto(video_urls[0])
                    polite_delay(2)

                    if page.query_selector("h1.ytd-watch-metadata"):
                        result["detail_page_works"] = True

                    # 测试评论区
                    # 点击展开评论区（YouTube Shorts 或普通视频）
                    try:
                        page.wait_for_selector(COMMENT_SELECTOR, timeout=10_000)
                        result["comments_or_transcript_works"] = True
                    except PWTimeout:
                        result["comments_or_transcript_works"] = False
                        result["notes"] = "Comments section not visible (may need interaction)"

            finally:
                context.close()
                browser.close()

    except Exception as e:
        result["readiness"] = "blocked"
        result["notes"] = f"Exception: {str(e)[:200]}"

    # 综合判定 readiness
    if result["anti_bot_detected"]:
        result["readiness"] = "blocked"
    elif result["search_works"] and result["detail_page_works"]:
        result["readiness"] = "ready"
    elif result["search_works"]:
        result["readiness"] = "metadata_only"
    else:
        result["readiness"] = "manual_assist"

    return result


def collect(config: dict, max_samples: int = 5) -> list[dict]:
    """YouTube 数据采集：搜索关键词 → 进入视频 → 提取评论+简介。"""
    samples: list[dict] = []
    platform_cfg = config.get("platforms", {}).get(PLATFORM, {})
    search_queries = platform_cfg.get("search_queries", [])
    max_videos_per_query = min(max_samples, 3)
    max_comments_per_video = min(max_samples * 2, 10)

    with sync_playwright() as p:
        browser, context, page = launch_stealth_browser(p)
        try:
            for query in search_queries:
                if len(samples) >= max_samples:
                    break

                try:
                    # ── Step 1: 搜索 ─────────────────────────────────────
                    search_url = YOUTUBE_SEARCH_URL.format(query=quote(query))
                    page.goto(search_url)
                    polite_delay(2.5)

                    # 检查反爬
                    page_title = page.title()
                    if "verify" in page_title.lower():
                        print(f"[{PLATFORM}] Bot detection on search page, skipping query: {query}")
                        continue

                    video_urls = _extract_video_urls(page, max_videos=max_videos_per_query)
                    if not video_urls:
                        continue

                    # ── Step 2: 逐个视频提取 ────────────────────────────
                    for video_url in video_urls:
                        if len(samples) >= max_samples:
                            break

                        try:
                            page.goto(video_url)
                            polite_delay(2.5)

                            # 提取元数据
                            metadata = _extract_video_metadata(page)

                            # 视频简介作为样本
                            desc_text = metadata.get("description", "")
                            if desc_text and len(desc_text) > 20:
                                samples.append({
                                    "platform": PLATFORM,
                                    "source_url": video_url,
                                    "title": metadata.get("title", ""),
                                    "content": desc_text,
                                    "author": metadata.get("author", ""),
                                    "published_at": metadata.get("published_at", now_iso()),
                                    "collected_at": now_iso(),
                                    "engagement": {
                                        "likes": metadata.get("like_count", 0),
                                        "views": metadata.get("view_count", 0),
                                        "replies": 0,
                                        "shares": 0,
                                    },
                                    "content_type": "post",  # 视频简介
                                    "language": "en",
                                    "search_query": query,
                                })

                            # 提取评论
                            comments = _extract_comments(page, max_comments=max_comments_per_video)
                            for comment in comments:
                                if len(samples) >= max_samples:
                                    break

                                # 主评论
                                samples.append({
                                    "platform": PLATFORM,
                                    "source_url": video_url,
                                    "title": metadata.get("title", ""),
                                    "content": comment["text"],
                                    "author": comment["author"],
                                    "published_at": comment["published_at"],
                                    "collected_at": now_iso(),
                                    "engagement": {
                                        "likes": comment["likes"],
                                        "replies": len(comment.get("replies", [])),
                                        "shares": 0,
                                    },
                                    "content_type": "comment",
                                    "language": "en",
                                    "search_query": query,
                                    "thread_replies": comment.get("replies", []),
                                })

                                # 回复（单独作为样本）
                                for reply in comment.get("replies", [])[:2]:
                                    if len(samples) >= max_samples:
                                        break
                                    samples.append({
                                        "platform": PLATFORM,
                                        "source_url": video_url,
                                        "title": metadata.get("title", ""),
                                        "content": reply["text"],
                                        "author": reply["author"],
                                        "published_at": comment["published_at"],  # 近似
                                        "collected_at": now_iso(),
                                        "engagement": {"likes": 0, "replies": 0, "shares": 0},
                                        "content_type": "reply",
                                        "language": "en",
                                        "search_query": query,
                                    })

                        except Exception as e:
                            print(f"[{PLATFORM}] Error processing video {video_url}: {e}")
                            continue

                except Exception as e:
                    print(f"[{PLATFORM}] Error searching query '{query}': {e}")
                    continue

        finally:
            context.close()
            browser.close()

    print(f"[{PLATFORM}] Collected {len(samples)} samples")
    return samples


if __name__ == "__main__":
    # 本地测试
    test_config = {
        "platforms": {
            "youtube": {
                "search_queries": ["AI video generator"],
                "max_samples": 3,
            }
        }
    }
    print(smoke_test(test_config))
    print(collect(test_config, max_samples=2))
