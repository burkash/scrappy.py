"""
Smart extraction intelligence module.

Provides automatic product/price detection without manual selectors by:
- Parsing JSON-LD structured data (schema.org Product/Offer)
- Mining network responses (XHR/fetch) for product data
- Heuristic DOM analysis with proximity-based name/price pairing
- Container validation to eliminate nav/sidebar false positives
- Page-type detection (detail vs listing) for optimal extraction path
- Confidence scoring on every extracted ProductData
- Price normalization to numeric float + currency inference
- Lazy-image full cascade + relative → absolute URL normalization
- Product variant extraction (JSON-LD offers, DOM select/option)
- Pagination hint detection (next-page URL, infinite scroll signals)
- SPA shell detection to avoid returning empty results
- Winning selector export so auto-mode can populate manual selectors
- Shadow DOM traversal for hidden content
- Overlay/popup removal to uncover data
- Cookie consent auto-dismissal
- Screenshot + OCR fallback for image-rendered prices
- Same-origin iframe content extraction (opt-in)
"""

from __future__ import annotations

import io
import json
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin

from lxml import html

from utils.logger import logger


# ═══════════════════════════════════════════
#  Data Structures
# ═══════════════════════════════════════════

@dataclass
class ProductData:
    name: str = ""
    price: str = ""
    currency: str = ""
    price_numeric: float = 0.0
    image: str = ""
    url: str = ""
    availability: str = ""
    brand: str = ""
    description: str = ""
    sku: str = ""
    rating: str = ""
    source_method: str = ""
    confidence: float = 0.0
    variants: list[dict] = field(default_factory=list)
    winning_selectors: dict = field(default_factory=dict)

    def is_valid(self) -> bool:
        return bool(self.name or self.price)

    def to_dict(self) -> dict:
        result = {}
        for k, v in self.__dict__.items():
            if k in ("price_numeric", "confidence"):
                if v > 0:
                    result[k] = v
            elif k in ("variants", "winning_selectors"):
                if v:
                    result[k] = v
            elif v:
                result[k] = v
        return result


@dataclass
class NetworkCapture:
    url: str
    method: str
    status: int
    content_type: str
    body: str
    products: list[ProductData] = field(default_factory=list)


@dataclass
class PaginationHint:
    """Pagination signals detected on the current page."""
    next_url: str = ""
    next_selector: str = ""
    has_infinite_scroll: bool = False
    load_more_selector: str = ""

    def has_more(self) -> bool:
        return bool(self.next_url or self.has_infinite_scroll)


# ═══════════════════════════════════════════
#  Currency & Price Patterns
# ═══════════════════════════════════════════

# Unicode currency symbols
CURRENCY_SYMBOLS = r'[$€£¥₹₽₺₩฿₴₪₫₵₡₢₣₤₥₦₧₨₩₪₫₭₮₯₰₱₲₳₴₵]'

# ISO 4217 codes — comprehensive global + Balkan region
CURRENCY_CODES = (
    r'(?:USD|EUR|GBP|JPY|INR|RUB|TRY|KRW|THB|UAH|ILS|VND|CAD|AUD|CHF|CNY|'
    r'SEK|NOK|DKK|PLN|CZK|HUF|RON|BGN|HRK|BRL|MXN|ARS|CLP|COP|PEN|ZAR|EGP|'
    r'SAR|AED|QAR|KWD|BHD|OMR|BAM|RSD|MKD|ALL|MDL|GEL|AMD|AZN|KZT|BYN|'
    r'HKD|SGD|NZD|TWD|IDR|MYR|PHP|PKR|LKR|BDT|NPR|MNT|NGN|KES|MAD|TND|DZD|GHS|ETB)'
)

# Text-suffix currencies used after the number (e.g. "29,99 KM", "1.299 din")
_CURRENCY_TEXT_SUFFIX = r'(?:KM|BAM|kn|din|Din|lv|lei|Ft|ft|zł|Kč|kr\.?)'

# Price regex patterns — ordered most-specific to least-specific
PRICE_PATTERNS = [
    # Symbol prefix:  $19.99  €29,99  £100
    re.compile(rf'{CURRENCY_SYMBOLS}\s*[\d\s,]+\.?\d*'),
    # Code suffix:   19.99 USD   29,99 EUR
    re.compile(rf'[\d,.\s]+\s*{CURRENCY_CODES}\b'),
    # Text suffix:   29,99 KM   1.299 din
    re.compile(rf'[\d,.]+\s*{_CURRENCY_TEXT_SUFFIX}\b', re.IGNORECASE),
    # Generic decimal with separators (last resort)
    re.compile(r'\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{2})'),
]

# Symbol/text → ISO code for inference
_CURRENCY_INFER_MAP: dict[str, str] = {
    '$':   'USD',
    '€':   'EUR',
    '£':   'GBP',
    '¥':   'JPY',
    '₹':   'INR',
    '₽':   'RUB',
    '₺':   'TRY',
    '₩':   'KRW',
    '฿':   'THB',
    '₴':   'UAH',
    '₪':   'ILS',
    '₫':   'VND',
    'KM':  'BAM',
    'BAM': 'BAM',
    'kn':  'HRK',
    'din': 'RSD',
    'Din': 'RSD',
    'lv':  'BGN',
    'lei': 'RON',
    'Ft':  'HUF',
    'ft':  'HUF',
    'zł':  'PLN',
    'Kč':  'CZK',
    'kr':  'SEK',   # ambiguous (SEK/NOK/DKK) — default SEK
}


# ═══════════════════════════════════════════
#  CSS Selector Patterns
# ═══════════════════════════════════════════

PRICE_CSS_PATTERNS = [
    '[class*="price"]', '[class*="Price"]', '[class*="PRICE"]',
    '[class*="cost"]', '[class*="Cost"]',
    '[class*="amount"]', '[class*="Amount"]',
    '[data-price]', '[data-product-price]',
    '[itemprop="price"]', '[itemprop="offers"]',
    '.price', '.product-price', '.sale-price', '.regular-price',
    '.current-price', '.special-price', '.offer-price',
    '#price', '#product-price', '#priceblock',
    'span.money', '.money',
    # European language variants
    '[class*="prijs"]', '[class*="prix"]', '[class*="preis"]',
    '[class*="cena"]', '[class*="cijena"]', '[class*="cijene"]',
]

