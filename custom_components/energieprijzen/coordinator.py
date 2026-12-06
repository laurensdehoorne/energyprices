"""DataUpdateCoordinator: CREG Scan ophalen en de laatste gegevens bewaren.

CREG Scan wordt maandelijks bijgewerkt. Staat de huidige kalendermaand er al in,
dan volstaat een controle om de paar dagen; anders wordt dagelijks gekeken. Is de
API even niet bereikbaar, dan blijven de laatst opgehaalde gegevens gelden (ook
na een herstart). Alleen een onleesbaar antwoord maakt de sensoren onbeschikbaar.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import BRUSSELS, CONF_REGION, CONF_SEGMENT, DEFAULT_REGION, DOMAIN, REGIONS
from .cregscan import (
    CregScanClient,
    CregScanError,
    Offer,
    category_for,
    split_key,
)

_LOGGER = logging.getLogger(__name__)

INTERVAL_CURRENT = timedelta(days=3)  # huidige maand staat er al in
INTERVAL_WAITING = timedelta(days=1)  # wachten op de nieuwe maand
INTERVAL_RETRY = timedelta(hours=1)  # API niet bereikbaar
STORAGE_VERSION = 1


def storage_key(entry: ConfigEntry) -> str:
    return f"{DOMAIN}.{entry.entry_id}"


@dataclass
class EnergyData:
    """Gegevens voor één energiesoort."""

    series: list[Offer]  # maandreeks van het gekozen product, oplopend
    market: list[Offer]  # actief aanbod van de huidige maand


@dataclass
class PriceData:
    current_month: date  # laatste maand die CREG Scan bevat
    energies: dict[str, EnergyData] = field(default_factory=dict)


def _serialize(data: PriceData, fetched: datetime) -> dict:
    return {
        "laatst_opgehaald": fetched.isoformat(),
        "current_month": data.current_month.isoformat(),
        "energies": {
            energy: {
                "series": [o.to_dict() for o in ed.series],
                "market": [o.to_dict() for o in ed.market],
            }
            for energy, ed in data.energies.items()
        },
    }


def _deserialize(raw: dict) -> tuple[PriceData, datetime | None]:
    data = PriceData(
        current_month=date.fromisoformat(raw["current_month"]),
        energies={
            energy: EnergyData(
                series=[Offer.from_dict(o) for o in ed["series"]],
                market=[Offer.from_dict(o) for o in ed["market"]],
            )
            for energy, ed in raw["energies"].items()
        },
    )
    return data, dt_util.parse_datetime(raw["laatst_opgehaald"])


class EnergieprijzenCoordinator(DataUpdateCoordinator[PriceData]):
    last_fetched: datetime | None = None

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, products: dict[str, str]) -> None:
        """`products`: {'electricity': sleutel, 'gas': sleutel} voor de gekozen producten."""
        super().__init__(
            hass, _LOGGER, config_entry=entry, name=DOMAIN, update_interval=INTERVAL_WAITING
        )
        self.products = products
        self.region_code = REGIONS[entry.data.get(CONF_REGION, DEFAULT_REGION)]
        self.segment = entry.data[CONF_SEGMENT]
        self._store: Store[dict] = Store(hass, STORAGE_VERSION, storage_key(entry))
        self._cached: PriceData | None = None

    async def _async_setup(self) -> None:
        """Laatst opgehaalde gegevens van schijf lezen (vóór de eerste refresh)."""
        raw = await self._store.async_load()
        if not raw:
            return
        try:
            cached, fetched = _deserialize(raw)
        except (KeyError, ValueError, TypeError, CregScanError):
            _LOGGER.warning("Bewaarde CREG Scan-gegevens zijn ongeldig en worden genegeerd")
            return
        if set(cached.energies) != set(self.products):
            return  # andere productkeuze dan toen bewaard werd
        self._cached = cached
        self.last_fetched = fetched

    def _interval_for(self, data: PriceData) -> timedelta:
        today = dt_util.now(BRUSSELS).date()
        if (data.current_month.year, data.current_month.month) == (today.year, today.month):
            return INTERVAL_CURRENT
        return INTERVAL_WAITING

    async def _async_update_data(self) -> PriceData:
        client = CregScanClient(async_get_clientsession(self.hass))
        try:
            month = await client.current_month()
            energies: dict[str, EnergyData] = {}
            for energy, key in self.products.items():
                category = category_for(energy, self.segment)
                provider, product = split_key(key)
                series = await client.history(category, self.region_code, provider, product)
                market = await client.market(category, self.region_code, month)
                energies[energy] = EnergyData(series=series, market=market)
        except CregScanError as err:
            self.update_interval = INTERVAL_WAITING
            raise UpdateFailed(f"CREG Scan-antwoord niet te lezen: {err}") from err
        except Exception as err:  # noqa: BLE001
            previous = self.data or self._cached
            self.update_interval = INTERVAL_RETRY
            if previous is None:
                raise UpdateFailed(f"CREG Scan niet bereikbaar: {err}") from err
            _LOGGER.warning(
                "CREG Scan niet bereikbaar (%s); laatst opgehaalde gegevens blijven gelden", err
            )
            return previous

        data = PriceData(current_month=month, energies=energies)
        for energy, ed in energies.items():
            if not ed.series:
                _LOGGER.warning(
                    "Product %s (%s) niet gevonden in CREG Scan; is het stopgezet?",
                    self.products[energy],
                    energy,
                )
        self.last_fetched = dt_util.utcnow()
        self.update_interval = self._interval_for(data)
        self._cached = data
        await self._store.async_save(_serialize(data, self.last_fetched))
        return data
