
from __future__ import annotations

import asyncio
import datetime
import json
import os
import threading
from typing import Optional

from PyQt6.QtCore import QThread, pyqtSignal

from scraping.engine import ScrapeConfig, ScrapingEngine
from utils.logger import logger


# ─────────────────────────────────────────────────────────────────────────────
#  Primary scraping worker
# ─────────────────────────────────────────────────────────────────────────────

class ScraperWorker(QThread):
    result        = pyqtSignal(list)
    progress      = pyqtSignal(int)
    status_update = pyqtSignal(dict)
    finished      = pyqtSignal()
    error         = pyqtSignal(str)

    def __init__(self, config: ScrapeConfig):
        super().__init__()
        self.config       = config
        self._stop_event  = threading.Event()

    def run(self):
        try:
            asyncio.run(self._run_async())
        except Exception as e:
            logger.error(f"Scraper worker error: {e}")
            self.error.emit(str(e))
        finally:
            self.finished.emit()

    async def _run_async(self):
        engine = ScrapingEngine(
            config      = self.config,
            on_result   = lambda data: self.result.emit(data),
            on_progress = lambda pct:  self.progress.emit(pct),
            on_status   = lambda info: self.status_update.emit(info),
            should_stop = lambda:      self._stop_event.is_set(),
        )
        await engine.run()

    def stop(self):
        self._stop_event.set()
        logger.info("Scraping stopped by user.")


# ─────────────────────────────────────────────────────────────────────────────
#  URL connectivity tester  (curl_cffi — correct TLS fingerprint)
# ─────────────────────────────────────────────────────────────────────────────

class UrlTester(QThread):
    result = pyqtSignal(bool, int, str)  # (success, status_code, message)

    def __init__(self, url: str):
        super().__init__()
        self.url = url

    def run(self):
        try:
            asyncio.run(self._test_url())
        except Exception as e:
            self.result.emit(False, 0, str(e))

    async def _test_url(self):
        try:
            from curl_cffi.requests import AsyncSession
            async with AsyncSession(impersonate="chrome120", verify=False) as session:
                try:
                    resp = await session.head(self.url, timeout=10, allow_redirects=True)
                    if resp.status_code < 400:
                        self.result.emit(True, resp.status_code, f"OK ({resp.status_code})")
                        return
                except Exception:
                    pass

                # HEAD may be blocked — fall back to GET
                resp = await session.get(self.url, timeout=10, allow_redirects=True)
                if resp.status_code < 400:
                    self.result.emit(True, resp.status_code, f"OK ({resp.status_code})")
                else:
                    self.result.emit(False, resp.status_code, f"HTTP {resp.status_code}")

        except Exception as exc:
            msg = str(exc)
            if "invalid url" in msg.lower():
                self.result.emit(False, 0, "Invalid URL format")
            elif "connect" in msg.lower() or "connection" in msg.lower():
                self.result.emit(False, 0, "Could not connect to server")
            elif "timeout" in msg.lower():
                self.result.emit(False, 0, "Connection timed out")
            else:
                self.result.emit(False, 0, msg[:120])


# ─────────────────────────────────────────────────────────────────────────────
#  Selector test worker
# ─────────────────────────────────────────────────────────────────────────────

class SelectorTestWorker(QThread):
    """Runs a single-page scrape to validate selectors without pagination."""

    test_result = pyqtSignal(dict)  # {field: [values]}
    error       = pyqtSignal(str)
    finished    = pyqtSignal()

    def __init__(self, url: str, selectors: list, use_browser: bool, stealth_config):
        super().__init__()
        self.url           = url
        self.selectors     = selectors
        self.use_browser   = use_browser
        self.stealth_config = stealth_config

    def run(self):
        try:
            asyncio.run(self._run_async())
        except Exception as e:
            logger.error(f"Selector test error: {e}")
            self.error.emit(str(e))
        finally:
            self.finished.emit()

    async def _run_async(self):
        config = ScrapeConfig(
            url            = self.url,
            selectors      = self.selectors,
            next_page_selector = "",
            page_limit     = 1,
            use_browser    = self.use_browser,
            stealth        = self.stealth_config.enabled,
            stealth_config = self.stealth_config,
        )
        collected: dict = {}

        def on_result(data):
            for row in data:
                field = row[0] if len(row) > 0 else ""
                value = row[1] if len(row) > 1 else ""
                if field:
                    collected.setdefault(field, []).append(value)

        engine = ScrapingEngine(config=config, on_result=on_result)
        await engine.run()
        self.test_result.emit(collected)


