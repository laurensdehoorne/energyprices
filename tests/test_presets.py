import json
from datetime import date

import pytest

import ep.const as const
from ep.presets import DATA, DEFAULT_PEAK_KW, operators_for, suggest, valid_postcode


def test_postcode_validatie():
    assert valid_postcode("8500")
    assert not valid_postcode("850")
    assert not valid_postcode("85a0")
    assert not valid_postcode("85000")


def test_netbeheerder_per_postcode():
    assert operators_for("8500") == {"elektriciteit": "Fluvius West", "gas": "Fluvius West"}
    assert operators_for("9000")["elektriciteit"] == "Fluvius Imewo"
    assert operators_for("1000") is None  # Brussel: geen Fluvius
    assert operators_for("0000") is None


def test_baarle_hertog_gas_is_niet_ondersteund():
    ops = operators_for("2387")
    assert ops["elektriciteit"] == "Fluvius Kempen"
    assert ops["gas"] is None  # Enexis, geen tarieven in onze gegevens
    assert suggest("gas", "2387", date(2026, 12, 6), 17000) is None
    assert suggest("electricity", "2387", date(2026, 12, 6), 3500) is not None


def test_alle_postcodes_en_tarieven_zijn_consistent():
    tariffs = json.loads((DATA / "network_tariffs.json").read_text("utf-8"))
    postcodes = json.loads((DATA / "postcodes.json").read_text("utf-8"))
    assert {"2025", "2026", "2027"} <= set(tariffs)
    for year, per_dnb in tariffs.items():
        assert len(per_dnb) == 8
        for dnb, t in per_dnb.items():
            e, g = t["elektriciteit"], t["gas"]
            assert 20 < e["capaciteit_eur_kw_jaar"] < 120, (year, dnb)
            assert 20 < e["kwh_eur_mwh"] < 150, (year, dnb)
            assert 5 < e["databeheer_eur_jaar"] < 60
            assert len(g["klassen"]) == 3
            assert all(k["vast_eur_jaar"] > 0 and 1 < k["prop_eur_mwh"] < 60 for k in g["klassen"])
    for code, ops in postcodes.items():
        for dnb in ops.values():
            assert dnb is None or dnb in tariffs["2026"], code


def test_elektriciteit_komt_overeen_met_afrekening_2025():
    """Fluvius West, juli-december 2025: distributie 236,16 EUR voor 3.352,72 kWh,
    capaciteitstarief 217,79 EUR voor 9,13 kW over 153 dagen, accijns 4,748 c/kWh."""
    kwh, peak = 3352.72, 9.13
    s = suggest("electricity", "8500", date(2025, 12, 1), kwh, peak)
    v = s.values
    assert s.operator == "Fluvius West" and s.tariff_year == 2025 and s.levies_since == "2025-07-01"
    assert v[const.CONF_ELEC_NET_VAR] * kwh == pytest.approx(236.16, abs=0.01)
    databeheer, capaciteit = 17.51, 56.9324
    assert v[const.CONF_ELEC_NET_FIXED] == pytest.approx(databeheer + capaciteit * peak, abs=0.01)
    assert capaciteit * peak * 153 / 365 == pytest.approx(217.79, abs=0.3)
    # heffingen: accijns 4,748 + energiebijdrage 0,19261 + GSC 1,10 + WKK 0,392 c/kWh
    assert v[const.CONF_ELEC_LEVIES] == pytest.approx(0.0643261, abs=1e-6)
    assert 4.748 / 100 * kwh == pytest.approx(159.19, abs=0.01)
    assert 0.19261 / 100 * kwh == pytest.approx(6.46, abs=0.01)


@pytest.mark.parametrize(
    "on, accijns_c",
    [
        (date(2025, 12, 1), 4.748 + 0.19261),  # energiebijdrage nog apart
        (date(2026, 7, 31), 4.748 + 0.19261),
        (date(2026, 8, 1), 4.6),  # energiebijdrage in de accijns, geen schijven
        (date(2026, 10, 31), 4.6),
        (date(2026, 11, 1), 4.22),  # wet van 25 oktober 2026
        (date(2026, 12, 6), 4.22),
        (date(2027, 1, 1), 3.92),
    ],
)
def test_elektriciteit_accijns_volgt_de_datum(on, accijns_c):
    v = suggest("electricity", "8500", on, 3500).values
    assert v[const.CONF_ELEC_LEVIES] == pytest.approx((accijns_c + 1.1 + 0.392) / 100, abs=1e-6)


