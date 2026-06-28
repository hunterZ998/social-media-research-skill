"""
xiaohongshu.py  –  小红书笔记采集模块

Strategy
--------
1. 打开搜索页: https://www.xiaohongshu.com/search_result?keyword=<关键词>
2. 读取首屏可见卡片坐标。
3. 通过 Playwright 点击卡片（模拟真实用户）。
4. 进入详情页（URL 含 xsec_token 和 xsec_source=pc_search）。
5. 提取 .note-content 或 .note-text。
6. 返回搜索页继续下一张。

禁忌
----
- **不要** 直接打开 /explore/... URL，容易 404。
- **不要** 使用快速连续请求，容易触发反爬。
- 必须通过搜索页 → 点击卡片的完整用户路径。

注意事项
--------
- 小红书反爬极其严格，需要最强的 stealth 配置。
- 详情页 URL 中的 xsec_token 是临时的，不能复用。
- 笔记可能包含图片（文字在图片上），这种情况只能提取标题。
"""

from __future__ import annotations

import re
import time
import random
from typing import Any
from datetime import datetime, timezone
from urllib.parse import quote

from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

from platforms import polite_delay, now_iso, clean_text, safe_int, launch_stealth_browser

# ── Constants ──────────────────────────────────────────────────────────────

PLATFORM = "xiaohongshu"
XHS_SEARCH_URL = "https://www.xiaohongshu.com/search_result?keyword={keyword}&source=web_search_result"

# 笔记卡片选择器
NOTE_CARD_SELECTOR = "section.note-item, div.note-item, a[href*='/explore/']"
# 笔记内容选择器
NOTE_CONTENT_SELECTOR = "div.note-content span, div.note-text span, .content span, .desc span"
NOTE_TITLE_SELECTOR = "div#detail-title, h1.title, .note-title"
NOTE_AUTHOR_SELECTOR = "a.username span, .author-name, .user-name"
NOTE_LIKE_SELECTOR = "span.like-wrapper span.count, .like-count, span#like-count"
NOTE_DATE_SELECTOR = "span.date, time, .publish-time"

# ── Helper Functions ───────────────────────────────────────────────────────


def _parse_xhs_time(time_text: str) -> str:
    """解析小红书时间格式。"""
    if not time_text:
        return now_iso()

    time_text = time_text.strip()

    # 绝对时间 "2024-01-15" 或 "01-15"
    match = re.search(r"(\d{4}-)?(\d{2}-\d{2})", time_text)
    if match:
        year = match.group(1) or f"{datetime.now().year}-"
        date_str = year + match.group(2)
        try:
            dt = datetime.strptime(date_str, "%Y-%m-%d")
            return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            pass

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


def _find_visible_cards(page) -> list:
    """查找首屏可见的笔记卡片元素。"""
    cards = []

    # 尝试多种选择器
    selectors = [
        "section.note-item",
        "div.note-item",
        "div[class*='note'][class*='item']",
        "a[href*='/explore/']",
        "div.feed-card",
        "div.card",
    ]

    for sel in selectors:
        try:
            elements = page.query_selector_all(sel)
            for el in elements:
                # 检查元素是否可见
                is_visible = page.evaluate(
                    "el => {"
                    "  const rect = el.getBoundingClientRect();"
                    "  return rect.top >= 0 && rect.top < window.innerHeight && rect.width > 0;"
                    "}",
                    el,
                )
                if is_visible:
                    cards.append(el)
            if cards:
                break
        except Exception:
            continue

    return cards


def _extract_note_from_detail(page) -> dict:
    """从笔记详情页提取内容。"""
    note = {
        "title": "",
        "content": "",
        "author": "",
        "published_at": "",
        "likes": 0,
        "url": page.url,
    }

    try:
        # 等待内容加载
        page.wait_for_load_state("networkidle", timeout=15_000)
        polite_delay(2)

        # 标题
        title_selectors = [
            'div#detail-title',
            "h1.title",
            ".note-title",
            "div[class*='title']",
        ]
        for sel in title_selectors:
            title_el = page.query_selector(sel)
            if title_el:
                note["title"] = clean_text(title_el.inner_text(), max_length=200)
                if note["title"]:
                    break

        # 内容
        content_selectors = [
            "div.note-content span",
            "div.note-text span",
            ".content span",
            ".desc span",
            "div#detail-desc span",
            "div.note-content",
            "div.note-text",
            "div.content",
            "div.desc",
        ]
        for sel in content_selectors:
            content_el = page.query_selector(sel)
            if content_el:
                note["content"] = clean_text(content_el.inner_text(), max_length=500)
                if note["content"]:
                    break

        # 作者
        author_selectors = [
            "a.username span",
            ".author-name",
            ".user-name",
            "a[href*='/user/'] span",
        ]
        for sel in author_selectors:
            author_el = page.query_selector(sel)
            if author_el:
                note["author"] = clean_text(author_el.inner_text(), max_length=100)
                if note["author"]:
                    break

        # 点赞数
        like_selectors = [
            "span.like-wrapper span.count",
            ".like-count",
            "span#like-count",
            "span[class*='like'] span[class*='count']",
        ]
        for sel in like_selectors:
            like_el = page.query_selector(sel)
            if like_el:
                ltext = like_el.inner_text()
                match = re.search(r"([\d.]+)([万w]?)", ltext)
                if match:
                    num = float(match.group(1))
                    if match.group(2) in ("万", "w"):
                        num *= 10000
                    note["likes"] = int(num)
                    break

        # 发布时间
        date_selectors = [
            "span.date",
            "time",
            ".publish-time",
            "span[class*='time']",
            "span[class*='date']",
        ]
        for sel in date_selectors:
            date_el = page.query_selector(sel)
            if date_el:
                note["published_at"] = _parse_xhs_time(date_el.inner_text())
                if note["published_at"]:
                    break

    except Exception:
        pass

    return note


