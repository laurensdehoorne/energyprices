"""Prijsberekening: leverancierstarief + netkosten, heffingen en btw. Geen HA-imports."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .const import (
    CONF_ELEC_KWH,
    CONF_ELEC_LEVIES,
    CONF_ELEC_NET_FIXED,
    CONF_ELEC_NET_VAR,
    CONF_ELEC_VAT,
    CONF_GAS_KWH,
    CONF_GAS_LEVIES,
    CONF_GAS_NET_FIXED,
    CONF_GAS_NET_VAR,
    CONF_GAS_VAT,
    DEFAULT_ELEC_KWH,
    DEFAULT_ELEC_VAT,
    DEFAULT_GAS_KWH,
    DEFAULT_GAS_VAT,
)


@dataclass(frozen=True)
class Taxes:
    """Kosten buiten het leverancierstarief, allemaal excl. btw.

    Waarden komen uit je factuur of de tarieven van je netbeheerder; ze
    verschillen per netbeheerder en per jaar.
    """

    network_variable: float = 0.0  # EUR/kWh: distributie + transmissie
    levies: float = 0.0  # EUR/kWh: energiebijdrage, accijns, certificaten, ...
    network_fixed: float = 0.0  # EUR/jaar: vast netbeheerdersdeel (bv. capaciteitstarief, meter)
    vat_percent: float = 21.0


@dataclass(frozen=True)
class Costs:
    energy_rate: float  # EUR/kWh leverancier, excl. btw
    price_per_kwh: float  # EUR/kWh variabel, incl. netkosten, heffingen en btw
    price_per_kwh_excl_vat: float
    supplier_fixed_year: float  # EUR/jaar, excl. btw
    annual_kwh: float
    annual_cost: float  # EUR/jaar, alles inbegrepen, incl. btw
    monthly_cost: float  # EUR/maand (jaarkost / 12), incl. btw
    all_in_per_kwh: float  # EUR/kWh incl. alle vaste kosten verdeeld over het verbruik


def compute(
    energy_rate: float, supplier_fixed_year: float, annual_kwh: float, taxes: Taxes
) -> Costs:
    if annual_kwh <= 0:
        raise ValueError("Jaarverbruik moet groter zijn dan 0")
    if min(taxes.network_variable, taxes.levies, taxes.network_fixed, taxes.vat_percent) < 0:
        raise ValueError("Netkosten, heffingen en btw mogen niet negatief zijn")
    vat = 1 + taxes.vat_percent / 100
    var_excl = energy_rate + taxes.network_variable + taxes.levies
    annual_excl = var_excl * annual_kwh + supplier_fixed_year + taxes.network_fixed
    annual_incl = annual_excl * vat
    return Costs(
        energy_rate=energy_rate,
        price_per_kwh=round(var_excl * vat, 5),
        price_per_kwh_excl_vat=round(var_excl, 5),
        supplier_fixed_year=supplier_fixed_year,
        annual_kwh=annual_kwh,
        annual_cost=round(annual_incl, 2),
        monthly_cost=round(annual_incl / 12, 2),
        all_in_per_kwh=round(annual_incl / annual_kwh, 5),
    )


def settings_for(energy: str, conf: Mapping[str, Any]) -> tuple[float, Taxes]:
    """Jaarverbruik (kWh) en kosten buiten het leverancierstarief uit de instellingen."""
    if energy == "electricity":
        return (
            float(conf.get(CONF_ELEC_KWH, DEFAULT_ELEC_KWH)),
            Taxes(
                network_variable=float(conf.get(CONF_ELEC_NET_VAR, 0)),
                levies=float(conf.get(CONF_ELEC_LEVIES, 0)),
                network_fixed=float(conf.get(CONF_ELEC_NET_FIXED, 0)),
                vat_percent=float(conf.get(CONF_ELEC_VAT, DEFAULT_ELEC_VAT)),
            ),
        )
    return (
        float(conf.get(CONF_GAS_KWH, DEFAULT_GAS_KWH)),
        Taxes(
            network_variable=float(conf.get(CONF_GAS_NET_VAR, 0)),
            levies=float(conf.get(CONF_GAS_LEVIES, 0)),
            network_fixed=float(conf.get(CONF_GAS_NET_FIXED, 0)),
            vat_percent=float(conf.get(CONF_GAS_VAT, DEFAULT_GAS_VAT)),
        ),
    )
