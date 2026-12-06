"""Client en parser voor de CREG Scan-gegevens. Geen Home Assistant-imports.

`price` in de API is de jaarkost in EUR (incl. vaste kost, excl. btw, netkosten,
taksen en heffingen) voor het standaardverbruik van CREG Scan. De energieprijs
per kWh volgt dus uit (price - fixed_charge) / standaardverbruik.

Alles faalt luid (CregScanError): liever een onbeschikbare sensor dan een fout getal.
"""
from __future__ import annotations

import json
import statistics
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from .const import REFERENCE_KWH

MIN_RATE, MAX_RATE = 0.005, 1.5  # plausibiliteitsgrenzen in EUR/kWh


class CregScanError(ValueError):
    """Het antwoord heeft niet de verwachte structuur."""


def category_for(energy: str, segment: str) -> str:
    """'electricity'|'gas' + 'resid'|'prof' -> CREG Scan-categorie."""
    if energy == "electricity":
        return f"elek_afn_{segment}"
    if energy == "gas":
        return f"gas_{segment}"
    raise CregScanError(f"Onbekende energiesoort: {energy}")


def _parse_date(value: Any, field: str) -> date:
    if not isinstance(value, str):
        raise CregScanError(f"Ongeldige datum in {field}: {value!r}")
    try:
        return datetime.strptime(value[:10], "%d/%m/%Y").date()
    except ValueError as err:
        raise CregScanError(f"Ongeldige datum in {field}: {value!r}") from err


@dataclass(frozen=True)
class Offer:
    """Eén product in één maand."""

    category: str
    provider: str
    product: str
    product_id: int
    type: str  # VAST | VARIABEL | DYNAMISCH
    month: date
    date_from: date
    year_cost: float  # EUR/jaar voor het standaardverbruik, incl. vaste kost, excl. btw
    fixed_charge: float  # EUR/jaar

    @property
    def reference_kwh(self) -> int:
        return REFERENCE_KWH[self.category]

    @property
    def energy_rate(self) -> float:
        """Energieprijs in EUR/kWh, excl. btw en zonder vaste kost."""
        rate = (self.year_cost - self.fixed_charge) / self.reference_kwh
        if not MIN_RATE <= rate <= MAX_RATE:
            raise CregScanError(
                f"Onwaarschijnlijke energieprijs {rate:.4f} EUR/kWh voor {self.provider} {self.product}"
            )
        return round(rate, 5)

    @property
    def key(self) -> str:
        return product_key(self.provider, self.product)

    def to_dict(self) -> dict:
        return {
            "category": self.category,
            "provider": self.provider,
            "product": self.product,
            "product_id": self.product_id,
            "type": self.type,
            "month": self.month.isoformat(),
            "date_from": self.date_from.isoformat(),
            "year_cost": self.year_cost,
            "fixed_charge": self.fixed_charge,
        }

    @classmethod
    def from_dict(cls, raw: dict) -> Offer:
        return cls(
            category=raw["category"],
            provider=raw["provider"],
            product=raw["product"],
            product_id=int(raw["product_id"]),
            type=raw["type"],
            month=date.fromisoformat(raw["month"]),
            date_from=date.fromisoformat(raw["date_from"]),
            year_cost=float(raw["year_cost"]),
            fixed_charge=float(raw["fixed_charge"]),
        )


def product_key(provider: str, product: str) -> str:
    """Sleutel waarmee een product door de maanden heen herkend wordt.

    De `product_id` verandert elke maand, provider + productnaam niet.
    """
    return f"{provider}|{product}"


def split_key(key: str) -> tuple[str, str]:
    provider, _, product = key.partition("|")
    if not provider or not product:
        raise CregScanError(f"Ongeldige productsleutel: {key!r}")
    return provider, product


def _offer_from_source(src: dict) -> Offer:
    try:
        category = src["category"]
        if category not in REFERENCE_KWH:
            raise CregScanError(f"Onbekende categorie: {category!r}")
        price = float(src["price"])
        fixed = float(src["fixed_charge"] or 0)
        if price <= 0 or fixed < 0 or fixed >= price:
            raise CregScanError(f"Ongeldige prijs {price} / vaste kost {fixed}")
        return Offer(
            category=category,
            provider=str(src["provider"]),
            product=str(src["product_nl"]),
            product_id=int(src["product_id"]),
            type=str(src["type"]),
            month=_parse_date(src["month"], "month"),
            date_from=_parse_date(src["date_from"], "date_from"),
            year_cost=price,
            fixed_charge=fixed,
        )
    except (KeyError, TypeError, ValueError) as err:
        if isinstance(err, CregScanError):
            raise
        raise CregScanError(f"Product met ontbrekende of ongeldige velden: {err!r}") from err


