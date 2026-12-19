"""Maandindex voor een eigen tariefplan, uit de recorder-statistieken van een spotprijssensor.

Per uur: de gemiddelde spotprijs (bv. Nord Pool `Current price`, EUR/kWh) en het verbruik
van dat uur uit de totaalteller. De index van een maand is de spotprijs gewogen naar het
eigen verbruik. Dat benadert de Belpex-RLP-M van de leverancier (gewogen met het
verbruiksprofiel van Synergrid); wie verbruik naar goedkope uren verschuift, krijgt
een iets lagere index dan op de factuur.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import BRUSSELS
from .pricing import weighted_month_index

_LOGGER = logging.getLogger(__name__)

REFRESH = timedelta(hours=1)
MONTHS_BACK = 13


def _kwh_factor(unit: str | None) -> float | None:
    return {"kWh": 1.0, "Wh": 0.001, "MWh": 1000.0, None: 1.0}.get(unit)


def _price_factor(unit: str | None) -> float | None:
    """Naar EUR/kWh."""
    if unit in ("EUR/kWh", "€/kWh", None):
        return 1.0
    if unit in ("EUR/MWh", "€/MWh"):
        return 0.001
    return None


class MonthIndex:
    """Houdt de maandindex bij; `months` = {"YYYY-MM": EUR/kWh}."""

    def __init__(self, hass: HomeAssistant, price_entity: str, meter_entity: str | None) -> None:
        self.hass = hass
        self.price_entity = price_entity
        self.meter_entity = meter_entity
        self.months: dict[str, float] = {}
        self.updated: datetime | None = None

    def current(self) -> float | None:
        """Index van de lopende maand tot nu, anders de huidige spotprijs."""
        key = dt_util.now(BRUSSELS).strftime("%Y-%m")
        if key in self.months:
            return self.months[key]
        state = self.hass.states.get(self.price_entity)
        factor = _price_factor(state.attributes.get("unit_of_measurement")) if state else None
        try:
            return float(state.state) * factor if state and factor else None
        except (TypeError, ValueError):
            return None

    def for_month(self, key: str) -> float | None:
        """Index van een maand; een maand die nog moet komen krijgt de lopende index."""
        now_key = dt_util.now(BRUSSELS).strftime("%Y-%m")
        if key > now_key:
            return self.current()
        return self.months.get(key)

    async def async_refresh(self) -> bool:
        """Herbereken uit de statistieken. False als er (nog) niets te lezen is."""
        if "recorder" not in self.hass.config.components:
            return False
        price_state = self.hass.states.get(self.price_entity)
        pf = _price_factor(price_state.attributes.get("unit_of_measurement")) if price_state else 1.0
        meter_state = self.hass.states.get(self.meter_entity) if self.meter_entity else None
        mf = _kwh_factor(meter_state.attributes.get("unit_of_measurement")) if meter_state else None
        if pf is None:
            _LOGGER.warning("Indexsensor %s heeft een onbekende eenheid", self.price_entity)
            return False
        try:
            from homeassistant.components.recorder import get_instance
            from homeassistant.components.recorder.statistics import statistics_during_period

            now = dt_util.now(BRUSSELS)
            month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            begin = month_start
            for _ in range(MONTHS_BACK):
                begin = (begin - timedelta(days=1)).replace(day=1)
            ids = {self.price_entity} | ({self.meter_entity} if mf is not None else set())
            rows: dict[str, list[dict[str, Any]]] = await get_instance(self.hass).async_add_executor_job(
                statistics_during_period, self.hass, begin, None, ids, "hour", None, {"mean", "change"}
            )
        except Exception as err:  # noqa: BLE001 - de prijs mag nooit falen om een terugblik
            _LOGGER.warning("Statistieken van %s niet beschikbaar: %s", self.price_entity, err)
            return False

        def hour_key(start: Any) -> str:
            moment = start if isinstance(start, datetime) else datetime.fromtimestamp(start, BRUSSELS)
            return moment.astimezone(BRUSSELS).strftime("%Y-%m-%d %H")

        prices = {
            hour_key(r["start"]): float(r["mean"]) * pf
            for r in rows.get(self.price_entity, [])
            if r.get("mean") is not None and r.get("start") is not None
        }
        kwh = {
            hour_key(r["start"]): float(r["change"]) * mf
            for r in rows.get(self.meter_entity or "", [])
            if mf is not None and r.get("change") is not None and r.get("start") is not None
        }
        if not prices:
            return False
        self.months = weighted_month_index(prices, kwh)
        self.updated = dt_util.utcnow()
        return True
