"""
reddit.py  –  Reddit 帖子 + 评论区采集模块

Strategy
--------
1. 通过 Reddit 搜索页或指定 subreddit 搜索关键词。
2. 提取帖子列表 → 点击进入帖子详情。
3. 提取帖子标题 + 自描述 + 评论区。
4. 保留 subreddit 信息，upvote/downvote 作为 engagement。

注意事项
--------
- Reddit 新 UI 是动态加载的，需要适当滚动。
- 评论区可能有嵌套回复（多层级）。
- 部分 subreddit 可能需要登录才能查看。
- 旧版 Reddit (old.reddit.com) 结构更简单，可作为 fallback。
"""

from __future__ import annotations

import re
import time
from typing import Any
from datetime import datetime, timezone
from urllib.parse import quote

from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

from platforms import polite_delay, now_iso, clean_text, safe_int, launch_stealth_browser

# ── Constants ──────────────────────────────────────────────────────────────

PLATFORM = "reddit"
REDDIT_SEARCH_URL = "https://www.reddit.com/search/?q={query}"
REDDIT_SUBREDDIT_SEARCH_URL = "https://www.reddit.com/r/{subreddit}/search/?q={query}&restrict_sr=1"
REDDIT_OLD_POST_URL = "https://old.reddit.com{rpath}"  # fallback

POST_LINK_SELECTOR = 'a[href*="/r/"][data-testid="post-title"]'
POST_CONTAINER_SELECTOR = 'div[data-testid="post-container"]'

# ── Helper Functions ───────────────────────────────────────────────────────


def _parse_reddit_time(time_text: str) -> str:
    """将 Reddit 相对时间 (如 '5 days ago') 转换为 ISO 格式。"""
    if not time_text:
        return now_iso()

    now = datetime.now(timezone.utc)
    time_text = time_text.lower().strip()

    match = re.match(r"(\d+)\s+(second|minute|hour|day|week|month|year)s?\s+ago", time_text)
    if match:
        num = int(match.group(1))
        unit = match.group(2)
        from datetime import timedelta
        if unit == "second":
            dt = now - timedelta(seconds=num)
        elif unit == "minute":
            dt = now - timedelta(minutes=num)
        elif unit == "hour":
            dt = now - timedelta(hours=num)
        elif unit == "day":
            dt = now - timedelta(days=num)
        elif unit == "week":
            dt = now - timedelta(weeks=num)
        elif unit == "month":
            dt = now - timedelta(days=num * 30)
        elif unit == "year":
            dt = now - timedelta(days=num * 365)
        else:
            dt = now
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    return now_iso()


def _extract_post_urls(page, max_posts: int = 5) -> list[tuple[str, str]]:
    """提取帖子 URL 列表。返回 [(url, subreddit), ...]。"""
    results = []
    seen = set()

    for _ in range(3):
        links = page.query_selector_all('a[href*="/r/"][data-testid="post-title"]')
        for link in links:
            href = link.get_attribute("href")
            if href and "/comments/" in href:
                full_url = f"https://www.reddit.com{href}" if href.startswith("/") else href
                if full_url not in seen:
                    seen.add(full_url)
                    # 提取 subreddit
                    sr_match = re.search(r"/r/([^/]+)", href)
                    subreddit = sr_match.group(1) if sr_match else "unknown"
                    results.append((full_url, subreddit))

        if len(results) >= max_posts:
            break

        page.evaluate("window.scrollBy(0, 800)")
        polite_delay(1.5)

    return results[:max_posts]