# ─────────────────────────────────────────────────────────────────────────────
#  LLM extraction worker
# ─────────────────────────────────────────────────────────────────────────────

class LLMWorker(QThread):
    """
    Runs Ollama-backed NL extraction in a background thread.

    Fetches the target URL via curl_cffi (same TLS fingerprint as the main
    engine), passes the HTML to the local LLM, and emits extracted fields
    as a list of [field, value, url] triples — identical to ScraperWorker.result.
    """

    result   = pyqtSignal(list)    # [[field, value, url], ...]
    log      = pyqtSignal(str)
    finished = pyqtSignal()
    error    = pyqtSignal(str)

    def __init__(self, url: str, nl_query: str, model: str = "qwen2.5:7b"):
        super().__init__()
        self.url      = url
        self.nl_query = nl_query
        self.model    = model

    def run(self):
        try:
            asyncio.run(self._run_async())
        except Exception as exc:
            logger.error(f"LLM worker error: {exc}")
            self.error.emit(str(exc))
        finally:
            self.finished.emit()

    async def _run_async(self):
        from curl_cffi.requests import AsyncSession
        from scraping.llm_extractor import extract_with_llm

        self.log.emit(f"AI: fetching {self.url} …")
        try:
            async with AsyncSession(impersonate="chrome120", verify=False) as s:
                resp = await s.get(self.url, timeout=20, allow_redirects=True)
                html_source = resp.text
        except Exception as exc:
            self.error.emit(f"AI fetch failed: {exc}")
            return

        self.log.emit(f"AI: running '{self.model}' extraction …")
        loop = asyncio.get_event_loop()
        extracted = await loop.run_in_executor(
            None, extract_with_llm, html_source, self.nl_query, self.model, self.url,
        )

        if not extracted:
            self.log.emit("AI: no results returned.")
            return

        rows = []
        for field_name, value in extracted.items():
            if value is None:
                continue
            values = value if isinstance(value, list) else [value]
            for v in values:
                rows.append([f"[AI] {field_name.title()}", str(v), self.url])

        if rows:
            self.result.emit(rows)
            self.log.emit(f"AI: extracted {len(rows)} value(s).")


# ─────────────────────────────────────────────────────────────────────────────
#  Video download worker
# ─────────────────────────────────────────────────────────────────────────────

class VideoDownloadWorker(QThread):
    progress = pyqtSignal(dict)
    log      = pyqtSignal(str)
    finished = pyqtSignal()
    error    = pyqtSignal(str)

    def __init__(self, config):
        super().__init__()
        self._stop_event = threading.Event()
        self.config      = config

    def run(self):
        from scraping.video_downloader import VideoDownloader
        try:
            dl = VideoDownloader(
                config      = self.config,
                on_progress = lambda d:   self.progress.emit(d),
                on_log      = lambda msg: self.log.emit(msg),
                should_stop = lambda:     self._stop_event.is_set(),
            )
            dl.download()
        except Exception as e:
            self.error.emit(str(e))
        finally:
            self.finished.emit()

    def stop(self):
        self._stop_event.set()
        logger.info("Video download stopped by user.")


# ─────────────────────────────────────────────────────────────────────────────
#  Batch runner
# ─────────────────────────────────────────────────────────────────────────────

