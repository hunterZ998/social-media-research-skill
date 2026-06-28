"""
wechat.py  –  微信公众号文章采集模块

Strategy
--------
1. 通过搜狗微信搜索: https://weixin.sogou.com/weixin?type=2&query=<关键词>
2. 提取搜索结果中的文章链接。
3. 点击进入文章详情页提取正文。
4. 部分文章可能需要关注公众号，做好错误处理。

注意事项
--------
- 搜狗微信搜索是最稳定的微信公众号文章入口。
- 部分文章链接会被重定向到公众号关注页，这种情况跳过。
- 文章正文可能有复杂的 HTML 结构，需要提取纯文本。
- 搜狗本身有反爬，注意请求频率。
"""

from __future__ import annotations

import re
import time
from typing import Any
from datetime import datetime, timezone
from urllib.parse import quote, unquote

from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

from platforms import polite_delay, now_iso, clean_text, safe_int, launch_stealth_browser

# ── Constants ──────────────────────────────────────────────────────────────

PLATFORM = "wechat"
SOGOU_WECHAT_URL = "https://weixin.sogou.com/weixin?type=2&query={query}"

# 文章相关选择器
ARTICLE_LINK_SELECTOR = "ul.news-list li .txt-box h3 a"
ARTICLE_TITLE_SELECTOR = "h2.rich_media_title"
ARTICLE_CONTENT_SELECTOR = "div#js_content"
ARTICLE_AUTHOR_SELECTOR = "a#js_name, span.profile_nickname"
ARTICLE_TIME_SELECTOR = "em#publish_time, span#publish_time"
ARTICLE_READ_SELECTOR = "span#read_num"
ARTICLE_LIKE_SELECTOR = "span#like_num"

# ── Helper Functions ───────────────────────────────────────────────────────


def _parse_wechat_time(time_text: str) -> str:
    """解析微信文章时间格式。"""
    if not time_text:
        return now_iso()

    time_text = time_text.strip()

    # 匹配 "2024-01-15" 或 "2024年01月15日"
    patterns = [
        (r"(\d{4}-\d{2}-\d{2})", "%Y-%m-%d"),
        (r"(\d{4}年\d{2}月\d{2}日)", "%Y年%m月%d日"),
        (r"(\d{4}/\d{2}/\d{2})", "%Y/%m/%d"),
    ]

    for pattern, fmt in patterns:
        match = re.search(pattern, time_text)
        if match:
            try:
                dt = datetime.strptime(match.group(1), fmt)
                return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
            except ValueError:
                continue

    # 相对时间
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


def _extract_article_links(page, max_articles: int = 5) -> list[str]:
    """从搜狗微信搜索结果页提取文章链接。"""
    urls = []
    seen = set()

    for _ in range(2):
        links = page.query_selector_all(ARTICLE_LINK_SELECTOR)
        for link in links:
            href = link.get_attribute("href")
            if href and href not in seen:
                seen.add(href)
                # 搜狗链接需要处理
                if href.startswith("/"):
                    href = f"https://weixin.sogou.com{href}"
                urls.append(href)

        if len(urls) >= max_articles:
            break
        page.evaluate("window.scrollBy(0, 600)")
        polite_delay(1.5)

    return urls[:max_articles]


def _resolve_wechat_url(page, sogou_url: str) -> str | None:
    """将搜狗链接解析为真实的微信文章 URL。

    搜狗搜索结果中的链接会重定向到微信文章页，
    需要处理中间跳转。
    """
    try:
        # 访问搜狗链接，跟随重定向
        page.goto(sogou_url)
        polite_delay(2)

        # 检查是否需要验证码
        if "请输入验证码" in page.content() or "captcha" in page.content().lower():
            print(f"[{PLATFORM}] CAPTCHA on Sogou redirect, skipping")
            return None

        # 获取最终 URL
        current_url = page.url

        # 如果已经跳转到微信域名
        if "mp.weixin.qq.com" in current_url:
            return current_url

        # 检查页面中的链接
        link_el = page.query_selector("a[href*='mp.weixin.qq.com']")
        if link_el:
            href = link_el.get_attribute("href")
            if href:
                return href

        # 有些链接会跳转到公众号关注页，这种情况返回 None
        if "__biz=" in current_url or "javascript:" in current_url:
            return None

        return current_url if "http" in current_url else None

    except Exception:
        return None


