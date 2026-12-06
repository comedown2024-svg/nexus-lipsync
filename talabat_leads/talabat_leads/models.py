"""نماذج البيانات المستخدمة عبر خطوات الزحف والإثراء والتصدير."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
from typing import Any


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Restaurant:
    """مطعم كما هو منشور علنًا على صفحة القائمة."""

    name: str
    url: str = ""
    vendor_id: str = ""
    slug: str = ""
    branch_name: str = ""
    country: str = ""
    area: str = ""
    cuisines: str = ""
    rating: float | None = None
    reviews_count: int | None = None
    delivery_time: str = ""
    min_order: str = ""
    address: str = ""
    latitude: float | None = None
    longitude: float | None = None
    source: str = "talabat"
    scraped_at: str = field(default_factory=_utcnow)

    def key(self) -> str:
        """مفتاح إزالة التكرار: نفضّل المعرّف ثم الرابط ثم الاسم+المنطقة."""
        if self.vendor_id:
            return f"id:{self.vendor_id}"
        if self.slug:
            return f"slug:{self.slug}"
        if self.url:
            return f"url:{self.url}"
        return f"name:{self.name.strip().lower()}|{self.area.strip().lower()}"


@dataclass
class Contact:
    """بيانات الاتصال التجارية العامة القادمة من مصدر مرخّص."""

    phone: str = ""
    phone_e164: str = ""
    website: str = ""
    formatted_address: str = ""
    google_place_id: str = ""
    google_maps_url: str = ""
    business_status: str = ""
    match_confidence: str = ""
    contact_source: str = ""
    from_cache: bool = False


@dataclass
class Lead:
    """صف التصدير النهائي = مطعم + بيانات اتصاله + انتماؤه لسلسلة."""

    restaurant: Restaurant
    contact: Contact = field(default_factory=Contact)
    brand: str = ""
    branch_count: int = 0

    def to_row(self) -> dict[str, Any]:
        row: dict[str, Any] = {}
        for f in fields(Restaurant):
            row[f.name] = getattr(self.restaurant, f.name)
        for f in fields(Contact):
            row[f.name] = getattr(self.contact, f.name)
        row["brand"] = self.brand
        row["branch_count"] = self.branch_count
        return row

    @staticmethod
    def columns() -> list[str]:
        return (
            [f.name for f in fields(Restaurant)]
            + [f.name for f in fields(Contact)]
            + ["brand", "branch_count"]
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "restaurant": asdict(self.restaurant),
            "contact": asdict(self.contact),
            "brand": self.brand,
            "branch_count": self.branch_count,
        }

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "Lead":
        rest_keys = {f.name for f in fields(Restaurant)}
        cont_keys = {f.name for f in fields(Contact)}
        r = {k: v for k, v in (data.get("restaurant") or {}).items() if k in rest_keys}
        c = {k: v for k, v in (data.get("contact") or {}).items() if k in cont_keys}
        return Lead(
            restaurant=Restaurant(**r),
            contact=Contact(**c),
            brand=data.get("brand", ""),
            branch_count=data.get("branch_count", 0),
        )
