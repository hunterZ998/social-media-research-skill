#!/usr/bin/env python3
"""
Google Search Scraper for AI Product Research
=============================================
Searches Google for AI product reviews, comparisons, and tutorials.
Extracts search results with title, link, snippet, source domain, rank, and page.

Usage:
    python3 google_search_scraper.py --queries "AI video generator review" --pages 3 --output google_search.csv
    python3 google_search_scraper.py --queries-file queries.json --pages 5 --format json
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
from urllib.parse import quote_plus, urlparse

from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeout, Page

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("google_search_scraper")

# ---------------------------------------------------------------------------
# Default search queries
# ---------------------------------------------------------------------------
DEFAULT_SEARCH_QUERIES = [
    "AI video generator review 2026",
    "AI video tool comparison",
    "AI video generator user experience",
    "AI video tutorial benchmark",
    "AI video quality test",
]

# ---------------------------------------------------------------------------
# Known large tech-media domains to tag in output (optional filter)
# ---------------------------------------------------------------------------
KNOWN_TECH_DOMAINS = {
    "techcrunch.com",
    "theverge.com",
    "arstechnica.com",
    "venturebeat.com",
    "zdnet.com",
    "wired.com",
    "engadget.com",
    "cnet.com",
    "gizmodo.com",
    "digitaltrends.com",
    "36kr.com",
    "pingwest.com",
    "ifanr.com",
    "leiphone.com",
    "sspai.com",
    "jiqizhixin.com",
    "syncedreview.com",
    "reddit.com",
    "youtube.com",
    "x.com",
    "twitter.com",
    "medium.com",
    "producthunt.com",
    "github.com",
}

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
    """Flatten nested dicts for CSV output (e.g. engagement.likes -> engagement_likes)."""
    flat: dict[str, Any] = {}
    for key, value in record.items():
        full_key = f"{prefix}{key}" if not prefix else f"{prefix}_{key}"
        if isinstance(value, dict):
            flat.update(flatten_record(value, full_key))
        else:
            flat[full_key] = value
    return flat


# ---------------------------------------------------------------------------
# Core scraping logic
# ---------------------------------------------------------------------------
async def launch_browser() -> tuple[Any, Any, Page]:
    """Launch Playwright with stealth settings and return (playwright, browser, page)."""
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


async def scrape_google_search_page(
    page: Page,
    query: str,
    page_num: int,
    retries: int = 3,
) -> list[dict[str, Any]]:
    """Scrape a single Google search results page (10 results per page)."""
    results: list[dict[str, Any]] = []
    start_index = (page_num - 1) * 10  # Google uses 0, 10, 20...
    encoded_query = quote_plus(query)
    url = f"https://www.google.com/search?q={encoded_query}&start={start_index}"

    for attempt in range(1, retries + 1):
        try:
            logger.info(f"[Attempt {attempt}] Fetching page {page_num} for query: {query}")
            await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(random.uniform(2, 4))

            # Dismiss cookie consent if present
            try:
                consent_btn = await page.query_selector('button:has-text("Reject all")')
                if consent_btn:
                    await consent_btn.click()
                    await asyncio.sleep(1)
            except Exception:
                pass

            # Extract search results - handle both current and legacy selectors
            selectors = [
                "div[data-hveid] div[data-sokoban-container] div.g",  # current
                "div.g",  # generic
                "div.srKDX",  # alternative
                "div[data-sokoban-container]",  # another variant
                "div.tF2Cxc",  # legacy
            ]

            containers = []
            for sel in selectors:
                containers = await page.query_selector_all(sel)
                if containers:
                    logger.debug(f"Found {len(containers)} results with selector: {sel}")
                    break

            for rank_offset, container in enumerate(containers):
                try:
                    # Extract title
                    title = ""
                    for title_sel in ["h3", "a h3", "h3.LC20lb", "div.ellip"]:
                        title_el = await container.query_selector(title_sel)
                        if title_el:
                            title = await title_el.inner_text() or ""
                            title = title.strip()
                            if title:
                                break

                    # Extract link
                    link = ""
                    for link_sel in ["a[href]", "a"]:
                        link_el = await container.query_selector(link_sel)
                        if link_el:
                            href = await link_el.get_attribute("href") or ""
                            if href and href.startswith("http"):
                                link = href
                                break

                    # Skip if no valid link
                    if not link:
                        continue

                    # Extract snippet
                    snippet = ""
                    for snippet_sel in [
                        "div.VwiC3b",
                        "span.aCOpRe",
                        "div.s3v94d",
                        "div.IsZvec",
                        "div[style*='-webkit-line-clamp']",
                    ]:
                        snippet_el = await container.query_selector(snippet_sel)
                        if snippet_el:
                            snippet = await snippet_el.inner_text() or ""
                            snippet = snippet.strip()
                            if snippet:
                                break

                    # Fallback: get all text content
                    if not snippet:
                        snippet = (await container.inner_text() or "").strip()
                        # Clean up - remove title from snippet
                        if title and snippet.startswith(title):
                            snippet = snippet[len(title):].strip()

                    domain = extract_domain(link)

                    results.append({
                        "platform": "google_search",
                        "source_url": link,
                        "title": title,
                        "content": snippet,
                        "source_site": domain,
                        "search_query": query,
                        "rank": (page_num - 1) * 10 + rank_offset + 1,
                        "page": page_num,
                    })
                except Exception as exc:
                    logger.debug(f"Error parsing search result item: {exc}")
                    continue

            logger.info(f"Extracted {len(results)} results from page {page_num} for query '{query}'")
            return results

        except PlaywrightTimeout:
            logger.warning(f"Timeout on page {page_num}, attempt {attempt}")
            if attempt == retries:
                return results
            await asyncio.sleep(2 ** attempt)
        except Exception as exc:
            logger.error(f"Error on page {page_num}, attempt {attempt}: {exc}")
            if attempt == retries:
                return results
            await asyncio.sleep(2 ** attempt)

    return results


async def run_scraper(
    queries: list[str],
    max_pages: int,
    output_path: str,
    output_format: str,
) -> None:
    """Run the full scraping workflow."""
    pw, browser, page = await launch_browser()
    all_results: list[dict[str, Any]] = []

    try:
        for query in queries:
            logger.info(f"=== Processing query: {query} ===")
            for page_num in range(1, max_pages + 1):
                results = await scrape_google_search_page(page, query, page_num)
                if not results:
                    logger.info(f"No results on page {page_num}, stopping pagination for this query.")
                    break
                all_results.extend(results)
                random_delay(2, 5)
            random_delay(3, 6)
    finally:
        await browser.close()
        await pw.stop()

    logger.info(f"Total results collected: {len(all_results)}")

    # Write output
    os.makedirs(os.path.dirname(output_path) if os.path.dirname(output_path) else ".", exist_ok=True)

    if output_format == "json":
        with open(output_path, "w", encoding="utf-8") as fh:
            json.dump(all_results, fh, ensure_ascii=False, indent=2)
    else:
        if not all_results:
            # Write empty CSV with headers
            fieldnames = [
                "platform", "source_url", "title", "content",
                "source_site", "search_query", "rank", "page",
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
        description="Google Search scraper for AI product research",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python3 google_search_scraper.py --queries "AI video review" --pages 3
  python3 google_search_scraper.py --queries-file queries.json --pages 5 --format json
  python3 google_search_scraper.py --output google_search_results.csv
        """.strip(),
    )
    parser.add_argument(
        "--queries",
        nargs="+",
        help="One or more search queries (space-separated)",
    )
    parser.add_argument(
        "--queries-file",
        type=str,
        help="JSON file containing a list of search queries",
    )
    parser.add_argument(
        "--pages",
        type=int,
        default=3,
        help="Maximum number of search result pages to scrape per query (default: 3)",
    )
    parser.add_argument(
        "--output",
        type=str,
        default="google_search_results.csv",
        help="Output file path (default: google_search_results.csv)",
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

    # Resolve queries
    queries: list[str] = []
    if args.queries_file:
        with open(args.queries_file, "r", encoding="utf-8") as fh:
            data = json.load(fh)
            queries = data if isinstance(data, list) else data.get("queries", [])
    elif args.queries:
        queries = args.queries
    else:
        queries = DEFAULT_SEARCH_QUERIES

    if not queries:
        logger.error("No search queries provided. Use --queries or --queries-file.")
        sys.exit(1)

    logger.info(f"Queries to process: {queries}")
    logger.info(f"Max pages per query: {args.pages}")
    logger.info(f"Output: {args.output} ({args.format})")

    asyncio.run(run_scraper(queries, args.pages, args.output, args.format))


if __name__ == "__main__":
    main()
