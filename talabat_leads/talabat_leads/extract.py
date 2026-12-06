"""استخراج المطاعم من صفحات طلبات.

طلبات تطبيق Next.js، فبيانات القوائم بتيجي كـ JSON إما داخل وسم
``__NEXT_DATA__`` أو من نداءات XHR. بدل ربط الأداة بمسار ثابت داخل الـ JSON
(وهو اللي بيكسر مع أول تغيير في الواجهة)، بنمشي على الشجرة كلها وبنتعرّف على
الكيانات اللي "شكلها مطعم" من مفاتيحها.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Iterator
from urllib.parse import urljoin

from models import Restaurant

log = logging.getLogger(__name__)

# مرشّحات أسماء المفاتيح، مرتّبة بالأولوية. المقارنة تتم بعد تطبيع الاسم
# (حروف صغيرة بدون شرطات/شرطات سفلية) عشان تغطي camelCase و snake_case معًا.
NAME_KEYS = ("name", "vendorname", "restaurantname", "title", "branchname")
ID_KEYS = ("id", "vendorid", "restaurantid", "branchid", "vendorcode")
SLUG_KEYS = ("slug", "urlslug", "seoname", "vendorslug")
URL_KEYS = ("url", "link", "vendorurl", "permalink", "href")
CUISINE_KEYS = ("cuisines", "cuisinestring", "cuisine", "categories", "tags", "cuisinetype")
RATING_KEYS = ("rating", "ratingaverage", "averagerating", "score", "vendorrating")
REVIEW_KEYS = ("reviewscount", "totalratings", "ratingcount", "reviewcount", "numberofratings")
DELIVERY_KEYS = ("deliverytime", "estimateddeliverytime", "deliveryestimate", "eta", "timedelivery")
MINORDER_KEYS = ("minimumorderamount", "minorder", "minimumorder", "minimumvalue")
ADDRESS_KEYS = ("address", "fulladdress", "formattedaddress", "location", "area", "areaname")
LAT_KEYS = ("latitude", "lat")
LNG_KEYS = ("longitude", "lng", "lon", "long")
BRANCH_KEYS = ("branchname", "branch", "branchtitle")

# مفاتيح "مؤكِّدة": وجود واحد منها يرجّح أن الكيان مطعم لا مجرد كائن باسم.
CORROBORATING = set(CUISINE_KEYS + RATING_KEYS + DELIVERY_KEYS + MINORDER_KEYS + BRANCH_KEYS)

NEXT_DATA_RE = re.compile(
    r'<script[^>]+id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.DOTALL | re.IGNORECASE
)
JSON_LD_RE = re.compile(
    r'<script[^>]+type="application/ld\+json"[^>]*>(.*?)</script>', re.DOTALL | re.IGNORECASE
)


def _norm(key: str) -> str:
    return re.sub(r"[\s_\-]", "", str(key)).lower()


def _lookup(d: dict[str, Any], candidates: tuple[str, ...]) -> Any:
    """يبحث عن أول مفتاح مطابق (بعد التطبيع) ويعيد قيمته غير الفارغة."""
    normalized = {_norm(k): v for k, v in d.items()}
    for cand in candidates:
        val = normalized.get(cand)
        if val not in (None, "", [], {}):
            return val
    return None


def iter_dicts(node: Any, _depth: int = 0) -> Iterator[dict[str, Any]]:
    """يمرّ على كل القواميس داخل بنية JSON متداخلة."""
    if _depth > 40:
        return
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from iter_dicts(value, _depth + 1)
    elif isinstance(node, list):
        for item in node:
            yield from iter_dicts(item, _depth + 1)


def looks_like_restaurant(d: dict[str, Any]) -> bool:
    """كائن يُعد مطعمًا لو عنده اسم + (معرّف أو رابط) + خاصية مؤكِّدة واحدة."""
    keys = {_norm(k) for k in d}
    if not keys & set(NAME_KEYS):
        return False
    name = _lookup(d, NAME_KEYS)
    if not isinstance(name, str) or not name.strip():
        return False
    has_identity = bool(keys & set(ID_KEYS + SLUG_KEYS + URL_KEYS))
    return has_identity and bool(keys & CORROBORATING)


def _as_text(value: Any) -> str:
    """يحوّل قيمة (نص/رقم/قائمة/قاموس) إلى نص مقروء."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, bool):
        return ""
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, list):
        parts = [_as_text(v) for v in value]
        return ", ".join(p for p in parts if p)
    if isinstance(value, dict):
        for key in ("name", "title", "label", "value", "text"):
            if key in value:
                return _as_text(value[key])
        return ""
    return str(value)


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    match = re.search(r"-?\d+(?:\.\d+)?", str(value))
    return float(match.group()) if match else None


def _as_int(value: Any) -> int | None:
    f = _as_float(value)
    return int(f) if f is not None else None