PRODUCT_NAME_CSS_PATTERNS = [
    '[itemprop="name"]', '[data-product-name]',
    '[class*="product-name"]', '[class*="product-title"]',
    '[class*="product_name"]', '[class*="product_title"]',
    '[class*="productName"]', '[class*="productTitle"]',
    '[class*="item-name"]', '[class*="item-title"]',
    'h1.title', 'h1.name', 'h1[class*="product"]',
    '.product-info h1', '.product-detail h1',
    'h2.product-name', 'h2.product-title',
    '[class*="card-title"]', '[class*="card-name"]',
    'h1[class*="heading"]', 'h2[class*="heading"]',
    '[class*="listing-title"]', '[class*="listing_title"]',
    '[class*="ad-title"]', '[class*="ad-name"]',
    '[class*="main-heading"]', '[class*="offer-title"]',
    # Bosnian/Croatian/Serbian
    '[class*="naziv"]', '[class*="naslov"]',
]

PRODUCT_CONTAINER_CSS = [
    '[itemtype*="schema.org/Product"]',
    '[data-product]', '[data-product-id]', '[data-item-id]',
    '[class*="product-card"]', '[class*="product-item"]',
    '[class*="product_card"]', '[class*="product_item"]',
    '[class*="productCard"]', '[class*="productItem"]',
    '[class*="product-listing"]', '[class*="product-tile"]',
    '.product', '.item', '.listing-item',
    'article[class*="product"]',
    '[class*="listing-card"]', '[class*="listing_card"]',
    '[class*="listingCard"]', '[class*="ad-card"]',
    '[class*="classified-item"]', '[class*="search-item"]',
    '[class*="result-card"]', '[class*="offer-card"]',
]

# Cookie consent selectors to auto-dismiss
COOKIE_DISMISS_SELECTORS = [
    '#onetrust-accept-btn-handler',
    '[id*="cookie"] button[class*="accept"]',
    '[id*="cookie"] button[class*="agree"]',
    '[id*="consent"] button[class*="accept"]',
    '[class*="cookie"] button[class*="accept"]',
    '[class*="cookie"] button[class*="agree"]',
    '[class*="cookie-banner"] button',
    '[class*="cookieBanner"] button',
    '[class*="consent-banner"] button',
    'button[class*="cookie-accept"]',
    'button[class*="accept-cookie"]',
    'button[class*="acceptAll"]',
    'button[class*="accept-all"]',
    'button[data-action="accept"]',
    '.cc-accept', '.cc-allow', '.cc-dismiss',
    '#accept-cookies', '#acceptCookies',
    '#CybotCookiebotDialogBodyLevelButtonLevelOptinAllowAll',
    'button[aria-label*="Accept"]',
    'button[aria-label*="accept"]',
    'button[aria-label*="Allow"]',
    'button[aria-label*="Agree"]',
]

# Overlay/popup dismiss selectors
OVERLAY_DISMISS_SELECTORS = [
    'button[class*="close"]', 'button[class*="Close"]',
    'button[aria-label*="close"]', 'button[aria-label*="Close"]',
    'button[aria-label*="dismiss"]', 'button[aria-label*="Dismiss"]',
    '[class*="modal-close"]', '[class*="modalClose"]',
    '[class*="popup-close"]', '[class*="popupClose"]',
    '[class*="overlay-close"]',
    '.close-button', '.dismiss-button',
    'button.close', 'a.close',
    '[data-dismiss="modal"]',
    '[class*="newsletter"] button[class*="close"]',
    '[class*="signup"] button[class*="close"]',
    '[class*="subscribe"] button[class*="close"]',
]

# Pagination detection selectors
_PAGINATION_NEXT_SELECTORS = [
    'a[rel="next"]',
    'link[rel="next"]',
    'a.next', 'a.pagination-next', 'a.page-next',
    'li.next a', '.next a',
    'a[class*="next-page"]', 'a[class*="nextPage"]',
    '[class*="pagination"] a:last-child',
    '[aria-label="Next page"]', '[aria-label="Next"]',
    '[class*="pager"] a[class*="next"]',
]

_LOAD_MORE_SELECTORS = [
    '[class*="load-more"]', '[class*="loadMore"]',
    '[class*="show-more"]', '[class*="showMore"]',
    'button[data-action="load-more"]',
    '[data-infinite-scroll]', '[data-lazy-load]',
    '[class*="more-results"]',
]

# URL path fragments that imply page type
_DETAIL_URL_HINTS = (
    '/product/', '/item/', '/p/', '/dp/', '/pd/',
    '/goods/', '/prod/', '/sku/', '/article/',
)
_LISTING_URL_HINTS = (
    '/search', '/category', '/catalog', '/shop/',
    '/list', '/c/', '/collection', '/browse', '/results',
)


# ═══════════════════════════════════════════
#  Price Utility Functions
# ═══════════════════════════════════════════

def _infer_currency(price_str: str) -> str:
    """Infer ISO currency code from a price display string."""
    for symbol, code in _CURRENCY_INFER_MAP.items():
        if symbol in price_str:
            return code
    m = re.search(CURRENCY_CODES, price_str)
    if m:
        return m.group()
    return ""


def _parse_price_numeric(price_str: str) -> float:
    """Parse a price display string to a float value. Returns 0.0 if unparseable."""
    # Strip currency indicators
    clean = re.sub(r'[$€£¥₹₽₺₩฿₴₪₫]', '', price_str)
    clean = re.sub(CURRENCY_CODES, '', clean)
    clean = re.sub(rf'\b{_CURRENCY_TEXT_SUFFIX}\b', '', clean, flags=re.IGNORECASE)
    clean = clean.strip()
    if not clean:
        return 0.0
    # European decimal: comma before exactly 2 trailing digits → swap separators
    if re.search(r',\d{2}$', clean):
        clean = (clean
                 .replace('.', '')
                 .replace('\u00a0', '')
                 .replace('\xa0', '')
                 .replace(' ', '')
                 .replace(',', '.'))
    else:
        clean = (clean
                 .replace(',', '')
                 .replace('\u00a0', '')
                 .replace('\xa0', '')
                 .replace(' ', ''))
    m = re.search(r'\d+\.?\d*', clean)
    if m:
        try:
            return float(m.group())
        except ValueError:
            pass
    return 0.0


_PLACEHOLDER_HINTS = (
    "placeholder", "blank", "loading", "1x1", "pixel", "spacer",
    "transparent", "grey", "gray", "noimage", "no-image",
)


