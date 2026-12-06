"""زاحف قوائم طلبات العامة."""

from __future__ import annotations

import logging
import re
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

from checkpoint import Checkpoint
from config import Config
from extract import restaurants_from_html, restaurants_from_json
from models import Restaurant
from net import PoliteSession

log = logging.getLogger(__name__)


def with_page(url: str, page: int) -> str:
    """يضيف ?page=N بأمان حتى لو الرابط فيه معاملات أصلًا."""
    parts = urlparse(url)
    query = [(k, v) for k, v in parse_qsl(parts.query) if k != "page"]
    query.append(("page", str(page)))
    return urlunparse(parts._replace(query=urlencode(query)))


class TalabatScraper:
    def __init__(self, config: Config):
        self.cfg = config
        self.session = PoliteSession(
            user_agent=config.user_agent,
            requests_per_second=config.requests_per_second,
            jitter_seconds=config.jitter_seconds,
            max_retries=config.max_retries,
            timeout_seconds=config.timeout_seconds,
            respect_robots=config.respect_robots,
        )
        self._browser = None  # يُنشأ عند الحاجة فقط

    # ---------- الجلب ----------

    def _fetch(self, url: str) -> tuple[str, list]:
        """يعيد (html, حمولات JSON إضافية من نداءات XHR إن وُجدت)."""
        if self.cfg.use_browser:
            return self._fetch_with_browser(url)
        resp = self.session.get(url)
        return (resp.text if resp else "", [])

    def _fetch_with_browser(self, url: str) -> tuple[str, list]:
        if self._browser is None:
            from browser import BrowserFetcher  # استيراد كسول: Playwright اختياري

            self._browser = BrowserFetcher(
                headless=self.cfg.browser_headless,
                wait_ms=self.cfg.browser_wait_ms,
                user_agent=self.cfg.user_agent,
                rate_limiter=self.session.limiter,
            )
        if not self.session.robots.allowed(url):
            log.warning("robots.txt يمنع هذا المسار، تم تخطيه: %s", url)
            return ("", [])
        return self._browser.fetch(url)

    # ---------- اكتشاف المناطق ----------

    def discover_areas(self) -> list[str]:
        """يستخرج مسارات مناطق المطاعم من صفحة الدولة."""
        country = self.cfg.country.strip("/")
        url = f"{self.cfg.base_url}/{country}/restaurants"
        log.info("اكتشاف المناطق من %s", url)
        html, _ = self._fetch(url)
        if not html:
            return []

        pattern = re.compile(rf"/{re.escape(country)}/restaurants/\d+/[^\"'?#\s]+")
        areas = sorted({m.group(0) for m in pattern.finditer(html)})
        log.info("تم العثور على %d منطقة", len(areas))
        return areas

    # ---------- زحف المناطق ----------

    def scrape_area(self, area_path: str, area_label: str = "") -> list[Restaurant]:
        """يزحف كل صفحات منطقة واحدة ويتوقف عند نفاد النتائج الجديدة."""
        area_url = (
            area_path
            if area_path.startswith("http")
            else urljoin(self.cfg.base_url + "/", area_path.lstrip("/"))
        )
        label = area_label or self._area_label(area_url)
        collected: dict[str, Restaurant] = {}

        for page in range(1, max(1, self.cfg.max_pages_per_area) + 1):
            page_url = area_url if page == 1 else with_page(area_url, page)
            log.info("جلب %s", page_url)
            html, extra_payloads = self._fetch(page_url)
            if not html and not extra_payloads:
                break

            found: list[Restaurant] = []
            if html:
                found += restaurants_from_html(
                    html, base_url=self.cfg.base_url, country=self.cfg.country, area=label
                )
            for payload in extra_payloads:
                found += restaurants_from_json(
                    payload, base_url=self.cfg.base_url, country=self.cfg.country, area=label
                )

            new = 0
            for rest in found:
                if rest.key() not in collected:
                    collected[rest.key()] = rest
                    new += 1

            log.info(
                "الصفحة %d: %d نتيجة (%d جديدة) — الإجمالي %d",
                page,
                len(found),
                new,
                len(collected),
            )
            if new == 0:
                log.info("لا نتائج جديدة — إنهاء هذه المنطقة")
                break
            if self.cfg.max_restaurants and len(collected) >= self.cfg.max_restaurants:
                break

        return list(collected.values())

    @staticmethod
    def _area_label(area_url: str) -> str:
        """يستنتج اسم المنطقة من آخر مقطع في الرابط: .../34/nasr-city -> Nasr City."""
        slug = urlparse(area_url).path.rstrip("/").split("/")[-1]
        return slug.replace("-", " ").title() if slug else ""

    # ---------- التشغيل الكامل ----------

    def run(self, checkpoint: Checkpoint | None = None) -> list[Restaurant]:
        all_found: dict[str, Restaurant] = {}
        saved_areas: list[str] = []
        if checkpoint is not None:
            for rest in checkpoint.load():
                all_found[rest.key()] = rest
            saved_areas = checkpoint.areas

        # الأولوية: إعدادات المستخدم، ثم المناطق المحفوظة من تشغيل سابق،
        # ثم الاكتشاف من الشبكة. كده الاستئناف ما بيحتاجش أي طلب جديد.
        areas = self.cfg.areas or saved_areas or self.discover_areas()
        if not areas:
            log.error(
                "لم يتم العثور على مناطق. غالبًا الصفحة محمية بالجافاسكريبت — "
                "جرّب use_browser: true أو حدّد areas يدويًا في الإعدادات."
            )
            return []

        if checkpoint is not None and areas != saved_areas:
            checkpoint.record_areas(areas)

        for i, area in enumerate(areas, 1):
            if checkpoint is not None and checkpoint.is_done(area):
                log.info("[%d/%d] تم سابقًا، تخطٍّ: %s", i, len(areas), area)
                continue

            log.info("[%d/%d] المنطقة: %s", i, len(areas), area)
            found = self.scrape_area(area)
            for rest in found:
                all_found.setdefault(rest.key(), rest)
            if checkpoint is not None:
                checkpoint.record_area(area, found)

            if self.cfg.max_restaurants and len(all_found) >= self.cfg.max_restaurants:
                log.info("تم بلوغ الحد الأقصى (%d)", self.cfg.max_restaurants)
                break

        results = list(all_found.values())
        if self.cfg.max_restaurants:
            results = results[: self.cfg.max_restaurants]
        return results

    def close(self) -> None:
        self.session.close()
        if self._browser is not None:
            self._browser.close()
