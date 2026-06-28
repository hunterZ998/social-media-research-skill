"""
bilibili.py  –  Bilibili 视频评论区采集模块

Strategy
--------
1. 访问 B站搜索页面搜索关键词。
2. 提取视频列表 → 点击进入视频详情页。
3. 严格清洗：只保留当前视频的标题、简介、评论区。
4. 右侧/底部推荐视频内容严格排除，防止污染样本。
5. 评论区有分页，注意楼中楼（回复的回复）结构。

注意事项
--------
- B站推荐区（右侧/底部推荐视频）标题和简介容易混入样本，需要严格清洗。
- 评论区有分页，需要滚动加载更多。
- 楼中楼（二级回复）需要点击展开。
- B站有反爬机制，注意请求频率。
"""

from __future__ import annotations

import re
import json
import time
from typing import Any
from datetime import datetime, timezone
from urllib.parse import quote

from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

from platforms import polite_delay, now_iso, clean_text, safe_int, launch_stealth_browser

# ── Constants ──────────────────────────────────────────────────────────────

PLATFORM = "bilibili"
BILIBILI_SEARCH_URL = "https://search.bilibili.com/all?keyword={keyword}"
BILIBILI_VIDEO_URL_PATTERN = re.compile(r"https?://www\.bilibili\.com/video/([A-Za-z0-9]+)")

# 评论区相关选择器
COMMENT_LIST_SELECTOR = ".reply-list > .reply-item"
COMMENT_CONTENT_SELECTOR = ".reply-content .reply-content__text"
COMMENT_AUTHOR_SELECTOR = ".reply-content .user-name"
COMMENT_TIME_SELECTOR = ".reply-content .reply-time"
COMMENT_LIKE_SELECTOR = ".reply-content .reply-like span"
REPLY_SUB_SELECTOR = ".sub-reply-list .sub-reply-item"
REPLY_EXPAND_SELECTOR = ".view-more-btn"

# ── Helper Functions ───────────────────────────────────────────────────────


def _parse_bilibili_time(time_text: str) -> str:
    """解析 B站时间格式（如 '2024-01-15 08:30' 或 '3天前'）。"""
    if not time_text:
        return now_iso()

    time_text = time_text.strip()

    # 绝对时间 "2024-01-15 08:30"
    try:
        dt = datetime.strptime(time_text, "%Y-%m-%d %H:%M")
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        pass

    # 绝对时间 "2024-01-15"
    try:
        dt = datetime.strptime(time_text, "%Y-%m-%d")
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        pass

    # 相对时间 "3天前", "2小时前"
    now = datetime.now(timezone.utc)
    match = re.match(r"(\d+)\s*(秒|分钟|小时|天|周|月|年)前", time_text)
    if match:
        num = int(match.group(1))
        unit = match.group(2)
        from datetime import timedelta
        if unit == "秒":
            dt = now - timedelta(seconds=num)
        elif unit in ("分钟", "分"):
            dt = now - timedelta(minutes=num)
        elif unit in ("小时", "时"):
            dt = now - timedelta(hours=num)
        elif unit == "天":
            dt = now - timedelta(days=num)
        elif unit == "周":
            dt = now - timedelta(weeks=num)
        elif unit == "月":
            dt = now - timedelta(days=num * 30)
        elif unit == "年":
            dt = now - timedelta(days=num * 365)
        else:
            dt = now
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    return now_iso()


def _extract_video_urls(page, max_videos: int = 5) -> list[str]:
    """从 B站搜索结果页提取视频 URL。"""
    urls = []
    seen = set()

    for _ in range(3):
        links = page.query_selector_all('a[href*="/video/"]')
        for link in links:
            href = link.get_attribute("href")
            if href:
                # 处理 //www.bilibili.com/video/BVxxx 格式
                if href.startswith("//"):
                    href = "https:" + href
                elif href.startswith("/"):
                    href = "https://www.bilibili.com" + href

                match = BILIBILI_VIDEO_URL_PATTERN.search(href)
                if match and href not in seen:
                    seen.add(href)
                    urls.append(href)

        if len(urls) >= max_videos:
            break
        page.evaluate("window.scrollBy(0, 800)")
        polite_delay(1.5)

    return urls[:max_videos]


