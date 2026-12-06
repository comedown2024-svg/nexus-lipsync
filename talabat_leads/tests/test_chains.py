"""اختبارات تجميع السلاسل وتطبيع الأرقام."""

from chains import assign_brands, brand_of, chain_rows, group_chains, normalize_text, phone_to_e164
from models import Contact, Lead, Restaurant


def _lead(name, area="", branch="", phone="", intl="") -> Lead:
    return Lead(
        restaurant=Restaurant(name=name, area=area, branch_name=branch),
        contact=Contact(phone=phone, phone_e164=intl),
    )


def test_arabic_normalization_unifies_variants():
    # الهمزات والتاء المربوطة والتشكيل والتطويل كلها تُوحَّد
    assert normalize_text("مَطْعَمْ الأمــيرة") == "مطعم الاميره"
    assert normalize_text("إسكندرية") == normalize_text("اسكندريه")
    assert normalize_text("كافيه  ‎الحرية!") == "كافيه الحريه"


def test_brand_extraction_strips_branch_markers():
    assert brand_of(_lead("Buffalo Burger - Nasr City")) == "buffalo burger"
    assert brand_of(_lead("Pizza King (Maadi)")) == "pizza king"
    assert brand_of(_lead("كشري أبو طارق فرع المعادي")) == "كشري ابو طارق"
    assert brand_of(_lead("Shawerma | Zamalek")) == "shawerma"


def test_brand_extraction_strips_trailing_area_and_branch_fields():
    assert brand_of(_lead("McDonalds Maadi", area="Maadi")) == "mcdonalds"
    assert brand_of(_lead("KFC Zamalek", branch="Zamalek")) == "kfc"


def test_leading_noise_words_removed():
    assert brand_of(_lead("مطعم الأميرة")) == "الاميره"
    assert brand_of(_lead("The Burger Joint")) == "burger joint"


def test_brand_never_empty_for_a_named_restaurant():
    # اسم كله علامات فرع لا يجب أن ينتج علامة فارغة
    assert brand_of(_lead("مطعم")) != ""


def test_branches_of_same_chain_group_together():
    leads = [
        _lead("Buffalo Burger - Maadi", area="Maadi"),
        _lead("Buffalo Burger - Nasr City", area="Nasr City"),
        _lead("Buffalo Burger فرع الزمالك", area="Zamalek"),
        _lead("كشري أبو طارق", area="Downtown"),
    ]
    assign_brands(leads)
    groups = group_chains(leads)
    assert len(groups["buffalo burger"]) == 3
    assert all(l.branch_count == 3 for l in leads[:3])
    assert leads[3].branch_count == 1
    # الترتيب تنازلي بعدد الفروع
    assert list(groups)[0] == "buffalo burger"


def test_chain_rows_summarize_areas_and_phones():
    leads = [
        _lead("Buffalo Burger - Maadi", area="Maadi", phone="0221", intl="+20221"),
        _lead("Buffalo Burger - Nasr City", area="Nasr City"),
    ]
    assign_brands(leads)
    rows = {r["brand"]: r for r in chain_rows(leads)}
    row = rows["buffalo burger"]
    assert row["branch_count"] == 2
    assert row["areas_count"] == 2
    assert row["areas"] == "Maadi, Nasr City"
    assert row["best_phone"] == "+20221"
    assert row["phones_found"] == 1


def test_phone_to_e164_prefers_googles_international_form():
    assert phone_to_e164("02 1234 5678", "+20 2 1234 5678", "EG") == "+20212345678"


def test_phone_to_e164_falls_back_to_region_dial_code():
    assert phone_to_e164("01012345678", "", "EG") == "+201012345678"
    assert phone_to_e164("050 123 4567", "", "AE") == "+971501234567"
    assert phone_to_e164("00201012345678", "", "EG") == "+201012345678"


def test_phone_to_e164_handles_missing_or_unknown_input():
    assert phone_to_e164("", "", "EG") == ""
    assert phone_to_e164("01012345678", "", "ZZ") == ""  # دولة غير معروفة
