from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field

from scraping.configs import IntelligenceConfig, ScrollConfig, StealthConfig
from scraping.engine import ScrapeConfig


class StealthConfigModel(BaseModel):
    enabled: bool = True
    randomize_ua: bool = True
    random_delays: bool = True
    disable_webdriver: bool = True
    block_trackers: bool = False
    randomize_viewport: bool = True
    spoof_timezone: bool = False


class ScrollConfigModel(BaseModel):
    enabled: bool = False
    pattern: Literal["smooth", "stepped", "random", "custom"] = "smooth"
    scroll_count: int = 3
    scroll_delay: float = 0.8
    scroll_distance: int = 0
    wait_after: float = 1.0


class IntelligenceConfigModel(BaseModel):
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
    price_wait_timeout: int = 10000
    extract_iframes: bool = False


class SelectorModel(BaseModel):
    name: str
    type: Literal["CSS", "XPath"] = "CSS"
    selector: str


class ScrapeRequest(BaseModel):
    url: str
    selectors: List[SelectorModel] = Field(default_factory=list)
    next_page_selector: str = ""
    next_page_selector_type: Literal["CSS", "XPath"] = "CSS"
    page_limit: int = 1
    timeout: int = 15
    retries: int = 3
    delay: float = 1.0
    use_browser: bool = False
    headless: bool = True
    stealth: bool = True
    stealth_config: StealthConfigModel = Field(default_factory=StealthConfigModel)
    scroll_config: ScrollConfigModel = Field(default_factory=ScrollConfigModel)
    intelligence_config: IntelligenceConfigModel = Field(default_factory=IntelligenceConfigModel)
    persist_page: bool = False
    result_order: Literal["grouped", "interleaved"] = "grouped"
    concurrency: int = 3
    proxies: List[str] = Field(default_factory=list)


def to_scrape_config(req: ScrapeRequest) -> ScrapeConfig:
    stealth = StealthConfig(
        enabled=req.stealth_config.enabled,
        randomize_ua=req.stealth_config.randomize_ua,
        random_delays=req.stealth_config.random_delays,
        disable_webdriver=req.stealth_config.disable_webdriver,
        block_trackers=req.stealth_config.block_trackers,
        randomize_viewport=req.stealth_config.randomize_viewport,
        spoof_timezone=req.stealth_config.spoof_timezone,
    )
    scroll = ScrollConfig(
        enabled=req.scroll_config.enabled,
        pattern=req.scroll_config.pattern,
        scroll_count=req.scroll_config.scroll_count,
        scroll_delay=req.scroll_config.scroll_delay,
        scroll_distance=req.scroll_config.scroll_distance,
        wait_after=req.scroll_config.wait_after,
    )
    intel = IntelligenceConfig(
        enabled=req.intelligence_config.enabled,
        use_jsonld=req.intelligence_config.use_jsonld,
        use_microdata=req.intelligence_config.use_microdata,
        use_meta_tags=req.intelligence_config.use_meta_tags,
        use_network_intercept=req.intelligence_config.use_network_intercept,
        use_dom_heuristic=req.intelligence_config.use_dom_heuristic,
        use_ocr_fallback=req.intelligence_config.use_ocr_fallback,
        use_shadow_dom=req.intelligence_config.use_shadow_dom,
        use_computed_styles=req.intelligence_config.use_computed_styles,
        dismiss_cookies=req.intelligence_config.dismiss_cookies,
        dismiss_overlays=req.intelligence_config.dismiss_overlays,
        remove_overlays_force=req.intelligence_config.remove_overlays_force,
        simulate_mouse=req.intelligence_config.simulate_mouse,
        wait_for_prices=req.intelligence_config.wait_for_prices,
        price_wait_timeout=req.intelligence_config.price_wait_timeout,
        extract_iframes=req.intelligence_config.extract_iframes,
    )
    selectors = [(s.name, s.type, s.selector) for s in req.selectors]
    return ScrapeConfig(
        url=req.url,
        selectors=selectors,
        next_page_selector=req.next_page_selector,
        next_page_selector_type=req.next_page_selector_type,
        page_limit=req.page_limit,
        timeout=req.timeout,
        retries=req.retries,
        delay=req.delay,
        use_browser=req.use_browser,
        headless=req.headless,
        stealth=req.stealth,
        stealth_config=stealth,
        scroll_config=scroll,
        intelligence_config=intel,
        persist_page=req.persist_page,
        result_order=req.result_order,
        concurrency=req.concurrency,
        proxies=req.proxies,
    )