def _lazy_image_src(el, base_url: str = "") -> str:
    """Return image URL via full lazy-load attribute cascade, normalized to absolute.

    Data attributes are checked before 'src' because lazy loaders store the real
    URL in data attributes while 'src' holds a placeholder GIF.
    Falls back to 'src' only if no data attribute yields a usable URL.
    """
    # 1. Data attributes (real URL on lazy-loaded images)
    for attr in ("data-src", "data-lazy-src", "data-original",
                 "data-lazy", "data-bg", "data-image", "data-url"):
        val = el.get(attr, "").strip()
        if val and not val.startswith("data:"):
            return urljoin(base_url, val) if base_url else val
    # 2. srcset: take the first entry
    srcset = el.get("srcset", "")
    if srcset:
        first = srcset.split(",")[0].strip().split(" ")[0]
        if first and not first.startswith("data:"):
            return urljoin(base_url, first) if base_url else first
    # 3. src: fall back, skip obvious placeholders
    src = el.get("src", "").strip()
    if src and not src.startswith("data:"):
        src_lower = src.lower()
        if not any(hint in src_lower for hint in _PLACEHOLDER_HINTS):
            return urljoin(base_url, src) if base_url else src
    return ""


def _dom_distance(el1, el2) -> int:
    """Tree-hop distance between two lxml elements via lowest common ancestor."""
    chain1: dict[int, int] = {}
    current = el1
    depth = 0
    while current is not None:
        chain1[id(current)] = depth
        current = current.getparent()
        depth += 1
    current = el2
    depth2 = 0
    while current is not None:
        if id(current) in chain1:
            return chain1[id(current)] + depth2
        current = current.getparent()
        depth2 += 1
    return 999  # no common ancestor (different trees)


# ═══════════════════════════════════════════
#  Page Analysis Functions
# ═══════════════════════════════════════════

def detect_page_type(page_source: str, url: str) -> str:
    """Return 'detail' or 'listing' based on URL hints and DOM structure."""
    url_lower = url.lower()
    for hint in _DETAIL_URL_HINTS:
        if hint in url_lower:
            return "detail"
    for hint in _LISTING_URL_HINTS:
        if hint in url_lower:
            return "listing"
    try:
        tree = html.fromstring(page_source)
    except Exception:
        return "listing"
    h1_count = len(tree.xpath('//h1'))
    if h1_count == 1:
        return "detail"
    if h1_count >= 3:
        return "listing"
    # Multiple product containers → listing
    for sel in PRODUCT_CONTAINER_CSS[:6]:
        try:
            if len(tree.cssselect(sel)) >= 3:
                return "listing"
        except Exception:
            continue
    return "detail" if h1_count <= 1 else "listing"


def detect_pagination(page_source: str, current_url: str) -> PaginationHint:
    """Detect next-page link and infinite-scroll signals on the current page."""
    hint = PaginationHint()
    try:
        tree = html.fromstring(page_source)
    except Exception:
        return hint
    for sel in _PAGINATION_NEXT_SELECTORS:
        try:
            els = tree.cssselect(sel)
            if els:
                href = els[0].get("href", "")
                if href and href not in ("#", "javascript:void(0)", "javascript:;", ""):
                    hint.next_url = urljoin(current_url, href)
                    hint.next_selector = sel
                    break
        except Exception:
            continue
    for sel in _LOAD_MORE_SELECTORS:
        try:
            if tree.cssselect(sel):
                hint.has_infinite_scroll = True
                hint.load_more_selector = sel
                break
        except Exception:
            continue
    return hint


def is_spa_shell(page_source: str) -> bool:
    """Return True if the page appears to be an unrendered SPA shell."""
    if len(page_source) < 3000:
        return True
    try:
        tree = html.fromstring(page_source)
        body_els = tree.xpath('//body//*')
        meaningful = sum(
            1 for el in body_els
            if (el.text or "").strip() and len((el.text or "").strip()) > 10
        )
        if meaningful < 15:
            return True
        body_nodes = tree.xpath('//body')
        if body_nodes and len(body_nodes[0].text_content().strip()) < 400:
            return True
    except Exception:
        pass
    return False


# ═══════════════════════════════════════════
#  JSON-LD / Structured Data Parser
# ═══════════════════════════════════════════

