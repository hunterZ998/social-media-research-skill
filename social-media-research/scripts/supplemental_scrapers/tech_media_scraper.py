#!/usr/bin/env python3
"""
Tech Media Scraper for AI Product Research
===========================================
Scrapes known tech-media sites for articles related to AI video products.
Supports both English and Chinese tech media with keyword filtering.

Usage:
    python3 tech_media_scraper.py --sites techcrunch,theverge --max-articles 10 --output tech_media.csv
    python3 tech_media_scraper.py --all-sites --max-articles 20 --format json
"""

import argparse
import asyncio
import csv
import json
import logging
import os
import random
import sys
import time
from datetime import datetime
from typing import Any, Optional
from urllib.parse import urljoin, urlparse

from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeout, Page

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("tech_media_scraper")

# ---------------------------------------------------------------------------
# Site configurations
# ---------------------------------------------------------------------------
SITE_CONFIGS: dict[str, dict[str, Any]] = {
    # ---- English sites ----------------------------------------------------
    "techcrunch": {
        "base_url": "https://techcrunch.com",
        "search_url": "https://techcrunch.com/?s={query}",
        "query": "AI+video",
        "language": "en",
        "selectors": {
            "article_list": "article.post-block",
            "title": "h2.post-block__title a, h3 a",
            "link": "h2.post-block__title a, h3 a",
            "excerpt": "div.post-block__content p, div.post-excerpt",
            "date": "time, span.tc--timestamp",
            "author": "span.byline a, a[rel='author']",
        },
        "next_page_selector": "a.next.page-numbers",
        "paginated_url": "https://techcrunch.com/page/{page}/?s={query}",
    },
    "theverge": {
        "base_url": "https://www.theverge.com",
        "search_url": "https://www.theverge.com/search?q={query}",
        "query": "AI+video+generation",
        "language": "en",
        "selectors": {
            "article_list": "div.duet--content-cards--content-card, li.group",
            "title": "h2 a, a[data-testid='Heading']",
            "link": "h2 a, a[data-testid='Heading']",
            "excerpt": "p.duet--article--dangerously-set-inner-html, p.truncate",
            "date": "time, span[data-testid='DisplayDate']",
            "author": "a[href*='/authors/'], span.text-gray-31",
        },
        "next_page_selector": "a[aria-label='Next page']",
        "paginated_url": None,
    },
    "arstechnica": {
        "base_url": "https://arstechnica.com",
        "search_url": "https://arstechnica.com/search/?query={query}",
        "query": "AI+video",
        "language": "en",
        "selectors": {
            "article_list": "li.article, article",
            "title": "h2 a, h3 a",
            "link": "h2 a, h3 a",
            "excerpt": "p.excerpt, div.excerpt",
            "date": "time, span.date",
            "author": "span.author a, a[rel='author']",
        },
        "next_page_selector": "a.next",
        "paginated_url": None,
    },
    "venturebeat": {
        "base_url": "https://venturebeat.com",
        "search_url": "https://venturebeat.com/?s={query}",
        "query": "AI+video",
        "language": "en",
        "selectors": {
            "article_list": "article.article-display, div.article-content",
            "title": "h2.entry-title a, a.article-header__title",
            "link": "h2.entry-title a, a.article-header__title",
            "excerpt": "div.entry-content p, p.article-excerpt",
            "date": "time.entry-date, span.article-date",
            "author": "a[rel='author'], span.article-author",
        },
        "next_page_selector": "a.next.page-numbers",
        "paginated_url": None,
    },
    "zdnet": {
        "base_url": "https://www.zdnet.com",
        "search_url": "https://www.zdnet.com/search/?q={query}",
        "query": "AI+video+generation",
        "language": "en",
        "selectors": {
            "article_list": "div.item, article",
            "title": "h3 a, h2 a",
            "link": "h3 a, h2 a",
            "excerpt": "p.dek, div.summary",
            "date": "span.meta, time, span.date",
            "author": "span.byline a, a[rel='author']",
        },
        "next_page_selector": "a[aria-label='Next page'], a.next",
        "paginated_url": None,
    },
    # ---- Chinese sites ----------------------------------------------------
    "36kr": {
        "base_url": "https://36kr.com",
        "search_url": "https://36kr.com/search/articles/{query}",
        "query": "AI视频",
        "language": "zh",
        "selectors": {
            "article_list": "div.search-result-list > div, div.article-item",
            "title": "a.article-title, a.title-text, h4 a",
            "link": "a.article-title, a.title-text, h4 a",
            "excerpt": "div.article-desc, p.desc",
            "date": "span.time, span.publish-time",
            "author": "span.author-name, a.author",
        },
        "next_page_selector": "a.next, a.page-next",
        "paginated_url": "https://36kr.com/search/articles/{query}/{page}",
    },
    "pingwest": {
        "base_url": "https://www.pingwest.com",
        "search_url": "https://www.pingwest.com/search?q={query}",
        "query": "AI视频",
        "language": "zh",
        "selectors": {
            "article_list": "div.item, article.item",
            "title": "h3.title a, h2 a",
            "link": "h3.title a, h2 a",
            "excerpt": "p.description, div.desc",
            "date": "span.time, time",
            "author": "span.author, a.author",
        },
        "next_page_selector": "a.next, a.pagination-next",
        "paginated_url": None,
    },
    "ifanr": {
        "base_url": "https://www.ifanr.com",
        "search_url": "https://www.ifanr.com/search?q={query}",
        "query": "AI视频",
        "language": "zh",
        "selectors": {
            "article_list": "div.article-item, div.o-article-card",
            "title": "h3 a, a.title",
            "link": "h3 a, a.title",
            "excerpt": "div.article-excerpt, p.excerpt",
            "date": "span.time, time",
            "author": "span.author, a.author",
        },
        "next_page_selector": "a.next, a.page-next",
        "paginated_url": None,
    },
    "leiphone": {
        "base_url": "https://www.leiphone.com",
        "search_url": "https://www.leiphone.com/search?q={query}",
        "query": "AI视频",
        "language": "zh",
        "selectors": {
            "article_list": "div.lph-search-result-item, div.article-item",
            "title": "h3 a, a.title, h2 a",
            "link": "h3 a, a.title, h2 a",
            "excerpt": "p.desc, div.desc",
            "date": "span.time, time",
            "author": "span.author, a.author",
        },
        "next_page_selector": "a.next, a.page-next",
        "paginated_url": None,
    },
}

