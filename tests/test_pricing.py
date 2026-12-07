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