class StructuredDataExtractor:
    """Extract product data from JSON-LD, microdata, and meta tags."""

    @staticmethod
    def extract_jsonld(page_source: str) -> list[ProductData]:
        """Parse all <script type="application/ld+json"> blocks for Product data."""
        products = []
        tree = html.fromstring(page_source)

        for script in tree.xpath('//script[@type="application/ld+json"]'):
            try:
                text = script.text_content().strip()
                if not text:
                    continue
                data = json.loads(text)
                items = data if isinstance(data, list) else [data]

                # Unwrap @graph containers
                expanded = []
                for item in items:
                    if isinstance(item, dict) and "@graph" in item:
                        expanded.extend(item["@graph"])
                    else:
                        expanded.append(item)

                for item in expanded:
                    if not isinstance(item, dict):
                        continue
                    item_type = item.get("@type", "")
                    if isinstance(item_type, list):
                        item_type = " ".join(item_type)
                    if "Product" in item_type:
                        products.extend(
                            StructuredDataExtractor._parse_product_jsonld(item)
                        )
            except (json.JSONDecodeError, Exception) as e:
                logger.debug(f"JSON-LD parse error: {e}")
                continue

        return products

    @staticmethod
    def _parse_product_jsonld(item: dict) -> list[ProductData]:
        """Parse a single JSON-LD Product object, capturing variants from multiple offers."""
        results = []
        name = item.get("name", "")

        brand = ""
        brand_data = item.get("brand")
        if isinstance(brand_data, dict):
            brand = brand_data.get("name", "")
        elif isinstance(brand_data, str):
            brand = brand_data

        image = item.get("image", "")
        if isinstance(image, list):
            image = image[0] if image else ""
        elif isinstance(image, dict):
            image = image.get("url", "")

        sku = item.get("sku", "")
        description = item.get("description", "")
        url = item.get("url", "")

        rating = ""
        agg_rating = item.get("aggregateRating")
        if isinstance(agg_rating, dict):
            rating = str(agg_rating.get("ratingValue", ""))

        offers = item.get("offers", {})
        if isinstance(offers, dict):
            offers = [offers]
        elif not isinstance(offers, list):
            offers = []

        variants: list[dict] = []
        for offer in offers:
            if not isinstance(offer, dict):
                continue
            offer_type = offer.get("@type", "")

            if "AggregateOffer" in str(offer_type):
                price = offer.get("lowPrice", offer.get("highPrice", ""))
            else:
                price = offer.get("price", "")

            currency = offer.get("priceCurrency", "")
            availability = offer.get("availability", "")
            if availability:
                availability = availability.rsplit("/", 1)[-1]

            # Collect as variant if multiple offers
            if len(offers) > 1:
                variant: dict[str, Any] = {}
                if price:
                    variant["price"] = str(price)
                if currency:
                    variant["currency"] = currency
                if availability:
                    variant["availability"] = availability
                offer_name = offer.get("name", offer.get("description", ""))
                if offer_name:
                    variant["name"] = str(offer_name)
                sku_offer = offer.get("sku", "")
                if sku_offer:
                    variant["sku"] = str(sku_offer)
                if variant:
                    variants.append(variant)

        # Build primary product from first valid offer
        primary_offer: dict = {}
        if offers:
            primary_offer = next((o for o in offers if isinstance(o, dict)), {})
            offer_type = primary_offer.get("@type", "")
            if "AggregateOffer" in str(offer_type):
                primary_price = primary_offer.get("lowPrice", primary_offer.get("highPrice", ""))
            else:
                primary_price = primary_offer.get("price", "")
            primary_currency = primary_offer.get("priceCurrency", "")
            primary_avail = primary_offer.get("availability", "")
            if primary_avail:
                primary_avail = primary_avail.rsplit("/", 1)[-1]
        else:
            primary_price = ""
            primary_currency = ""
            primary_avail = ""

        price_str = str(primary_price) if primary_price else ""
        price_num = _parse_price_numeric(price_str) if price_str else 0.0
        inferred_currency = primary_currency or (_infer_currency(price_str) if price_str else "")

        # Confidence: 1.0 if name+price+currency, 0.9 if name+price
        has_name = bool(name)
        has_price = bool(price_str)
        has_currency = bool(inferred_currency)
        confidence = 1.0 if (has_name and has_price and has_currency) else (0.9 if (has_name and has_price) else 0.8)

        product = ProductData(
            name=str(name),
            price=price_str,
            currency=inferred_currency,
            price_numeric=price_num,
            image=str(image),
            url=str(url),
            availability=primary_avail,
            brand=brand,
            description=str(description)[:200],
            sku=str(sku),
            rating=rating,
            source_method="json-ld",
            confidence=confidence,
            variants=variants,
        )
        if product.is_valid():
            results.append(product)

        if not results and name:
            results.append(ProductData(
                name=str(name), brand=brand, image=str(image),
                url=str(url), sku=str(sku), rating=rating,
                description=str(description)[:200],
                source_method="json-ld",
                confidence=0.7,
            ))

        return results

    @staticmethod
    def extract_meta_tags(page_source: str) -> ProductData:
        """Extract product info from Open Graph and standard meta tags."""
        tree = html.fromstring(page_source)
        product = ProductData(source_method="meta-tags", confidence=0.7)

        meta_map = {
            "og:title":                "name",
            "og:description":          "description",
            "og:image":                "image",
            "og:url":                  "url",
            "product:price:amount":    "price",
            "product:price:currency":  "currency",
            "product:brand":           "brand",
            "product:availability":    "availability",
        }

        for meta in tree.xpath("//meta"):
            prop = meta.get("property", "") or meta.get("name", "")
            content = meta.get("content", "")
            if prop in meta_map and content:
                setattr(product, meta_map[prop], content)

        if product.price and not product.currency:
            product.currency = _infer_currency(product.price)
        if product.price:
            product.price_numeric = _parse_price_numeric(product.price)

        return product if product.is_valid() else ProductData()

    @staticmethod
    def extract_microdata(page_source: str) -> list[ProductData]:
        """Extract from HTML5 microdata (itemprop attributes)."""
        products = []
        tree = html.fromstring(page_source)

        containers = tree.xpath('//*[@itemtype]')
        for container in containers:
            itemtype = container.get("itemtype", "")
            if "Product" not in itemtype:
                continue

            product = ProductData(source_method="microdata", confidence=0.9)

            name_el = container.xpath('.//*[@itemprop="name"]')
            if name_el:
                product.name = name_el[0].text_content().strip()

            price_el = container.xpath('.//*[@itemprop="price"]')
            if price_el:
                product.price = (
                    price_el[0].get("content", "") or
                    price_el[0].text_content().strip()
                )

            currency_el = container.xpath('.//*[@itemprop="priceCurrency"]')
            if currency_el:
                product.currency = (
                    currency_el[0].get("content", "") or
                    currency_el[0].text_content().strip()
                )

            brand_el = container.xpath('.//*[@itemprop="brand"]')
            if brand_el:
                product.brand = brand_el[0].text_content().strip()

            image_el = container.xpath('.//*[@itemprop="image"]')
            if image_el:
                product.image = _lazy_image_src(image_el[0])

            avail_el = container.xpath('.//*[@itemprop="availability"]')
            if avail_el:
                avail = avail_el[0].get("content", "") or avail_el[0].text_content().strip()
                product.availability = avail.rsplit("/", 1)[-1] if avail else ""

            if not product.currency and product.price:
                product.currency = _infer_currency(product.price)
            if product.price:
                product.price_numeric = _parse_price_numeric(product.price)

            if product.is_valid():
                products.append(product)

        return products


# ═══════════════════════════════════════════
#  Network Response Miner
# ═══════════════════════════════════════════

