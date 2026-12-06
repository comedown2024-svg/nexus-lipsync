"""اختبار تكامل: سيرفر محلي يحاكي بنية طلبات -> زحف -> تصدير."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

import pytest
from checkpoint import Checkpoint
from config import Config
from export import export, load_json
from models import Lead
from scraper import TalabatScraper, with_page


def _vendor(i: int) -> dict:
    return {
        "id": 1000 + i,
        "name": f"مطعم رقم {i}",
        "slug": f"restaurant-{i}",
        "cuisineString": "مصري",
        "rating": 4.0 + (i % 10) / 10,
        "deliveryTime": "30-45",
        "minimumOrderAmount": 50,
    }


def _page_html(vendors: list[dict]) -> str:
    payload = {"props": {"pageProps": {"vendors": {"items": vendors}}}}
    return (
        "<html><body>"
        f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(payload)}</script>'
        "</body></html>"
    )


COUNTRY_PAGE = """
<html><body>
  <a href="/egypt/restaurants/34/nasr-city">مدينة نصر</a>
  <a href="/egypt/restaurants/16/maadi">المعادي</a>
  <a href="/egypt/restaurants/34/nasr-city">مدينة نصر (مكرر)</a>
  <a href="/egypt/grocery">بقالة</a>
</body></html>
"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        parsed = urlparse(self.path)
        page = int(parse_qs(parsed.query).get("page", ["1"])[0])

        if parsed.path == "/robots.txt":
            return self._send("User-agent: *\nAllow: /\n", "text/plain")
        if parsed.path == "/egypt/restaurants":
            return self._send(COUNTRY_PAGE, "text/html")
        if parsed.path.startswith("/egypt/restaurants/"):
            # صفحتان بهما بيانات، والثالثة فارغة لإيقاف الترقيم
            if page == 1:
                return self._send(_page_html([_vendor(i) for i in range(1, 4)]), "text/html")
            if page == 2:
                return self._send(_page_html([_vendor(i) for i in range(4, 6)]), "text/html")
            return self._send(_page_html([]), "text/html")
        self.send_error(404)

    def _send(self, body: str, ctype: str):
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", f"{ctype}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):  # يكتم سجل السيرفر أثناء الاختبار
        pass


@pytest.fixture(scope="module")
def server():
    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()


def _config(base_url: str, **overrides) -> Config:
    return Config.from_dict(
        {
            "base_url": base_url,
            "country": "egypt",
            "requests_per_second": 100,  # بلا إبطاء داخل الاختبار
            "jitter_seconds": 0,
            "max_pages_per_area": 5,
            **overrides,
        }
    )


def test_discovers_unique_area_paths(server):
    scraper = TalabatScraper(_config(server))
    try:
        areas = scraper.discover_areas()
    finally:
        scraper.close()
    assert areas == ["/egypt/restaurants/16/maadi", "/egypt/restaurants/34/nasr-city"]


def test_paginates_until_no_new_results(server):
    scraper = TalabatScraper(_config(server))
    try:
        found = scraper.scrape_area("/egypt/restaurants/34/nasr-city")
    finally:
        scraper.close()
    # ٣ من الصفحة الأولى + ٢ من الثانية، والثالثة فارغة فتوقف الترقيم
    assert len(found) == 5
    assert found[0].area == "Nasr City"
    assert all(r.country == "egypt" for r in found)


def test_full_run_deduplicates_across_areas(server):
    scraper = TalabatScraper(_config(server))
    try:
        found = scraper.run()
    finally:
        scraper.close()
    # المنطقتان تعيدان نفس المطاعم -> يجب أن تبقى ٥ فقط بعد إزالة التكرار
    assert len(found) == 5


def test_limit_is_respected(server):
    scraper = TalabatScraper(_config(server, max_restaurants=2))
    try:
        found = scraper.run()
    finally:
        scraper.close()
    assert len(found) == 2


def test_export_roundtrip(server, tmp_path):
    scraper = TalabatScraper(_config(server))
    try:
        leads = [Lead(restaurant=r) for r in scraper.run()]
    finally:
        scraper.close()

    paths = export(leads, tmp_path, "out", ["csv", "xlsx", "json"])
    assert len(paths) == 3
    assert all(p.exists() and p.stat().st_size > 0 for p in paths)

    csv_text = (tmp_path / "out.csv").read_text(encoding="utf-8-sig")
    assert "مطعم رقم 1" in csv_text
    assert "phone" in csv_text.splitlines()[0]

    reloaded = load_json(tmp_path / "out.json")
    assert len(reloaded) == len(leads)
    assert reloaded[0].restaurant.name == leads[0].restaurant.name


def test_robots_disallow_blocks_fetch(server, monkeypatch):
    scraper = TalabatScraper(_config(server))
    monkeypatch.setattr(scraper.session.robots, "allowed", lambda url: False)
    try:
        assert scraper.scrape_area("/egypt/restaurants/34/nasr-city") == []
    finally:
        scraper.close()


def test_resume_skips_completed_areas(server, tmp_path):
    """تشغيل ثانٍ مع نفس التقدم يجب ألا يطلب أي صفحة من جديد."""
    cfg = _config(server)
    cp = Checkpoint(tmp_path, "run")

    scraper = TalabatScraper(cfg)
    try:
        first = scraper.run(checkpoint=cp)
    finally:
        scraper.close()
    assert len(first) == 5
    assert len(cp.completed_areas) == 2

    fetched: list[str] = []
    cp2 = Checkpoint(tmp_path, "run")
    scraper2 = TalabatScraper(cfg)
    original = scraper2._fetch
    scraper2._fetch = lambda url: (fetched.append(url), original(url))[1]
    try:
        second = scraper2.run(checkpoint=cp2)
    finally:
        scraper2.close()

    assert len(second) == 5          # نفس النتائج من الملف المحفوظ
    assert fetched == []             # ولا طلب شبكة واحد
    cp2.clear()
    assert not cp2.state_path.exists()


def test_pagination_preserves_existing_query_params():
    assert with_page("http://x/a?sort=rating", 3) == "http://x/a?sort=rating&page=3"
    assert with_page("http://x/a?page=2", 5) == "http://x/a?page=5"
