"""إثراء المطاعم بأرقام الأعمال العامة عبر Google Places API (New).

نستخدم واجهة رسمية بمفتاح باسمك بدل كشط خرائط جوجل: ده المسار المرخّص،
وبيرجّع رقم النشاط التجاري المنشور علنًا — مش أرقامًا شخصية لأفراد.
"""

from __future__ import annotations

import logging

import requests

from cache import PlacesCache
from chains import phone_to_e164
from config import Config
from models import Contact, Lead
from net import RateLimiter

log = logging.getLogger(__name__)

PLACES_SEARCH_URL = "https://places.googleapis.com/v1/places:searchText"
FIELD_MASK = ",".join(
    [
        "places.id",
        "places.displayName",
        "places.formattedAddress",
        "places.nationalPhoneNumber",
        "places.internationalPhoneNumber",
        "places.websiteUri",
        "places.businessStatus",
        "places.googleMapsUri",
        "places.location",
    ]
)


def build_query(lead: Lead, region: str) -> str:
    """الاستعلام = اسم المطعم + الفرع + المنطقة. نفس المنطق يُستخدم كمفتاح كاش."""
    parts = [lead.restaurant.name, lead.restaurant.branch_name, lead.restaurant.area, region]
    return " ".join(p for p in parts if p).strip()


class GooglePlacesEnricher:
    def __init__(self, config: Config):
        self.cfg = config.enrich
        self.api_key = self.cfg.api_key
        if not self.api_key:
            raise RuntimeError(
                f"مفتاح Google غير موجود. صدّره أولًا:\n  export {self.cfg.api_key_env}='...'"
            )
        self.limiter = RateLimiter(self.cfg.requests_per_second, jitter_seconds=0.0)
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Content-Type": "application/json",
                "X-Goog-Api-Key": self.api_key,
                "X-Goog-FieldMask": FIELD_MASK,
            }
        )
        self.cache = PlacesCache(self.cfg.cache_path) if self.cfg.use_cache else None
        self.api_calls = 0

    # ---------- النداء ----------

    def _search(self, query: str, bias: dict | None) -> dict | None:
        """يرجّع أول نتيجة، أو None لو مفيش. يستخدم الكاش قبل النداء المدفوع."""
        if self.cache is not None:
            cached = self.cache.get(query)
            if cached is not None:
                return cached or None  # {} تعني "سألنا ومفيش نتيجة"

        body: dict = {
            "textQuery": query,
            "languageCode": self.cfg.language,
            "regionCode": self.cfg.region,
            "maxResultCount": 1,
        }
        if bias:
            body["locationBias"] = bias

        self.limiter.wait()
        self.api_calls += 1
        try:
            resp = self.session.post(PLACES_SEARCH_URL, json=body, timeout=30)
        except requests.RequestException as exc:
            log.warning("فشل نداء Places لـ %r: %s", query, exc)
            return None

        if resp.status_code == 403:
            log.error("Places ردّ 403 — تحقق من تفعيل Places API (New) وقيود المفتاح")
            return None
        if resp.status_code == 429:
            log.error("Places ردّ 429 — تجاوزتِ الحد. قلّلي requests_per_second")
            return None
        if resp.status_code >= 400:
            log.warning("Places ردّ %s لـ %r: %s", resp.status_code, query, resp.text[:200])
            return None

        places = (resp.json() or {}).get("places") or []
        place = places[0] if places else None
        # نخزّن حتى النتيجة الفارغة عشان ما نسألش عليها تاني
        if self.cache is not None:
            self.cache.set(query, place)
        return place

    # ---------- الإثراء ----------

    def enrich(self, lead: Lead) -> Lead:
        rest = lead.restaurant
        query = build_query(lead, self.cfg.region)
        was_cached = self.cache is not None and self.cache.contains(query)

        bias = None
        if rest.latitude is not None and rest.longitude is not None:
            bias = {
                "circle": {
                    "center": {"latitude": rest.latitude, "longitude": rest.longitude},
                    "radius": 2000.0,
                }
            }

        place = self._search(query, bias)
        if not place:
            lead.contact = Contact(
                match_confidence="not_found",
                contact_source="google_places",
                from_cache=was_cached,
            )
            return lead

        matched_name = (place.get("displayName") or {}).get("text", "")
        national = place.get("nationalPhoneNumber", "")
        international = place.get("internationalPhoneNumber", "")

        lead.contact = Contact(
            phone=national or international,
            phone_e164=phone_to_e164(national, international, self.cfg.region),
            website=place.get("websiteUri", ""),
            formatted_address=place.get("formattedAddress", ""),
            google_place_id=place.get("id", ""),
            google_maps_url=place.get("googleMapsUri", ""),
            business_status=place.get("businessStatus", ""),
            match_confidence=_confidence(rest.name, matched_name, bool(bias)),
            contact_source="google_places",
            from_cache=was_cached,
        )
        return lead

    def estimate(self, leads: list[Lead]) -> dict:
        """يحسب عدد النداءات المدفوعة المتوقعة قبل التشغيل."""
        queries = {build_query(l, self.cfg.region) for l in leads}
        if self.cache is None:
            billable = len(queries)
        else:
            billable = sum(1 for q in queries if not self.cache.contains(q))
        return {
            "leads": len(leads),
            "unique_queries": len(queries),
            "cached": len(queries) - billable,
            "billable": billable,
            "cost_usd": round(billable * self.cfg.cost_per_call_usd, 2),
        }

    def enrich_all(self, leads: list[Lead]) -> list[Lead]:
        total = len(leads)
        for i, lead in enumerate(leads, 1):
            self.enrich(lead)
            if i % 25 == 0 or i == total:
                log.info("إثراء %d/%d (نداءات مدفوعة: %d)", i, total, self.api_calls)

        with_phone = sum(1 for l in leads if l.contact.phone)
        usable = sum(1 for l in leads if l.contact.match_confidence in ("high", "medium"))
        log.info(
            "رقم لـ %d من %d مطعم — %d منهم بمطابقة موثوقة. نداءات مدفوعة: %d",
            with_phone,
            total,
            usable,
            self.api_calls,
        )
        if self.cache is not None:
            log.info("الكاش: %d إصابة، %d غياب، %d سجل مخزّن",
                     self.cache.hits, self.cache.misses, self.cache.count())
        return leads

    def close(self) -> None:
        self.session.close()
        if self.cache is not None:
            self.cache.close()


def _confidence(scraped: str, matched: str, had_geo_bias: bool) -> str:
    """تقدير بسيط لجودة المطابقة — يُراجع يدويًا قبل أي تواصل."""
    a, b = scraped.strip().lower(), matched.strip().lower()
    if not b:
        return "unknown"
    if a == b:
        return "high" if had_geo_bias else "medium"
    if a in b or b in a:
        return "medium" if had_geo_bias else "low"
    return "low"


def build_enricher(config: Config) -> GooglePlacesEnricher:
    provider = config.enrich.provider
    if provider != "google_places":
        raise ValueError(f"مزوّد غير مدعوم: {provider}")
    return GooglePlacesEnricher(config)
