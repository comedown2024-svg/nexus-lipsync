"""جلسة HTTP مهذّبة: تحديد معدل، إعادة محاولة تصاعدية، واحترام robots.txt."""

from __future__ import annotations

import logging
import random
import threading
import time
import urllib.robotparser
from urllib.parse import urljoin, urlparse

import requests

log = logging.getLogger(__name__)


class RateLimiter:
    """يضمن حدًا أدنى للفاصل الزمني بين الطلبات، مع عشوائية اختيارية."""

    def __init__(self, requests_per_second: float, jitter_seconds: float = 0.0):
        self.min_interval = 1.0 / requests_per_second if requests_per_second > 0 else 0.0
        self.jitter = max(0.0, jitter_seconds)
        self._lock = threading.Lock()
        self._next_allowed = 0.0

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            sleep_for = max(0.0, self._next_allowed - now)
            delay = self.min_interval + (random.uniform(0, self.jitter) if self.jitter else 0.0)
            self._next_allowed = max(now, self._next_allowed) + delay
        if sleep_for > 0:
            time.sleep(sleep_for)


class RobotsGate:
    """يخزّن robots.txt لكل نطاق ويقرر السماح بالمسار."""

    def __init__(self, user_agent: str, enabled: bool = True, timeout: int = 15):
        self.user_agent = user_agent
        self.enabled = enabled
        self.timeout = timeout
        self._cache: dict[str, urllib.robotparser.RobotFileParser | None] = {}

    def _parser(self, url: str) -> urllib.robotparser.RobotFileParser | None:
        parts = urlparse(url)
        root = f"{parts.scheme}://{parts.netloc}"
        if root in self._cache:
            return self._cache[root]
        parser: urllib.robotparser.RobotFileParser | None
        try:
            resp = requests.get(
                urljoin(root, "/robots.txt"),
                headers={"User-Agent": self.user_agent},
                timeout=self.timeout,
            )
            if resp.status_code >= 400:
                # لا يوجد robots.txt يُقرأ -> لا قيود معلنة
                parser = None
            else:
                parser = urllib.robotparser.RobotFileParser()
                parser.parse(resp.text.splitlines())
        except requests.RequestException as exc:
            log.warning("تعذّر جلب robots.txt من %s (%s) — سنكمل بحذر", root, exc)
            parser = None
        self._cache[root] = parser
        return parser

    def allowed(self, url: str) -> bool:
        if not self.enabled:
            return True
        parser = self._parser(url)
        if parser is None:
            return True
        return parser.can_fetch(self.user_agent, url)

    def crawl_delay(self, url: str) -> float | None:
        if not self.enabled:
            return None
        parser = self._parser(url)
        if parser is None:
            return None
        try:
            delay = parser.crawl_delay(self.user_agent)
        except Exception:  # pragma: no cover - اختلافات بين إصدارات بايثون
            return None
        return float(delay) if delay else None


class PoliteSession:
    """غلاف حول requests.Session يطبّق كل قواعد الأدب في مكان واحد."""

    RETRY_STATUS = {429, 500, 502, 503, 504}

    def __init__(
        self,
        user_agent: str,
        requests_per_second: float = 0.5,
        jitter_seconds: float = 1.0,
        max_retries: int = 4,
        timeout_seconds: int = 30,
        respect_robots: bool = True,
    ):
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": user_agent,
                "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
                "Accept-Language": "ar,en;q=0.8",
            }
        )
        self.limiter = RateLimiter(requests_per_second, jitter_seconds)
        self.robots = RobotsGate(user_agent, enabled=respect_robots)
        self.max_retries = max(0, max_retries)
        self.timeout = timeout_seconds
        self._robots_delay_applied: set[str] = set()

    def _honour_crawl_delay(self, url: str) -> None:
        host = urlparse(url).netloc
        if host in self._robots_delay_applied:
            return
        self._robots_delay_applied.add(host)
        delay = self.robots.crawl_delay(url)
        if delay and delay > self.limiter.min_interval:
            log.info("robots.txt يطلب Crawl-delay=%ss — سنلتزم به", delay)
            self.limiter.min_interval = delay

    def get(self, url: str, **kwargs) -> requests.Response | None:
        """يعيد الاستجابة، أو None إذا مُنع المسار أو فشلت كل المحاولات."""
        if not self.robots.allowed(url):
            log.warning("robots.txt يمنع هذا المسار، تم تخطيه: %s", url)
            return None
        self._honour_crawl_delay(url)

        last_problem: str = "سبب غير معروف"
        for attempt in range(self.max_retries + 1):
            self.limiter.wait()
            try:
                resp = self.session.get(url, timeout=self.timeout, **kwargs)
            except requests.RequestException as exc:
                last_problem = str(exc)
                log.warning(
                    "خطأ شبكة (%s/%s) على %s: %s", attempt + 1, self.max_retries + 1, url, exc
                )
            else:
                if resp.status_code in self.RETRY_STATUS:
                    last_problem = f"حالة HTTP {resp.status_code} متكررة"
                    retry_after = resp.headers.get("Retry-After", "")
                    backoff = float(retry_after) if retry_after.isdigit() else 2.0**attempt
                    log.warning("حالة %s على %s — إعادة بعد %.1fs", resp.status_code, url, backoff)
                    if attempt < self.max_retries:
                        time.sleep(backoff)
                    continue
                if resp.status_code == 403:
                    log.error(
                        "الخادم ردّ 403 على %s — غالبًا حماية بوت. جرّب use_browser: true", url
                    )
                    return None
                if resp.status_code >= 400:
                    log.warning("حالة %s على %s — تخطٍّ", resp.status_code, url)
                    return None
                return resp
            if attempt < self.max_retries:
                time.sleep(2.0**attempt)

        log.error("فشل نهائي على %s: %s", url, last_problem)
        return None

    def close(self) -> None:
        self.session.close()