class NetworkMiner:
    """Analyze intercepted network responses for product/price data."""

    PRODUCT_KEYWORDS = [
        "product", "item", "price", "offer", "listing",
        "catalog", "sku", "variant", "merchandise",
    ]

    @staticmethod
    def analyze_response(url: str, body: str, content_type: str) -> list[ProductData]:
        """Try to extract product data from a network response body."""
        products = []

        if "json" not in content_type.lower() and "javascript" not in content_type.lower():
            return products

        try:
            data = json.loads(body)
        except (json.JSONDecodeError, ValueError):
            m = re.search(r'[\[{].*[}\]]', body, re.DOTALL)
            if m:
                try:
                    data = json.loads(m.group())
                except (json.JSONDecodeError, ValueError):
                    return products
            else:
                return products

        return NetworkMiner._extract_from_json(data, url)

    @staticmethod
    def _extract_from_json(data: Any, source_url: str, depth: int = 0) -> list[ProductData]:
        """Recursively search JSON for product-like structures."""
        if depth > 8:
            return []

        products = []

        if isinstance(data, dict):
            if NetworkMiner._looks_like_product(data):
                product = NetworkMiner._parse_product_dict(data, source_url)
                if product.is_valid():
                    products.append(product)
            else:
                for value in data.values():
                    products.extend(NetworkMiner._extract_from_json(value, source_url, depth + 1))

        elif isinstance(data, list):
            for item in data[:100]:
                products.extend(NetworkMiner._extract_from_json(item, source_url, depth + 1))

        return products

    @staticmethod
    def _looks_like_product(d: dict) -> bool:
        """Heuristic: does this dict look like a product?"""
        keys_lower = {k.lower() for k in d.keys()}
        has_name = any(k in keys_lower for k in [
            "name", "title", "product_name", "productname", "item_name",
        ])
        has_price = any(k in keys_lower for k in [
            "price", "sale_price", "saleprice", "current_price", "currentprice",
            "regular_price", "regularprice", "offer_price", "offerprice",
            "list_price", "listprice", "amount", "cost",
        ])
        return has_name and has_price

    @staticmethod
    def _parse_product_dict(d: dict, source_url: str) -> ProductData:
        """Extract product fields from a dict using common key patterns."""
        product = ProductData(source_method="network-api", confidence=0.85)
        key_map = {k.lower(): k for k in d.keys()}

        for candidate in ["name", "title", "product_name", "productname", "item_name", "itemname"]:
            if candidate in key_map:
                val = d[key_map[candidate]]
                if isinstance(val, str):
                    product.name = val
                    break

        for candidate in [
            "sale_price", "saleprice", "current_price", "currentprice",
            "offer_price", "offerprice", "price", "list_price", "listprice",
            "regular_price", "regularprice", "amount", "cost",
        ]:
            if candidate in key_map:
                val = d[key_map[candidate]]
                if val is not None and str(val).strip() and str(val).strip() != "0":
                    product.price = str(val).strip()
                    break

        for candidate in ["currency", "currency_code", "currencycode", "price_currency"]:
            if candidate in key_map:
                product.currency = str(d[key_map[candidate]])
                break

        if not product.currency and product.price:
            product.currency = _infer_currency(product.price)
        if product.price:
            product.price_numeric = _parse_price_numeric(product.price)

        for candidate in ["brand", "brand_name", "brandname", "manufacturer"]:
            if candidate in key_map:
                val = d[key_map[candidate]]
                product.brand = val.get("name", str(val)) if isinstance(val, dict) else str(val)
                break

        for candidate in ["image", "image_url", "imageurl", "thumbnail", "img", "photo"]:
            if candidate in key_map:
                val = d[key_map[candidate]]
                product.image = str(val[0]) if isinstance(val, list) and val else str(val)
                break

        for candidate in ["sku", "product_id", "productid", "item_id", "itemid", "id"]:
            if candidate in key_map:
                product.sku = str(d[key_map[candidate]])
                break

        for candidate in ["url", "product_url", "producturl", "link", "href"]:
            if candidate in key_map:
                product.url = str(d[key_map[candidate]])
                break

        if not product.url:
            product.url = source_url

        # Collect variants if present
        variants_raw = d.get(key_map.get("variants", ""), d.get(key_map.get("options", ""), None))
        if isinstance(variants_raw, list):
            for v in variants_raw[:20]:
                if isinstance(v, dict):
                    variant = {}
                    for vk in ("name", "title", "price", "sku", "id"):
                        if vk in {k.lower() for k in v.keys()}:
                            variant[vk] = str(v.get(vk, ""))
                    if variant:
                        product.variants.append(variant)

        return product


# ═══════════════════════════════════════════
#  Heuristic DOM Analyzer
# ═══════════════════════════════════════════

