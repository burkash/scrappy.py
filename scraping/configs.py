
from dataclasses import dataclass, field


@dataclass
class StealthConfig:
    enabled: bool = True
    randomize_ua: bool = True
    random_delays: bool = True
    disable_webdriver: bool = True
    block_trackers: bool = False
    randomize_viewport: bool = True
    spoof_timezone: bool = False


@dataclass
class ScrollConfig:
    enabled: bool = False
    pattern: str = "smooth"      # "smooth", "stepped", "random", "custom"
    scroll_count: int = 3
    scroll_delay: float = 0.8    # seconds between scroll actions
    scroll_distance: int = 0     # pixels per scroll, 0 = one viewport height
    wait_after: float = 1.0      # seconds to wait after all scrolling completes


@dataclass
class IntelligenceConfig:
    """Controls the smart auto-extraction features."""
    enabled: bool = False
    use_jsonld: bool = True
    use_microdata: bool = True
    use_meta_tags: bool = True
    use_network_intercept: bool = True
    use_dom_heuristic: bool = True
    use_ocr_fallback: bool = False
    use_shadow_dom: bool = True
    use_computed_styles: bool = True
    dismiss_cookies: bool = True
    dismiss_overlays: bool = True
    remove_overlays_force: bool = True
    simulate_mouse: bool = False
    wait_for_prices: bool = True
    price_wait_timeout: int = 10000  # ms
    extract_iframes: bool = False


SCROLL_PATTERNS = {
    "smooth":  "Gradual scroll in small increments with micro-pauses, like reading",
    "stepped": "Jump one section at a time with a pause between each jump",
    "random":  "Irregular scroll distances and variable pauses, very human-like",
    "custom":  "Use the exact distance and delay values you set below",
}


COMMON_VIEWPORTS = [
    (1920, 1080),
    (1366, 768),
    (1536, 864),
    (1440, 900),
    (1280, 720),
    (2560, 1440),
    (1680, 1050),
    (1600, 900),
]

MOBILE_VIEWPORTS = [
    (375, 812),   # iPhone X
    (414, 896),   # iPhone XR
    (390, 844),   # iPhone 12
    (360, 780),   # Samsung Galaxy
    (412, 915),   # Pixel 5
]

TRACKER_DOMAINS = [
    "google-analytics.com",
    "googletagmanager.com",
    "doubleclick.net",
    "facebook.net",
    "facebook.com/tr",
    "hotjar.com",
    "mixpanel.com",
    "segment.io",
    "segment.com",
    "amplitude.com",
    "fullstory.com",
    "mouseflow.com",
    "crazyegg.com",
    "optimizely.com",
    "newrelic.com",
    "nr-data.net",
    "sentry.io",
]

USER_AGENTS = [
    # Chrome (Windows)
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36',
    # Chrome (Mac)
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 14_7_2) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36',
    # Firefox
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0',
    'Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0',
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 14.7; rv:133.0) Gecko/20100101 Firefox/133.0',
    # Safari
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 14_7_2) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15',
    # Edge
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0',
]

MOBILE_USER_AGENTS = [
    'Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1',
    'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36',
    'Mozilla/5.0 (Linux; Android 14; SM-S928B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36',
]

# API-like URL patterns that often contain product data
PRODUCT_API_PATTERNS = [
    r'/api/.*product',
    r'/api/.*catalog',
    r'/api/.*item',
    r'/api/.*price',
    r'/api/.*offer',
    r'/api/.*search',
    r'/api/.*listing',
    r'/graphql',
    r'\.json\b',
    r'/v\d+/.*product',
    r'/v\d+/.*item',
    r'/ajax/.*product',
    r'/xhr/.*product',
    r'/_next/data/',
    r'/__api/',
]

WEBSITE_CONFIGS = {
    "Custom": {
        "url": "",
        "selectors": [],
        "pagination": {
            "next_page_selector": "",
            "page_limit": 1
        }
    },
    "E-commerce (Manual)": {
        "url": "",
        "selectors": [
            ("Product Name", "CSS", "h1"),
            ("Price", "CSS", ".price, .Price, [class*='price']"),
            ("Description", "CSS", "#description, .description, [class*='description']"),
        ],
        "pagination": {
            "next_page_selector": "a.next, a.pagination-next, a[rel='next']",
            "page_limit": 10
        }
    },
    "E-commerce (Smart Auto-Detect)": {
        "url": "",
        "selectors": [],
        "pagination": {
            "next_page_selector": "a.next, a.pagination-next, a[rel='next'], [class*='next-page'], button[aria-label*='Next']",
            "page_limit": 10
        },
        "intelligence": True,
    },
    "News Portal": {
        "url": "",
        "selectors": [
            ("Headline", "CSS", "h1, .headline"),
            ("Article Body", "CSS", "article, .article-body, [class*='article-body']"),
            ("Author", "CSS", ".author, .byline, [class*='author']"),
        ],
        "pagination": {
            "next_page_selector": "a.next, a.pagination-next, a[rel='next']",
            "page_limit": 5
        }
    },
    "Forum": {
        "url": "",
        "selectors": [
            ("Post Title", "CSS", "h1, .post-title"),
            ("Post Content", "CSS", ".post-content, .post-body"),
            ("Username", "CSS", ".username, .author, .user-name"),
        ],
        "pagination": {
            "next_page_selector": "a.next, a.pagination-next, a[rel='next']",
            "page_limit": 10
        }
    }
}