class BatchRunner(QThread):
    """Runs a list of saved profiles sequentially and exports results to JSON."""

    job_started  = pyqtSignal(str)
    job_finished = pyqtSignal(str, int)
    job_failed   = pyqtSignal(str, str)
    all_done     = pyqtSignal()

    def __init__(self, profile_names: list):
        super().__init__()
        self._profile_names = profile_names
        self._stop_event    = threading.Event()

    def run(self):
        from scraping.profiles import load_profile, PROFILES_DIR

        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        batch_dir = os.path.join(PROFILES_DIR, f"batch_{timestamp}")
        os.makedirs(batch_dir, exist_ok=True)

        for name in self._profile_names:
            if self._stop_event.is_set():
                break
            self.job_started.emit(name)
            try:
                data    = load_profile(name)
                config  = self._build_config(data)
                results = []

                def on_result(rows, _r=results):
                    _r.extend(rows)

                asyncio.run(self._run_job_async(config, on_result))

                out_path = os.path.join(batch_dir, f"{name}.json")
                with open(out_path, "w", encoding="utf-8") as f:
                    json.dump(results, f, indent=2, ensure_ascii=False)

                self.job_finished.emit(name, len(results))
            except Exception as e:
                logger.error(f"Batch job '{name}' failed: {e}")
                self.job_failed.emit(name, str(e))

        self.all_done.emit()

    async def _run_job_async(self, config: ScrapeConfig, on_result):
        engine = ScrapingEngine(
            config      = config,
            on_result   = on_result,
            should_stop = lambda: self._stop_event.is_set(),
        )
        await engine.run()

    def _build_config(self, data: dict) -> ScrapeConfig:
        from scraping.configs import StealthConfig, ScrollConfig, IntelligenceConfig

        st = data.get("stealth", {})
        stealth = StealthConfig(
            enabled            = st.get("enabled", True),
            randomize_ua       = st.get("randomize_ua", True),
            random_delays      = st.get("random_delays", True),
            disable_webdriver  = st.get("disable_webdriver", True),
            block_trackers     = st.get("block_trackers", False),
            randomize_viewport = st.get("randomize_viewport", True),
            spoof_timezone     = st.get("spoof_timezone", False),
        )
        scr = data.get("scroll", {})
        scroll = ScrollConfig(
            enabled         = scr.get("enabled", False),
            pattern         = scr.get("pattern", "smooth"),
            scroll_count    = scr.get("scroll_count", 3),
            scroll_delay    = scr.get("scroll_delay", 0.8),
            scroll_distance = scr.get("scroll_distance", 0),
            wait_after      = scr.get("wait_after", 1.0),
        )
        intel = data.get("intelligence", {})
        intelligence = IntelligenceConfig(
            enabled              = intel.get("enabled", False),
            use_jsonld           = intel.get("use_jsonld", True),
            use_microdata        = intel.get("use_microdata", True),
            use_meta_tags        = intel.get("use_meta_tags", True),
            use_network_intercept= intel.get("use_network_intercept", True),
            use_dom_heuristic    = intel.get("use_dom_heuristic", True),
            use_ocr_fallback     = intel.get("use_ocr_fallback", False),
            use_shadow_dom       = intel.get("use_shadow_dom", True),
            use_computed_styles  = intel.get("use_computed_styles", True),
            dismiss_cookies      = intel.get("dismiss_cookies", True),
            dismiss_overlays     = intel.get("dismiss_overlays", True),
            remove_overlays_force= intel.get("remove_overlays_force", True),
            simulate_mouse       = intel.get("simulate_mouse", False),
            wait_for_prices      = intel.get("wait_for_prices", True),
            price_wait_timeout   = intel.get("price_wait_timeout", 10000),
        )
        pag             = data.get("pagination", {})
        selectors       = [tuple(s) for s in data.get("selectors", []) if len(s) == 3]
        result_order_idx= data.get("result_order", 0)

        return ScrapeConfig(
            url                    = data.get("url", ""),
            selectors              = selectors,
            next_page_selector     = pag.get("next_page_selector", ""),
            next_page_selector_type= pag.get("next_page_selector_type", "CSS"),
            page_limit             = pag.get("page_limit", 1),
            timeout                = data.get("timeout", 15),
            retries                = data.get("retries", 3),
            delay                  = data.get("delay", 1.0),
            use_browser            = data.get("browser", False),
            stealth                = stealth.enabled,
            stealth_config         = stealth,
            scroll_config          = scroll,
            intelligence_config    = intelligence,
            persist_page           = data.get("persist_page", False),
            result_order           = "interleaved" if result_order_idx == 1 else "grouped",
            concurrency            = data.get("concurrency", 3),
            proxies                = data.get("proxies", []),
        )

    def stop(self):
        self._stop_event.set()
        logger.info("Batch runner stopped by user.")
