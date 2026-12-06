"""جالب اختياري عبر Playwright للصفحات اللي بتتحمّل بالجافاسكريبت.

الميزة الأهم هنا إننا بنلتقط ردود XHR بصيغة JSON أثناء تحميل الصفحة، وهي
غالبًا بتحتوي بيانات المطاعم أنضف من الـ HTML المرسوم.
"""

from __future__ import annotations

import logging
from typing import Any

log = logging.getLogger(__name__)


class BrowserFetcher:
    def __init__(
        self,
        headless: bool = True,
        wait_ms: int = 4000,
        user_agent: str = "",
        rate_limiter=None,
    ):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError(
                "Playwright غير مثبت. شغّل:\n"
                "  pip install playwright && playwright install chromium"
            ) from exc

        self.wait_ms = wait_ms
        self.rate_limiter = rate_limiter
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(headless=headless)
        self._context = self._browser.new_context(
            user_agent=user_agent or None,
            locale="ar-EG",
        )

    def fetch(self, url: str) -> tuple[str, list[Any]]:
        if self.rate_limiter:
            self.rate_limiter.wait()

        payloads: list[Any] = []
        page = self._context.new_page()

        def on_response(response):
            ctype = (response.headers or {}).get("content-type", "")
            if "application/json" not in ctype:
                return
            try:
                payloads.append(response.json())
            except Exception:  # noqa: BLE001 - ردود مقطوعة أو غير JSON واردة
                pass

        page.on("response", on_response)
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=60_000)
            page.wait_for_timeout(self.wait_ms)
            # تمرير الصفحة لتحفيز التحميل الكسول
            page.mouse.wheel(0, 6000)
            page.wait_for_timeout(1500)
            html = page.content()
        except Exception as exc:  # noqa: BLE001
            log.warning("فشل تحميل %s في المتصفح: %s", url, exc)
            html = ""
        finally:
            page.close()

        log.debug("المتصفح التقط %d حمولة JSON من %s", len(payloads), url)
        return html, payloads

    def close(self) -> None:
        try:
            self._context.close()
            self._browser.close()
            self._pw.stop()
        except Exception:  # noqa: BLE001 - أثناء الإغلاق فقط
            pass
