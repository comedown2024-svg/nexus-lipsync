"""تجميع الفروع تحت علامة واحدة، وتطبيع أرقام الهاتف.

الفايدة العملية: لو سلسلة عندها ٤٠ فرع على طلبات، فريق المبيعات محتاج يكلّم
الإدارة مرة واحدة — مش ٤٠ مرة. الوحدة دي بتستخرج "العلامة" من اسم الفرع
وبتجمّع الفروع تحتها.
"""

from __future__ import annotations

import re
from collections import defaultdict

from models import Lead

# رمز الاتصال الدولي لكل دولة تعمل فيها طلبات
DIAL_CODES = {
    "EG": "20",
    "AE": "971",
    "KW": "965",
    "QA": "974",
    "BH": "973",
    "OM": "968",
    "JO": "962",
    "IQ": "964",
}

# تشكيل وتطويل يُحذفان قبل المقارنة
_ARABIC_DIACRITICS = re.compile(r"[ؗ-ًؚ-ْـ]")
_ARABIC_FOLD = str.maketrans({
    "أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا",
    "ى": "ي", "ئ": "ي",
    "ة": "ه",
    "ؤ": "و",
})

# علامات تدل على أن ما بعدها اسم فرع لا اسم علامة
_BRANCH_MARKERS = (" - ", " – ", " — ", " | ", " فرع ", "، ", " (")

# بادئات تُحذف من بداية الاسم لأنها لا تميّز العلامة
_LEADING_NOISE = ("مطعم ", "كافيه ", "كافي ", "restaurant ", "cafe ", "the ")


def normalize_text(value: str) -> str:
    """تطبيع عربي/لاتيني للمقارنة: يوحّد الهمزات والتاء ويحذف التشكيل."""
    if not value:
        return ""
    text = _ARABIC_DIACRITICS.sub("", value)
    text = text.translate(_ARABIC_FOLD)
    text = text.lower().strip()
    text = re.sub(r"[^\w؀-ۿ\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def brand_of(lead: Lead) -> str:
    """يستخرج اسم العلامة من اسم المطعم بحذف دلالات الفرع والمنطقة."""
    name = (lead.restaurant.name or "").strip()
    if not name:
        return ""

    # اقطع عند أول علامة فرع
    cut = len(name)
    for marker in _BRANCH_MARKERS:
        idx = name.find(marker)
        if idx > 0:
            cut = min(cut, idx)
    brand = name[:cut].strip()

    normalized = normalize_text(brand)

    # لو اسم الفرع أو المنطقة جاي كلاحقة في الاسم، اقطعه
    for suffix_src in (lead.restaurant.branch_name, lead.restaurant.area):
        suffix = normalize_text(suffix_src or "")
        if suffix and normalized.endswith(" " + suffix):
            normalized = normalized[: -(len(suffix) + 1)].strip()

    for noise in _LEADING_NOISE:
        noise_n = normalize_text(noise) + " "
        if normalized.startswith(noise_n):
            normalized = normalized[len(noise_n):].strip()
            break

    return normalized or normalize_text(name)


def phone_to_e164(national: str, international: str, region: str) -> str:
    """يحوّل الرقم إلى صيغة E.164 (+كود الدولة ثم الأرقام)."""
    # جوجل بترجّع internationalPhoneNumber جاهزًا — أدق مصدر
    if international:
        digits = re.sub(r"\D", "", international)
        return f"+{digits}" if digits else ""

    digits = re.sub(r"\D", "", national or "")
    if not digits:
        return ""
    if digits.startswith("00"):
        return f"+{digits[2:]}"
    code = DIAL_CODES.get((region or "").upper(), "")
    if not code:
        return ""
    # الأرقام المحلية بتبدأ بصفر — يُحذف قبل إضافة كود الدولة
    return f"+{code}{digits.lstrip('0')}"


def assign_brands(leads: list[Lead]) -> list[Lead]:
    """يحسب العلامة وعدد الفروع لكل سجل، ويعيد نفس القائمة."""
    groups: dict[str, list[Lead]] = defaultdict(list)
    for lead in leads:
        lead.brand = brand_of(lead)
        groups[lead.brand].append(lead)
    for brand, members in groups.items():
        for lead in members:
            lead.branch_count = len(members)
    return leads


def group_chains(leads: list[Lead]) -> dict[str, list[Lead]]:
    """يرجّع خريطة العلامة -> فروعها، مرتّبة بعدد الفروع تنازليًا."""
    groups: dict[str, list[Lead]] = defaultdict(list)
    for lead in leads:
        groups[lead.brand or brand_of(lead)].append(lead)
    return dict(sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0])))


def chain_rows(leads: list[Lead]) -> list[dict]:
    """صفوف ورقة السلاسل: علامة واحدة في كل صف مع أفضل رقم متاح."""
    rows: list[dict] = []
    for brand, members in group_chains(leads).items():
        if not brand:
            continue
        phones = [m.contact.phone_e164 or m.contact.phone for m in members if
                  (m.contact.phone_e164 or m.contact.phone)]
        ratings = [m.restaurant.rating for m in members if m.restaurant.rating is not None]
        areas = sorted({m.restaurant.area for m in members if m.restaurant.area})
        sample = members[0].restaurant

        rows.append(
            {
                "brand": brand,
                "display_name": sample.name,
                "branch_count": len(members),
                "areas_count": len(areas),
                "areas": ", ".join(areas),
                "phones_found": len(set(phones)),
                "best_phone": phones[0] if phones else "",
                "avg_rating": round(sum(ratings) / len(ratings), 2) if ratings else "",
                "cuisines": sample.cuisines,
                "sample_url": sample.url,
            }
        )
    return rows


def chain_columns() -> list[str]:
    return [
        "brand",
        "display_name",
        "branch_count",
        "areas_count",
        "areas",
        "phones_found",
        "best_phone",
        "avg_rating",
        "cuisines",
        "sample_url",
    ]