def _extract_article_content(page) -> dict:
    """从微信文章页提取内容。"""
    article = {
        "title": "",
        "content": "",
        "author": "",
        "published_at": "",
        "read_count": 0,
        "like_count": 0,
    }

    try:
        # 等待页面加载
        page.wait_for_load_state("networkidle", timeout=15_000)
        polite_delay(1.5)

        # 标题
        title_el = page.query_selector(ARTICLE_TITLE_SELECTOR)
        if title_el:
            article["title"] = clean_text(title_el.inner_text(), max_length=200)

        # 正文 - 微信文章正文在 #js_content 中
        content_el = page.query_selector(ARTICLE_CONTENT_SELECTOR)
        if content_el:
            # 获取纯文本内容
            raw_html = content_el.inner_html()
            # 移除图片标签，保留文字
            text_only = re.sub(r"<img[^>]*>", "", raw_html)
            # 转换为纯文本
            article["content"] = clean_text(
                content_el.inner_text(),
                max_length=500,
            )

        # 作者
        author_el = page.query_selector(ARTICLE_AUTHOR_SELECTOR)
        if author_el:
            article["author"] = clean_text(author_el.inner_text(), max_length=100)

        # 发布时间
        time_el = page.query_selector(ARTICLE_TIME_SELECTOR)
        if time_el:
            article["published_at"] = _parse_wechat_time(time_el.inner_text())

        # 阅读数
        read_el = page.query_selector(ARTICLE_READ_SELECTOR)
        if read_el:
            rtext = read_el.inner_text().replace(",", "")
            article["read_count"] = safe_int(rtext)

        # 点赞数
        like_el = page.query_selector(ARTICLE_LIKE_SELECTOR)
        if like_el:
            ltext = like_el.inner_text().replace(",", "")
            article["like_count"] = safe_int(ltext)

    except Exception:
        pass

    return article


# ── Public API ──────────────────────────────────────────────────────────────


def smoke_test(config: dict) -> dict:
    """微信公众号平台冒烟测试。"""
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
                # 测试搜狗微信搜索
                test_query = "AI视频"
                search_url = SOGOU_WECHAT_URL.format(query=quote(test_query))
                page.goto(search_url)
                polite_delay(2.5)

                page_content = page.content()
                page_title = page.title()

                # 检查验证码
                if "请输入验证码" in page_content or "captcha" in page_content.lower():
                    result["anti_bot_detected"] = True
                    result["readiness"] = "blocked"
                    result["notes"] = "Sogou CAPTCHA detected"
                    return result

                # 检查是否有搜索结果
                if page.query_selector(ARTICLE_LINK_SELECTOR) or "news-list" in page_content:
                    result["search_works"] = True

                # 测试文章详情页
                article_links = _extract_article_links(page, max_articles=1)
                if article_links:
                    wechat_url = _resolve_wechat_url(page, article_links[0])
                    if wechat_url and "mp.weixin.qq.com" in wechat_url:
                        page.goto(wechat_url)
                        polite_delay(2.5)

                        if page.query_selector(ARTICLE_CONTENT_SELECTOR) or page.query_selector("h2"):
                            result["detail_page_works"] = True

                        # 微信文章没有公开评论，正文就是内容
                        if result["detail_page_works"]:
                            result["comments_or_transcript_works"] = True
                    else:
                        result["notes"] = "Could not resolve WeChat article URL (may need follow account)"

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


def collect(config: dict, max_samples: int = 3) -> list[dict]:
    """微信公众号文章数据采集：搜狗搜索 → 提取文章链接 → 解析正文。"""
    samples: list[dict] = []
    platform_cfg = config.get("platforms", {}).get(PLATFORM, {})
    search_queries = platform_cfg.get("search_queries", [])
    max_articles_per_query = min(max_samples, 2)

    with sync_playwright() as p:
        browser, context, page = launch_stealth_browser(p)
        try:
            for query in search_queries:
                if len(samples) >= max_samples:
                    break

                try:
                    # ── Step 1: 搜狗微信搜索 ────────────────────────────
                    search_url = SOGOU_WECHAT_URL.format(query=quote(query))
                    page.goto(search_url)
                    polite_delay(2.5)

                    # 检查验证码
                    if "请输入验证码" in page.content():
                        print(f"[{PLATFORM}] CAPTCHA detected, skipping query: {query}")
                        continue

                    article_links = _extract_article_links(page, max_articles=max_articles_per_query)
                    if not article_links:
                        continue

                    # ── Step 2: 逐个解析文章 ────────────────────────────
                    for sogou_link in article_links:
                        if len(samples) >= max_samples:
                            break

                        try:
                            # 解析搜狗链接获取真实微信 URL
                            wechat_url = _resolve_wechat_url(page, sogou_link)
                            if not wechat_url or "mp.weixin.qq.com" not in wechat_url:
                                print(f"[{PLATFORM}] Could not resolve WeChat URL from {sogou_link}, skipping")
                                continue

                            # 访问微信文章页
                            page.goto(wechat_url)
                            polite_delay(2.5)

                            # 检查是否需要关注公众号
                            if "关注公众号" in page.content() or "subscribe" in page.content().lower():
                                print(f"[{PLATFORM}] Article requires subscription, skipping")
                                continue

                            # 提取文章内容
                            article = _extract_article_content(page)

                            if article["content"] or article["title"]:
                                samples.append({
                                    "platform": PLATFORM,
                                    "source_url": wechat_url,
                                    "title": article["title"],
                                    "content": article["content"] or article["title"],
                                    "author": article["author"],
                                    "published_at": article["published_at"] or now_iso(),
                                    "collected_at": now_iso(),
                                    "engagement": {
                                        "reads": article["read_count"],
                                        "likes": article["like_count"],
                                    },
                                    "content_type": "article",
                                    "language": "zh",
                                    "search_query": query,
                                })

                        except Exception as e:
                            print(f"[{PLATFORM}] Error processing article {sogou_link}: {e}")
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
            "wechat": {
                "search_queries": ["AI视频评测"],
                "max_samples": 2,
            }
        }
    }
    print(smoke_test(test_config))
    print(collect(test_config, max_samples=2))
