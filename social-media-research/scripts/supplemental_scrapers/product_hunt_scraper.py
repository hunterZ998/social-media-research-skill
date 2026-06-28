#!/usr/bin/env python3
"""
Product Hunt Scraper for AI Product Research
=============================================
Scrapes Product Hunt product pages for reviews, ratings, and comments.
Supports infinite-scroll loading for review extraction.

Usage:
    python3 product_hunt_scraper.py --product "ai-video-generator" --max-reviews 20 --output product_hunt.csv
    python3 product_hunt_scraper.py --product "ai-video-generator" --format json --max-reviews 50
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
logger = logging.getLogger("product_hunt_scraper")

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
PRODUCT_HUNT_BASE = "https://www.producthunt.com"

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


def safe_text(text: Optional[str]) -> str:
    """Return cleaned text or empty string."""
    return (text or "").strip()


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


async def dismiss_cookie_consents(page: Page) -> None:
    """Try to dismiss cookie consent banners on Product Hunt."""
    consent_selectors = [
        'button:has-text("Accept")',
        'button:has-text("Accept all")',
        'button:has-text("Allow All")',
        'button:has-text("Agree")',
        'button:has-text("OK")',
        '[aria-label="Accept"]',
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
# Product Hunt scraper
# ---------------------------------------------------------------------------
async def scrape_product_hunt(
    page: Page,
    product_slug: str,
    max_reviews: int,
    retries: int = 3,
) -> dict[str, Any]:
    """Scrape a Product Hunt product page for product info and reviews."""
    product_url = f"{PRODUCT_HUNT_BASE}/products/{product_slug}"

    product_info = {
        "product_name": product_slug,
        "product_url": product_url,
        "rating": None,
        "review_count": 0,
        "tagline": "",
        "description": "",
    }
    reviews: list[dict[str, Any]] = []

    for attempt in range(1, retries + 1):
        try:
            logger.info(f"[Attempt {attempt}] Fetching Product Hunt page: {product_url}")
            await page.goto(product_url, wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(random.uniform(2, 4))

            # Dismiss cookie consent
            await dismiss_cookie_consents(page)

            # --- Extract product info ---
            product_info = await extract_product_info(page, product_slug, product_url)
            logger.info(f"Product: {product_info['product_name']}, Rating: {product_info['rating']}, Reviews: {product_info['review_count']}")

            # --- Extract reviews ---
            reviews = await extract_reviews(page, product_url, max_reviews)
            logger.info(f"Extracted {len(reviews)} reviews")

            return {
                "product_info": product_info,
                "reviews": reviews,
            }

        except PlaywrightTimeout:
            logger.warning(f"Timeout on attempt {attempt}")
            if attempt == retries:
                return {"product_info": product_info, "reviews": reviews}
            await asyncio.sleep(2 ** attempt)
        except Exception as exc:
            logger.error(f"Error on attempt {attempt}: {exc}")
            if attempt == retries:
                return {"product_info": product_info, "reviews": reviews}
            await asyncio.sleep(2 ** attempt)

    return {"product_info": product_info, "reviews": reviews}


async def extract_product_info(
    page: Page,
    product_slug: str,
    product_url: str,
) -> dict[str, Any]:
    """Extract product name, rating, review count, tagline, and description."""
    info = {
        "product_name": product_slug,
        "product_url": product_url,
        "rating": None,
        "review_count": 0,
        "tagline": "",
        "description": "",
    }

    # Product name
    for name_sel in [
        "h1[data-test='product-header-name']",
        "h1",
        "div[data-test='product-name']",
        "h1.font-bold",
    ]:
        try:
            el = await page.query_selector(name_sel)
            if el:
                name_text = (await el.inner_text() or "").strip()
                if name_text:
                    info["product_name"] = name_text
                    break
        except Exception:
            pass

    # Tagline
    for tagline_sel in [
        "div[data-test='product-tagline']",
        "h2.text-gray-600",
        "div.tagline",
        "p.text-gray-600",
    ]:
        try:
            el = await page.query_selector(tagline_sel)
            if el:
                tagline_text = (await el.inner_text() or "").strip()
                if tagline_text:
                    info["tagline"] = tagline_text
                    break
        except Exception:
            pass

    # Description
    for desc_sel in [
        "div[data-test='product-description']",
        "div.description",
        "div.prose",
        "div[data-test='product-about']",
    ]:
        try:
            el = await page.query_selector(desc_sel)
            if el:
                desc_text = (await el.inner_text() or "").strip()
                if desc_text:
                    info["description"] = desc_text
                    break
        except Exception:
            pass

    # Rating / Review count
    for rating_container_sel in [
        "div[data-test='product-rating']",
        "div.rating-container",
        "div.text-16",
        "div[class*='rating']",
    ]:
        try:
            el = await page.query_selector(rating_container_sel)
            if el:
                text = (await el.inner_text() or "").strip()
                # Try to extract rating (e.g. "4.8" or "4.8/5")
                import re
                rating_match = re.search(r'(\d+\.?\d*)\s*/?\s*5?', text)
                if rating_match:
                    info["rating"] = float(rating_match.group(1))
                count_match = re.search(r'(\d+)\s*reviews?', text, re.IGNORECASE)
                if count_match:
                    info["review_count"] = int(count_match.group(1))
                break
        except Exception:
            pass

    # Alternative: look for review count in the reviews tab
    if info["review_count"] == 0:
        for review_tab_sel in [
            "button:has-text('Reviews')",
            "a:has-text('Reviews')",
            "span:has-text('Reviews')",
        ]:
            try:
                el = await page.query_selector(review_tab_sel)
                if el:
                    text = (await el.inner_text() or "").strip()
                    import re
                    count_match = re.search(r'(\d+)', text)
                    if count_match:
                        info["review_count"] = int(count_match.group(1))
                        break
            except Exception:
                pass

    return info


async def extract_reviews(
    page: Page,
    product_url: str,
    max_reviews: int,
) -> list[dict[str, Any]]:
    """Extract reviews from the product page with infinite scroll support."""
    reviews: list[dict[str, Any]] = []
    seen_review_ids: set[str] = set()

    # First, try to click on the Reviews tab if present
    review_tab_selectors = [
        "button:has-text('Reviews')",
        "a:has-text('Reviews')",
        "div[role='tab']:has-text('Reviews')",
    ]
    for sel in review_tab_selectors:
        try:
            tab = await page.query_selector(sel)
            if tab:
                await tab.click()
                await asyncio.sleep(random.uniform(2, 3))
                break
        except Exception:
            pass

    scroll_attempts = 0
    max_scroll_attempts = max(20, max_reviews // 3 + 5)

    while len(reviews) < max_reviews and scroll_attempts < max_scroll_attempts:
        # Extract currently visible reviews
        review_elements = await find_review_elements(page)
        logger.debug(f"Found {len(review_elements)} review elements on current view")

        new_found = False
        for review_el in review_elements:
            if len(reviews) >= max_reviews:
                break

            try:
                review_id = await get_review_id(review_el)
                if review_id in seen_review_ids:
                    continue
                seen_review_ids.add(review_id)

                review = await parse_review_element(review_el, product_url)
                if review and review.get("content"):
                    reviews.append(review)
                    new_found = True
                    logger.debug(f"Review {len(reviews)}: {review.get('author', 'Unknown')} - {review['content'][:50]}...")
            except Exception as exc:
                logger.debug(f"Error parsing review: {exc}")
                continue

        if not new_found:
            scroll_attempts += 1
        else:
            scroll_attempts = 0

        # Scroll down to load more
        if len(reviews) < max_reviews:
            await page.evaluate("window.scrollBy(0, window.innerHeight * 0.8)")
            await asyncio.sleep(random.uniform(1.5, 3))

    return reviews[:max_reviews]


async def find_review_elements(page: Page) -> list[Any]:
    """Find review elements on the current page using multiple selectors."""
    selectors = [
        "div[data-test='review-card']",
        "div[data-test='review-item']",
        "div.review-card",
        "div[class*='review']",
        "div[data-testid='review']",
        "article",
        "div.mt-4 div.p-4",  # common PH review layout
        "div.border-b",
        "div.pb-4",
    ]
    for sel in selectors:
        elements = await page.query_selector_all(sel)
        if elements:
            # Filter elements that look like reviews (have author and content)
            review_like = []
            for el in elements:
                text = (await el.inner_text() or "").strip()
                if len(text) > 20 and ("@" in text or any(kw in text.lower() for kw in ["useful", "great", "good", "amazing", "love", "helpful", "video", "ai"])):
                    review_like.append(el)
            if review_like:
                return review_like
            return elements
    return []


async def get_review_id(review_el: Any) -> str:
    """Generate a unique ID for a review element to deduplicate."""
    try:
        text = await review_el.inner_text() or ""
        # Use first 50 chars as ID
        return text[:50].strip()
    except Exception:
        return str(id(review_el))


async def parse_review_element(review_el: Any, product_url: str) -> dict[str, Any]:
    """Parse a single review element into a record."""
    review = {
        "platform": "product_hunt",
        "source_url": product_url,
        "title": "",
        "content": "",
        "author": "",
        "published_at": "",
        "rating": None,
        "engagement": {"likes": 0},
    }

    # Author name
    for author_sel in [
        "a[href*='/@']",
        "span.font-semibold",
        "div.font-bold",
        "a.text-14",
        "span.text-14",
    ]:
        try:
            el = await review_el.query_selector(author_sel)
            if el:
                author = (await el.inner_text() or "").strip()
                if author and "@" not in author:
                    review["author"] = author
                    break
                elif author:
                    review["author"] = author
                    break
        except Exception:
            pass

    # Content
    for content_sel in [
        "div.prose",
        "p",
        "div.text-gray-600",
        "div[class*='content']",
        "span.text-gray-600",
    ]:
        try:
            el = await review_el.query_selector(content_sel)
            if el:
                content = (await el.inner_text() or "").strip()
                if len(content) > 10:
                    review["content"] = content
                    break
        except Exception:
            pass

    # Date
    for date_sel in [
        "time",
        "span.text-gray-400",
        "span.text-12",
        "span.text-gray-500",
    ]:
        try:
            el = await review_el.query_selector(date_sel)
            if el:
                datetime_val = await el.get_attribute("datetime")
                if datetime_val:
                    review["published_at"] = datetime_val
                    break
                date_text = (await el.inner_text() or "").strip()
                if date_text:
                    review["published_at"] = date_text
                    break
        except Exception:
            pass

    # Rating
    for rating_sel in [
        "div[class*='stars']",
        "span[class*='rating']",
        "svg[class*='star']",
    ]:
        try:
            stars = await review_el.query_selector_all(rating_sel)
            if stars:
                review["rating"] = len(stars)
                break
        except Exception:
            pass

    # Likes / engagement
    for likes_sel in [
        "button:has-text('Helpful')",
        "button:has-text('like')",
        "span:has-text('like')",
        "button svg[fill='currentColor'] + span",
    ]:
        try:
            el = await review_el.query_selector(likes_sel)
            if el:
                text = (await el.inner_text() or "").strip()
                import re
                match = re.search(r'(\d+)', text)
                if match:
                    review["engagement"]["likes"] = int(match.group(1))
                    break
        except Exception:
            pass

    return review


# ---------------------------------------------------------------------------
# Main workflow
# ---------------------------------------------------------------------------
async def run_scraper(
    product_slug: str,
    max_reviews: int,
    output_path: str,
    output_format: str,
) -> None:
    """Run the full Product Hunt scraping workflow."""
    pw, browser, page = await launch_browser()

    try:
        data = await scrape_product_hunt(page, product_slug, max_reviews)
    finally:
        await browser.close()
        await pw.stop()

    product_info = data["product_info"]
    reviews = data["reviews"]

    logger.info(f"Product: {product_info['product_name']}")
    logger.info(f"Rating: {product_info['rating']}")
    logger.info(f"Total reviews collected: {len(reviews)}")

    # Build output records
    output_records = []

    # Add product info as a record
    output_records.append({
        "platform": "product_hunt",
        "source_url": product_info["product_url"],
        "title": product_info["product_name"],
        "content": f"{product_info['tagline']} | {product_info['description']}",
        "author": "",
        "published_at": "",
        "rating": product_info["rating"],
        "engagement": {"likes": product_info["review_count"]},
    })

    # Add reviews
    for review in reviews:
        output_records.append(review)

    # Write output
    os.makedirs(os.path.dirname(output_path) if os.path.dirname(output_path) else ".", exist_ok=True)

    if output_format == "json":
        output_data = {
            "product_info": product_info,
            "reviews": reviews,
            "scraped_at": datetime.utcnow().isoformat(),
        }
        with open(output_path, "w", encoding="utf-8") as fh:
            json.dump(output_data, fh, ensure_ascii=False, indent=2)
    else:
        if not output_records:
            fieldnames = [
                "platform", "source_url", "title", "content",
                "author", "published_at", "rating", "engagement_likes",
            ]
            with open(output_path, "w", encoding="utf-8", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=fieldnames)
                writer.writeheader()
        else:
            flat_records = [flatten_record(r) for r in output_records]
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
        description="Product Hunt scraper for AI product research",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python3 product_hunt_scraper.py --product "ai-video-generator" --max-reviews 20
  python3 product_hunt_scraper.py --product "ai-video-generator" --max-reviews 50 --format json
  python3 product_hunt_scraper.py --product "video-ai-tool" --output product_hunt_v2.csv
        """.strip(),
    )
    parser.add_argument(
        "--product",
        type=str,
        default="ai-video-generator",
        help="Product Hunt product slug (default: ai-video-generator)",
    )
    parser.add_argument(
        "--max-reviews",
        type=int,
        default=20,
        help="Maximum number of reviews to collect (default: 20)",
    )
    parser.add_argument(
        "--output",
        type=str,
        default="product_hunt_results.csv",
        help="Output file path (default: product_hunt_results.csv)",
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

    logger.info(f"Product slug: {args.product}")
    logger.info(f"Max reviews: {args.max_reviews}")
    logger.info(f"Output: {args.output} ({args.format})")

    asyncio.run(run_scraper(args.product, args.max_reviews, args.output, args.format))


if __name__ == "__main__":
    main()
