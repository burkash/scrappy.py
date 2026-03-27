from __future__ import annotations

import asyncio
import json
import random
import re
from dataclasses import dataclass, field
from typing import Callable
from urllib.parse import urljoin

from lxml import html

from scraping.captcha import CaptchaDetector, StubCaptchaSolver
from scraping.configs import (
    USER_AGENTS, StealthConfig, ScrollConfig, IntelligenceConfig,
    COMMON_VIEWPORTS, TRACKER_DOMAINS, PRODUCT_API_PATTERNS,
)
from scraping.intelligence import (
    SmartExtractor, BrowserAutomation, OCRExtractor, NetworkCapture,
    NetworkMiner, StructuredDataExtractor, DOMAnalyzer, ProductData,
    detect_pagination, is_spa_shell,
)
from scraping.proxy import ProxyRotator
from utils.logger import logger


@dataclass
class ScrapeConfig:
    url: str
    selectors: list[tuple[str, str, str]]  # (field, type, selector)
    next_page_selector: str = ""
    next_page_selector_type: str = "CSS"
    page_limit: int = 1
    timeout: int = 15
    retries: int = 3
    delay: float = 1.0
    use_browser: bool = False
    headless: bool = True
    stealth: bool = True
    stealth_config: StealthConfig = field(default_factory=StealthConfig)
    scroll_config: ScrollConfig = field(default_factory=ScrollConfig)
    intelligence_config: IntelligenceConfig = field(default_factory=IntelligenceConfig)
    persist_page: bool = False
    result_order: str = "grouped"  # "grouped" or "interleaved"
    concurrency: int = 3
    proxies: list[str] = field(default_factory=list)
    # LLM extraction
    nl_query: str = ""
    use_llm: bool = False
    llm_model: str = "qwen2.5:7b"


