# Supplemental Scrapers

Supplemental data collection scripts for platforms not covered by the main research system.
These scrapers provide additional data collection capabilities from Google Search results, tech media articles, and Product Hunt reviews.

## Technical Requirements

- Python 3.9+
- Playwright (with Chromium)

## Installation

```bash
# Install dependencies
pip install playwright

# Install browser
playwright install chromium
```

## Script Overview

| Script | Function | Output Format |
|--------|----------|---------------|
| `google_search_scraper.py` | Google Search results collection | CSV / JSON |
| `tech_media_scraper.py` | Tech media review article collection | CSV / JSON |
| `product_hunt_scraper.py` | Product Hunt product review collection | CSV / JSON |

---

## 1. google_search_scraper.py

Collects review article links and summaries from Google Search results for a given product or topic.

### Features

- Accepts multiple search queries (multiple languages supported)
- Executes searches on Google and extracts results
- Extracts: title, link, snippet, source site, search rank, page number
- Supports multi-page pagination
- Built-in default search query list

### Command-Line Arguments

```bash
python3 google_search_scraper.py [OPTIONS]

Options:
  --queries STR [STR ...]   One or more search queries (space-separated)
  --queries-file PATH       JSON file containing a list of search queries
  --pages INT               Maximum pages to paginate per query (default: 3)
  --output PATH             Output file path (default: [product_slug]_google_search.csv)
  --format {csv,json}       Output format (default: csv)
  --debug                   Enable debug logging
  -h, --help                Show help message
```

### Usage Examples

```bash
# Use default query list
python3 google_search_scraper.py

# Custom queries
python3 google_search_scraper.py --queries "[YOUR QUERY]" "[YOUR QUERY IN ANOTHER LANGUAGE]"

# More pages
python3 google_search_scraper.py --pages 5 --output results.csv

# JSON output
python3 google_search_scraper.py --format json --output results.json

# Load queries from file
python3 google_search_scraper.py --queries-file queries.json --pages 3
```

### Output Fields (CSV)

| Field | Description |
|-------|-------------|
| `platform` | Fixed value: `google_search` |
| `source_url` | Search result link |
| `title` | Search result title |
| `content` | Snippet text |
| `source_site` | Source domain |
| `search_query` | Search keyword used |
| `rank` | Search result rank |
| `page` | Search result page number |

---

## 2. tech_media_scraper.py

Targeted collection of review articles from known tech media sites, supporting both English and Chinese media.

### Supported Media

**English Media:**
- `techcrunch` - TechCrunch
- `theverge` - The Verge
- `arstechnica` - Ars Technica
- `venturebeat` - VentureBeat
- `zdnet` - ZDNet

**Chinese Media:**
- `36kr` - 36Kr
- `pingwest` - PingWest
- `ifanr` - iFanr
- `leiphone` - LeiPhone

### Features

- Visits each media site's search page
- Extracts articles: title, link, snippet, author, publish date
- Supports pagination
- Keyword filtering (retains only articles related to the research topic)

### Command-Line Arguments

```bash
python3 tech_media_scraper.py [OPTIONS]

Options:
  --sites STR               Comma-separated list of site keys
  --all-sites               Collect from all configured sites
  --max-articles INT        Maximum articles per site (default: 10)
  --output PATH             Output file path (default: [product_slug]_tech_media.csv)
  --format {csv,json}       Output format (default: csv)
  --debug                   Enable debug logging
  -h, --help                Show help message
```

### Usage Examples

```bash
# Collect from all sites
python3 tech_media_scraper.py --all-sites --max-articles 20

# Specify English sites only
python3 tech_media_scraper.py --sites techcrunch,theverge,arstechnica --max-articles 10

# Specify Chinese sites only
python3 tech_media_scraper.py --sites 36kr,pingwest,ifanr --max-articles 15

# JSON output
python3 tech_media_scraper.py --all-sites --format json --output media.json

# Mixed sites
python3 tech_media_scraper.py --sites techcrunch,36kr,ifanr --max-articles 10
```