def test_vooruitblik_op_volgende_wijziging():
    s = suggest("electricity", "8500", date(2026, 12, 6), 3500)
    assert any("2027-01-01" in n for n in s.notes)
    assert not any("Vanaf" in n for n in suggest("electricity", "8500", date(2027, 6, 1), 3500).notes)


def test_netjaar_volgt_het_kalenderjaar():
    s = suggest("electricity", "8500", date(2026, 12, 6), 3500)
    assert s.tariff_year == 2026
    assert s.values[const.CONF_ELEC_NET_FIXED] == pytest.approx(
        17.85 + 57.099573 * DEFAULT_PEAK_KW, abs=0.01
    )
    assert suggest("electricity", "8500", date(2030, 1, 1), 3500).tariff_year == 2027
    assert suggest("electricity", "8500", date(2020, 1, 1), 3500).tariff_year == 2025


def test_gas_netkosten_per_verbruiksklasse():
    s = suggest("gas", "8500", date(2026, 12, 6), 17000)
    assert s.operator == "Fluvius West"
    assert s.values[const.CONF_GAS_NET_VAR] == pytest.approx(0.0099528 + 0.00156)  # klasse 5.001-150.000 kWh + transport
    assert s.values[const.CONF_GAS_NET_FIXED] == pytest.approx(95.3 + 17.85)
    klein = suggest("gas", "8500", date(2026, 12, 6), 4000)
    assert klein.values[const.CONF_GAS_NET_VAR] == pytest.approx(0.0254207 + 0.00156)  # klasse 0-5.000 kWh + transport


def test_gasaccijns_is_progressief_per_schijf():
    # 17.000 kWh vanaf 1 aug 2026: 12 MWh x 10,31 + 5 MWh x 11,16 EUR/MWh
    v = suggest("gas", "8500", date(2026, 12, 6), 17000).values[const.CONF_GAS_LEVIES]
    assert v * 17000 == pytest.approx(12 * 10.31 + 5 * 11.16, abs=0.01)
    # 2027: 12 x 11,39 + 5 x 12,24
    v = suggest("gas", "8500", date(2027, 3, 1), 17000).values[const.CONF_GAS_LEVIES]
    assert v * 17000 == pytest.approx(12 * 11.39 + 5 * 12.24, abs=0.01)
    # onder 12 MWh alleen de eerste schijf
    v = suggest("gas", "8500", date(2026, 12, 6), 8000).values[const.CONF_GAS_LEVIES]
    assert v == pytest.approx(1.031 / 100)
    # vóór 1 aug 2026: accijns 0,823 + energiebijdrage 0,0998 c/kWh = 9,23 EUR/MWh
    v = suggest("gas", "8500", date(2026, 3, 1), 8000).values[const.CONF_GAS_LEVIES]
    assert v * 1000 == pytest.approx(9.228, abs=0.001)


def test_onbekende_postcode_geeft_geen_voorstel():
    assert suggest("electricity", "1000", date(2026, 12, 6), 3500) is None
    assert suggest("gas", "9999", date(2026, 12, 6), 17000) is None


def test_preload_houdt_alle_databestanden_in_de_cache():
    """lru_cache(maxsize=1) wierp bestanden weg: de config flow las dan alsnog in de event loop."""
    from ep import presets

    presets._load.cache_clear()
    presets.preload()
    info = presets._load.cache_info()
    presets.operators_for("8500")
    assert presets._load.cache_info().misses == info.misses  # geen nieuwe leesbeurt
    assert info.currsize >= 3


def test_capaciteitstarief_per_jaar_voor_postcode():
    from ep.presets import capacity_tariff

    cap26, data26 = capacity_tariff("8500", 2026)  # Kortrijk: Fluvius West
    assert cap26 == pytest.approx(57.099573) and data26 == pytest.approx(17.85)
    assert capacity_tariff("8500", 2027)[0] == pytest.approx(62.453983)
    assert capacity_tariff("8500", 2030)[0] == pytest.approx(62.453983)  # laatste jaar dat er is
    assert capacity_tariff("1000", 2026) is None  # Brussel: geen Fluvius
