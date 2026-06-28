"""
twitter.py  –  X (Twitter) 推文 + 回复线程采集模块

Strategy
--------
1. **核心策略**: 通过外部搜索结果链接或搜索页面进入单条推文。
   - 使用 Google 搜索 "twitter.com AI video" 找到推文链接
   - 或访问 Twitter 搜索页（需要登录时可能受限）
2. 进入推文详情页提取推文内容 + 回复线程。
3. 注意推文可能受限（需要登录）。

注意事项
--------
- X/Twitter 目前限制未登录用户访问，大量内容需要登录。
- 推文可能受限或删除，需有完善的错误处理。
- 回复线程有层级结构。
- 反爬检测非常严格，stealth mode 至关重要。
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

PLATFORM = "twitter"
# 通过外部搜索获取推文链接（Google 搜索 Twitter 内容）
GOOGLE_SEARCH_TWITTER_URL = (
    "https://www.google.com/search?q=site:twitter.com+OR+site:x.com+{query}&tbs=qdr:m"
)
# Twitter 搜索页（可能需要登录）
TWITTER_SEARCH_URL = "https://x.com/search?q={query}&f=live"
# 推文详情页模式
TWEET_URL_PATTERN = re.compile(r"https?://(?:twitter\.com|x\.com)/[^/]+/status/(\d+)")

# ── Helper Functions ───────────────────────────────────────────────────────


def _parse_twitter_time(time_text: str) -> str:
    """解析 Twitter 时间戳。"""
    if not time_text:
        return now_iso()

    time_text = time_text.strip()

    # "Jan 15, 2024 · 2:30 PM UTC" 格式
    try:
        dt = datetime.strptime(time_text.split("·")[0].strip(), "%b %d, %Y")
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        pass

    # "10:30 AM · Jan 15, 2024" 格式
    try:
        parts = time_text.split("·")
        if len(parts) == 2:
            dt = datetime.strptime(parts[1].strip(), "%b %d, %Y")
            return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        pass

    # 相对时间 "5h", "2d"
    now = datetime.now(timezone.utc)
    match = re.match(r"(\d+)([smhd])", time_text.lower())
    if match:
        num = int(match.group(1))
        unit = match.group(2)
        from datetime import timedelta
        if unit == "s":
            dt = now - timedelta(seconds=num)
        elif unit == "m":
            dt = now - timedelta(minutes=num)
        elif unit == "h":
            dt = now - timedelta(hours=num)
        elif unit == "d":
            dt = now - timedelta(days=num)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    return now_iso()


def _extract_tweet_urls_from_google(page, max_tweets: int = 5) -> list[str]:
    """从 Google 搜索结果中提取 Twitter/X 推文链接。"""
    urls = []
    seen = set()

    for _ in range(2):
        links = page.query_selector_all("a[href]")
        for link in links:
            href = link.get_attribute("href")
            if href and TWEET_URL_PATTERN.search(href):
                # 提取真实 URL（Google 搜索结果中的跳转链接）
                real_url = TWEET_URL_PATTERN.search(href)
                if real_url:
                    tweet_url = f"https://x.com/i/status/{real_url.group(1)}"
                    if tweet_url not in seen:
                        seen.add(tweet_url)
                        urls.append(tweet_url)
            elif href and ("twitter.com" in href or "x.com" in href) and "/status/" in href:
                # 直接匹配
                if href not in seen:
                    seen.add(href)
                    urls.append(href)

        if len(urls) >= max_tweets:
            break
        page.evaluate("window.scrollBy(0, 800)")
        polite_delay(1.5)

    return urls[:max_tweets]


def _extract_tweet_from_page(page) -> dict:
    """从推文详情页提取推文内容和元数据。"""
    tweet = {
        "text": "",
        "author": "",
        "author_handle": "",
        "published_at": "",
        "replies": 0,
        "retweets": 0,
        "likes": 0,
        "views": 0,
        "replies_list": [],
    }

    try:
        # 推文文本 - 尝试多种选择器
        text_selectors = [
            'div[data-testid="tweetText"]',
            'article div[lang]',
            'div[data-testid="tweet"] div[dir="auto"]',
        ]
        for sel in text_selectors:
            text_el = page.query_selector(sel)
            if text_el:
                tweet["text"] = clean_text(text_el.inner_text(), max_length=500)
                if tweet["text"]:
                    break

        # 作者名
        author_selectors = [
            'div[data-testid="User-Name"] a[role="link"]',
            'article a[href^="/"]',
        ]
        for sel in author_selectors:
            author_el = page.query_selector(sel)
            if author_el:
                tweet["author"] = clean_text(author_el.inner_text(), max_length=100)
                break

        # 作者 handle
        handle_el = page.query_selector('div[data-testid="User-Name"] a[href^="/"] span')
        if handle_el:
            tweet["author_handle"] = clean_text(handle_el.inner_text(), max_length=100)

        # 时间戳
        time_el = page.query_selector("time")
        if time_el:
            datetime_attr = time_el.get_attribute("datetime")
            if datetime_attr:
                tweet["published_at"] = datetime_attr.replace("+", "Z").replace("Z00:00", "Z")
            else:
                tweet["published_at"] = _parse_twitter_time(time_el.inner_text())

        # Engagement 数据
        engagement_selectors = {
            "replies": 'button[data-testid="reply"]',
            "retweets": 'button[data-testid="retweet"]',
            "likes": 'button[data-testid="like"]',
            "views": 'a[href*="analytics"] span',
        }

        for key, sel in engagement_selectors.items():
            try:
                el = page.query_selector(sel)
                if el:
                    text = el.inner_text().replace(",", "").strip()
                    # 处理 K/M 后缀
                    match = re.match(r"([\d.]+)([KM]?)", text)
                    if match:
                        num = float(match.group(1))
                        suffix = match.group(2)
                        if suffix == "K":
                            num *= 1000
                        elif suffix == "M":
                            num *= 1_000_000
                        tweet[key] = int(num)
            except Exception:
                pass

    except Exception:
        pass

    return tweet


def _extract_replies(page, max_replies: int = 5) -> list[dict]:
    """提取推文回复列表。"""
    replies = []

    for _ in range(3):
        reply_els = page.query_selector_all('div[data-testid="cellInnerDiv"] article')
        if len(reply_els) >= max_replies:
            break
        page.evaluate("window.scrollBy(0, 600)")
        polite_delay(1.5)

    # 第一个 article 是主推文，跳过
    reply_els = page.query_selector_all('div[data-testid="cellInnerDiv"] article')[1:max_replies + 1]

    for el in reply_els:
        try:
            text_el = el.query_selector('div[data-testid="tweetText"]')
            if not text_el:
                continue

            text = clean_text(text_el.inner_text(), max_length=500)
            if not text:
                continue

            author_el = el.query_selector('div[data-testid="User-Name"]')
            author = clean_text(author_el.inner_text() if author_el else "Anonymous", max_length=100)

            time_el = el.query_selector("time")
            published = ""
            if time_el:
                dt_attr = time_el.get_attribute("datetime")
                if dt_attr:
                    published = dt_attr

            likes = 0
            like_el = el.query_selector('button[data-testid="like"]')
            if like_el:
                ltext = like_el.inner_text().replace(",", "")
                likes = safe_int(ltext)

            replies.append({
                "text": text,
                "author": author,
                "published_at": published,
                "likes": likes,
            })
        except Exception:
            continue

    return replies


# ── Public API ──────────────────────────────────────────────────────────────


def smoke_test(config: dict) -> dict:
    """X/Twitter 平台冒烟测试。"""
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
                # 测试直接访问推文页
                test_tweet_url = "https://x.com/elonmusk/status/1800000000000000000"
                page.goto(test_tweet_url)
                polite_delay(3)

                page_title = page.title()
                page_content = page.content()

                # 检查是否需要登录
                if "sign in" in page_content.lower() or "log in" in page_content.lower():
                    result["login_required"] = True
                    result["readiness"] = "manual_assist"
                    result["notes"] = "Login required for most content"

                # 检查反爬
                if "captcha" in page_content.lower() or "unusual" in page_content.lower():
                    result["anti_bot_detected"] = True
                    result["readiness"] = "blocked"
                    result["notes"] = "Anti-bot detection triggered"
                    return result

                # 如果能访问到推文内容
                if page.query_selector('div[data-testid="tweetText"]') or page.query_selector("article"):
                    result["detail_page_works"] = True
                    result["comments_or_transcript_works"] = True
                    result["search_works"] = True  # 通过外部搜索

                if not result["detail_page_works"] and not result["login_required"]:
                    result["readiness"] = "blocked"
                    result["notes"] = f"Cannot access tweets. Page title: {page_title}"

            finally:
                context.close()
                browser.close()

    except Exception as e:
        result["readiness"] = "blocked"
        result["notes"] = f"Exception: {str(e)[:200]}"

    return result


def collect(config: dict, max_samples: int = 3) -> list[dict]:
    """X/Twitter 数据采集：通过外部搜索找到推文链接 → 提取内容和回复。"""
    samples: list[dict] = []
    platform_cfg = config.get("platforms", {}).get(PLATFORM, {})
    search_queries = platform_cfg.get("search_queries", [])
    max_tweets_per_query = min(max_samples, 2)

    with sync_playwright() as p:
        browser, context, page = launch_stealth_browser(p)
        try:
            for query in search_queries:
                if len(samples) >= max_samples:
                    break

                try:
                    # ── Step 1: 通过 Google 搜索找到推文链接 ──────────
                    google_url = GOOGLE_SEARCH_TWITTER_URL.format(query=quote(query))
                    page.goto(google_url)
                    polite_delay(3)

                    # 检查 Google 是否要求验证
                    if "captcha" in page.content().lower():
                        print(f"[{PLATFORM}] Google CAPTCHA detected, trying direct Twitter search")
                        # Fallback: 尝试 Twitter 直接搜索
                        twitter_search = TWITTER_SEARCH_URL.format(query=quote(query))
                        page.goto(twitter_search)
                        polite_delay(3)

                        # 从 Twitter 搜索页提取推文链接
                        tweet_links = page.query_selector_all('a[href*="/status/"]')
                        tweet_urls = []
                        seen = set()
                        for link in tweet_links[:max_tweets_per_query]:
                            href = link.get_attribute("href")
                            if href and "/status/" in href:
                                full = f"https://x.com{href}" if href.startswith("/") else href
                                if full not in seen:
                                    seen.add(full)
                                    tweet_urls.append(full)
                    else:
                        tweet_urls = _extract_tweet_urls_from_google(page, max_tweets=max_tweets_per_query)

                    if not tweet_urls:
                        print(f"[{PLATFORM}] No tweet URLs found for query: {query}")
                        continue

                    # ── Step 2: 访问每个推文提取内容 ──────────────────
                    for tweet_url in tweet_urls:
                        if len(samples) >= max_samples:
                            break

                        try:
                            page.goto(tweet_url)
                            polite_delay(2.5)

                            # 检查是否需要登录或被阻止
                            content = page.content().lower()
                            if "sign in" in content and "log in" in content:
                                print(f"[{PLATFORM}] Login required for {tweet_url}, skipping")
                                continue
                            if "captcha" in content or "unusual" in content:
                                print(f"[{PLATFORM}] Anti-bot detected, stopping collection")
                                break

                            # 提取推文内容
                            tweet = _extract_tweet_from_page(page)

                            if tweet["text"]:
                                # 主推文作为样本
                                samples.append({
                                    "platform": PLATFORM,
                                    "source_url": tweet_url,
                                    "title": tweet["text"][:100],
                                    "content": tweet["text"],
                                    "author": tweet["author"] or tweet["author_handle"],
                                    "published_at": tweet["published_at"] or now_iso(),
                                    "collected_at": now_iso(),
                                    "engagement": {
                                        "likes": tweet["likes"],
                                        "replies": tweet["replies"],
                                        "retweets": tweet["retweets"],
                                        "views": tweet["views"],
                                    },
                                    "content_type": "post",
                                    "language": "en",
                                    "search_query": query,
                                })

                            # 提取回复
                            replies = _extract_replies(page, max_replies=min(max_samples - len(samples), 3))
                            for reply in replies:
                                if len(samples) >= max_samples:
                                    break
                                samples.append({
                                    "platform": PLATFORM,
                                    "source_url": tweet_url,
                                    "title": tweet["text"][:100] if tweet["text"] else "",
                                    "content": reply["text"],
                                    "author": reply["author"],
                                    "published_at": reply["published_at"] or now_iso(),
                                    "collected_at": now_iso(),
                                    "engagement": {
                                        "likes": reply["likes"],
                                        "replies": 0,
                                        "retweets": 0,
                                    },
                                    "content_type": "reply",
                                    "language": "en",
                                    "search_query": query,
                                })

                        except Exception as e:
                            print(f"[{PLATFORM}] Error processing tweet {tweet_url}: {e}")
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
            "twitter": {
                "search_queries": ["AI video"],
                "max_samples": 2,
            }
        }
    }
    print(smoke_test(test_config))
    print(collect(test_config, max_samples=2))