class DOMAnalyzer:
    """Heuristic DOM analysis with proximity-based pairing and container validation."""

    @staticmethod
    def _is_price_text(text: str) -> bool:
        """Check if text looks like a price."""
        text = text.strip()
        if not text or len(text) > 50:
            return False
        for pattern in PRICE_PATTERNS:
            if pattern.search(text):
                return True
        return False

    @staticmethod
    def _validate_container(container) -> bool:
        """Validate a container element — must satisfy ≥2 of 3 quality criteria."""
        score = 0
        # 1. Contains price-like text somewhere inside
        if DOMAnalyzer._is_price_text(container.text_content()):
            score += 1
        # 2. Contains a heading or name-like element
        for sel in ("h1", "h2", "h3", "h4",
                    "[class*='name']", "[class*='title']", "[class*='heading']"):
            try:
                if container.cssselect(sel):
                    score += 1
                    break
            except Exception:
                continue
        # 3. Contains a link or image (typical product card structure)
        try:
            if container.cssselect("a[href], img"):
                score += 1
        except Exception:
            pass
        return score >= 2

    @staticmethod
    def find_prices(tree) -> list[tuple[str, str, Any]]:
        """Find price elements. Returns (price_text, selector, element) tuples."""
        results = []
        seen_ids: set[int] = set()
        for selector in PRICE_CSS_PATTERNS:
            try:
                for el in tree.cssselect(selector):
                    if id(el) in seen_ids:
                        continue
                    text = el.text_content().strip()
                    if text and DOMAnalyzer._is_price_text(text):
                        results.append((text, selector, el))
                        seen_ids.add(id(el))
            except Exception:
                continue
        return results

    @staticmethod
    def find_product_names(tree) -> list[tuple[str, str, Any]]:
        """Find name elements. Returns (name_text, selector, element) tuples."""
        results = []
        seen_ids: set[int] = set()
        for selector in PRODUCT_NAME_CSS_PATTERNS:
            try:
                for el in tree.cssselect(selector):
                    if id(el) in seen_ids:
                        continue
                    text = el.text_content().strip()
                    if text and 3 < len(text) < 300:
                        results.append((text, selector, el))
                        seen_ids.add(id(el))
            except Exception:
                continue
        return results

    @staticmethod
    def find_product_containers(tree) -> tuple[list, str]:
        """Find validated repeating product containers.
        Returns (element_list, winning_selector)."""
        for selector in PRODUCT_CONTAINER_CSS:
            try:
                elements = tree.cssselect(selector)
                if len(elements) < 2:
                    continue
                # Validate: at least 50% of candidates must pass quality check
                valid = [el for el in elements if DOMAnalyzer._validate_container(el)]
                if len(valid) >= 2 and len(valid) >= len(elements) * 0.5:
                    return valid, selector
            except Exception:
                continue
        return [], ""

    @staticmethod
    def pair_by_proximity(
        price_tuples: list[tuple[str, str, Any]],
        name_tuples: list[tuple[str, str, Any]],
    ) -> list[tuple[Any, Any]]:
        """Pair each price element with the closest name element by DOM distance.
        Returns list of (price_el, name_el) pairs."""
        if not price_tuples or not name_tuples:
            return []

        MAX_DISTANCE = 20  # maximum acceptable hop distance
        pairs = []
        used_name_indices: set[int] = set()

        for price_text, price_sel, price_el in price_tuples:
            best_dist = MAX_DISTANCE + 1
            best_idx = -1
            for i, (name_text, name_sel, name_el) in enumerate(name_tuples):
                if i in used_name_indices:
                    continue
                dist = _dom_distance(price_el, name_el)
                if dist < best_dist:
                    best_dist = dist
                    best_idx = i
            if best_idx >= 0 and best_dist <= MAX_DISTANCE:
                used_name_indices.add(best_idx)
                pairs.append((price_tuples[price_tuples.index((price_text, price_sel, price_el))],
                               name_tuples[best_idx]))
        return pairs

    @staticmethod
    def extract_variants_from_dom(tree) -> list[dict]:
        """Extract product variants from select/option elements with data-price."""
        variants = []
        for select in tree.cssselect("select"):
            for option in select.cssselect("option"):
                data_price = (
                    option.get("data-price", "") or
                    option.get("data-variant-price", "") or
                    option.get("data-option-price", "")
                )
                if data_price:
                    variant: dict[str, str] = {
                        "name": option.text_content().strip(),
                        "price": data_price,
                    }
                    sku = option.get("data-sku", "") or option.get("value", "")
                    if sku:
                        variant["sku"] = sku
                    variants.append(variant)
        return variants

    @staticmethod
    def extract_detail_page(tree, current_url: str) -> list[ProductData]:
        """Extract a single product from a detail page (1 product expected)."""
        product = ProductData(source_method="dom-detail", confidence=0.55, url=current_url)
        winning: dict[str, str] = {}

        # Name: prefer h1, then name-pattern selectors
        for tag in ("h1", "h2"):
            els = tree.xpath(f'//{tag}')
            if els:
                text = els[0].text_content().strip()
                if 3 < len(text) < 300:
                    product.name = text
                    winning["name"] = tag
                    break
        if not product.name:
            for sel in PRODUCT_NAME_CSS_PATTERNS:
                try:
                    els = tree.cssselect(sel)
                    if els:
                        text = els[0].text_content().strip()
                        if 3 < len(text) < 300:
                            product.name = text
                            winning["name"] = sel
                            break
                except Exception:
                    continue

        # Price: try CSS patterns, then regex fallback
        for sel in PRICE_CSS_PATTERNS:
            try:
                els = tree.cssselect(sel)
                if els:
                    text = els[0].text_content().strip()
                    if DOMAnalyzer._is_price_text(text):
                        product.price = text
                        winning["price"] = sel
                        break
            except Exception:
                continue
        if not product.price:
            page_text = tree.text_content()
            for pattern in PRICE_PATTERNS:
                m = pattern.search(page_text)
                if m:
                    product.price = m.group().strip()
                    break

        # Image: structured itemprop first, then product-image patterns
        for sel in ('[itemprop="image"]', '.product-image img',
                    '[class*="product"] img', '.gallery img', 'img[class*="main"]'):
            try:
                els = tree.cssselect(sel)
                if els:
                    src = _lazy_image_src(els[0], current_url)
                    if src:
                        product.image = src
                        break
            except Exception:
                continue

        # Currency inference + numeric
        if product.price:
            if not product.currency:
                product.currency = _infer_currency(product.price)
            product.price_numeric = _parse_price_numeric(product.price)

        # Variants from DOM selects
        product.variants = DOMAnalyzer.extract_variants_from_dom(tree)

        if winning:
            product.winning_selectors = winning

        return [product] if product.is_valid() else []

    @staticmethod
    def extract_from_containers(tree, current_url: str = "") -> list[ProductData]:
        """Find validated product containers and extract name+price from each."""
        containers, container_sel = DOMAnalyzer.find_product_containers(tree)
        if not containers:
            return []

        products = []
        for container in containers:
            product = ProductData(source_method="dom-container", confidence=0.6, url=current_url)
            winning: dict[str, str] = {"container": container_sel}

            # Name: try name CSS patterns inside container
            for sel in PRODUCT_NAME_CSS_PATTERNS[:12]:
                try:
                    matches = container.cssselect(sel)
                    if matches:
                        text = matches[0].text_content().strip()
                        if 3 < len(text) < 200:
                            product.name = text
                            winning["name"] = sel
                            break
                except Exception:
                    continue
            # Fallback: first heading
            if not product.name:
                for tag in ("h2", "h3", "h4", "h1",
                            "a[class*='name']", "a[class*='title']"):
                    try:
                        matches = container.cssselect(tag)
                        if matches:
                            text = matches[0].text_content().strip()
                            if 3 < len(text) < 200:
                                product.name = text
                                winning["name"] = tag
                                break
                    except Exception:
                        continue

            # Price: try CSS patterns inside container
            for sel in PRICE_CSS_PATTERNS[:15]:
                try:
                    matches = container.cssselect(sel)
                    if matches:
                        text = matches[0].text_content().strip()
                        if DOMAnalyzer._is_price_text(text):
                            product.price = text
                            winning["price"] = sel
                            break
                except Exception:
                    continue
            # Fallback: regex on container text
            if not product.price:
                container_text = container.text_content()
                for pattern in PRICE_PATTERNS:
                    m = pattern.search(container_text)
                    if m:
                        product.price = m.group().strip()
                        break

            # Image: full lazy cascade
            imgs = container.cssselect("img")
            if imgs:
                product.image = _lazy_image_src(imgs[0], current_url)

            # Link
            links = container.cssselect("a[href]")
            if links:
                href = links[0].get("href", "")
                product.url = urljoin(current_url, href) if href and current_url else href

            # Currency inference + numeric
            if product.price:
                if not product.currency:
                    product.currency = _infer_currency(product.price)
                product.price_numeric = _parse_price_numeric(product.price)

            if winning:
                product.winning_selectors = winning

            if product.is_valid():
                products.append(product)

        return products

    @staticmethod
    def extract_all_heuristic(page_source: str, current_url: str = "") -> list[ProductData]:
        """Run full heuristic extraction. Dispatches to detail or listing path."""
        try:
            tree = html.fromstring(page_source)
        except Exception:
            return []

        page_type = detect_page_type(page_source, current_url)

        if page_type == "detail":
            # Detail page: single product, use h1 as canonical name
            products = DOMAnalyzer.extract_detail_page(tree, current_url)
            if products:
                return products

        # Listing path: validated containers
        products = DOMAnalyzer.extract_from_containers(tree, current_url)
        if len(products) >= 2:
            return products

        # Proximity-based pairing fallback
        price_tuples = DOMAnalyzer.find_prices(tree)
        name_tuples = DOMAnalyzer.find_product_names(tree)

        if price_tuples and name_tuples:
            pairs = DOMAnalyzer.pair_by_proximity(price_tuples, name_tuples)
            for (price_text, _p_sel, _p_el), (name_text, _n_sel, _n_el) in pairs:
                products.append(ProductData(
                    name=name_text,
                    price=price_text,
                    currency=_infer_currency(price_text),
                    price_numeric=_parse_price_numeric(price_text),
                    url=current_url,
                    source_method="dom-heuristic",
                    confidence=0.4,
                ))
        elif price_tuples:
            for price_text, _, _ in price_tuples:
                products.append(ProductData(
                    price=price_text,
                    currency=_infer_currency(price_text),
                    price_numeric=_parse_price_numeric(price_text),
                    url=current_url,
                    source_method="dom-heuristic",
                    confidence=0.3,
                ))
        elif name_tuples:
            for name_text, _, _ in name_tuples:
                products.append(ProductData(
                    name=name_text,
                    url=current_url,
                    source_method="dom-heuristic",
                    confidence=0.25,
                ))

        return products


