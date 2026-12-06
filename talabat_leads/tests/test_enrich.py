"""اختبارات الكاش والإثراء — بدون أي نداء شبكة حقيقي."""

import pytest
from cache import PlacesCache
from config import Config
from enrich import GooglePlacesEnricher, build_query
from models import Lead, Restaurant


# ---------- الكاش ----------


def test_cache_distinguishes_miss_from_empty_result(tmp_path):
    """None = لم نسأل بعد. {} = سألنا ومفيش نتيجة. الفرق بيوفّر نداءات."""
    with PlacesCache(tmp_path / "c.sqlite3") as cache:
        assert cache.get("q") is None
        cache.set("q", None)
        assert cache.get("q") == {}
        assert cache.contains("q")


def test_cache_persists_across_instances(tmp_path):
    path = tmp_path / "c.sqlite3"
    with PlacesCache(path) as cache:
        cache.set("q", {"id": "abc"})
    with PlacesCache(path) as reopened:
        assert reopened.get("q") == {"id": "abc"}
        assert reopened.count() == 1


def test_corrupt_cache_row_is_treated_as_a_miss(tmp_path):
    path = tmp_path / "c.sqlite3"
    with PlacesCache(path) as cache:
        cache.set("q", {"id": "abc"})
        cache._conn.execute("UPDATE places SET payload = '{not json' WHERE cache_key = 'q'")
        cache._conn.commit()
        assert cache.get("q") is None


def test_contains_does_not_disturb_hit_statistics(tmp_path):
    with PlacesCache(tmp_path / "c.sqlite3") as cache:
        cache.set("q", {"id": "x"})
        cache.contains("q")
        assert cache.hits == 0 and cache.misses == 0


# ---------- الإثراء ----------


@pytest.fixture
def enricher(tmp_path, monkeypatch):
    monkeypatch.setenv("GOOGLE_MAPS_API_KEY", "test-key-not-real")
    cfg = Config.from_dict(
        {"enrich": {"cache_path": str(tmp_path / "c.sqlite3"), "requests_per_second": 1000}}
    )
    enr = GooglePlacesEnricher(cfg)
    yield enr
    enr.close()


def test_query_combines_name_branch_and_area():
    lead = Lead(restaurant=Restaurant(name="Buffalo Burger", branch_name="Maadi", area="Cairo"))
    assert build_query(lead, "EG") == "Buffalo Burger Maadi Cairo EG"


def test_missing_api_key_fails_loudly(monkeypatch):
    monkeypatch.delenv("GOOGLE_MAPS_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="مفتاح Google"):
        GooglePlacesEnricher(Config())


def test_cached_result_is_reused_without_a_second_api_call(enricher):
    """النداء المدفوع يحدث مرة واحدة فقط لنفس الاستعلام."""
    calls: list[dict] = []

    def fake_post(url, json=None, timeout=None):
        calls.append(json)

        class Resp:
            status_code = 200

            @staticmethod
            def json():
                return {
                    "places": [
                        {
                            "id": "place-1",
                            "displayName": {"text": "Buffalo Burger"},
                            "nationalPhoneNumber": "02 1234 5678",
                            "internationalPhoneNumber": "+20 2 1234 5678",
                        }
                    ]
                }

        return Resp()

    enricher.session.post = fake_post
    lead = Lead(restaurant=Restaurant(name="Buffalo Burger", area="Maadi"))

    enricher.enrich(lead)
    assert lead.contact.phone_e164 == "+20212345678"
    assert lead.contact.google_place_id == "place-1"
    assert lead.contact.from_cache is False
    assert enricher.api_calls == 1

    second = Lead(restaurant=Restaurant(name="Buffalo Burger", area="Maadi"))
    enricher.enrich(second)
    assert second.contact.phone_e164 == "+20212345678"
    assert second.contact.from_cache is True
    assert enricher.api_calls == 1  # لم يتكرر النداء المدفوع
    assert len(calls) == 1


def test_empty_result_is_cached_so_we_do_not_ask_twice(enricher):
    class Resp:
        status_code = 200

        @staticmethod
        def json():
            return {"places": []}

    enricher.session.post = lambda *a, **k: Resp()
    lead = Lead(restaurant=Restaurant(name="Ghost Diner", area="Nowhere"))

    enricher.enrich(lead)
    assert lead.contact.match_confidence == "not_found"
    assert enricher.api_calls == 1

    enricher.enrich(Lead(restaurant=Restaurant(name="Ghost Diner", area="Nowhere")))
    assert enricher.api_calls == 1


def test_estimate_counts_only_uncached_unique_queries(enricher):
    leads = [
        Lead(restaurant=Restaurant(name="A", area="X")),
        Lead(restaurant=Restaurant(name="A", area="X")),  # مكرر
        Lead(restaurant=Restaurant(name="B", area="X")),
    ]
    est = enricher.estimate(leads)
    assert est["leads"] == 3
    assert est["unique_queries"] == 2
    assert est["billable"] == 2

    enricher.cache.set(build_query(leads[0], "EG"), {"id": "cached"})
    est2 = enricher.estimate(leads)
    assert est2["cached"] == 1 and est2["billable"] == 1
    # التكلفة مقرّبة لمنزلتين عشريتين (قروش) — 1 × 0.032 ≈ 0.03
    assert est2["cost_usd"] == pytest.approx(0.03)

    many = [Lead(restaurant=Restaurant(name=f"R{i}", area="X")) for i in range(1000)]
    assert enricher.estimate(many)["cost_usd"] == pytest.approx(32.0)


def test_http_error_does_not_crash_the_run(enricher):
    class Resp:
        status_code = 403
        text = "denied"

    enricher.session.post = lambda *a, **k: Resp()
    lead = Lead(restaurant=Restaurant(name="A", area="X"))
    enricher.enrich(lead)
    assert lead.contact.match_confidence == "not_found"