# ---------------------------------------------------------------------------
# Keywords for filtering AI video-related articles
# ---------------------------------------------------------------------------
AI_VIDEO_KEYWORDS = [
    "ai video", "video generation", "视频生成", "文生视频",
    "text to video", "image to video", "图生视频", "ai视频",
    "video ai", "生成视频", "sora", "pika", "runway",
]

# ---------------------------------------------------------------------------
# Stealth helpers
# ---------------------------------------------------------------------------
STEALTH_INIT_SCRIPT = """
    Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
    window.chrome = { runtime: {} };
    Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] });
    Object.defineProperty(navigator, 'languages', { get: () => ['en-US', 'en'] });
    const originalQuery = window.navigator.permissions.query;
    window.navigator.permissions.query = (parameters) => (
        parameters.name === 'notifications' ?
        Promise.resolve({ state: Notification.permission }) :
        originalQuery(parameters)
    );
"""

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/126.0.0.0 Safari/537.36"
)

# ---------------------------------------------------------------------------
# Utils
# ---------------------------------------------------------------------------
def random_delay(min_sec: float = 2.0, max_sec: float = 5.0) -> None:
    """Sleep for a random duration between min_sec and max_sec."""
    time.sleep(random.uniform(min_sec, max_sec))


def extract_domain(url: str) -> str:
    """Extract the domain name from a URL."""
    try:
        parsed = urlparse(url if url.startswith("http") else f"https://{url}")
        netloc = parsed.netloc or parsed.path
        return netloc.lower().removeprefix("www.")
    except Exception:
        return ""


