"""Voorgestelde netkosten en heffingen op basis van postcode. Geen HA-imports.

Bronnen staan in `scripts/build_network_data.py` en `data/levies.json`:
- netbeheerder per postcode: Fluvius open data
- distributienettarieven per netbeheerder en jaar: Vlaamse Nutsregulator
- heffingen (energiebijdrage, accijns, certificaten): afrekening en tariefkaart van een leverancier

Voorstellen gelden alleen voor Vlaanderen (Fluvius-netten), particulieren, digitale meter.
Alles wat niet bepaald kan worden geeft `None`: dan vult de gebruiker zelf in.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path

from .const import (
    CONF_ELEC_LEVIES,
    CONF_ELEC_NET_FIXED,
    CONF_ELEC_NET_VAR,
    CONF_GAS_LEVIES,
    CONF_GAS_NET_FIXED,
    CONF_GAS_NET_VAR,
)

DATA = Path(__file__).parent / "data"
DEFAULT_PEAK_KW = 2.5  # minimaal aangerekende maandpiek; vul je eigen gemiddelde in


@lru_cache(maxsize=None)  # klein: drie databestanden
def _load(name: str) -> dict:
    return json.loads((DATA / name).read_text("utf-8"))


def preload() -> None:
    """Vul de cache met alle databestanden; draai dit in een executor, niet in de event loop."""
    for name in ("postcodes.json", "network_tariffs.json", "levies.json"):
        _load(name)


def valid_postcode(postcode: str) -> bool:
    return len(postcode) == 4 and postcode.isdigit()


def operators_for(postcode: str) -> dict[str, str | None] | None:
    """{'elektriciteit': DNB|None, 'gas': DNB|None}, of None voor een onbekende postcode."""
    return _load("postcodes.json").get(postcode)


def _year_at_or_before(table: dict, year: int) -> str | None:
    """Laatste jaar in `table` dat niet na `year` valt; anders het vroegste beschikbare."""
    years = sorted(k for k in table if k.isdigit())
    if not years:
        return None
    before = [y for y in years if int(y) <= year]
    return before[-1] if before else years[0]


def _levy_entry(entries: list[dict], on: date) -> tuple[dict, dict | None]:
    """Geldende heffingen op `on` (laatste `vanaf` <= on, anders de oudste) en de eerstvolgende wijziging."""
    ordered = sorted(entries, key=lambda e: e["vanaf"])
    current = ordered[0]
    for e in ordered:
        if date.fromisoformat(e["vanaf"]) <= on:
            current = e
    upcoming = next((e for e in ordered if date.fromisoformat(e["vanaf"]) > on), None)
    return current, upcoming


def _marginal_rate(tiers: list[dict], annual_kwh: float) -> float:
    """Gemiddeld tarief (c/kWh) bij schijven op jaarbasis: elke kWh betaalt het tarief van zijn schijf."""
    total, previous = 0.0, 0.0
    for t in tiers:
        top = t.get("tot_kwh", float("inf"))
        part = max(0.0, min(annual_kwh, top) - previous)
        total += part * t["c_kwh"]
        previous = top
        if annual_kwh <= top:
            break
    return total / annual_kwh


def capacity_tariff(postcode: str, year: int) -> tuple[float, float] | None:
    """(capaciteitstarief EUR/kW/jaar, databeheer EUR/jaar) excl. btw voor elektriciteit in `year`.

    Gebruikt de nettarieven van dat jaar (of het laatste jaar ervoor). None als de netbeheerder
    van de postcode niet gekend is.
    """
    ops = operators_for(postcode)
    dnb = ops.get("elektriciteit") if ops else None
    if not dnb:
        return None
    tariffs = _load("network_tariffs.json")
    t_year = _year_at_or_before(tariffs, year)
    if t_year is None or dnb not in tariffs[t_year]:
        return None
    net = tariffs[t_year][dnb]["elektriciteit"]
    return float(net["capaciteit_eur_kw_jaar"]), float(net["databeheer_eur_jaar"])


# Transportkosten gas (Fluxys), voor alle netbeheerders gelijk: 0,1654 c/kWh incl. 6 % btw
# op de tariefkaart van Energie.be (geldig vanaf 1 mei 2026) = 0,156 c/kWh excl. btw.
GAS_TRANSPORT_EUR_KWH = 0.00156


@dataclass(frozen=True)
class Suggestion:
    operator: str
    tariff_year: int
    levies_since: str
    values: dict[str, float]
    notes: list[str] = field(default_factory=list)


def suggest(
    energy: str, postcode: str, on: date, annual_kwh: float, peak_kw: float = DEFAULT_PEAK_KW
) -> Suggestion | None:
    """Voorstel voor netkosten en heffingen (excl. btw) op datum `on`, of None als dat niet kan."""
    ops = operators_for(postcode)
    if not ops:
        return None
    dnb = ops.get("elektriciteit" if energy == "electricity" else "gas")
    if not dnb:
        return None
    tariffs = _load("network_tariffs.json")
    t_year = _year_at_or_before(tariffs, on.year)
    if t_year is None:
        return None
    levies_all = _load("levies.json")
    lev, upcoming = _levy_entry(levies_all["elektriciteit" if energy == "electricity" else "gas"], on)
    notes = []
    if int(t_year) != on.year:
        notes.append(f"Nettarieven van {t_year} (geen cijfers voor {on.year}).")
    if upcoming is not None:
        notes.append(f"Vanaf {upcoming['vanaf']} wijzigen de federale accijnzen: pas dan de heffingen aan.")

    if energy == "electricity":
        net = tariffs[t_year][dnb]["elektriciteit"]
        levies_c = lev["accijns_c_kwh"] + lev["energiebijdrage_c_kwh"] + lev["gsc_c_kwh"] + lev["wkk_c_kwh"]
        values = {
            CONF_ELEC_NET_VAR: round(net["kwh_eur_mwh"] / 1000, 7),
            CONF_ELEC_LEVIES: round(levies_c / 100, 7),
            CONF_ELEC_NET_FIXED: round(net["databeheer_eur_jaar"] + net["capaciteit_eur_kw_jaar"] * peak_kw, 2),
        }
        notes.append(f"Vaste netkosten = databeheer + capaciteitstarief × {peak_kw:g} kW maandpiek.")
        notes.append("Groene stroom- en WKK-bijdrage zijn kosten van je leverancier (2025) en wijzigen: controleer ze.")
    else:
        net = tariffs[t_year][dnb]["gas"]
        klas = next((k for k in net["klassen"] if annual_kwh <= k["max_kwh"]), net["klassen"][-1])
        excise = _marginal_rate(lev["accijns"], annual_kwh)
        values = {
            CONF_GAS_NET_VAR: round(klas["prop_eur_mwh"] / 1000 + GAS_TRANSPORT_EUR_KWH, 7),
            CONF_GAS_LEVIES: round((excise + lev["energiebijdrage_c_kwh"]) / 100, 7),
            CONF_GAS_NET_FIXED: round(klas["vast_eur_jaar"] + net["databeheer_eur_jaar"], 2),
        }
        notes.append("Variabele netkosten = distributie + transportkosten (0,156 c/kWh, tariefkaart mei 2026).")
    return Suggestion(dnb, int(t_year), lev["vanaf"], values, notes)