### Output Fields (CSV)

| Field | Description |
|-------|-------------|
| `platform` | Fixed value: `tech_media` |
| `source_url` | Article link |
| `title` | Article title |
| `content` | Snippet/description |
| `author` | Author name (if available) |
| `published_at` | Publish date |
| `source_site` | Media name |
| `language` | Language (zh/en) |

---

## 3. product_hunt_scraper.py

Collects product reviews and ratings from Product Hunt.

### Features

- Visits Product Hunt product page
- Extracts product info: name, tagline, description, rating, review count
- Extracts user reviews: reviewer, content, rating, date
- Supports scroll-to-load for more reviews

### Command-Line Arguments

```bash
python3 product_hunt_scraper.py [OPTIONS]

Options:
  --product STR             Product Hunt product slug (default: [PRODUCT_SLUG])
  --max-reviews INT         Maximum reviews to collect (default: 20)
  --output PATH             Output file path (default: [product_slug]_product_hunt.csv)
  --format {csv,json}       Output format (default: csv)
  --debug                   Enable debug logging
  -h, --help                Show help message
```

### Usage Examples

```bash
# Collect with default product slug
python3 product_hunt_scraper.py

# Specify product slug
python3 product_hunt_scraper.py --product "[PRODUCT_SLUG]"

# More reviews
python3 product_hunt_scraper.py --max-reviews 50

# JSON output (includes product info and review list)
python3 product_hunt_scraper.py --format json --output product_hunt_reviews.json
```

### Output Fields (CSV)

| Field | Description |
|-------|-------------|
| `platform` | Fixed value: `product_hunt` |
| `source_url` | Review link / product link |
| `title` | Product name |
| `content` | Review content / product description |
| `author` | Reviewer name |
| `published_at` | Review date |
| `rating` | Rating score |
| `engagement_likes` | Like count |

---

## Shared Technical Features

### Stealth Mode

All scripts use Playwright Stealth configuration:
- Disables `AutomationControlled` feature flag
- Simulates realistic User-Agent
- Injects anti-detection JavaScript
- Sets reasonable viewport and locale

### Error Handling

- Page load timeout (30 seconds)
- Returns empty values instead of crashing when elements are not found
- Automatic network error retry (3 times with exponential backoff)
- Complete exception logging

### Polite Requesting

- Request interval: 2-5 seconds random delay
- Pagination interval: 3-6 seconds random delay
- Scroll-to-load interval: 1.5-3 seconds random delay
- Respects robots.txt spirit, avoids excessive requests

### Output Formats

- **CSV** (default): Flat structure, suitable for data analysis
- **JSON**: Preserves complete nested structure, suitable for database storage

---

## Complete Workflow Example

```bash
# 1. Create virtual environment
python3 -m venv venv
source venv/bin/activate

# 2. Install dependencies
pip install playwright
playwright install chromium

# 3. Run all collection scripts

# Google Search
python3 google_search_scraper.py \
    --queries "[PRODUCT] review" "[PRODUCT] experience" \
    --pages 3 \
    --output data/[product_slug]_google.csv

# Tech Media
python3 tech_media_scraper.py \
    --all-sites \
    --max-articles 15 \
    --output data/[product_slug]_media.csv

# Product Hunt
python3 product_hunt_scraper.py \
    --product "[PRODUCT_SLUG]" \
    --max-reviews 30 \
    --output data/[product_slug]_ph.csv

# 4. View results
ls -la data/
head -20 data/[product_slug]_google.csv
```

---

## Notes

1. **Network Environment**: Some Chinese media (36kr, PingWest, etc.) may require a mainland China network environment to access.
2. **Anti-Bot**: Different platforms have different anti-bot mechanisms. If you encounter interception, increase the delay appropriately.
3. **Data Timeliness**: Collection results reflect the page state at the time of collection, not real-time data.
4. **Legal Compliance**: Please comply with each platform's Terms of Service and robots.txt rules.

## License

MIT License - For research and educational purposes only.