class ScrapingEngine:
    def __init__(
        self,
        config: ScrapeConfig,
        on_result: Callable[[list], None] | None = None,
        on_progress: Callable[[int], None] | None = None,
        on_status: Callable[[dict], None] | None = None,
        should_stop: Callable[[], bool] | None = None,
    ):
        self.config = config
        self.on_result = on_result or (lambda x: None)
        self.on_progress = on_progress or (lambda x: None)
        self.on_status = on_status or (lambda x: None)
        self.should_stop = should_stop or (lambda: False)
        self.proxy_rotator = ProxyRotator(config.proxies) if config.proxies else None
        self.captcha_solver = StubCaptchaSolver()
        self._browser = None
        self._session = None
        self._results_count = 0
        self._network_captures: list[NetworkCapture] = []
        self._api_patterns = [re.compile(p, re.IGNORECASE) for p in PRODUCT_API_PATTERNS]

    def _emit_status(self, page: int, current_url: str, status_text: str) -> None:
        self.on_status({
            "page": page,
            "total_pages": self.config.page_limit,
            "current_url": current_url,
            "results_count": self._results_count,
            "status_text": status_text,
        })

    async def _delay(self) -> None:
        delay = self.config.delay
        if delay <= 0:
            return
        sc = self.config.stealth_config
        if sc.enabled and sc.random_delays:
            delay *= random.uniform(0.7, 1.3)
        await asyncio.sleep(delay)

    async def _scroll_page(self, page) -> None:
        scr = self.config.scroll_config
        if not scr.enabled:
            return

        viewport = page.viewport_size
        vh = viewport["height"] if viewport else 800
        distance = scr.scroll_distance if scr.scroll_distance > 0 else vh

        for i in range(scr.scroll_count):
            if self.should_stop():
                return

            if scr.pattern == "smooth":
                step = max(distance // 20, 10)
                for _ in range(0, distance, step):
                    await page.evaluate(f"window.scrollBy(0, {step})")
                    await asyncio.sleep(random.uniform(0.02, 0.06))

            elif scr.pattern == "stepped":
                await page.evaluate(f"window.scrollBy(0, {distance})")

            elif scr.pattern == "random":
                actual = int(distance * random.uniform(0.5, 1.5))
                parts = random.randint(2, 5)
                for _ in range(parts):
                    chunk = actual // parts + random.randint(-20, 20)
                    await page.evaluate(f"window.scrollBy(0, {max(chunk, 10)})")
                    await asyncio.sleep(random.uniform(0.05, 0.15))

            else:
                await page.evaluate(f"window.scrollBy(0, {distance})")

            pause = scr.scroll_delay
            if scr.pattern == "random":
                pause *= random.uniform(0.5, 1.5)
            await asyncio.sleep(pause)

        if scr.wait_after > 0:
            await asyncio.sleep(scr.wait_after)

    async def run(self) -> None:
        try:
            if self.config.use_browser:
                await self._run_browser()
            else:
                await self._run_requests()
        finally:
            await self._cleanup()

    # ══════════════════════════════════════
    #  Network Interception
    # ══════════════════════════════════════

    def _should_capture_response(self, url: str, content_type: str) -> bool:
        """Check if this network response might contain product data."""
        if "json" not in content_type and "javascript" not in content_type:
            return False
        return any(p.search(url) for p in self._api_patterns)

    async def _setup_network_intercept(self, page) -> None:
        """Attach response listener to capture API calls with product data."""
        ic = self.config.intelligence_config
        if not ic.enabled or not ic.use_network_intercept:
            return

        async def handle_response(response):
            try:
                content_type = response.headers.get("content-type", "")
                url = response.url

                if self._should_capture_response(url, content_type):
                    body = await response.text()
                    if body and len(body) < 5_000_000:  # skip huge responses
                        capture = NetworkCapture(
                            url=url,
                            method=response.request.method,
                            status=response.status,
                            content_type=content_type,
                            body=body,
                        )
                        self._network_captures.append(capture)
                        logger.debug(f"Captured API response: {url[:80]}")
            except Exception:
                pass

        page.on("response", handle_response)

    # ══════════════════════════════════════
    #  Smart Pre-Extraction (Browser)
    # ══════════════════════════════════════

    async def _run_smart_pre_extraction(self, page) -> None:
        """Run intelligence features before main extraction."""
        ic = self.config.intelligence_config
        if not ic.enabled:
            return

        # Dismiss cookie consent
        if ic.dismiss_cookies:
            await BrowserAutomation.dismiss_cookie_consent(page)

        # Simulate human mouse movement
        if ic.simulate_mouse:
            await BrowserAutomation.simulate_human_mouse(page)

        # Dismiss overlays (try clicking close buttons)
        if ic.dismiss_overlays:
            await BrowserAutomation.dismiss_overlays(page)

        # Force-remove overlay elements from DOM
        if ic.remove_overlays_force:
            await BrowserAutomation.remove_overlay_elements(page)

        # Wait for price elements to appear
        if ic.wait_for_prices:
            await BrowserAutomation.wait_for_prices(page, ic.price_wait_timeout)

    async def _run_smart_extraction(self, page, page_source: str, current_url: str) -> None:
        """Run all smart extraction methods and emit results."""
        ic = self.config.intelligence_config
        if not ic.enabled:
            return

        # SPA shell detection — wait for full render if necessary
        if is_spa_shell(page_source):
            logger.warning("SPA shell detected — waiting for full render")
            self._emit_status(0, current_url, "SPA shell — waiting for render...")
            try:
                await page.wait_for_load_state("networkidle", timeout=8000)
            except Exception:
                pass
            page_source = await page.content()
            if is_spa_shell(page_source):
                logger.warning("Page still appears to be SPA shell after waiting")

        # Gather additional content from shadow DOM
        extra_html = ""
        if ic.use_shadow_dom:
            shadow = await BrowserAutomation.extract_shadow_dom(page)
            if shadow:
                extra_html = shadow
                logger.info(f"Shadow DOM: extracted {len(shadow)} chars")

        # Extract computed CSS prices
        computed_products: list[ProductData] = []
        if ic.use_computed_styles:
            computed_data = await BrowserAutomation.extract_computed_prices(page)
            for item in computed_data:
                price_text = (
                    item.get("dataPrice") or
                    item.get("content") or
                    item.get("text") or ""
                ).strip()
                before = item.get("before", "").strip("'\" ")
                after = item.get("after", "").strip("'\" ")
                if before:
                    price_text = before + price_text
                if after:
                    price_text = price_text + after
                if price_text and DOMAnalyzer._is_price_text(price_text):
                    computed_products.append(ProductData(
                        price=price_text,
                        source_method="computed-css",
                        confidence=0.5,
                    ))

        # OCR fallback
        ocr_products: list[ProductData] = []
        if ic.use_ocr_fallback and OCRExtractor.is_available():
            ocr_products = await OCRExtractor.extract_from_screenshot(page)

        # Same-origin iframe extraction (opt-in)
        iframe_sources: list[str] = []
        if ic.extract_iframes:
            iframe_sources = await BrowserAutomation.extract_iframes(page, enabled=True)

        # Run the master smart extractor on HTML + shadow content
        full_source = page_source
        if extra_html:
            full_source = page_source + f"<div>{extra_html}</div>"

        captures = self._network_captures if ic.use_network_intercept else None
        products = SmartExtractor.extract_all(full_source, current_url, captures)

        # Merge iframe products
        for iframe_src in iframe_sources:
            iframe_products = SmartExtractor.extract_all(iframe_src, current_url, None)
            products.extend(iframe_products)
            if iframe_products:
                logger.info(f"Iframe: found {len(iframe_products)} products")

        # Merge computed CSS and OCR results
        products.extend(computed_products)
        products.extend(ocr_products)

        # Deduplicate and sort by confidence
        products = SmartExtractor._deduplicate(products)

        # Emit results
        for product in products:
            data = product.to_dict()
            name = data.get("name", "")
            price = data.get("price", "")
            currency = data.get("currency", "")
            price_display = f"{currency} {price}".strip() if currency else price

            if name:
                self._results_count += 1
                self.on_result([["Product Name", name, current_url]])
            if price_display:
                self._results_count += 1
                self.on_result([["Price", price_display, current_url]])
            if data.get("price_numeric"):
                self._results_count += 1
                self.on_result([["Price (numeric)", str(data["price_numeric"]), current_url]])
            if data.get("brand"):
                self._results_count += 1
                self.on_result([["Brand", data["brand"], current_url]])
            if data.get("availability"):
                self._results_count += 1
                self.on_result([["Availability", data["availability"], current_url]])
            if data.get("sku"):
                self._results_count += 1
                self.on_result([["SKU", data["sku"], current_url]])
            if data.get("rating"):
                self._results_count += 1
                self.on_result([["Rating", data["rating"], current_url]])
            if data.get("image"):
                self._results_count += 1
                self.on_result([["Image URL", data["image"], current_url]])
            if data.get("variants"):
                for i, variant in enumerate(data["variants"], 1):
                    v_str = " | ".join(
                        f"{k}: {v}" for k, v in variant.items()
                        if v and k != "source_method"
                    )
                    if v_str:
                        self._results_count += 1
                        self.on_result([[f"Variant {i}", v_str, current_url]])
            if data.get("winning_selectors"):
                self._results_count += 1
                self.on_result([["[Selectors]", json.dumps(data["winning_selectors"]), current_url]])
            if data.get("confidence"):
                self._results_count += 1
                self.on_result([["[Confidence]", f"{data['confidence']:.0%}", current_url]])
            if data.get("source_method"):
                self._results_count += 1
                self.on_result([["[Source]", data["source_method"], current_url]])

        # Detect and log pagination hints
        hint = detect_pagination(page_source, current_url)
        if hint.has_more():
            logger.info(
                f"Pagination: next={hint.next_url or '(infinite scroll)'} "
                f"selector={hint.next_selector or hint.load_more_selector}"
            )

        # Clear network captures for this page
        self._network_captures.clear()

    def _run_smart_extraction_requests(self, page_source: str, current_url: str) -> None:
        """Smart extraction for requests mode (no browser features)."""
        ic = self.config.intelligence_config
        if not ic.enabled:
            return

        if is_spa_shell(page_source):
            logger.warning(f"SPA shell detected at {current_url} in requests mode — results may be incomplete")

        products = SmartExtractor.extract_all(page_source, current_url, None)

        for product in products:
            data = product.to_dict()
            name = data.get("name", "")
            price = data.get("price", "")
            currency = data.get("currency", "")
            price_display = f"{currency} {price}".strip() if currency else price

            if name:
                self._results_count += 1
                self.on_result([["Product Name", name, current_url]])
            if price_display:
                self._results_count += 1
                self.on_result([["Price", price_display, current_url]])
            if data.get("price_numeric"):
                self._results_count += 1
                self.on_result([["Price (numeric)", str(data["price_numeric"]), current_url]])
            if data.get("brand"):
                self._results_count += 1
                self.on_result([["Brand", data["brand"], current_url]])
            if data.get("availability"):
                self._results_count += 1
                self.on_result([["Availability", data["availability"], current_url]])
            if data.get("sku"):
                self._results_count += 1
                self.on_result([["SKU", data["sku"], current_url]])
            if data.get("rating"):
                self._results_count += 1
                self.on_result([["Rating", data["rating"], current_url]])
            if data.get("image"):
                self._results_count += 1
                self.on_result([["Image URL", data["image"], current_url]])
            if data.get("variants"):
                for i, variant in enumerate(data["variants"], 1):
                    v_str = " | ".join(
                        f"{k}: {v}" for k, v in variant.items()
                        if v and k != "source_method"
                    )
                    if v_str:
                        self._results_count += 1
                        self.on_result([[f"Variant {i}", v_str, current_url]])
            if data.get("winning_selectors"):
                self._results_count += 1
                self.on_result([["[Selectors]", json.dumps(data["winning_selectors"]), current_url]])
            if data.get("confidence"):
                self._results_count += 1
                self.on_result([["[Confidence]", f"{data['confidence']:.0%}", current_url]])
            if data.get("source_method"):
                self._results_count += 1
                self.on_result([["[Source]", data["source_method"], current_url]])

    # ══════════════════════════════════════
    #  Browser mode
    # ══════════════════════════════════════

    async def _run_browser(self) -> None:
        from playwright.async_api import async_playwright
        try:
            from playwright_stealth import stealth_async
        except ImportError:
            stealth_async = None

        sc = self.config.stealth_config
        pw = await async_playwright().start()

        try:
            self._browser = await pw.chromium.launch(headless=self.config.headless)

            context_opts = {}
            if sc.enabled and sc.randomize_ua:
                context_opts["user_agent"] = random.choice(USER_AGENTS)
            else:
                context_opts["user_agent"] = USER_AGENTS[0]
            if sc.enabled and sc.randomize_viewport:
                vw, vh = random.choice(COMMON_VIEWPORTS)
                context_opts["viewport"] = {"width": vw, "height": vh}
            if sc.enabled and sc.spoof_timezone:
                context_opts["timezone_id"] = "America/New_York"
                context_opts["locale"] = "en-US"

            proxy_url = await self.proxy_rotator.get_proxy() if self.proxy_rotator else None
            if proxy_url:
                context_opts["proxy"] = {"server": proxy_url}

            if self.config.persist_page:
                await self._run_browser_persist(pw, context_opts, stealth_async, sc)
            else:
                await self._run_browser_fresh(pw, context_opts, stealth_async, sc)

        finally:
            if self._browser:
                await self._browser.close()
                self._browser = None
            await pw.stop()

    async def _setup_page_stealth(self, page, sc, stealth_async):
        """Apply all stealth settings to a page."""
        if sc.enabled and sc.disable_webdriver:
            await page.add_init_script(
                "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
            )
        if sc.enabled and sc.block_trackers:
            async def _block(route):
                await route.abort()
            for domain in TRACKER_DOMAINS:
                await page.route(f"**/{domain}/**", _block)
        if self.config.stealth and stealth_async:
            await stealth_async(page)

    async def _run_browser_persist(self, pw, base_context_opts, stealth_async, sc):
        context = await self._browser.new_context(**base_context_opts)
        page = await context.new_page()

        await self._setup_page_stealth(page, sc, stealth_async)
        await self._setup_network_intercept(page)

        pages_scraped = 0
        current_url = self.config.url

        try:
            while current_url and pages_scraped < self.config.page_limit and not self.should_stop():
                logger.info(f"Scraping page {pages_scraped + 1}: {current_url}")
                self._emit_status(pages_scraped + 1, current_url, "Navigating...")

                success = False
                for attempt in range(1, self.config.retries + 1):
                    if self.should_stop():
                        return
                    try:
                        await page.goto(current_url, timeout=self.config.timeout * 1000)
                        await page.wait_for_load_state("networkidle", timeout=self.config.timeout * 1000)
                        success = True
                        break
                    except Exception as e:
                        logger.warning(f"Attempt {attempt}/{self.config.retries} failed: {e}")
                        if attempt < self.config.retries:
                            await asyncio.sleep(2 ** attempt)

                if not success:
                    logger.error(f"All retries exhausted for {current_url}")
                    self._emit_status(pages_scraped + 1, current_url, "Failed - retries exhausted")
                    break

                # Smart pre-extraction (overlays, cookies, etc.)
                self._emit_status(pages_scraped + 1, current_url, "Preparing page...")
                await self._run_smart_pre_extraction(page)

                self._emit_status(pages_scraped + 1, current_url, "Scrolling..." if self.config.scroll_config.enabled else "Extracting...")
                await self._scroll_page(page)

                page_source = await page.content()
                if CaptchaDetector.is_captcha_page(page_source):
                    await self.captcha_solver.solve(page_source, current_url)

                # Smart extraction (intelligence mode)
                if self.config.intelligence_config.enabled:
                    self._emit_status(pages_scraped + 1, current_url, "Smart extracting...")
                    await self._run_smart_extraction(page, page_source, current_url)

                # LLM extraction pass
                if self.config.use_llm and self.config.nl_query:
                    self._emit_status(pages_scraped + 1, current_url, "AI extracting...")
                    await self._run_llm_extraction(page_source, current_url)

                # Manual selector extraction
                if self.config.selectors:
                    tree = html.fromstring(page_source)
                    self._extract_data(tree, current_url)

                current_url = self._get_next_page_from_source(page_source, current_url)

                # If no next page from HTML, try clicking a next button
                if not current_url and self.config.next_page_selector:
                    current_url = await self._click_next_page(page)

                pages_scraped += 1
                self.on_progress(int((pages_scraped / self.config.page_limit) * 100))
                self._emit_status(pages_scraped, current_url or "", "Page complete")

                if current_url and pages_scraped < self.config.page_limit:
                    await self._delay()
        finally:
            await context.close()

    async def _run_browser_fresh(self, pw, base_context_opts, stealth_async, sc):
        pages_scraped = 0
        current_url = self.config.url

        while current_url and pages_scraped < self.config.page_limit and not self.should_stop():
            logger.info(f"Scraping page {pages_scraped + 1}: {current_url}")
            self._emit_status(pages_scraped + 1, current_url, "Scraping...")

            page_source = None
            for attempt in range(1, self.config.retries + 1):
                if self.should_stop():
                    return
                context = None
                try:
                    opts = dict(base_context_opts)
                    if sc.enabled and sc.randomize_ua:
                        opts["user_agent"] = random.choice(USER_AGENTS)
                    if sc.enabled and sc.randomize_viewport:
                        vw, vh = random.choice(COMMON_VIEWPORTS)
                        opts["viewport"] = {"width": vw, "height": vh}

                    proxy_url = await self.proxy_rotator.get_proxy() if self.proxy_rotator else None
                    if proxy_url:
                        opts["proxy"] = {"server": proxy_url}
                    elif "proxy" in opts:
                        del opts["proxy"]

                    context = await self._browser.new_context(**opts)
                    page = await context.new_page()

                    await self._setup_page_stealth(page, sc, stealth_async)
                    await self._setup_network_intercept(page)

                    await page.goto(current_url, timeout=self.config.timeout * 1000)
                    await page.wait_for_load_state("networkidle", timeout=self.config.timeout * 1000)

                    # Smart pre-extraction
                    self._emit_status(pages_scraped + 1, current_url, "Preparing page...")
                    await self._run_smart_pre_extraction(page)

                    self._emit_status(pages_scraped + 1, current_url, "Scrolling..." if self.config.scroll_config.enabled else "Extracting...")
                    await self._scroll_page(page)

                    page_source = await page.content()

                    # Smart extraction in browser mode
                    if self.config.intelligence_config.enabled:
                        self._emit_status(pages_scraped + 1, current_url, "Smart extracting...")
                        await self._run_smart_extraction(page, page_source, current_url)

                    # LLM extraction pass
                    if self.config.use_llm and self.config.nl_query:
                        self._emit_status(pages_scraped + 1, current_url, "AI extracting...")
                        await self._run_llm_extraction(page_source, current_url)

                    await context.close()

                    if proxy_url and self.proxy_rotator:
                        await self.proxy_rotator.report_success(proxy_url)
                    break

                except Exception as e:
                    logger.warning(f"Attempt {attempt}/{self.config.retries} failed: {e}")
                    if proxy_url and self.proxy_rotator:
                        await self.proxy_rotator.report_failure(proxy_url)
                    if attempt < self.config.retries:
                        await asyncio.sleep(2 ** attempt)
                    if context:
                        try:
                            await context.close()
                        except Exception:
                            pass

            if page_source is None:
                logger.error(f"All retries exhausted for {current_url}")
                self._emit_status(pages_scraped + 1, current_url, "Failed - retries exhausted")
                break

            if CaptchaDetector.is_captcha_page(page_source):
                await self.captcha_solver.solve(page_source, current_url)

            # Manual selector extraction
            if self.config.selectors:
                tree = html.fromstring(page_source)
                self._extract_data(tree, current_url)

            current_url = self._get_next_page_from_source(page_source, current_url)
            pages_scraped += 1
            self.on_progress(int((pages_scraped / self.config.page_limit) * 100))
            self._emit_status(pages_scraped, current_url or "", "Page complete")

            if current_url and pages_scraped < self.config.page_limit:
                await self._delay()

    async def _click_next_page(self, page) -> str | None:
        """Try to click a next-page button and return the new URL."""
        selector = self.config.next_page_selector
        if not selector:
            return None
        try:
            selectors = [s.strip() for s in selector.split(",")]
            for sel in selectors:
                button = await page.query_selector(sel)
                if button and await button.is_visible():
                    old_url = page.url
                    await button.click()
                    await page.wait_for_load_state("networkidle", timeout=self.config.timeout * 1000)
                    new_url = page.url
                    if new_url != old_url:
                        return new_url
        except Exception as e:
            logger.debug(f"Click next page failed: {e}")
        return None

    # ══════════════════════════════════════
    #  Requests mode  (curl_cffi — TLS fingerprint impersonation)
    # ══════════════════════════════════════

    async def _run_requests(self) -> None:
        from curl_cffi.requests import AsyncSession

        sem = asyncio.Semaphore(self.config.concurrency)
        # chrome120 impersonates a real Chrome 120 TLS/JA3 fingerprint,
        # bypassing Cloudflare Bot Management at the transport layer.
        self._session = AsyncSession(impersonate="chrome120", verify=False)

        try:
            pages_scraped = 0
            current_url = self.config.url

            while current_url and pages_scraped < self.config.page_limit and not self.should_stop():
                logger.info(f"Scraping page {pages_scraped + 1}: {current_url}")
                self._emit_status(pages_scraped + 1, current_url, "Scraping...")

                page_source = await self._fetch_page(current_url, sem)
                if page_source is None:
                    self._emit_status(pages_scraped + 1, current_url, "Failed - retries exhausted")
                    break

                if CaptchaDetector.is_captcha_page(page_source):
                    await self.captcha_solver.solve(page_source, current_url)

                # Smart extraction (requests mode — no browser features)
                if self.config.intelligence_config.enabled:
                    self._emit_status(pages_scraped + 1, current_url, "Smart extracting...")
                    self._run_smart_extraction_requests(page_source, current_url)

                # LLM extraction pass (natural-language query)
                if self.config.use_llm and self.config.nl_query:
                    self._emit_status(pages_scraped + 1, current_url, "AI extracting...")
                    await self._run_llm_extraction(page_source, current_url)

                # Manual selector extraction
                if self.config.selectors:
                    tree = html.fromstring(page_source)
                    self._extract_data(tree, current_url)

                current_url = self._get_next_page_from_source(page_source, current_url)
                pages_scraped += 1
                self.on_progress(int((pages_scraped / self.config.page_limit) * 100))
                self._emit_status(pages_scraped, current_url or "", "Page complete")

                if current_url and pages_scraped < self.config.page_limit:
                    await self._delay()

        finally:
            if self._session:
                try:
                    await self._session.close()
                except Exception:
                    pass
                self._session = None

    async def _fetch_page(self, url: str, sem: asyncio.Semaphore) -> str | None:
        sc = self.config.stealth_config
        async with sem:
            proxy_url = None
            for attempt in range(1, self.config.retries + 1):
                if self.should_stop():
                    return None
                try:
                    proxy_url = await self.proxy_rotator.get_proxy() if self.proxy_rotator else None
                    ua = random.choice(USER_AGENTS) if (sc.enabled and sc.randomize_ua) else USER_AGENTS[0]
                    headers = {
                        "User-Agent": ua,
                        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                        "Accept-Language": "en-US,en;q=0.9",
                        "DNT": "1",
                        "Connection": "keep-alive",
                        "Upgrade-Insecure-Requests": "1",
                    }
                    proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else None

                    resp = await self._session.get(
                        url,
                        headers=headers,
                        proxies=proxies,
                        timeout=self.config.timeout,
                    )

                    if resp.status_code in (403, 429) and self.proxy_rotator and proxy_url:
                        await self.proxy_rotator.report_failure(proxy_url, resp.status_code)
                        if attempt < self.config.retries:
                            await asyncio.sleep(2 ** attempt)
                        continue

                    resp.raise_for_status()
                    if proxy_url and self.proxy_rotator:
                        await self.proxy_rotator.report_success(proxy_url)
                    return resp.text

                except Exception as e:
                    logger.warning(f"Attempt {attempt}/{self.config.retries} failed for {url}: {e}")
                    if proxy_url and self.proxy_rotator:
                        await self.proxy_rotator.report_failure(proxy_url)
                    if attempt < self.config.retries:
                        await asyncio.sleep(2 ** attempt)

        logger.error(f"All retries exhausted for {url}")
        return None

    # ══════════════════════════════════════
    #  LLM extraction pass
    # ══════════════════════════════════════

    async def _run_llm_extraction(self, page_source: str, current_url: str) -> None:
        """Run Ollama-backed NL extraction in a thread executor (non-blocking)."""
        from scraping.llm_extractor import extract_with_llm
        loop = asyncio.get_event_loop()
        try:
            result = await loop.run_in_executor(
                None,
                extract_with_llm,
                page_source,
                self.config.nl_query,
                self.config.llm_model,
                current_url,
            )
            if result:
                for field_name, value in result.items():
                    if value is None:
                        continue
                    values = value if isinstance(value, list) else [value]
                    for v in values:
                        self._results_count += 1
                        self.on_result([[field_name.title(), str(v), current_url]])
        except Exception as exc:
            logger.warning(f"LLM extraction pass failed: {exc}")

    # ══════════════════════════════════════
    #  Data extraction
    # ══════════════════════════════════════

    def _extract_data(self, tree, current_url: str = "") -> None:
        if self.config.result_order == "interleaved":
            self._extract_interleaved(tree, current_url)
        else:
            self._extract_grouped(tree, current_url)

    def _extract_grouped(self, tree, current_url: str) -> None:
        for field_name, s_type, selector in self.config.selectors:
            try:
                elements = tree.cssselect(selector) if s_type == "CSS" else tree.xpath(selector)
                for element in elements:
                    text = element.text_content().strip()
                    if text:
                        self._results_count += 1
                        self.on_result([[field_name, text, current_url]])
            except Exception as e:
                logger.warning(f"Selector error for '{field_name}': {e}")

    def _extract_interleaved(self, tree, current_url: str) -> None:
        per_selector: list[list[list[str]]] = []
        for field_name, s_type, selector in self.config.selectors:
            rows = []
            try:
                elements = tree.cssselect(selector) if s_type == "CSS" else tree.xpath(selector)
                for element in elements:
                    text = element.text_content().strip()
                    if text:
                        rows.append([field_name, text, current_url])
            except Exception as e:
                logger.warning(f"Selector error for '{field_name}': {e}")
            per_selector.append(rows)

        max_len = max((len(r) for r in per_selector), default=0)
        for i in range(max_len):
            for rows in per_selector:
                if i < len(rows):
                    self._results_count += 1
                    self.on_result([rows[i]])

    def _get_next_page_from_source(self, page_source: str, current_url: str) -> str | None:
        """Extract next page URL from HTML source."""
        selector = self.config.next_page_selector
        if not selector:
            return None
        try:
            tree = html.fromstring(page_source)
            if self.config.next_page_selector_type == "CSS":
                elements = tree.cssselect(selector)
            else:
                elements = tree.xpath(selector)
            if elements:
                href = elements[0].get("href")
                if href:
                    return urljoin(current_url, href)
        except Exception as e:
            logger.warning(f"Pagination error: {e}")
        return None

    def _get_next_page(self, tree, current_url: str) -> str | None:
        selector = self.config.next_page_selector
        if not selector:
            return None
        try:
            if self.config.next_page_selector_type == "CSS":
                elements = tree.cssselect(selector)
            else:
                elements = tree.xpath(selector)
            if elements:
                href = elements[0].get("href")
                if href:
                    return urljoin(current_url, href)
        except Exception as e:
            logger.warning(f"Pagination error: {e}")
        return None

    async def _cleanup(self) -> None:
        if self._browser:
            try:
                await self._browser.close()
            except Exception:
                pass
            self._browser = None
        if self._session:
            try:
                await self._session.close()
            except Exception:
                pass
            self._session = None
        self._network_captures.clear()