# ═══════════════════════════════════════════
#  OCR Fallback
# ═══════════════════════════════════════════

class OCRExtractor:
    """Screenshot-based OCR fallback for canvas/image-rendered prices."""

    _available: bool | None = None

    @classmethod
    def is_available(cls) -> bool:
        if cls._available is None:
            try:
                from PIL import Image
                import pytesseract
                cls._available = True
            except ImportError:
                cls._available = False
                logger.warning("OCR not available: install Pillow and pytesseract")
        return cls._available

    @staticmethod
    async def extract_from_screenshot(
        page, selectors: list[str] | None = None
    ) -> list[ProductData]:
        """Take a screenshot and OCR it for price data."""
        if not OCRExtractor.is_available():
            return []

        from PIL import Image
        import pytesseract

        products = []

        try:
            if selectors:
                for selector in selectors:
                    try:
                        element = await page.query_selector(selector)
                        if element:
                            screenshot_bytes = await element.screenshot()
                            img = Image.open(io.BytesIO(screenshot_bytes))
                            text = pytesseract.image_to_string(img).strip()
                            if text:
                                for pattern in PRICE_PATTERNS:
                                    m = pattern.search(text)
                                    if m:
                                        price_str = m.group().strip()
                                        products.append(ProductData(
                                            price=price_str,
                                            currency=_infer_currency(price_str),
                                            price_numeric=_parse_price_numeric(price_str),
                                            source_method="ocr-element",
                                            confidence=0.2,
                                        ))
                    except Exception as e:
                        logger.debug(f"OCR element error for {selector}: {e}")
            else:
                screenshot_bytes = await page.screenshot(full_page=False)
                img = Image.open(io.BytesIO(screenshot_bytes))
                text = pytesseract.image_to_string(img).strip()
                for pattern in PRICE_PATTERNS:
                    for m in pattern.finditer(text):
                        price_str = m.group().strip()
                        products.append(ProductData(
                            price=price_str,
                            currency=_infer_currency(price_str),
                            price_numeric=_parse_price_numeric(price_str),
                            source_method="ocr-fullpage",
                            confidence=0.2,
                        ))

        except Exception as e:
            logger.warning(f"OCR extraction failed: {e}")

        return products


# ═══════════════════════════════════════════
#  Browser Automation Helpers
# ═══════════════════════════════════════════

