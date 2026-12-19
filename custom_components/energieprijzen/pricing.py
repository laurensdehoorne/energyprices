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


def next_settlement(today: date, start: date | None, days: int) -> tuple[date, date, date]:
    """(begin, einde) van de periode die de volgende jaarafrekening afrekent, en de verwachte
    factuurdatum: `days` dagen na het einde. Zolang de afrekening van het vorige contractjaar
    nog niet verwacht is, is dat die van het vorige jaar."""
    begin = contract_year_start(today, start)
    prev_end = date.fromordinal(begin.toordinal() - 1)
    if start is not None and begin > start and today <= date.fromordinal(prev_end.toordinal() + days):
        prev_begin = contract_year_start(prev_end, start)
        return prev_begin, prev_end, date.fromordinal(prev_end.toordinal() + days)
    first = date(begin.year, begin.month, 1)
    end = date.fromordinal(_add_months(first, 12).toordinal() - 1)
    return begin, end, date.fromordinal(end.toordinal() + days)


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


@dataclass(frozen=True)
class Plan:
    """Eigen tariefplan: `fixed_kwh` kWh per kalenderjaar aan `fixed_price`, de rest aan
    `factor` × index + `adder`. Bedragen excl. btw, in EUR/kWh; `fee` in EUR/jaar."""

    start: date
    fixed_kwh: float
    fixed_price: float
    factor: float
    adder: float
    fee: float

    def variable_price(self, index: float) -> float:
        return self.factor * index + self.adder

    def energy_rate(self, index: float, annual_kwh: float) -> float:
        """Gemiddelde energieprijs over het jaarverbruik: het vaste deel (pro rata per dag
        over het jaar, met voordeelzekerheid op jaarbasis) plus de rest variabel."""
        if annual_kwh <= 0:
            raise ValueError("Jaarverbruik moet groter zijn dan 0")
        fixed = min(self.fixed_kwh, annual_kwh)
        return (fixed * self.fixed_price + (annual_kwh - fixed) * self.variable_price(index)) / annual_kwh

    def active(self, on: date) -> bool:
        return on >= self.start


def weighted_month_index(
    prices: Mapping[str, float], kwh: Mapping[str, float]
) -> dict[str, float]:
    """Index per maand uit uurwaarden: `prices` en `kwh` per uur ("YYYY-MM-DD HH" in
    Brusselse tijd). Gewogen naar het verbruik van dat uur; zonder verbruik in een maand
    het gewone gemiddelde van de uurprijzen."""
    acc: dict[str, list[float]] = {}
    for hour, price in prices.items():
        month = hour[:7]
        a = acc.setdefault(month, [0.0, 0.0, 0.0, 0])  # som prijs×kWh, som kWh, som prijs, aantal
        used = max(kwh.get(hour, 0.0), 0.0)
        a[0] += price * used
        a[1] += used
        a[2] += price
        a[3] += 1
    return {m: round(a[0] / a[1] if a[1] > 0 else a[2] / a[3], 6) for m, a in acc.items() if a[3]}


MIN_PEAK_KW = 2.5  # minimaal aangerekende maandpiek (capaciteitstarief Vlaanderen)


def month_peaks(
    months: list[date], measured: Mapping[str, float], fill_kw: float, today: date
) -> dict[str, float]:
    """Maandpiek (kW) per maand ("YYYY-MM") voor `months` en de 11 maanden ervoor.

    Per maand: de gemeten piek; voor de lopende maand de hoogste van de piek tot nu en de
    verwachte piek; voor een maand zonder meting de piek van dezelfde maand een jaar eerder
    (alleen voor maanden die nog moeten komen), anders `fill_kw` (de gemiddelde maandpiek
    van je afrekening).
    """
    cur = date(today.year, today.month, 1)
    out: dict[str, float] = {}
    first = _add_months(months[0], -11)
    m = first
    while m <= months[-1]:
        key = _month_key(m)
        year_ago = measured.get(_month_key(_add_months(m, -12)))
        expected = year_ago if year_ago is not None else fill_kw
        own = measured.get(key)
        if m < cur:
            out[key] = own if own is not None else fill_kw
        elif m == cur:
            out[key] = max(own or 0.0, expected)
        else:
            out[key] = expected
        m = _add_months(m, 1)
    return out


def rolling_average_peak(peaks: Mapping[str, float], month: date) -> float:
    """Gemiddelde maandpiek voor `month`: gemiddelde van de 12 maandpieken t.e.m. die maand,
    elk minstens 2,5 kW (regels Vlaamse Nutsregulator). Ontbrekende maanden tellen niet mee."""
    values = [
        max(peaks[k], MIN_PEAK_KW)
        for i in range(-11, 1)
        if (k := _month_key(_add_months(month, i))) in peaks
    ]
    return sum(values) / len(values) if values else MIN_PEAK_KW


@dataclass(frozen=True)
class CapacityMonth:
    month: str  # "YYYY-MM"
    peak_kw: float  # maandpiek (gemeten of verwacht)
    average_kw: float  # gemiddelde maandpiek waarop de maand aangerekend wordt
    cost: float  # capaciteitstarief + databeheer van die maand, incl. btw


def capacity_costs(
    months: list[date],
    peaks: Mapping[str, float],
    tariff_for_year,
    vat_percent: float,
) -> list[CapacityMonth]:
    """Vaste netkosten elektriciteit per maand: (databeheer + capaciteitstarief × gemiddelde
    maandpiek) ÷ 12, met de tarieven van het jaar van die maand. `tariff_for_year(jaar)` geeft
    (EUR/kW/jaar, databeheer EUR/jaar) excl. btw."""
    vat = 1 + vat_percent / 100
    out = []
    for m in months:
        cap, data_fee = tariff_for_year(m.year)
        avg = rolling_average_peak(peaks, m)
        out.append(
            CapacityMonth(
                _month_key(m), round(peaks.get(_month_key(m), MIN_PEAK_KW), 3), round(avg, 3),
                round((data_fee + cap * avg) / 12 * vat, 2),
            )
        )
    return out


def contract_months(today: date, start: date | None) -> list[date]:
    """De 12 maanden (eerste dag) van het lopende contractjaar."""
    begin = contract_year_start(today, start)
    first = date(begin.year, begin.month, 1)
    return [_add_months(first, i) for i in range(12)]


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
    fixed_by_month: Mapping[str, float] | None = None,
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
    `fixed_by_month` geeft per maand de vaste kosten (incl. btw) als die niet gelijk verdeeld
    zijn, bv. het capaciteitstarief per maandpiek; andere maanden krijgen het gemiddelde.
    """
    prices = prices or {}
    kwh_history = kwh_history or {}
    fixed_by_month = fixed_by_month or {}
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
        fixed = fixed_by_month.get(key, fixed_month)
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
        projected += part + fixed
        if m < cur:
            to_date += to_date_part + fixed
        elif m == cur:
            to_date += to_date_part + fixed * (1 - current_month_fraction_left)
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
