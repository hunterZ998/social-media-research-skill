"""
Social Media Research System - Platform Collection Modules
Shared utilities and constants for all platform scrapers.
"""

import time
import random
import re
from datetime import datetime

# ── Stealth / Browser Constants ────────────────────────────────────────────

STEALTH_ARGS = [
    "--disable-blink-features=AutomationControlled",
    "--disable-dev-shm-usage",
    "--no-sandbox",
    "--disable-gpu",
    "--disable-extensions",
    "--disable-infobars",
    "--window-size=1920,1080",
    "--start-maximized",
]

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/126.0.0.0 Safari/537.36"
)

VIEWPORT = {"width": 1920, "height": 1080}

# ── Timing Utilities ────────────────────────────────────────────────────────


def polite_delay(base: float = 2.0):
    """Sleep for a random duration around *base* seconds (±25%)."""
    time.sleep(base * random.uniform(0.8, 1.5))


def now_iso() -> str:
    """Return current UTC time as ISO-8601 string with trailing 'Z'."""
    return datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")


# ── Text Sanitisation ──────────────────────────────────────────────────────


def clean_text(text: str | None, max_length: int = 500) -> str:
    """Strip HTML entities, collapse whitespace, trim to *max_length*."""
    if not text:
        return ""
    text = re.sub(r"\s+", " ", text.strip())
    text = re.sub(r"[<]br\s*/?[>]", "\n", text, flags=re.I)
    if len(text) > max_length:
        text = text[:max_length] + "…"
    return text


def safe_int(val: str | int | None, default: int = 0) -> int:
    """Parse *val* as int, returning *default* on failure."""
    if val is None:
        return default
    try:
        return int(val)
    except (ValueError, TypeError):
        return default


# ── Playwright Helpers ─────────────────────────────────────────────────────


def launch_stealth_browser(p):
    """Launch a Chromium browser with anti-detection flags.

    Returns a tuple ``(browser, context, page)`` ready for scraping.
    """
    browser = p.chromium.launch(
        headless=True,
        args=STEALTH_ARGS,
    )
    context = browser.new_context(
        viewport=VIEWPORT,
        user_agent=USER_AGENT,
        locale="en-US",
        timezone_id="America/New_York",
        permissions=["geolocation"],
    )
    # Inject stealth script to mask navigator.webdriver
    context.add_init_script("""
        Object.defineProperty(navigator, 'webdriver', {
            get: () => undefined
        });
        window.chrome = { runtime: {} };
        Object.defineProperty(navigator, 'plugins', {
            get: () => [1, 2, 3, 4, 5]
        });
    """)
    page = context.new_page()
    page.set_default_timeout(30_000)
    page.set_default_navigation_timeout(30_000)
    return browser, context, page