class BrowserAutomation:
    """Advanced browser interaction helpers for Playwright pages."""

    @staticmethod
    async def dismiss_cookie_consent(page) -> bool:
        """Try to click cookie consent accept buttons."""
        for selector in COOKIE_DISMISS_SELECTORS:
            try:
                button = await page.query_selector(selector)
                if button and await button.is_visible():
                    await button.click()
                    logger.info(f"Dismissed cookie consent via: {selector}")
                    await page.wait_for_timeout(500)
                    return True
            except Exception:
                continue
        return False

    @staticmethod
    async def dismiss_overlays(page) -> int:
        """Try to close popups, modals, and overlays. Returns count dismissed."""
        dismissed = 0
        for selector in OVERLAY_DISMISS_SELECTORS:
            try:
                buttons = await page.query_selector_all(selector)
                for button in buttons:
                    if await button.is_visible():
                        await button.click()
                        dismissed += 1
                        await page.wait_for_timeout(300)
            except Exception:
                continue
        if dismissed == 0:
            try:
                await page.keyboard.press("Escape")
                await page.wait_for_timeout(300)
            except Exception:
                pass
        if dismissed:
            logger.info(f"Dismissed {dismissed} overlays/popups")
        return dismissed

    @staticmethod
    async def remove_overlay_elements(page) -> int:
        """Forcefully remove overlay/modal DOM elements via JavaScript."""
        removed = await page.evaluate("""() => {
            let removed = 0;
            const allElements = document.querySelectorAll('*');
            for (const el of allElements) {
                const style = window.getComputedStyle(el);
                if ((style.position === 'fixed' || style.position === 'sticky') &&
                    style.zIndex > 100 &&
                    el.tagName !== 'HEADER' && el.tagName !== 'NAV') {
                    const rect = el.getBoundingClientRect();
                    if (rect.width > window.innerWidth * 0.5 &&
                        rect.height > window.innerHeight * 0.3) {
                        el.remove();
                        removed++;
                    }
                }
            }
            const overlaySelectors = [
                '.modal-backdrop', '.overlay-backdrop',
                '[class*="modal-overlay"]', '[class*="popup-overlay"]',
                '[class*="backdrop"]', '.fancybox-overlay',
            ];
            for (const sel of overlaySelectors) {
                document.querySelectorAll(sel).forEach(el => {
                    el.remove();
                    removed++;
                });
            }
            document.body.style.overflow = 'auto';
            document.documentElement.style.overflow = 'auto';
            return removed;
        }""")
        if removed:
            logger.info(f"Force-removed {removed} overlay elements from DOM")
        return removed

    @staticmethod
    async def extract_shadow_dom(page) -> str:
        """Traverse shadow DOMs and extract their inner HTML."""
        shadow_html = await page.evaluate("""() => {
            function getShadowContent(root) {
                let html = '';
                const elements = root.querySelectorAll('*');
                for (const el of elements) {
                    if (el.shadowRoot) {
                        html += el.shadowRoot.innerHTML;
                        html += getShadowContent(el.shadowRoot);
                    }
                }
                return html;
            }
            return getShadowContent(document);
        }""")
        return shadow_html or ""

    @staticmethod
    async def extract_computed_prices(page) -> list[dict]:
        """Extract text that might be rendered via CSS (::before/::after content)."""
        return await page.evaluate("""() => {
            const results = [];
            const priceSelectors = [
                '[class*="price"]', '[class*="Price"]',
                '[data-price]', '.money', '.amount',
            ];
            for (const selector of priceSelectors) {
                const elements = document.querySelectorAll(selector);
                for (const el of elements) {
                    const before = window.getComputedStyle(el, '::before').content;
                    const after = window.getComputedStyle(el, '::after').content;
                    const text = el.textContent.trim();
                    const dataPrice = el.getAttribute('data-price') || '';
                    const content = el.getAttribute('content') || '';
                    if (text || (before && before !== 'none') ||
                        (after && after !== 'none') || dataPrice || content) {
                        results.push({
                            text, before: before !== 'none' ? before : '',
                            after: after !== 'none' ? after : '',
                            dataPrice, content, selector,
                        });
                    }
                }
            }
            return results;
        }""")

    @staticmethod
    async def extract_iframes(page, enabled: bool = False) -> list[str]:
        """Extract HTML from same-origin iframes (cross-origin will silently fail)."""
        if not enabled:
            return []
        sources = []
        try:
            for frame in page.frames[1:]:  # skip main frame
                try:
                    content = await frame.content()
                    if content and len(content) > 500:
                        sources.append(content)
                        logger.debug(f"Extracted iframe content: {frame.url[:60]}")
                except Exception:
                    pass  # cross-origin frames are expected to fail
        except Exception:
            pass
        return sources

    @staticmethod
    async def simulate_human_mouse(page) -> None:
        """Move mouse in natural patterns to bypass interaction detection."""
        import random
        viewport = page.viewport_size
        if not viewport:
            return
        w, h = viewport["width"], viewport["height"]
        x, y = random.randint(100, w - 100), random.randint(100, h - 100)
        for _ in range(random.randint(3, 7)):
            target_x = random.randint(50, w - 50)
            target_y = random.randint(50, h - 50)
            steps = random.randint(5, 15)
            for step in range(steps):
                t = step / steps
                cx = int(x + (target_x - x) * t + random.randint(-5, 5))
                cy = int(y + (target_y - y) * t + random.randint(-5, 5))
                await page.mouse.move(max(0, min(w, cx)), max(0, min(h, cy)))
                await page.wait_for_timeout(random.randint(10, 30))
            x, y = target_x, target_y
            await page.wait_for_timeout(random.randint(50, 200))

    @staticmethod
    async def wait_for_prices(page, timeout: int = 10000) -> bool:
        """Wait until price elements appear on the page."""
        combined = ", ".join([
            '[class*="price"]', '[itemprop="price"]',
            '[data-price]', '.money', '.amount',
        ])
        try:
            await page.wait_for_selector(combined, timeout=timeout)
            return True
        except Exception:
            return False


# ═══════════════════════════════════════════
#  Master Intelligence Orchestrator
# ═══════════════════════════════════════════

class SmartExtractor:
    """Orchestrates all extraction methods and returns deduplicated, confidence-sorted results."""

    @staticmethod
    def extract_all(
        page_source: str,
        current_url: str = "",
        network_captures: list[NetworkCapture] | None = None,
    ) -> list[ProductData]:
        """Run all extraction methods and return deduplicated products sorted by confidence."""
        all_products: list[ProductData] = []

        # 1. JSON-LD (highest confidence)
        jsonld = StructuredDataExtractor.extract_jsonld(page_source)
        all_products.extend(jsonld)
        if jsonld:
            logger.info(f"JSON-LD: found {len(jsonld)} products")

        # 2. Microdata
        microdata = StructuredDataExtractor.extract_microdata(page_source)
        all_products.extend(microdata)
        if microdata:
            logger.info(f"Microdata: found {len(microdata)} products")

        # 3. Meta tags (single product pages)
        meta = StructuredDataExtractor.extract_meta_tags(page_source)
        if meta.is_valid():
            all_products.append(meta)
            logger.info("Meta tags: found product data")

        # 4. Network response mining
        if network_captures:
            for capture in network_captures:
                api_products = NetworkMiner.analyze_response(
                    capture.url, capture.body, capture.content_type
                )
                all_products.extend(api_products)
                if api_products:
                    logger.info(
                        f"Network API ({capture.url[:60]}): found {len(api_products)} products"
                    )

        # 5. DOM heuristic fallback (dispatches to detail or listing path internally)
        if len(all_products) < 2:
            heuristic = DOMAnalyzer.extract_all_heuristic(page_source, current_url)
            all_products.extend(heuristic)
            if heuristic:
                logger.info(f"DOM heuristic: found {len(heuristic)} products")

        return SmartExtractor._deduplicate(all_products)

    @staticmethod
    def _deduplicate(products: list[ProductData]) -> list[ProductData]:
        """Remove duplicates by name+price, skip fully empty entries, sort by confidence."""
        seen: set[tuple[str, str]] = set()
        unique: list[ProductData] = []
        for p in products:
            key = (p.name.lower().strip(), p.price.strip())
            if not key[0] and not key[1]:
                continue  # fully empty — discard
            if key not in seen:
                seen.add(key)
                unique.append(p)
        # Sort highest confidence first
        return sorted(unique, key=lambda p: p.confidence, reverse=True)