def flatten_record(record: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    """Flatten nested dicts for CSV output."""
    flat: dict[str, Any] = {}
    for key, value in record.items():
        full_key = f"{prefix}{key}" if not prefix else f"{prefix}_{key}"
        if isinstance(value, dict):
            flat.update(flatten_record(value, full_key))
        else:
            flat[full_key] = value
    return flat


def is_ai_video_related(text: str) -> bool:
    """Check if text contains AI video-related keywords."""
    text_lower = text.lower()
    return any(kw.lower() in text_lower for kw in AI_VIDEO_KEYWORDS)


def normalize_url(link: str, base_url: str) -> str:
    """Normalize relative URLs to absolute URLs."""
    if not link:
        return ""
    if link.startswith("http"):
        return link
    return urljoin(base_url, link)


# ---------------------------------------------------------------------------
# Browser
# ---------------------------------------------------------------------------
async def launch_browser() -> tuple[Any, Any, Page]:
    """Launch Playwright with stealth settings."""
    pw = await async_playwright().start()
    browser = await pw.chromium.launch(
        headless=True,
        args=[
            "--disable-blink-features=AutomationControlled",
            "--disable-dev-shm-usage",
            "--no-sandbox",
        ],
    )
    context = await browser.new_context(
        user_agent=USER_AGENT,
        viewport={"width": 1920, "height": 1080},
        locale="en-US",
        timezone_id="America/New_York",
    )
    await context.add_init_script(STEALTH_INIT_SCRIPT)
    page = await context.new_page()
    return pw, browser, page


# ---------------------------------------------------------------------------
# Site-specific scrapers
# ---------------------------------------------------------------------------
async def scrape_site(
    page: Page,
    site_key: str,
    config: dict[str, Any],
    max_articles: int,
    retries: int = 3,
) -> list[dict[str, Any]]:
    """Scrape a single tech media site."""
    results: list[dict[str, Any]] = []
    selectors = config["selectors"]
    base_url = config["base_url"]
    language = config.get("language", "en")
    query = config["query"]

    # Build initial search URL
    search_url = config["search_url"].format(query=query)
    current_page = 1

    for attempt in range(1, retries + 1):
        try:
            logger.info(f"[{site_key}] Fetching search page (attempt {attempt}): {search_url}")
            await page.goto(search_url, wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(random.uniform(2, 4))

            # Handle cookie consents
            await dismiss_cookie_consents(page)

            # Extract articles across pages
            while len(results) < max_articles:
                articles = await page.query_selector_all(selectors["article_list"])
                logger.info(f"[{site_key}] Page {current_page}: Found {len(articles)} article elements")

                if not articles:
                    # Try fallback: generic article selectors
                    for fallback in ["article", "div.post", "div.item", "div.card"]:
                        articles = await page.query_selector_all(fallback)
                        if articles:
                            logger.info(f"[{site_key}] Fallback: found {len(articles)} with '{fallback}'")
                            break

                for article in articles:
                    if len(results) >= max_articles:
                        break

                    try:
                        record = await parse_article(
                            article, selectors, base_url, site_key, language
                        )
                        if record and record.get("title") and record.get("source_url"):
                            # Filter: only keep product-related articles
                            full_text = f"{record.get('title', '')} {record.get('content', '')}"
                            if is_ai_video_related(full_text):
                                results.append(record)
                                logger.debug(f"[{site_key}] Added: {record['title'][:60]}...")
                            else:
                                logger.debug(f"[{site_key}] Skipped (not AI video-related): {record['title'][:60]}")
                    except Exception as exc:
                        logger.debug(f"[{site_key}] Error parsing article: {exc}")
                        continue

                # Check for next page
                next_page_el = await page.query_selector(config.get("next_page_selector", ""))
                if not next_page_el:
                    logger.info(f"[{site_key}] No next page found, stopping.")
                    break

                # Navigate to next page
                next_href = await next_page_el.get_attribute("href")
                if not next_href:
                    break

                next_url = normalize_url(next_href, base_url)
                current_page += 1
                logger.info(f"[{site_key}] Navigating to page {current_page}: {next_url}")
                await page.goto(next_url, wait_until="domcontentloaded", timeout=30000)
                await asyncio.sleep(random.uniform(2, 5))

            return results

        except PlaywrightTimeout:
            logger.warning(f"[{site_key}] Timeout, attempt {attempt}")
            if attempt == retries:
                return results
            await asyncio.sleep(2 ** attempt)
        except Exception as exc:
            logger.error(f"[{site_key}] Error: {exc}")
            if attempt == retries:
                return results
            await asyncio.sleep(2 ** attempt)

    return results


async def parse_article(
    article: Any,
    selectors: dict[str, str],
    base_url: str,
    site_key: str,
    language: str,
) -> dict[str, Any]:
    """Parse a single article element into a record."""
    # Title
    title = ""
    for title_sel in selectors["title"].split(", "):
        el = await article.query_selector(title_sel)
        if el:
            title = (await el.inner_text() or "").strip()
            if title:
                break

    # Link
    link = ""
    for link_sel in selectors["link"].split(", "):
        el = await article.query_selector(link_sel)
        if el:
            href = await el.get_attribute("href") or ""
            if href:
                link = normalize_url(href, base_url)
                break

    # Excerpt
    excerpt = ""
    for excerpt_sel in selectors["excerpt"].split(", "):
        el = await article.query_selector(excerpt_sel)
        if el:
            excerpt = (await el.inner_text() or "").strip()
            if excerpt:
                break

    # Date
    date_str = ""
    for date_sel in selectors["date"].split(", "):
        el = await article.query_selector(date_sel)
        if el:
            # Try datetime attribute first
            date_str = await el.get_attribute("datetime") or ""
            if not date_str:
                date_str = (await el.inner_text() or "").strip()
            if date_str:
                break

    # Author
    author = ""
    for author_sel in selectors["author"].split(", "):
        el = await article.query_selector(author_sel)
        if el:
            author = (await el.inner_text() or "").strip()
            if author:
                break

    return {
        "platform": "tech_media",
        "source_url": link,
        "title": title,
        "content": excerpt,
        "author": author,
        "published_at": date_str,
        "source_site": site_key,
        "language": language,
    }


async def dismiss_cookie_consents(page: Page) -> None:
    """Try to dismiss common cookie consent banners."""
    consent_selectors = [
        'button:has-text("Accept")',
        'button:has-text("Accept all")',
        'button:has-text("I Accept")',
        'button:has-text("Allow All")',
        'button:has-text("Agree")',
        'button:has-text("OK")',
        'button:has-text("Reject all")',
        'button:has-text("拒绝")',
        'button:has-text("接受")',
        'button:has-text("同意")',
        '[aria-label="Accept"]',
        '[aria-label="Close"]',
    ]
    for sel in consent_selectors:
        try:
            btn = await page.query_selector(sel)
            if btn:
                await btn.click()
                await asyncio.sleep(0.5)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Main workflow
# ---------------------------------------------------------------------------
async def run_scraper(
    site_keys: list[str],
    max_articles: int,
    output_path: str,
    output_format: str,
) -> None:
    """Run the full scraping workflow across multiple sites."""
    pw, browser, page = await launch_browser()
    all_results: list[dict[str, Any]] = []

    try:
        for site_key in site_keys:
            if site_key not in SITE_CONFIGS:
                logger.warning(f"Unknown site: {site_key}, skipping.")
                continue

            config = SITE_CONFIGS[site_key]
            logger.info(f"=== Scraping site: {site_key} ({config['language']}) ===")

            results = await scrape_site(page, site_key, config, max_articles)
            all_results.extend(results)
            logger.info(f"[{site_key}] Collected {len(results)} AI video-related articles")

            random_delay(3, 6)
    finally:
        await browser.close()
        await pw.stop()

    logger.info(f"Total articles collected: {len(all_results)}")

    # Write output
    os.makedirs(os.path.dirname(output_path) if os.path.dirname(output_path) else ".", exist_ok=True)

    if output_format == "json":
        with open(output_path, "w", encoding="utf-8") as fh:
            json.dump(all_results, fh, ensure_ascii=False, indent=2)
    else:
        if not all_results:
            fieldnames = [
                "platform", "source_url", "title", "content",
                "author", "published_at", "source_site", "language",
            ]
            with open(output_path, "w", encoding="utf-8", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=fieldnames)
                writer.writeheader()
        else:
            flat_records = [flatten_record(r) for r in all_results]
            fieldnames = list(flat_records[0].keys())
            with open(output_path, "w", encoding="utf-8", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(flat_records)

    logger.info(f"Output written to: {output_path}")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Tech media scraper for AI product research",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python3 tech_media_scraper.py --sites techcrunch,theverge --max-articles 10
  python3 tech_media_scraper.py --all-sites --max-articles 20 --format json
  python3 tech_media_scraper.py --sites 36kr,pingwest --max-articles 15
        """.strip(),
    )
    parser.add_argument(
        "--sites",
        type=str,
        help="Comma-separated list of site keys to scrape",
    )
    parser.add_argument(
        "--all-sites",
        action="store_true",
        help="Scrape all configured sites",
    )
    parser.add_argument(
        "--max-articles",
        type=int,
        default=10,
        help="Maximum articles to collect per site (default: 10)",
    )
    parser.add_argument(
        "--output",
        type=str,
        default="tech_media_results.csv",
        help="Output file path (default: tech_media_results.csv)",
    )
    parser.add_argument(
        "--format",
        choices=["csv", "json"],
        default="csv",
        help="Output format (default: csv)",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable debug-level logging",
    )
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    if args.debug:
        logger.setLevel(logging.DEBUG)

    # Resolve site list
    if args.all_sites:
        site_keys = list(SITE_CONFIGS.keys())
    elif args.sites:
        site_keys = [s.strip() for s in args.sites.split(",")]
    else:
        # Default: scrape a subset of popular sites
        site_keys = ["techcrunch", "theverge", "36kr", "ifanr"]

    if not site_keys:
        logger.error("No sites specified. Use --sites or --all-sites.")
        sys.exit(1)

    logger.info(f"Sites to scrape: {site_keys}")
    logger.info(f"Max articles per site: {args.max_articles}")
    logger.info(f"Output: {args.output} ({args.format})")

    asyncio.run(run_scraper(site_keys, args.max_articles, args.output, args.format))


if __name__ == "__main__":
    main()