def _extract_video_metadata(page) -> dict:
    """提取视频标题、简介、作者等元数据。

    **重要**: 只提取当前视频页面的信息，严格排除推荐区内容。
    """
    metadata = {
        "title": "",
        "description": "",
        "author": "",
        "published_at": "",
        "view_count": 0,
        "like_count": 0,
        "coin_count": 0,
        "bvid": "",
    }

    try:
        # 标题 - 从 h1 提取（当前视频标题）
        title_el = page.query_selector("h1.video-title, h1.title")
        if title_el:
            metadata["title"] = clean_text(title_el.get_attribute("title") or title_el.inner_text(), max_length=200)

        # 简介 - 从视频描述区提取（不是推荐区）
        desc_selectors = [
            "div.desc-info-text",
            "div.video-desc .desc-info",
            "#v_desc",
            "div.basic-desc-info",
        ]
        for sel in desc_selectors:
            desc_el = page.query_selector(sel)
            if desc_el:
                metadata["description"] = clean_text(desc_el.inner_text(), max_length=500)
                if metadata["description"]:
                    break

        # 作者 - UP主信息
        author_selectors = [
            "a.username",
            "div.up-name a",
            "a.up-name",
            "div.up-info__name a",
        ]
        for sel in author_selectors:
            author_el = page.query_selector(sel)
            if author_el:
                metadata["author"] = clean_text(author_el.inner_text(), max_length=100)
                if metadata["author"]:
                    break

        # 观看数
        view_selectors = [
            "span.view",
            "div.view-text",
            "span.view-count",
            "div.video-data .view",
        ]
        for sel in view_selectors:
            view_el = page.query_selector(sel)
            if view_el:
                vtext = view_el.inner_text()
                match = re.search(r"([\d.]+)", vtext.replace(",", ""))
                if match:
                    metadata["view_count"] = safe_int(match.group(1))
                    break

        # 点赞数
        like_selectors = [
            "span.like span",
            "div.like-info span",
            "button.like span",
            "#arc_toolbar_report .like",
        ]
        for sel in like_selectors:
            like_el = page.query_selector(sel)
            if like_el:
                ltext = like_el.inner_text()
                match = re.search(r"([\d.]+)([万]?)", ltext)
                if match:
                    num = float(match.group(1))
                    if match.group(2) == "万":
                        num *= 10000
                    metadata["like_count"] = int(num)
                    break

        # 发布时间
        time_selectors = [
            "span.pubdate-text",
            "div.pubdate",
            "span.time",
            "div.video-data .pubdate",
        ]
        for sel in time_selectors:
            time_el = page.query_selector(sel)
            if time_el:
                ttext = time_el.inner_text()
                # 匹配 "2024-01-15 08:30" 格式
                match = re.search(r"(\d{4}-\d{2}-\d{2})", ttext)
                if match:
                    metadata["published_at"] = match.group(1) + "T00:00:00Z"
                    break

        # BV号
        url = page.url
        match = BILIBILI_VIDEO_URL_PATTERN.search(url)
        if match:
            metadata["bvid"] = match.group(1)

    except Exception:
        pass

    return metadata


