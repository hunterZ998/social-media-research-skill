"""
zhihu.py  –  知乎问题回答采集模块

Strategy
--------
1. 知乎搜索关键词 → 找到相关问题。
2. 进入问题页面 → 提取回答内容。
3. 回答可能有折叠，注意点击"显示全部"。
4. 评论区质量较低，选择性保留。

注意事项
--------
- 知乎有严格的反爬机制，需要 stealth mode。
- 回答可能被折叠，需要点击展开按钮。
- 评论区内容质量相对较低，作为可选补充。
- 知乎搜索页可能需要登录才能看到更多结果。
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

PLATFORM = "zhihu"
ZHIHU_SEARCH_URL = "https://www.zhihu.com/search?type=content&q={query}"
ZHIHU_QUESTION_URL_PATTERN = re.compile(r"https?://www\.zhihu\.com/question/(\d+)")

# 回答相关选择器
ANSWER_SELECTOR = "div.List-item, div.ContentItem.AnswerItem"
ANSWER_CONTENT_SELECTOR = "div.RichContent-inner, span.RichText"
ANSWER_AUTHOR_SELECTOR = "a.UserLink-link"
ANSWER_VOTE_SELECTOR = "button.VoteButton--up"
ANSWER_TIME_SELECTOR = "div.ContentItem-time"
EXPAND_BUTTON_SELECTOR = "button.ContentItem-more, button.RichContent-more"

# ── Helper Functions ───────────────────────────────────────────────────────


def _parse_zhihu_time(time_text: str) -> str:
    """解析知乎时间格式。"""
    if not time_text:
        return now_iso()

    time_text = time_text.strip()

    # 匹配 "2024-01-15" 或 "2024-01-15 08:30"
    match = re.search(r"(\d{4}-\d{2}-\d{2}(?:\s+\d{2}:\d{2})?)", time_text)
    if match:
        time_str = match.group(1)
        try:
            if " " in time_str:
                dt = datetime.strptime(time_str, "%Y-%m-%d %H:%M")
            else:
                dt = datetime.strptime(time_str, "%Y-%m-%d")
            return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        except ValueError:
            pass

    # 相对时间 "3 天前"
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


def _extract_question_urls(page, max_questions: int = 5) -> list[str]:
    """从知乎搜索结果页提取问题 URL。"""
    urls = []
    seen = set()

    for _ in range(3):
        # 搜索结果中的问题链接
        links = page.query_selector_all('a[href*="/question/"]')
        for link in links:
            href = link.get_attribute("href")
            if href:
                # 处理相对链接
                if href.startswith("//"):
                    href = "https:" + href
                elif href.startswith("/"):
                    href = "https://www.zhihu.com" + href

                # 清理 URL，去除跟踪参数
                href = re.sub(r"\?.*", "", href)

                if ZHIHU_QUESTION_URL_PATTERN.search(href) and href not in seen:
                    seen.add(href)
                    urls.append(href)

        if len(urls) >= max_questions:
            break
        page.evaluate("window.scrollBy(0, 800)")
        polite_delay(1.5)

    return urls[:max_questions]


def _expand_answers(page):
    """点击所有'显示全部'按钮，展开折叠的回答。"""
    try:
        expand_buttons = page.query_selector_all(EXPAND_BUTTON_SELECTOR)
        for btn in expand_buttons[:5]:  # 最多展开5个
            try:
                btn_text = btn.inner_text()
                if "显示全部" in btn_text or "展开" in btn_text or "read more" in btn_text.lower():
                    btn.click()
                    polite_delay(0.8)
            except Exception:
                continue
    except Exception:
        pass


def _extract_answers(page, max_answers: int = 5) -> list[dict]:
    """提取知乎问题页面的回答列表。"""
    answers = []

    # 先展开折叠的回答
    _expand_answers(page)

    # 滚动加载更多回答
    for _ in range(3):
        answer_els = page.query_selector_all(ANSWER_SELECTOR)
        if len(answer_els) >= max_answers:
            break
        page.evaluate("window.scrollBy(0, 800)")
        polite_delay(1.5)

    answer_els = page.query_selector_all(ANSWER_SELECTOR)[:max_answers]

    for el in answer_els:
        try:
            # 回答内容
            content_el = el.query_selector(ANSWER_CONTENT_SELECTOR)
            if not content_el:
                # 尝试其他选择器
                content_el = el.query_selector(".RichContent-inner, .RichText, .content")
            text = clean_text(content_el.inner_text() if content_el else "", max_length=500)
            if not text:
                continue

            # 作者
            author_el = el.query_selector(ANSWER_AUTHOR_SELECTOR)
            if not author_el:
                author_el = el.query_selector(".AuthorInfo-name, .user")
            author = clean_text(
                author_el.inner_text() if author_el else "匿名用户",
                max_length=100,
            )

            # 赞同数
            vote_el = el.query_selector(ANSWER_VOTE_SELECTOR)
            if not vote_el:
                vote_el = el.query_selector(".VoteButton--up, .upvote")
            votes = 0
            if vote_el:
                vtext = vote_el.inner_text().strip()
                # 处理 "1.2K" 格式
                match = re.match(r"([\d.]+)([K万]?)", vtext)
                if match:
                    num = float(match.group(1))
                    suffix = match.group(2)
                    if suffix == "K":
                        num *= 1000
                    elif suffix == "万":
                        num *= 10000
                    votes = int(num)
                else:
                    votes = safe_int(vtext)

            # 时间
            time_el = el.query_selector(ANSWER_TIME_SELECTOR)
            if not time_el:
                time_el = el.query_selector(".ContentItem-time, time, .time")
            published = _parse_zhihu_time(time_el.inner_text() if time_el else "")

            answers.append({
                "text": text,
                "author": author,
                "votes": votes,
                "published_at": published,
            })

        except Exception:
            continue

    return answers


def _extract_question_title(page) -> str:
    """提取问题标题。"""
    try:
        title_selectors = [
            "h1.QuestionHeader-title",
            "h1",
            ".QuestionPage-title",
        ]
        for sel in title_selectors:
            title_el = page.query_selector(sel)
            if title_el:
                return clean_text(title_el.inner_text(), max_length=200)
    except Exception:
        pass
    return ""


def _extract_comments_light(page, answer_el, max_comments: int = 2) -> list[dict]:
    """轻量级评论提取（知乎评论质量较低，选择性保留）。"""
    comments = []
    try:
        # 点击评论按钮展开评论区
        comment_btn = answer_el.query_selector("button.ContentItem-action, button.comment-btn")
        if comment_btn:
            comment_btn.click()
            polite_delay(1.5)

        comment_els = answer_el.query_selector_all(".CommentItem, .comment-item")[:max_comments]
        for el in comment_els:
            text_el = el.query_selector(".CommentItem-content, .comment-content")
            author_el = el.query_selector(".CommentItem-username, .user-name")
            if text_el:
                comments.append({
                    "text": clean_text(text_el.inner_text(), max_length=300),
                    "author": clean_text(
                        author_el.inner_text() if author_el else "匿名",
                        max_length=100,
                    ),
                })
    except Exception:
        pass
    return comments


# ── Public API ──────────────────────────────────────────────────────────────


def smoke_test(config: dict) -> dict:
    """知乎平台冒烟测试。"""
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
                search_url = ZHIHU_SEARCH_URL.format(query=quote(test_query))
                page.goto(search_url)
                polite_delay(2.5)

                page_title = page.title()
                if "验证码" in page_title or "captcha" in page_title.lower():
                    result["anti_bot_detected"] = True
                    result["readiness"] = "blocked"
                    result["notes"] = "CAPTCHA detected"
                    return result

                if "登录" in page_title or "login" in page_title.lower():
                    result["login_required"] = True

                # 检查是否有搜索结果
                if page.query_selector('a[href*="/question/"]') or page.query_selector(".List-item"):
                    result["search_works"] = True

                # 测试问题详情页
                question_urls = _extract_question_urls(page, max_questions=1)
                if question_urls:
                    page.goto(question_urls[0])
                    polite_delay(2.5)

                    if page.query_selector("h1") or page.query_selector(".QuestionHeader-title"):
                        result["detail_page_works"] = True

                    # 回答检测
                    try:
                        page.wait_for_selector("div.List-item, div.ContentItem", timeout=10_000)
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
    """知乎数据采集：搜索 → 问题页面 → 回答内容。"""
    samples: list[dict] = []
    platform_cfg = config.get("platforms", {}).get(PLATFORM, {})
    search_queries = platform_cfg.get("search_queries", [])
    max_questions_per_query = min(max_samples, 3)
    max_answers_per_question = min(max_samples * 2, 6)

    with sync_playwright() as p:
        browser, context, page = launch_stealth_browser(p)
        try:
            for query in search_queries:
                if len(samples) >= max_samples:
                    break

                try:
                    # ── Step 1: 搜索 ─────────────────────────────────────
                    search_url = ZHIHU_SEARCH_URL.format(query=quote(query))
                    page.goto(search_url)
                    polite_delay(2.5)

                    # 检查反爬或登录要求
                    page_content = page.content()
                    if "验证码" in page_content:
                        print(f"[{PLATFORM}] CAPTCHA detected, skipping query: {query}")
                        continue
                    if "登录知乎" in page_content and not page.query_selector('a[href*="/question/"]'):
                        print(f"[{PLATFORM}] Login required, skipping query: {query}")
                        continue

                    question_urls = _extract_question_urls(page, max_questions=max_questions_per_query)
                    if not question_urls:
                        continue

                    # ── Step 2: 逐个问题提取回答 ────────────────────────
                    for question_url in question_urls:
                        if len(samples) >= max_samples:
                            break

                        try:
                            page.goto(question_url)
                            polite_delay(2.5)

                            question_title = _extract_question_title(page)

                            # 提取回答
                            answers = _extract_answers(page, max_answers=max_answers_per_question)
                            for answer in answers:
                                if len(samples) >= max_samples:
                                    break

                                samples.append({
                                    "platform": PLATFORM,
                                    "source_url": question_url,
                                    "title": question_title,
                                    "content": answer["text"],
                                    "author": answer["author"],
                                    "published_at": answer["published_at"],
                                    "collected_at": now_iso(),
                                    "engagement": {
                                        "upvotes": answer["votes"],
                                        "comments": 0,
                                    },
                                    "content_type": "article",  # 知乎回答较长，视为文章
                                    "language": "zh",
                                    "search_query": query,
                                })

                        except Exception as e:
                            print(f"[{PLATFORM}] Error processing question {question_url}: {e}")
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
            "zhihu": {
                "search_queries": ["AI视频"],
                "max_samples": 2,
            }
        }
    }
    print(smoke_test(test_config))
    print(collect(test_config, max_samples=2))