def to_restaurant(
    d: dict[str, Any], *, base_url: str = "", country: str = "", area: str = ""
) -> Restaurant | None:
    """يحوّل قاموسًا خامًا إلى Restaurant، أو None لو الاسم غير صالح."""
    name = _as_text(_lookup(d, NAME_KEYS))
    if not name:
        return None

    slug = _as_text(_lookup(d, SLUG_KEYS))
    url = _as_text(_lookup(d, URL_KEYS))
    if url and base_url and url.startswith("/"):
        url = urljoin(base_url + "/", url.lstrip("/"))
    if not url and slug and base_url and country:
        url = f"{base_url}/{country}/{slug.strip('/')}"

    lat_node = _lookup(d, LAT_KEYS)
    lng_node = _lookup(d, LNG_KEYS)
    # بعض المخططات بتحط الإحداثيات جوّه كائن location
    loc = d.get("location") if isinstance(d.get("location"), dict) else None
    if loc:
        lat_node = lat_node if lat_node is not None else _lookup(loc, LAT_KEYS)
        lng_node = lng_node if lng_node is not None else _lookup(loc, LNG_KEYS)

    return Restaurant(
        name=name,
        url=url,
        vendor_id=_as_text(_lookup(d, ID_KEYS)),
        slug=slug,
        branch_name=_as_text(_lookup(d, BRANCH_KEYS)),
        country=country,
        area=area or _as_text(_lookup(d, ("areaname", "area"))),
        cuisines=_as_text(_lookup(d, CUISINE_KEYS)),
        rating=_as_float(_lookup(d, RATING_KEYS)),
        reviews_count=_as_int(_lookup(d, REVIEW_KEYS)),
        delivery_time=_as_text(_lookup(d, DELIVERY_KEYS)),
        min_order=_as_text(_lookup(d, MINORDER_KEYS)),
        address=_as_text(_lookup(d, ADDRESS_KEYS)),
        latitude=_as_float(lat_node),
        longitude=_as_float(lng_node),
    )


def _richness(r: Restaurant) -> int:
    """عدد الحقول المملوءة — يُستخدم لاختيار أفضل نسخة عند التكرار."""
    filled = (r.url, r.vendor_id, r.slug, r.cuisines, r.address, r.delivery_time, r.min_order)
    return sum(1 for v in filled if v) + sum(1 for v in (r.rating, r.latitude) if v is not None)


def restaurants_from_json(
    payload: Any, *, base_url: str = "", country: str = "", area: str = ""
) -> list[Restaurant]:
    """يستخرج كل المطاعم من أي بنية JSON، مع إزالة التكرار."""
    found: dict[str, Restaurant] = {}
    for node in iter_dicts(payload):
        if not looks_like_restaurant(node):
            continue
        rest = to_restaurant(node, base_url=base_url, country=country, area=area)
        if rest is None:
            continue
        # نفضّل السجل الأغنى عند التكرار
        existing = found.get(rest.key())
        if existing is None or _richness(rest) > _richness(existing):
            found[rest.key()] = rest
    return list(found.values())


def extract_embedded_json(html: str) -> list[Any]:
    """يجمع كل حمولات JSON المدمجة في الصفحة (__NEXT_DATA__ و JSON-LD)."""
    payloads: list[Any] = []
    for match in NEXT_DATA_RE.finditer(html):
        try:
            payloads.append(json.loads(match.group(1)))
        except json.JSONDecodeError as exc:
            log.debug("تعذّر تحليل __NEXT_DATA__: %s", exc)
    for match in JSON_LD_RE.finditer(html):
        try:
            payloads.append(json.loads(match.group(1)))
        except json.JSONDecodeError:
            continue
    return payloads


def restaurants_from_html(
    html: str, *, base_url: str = "", country: str = "", area: str = ""
) -> list[Restaurant]:
    """المسار الأساسي: JSON المدمج. ولو فضي، نرجع لتحليل روابط HTML."""
    results: dict[str, Restaurant] = {}
    for payload in extract_embedded_json(html):
        for rest in restaurants_from_json(payload, base_url=base_url, country=country, area=area):
            results.setdefault(rest.key(), rest)

    if results:
        return list(results.values())

    log.info("لا يوجد JSON مدمج مفيد — الرجوع لتحليل روابط HTML")
    for rest in _restaurants_from_anchors(html, base_url=base_url, country=country, area=area):
        results.setdefault(rest.key(), rest)
    return list(results.values())


# أقسام طلبات المعروفة — مسارها بنفس شكل مسار المطعم فلازم نستبعدها
RESERVED_SEGMENTS = {
    "restaurants",
    "grocery",
    "groceries",
    "sweets",
    "flowers",
    "pharmacy",
    "pharmacies",
    "stores",
    "shops",
    "area",
    "areas",
    "cuisine",
    "cuisines",
    "offers",
    "account",
    "checkout",
    "cart",
}


def _restaurants_from_anchors(
    html: str, *, base_url: str, country: str, area: str
) -> list[Restaurant]:
    """خطة بديلة: التقاط روابط صفحات المطاعم من الـ HTML مباشرة."""
    if not country:
        return []
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        log.warning("beautifulsoup4 غير مثبت — تم تخطي تحليل HTML")
        return []

    soup = BeautifulSoup(html, "html.parser")
    out: list[Restaurant] = []
    seen: set[str] = set()
    pattern = re.compile(rf"^/{re.escape(country)}/([^/?#]+)/?$")

    for anchor in soup.find_all("a", href=True):
        href = anchor["href"].split("?")[0]
        m = pattern.match(href)
        if not m or m.group(1).lower() in RESERVED_SEGMENTS:
            continue
        name = anchor.get_text(strip=True)
        if not name or href in seen:
            continue
        seen.add(href)
        out.append(
            Restaurant(
                name=name,
                slug=m.group(1),
                url=urljoin(base_url + "/", href.lstrip("/")) if base_url else href,
                country=country,
                area=area,
            )
        )
    return out
