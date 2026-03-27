from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from utils.logger import logger


@dataclass
class ProxyState:
    url: str
    fail_count: int = 0
    is_banned: bool = False


class ProxyRotator:
    def __init__(self, proxy_urls: list[str], max_failures: int = 3):
        self._proxies = [ProxyState(url=u) for u in proxy_urls]
        self._max_failures = max_failures
        self._index = 0
        self._lock = asyncio.Lock()

    @property
    def has_proxies(self) -> bool:
        return len(self._proxies) > 0

    async def get_proxy(self) -> str | None:
        if not self._proxies:
            return None
        async with self._lock:
            available = [p for p in self._proxies if not p.is_banned]
            if not available:
                logger.warning("All proxies banned, resetting ban list")
                for p in self._proxies:
                    p.is_banned = False
                    p.fail_count = 0
                available = self._proxies
            proxy = available[self._index % len(available)]
            self._index += 1
            return proxy.url

    async def report_success(self, proxy_url: str) -> None:
        async with self._lock:
            for p in self._proxies:
                if p.url == proxy_url:
                    p.fail_count = 0
                    break

    async def report_failure(self, proxy_url: str, status_code: int | None = None) -> None:
        async with self._lock:
            for p in self._proxies:
                if p.url == proxy_url:
                    p.fail_count += 1
                    if status_code in (403, 429) or p.fail_count >= self._max_failures:
                        p.is_banned = True
                        logger.info(f"Proxy banned: {proxy_url} (status={status_code}, fails={p.fail_count})")
                    break

    async def rotate_on_block(self, proxy_url: str) -> str | None:
        await self.report_failure(proxy_url, status_code=403)
        return await self.get_proxy()