def _extract_post_content(page) -> dict:
    """提取帖子详情：标题、正文、作者、投票数等。"""
    content = {
        "title": "",
        "body": "",
        "author": "",
        "subreddit": "",
        "upvotes": 0,
        "comment_count": 0,
        "published_at": "",
    }

    try:
        # 标题
        title_el = page.query_selector('h1[id="post-title-t3_[a-z0-9]+"]')
        if not title_el:
            title_el = page.query_selector("h1")
        if title_el:
            content["title"] = clean_text(title_el.inner_text(), max_length=200)

        # 正文（自描述）
        body_el = page.query_selector('div[data-testid="post-content"]')
        if body_el:
            content["body"] = clean_text(body_el.inner_text(), max_length=500)

        # 作者
        author_el = page.query_selector('a[href^="/user/"]')
        if author_el:
            content["author"] = clean_text(author_el.inner_text().replace("u/", ""), max_length=100)

        # Subreddit
        sr_el = page.query_selector('a[href^="/r/"]')
        if sr_el:
            sr_text = sr_el.inner_text()
            content["subreddit"] = sr_text.replace("r/", "").strip()

        # Upvotes
        vote_el = page.query_selector('div[data-testid="upvote-button"] + div')
        if vote_el:
            vote_text = vote_el.inner_text().replace(",", "").replace("·", "").strip()
            content["upvotes"] = safe_int(vote_text)

        # 评论数
        comment_el = page.query_selector('a[href*="comment"] span')
        if comment_el:
            ctext = comment_el.inner_text()
            match = re.search(r"(\d+)", ctext.replace(",", ""))
            if match:
                content["comment_count"] = safe_int(match.group(1))

    except Exception:
        pass

    return content


def _extract_comments(page, max_comments: int = 10) -> list[dict]:
    """提取 Reddit 评论区（包括嵌套回复）。"""
    comments = []

    # 滚动加载更多评论
    for _ in range(3):
        comment_els = page.query_selector_all('div[data-testid="comment"]')
        if len(comment_els) >= max_comments:
            break
        page.evaluate("window.scrollBy(0, 600)")
        polite_delay(1.5)

    comment_els = page.query_selector_all('div[data-testid="comment"]')[:max_comments]

    for el in comment_els:
        try:
            # 评论文本
            text_el = el.query_selector('div[data-testid="comment"] > div:last-child > div')
            if not text_el:
                text_el = el.query_selector("div[style*='max-width']")
            text = clean_text(text_el.inner_text() if text_el else "", max_length=500)
            if not text:
                continue

            # 作者
            author_el = el.query_selector('a[href^="/user/"]')
            author = clean_text(
                author_el.inner_text().replace("u/", "") if author_el else "Anonymous",
                max_length=100,
            )

            # 时间
            time_el = el.query_selector('a[href*="comment"][data-testid="comment_timestamp"]')
            if not time_el:
                time_el = el.query_selector("a[href*='comment']")
            published = _parse_reddit_time(time_el.inner_text() if time_el else "")

            # 投票数
            vote_el = el.query_selector('div[id^="vote-button"] + span')
            votes = 0
            if vote_el:
                votes = safe_int(vote_el.inner_text().replace(",", ""))

            comment_data = {
                "text": text,
                "author": author,
                "votes": votes,
                "published_at": published,
            }
            comments.append(comment_data)

        except Exception:
            continue

    return comments


# ── Public API ──────────────────────────────────────────────────────────────


def smoke_test(config: dict) -> dict:
    """Reddit 平台冒烟测试。"""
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
                test_query = "AI video"
                search_url = REDDIT_SEARCH_URL.format(query=quote(test_query))
                page.goto(search_url)
                polite_delay(2.5)

                page_title = page.title()
                if "blocked" in page_title.lower() or "captcha" in page_title.lower():
                    result["anti_bot_detected"] = True
                    result["readiness"] = "blocked"
                    result["notes"] = f"Bot detection: {page_title}"
                    return result

                # 检查是否有搜索结果
                if page.query_selector(POST_LINK_SELECTOR):
                    result["search_works"] = True

                # 测试详情页
                post_urls = _extract_post_urls(page, max_posts=1)
                if post_urls:
                    page.goto(post_urls[0][0])
                    polite_delay(2)

                    if page.query_selector('div[data-testid="post-container"]') or page.query_selector("h1"):
                        result["detail_page_works"] = True

                    # 评论区检测
                    try:
                        page.wait_for_selector('div[data-testid="comment"]', timeout=10_000)
                        result["comments_or_transcript_works"] = True
                    except PWTimeout:
                        result["comments_or_transcript_works"] = False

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
    """Reddit 数据采集：搜索 → 提取帖子 + 评论区。"""
    samples: list[dict] = []
    platform_cfg = config.get("platforms", {}).get(PLATFORM, {})
    search_queries = platform_cfg.get("search_queries", [])
    subreddits = platform_cfg.get("subreddits", [])
    max_posts_per_query = min(max_samples, 3)
    max_comments_per_post = min(max_samples * 2, 8)

    with sync_playwright() as p:
        browser, context, page = launch_stealth_browser(p)
        try:
            for query in search_queries:
                if len(samples) >= max_samples:
                    break

                try:
                    # ── 搜索方式：优先在指定 subreddit 中搜索 ──────────
                    if subreddits:
                        for sr in subreddits[:2]:
                            if len(samples) >= max_samples:
                                break
                            search_url = REDDIT_SUBREDDIT_SEARCH_URL.format(
                                subreddit=sr, query=quote(query)
                            )
                            page.goto(search_url)
                            polite_delay(2.5)

                            if "verify" in page.title().lower():
                                continue

                            post_urls = _extract_post_urls(page, max_posts=max_posts_per_query)
                            _process_posts(
                                page, post_urls, query, samples, max_samples, max_comments_per_post
                            )
                    else:
                        search_url = REDDIT_SEARCH_URL.format(query=quote(query))
                        page.goto(search_url)
                        polite_delay(2.5)

                        if "verify" in page.title().lower():
                            continue

                        post_urls = _extract_post_urls(page, max_posts=max_posts_per_query)
                        _process_posts(
                            page, post_urls, query, samples, max_samples, max_comments_per_post
                        )

                except Exception as e:
                    print(f"[{PLATFORM}] Error with query '{query}': {e}")
                    continue

        finally:
            context.close()
            browser.close()

    print(f"[{PLATFORM}] Collected {len(samples)} samples")
    return samples