def _extract_comments(page, max_comments: int = 10) -> list[dict]:
    """提取 B站评论区内容。

    **重要**: 只提取评论区内容，严格排除推荐区。
    评论区有分页，需要滚动加载。
    楼中楼需要点击展开。
    """
    comments = []

    # 等待评论区加载
    try:
        page.wait_for_selector(COMMENT_LIST_SELECTOR, timeout=15_000)
    except PWTimeout:
        # 尝试其他选择器
        try:
            page.wait_for_selector(".reply-item", timeout=10_000)
        except PWTimeout:
            return comments

    # 滚动评论区加载更多
    comment_section = page.query_selector("#comment, .comment-container, .reply-list")
    for _ in range(3):
        comment_els = page.query_selector_all(COMMENT_LIST_SELECTOR)
        if len(comment_els) >= max_comments:
            break
        if comment_section:
            page.evaluate("el => el.scrollTop += 600", comment_section)
        else:
            page.evaluate("window.scrollBy(0, 600)")
        polite_delay(1.5)

    comment_els = page.query_selector_all(COMMENT_LIST_SELECTOR)[:max_comments]

    for el in comment_els:
        try:
            # 评论文本
            text_el = el.query_selector(COMMENT_CONTENT_SELECTOR)
            if not text_el:
                # 尝试其他选择器
                text_el = el.query_selector(".reply-content__text, .text, .content")
            text = clean_text(text_el.inner_text() if text_el else "", max_length=500)
            if not text:
                continue

            # 作者
            author_el = el.query_selector(COMMENT_AUTHOR_SELECTOR)
            if not author_el:
                author_el = el.query_selector(".user-name, .name")
            author = clean_text(
                author_el.inner_text() if author_el else "匿名用户",
                max_length=100,
            )

            # 时间
            time_el = el.query_selector(COMMENT_TIME_SELECTOR)
            if not time_el:
                time_el = el.query_selector(".reply-time, .time")
            published = _parse_bilibili_time(time_el.inner_text() if time_el else "")

            # 点赞数
            like_el = el.query_selector(COMMENT_LIKE_SELECTOR)
            if not like_el:
                like_el = el.query_selector(".like span, .reply-like")
            likes = 0
            if like_el:
                ltext = like_el.inner_text()
                match = re.search(r"(\d+)", ltext)
                if match:
                    likes = safe_int(match.group(1))

            comment_data = {
                "text": text,
                "author": author,
                "likes": likes,
                "published_at": published,
                "replies": [],
            }

            # 提取楼中楼回复
            try:
                # 检查是否有展开按钮
                expand_btn = el.query_selector(REPLY_EXPAND_SELECTOR)
                if expand_btn:
                    expand_btn.click()
                    polite_delay(1)

                sub_replies = el.query_selector_all(REPLY_SUB_SELECTOR)
                for reply in sub_replies[:3]:  # 最多取3条回复
                    reply_text_el = reply.query_selector(".sub-reply-text, .text")
                    reply_author_el = reply.query_selector(".sub-user-name, .user-name")
                    if reply_text_el:
                        reply_data = {
                            "text": clean_text(reply_text_el.inner_text(), max_length=300),
                            "author": clean_text(
                                reply_author_el.inner_text() if reply_author_el else "匿名",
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
    """Bilibili 平台冒烟测试。"""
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
                # 测试搜索
                test_query = "AI视频"
                search_url = BILIBILI_SEARCH_URL.format(keyword=quote(test_query))
                page.goto(search_url)
                polite_delay(2.5)

                page_title = page.title()
                if "验证码" in page_title or "captcha" in page_title.lower():
                    result["anti_bot_detected"] = True
                    result["readiness"] = "blocked"
                    result["notes"] = "CAPTCHA detected"
                    return result

                # 检查是否有搜索结果
                if page.query_selector('a[href*="/video/"]') or page.query_selector(".video-list-item"):
                    result["search_works"] = True

                # 测试详情页
                video_urls = _extract_video_urls(page, max_videos=1)
                if video_urls:
                    page.goto(video_urls[0])
                    polite_delay(2.5)

                    if page.query_selector("h1.video-title, h1.title"):
                        result["detail_page_works"] = True

                    # 评论区检测
                    try:
                        page.wait_for_selector(".reply-list, .reply-item", timeout=10_000)
                        result["comments_or_transcript_works"] = True
                    except PWTimeout:
                        result["comments_or_transcript_works"] = False
                        result["notes"] = "Comments section may need login or is not loaded"

            finally:
                context.close()
                browser.close()

    except Exception as e:
        result["readiness"] = "blocked"
        result["notes"] = f"Exception: {str(e)[:200]}"

    # 综合判定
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
    """Bilibili 数据采集：搜索 → 进入视频 → 提取简介+评论。

    **严格清洗**: 只保留当前视频页面的标题、简介、评论区，
    右侧和底部推荐视频内容全部排除。
    """
    samples: list[dict] = []
    platform_cfg = config.get("platforms", {}).get(PLATFORM, {})
    search_queries = platform_cfg.get("search_queries", [])
    max_videos_per_query = min(max_samples, 3)
    max_comments_per_video = min(max_samples * 2, 8)

    with sync_playwright() as p:
        browser, context, page = launch_stealth_browser(p)
        try:
            for query in search_queries:
                if len(samples) >= max_samples:
                    break

                try:
                    # ── Step 1: 搜索 ─────────────────────────────────────
                    search_url = BILIBILI_SEARCH_URL.format(keyword=quote(query))
                    page.goto(search_url)
                    polite_delay(2.5)

                    # 检查反爬
                    if "验证码" in page.content():
                        print(f"[{PLATFORM}] CAPTCHA detected, skipping query: {query}")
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

                            # 提取当前视频元数据
                            metadata = _extract_video_metadata(page)

                            # 视频简介作为样本（不是推荐区内容）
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
                                        "coins": metadata.get("coin_count", 0),
                                    },
                                    "content_type": "post",
                                    "language": "zh",
                                    "search_query": query,
                                    "bvid": metadata.get("bvid", ""),
                                })

                            # 提取评论区（不是推荐区）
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
                                    },
                                    "content_type": "comment",
                                    "language": "zh",
                                    "search_query": query,
                                    "bvid": metadata.get("bvid", ""),
                                })

                                # 楼中楼回复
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
                                        "engagement": {"likes": 0, "replies": 0},
                                        "content_type": "reply",
                                        "language": "zh",
                                        "search_query": query,
                                        "bvid": metadata.get("bvid", ""),
                                    })

                        except Exception as e:
                            print(f"[{PLATFORM}] Error processing video {video_url}: {e}")
                            continue

                except Exception as e:
                    print(f"[{PLATFORM}] Error with query '{query}': {e}")
                    continue

        finally:
            context.close()
            browser.close()

    print(f"[{PLATFORM}] Collected {len(samples)} samples")
    return samples


if __name__ == "__main__":
    test_config = {
        "platforms": {
            "bilibili": {
                "search_queries": ["AI视频评测"],
                "max_samples": 2,
            }
        }
    }
    print(smoke_test(test_config))
    print(collect(test_config, max_samples=2))
