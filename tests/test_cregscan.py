import copy
import json
from datetime import date

import pytest
from conftest import FIXTURES

from ep.cregscan import (
    CregScanError,
    category_for,
    history_query,
    market_query,
    market_stats,
    monthly_series,
    parse_current_month,
    parse_hits,
    product_key,
    split_key,
)


def load(name):
    return json.loads((FIXTURES / name).read_text("utf-8"))


def test_current_month():
    assert parse_current_month(load("current_month.json")) == date(2026, 11, 1)


def test_current_month_ontbreekt():
    with pytest.raises(CregScanError):
        parse_current_month({"data": {}})


def test_markt_elektriciteit_wordt_geparsed():
    offers = parse_hits(load("market_elek_vl.json"))
    assert len(offers) == 131
    assert all(o.category == "elek_afn_resid" for o in offers)
    assert all(o.month == date(2026, 11, 1) for o in offers)
    # gesorteerd op jaarkost, goedkoopste eerst
    costs = [o.year_cost for o in offers]
    assert costs == sorted(costs)
    cheapest = offers[0]
    assert cheapest.energy_rate == pytest.approx(
        (cheapest.year_cost - cheapest.fixed_charge) / 3500, abs=1e-5
    )


def test_markt_gas_gebruikt_17000_kwh():
    offers = parse_hits(load("market_gas_vl.json"))
    o = offers[0]
    assert o.category == "gas_resid"
    assert o.reference_kwh == 17000
    assert o.energy_rate == pytest.approx((o.year_cost - o.fixed_charge) / 17000, abs=1e-5)


def test_alle_fixture_tarieven_zijn_plausibel():
    for name in ("market_elek_vl.json", "market_gas_vl.json"):
        for o in parse_hits(load(name)):
            assert 0.005 <= o.energy_rate <= 1.5


def test_reeks_een_product_per_maand_nieuwste_versie_wint():
    offers = parse_hits(load("history_ecopower_elek.json"))
    assert len(offers) == 44  # twee versies per maand in de fixture
    series = monthly_series(offers)
    months = [o.month for o in series]
    assert months == sorted(months)
    assert len(months) == len(set(months)) == 30
    assert months[0] == date(2024, 6, 1)  # reeks loopt aaneensluitend tot nu
    latest = series[-1]
    assert latest.month == date(2026, 11, 1)
    assert latest.date_from == date(2025, 11, 1)  # de actieve versie, niet de afgesloten
    assert latest.year_cost == 665
    assert series[-2].year_cost == 614  # oktober 2026


def test_productsleutel_roundtrip():
    key = product_key("ECOPOWER", "GROENE BURGERSTROOM (onbep. duur, variabel)")
    assert split_key(key) == ("ECOPOWER", "GROENE BURGERSTROOM (onbep. duur, variabel)")
    with pytest.raises(CregScanError):
        split_key("zonder-scheiding")


def test_offer_dict_roundtrip():
    o = parse_hits(load("market_elek_vl.json"))[0]
    assert type(o).from_dict(o.to_dict()) == o


def test_markt_statistiek_per_type():
    offers = parse_hits(load("market_elek_vl.json"))
    var = market_stats(offers, "VARIABEL")
    assert var["aantal"] == sum(1 for o in offers if o.type == "VARIABEL")
    assert var["min"] <= var["mediaan"]
    assert market_stats([], "VARIABEL") == {"min": None, "mediaan": None, "aantal": 0}


@pytest.mark.parametrize(
    "mutate, fragment",
    [
        (lambda s: s.pop("price"), "ontbrekende"),
        (lambda s: s.update(price=0), "Ongeldige prijs"),
        (lambda s: s.update(fixed_charge=s["price"] + 1), "Ongeldige prijs"),
        (lambda s: s.update(month="2026-11"), "Ongeldige datum"),
        (lambda s: s.update(category="zonne_energie"), "Onbekende categorie"),
    ],
)
def test_ongeldige_hit_faalt_luid(mutate, fragment):
    payload = copy.deepcopy(load("market_elek_vl.json"))
    mutate(payload["data"]["hits"]["hits"][0]["_source"])
    with pytest.raises(CregScanError, match=fragment):
        parse_hits(payload)


def test_onwaarschijnlijke_energieprijs_faalt():
    payload = copy.deepcopy(load("market_elek_vl.json"))
    payload["data"]["hits"]["hits"][0]["_source"].update(price=500000, fixed_charge=0)
    (o, *_) = parse_hits(payload)
    with pytest.raises(CregScanError, match="Onwaarschijnlijke"):
        o.energy_rate


def test_antwoord_zonder_hits_faalt():
    with pytest.raises(CregScanError):
        parse_hits({"data": {"took": 0}})
    with pytest.raises(CregScanError):
        parse_hits("geen json-object")


def test_categorieen():
    assert category_for("electricity", "resid") == "elek_afn_resid"
    assert category_for("gas", "prof") == "gas_prof"
    with pytest.raises(CregScanError):
        category_for("water", "resid")


def test_queries_filteren_op_de_juiste_velden():
    q = market_query("gas_resid", "VL", date(2026, 11, 1))
    must = q["body"]["query"]["bool"]["must"]
    assert {"term": {"month": "01/11/2026 00:00:00"}} in must
    assert {"term": {"status": "A"}} in must
    assert {"term": {"region.keyword": "VL"}} in must
    h = history_query("elek_afn_resid", "VL", "ECOPOWER", "X")
    must = h["body"]["query"]["bool"]["must"]
    assert {"term": {"provider.keyword": "ECOPOWER"}} in must
    assert {"term": {"product_nl.keyword": "X"}} in must


def test_pick_offer_vast_contract_houdt_prijs_van_ingangsmaand():
    from datetime import date

    from ep.cregscan import Offer, pick_offer

    def offer(m, cost):
        return Offer("gas_resid", "P", "GAS VAST", 1000 + m, "VAST", date(2026, m, 1), date(2026, m, 1), cost, 33.02)

    series = [offer(3, 769.0), offer(5, 1021.0), offer(11, 1719.0)]
    assert pick_offer(series, None).year_cost == 1719.0
    assert pick_offer(series, date(2026, 5, 17)).year_cost == 1021.0
    assert pick_offer(series, date(2026, 4, 2)).year_cost == 769.0  # geen april: laatste maand ervoor
    assert pick_offer(series, date(2026, 1, 1)) is None
    assert pick_offer([], None) is None
