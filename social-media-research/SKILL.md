---
name: social-media-research
description: >
  Multi-platform social media data collection and user experience (UX) analysis system.
  Trigger this skill when the user mentions: social media collection, platform comment scraping,
  multi-platform research data, user experience research, product review collection,
  competitive analysis data collection, or UX coding of social media content.
  This skill supports 7 major platforms (YouTube, Reddit, X/Twitter, Bilibili, Zhihu,
  Xiaohongshu, WeChat) plus 3 supplemental scrapers (Google Search, Tech Media, Product Hunt),
  with optional browser execution backend guidance for dynamic pages, indexed interaction,
  authenticated sessions, and manual-assist workflows.
---

# Social Media Research System

## Overview

A multi-platform social media data collection + UX analysis system. It conducts targeted collection of user reviews, feedback, and discussions about a product or topic from 7 major social media platforms, then normalizes and UX-codes the data to produce structured research samples.

**Trigger scenarios:**
- "Collect user reviews for [PRODUCT] from multiple platforms"
- "Scrape comments about [TOPIC] from YouTube/Bilibili/Reddit"
- "Multi-platform research data collection"
- "UX research on social media feedback"
- "Product experience analysis across platforms"
- "Competitive product review collection"

## System Architecture

```
Configuration -> Smoke Test -> Collect -> Normalize -> UX Code -> Output
```

1. **Configuration** (`config/*.json`): Define research topic, keywords, platform settings
2. **Smoke Test** (`run.py smoke`): Verify platform readiness before collection
3. **Collect** (`run.py collect`): Gather raw samples from each platform
4. **Normalize** (`run.py normalize`): Clean, deduplicate, and classify samples
5. **UX Code**: Auto-tag themes and sentiment for primary samples
6. **Output**: JSON/CSV/MD files in timestamped run directory

## Platform Support

### Platform Readiness Classification

| Platform | Status | Strategy | Notes |
|----------|--------|----------|-------|
| YouTube | ready | search_then_detail | Prioritize comments, video description as supplement |
| Reddit | ready | search_then_detail | Post title + self-text + comments; record upvotes |
| Bilibili | ready | search_then_detail | **Strictly filter recommendation sidebar** |
| Zhihu | ready | search_then_detail | Answer content primary; comments optional |
| X/Twitter | manual_assist | link_pool | Use external link pool, not on-site search |
| Xiaohongshu | manual_assist | search_then_click | Special click strategy required |
| WeChat | manual_assist | search_then_detail | Enter via Sogou WeChat Search |

**Readiness levels:**
- `ready`: Fully automated collection works
- `manual_assist`: Requires manual steps or special handling (see rules below)
- `metadata_only`: Only search page summaries available
- `blocked`: Currently unavailable

### Critical Platform Rules

#### Xiaohongshu (Special Click Strategy)

Xiaohongshu note URLs (`/explore/<note_id>`) directly opened often return 404 or "Note temporarily unavailable." A valid `xsec_token` parameter is required.

**Correct workflow:**
1. Open search page: `https://www.xiaohongshu.com/search_result?keyword=<keyword>`
2. Read visible cards, record coordinates
3. Use CDP click to simulate real user click
4. Verify detail page URL contains `xsec_token=...&xsec_source=pc_search`
5. Extract note content and comments
6. Browser back to search page, click next card
7. Max 10 card attempts per run

**Failure handling:** 404 after click -> record blocker, try next card. Do NOT retry the same URL.

#### Bilibili (Strict Cleaning Rule)

The recommendation area (sidebar/bottom recommended videos) titles and descriptions easily contaminate samples. **Only keep:** current video title, description, UP主 info, and comments. Recommendation area content must be strictly excluded.

#### X/Twitter (Link Pool Strategy)

**Not suitable for on-site automatic search collection.** Best practice: enter individual tweets through external link pools (Google search results, shared links). Extract tweet + reply thread. Do not attempt large-scale search collection (triggers rate limit).

## Data Processing Pipeline

### Stage 1: Collection (`run.py collect`)

- Configuration-driven: load research config, enable specified platforms
- Each platform module independently executes collection
- Browser execution is selected by platform/config: default local WebBridge, optional BrowserAct, or manual assist
- Samples are tagged with `_meta_platform` and `_meta_collected_at`
- Output: `raw_samples.json`

### Optional Browser Execution Backends

Use browser backends only as execution layers. They open pages, read rendered state, click indexed elements, type into inputs, and return content or blockers. They do not change the downstream sample schema, normalization rules, or UX coding.

