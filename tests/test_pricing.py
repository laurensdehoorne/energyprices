import pytest

import ep.const as const
from ep.pricing import Taxes, compute, settings_for


def test_zonder_taksen_alleen_btw():
    c = compute(0.10, 50.0, 3500, Taxes(vat_percent=6))
    assert c.price_per_kwh == pytest.approx(0.106)
    assert c.annual_cost == pytest.approx((0.10 * 3500 + 50) * 1.06, abs=0.01)
    assert c.monthly_cost == pytest.approx(c.annual_cost / 12, abs=0.01)


def test_netkosten_heffingen_en_vaste_kost_tellen_mee():
    taxes = Taxes(network_variable=0.05, levies=0.02, network_fixed=120.0, vat_percent=21)
    c = compute(0.08, 60.0, 17000, taxes)
    var = 0.08 + 0.05 + 0.02
    assert c.price_per_kwh_excl_vat == pytest.approx(var)
    assert c.price_per_kwh == pytest.approx(var * 1.21)
    expected_year = (var * 17000 + 60 + 120) * 1.21
    assert c.annual_cost == pytest.approx(expected_year, abs=0.01)
    assert c.all_in_per_kwh == pytest.approx(expected_year / 17000, abs=1e-4)
    # all-in per kWh is hoger dan de variabele prijs door de vaste kosten
    assert c.all_in_per_kwh > c.price_per_kwh


def test_ongeldige_invoer():
    with pytest.raises(ValueError):
        compute(0.1, 0, 0, Taxes())
    with pytest.raises(ValueError):
        compute(0.1, 0, 3500, Taxes(levies=-0.01))


def test_settings_voor_elektriciteit_en_gas_met_standaardwaarden():
    kwh, taxes = settings_for("electricity", {})
    assert kwh == const.DEFAULT_ELEC_KWH and taxes.vat_percent == const.DEFAULT_ELEC_VAT
    kwh, taxes = settings_for("gas", {})
    assert kwh == const.DEFAULT_GAS_KWH and taxes.vat_percent == const.DEFAULT_GAS_VAT


def test_settings_lezen_ingevulde_waarden():
    kwh, taxes = settings_for(
        "gas",
        {
            const.CONF_GAS_KWH: 12000,
            const.CONF_GAS_NET_VAR: 0.021,
            const.CONF_GAS_LEVIES: 0.003,
            const.CONF_GAS_NET_FIXED: 80,
            const.CONF_GAS_VAT: 21,
        },
    )
    assert kwh == 12000
    assert taxes == Taxes(0.021, 0.003, 80, 21)


def test_jaarafrekening():
    from datetime import date

    from ep.pricing import Taxes, compute, contract_year_start, settle

    c = compute(0.10, 60.0, 3500, Taxes(0.10, 0.05, 100.0, 6.0))
    est = c.price_per_kwh * 3500 / 12
    # niets gemeten: schatting = jaarkost, afrekening = jaarkost - 12 voorschotten
    st = settle(date(2026, 6, 15), date(2026, 1, 1), {}, c, 100.0, 1.0)
    assert st.months_elapsed == 6 and st.advances_paid == 600.0 and st.advances_year == 1200.0
    assert abs(st.projected_cost - c.annual_cost) < 0.05 and abs(st.settlement - (c.annual_cost - 1200)) < 0.05
    # gemeten maand die duurder uitvalt, verschuift de afrekening mee
    st2 = settle(date(2026, 6, 15), date(2026, 1, 1), {"2026-03": est + 50}, c, 100.0, 1.0)
    assert abs(st2.settlement - st.settlement - 50) < 0.05 and st2.measured_months == 1
    # contractjaar loopt van verjaardag tot verjaardag
    assert contract_year_start(date(2026, 12, 7), date(2025, 3, 10)) == date(2026, 3, 10)
    assert contract_year_start(date(2026, 12, 7), None) == date(2026, 1, 1)


def test_jaarafrekening_met_historiek_en_maandprijzen():
    from datetime import date

    from ep.pricing import Taxes, compute, settle

    c = compute(0.10, 60.0, 3600, Taxes(0.10, 0.05, 100.0, 6.0))
    today, start = date(2026, 6, 15), date(2026, 1, 1)
    flat = c.annual_cost
    # prijzen per maand: een duurdere maand in het verleden telt mee tegen díe prijs
    prices = {"2026-02": c.price_per_kwh + 0.10}
    st = settle(today, start, {}, c, 100.0, 1.0, prices=prices)
    assert abs(st.projected_cost - (flat + 0.10 * 3600 / 12)) < 0.05
    # historiek: werkelijk verbruik per afgesloten maand, tegen de prijs van die maand
    hist = {"2026-01": 600.0, "2026-02": 600.0}
    st = settle(today, start, {}, c, 100.0, 1.0, prices=prices, kwh_history=hist)
    assert st.history_months == 2 and not st.seasonal
    expected = flat + (600 - 300) * c.price_per_kwh + (600 * (c.price_per_kwh + 0.10) - 300 * c.price_per_kwh)
    assert abs(st.projected_cost - expected) < 0.05
    # historiek van een maand die nog moet komen telt niet als meting
    st = settle(today, start, {}, c, 100.0, 1.0, kwh_history={"2026-09": 999.0})
    assert st.history_months == 0 and abs(st.projected_cost - flat) < 0.05
    # eigen meting gaat voor op historiek
    st = settle(today, start, {"2026-01": 10.0}, c, 100.0, 1.0, kwh_history={"2026-01": 600.0})
    assert st.measured_months == 1 and st.history_months == 0