# ── Public API ──────────────────────────────────────────────────────────────


def smoke_test(config: dict) -> dict:
    """小红书平台冒烟测试。"""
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
                test_query = "AI工具"
                search_url = XHS_SEARCH_URL.format(keyword=quote(test_query))
                page.goto(search_url)
                polite_delay(3)

                page_title = page.title()
                page_content = page.content()

                # 检查反爬
                if "验证码" in page_content or "captcha" in page_content.lower():
                    result["anti_bot_detected"] = True
                    result["readiness"] = "blocked"
                    result["notes"] = "CAPTCHA detected"
                    return result

                if "登录" in page_content or "login" in page_content.lower():
                    result["login_required"] = True

                # 检查是否有笔记卡片
                cards = _find_visible_cards(page)
                if cards:
                    result["search_works"] = True

                # 测试点击卡片进入详情
                if cards:
                    try:
                        cards[0].click()
                        polite_delay(3)

                        # 等待详情页加载
                        page.wait_for_load_state("networkidle", timeout=15_000)

                        # 检查是否在详情页
                        if "/explore/" in page.url or "note" in page.url:
                            result["detail_page_works"] = True

                        # 检查内容
                        note_data = _extract_note_from_detail(page)
                        if note_data["content"] or note_data["title"]:
                            result["comments_or_transcript_works"] = True

                        # 返回搜索页
                        page.goto(search_url)
                        polite_delay(2)

                    except Exception as e:
                        result["notes"] = f"Detail page test failed: {str(e)[:200]}"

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
    """小红书数据采集：搜索页 → 点击卡片 → 详情页 → 返回。

    **重要**: 必须使用搜索页点击卡片策略，不能直接打开笔记 URL。
    """
    samples: list[dict] = []
    platform_cfg = config.get("platforms", {}).get(PLATFORM, {})
    search_queries = platform_cfg.get("search_queries", [])
    max_notes_per_query = min(max_samples, 4)

    with sync_playwright() as p:
        browser, context, page = launch_stealth_browser(p)
        try:
            for query in search_queries:
                if len(samples) >= max_samples:
                    break

                try:
                    # ── Step 1: 打开搜索页 ─────────────────────────────
                    search_url = XHS_SEARCH_URL.format(keyword=quote(query))
                    page.goto(search_url)
                    polite_delay(3)

                    # 检查反爬
                    page_content = page.content()
                    if "验证码" in page_content:
                        print(f"[{PLATFORM}] CAPTCHA detected, skipping query: {query}")
                        continue
                    if "登录" in page_content and not _find_visible_cards(page):
                        print(f"[{PLATFORM}] Login required, skipping query: {query}")
                        continue

                    # ── Step 2: 逐个点击卡片 ───────────────────────────
                    notes_collected = 0
                    scroll_attempts = 0
                    max_scroll = 5

                    while notes_collected < max_notes_per_query and scroll_attempts < max_scroll:
                        if len(samples) >= max_samples:
                            break

                        # 查找可见卡片
                        cards = _find_visible_cards(page)
                        if not cards or notes_collected >= len(cards):
                            # 滚动加载更多
                            page.evaluate("window.scrollBy(0, 500)")
                            polite_delay(2)
                            scroll_attempts += 1
                            continue

                        # 点击当前卡片
                        card = cards[notes_collected]
                        try:
                            # 模拟真实用户：先hover再点击
                            card.hover()
                            polite_delay(0.5)
                            card.click()
                            polite_delay(3)

                            # 等待详情页加载
                            page.wait_for_load_state("networkidle", timeout=15_000)

                            # ── Step 3: 提取详情页内容 ─────────────────
                            note_data = _extract_note_from_detail(page)

                            if note_data["content"] or note_data["title"]:
                                samples.append({
                                    "platform": PLATFORM,
                                    "source_url": note_data["url"],
                                    "title": note_data["title"],
                                    "content": note_data["content"] or note_data["title"],
                                    "author": note_data["author"],
                                    "published_at": note_data["published_at"] or now_iso(),
                                    "collected_at": now_iso(),
                                    "engagement": {
                                        "likes": note_data["likes"],
                                        "collects": 0,
                                        "shares": 0,
                                    },
                                    "content_type": "post",
                                    "language": "zh",
                                    "search_query": query,
                                })
                                notes_collected += 1

                            # ── Step 4: 返回搜索页 ─────────────────────
                            page.go_back()
                            polite_delay(2.5)

                        except Exception as e:
                            print(f"[{PLATFORM}] Error clicking card: {e}")
                            # 尝试返回搜索页
                            try:
                                page.goto(search_url)
                                polite_delay(2.5)
                            except Exception:
                                pass
                            notes_collected += 1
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
            "xiaohongshu": {
                "search_queries": ["AI工具"],
                "max_samples": 2,
            }
        }
    }
    print(smoke_test(test_config))
    print(collect(test_config, max_samples=2))
