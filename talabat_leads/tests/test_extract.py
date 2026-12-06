"""اختبارات المستخرج — تعمل بلا شبكة."""

import json

from extract import (
    looks_like_restaurant,
    restaurants_from_html,
    restaurants_from_json,
    to_restaurant,
)

NEXT_DATA = {
    "props": {
        "pageProps": {
            "initialState": {
                "vendors": {
                    "items": [
                        {
                            "id": 620001,
                            "name": "كشري أبو طارق",
                            "slug": "koshary-abou-tarek",
                            "branchName": "وسط البلد",
                            "cuisineString": "مصري, كشري",
                            "rating": 4.6,
                            "reviewsCount": 12045,
                            "deliveryTime": "30-45",
                            "minimumOrderAmount": 40,
                            "latitude": 30.0511,
                            "longitude": 31.2431,
                        },
                        {
                            "id": 620002,
                            "name": "Buffalo Burger",
                            "urlSlug": "buffalo-burger-nasr-city",
                            "cuisines": ["Burgers", "American"],
                            "ratingAverage": 4.1,
                            "estimatedDeliveryTime": "25 min",
                            "location": {"lat": 30.0626, "lng": 31.3418},
                        },
                    ]
                },
                # ضوضاء يجب ألا تُلتقط كمطاعم
                "user": {"name": "Guest", "id": "u-1"},
                "config": {"name": "prod", "version": 3},
            }
        }
    }
}


def test_recognizes_real_vendors_and_ignores_noise():
    found = restaurants_from_json(NEXT_DATA, base_url="https://www.talabat.com", country="egypt")
    assert sorted(r.name for r in found) == ["Buffalo Burger", "كشري أبو طارق"]


def test_noise_objects_are_rejected():
    assert not looks_like_restaurant({"name": "Guest", "id": "u-1"})
    assert not looks_like_restaurant({"id": 5, "rating": 4.0})  # بلا اسم
    assert looks_like_restaurant({"name": "X", "id": 1, "rating": 4.0})


def test_field_normalization_across_schemas():
    found = {
        r.name: r
        for r in restaurants_from_json(
            NEXT_DATA, base_url="https://www.talabat.com", country="egypt"
        )
    }
    koshary = found["كشري أبو طارق"]
    assert koshary.vendor_id == "620001"
    assert koshary.rating == 4.6
    assert koshary.reviews_count == 12045
    assert koshary.min_order == "40"
    assert koshary.url == "https://www.talabat.com/egypt/koshary-abou-tarek"

    burger = found["Buffalo Burger"]
    # قائمة مطابخ -> نص، وإحداثيات متداخلة داخل location
    assert burger.cuisines == "Burgers, American"
    assert burger.latitude == 30.0626 and burger.longitude == 31.3418
    assert burger.rating == 4.1


def test_extracts_from_next_data_script_tag():
    html = (
        "<html><body><div>x</div>"
        f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(NEXT_DATA)}</script>'
        "</body></html>"
    )
    assert len(restaurants_from_html(html, base_url="https://x.com", country="egypt")) == 2


def test_html_anchor_fallback_when_no_json():
    html = """
    <html><body>
      <a href="/egypt/koshary-abou-tarek">كشري أبو طارق</a>
      <a href="/egypt/restaurants/34/nasr-city">مدينة نصر</a>
      <a href="/egypt/offers">عروض</a>
      <a href="/egypt/pizza-king?ref=x">Pizza King</a>
      <a href="https://external.com/foo">Ad</a>
    </body></html>
    """
    found = restaurants_from_html(html, base_url="https://www.talabat.com", country="egypt")
    # الأقسام المحجوزة (restaurants/offers) والروابط الخارجية تُستبعد
    assert sorted(r.name for r in found) == ["Pizza King", "كشري أبو طارق"]


def test_deduplicates_and_keeps_richest_record():
    payload = [
        {"id": 1, "name": "A", "rating": 4.0},
        {"id": 1, "name": "A", "rating": 4.0, "cuisines": "Pizza", "address": "Maadi", "slug": "a"},
    ]
    found = restaurants_from_json(payload, country="egypt")
    assert len(found) == 1 and found[0].cuisines == "Pizza"


def test_to_restaurant_requires_a_name():
    assert to_restaurant({"id": 9, "rating": 3.2}) is None


def test_boolean_values_do_not_leak_into_text_fields():
    # قيمة منطقية في حقل نصي كانت تُحوّل إلى "True"
    r = to_restaurant({"name": "X", "id": 1, "rating": 4.0, "address": True})
    assert r is not None and r.address == ""