def test_jaarafrekening_seizoenspatroon():
    from datetime import date

    from ep.pricing import Taxes, compute, settle

    c = compute(0.10, 60.0, 3600, Taxes(0.10, 0.05, 100.0, 6.0))
    today, start = date(2026, 6, 15), date(2026, 1, 1)
    # de 12 maanden vóór juni 2026 (2025-06 .. 2026-05): winter verbruikt 3x zoveel
    kwh = {f"2025-{m:02d}": 150.0 for m in range(6, 13)}
    kwh.update({f"2026-{m:02d}": 450.0 for m in range(1, 6)})
    st = settle(today, start, {}, c, 100.0, 1.0, kwh_history=kwh)
    assert st.seasonal
    # toekomstige maanden volgen het patroon van een jaar eerder
    jul_dec = 150.0 * 6
    # januari-mei: werkelijk, juni: verwacht = juni 2025
    total_kwh = 450.0 * 5 + 150.0 + jul_dec
    fixed = c.annual_cost - c.price_per_kwh * 3600
    assert abs(st.projected_cost - (total_kwh * c.price_per_kwh + fixed)) < 0.05
    # een gat in het voorbije jaar: geen seizoenspatroon, terug naar jaarverbruik ÷ 12
    del kwh["2025-09"]
    assert not settle(today, start, {}, c, 100.0, 1.0, kwh_history=kwh).seasonal


def test_voorschot_per_periode():
    from datetime import date

    from ep.pricing import Taxes, advance_for_month, compute, settle

    c = compute(0.10, 60.0, 3600, Taxes(0.10, 0.05, 100.0, 6.0))
    # contractjaar jan-dec 2026, vandaag half juni: 6 voorschotten betaald (jan-jun)
    today, start = date(2026, 6, 15), date(2026, 1, 1)
    plain = settle(today, start, {}, c, 481.0, 1.0)
    assert plain.advances_paid == 6 * 481 and plain.advances_year == 12 * 481
    # 225 tot en met mei, 481 vanaf juni
    st = settle(today, start, {}, c, 481.0, 1.0, advance_before=225.0, advance_since=date(2026, 6, 1))
    assert st.advances_paid == 5 * 225 + 481
    assert st.advances_year == 5 * 225 + 7 * 481
    assert abs(st.settlement - (st.projected_cost - st.advances_year)) < 0.01
    # zonder datum of zonder vorig bedrag: één voorschot voor het hele jaar
    assert settle(today, start, {}, c, 481.0, 1.0, advance_before=225.0).advances_year == 12 * 481
    assert settle(today, start, {}, c, 481.0, 1.0, advance_since=date(2026, 6, 1)).advances_year == 12 * 481
    # per maand
    assert advance_for_month(date(2026, 5, 1), 481, 225, date(2026, 6, 20)) == 225
    assert advance_for_month(date(2026, 6, 1), 481, 225, date(2026, 6, 20)) == 481


def test_meetfouten_in_historiek_worden_genegeerd():
    from ep.pricing import plausible_months

    hist = {"2026-06": 400.0, "2026-07": 65080.0, "2026-08": 1703.0, "2026-09": 99820.0, "2026-10": -5.0}
    clean, ignored = plausible_months(hist, 4705)
    assert clean == {"2026-06": 400.0, "2026-08": 1703.0}
    assert ignored == ["2026-07", "2026-09", "2026-10"]


def test_gemiddelde_maandpiek_rollend_over_12_maanden_met_minimum():
    from datetime import date

    from ep.pricing import rolling_average_peak

    # 12 maanden t.e.m. dec 2026: 11 × 10 kW en één maand onder het minimum (telt als 2,5 kW)
    peaks = {f"2026-{m:02d}": 10.0 for m in range(1, 13)}
    peaks["2026-06"] = 1.0
    peaks["2025-12"] = 50.0  # valt buiten het venster
    assert rolling_average_peak(peaks, date(2026, 12, 1)) == pytest.approx((11 * 10 + 2.5) / 12)
    # minder dan 12 maanden bekend: gemiddelde van wat er is
    assert rolling_average_peak({"2026-12": 8.0}, date(2026, 12, 1)) == 8.0
    assert rolling_average_peak({}, date(2026, 12, 1)) == 2.5