def parse_hits(payload: Any) -> list[Offer]:
    """Antwoord van /elastic -> lijst producten (in de volgorde van de API)."""
    try:
        hits = payload["data"]["hits"]["hits"]
    except (KeyError, TypeError) as err:
        raise CregScanError("Antwoord mist data.hits.hits") from err
    if not isinstance(hits, list):
        raise CregScanError("data.hits.hits is geen lijst")
    offers = []
    for hit in hits:
        try:
            src = hit["_source"]
        except (KeyError, TypeError) as err:
            raise CregScanError("Hit zonder _source") from err
        offers.append(_offer_from_source(src))
    return offers


def parse_current_month(payload: Any) -> date:
    try:
        return _parse_date(payload["data"]["current_month"], "current_month")
    except (KeyError, TypeError) as err:
        raise CregScanError("Antwoord mist data.current_month") from err


def monthly_series(offers: list[Offer]) -> list[Offer]:
    """Eén product per maand, oplopend. Bij meerdere versies telt de nieuwste.

    Een product kan in dezelfde maand meerdere versies hebben (oude contracten
    die nog doorlopen en de huidige aanbieding); de aanbieding met de recentste
    `date_from` is wat een nieuwe klant betaalt.
    """
    best: dict[date, Offer] = {}
    for o in offers:
        cur = best.get(o.month)
        if cur is None or (o.date_from, o.product_id) > (cur.date_from, cur.product_id):
            best[o.month] = o
    return [best[m] for m in sorted(best)]


def pick_offer(series: list[Offer], start: date | None) -> Offer | None:
    """Het aanbod waarop een contract rekent.

    Zonder ingangsdatum (variabel/dynamisch) is dat de laatste maand. Een vast contract
    houdt de prijs van de maand waarin het inging: de recentste maand <= die maand.
    """
    if not series:
        return None
    if start is None:
        return series[-1]
    month = start.replace(day=1)
    earlier = [o for o in series if o.month <= month]
    return earlier[-1] if earlier else None


def market_stats(market: list[Offer], product_type: str | None = None) -> dict:
    """Goedkoopste en mediane energieprijs (EUR/kWh) van het aanbod."""
    rates = sorted(
        o.energy_rate for o in market if product_type is None or o.type == product_type
    )
    if not rates:
        return {"min": None, "mediaan": None, "aantal": 0}
    return {"min": rates[0], "mediaan": round(statistics.median(rates), 5), "aantal": len(rates)}


# --- queries ------------------------------------------------------------------


def month_term(month: date) -> str:
    return month.strftime("%d/%m/%Y") + " 00:00:00"


def market_query(category: str, region_code: str, month: date) -> dict:
    """Alle actieve producten van de maand, goedkoopste eerst."""
    return {
        "index": "creg",
        "type": "_doc",
        "body": {
            "query": {
                "bool": {
                    "must": [
                        {"term": {"category": category}},
                        {"term": {"status": "A"}},
                        {"term": {"month": month_term(month)}},
                        {"term": {"region.keyword": region_code}},
                    ]
                }
            },
            "sort": {"price": {"order": "asc"}},
        },
        "size": 500,
    }


def history_query(category: str, region_code: str, provider: str, product: str) -> dict:
    """Alle maanden van één product, recentste eerst."""
    return {
        "index": "creg",
        "type": "_doc",
        "body": {
            "query": {
                "bool": {
                    "must": [
                        {"term": {"category": category}},
                        {"term": {"region.keyword": region_code}},
                        {"term": {"provider.keyword": provider}},
                        {"term": {"product_nl.keyword": product}},
                    ]
                }
            },
            "sort": {"month": {"order": "desc"}},
        },
        "size": 200,
    }


class CregScanClient:
    """Dunne async-client; `session` is een aiohttp.ClientSession."""

    def __init__(self, session: Any) -> None:
        self._session = session

    async def _request(self, method: str, url: str, params: dict | None = None) -> Any:
        from aiohttp import ClientTimeout

        from .const import API_AUTH

        async with self._session.request(
            method,
            url,
            params=params,
            headers={"Authorization": API_AUTH},
            timeout=ClientTimeout(total=30),
        ) as resp:
            resp.raise_for_status()
            return await resp.json(content_type=None)

    async def _search(self, query: dict) -> list[Offer]:
        from .const import API_URL

        payload = await self._request("POST", API_URL, {"search": json.dumps(query)})
        return parse_hits(payload)

    async def current_month(self) -> date:
        from .const import CURRENT_MONTH_URL

        return parse_current_month(await self._request("GET", CURRENT_MONTH_URL))

    async def market(self, category: str, region_code: str, month: date) -> list[Offer]:
        return await self._search(market_query(category, region_code, month))

    async def history(
        self, category: str, region_code: str, provider: str, product: str
    ) -> list[Offer]:
        return monthly_series(
            await self._search(history_query(category, region_code, provider, product))
        )