- Default to existing local browser/WebBridge behavior.
- Use BrowserAct only when the user has installed and explicitly allowed it in config.
- Before any BrowserAct command, read its runtime guidance with `browser-act get-skills core --skill-version <configured_version>`.
- Treat login, captcha, 2FA, paywall, proxy changes, file upload, form submission, and remote takeover as confirmation-gated or blocker events.
- See `references/browser_execution_backends.md` before adding or using a BrowserAct-backed collector.

### Stage 2: Normalization (`run.py normalize`)

- **Primary samples**: Content from detail pages, with clear URLs, relevant to topic, non-ad, identifiable language
- **Supplementary samples**: Search page summaries, uncertain relevance, inaccessible URLs
- **Excluded samples**: Record reason (irrelevant/promotional/blocked/unreachable/duplicate/low_quality)

### Stage 3: UX Coding

Auto-tag each primary sample:

| Field | Description |
|-------|-------------|
| `primary_theme` | UX theme tag (performance_quality, ease_of_use, pricing_value, etc.) |
| `sentiment` | positive / negative / neutral / mixed |
| `confidence` | 0.0 - 1.0, samples below threshold require manual review |
| `evidence_quote` | Direct supporting quote (max 100 characters) |

**UX Theme Categories:**
`performance_quality`, `ease_of_use`, `speed_responsiveness`, `accuracy_precision`, `comparison_product_competitor`, `comparison_product_alternative`, `pricing_value`, `feature_richness`, `ui_ux_design`, `overall_satisfaction`, `use_case_specific`, `technical_issue`, `customer_support`

## CLI Commands

```bash
# Check WebBridge connection
python run.py status

# Run smoke tests
python run.py smoke --platform [PLATFORM] --max-detail 3 --label pilot

# Collect data
python run.py collect --platform [PLATFORM] --max-samples 5 --label pilot

# Normalize and UX-code existing data
python run.py normalize --run-dir runs/[TIMESTAMP]_[LABEL]

# Full pipeline: smoke -> collect -> normalize
python run.py all --max-samples 5 --max-detail 3 --label full_run
```

## Output Files

Each run generates a timestamped directory (`runs/YYYYMMDD_HHMMSS_[label]/`):

| File | Description |
|------|-------------|
| `raw_samples.json` | Original collected data (full set) |
| `normalized_primary_samples.json/.csv/.md` | Primary analysis samples |
| `supplementary_samples.json` | Auxiliary clues |
| `excluded_samples.json` | Excluded samples with reasons |
| `smoke_results.csv` | Platform smoke test results |
| `run_summary.md` | Run summary report |

## Safety Boundaries

**Core principle: Record blockers, do not auto-bypass.**

- Default collect only first page/first screen content
- Only retain short excerpts (max 100 characters), keep original URL for verification
- On captcha/login expiration/geo-blocking: record blocker, skip platform
- Xiaohongshu: prohibit direct batch opening of `/explore/` URLs
- Collection results are research evidence only; final analysis requires human review

## Reference Documentation

- **`references/platform_strategies.md`**: Detailed collection strategies per platform, Xiaohongshu click strategy, Bilibili cleaning rules, X/Twitter link pool strategy
- **`references/browser_execution_backends.md`**: Optional browser backend design, BrowserAct integration boundaries, config fields, blocker metadata
- **`references/output_formats.md`**: Sample schema, smoke test CSV format, run summary template, data grading rules
- **`references/safety_boundaries.md`**: Execution boundaries, exception handling, retry strategy, manual review criteria
- **`scripts/config/sample_research_config.json`**: Example configuration template (copy and customize with your research topic)
- **`scripts/supplemental_scrapers/README.md`**: Usage guide for Google Search, Tech Media, and Product Hunt scrapers

## Directory Structure

```
social-media-research/
├── SKILL.md                          # This file
├── references/
│   ├── platform_strategies.md        # Platform-specific collection strategies
│   ├── output_formats.md             # Output schema and format specs
│   └── safety_boundaries.md          # Execution boundaries and rules
└── scripts/
    ├── run.py                        # Main CLI entry point
    ├── config/
    │   └── sample_research_config.json  # Configuration template
    ├── platforms/                    # Platform collection modules
    │   ├── youtube.py
    │   ├── reddit.py
    │   ├── twitter.py
    │   ├── bilibili.py
    │   ├── zhihu.py
    │   ├── xiaohongshu.py
    │   └── wechat.py
    ├── parsers/                      # Data processing modules
    │   ├── normalizer.py
    │   └── ux_coder.py
    ├── storage/                      # Output formatting modules
    │   └── formatter.py
    └── supplemental_scrapers/        # Additional scrapers
        ├── README.md
        ├── google_search_scraper.py
        ├── tech_media_scraper.py
        └── product_hunt_scraper.py
```