def _process_posts(page, post_urls, query, samples, max_samples, max_comments):
    """处理帖子列表，提取内容和评论。"""
    for post_url, subreddit in post_urls:
        if len(samples) >= max_samples:
            break

        try:
            page.goto(post_url)
            polite_delay(2.5)

            # 提取帖子内容
            post_content = _extract_post_content(page)

            # 帖子本身作为样本
            body_text = post_content.get("body", "")
            if body_text and len(body_text) > 20:
                samples.append({
                    "platform": PLATFORM,
                    "source_url": post_url,
                    "title": post_content.get("title", ""),
                    "content": body_text,
                    "author": post_content.get("author", ""),
                    "published_at": post_content.get("published_at", now_iso()),
                    "collected_at": now_iso(),
                    "engagement": {
                        "upvotes": post_content.get("upvotes", 0),
                        "comments": post_content.get("comment_count", 0),
                    },
                    "content_type": "post",
                    "language": "en",
                    "search_query": query,
                    "subreddit": subreddit,
                })

            # 如果帖子没有正文（只有标题），用标题作为内容
            if not body_text:
                title = post_content.get("title", "")
                if title and len(title) > 10:
                    samples.append({
                        "platform": PLATFORM,
                        "source_url": post_url,
                        "title": title,
                        "content": title,
                        "author": post_content.get("author", ""),
                        "published_at": post_content.get("published_at", now_iso()),
                        "collected_at": now_iso(),
                        "engagement": {
                            "upvotes": post_content.get("upvotes", 0),
                            "comments": post_content.get("comment_count", 0),
                        },
                        "content_type": "post",
                        "language": "en",
                        "search_query": query,
                        "subreddit": subreddit,
                    })

            # 提取评论
            comments = _extract_comments(page, max_comments=max_comments)
            for comment in comments:
                if len(samples) >= max_samples:
                    break
                samples.append({
                    "platform": PLATFORM,
                    "source_url": post_url,
                    "title": post_content.get("title", ""),
                    "content": comment["text"],
                    "author": comment["author"],
                    "published_at": comment["published_at"],
                    "collected_at": now_iso(),
                    "engagement": {
                        "upvotes": comment["votes"],
                        "replies": 0,
                    },
                    "content_type": "comment",
                    "language": "en",
                    "search_query": query,
                    "subreddit": subreddit,
                })

        except Exception as e:
            print(f"[{PLATFORM}] Error processing post {post_url}: {e}")
            continue


if __name__ == "__main__":
    test_config = {
        "platforms": {
            "reddit": {
                "search_queries": ["AI video"],
                "subreddits": ["ArtificialInteligence"],
                "max_samples": 2,
            }
        }
    }
    print(smoke_test(test_config))
    print(collect(test_config, max_samples=2))
