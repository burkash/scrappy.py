from __future__ import annotations

import abc
from utils.logger import logger


class CaptchaDetector:
    INDICATORS = [
        'recaptcha', 'g-recaptcha', 'hcaptcha', 'h-captcha',
        'cf-challenge', 'challenge-platform', 'turnstile',
    ]

    @staticmethod
    def is_captcha_page(page_source: str) -> bool:
        lower = page_source.lower()
        return any(indicator in lower for indicator in CaptchaDetector.INDICATORS)


class CaptchaSolver(abc.ABC):
    @abc.abstractmethod
    async def solve(self, page_source: str, url: str) -> str | None:
        ...

    @abc.abstractmethod
    async def get_balance(self) -> float | None:
        ...


class StubCaptchaSolver(CaptchaSolver):
    async def solve(self, page_source: str, url: str) -> str | None:
        logger.warning(f"Captcha detected at {url} but no solver configured")
        return None

    async def get_balance(self) -> float | None:
        return None
