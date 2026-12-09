"""Prijsberekening: leverancierstarief + netkosten, heffingen en btw. Geen HA-imports."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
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


@dataclass(frozen=True)
class Settlement:
    """Stand van het contractjaar: kost, betaalde voorschotten en verwachte jaarafrekening."""

    period_start: date
    period_end: date  # laatste dag van het contractjaar
    months_elapsed: int  # maanden met voorschot tot nu (huidige maand inbegrepen)
    cost_to_date: float  # verbruik + vaste kosten tot nu, incl. btw
    advances_paid: float  # voorschotten tot nu
    balance_to_date: float  # kost - voorschotten tot nu (positief = tekort)
    projected_cost: float  # verwachte kost voor het hele contractjaar
    advances_year: float  # voorschotten voor het hele contractjaar
    settlement: float  # verwachte jaarafrekening: positief = bij te betalen, negatief = terug te krijgen
    measured_months: int  # maanden waarvoor het verbruik door de sensor zelf gemeten is
    history_months: int = 0  # afgesloten maanden met verbruik uit de historiek (recorder)
    seasonal: bool = False  # resterende maanden geschat met het verbruik van een jaar eerder


def contract_year_start(today: date, start: date | None) -> date:
    """Begin van het lopende contractjaar: laatste verjaardag van de ingangsdatum, anders 1 januari."""
    if start is None:
        return date(today.year, 1, 1)
    if start > today:
        return start
    year = today.year
    while True:
        try:
            anniv = start.replace(year=year)
        except ValueError:  # 29 februari
            anniv = date(year, 3, 1)
        if anniv <= today:
            return anniv
        year -= 1


def _add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    return date(d.year + m // 12, m % 12 + 1, 1)


MAX_MONTH_SHARE = 0.5  # een maand kan niet meer dan de helft van het jaarverbruik zijn


def plausible_months(
    history: Mapping[str, float], annual_kwh: float
) -> tuple[dict[str, float], list[str]]:
    """Scheid geloofwaardige maanden van meetfouten in de historiek.

    Een teller die even naar een absurde stand springt (nieuwe meter, reset) levert in de
    statistieken maanden van tienduizenden kWh. Een maand boven de helft van het jaarverbruik
    wordt genegeerd; die maand valt dan terug op de schatting.
    """
    limit = annual_kwh * MAX_MONTH_SHARE
    clean = {k: v for k, v in history.items() if 0 <= v <= limit}
    return clean, sorted(k for k in history if k not in clean)


def _month_key(d: date) -> str:
    return d.strftime("%Y-%m")


def advance_for_month(month: date, advance: float, before: float = 0.0, since: date | None = None) -> float:
    """Voorschot van een maand: `before` tot (niet incl.) de maand van `since`, daarna `advance`.

    Zonder `since` of met `before` <= 0 is er maar één bedrag (`advance`).
    """
    if since is None or before <= 0:
        return advance
    return before if month < date(since.year, since.month, 1) else advance


def settle(
    today: date,
    start: date | None,
    monthly: Mapping[str, float],
    costs: Costs,
    advance: float,
    current_month_fraction_left: float = 0.0,
    prices: Mapping[str, float] | None = None,
    kwh_history: Mapping[str, float] | None = None,
    advance_before: float = 0.0,
    advance_since: date | None = None,
) -> Settlement:
    """Schat de jaarafrekening.

    `monthly` is de gemeten verbruikskost per maand ("YYYY-MM", EUR incl. btw), door de sensor
    zelf bijgehouden. Per maand geldt de eerste bron die iets weet:

    1. `monthly`: de eigen meting, al gewaardeerd tegen de prijs van toen.
    2. `kwh_history`: het verbruik (kWh) uit de historiek (recorder), maal de prijs van die maand.
    3. Een schatting: het verbruik van dezelfde maand een jaar eerder als `kwh_history` de
       12 maanden vóór de lopende maand volledig kent (seizoenspatroon), anders jaarverbruik ÷ 12.

    `prices` geeft de prijs per kWh (incl. netkosten en btw) per maand; een maand zonder prijs
    krijgt `costs.price_per_kwh` (de recentste, dus ook voor maanden die nog moeten komen).
    Vaste kosten lopen gelijkmatig over 12 maanden. Voorschotten: één per maand, vanaf de
    maand van de ingangsdatum, dus de huidige maand telt al mee. Is het voorschot gewijzigd,
    dan geldt `advance_before` tot de maand van `advance_since` en `advance` vanaf dan.
    """
    prices = prices or {}
    kwh_history = kwh_history or {}
    begin = contract_year_start(today, start)
    first = date(begin.year, begin.month, 1)
    cur = date(today.year, today.month, 1)
    flat = costs.annual_kwh / 12
    fixed_month = costs.annual_cost / 12 - costs.price_per_kwh * flat
    last_year = [_month_key(_add_months(cur, i)) for i in range(-12, 0)]
    seasonal = all(k in kwh_history for k in last_year)

    def price(key: str) -> float:
        return prices.get(key, costs.price_per_kwh)

    def expected_kwh(m: date) -> float:
        return kwh_history[_month_key(_add_months(m, -12))] if seasonal else flat

    months = [_add_months(first, i) for i in range(12)]
    elapsed = sum(1 for m in months if m <= cur)
    to_date = projected = 0.0
    measured = from_history = 0
    for m in months:
        key = _month_key(m)
        own = monthly.get(key)
        hist = kwh_history.get(key)
        if m == cur:
            part = (own or 0.0) + expected_kwh(m) * price(key) * current_month_fraction_left
            measured += own is not None
            to_date_part = own or 0.0
        else:
            if own is not None:
                part, measured = own, measured + 1
            elif hist is not None and m < cur:
                part, from_history = hist * price(key), from_history + 1
            else:
                part = expected_kwh(m) * price(key)
            to_date_part = part
        projected += part + fixed_month
        if m < cur:
            to_date += to_date_part + fixed_month
        elif m == cur:
            to_date += to_date_part + fixed_month * (1 - current_month_fraction_left)
    def adv(m: date) -> float:
        return advance_for_month(m, advance, advance_before, advance_since)

    paid = sum(adv(m) for m in months if m <= cur)
    end = _add_months(first, 12)
    return Settlement(
        period_start=begin,
        period_end=date.fromordinal(end.toordinal() - 1),
        months_elapsed=elapsed,
        cost_to_date=round(to_date, 2),
        advances_paid=round(paid, 2),
        balance_to_date=round(to_date - paid, 2),
        projected_cost=round(projected, 2),
        advances_year=round(sum(adv(m) for m in months), 2),
        settlement=round(projected - sum(adv(m) for m in months), 2),
        measured_months=measured,
        history_months=from_history,
        seasonal=seasonal,
    )