def test_maandpieken_meting_vorig_jaar_en_aanvulling():
    from datetime import date

    from ep.pricing import contract_months, month_peaks

    today = date(2026, 12, 19)
    months = contract_months(today, date(2025, 12, 1))
    assert months[0] == date(2026, 12, 1) and months[-1] == date(2027, 11, 1)
    measured = {"2026-12": 6.0, "2026-01": 14.0, "2025-12": 9.0}
    peaks = month_peaks(months, measured, 10.6, today)
    assert peaks["2026-01"] == 14.0  # gemeten (verleden)
    assert peaks["2026-02"] == 10.6  # verleden zonder meting: gemiddelde van de afrekening
    assert peaks["2026-12"] == 9.0  # lopende maand: max(piek tot nu, dezelfde maand vorig jaar)
    assert peaks["2027-01"] == 14.0  # toekomst: dezelfde maand een jaar eerder
    assert peaks["2027-02"] == 10.6
    assert min(peaks) == "2026-01" and max(peaks) == "2027-11"  # 11 maanden vóór het contractjaar


def test_vaste_netkosten_per_maand_volgen_tarief_van_het_jaar():
    from datetime import date

    from ep.pricing import capacity_costs

    tariffs = {2026: (57.099573, 17.85), 2027: (62.453983, 18.48)}
    months = [date(2026, 12, 1), date(2027, 1, 1)]
    peaks = {f"{y}-{m:02d}": 10.0 for y in (2026, 2027) for m in range(1, 13)}
    peaks.update({f"2025-{m:02d}": 10.0 for m in range(1, 13)})
    res = capacity_costs(months, peaks, tariffs.__getitem__, 6)
    assert res[0].cost == pytest.approx((17.85 + 57.099573 * 10) / 12 * 1.06, abs=0.01)
    assert res[1].cost == pytest.approx((18.48 + 62.453983 * 10) / 12 * 1.06, abs=0.01)
    assert res[0].average_kw == 10.0


def test_jaarafrekening_met_vaste_kosten_per_maand():
    from datetime import date

    from ep.pricing import Taxes, compute, settle

    costs = compute(0.10, 0.0, 1200, Taxes(network_fixed=120, vat_percent=0))
    gewoon = settle(date(2026, 6, 15), date(2026, 1, 1), {}, costs, 0.0)
    anders = settle(date(2026, 6, 15), date(2026, 1, 1), {}, costs, 0.0, fixed_by_month={"2026-12": 30.0})
    # december kost 30 i.p.v. 10 (120/12): 20 euro meer over het jaar
    assert anders.projected_cost == pytest.approx(gewoon.projected_cost + 20, abs=0.01)
    assert anders.cost_to_date == pytest.approx(gewoon.cost_to_date, abs=0.01)


def test_tariefplan_deels_vast_deels_variabel():
    from datetime import date

    from ep.pricing import Plan

    # EnergyVision «Goedkope stroom 1.800 kWh vast»: 12,72 c incl. btw = 0,12 excl.; 1,12 x index + 0,02
    plan = Plan(date(2027, 1, 1), 1800, 0.12, 1.12, 0.02, 47.17)
    assert plan.variable_price(0.20) == pytest.approx(0.244)
    # 13.000 kWh: 1.800 vast, 11.200 variabel
    assert plan.energy_rate(0.20, 13000) == pytest.approx((1800 * 0.12 + 11200 * 0.244) / 13000)
    # minder verbruik dan het vaste volume: alles aan de vaste prijs
    assert plan.energy_rate(0.20, 1000) == pytest.approx(0.12)
    assert not plan.active(date(2026, 12, 31)) and plan.active(date(2027, 1, 1))


def test_maandindex_gewogen_naar_verbruik():
    from ep.pricing import weighted_month_index

    prices = {"2026-12-01 03": 0.05, "2026-12-01 18": 0.25, "2026-11-30 12": 0.10}
    kwh = {"2026-12-01 03": 3.0, "2026-12-01 18": 1.0}
    idx = weighted_month_index(prices, kwh)
    assert idx["2026-12"] == pytest.approx((0.05 * 3 + 0.25) / 4)
    assert idx["2026-11"] == pytest.approx(0.10)  # geen verbruik: gewoon gemiddelde


def test_volgende_jaarafrekening():
    from datetime import date

    from ep.pricing import next_settlement

    start = date(2025, 12, 1)
    # vlak na het einde van het contractjaar: de afrekening van het vorige jaar komt nog
    assert next_settlement(date(2026, 12, 10), start, 16) == (date(2025, 12, 1), date(2026, 11, 30), date(2026, 12, 16))
    assert next_settlement(date(2026, 12, 16), start, 16)[2] == date(2026, 12, 16)
    # daarna: die van het lopende contractjaar
    assert next_settlement(date(2026, 12, 19), start, 16) == (date(2026, 12, 1), date(2027, 11, 30), date(2027, 12, 16))
    # eerste contractjaar: geen vorige afrekening
    assert next_settlement(date(2025, 12, 5), start, 16)[1] == date(2026, 11, 30)
    # zonder ingangsdatum: kalenderjaar
    assert next_settlement(date(2026, 6, 1), None, 20)[1:] == (date(2026, 12, 31), date(2027, 1, 20))
