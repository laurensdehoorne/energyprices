"""Sensoren: prijs per kWh en geschatte maandkost, voor elektriciteit en gas."""
from __future__ import annotations

import calendar
import logging
from datetime import datetime, timedelta
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_change, async_track_time_interval
from homeassistant.helpers.restore_state import ExtraStoredData, RestoredExtraData, RestoreEntity
from homeassistant.util import dt as dt_util
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import EnergieprijzenConfigEntry
from .const import (
    BRUSSELS,
    CONF_ELEC_ADVANCE,
    CONF_ELEC_ADVANCE_FROM,
    CONF_ELEC_ADVANCE_PREV,
    CONF_ELEC_METER,
    CONF_ELEC_INDEX_SENSOR,
    CONF_ELEC_PEAK,
    CONF_ELEC_PEAK_METER,
    CONF_ELEC_PLAN_ADDER,
    CONF_ELEC_PLAN_FACTOR,
    CONF_ELEC_PLAN_FEE,
    CONF_ELEC_PLAN_FIXED_KWH,
    CONF_ELEC_PLAN_FIXED_PRICE,
    CONF_ELEC_PLAN_FROM,
    CONF_ELEC_CARD,
    CONF_ELEC_START,
    CONF_GAS_ADVANCE,
    CONF_GAS_ADVANCE_FROM,
    CONF_GAS_ADVANCE_PREV,
    CONF_GAS_KWH_PER_M3,
    CONF_GAS_METER,
    CONF_GAS_SETTLE_DAYS,
    CONF_GAS_CARD,
    CONF_GAS_START,
    CONF_POSTCODE,
    CONF_ELEC_SETTLE_DAYS,
    DEFAULT_SETTLE_DAYS,
    PAYMENT_DAYS,
    DEFAULT_GAS_KWH_PER_M3,
    DOMAIN,
    SOURCE_URL,
)
from .coordinator import EnergieprijzenCoordinator, EnergyData
from datetime import date

from .const import REFERENCE_KWH
from .cregscan import CregScanError, Offer, category_for, market_stats, pick_offer
from .index import REFRESH as INDEX_REFRESH, MonthIndex
from .presets import DEFAULT_PEAK_KW, capacity_tariff, preload
from .pricing import (
    CapacityMonth,
    Costs,
    Plan,
    advance_for_month,
    capacity_costs,
    compute,
    contract_months,
    contract_year_start,
    month_peaks,
    next_settlement,
    plausible_months,
    settings_for,
    settle,
)

_LOGGER = logging.getLogger(__name__)

HISTORY_REFRESH = timedelta(hours=6)

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class PriceDescription(SensorEntityDescription):
    value: str  # veld van Costs dat de toestand vormt


DESCRIPTIONS = (
    PriceDescription(
        key="prijs",
        translation_key="prijs",
        value="price_per_kwh",
        native_unit_of_measurement="EUR/kWh",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=4,
    ),
    PriceDescription(
        key="maandkost",
        translation_key="maandkost",
        value="monthly_cost",
        native_unit_of_measurement="EUR",
        suggested_display_precision=2,
    ),
)

MONTH_COST = PriceDescription(
    key="verbruikskost_maand",
    translation_key="verbruikskost_maand",
    value="monthly_cost",  # niet gebruikt: de toestand komt uit de meter
    native_unit_of_measurement="EUR",
    state_class=SensorStateClass.TOTAL,
    suggested_display_precision=2,
)

YEAR_SETTLEMENT = PriceDescription(
    key="jaarafrekening",
    translation_key="jaarafrekening",
    value="monthly_cost",  # niet gebruikt: de toestand komt uit de meter
    native_unit_of_measurement="EUR",
    suggested_display_precision=2,
)

ADVANCE = PriceDescription(
    key="voorschot",
    translation_key="voorschot",
    value="monthly_cost",  # niet gebruikt: de toestand komt uit de instellingen
    native_unit_of_measurement="EUR",
    suggested_display_precision=2,
)

SETTLEMENT_DATE = PriceDescription(
    key="afrekening_datum",
    translation_key="afrekening_datum",
    value="monthly_cost",  # niet gebruikt: de toestand komt uit de ingangsdatum
    device_class=SensorDeviceClass.DATE,
)

ICONS = {"electricity": "mdi:flash", "gas": "mdi:fire"}


async def async_setup_entry(
    hass: HomeAssistant, entry: EnergieprijzenConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    conf = {**entry.data, **entry.options}
    coordinator.index = None
    if "electricity" in coordinator.products and conf.get(CONF_ELEC_PLAN_FROM) and conf.get(CONF_ELEC_INDEX_SENSOR):
        index = MonthIndex(hass, conf[CONF_ELEC_INDEX_SENSOR], conf.get(CONF_ELEC_METER))
        coordinator.index = index

        async def _refresh_index(_now=None) -> None:
            if await index.async_refresh():
                coordinator.async_update_listeners()

        entry.async_on_unload(async_track_time_interval(hass, _refresh_index, INDEX_REFRESH))
        entry.async_create_background_task(hass, _refresh_index(), f"{DOMAIN} index")
    entities: list[SensorEntity] = [
        EnergieprijzenSensor(coordinator, entry, energy, desc)
        for energy in coordinator.products
        for desc in DESCRIPTIONS
    ]
    for energy, meter_key in (("electricity", CONF_ELEC_METER), ("gas", CONF_GAS_METER)):
        if energy in coordinator.products and conf.get(meter_key):
            entities.append(MonthlyConsumptionCostSensor(coordinator, entry, energy, MONTH_COST, conf[meter_key]))
            entities.append(YearSettlementSensor(coordinator, entry, energy, YEAR_SETTLEMENT, conf[meter_key]))
    for energy, advance_key in (("electricity", CONF_ELEC_ADVANCE), ("gas", CONF_GAS_ADVANCE)):
        if energy in coordinator.products and float(conf.get(advance_key) or 0) > 0:
            entities.append(AdvanceSensor(coordinator, entry, energy, ADVANCE))
    for energy, start_key in (("electricity", CONF_ELEC_START), ("gas", CONF_GAS_START)):
        if energy in coordinator.products and conf.get(start_key):
            entities.append(SettlementDateSensor(coordinator, entry, energy, SETTLEMENT_DATE))
    async_add_entities(entities)


class EnergieprijzenSensor(CoordinatorEntity[EnergieprijzenCoordinator], SensorEntity):
    _attr_has_entity_name = True
    _unrecorded_attributes = frozenset({"geschiedenis"})
    entity_description: PriceDescription

    def __init__(
        self,
        coordinator: EnergieprijzenCoordinator,
        entry: EnergieprijzenConfigEntry,
        energy: str,
        description: PriceDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._energy = energy
        self._entry = entry
        self._attr_translation_placeholders = {}
        self._attr_unique_id = f"{entry.unique_id}_{energy}_{description.key}"
        self._attr_icon = ICONS[energy]
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{entry.entry_id}_{energy}")},
            name="Elektriciteit" if energy == "electricity" else "Aardgas",
            manufacturer="CREG Scan",
            entry_type=DeviceEntryType.SERVICE,
        )

    # --- berekening ------------------------------------------------------------

    def _start(self) -> date | None:
        conf = {**self._entry.data, **self._entry.options}
        raw = conf.get(CONF_ELEC_START if self._energy == "electricity" else CONF_GAS_START)
        try:
            return date.fromisoformat(raw) if raw else None
        except ValueError:
            return None

    def _price_date(self) -> date | None:
        """Datum die de prijs van een vast contract bepaalt: de tariefkaart, anders de ingangsdatum.
        Het contractjaar en de afrekening volgen altijd de ingangsdatum."""
        conf = {**self._entry.data, **self._entry.options}
        raw = conf.get(CONF_ELEC_CARD if self._energy == "electricity" else CONF_GAS_CARD)
        try:
            return date.fromisoformat(raw) if raw else self._start()
        except ValueError:
            return self._start()

    def _settle_days(self) -> int:
        conf = {**self._entry.data, **self._entry.options}
        key = CONF_ELEC_SETTLE_DAYS if self._energy == "electricity" else CONF_GAS_SETTLE_DAYS
        try:
            return int(float(conf.get(key, DEFAULT_SETTLE_DAYS)))
        except (TypeError, ValueError):
            return DEFAULT_SETTLE_DAYS

    def _advance_plan(self) -> tuple[float, float, date | None]:
        """(voorschot, vorig voorschot, datum vanaf wanneer het voorschot geldt)."""
        conf = {**self._entry.data, **self._entry.options}
        elec = self._energy == "electricity"
        advance = float(conf.get(CONF_ELEC_ADVANCE if elec else CONF_GAS_ADVANCE) or 0)
        before = float(conf.get(CONF_ELEC_ADVANCE_PREV if elec else CONF_GAS_ADVANCE_PREV) or 0)
        raw = conf.get(CONF_ELEC_ADVANCE_FROM if elec else CONF_GAS_ADVANCE_FROM)
        try:
            since = date.fromisoformat(raw) if raw else None
        except ValueError:
            since = None
        return advance, before, since

    def _plan(self) -> Plan | None:
        """Eigen tariefplan (alleen elektriciteit), als het ingesteld is en de index bestaat."""
        if self._energy != "electricity" or getattr(self.coordinator, "index", None) is None:
            return None
        conf = {**self._entry.data, **self._entry.options}
        try:
            start = date.fromisoformat(conf[CONF_ELEC_PLAN_FROM])
            return Plan(
                start=start,
                fixed_kwh=float(conf.get(CONF_ELEC_PLAN_FIXED_KWH) or 0),
                fixed_price=float(conf.get(CONF_ELEC_PLAN_FIXED_PRICE) or 0),
                factor=float(conf.get(CONF_ELEC_PLAN_FACTOR) or 1),
                adder=float(conf.get(CONF_ELEC_PLAN_ADDER) or 0),
                fee=float(conf.get(CONF_ELEC_PLAN_FEE) or 0),
            )
        except (KeyError, TypeError, ValueError):
            return None

    def _plan_offer(self, plan: Plan, index: float | None, month: date) -> Offer | None:
        """Het tariefplan als aanbod, zodat de rest van de berekening ongewijzigd blijft."""
        if index is None:
            return None
        conf = {**self._entry.data, **self._entry.options}
        annual_kwh = settings_for(self._energy, conf)[0]
        try:
            rate = plan.energy_rate(index, annual_kwh)
        except ValueError:
            return None
        ref = REFERENCE_KWH[category_for(self._energy, self.coordinator.segment)]
        return Offer(
            category=category_for(self._energy, self.coordinator.segment), provider="EIGEN TARIEFPLAN",
            product="Eigen tariefplan", product_id=0, type="PLAN", month=month, date_from=plan.start,
            year_cost=rate * ref + plan.fee, fixed_charge=plan.fee,
        )

    def _offer(self, ed: EnergyData) -> Offer | None:
        """Eigen tariefplan vanaf zijn ingangsdatum; vast contract: de prijs van de maand van de
        tariefkaart (standaard de ingangsmaand); anders de laatste maand."""
        plan = self._plan()
        if plan is not None and plan.active(dt_util.now(BRUSSELS).date()):
            return self._plan_offer(plan, self.coordinator.index.current(), self.coordinator.data.current_month)
        if not ed.series:
            return None
        if ed.series[-1].type == "VAST" and (signed := self._price_date()):
            return pick_offer(ed.series, signed)
        return ed.series[-1]

    def _energy_data(self) -> EnergyData | None:
        if not self.coordinator.last_update_success or not self.coordinator.data:
            return None
        ed = self.coordinator.data.energies.get(self._energy)
        if ed is None or (not ed.series and self._plan() is None):
            return None
        # Het product moet in de laatste maand van CREG Scan voorkomen; anders is
        # het stopgezet en tonen we liever niets dan een verouderd getal.
        offer = self._offer(ed)
        if offer is None:
            return None
        if offer.type != "VAST" and offer.month != self.coordinator.data.current_month:
            return None
        return ed

    def _costs(self) -> tuple[EnergyData, Costs] | None:
        ed = self._energy_data()
        if ed is None:
            return None
        conf = {**self._entry.data, **self._entry.options}
        annual_kwh, taxes = settings_for(self._energy, conf)
        latest = self._offer(ed)
        try:
            return ed, compute(latest.energy_rate, latest.fixed_charge, annual_kwh, taxes)
        except (CregScanError, ValueError):
            return None

    @property
    def available(self) -> bool:
        return self._costs() is not None

    @property
    def native_value(self) -> float | None:
        res = self._costs()
        return getattr(res[1], self.entity_description.value) if res else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        res = self._costs()
        if res is None:
            return None
        ed, costs = res
        latest = self._offer(ed)
        conf = {**self._entry.data, **self._entry.options}
        annual_kwh, taxes = settings_for(self._energy, conf)
        history = []
        for o in ed.series:
            try:
                c = compute(o.energy_rate, o.fixed_charge, annual_kwh, taxes)
            except (CregScanError, ValueError):
                continue
            history.append(
                {
                    "maand": o.month.isoformat(),
                    "energieprijs": o.energy_rate,
                    "prijs_per_kwh": c.price_per_kwh,
                    "maandkost": c.monthly_cost,
                }
            )
        attrs: dict[str, Any] = {
            "leverancier": latest.provider,
            "product": latest.product,
            "type": latest.type,
            "maand": latest.month.isoformat(),
            "energieprijs_excl_btw": costs.energy_rate,
            "vaste_kost_leverancier_per_jaar": costs.supplier_fixed_year,
            "jaarverbruik_kwh": costs.annual_kwh,
            "jaarkost": costs.annual_cost,
            "totaalprijs_per_kwh": costs.all_in_per_kwh,
            "geschiedenis": history,
            "bron_url": SOURCE_URL,
        }
        if self._start():
            attrs["ingangsdatum"] = self._start().isoformat()
        elif len(ed.series) > 1:
            prev = ed.series[-2]
            try:
                prev_rate = prev.energy_rate
                attrs["vorige_maand_energieprijs"] = prev_rate
                attrs["verandering_t_o_v_vorige_maand_pct"] = round(
                    (costs.energy_rate / prev_rate - 1) * 100, 1
                )
            except (CregScanError, ZeroDivisionError):
                pass
        try:
            stats = market_stats(ed.market, latest.type)
        except CregScanError:
            stats = None
        if stats and stats["aantal"]:
            attrs["markt_goedkoopste_energieprijs"] = stats["min"]
            attrs["markt_mediaan_energieprijs"] = stats["mediaan"]
            attrs["markt_aantal_producten"] = stats["aantal"]
        fetched = self.coordinator.last_fetched
        attrs["laatst_opgehaald"] = fetched.isoformat() if fetched else None
        if (plan := self._plan()) is not None:
            index = self.coordinator.index.current()
            attrs["tariefplan"] = {
                "vanaf": plan.start.isoformat(),
                "actief": plan.active(dt_util.now(BRUSSELS).date()),
                "vast_kwh_per_jaar": plan.fixed_kwh,
                "vaste_prijs_excl_btw": plan.fixed_price,
                "formule": f"{plan.factor:g} x index + {plan.adder:g} EUR/kWh",
                "index_deze_maand": index,
                "variabele_prijs_excl_btw": round(plan.variable_price(index), 5) if index is not None else None,
                "index_per_maand": dict(sorted(self.coordinator.index.months.items())[-13:]),
                "indexbron": self.coordinator.index.price_entity,
            }
        return attrs


class AdvanceSensor(EnergieprijzenSensor):
    """Het voorschot dat deze maand geldt (rekening houdend met een wijziging per datum)."""

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        # het voorschot kan op de 1e van de maand veranderen, ook zonder nieuwe CREG Scan-gegevens
        self.async_on_remove(
            async_track_time_change(self.hass, self._midnight, hour=0, minute=0, second=5)
        )

    @callback
    def _midnight(self, _now) -> None:
        self.async_write_ha_state()

    @property
    def available(self) -> bool:
        return self._advance_plan()[0] > 0

    @property
    def native_value(self) -> float | None:
        advance, before, since = self._advance_plan()
        now = dt_util.now(BRUSSELS)
        return advance_for_month(date(now.year, now.month, 1), advance, before, since)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        advance, before, since = self._advance_plan()
        now = dt_util.now(BRUSSELS)
        attrs: dict[str, Any] = {}
        if since is not None and before > 0:
            if date(since.year, since.month, 1) > date(now.year, now.month, 1):
                attrs["volgend_voorschot"] = advance
                attrs["volgend_voorschot_vanaf"] = since.isoformat()
            else:
                attrs["vorig_voorschot"] = before
                attrs["huidig_voorschot_sinds"] = since.isoformat()
        return attrs


class SettlementDateSensor(EnergieprijzenSensor):
    """Verwachte datum van de volgende jaarafrekening: einde contractjaar + ingestelde dagen."""

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_track_time_change(self.hass, self._midnight, hour=0, minute=0, second=10)
        )

    @callback
    def _midnight(self, _now) -> None:
        self.async_write_ha_state()

    def _next(self) -> tuple[date, date, date] | None:
        if self._start() is None:
            return None
        return next_settlement(dt_util.now(BRUSSELS).date(), self._start(), self._settle_days())

    @property
    def available(self) -> bool:
        return self._start() is not None

    @property
    def native_value(self) -> date | None:
        nxt = self._next()
        return nxt[2] if nxt else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        nxt = self._next()
        if nxt is None:
            return None
        begin, end, invoice = nxt
        today = dt_util.now(BRUSSELS).date()
        return {
            "periode_start": begin.isoformat(),
            "periode_einde": end.isoformat(),
            "dagen_tot_afrekening": (invoice - today).days,
            "betaling_verwacht": date.fromordinal(invoice.toordinal() + PAYMENT_DAYS).isoformat(),
            "dagen_na_einde_periode": self._settle_days(),
        }


class MonthlyConsumptionCostSensor(EnergieprijzenSensor, RestoreEntity):
    """Kost van het verbruik in de lopende maand, uit een totaalteller (bv. HomeWizard P1).

    Bij elke wijziging van de teller wordt het verschil vermenigvuldigd met de prijs per kWh
    (incl. netkosten, heffingen en btw) van dat ogenblik. Zo blijft een maandelijkse
    prijswijziging correct. De vaste kosten staan apart in de attributen.
    """

    def __init__(self, coordinator, entry, energy, description, source: str) -> None:
        super().__init__(coordinator, entry, energy, description)
        self._source = source
        self._cost = 0.0
        self._month: str | None = None
        self._last_reading: float | None = None
        self._backfilled = False
        self._months: dict[str, float] = {}  # verbruikskost per afgesloten maand ("YYYY-MM")
        self._attr_last_reset = None

    # --- bewaren over herstarten ------------------------------------------------

    @property
    def extra_restore_state_data(self) -> ExtraStoredData:
        return RestoredExtraData(
            {
                "cost": self._cost,
                "month": self._month,
                "last_reading": self._last_reading,
                "backfilled": self._backfilled,
                "months": self._months,
            }
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        extra = await self.async_get_last_extra_data()
        if extra is not None:
            raw = extra.as_dict()
            try:
                self._cost = float(raw.get("cost") or 0.0)
                self._month = raw.get("month")
                self._backfilled = bool(raw.get("backfilled"))
                self._months = {str(k): float(v) for k, v in (raw.get("months") or {}).items()}
                last = raw.get("last_reading")
                self._last_reading = float(last) if last is not None else None
            except (TypeError, ValueError):
                self._cost, self._month, self._last_reading = 0.0, None, None
        self._roll_month()
        if not self._backfilled:  # eenmalig: verbruik sinds de 1e van de maand terughalen
            self._backfilled = await self._backfill_month_start()
        self.async_on_remove(
            async_track_state_change_event(self.hass, [self._source], self._source_changed)
        )
        self._process(self.hass.states.get(self._source))

    async def _backfill_month_start(self) -> bool:
        """Eerste keer: het verbruik sinds de 1e van de maand uit de recorder halen.

        Wordt gewaardeerd tegen de prijs van nu (die binnen een maand zelden verandert).
        Lukt het niet (geen recorder, geen historiek), dan start de teller gewoon nu.
        """
        if "recorder" not in self.hass.config.components:
            return False
        try:
            from homeassistant.components.recorder import get_instance, history

            start = dt_util.now(BRUSSELS).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            states = await get_instance(self.hass).async_add_executor_job(
                lambda: history.state_changes_during_period(
                    self.hass, start, None, self._source, include_start_time_state=True, no_attributes=False
                ).get(self._source, [])
            )
            current = self.hass.states.get(self._source)
            first = next((st for st in states if st.state not in ("unknown", "unavailable")), None)
            if first is None or current is None:
                return False
            factor = self._kwh_factor(current.attributes.get("unit_of_measurement"))
            res = self._costs()
            if factor is None or res is None:
                return False
            delta = float(current.state) - float(first.state)
            if delta > 0:
                self._cost = delta * factor * res[1].price_per_kwh
                self._last_reading = float(current.state)  # niet nog eens boeken
            return True
        except Exception as err:  # noqa: BLE001 - nooit de sensor laten falen om een terugblik
            _LOGGER.warning("Terugblik op het verbruik sinds begin van de maand mislukt: %s", err)
            return False

    # --- berekening -------------------------------------------------------------

    def _roll_month(self) -> None:
        now = dt_util.now(BRUSSELS)
        month = now.strftime("%Y-%m")
        if self._month != month:
            if self._month:
                self._months[self._month] = round(self._cost, 4)  # afgesloten maand bewaren
            self._month = month
            self._cost = 0.0
        self._attr_last_reset = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    def _kwh_factor(self, unit: str | None) -> float | None:
        if unit in ("kWh", None):
            return 1.0
        if unit == "Wh":
            return 0.001
        if unit == "MWh":
            return 1000.0
        if unit == "m³":
            conf = {**self._entry.data, **self._entry.options}
            return float(conf.get(CONF_GAS_KWH_PER_M3, DEFAULT_GAS_KWH_PER_M3))
        return None

    @callback
    def _source_changed(self, event: Event[EventStateChangedData]) -> None:
        self._process(event.data["new_state"])
        self.async_write_ha_state()

    def _process(self, state) -> None:
        self._roll_month()
        if state is None:
            return
        try:
            reading = float(state.state)
        except (TypeError, ValueError):
            return  # unavailable/unknown: wachten op een geldige stand
        factor = self._kwh_factor(state.attributes.get("unit_of_measurement"))
        if factor is None:
            return
        if self._last_reading is None or reading < self._last_reading:
            self._last_reading = reading  # eerste stand of tellerreset: geen verbruik boeken
            return
        delta = (reading - self._last_reading) * factor
        if delta == 0:
            return
        res = self._costs()
        if res is None:
            return  # geen geldige prijs: verschil blijft staan tot er wel een prijs is
        self._cost += delta * res[1].price_per_kwh
        self._last_reading = reading

    # --- toestand ---------------------------------------------------------------

    @property
    def native_value(self) -> float | None:
        self._roll_month()
        return round(self._cost, 2)

    @property
    def available(self) -> bool:
        return True  # toont het bedrag tot nu; de prijs hoeft niet op elk ogenblik beschikbaar te zijn

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        attrs: dict[str, Any] = {"bron": self._source, "maand": self._month}
        if self._start():
            attrs["ingangsdatum"] = self._start().isoformat()
        if (res := self._costs()) is not None:
            costs = res[1]
            fixed_month = round(costs.monthly_cost - costs.price_per_kwh * costs.annual_kwh / 12, 2)
            attrs["vaste_kosten_per_maand"] = fixed_month
            now = dt_util.now(BRUSSELS)
            days = calendar.monthrange(now.year, now.month)[1]
            first = date(now.year, now.month, 1)
            begin = max(first, self._start() or first)  # contract gestart in deze maand
            fixed_so_far = round(fixed_month * ((now.date() - begin).days + 1) / days, 2) if now.date() >= begin else 0.0
            attrs["vaste_kosten_tot_nu"] = fixed_so_far
            attrs["kost_tot_nu_incl_vaste_kosten"] = round(self._cost + fixed_so_far, 2)
            attrs["totaal_incl_vaste_kosten"] = round(self._cost + fixed_month, 2)
            advance, before, since = self._advance_plan()
            advance = advance_for_month(date(now.year, now.month, 1), advance, before, since)
            if advance > 0:
                attrs["voorschot_per_maand"] = advance
                attrs["verschil_met_voorschot_tot_nu"] = round(advance - (self._cost + fixed_so_far), 2)
        return attrs


class YearSettlementSensor(MonthlyConsumptionCostSensor):
    """Verwachte jaarafrekening: geschatte jaarkost min de voorschotten van het contractjaar.

    Positief = bij te betalen, negatief = terug te krijgen. Het gemeten verbruik per maand
    komt uit dezelfde totaalteller als «Kost verbruik deze maand». Afgesloten maanden zonder
    eigen meting gebruiken het verbruik uit de recorder-statistieken, tegen de prijs van die
    maand. Resterende maanden volgen het verbruik van een jaar eerder (als dat volledig bekend
    is), anders jaarverbruik ÷ 12, tegen de recentste prijs.
    """

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._kwh_history: dict[str, float] = {}  # verbruik per maand ("YYYY-MM") uit de recorder
        self._ignored_months: list[str] = []  # maanden met onwaarschijnlijk verbruik in de historiek
        self._history_loaded = False  # pas True als de recorder echt bevraagd kon worden
        self._history_busy = False
        conf = {**self._entry.data, **self._entry.options}
        # maandpiek voor het capaciteitstarief (alleen elektriciteit)
        self._peak_source: str | None = conf.get(CONF_ELEC_PEAK_METER) if self._energy == "electricity" else None
        self._peaks: dict[str, float] = {}  # gemeten maandpiek (kW) per maand ("YYYY-MM")
        self._tariffs_ready = False

    @property
    def extra_restore_state_data(self) -> ExtraStoredData:
        data = super().extra_restore_state_data.as_dict()
        data["peaks"] = self._peaks
        return RestoredExtraData(data)

    @property
    def last_reset(self) -> None:
        # geen state_class, dus geen last_reset (HA weigert die combinatie)
        return None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self._peak_source:
            extra = await self.async_get_last_extra_data()
            try:
                raw = (extra.as_dict().get("peaks") if extra else None) or {}
                self._peaks = {str(k): float(v) for k, v in raw.items()}
            except (TypeError, ValueError, AttributeError):
                self._peaks = {}
            await self.hass.async_add_executor_job(preload)  # tarieven inlezen buiten de event loop
            self._tariffs_ready = True
            self.async_on_remove(
                async_track_state_change_event(self.hass, [self._peak_source], self._peak_changed)
            )
            self._record_peak(self.hass.states.get(self._peak_source))
        # op de achtergrond: een grote recorder mag het opstarten van de sensor niet ophouden
        task = self.hass.async_create_background_task(
            self._refresh_history(write=True), f"{DOMAIN} historiek {self._source}"
        )
        self.async_on_remove(task.cancel)
        self.async_on_remove(
            async_track_time_interval(self.hass, self._refresh_history_cb, HISTORY_REFRESH)
        )

    async def _refresh_history_cb(self, _now) -> None:
        await self._refresh_history(write=True)

    async def _refresh_history(self, write: bool = False) -> None:
        if self._history_busy:
            return
        self._history_busy = True
        try:
            result = await self._fetch_kwh_history()
        finally:
            self._history_busy = False
        if result is None:
            return  # teller nog niet beschikbaar (opstart): opnieuw proberen bij de volgende stand
        self._kwh_history = result
        self._history_loaded = True
        if write:
            self.async_write_ha_state()

    @callback
    def _source_changed(self, event: Event[EventStateChangedData]) -> None:
        super()._source_changed(event)
        if not self._history_loaded and not self._history_busy:
            self.hass.async_create_task(self._refresh_history(write=True))

    async def _fetch_kwh_history(self) -> dict[str, float] | None:
        """Verbruik in kWh per afgesloten maand uit de langetermijnstatistieken van de teller.

        `None` = de teller is er nog niet (opstart), probeer later opnieuw. Een lege dict =
        er is niets te vinden (geen recorder, teller zonder statistieken): de berekening valt
        dan terug op jaarverbruik ÷ 12.
        """
        if "recorder" not in self.hass.config.components:
            return {}
        state = self.hass.states.get(self._source)
        if state is None or state.state in ("unknown", "unavailable"):
            return None
        unit = state.attributes.get("unit_of_measurement")
        factor = self._kwh_factor(unit) if unit else None
        if factor is None:
            return None if not unit else {}
        try:
            from homeassistant.components.recorder import get_instance
            from homeassistant.components.recorder.statistics import statistics_during_period

            now = dt_util.now(BRUSSELS)
            begin = min(
                now.replace(day=1, hour=0, minute=0, second=0, microsecond=0) - timedelta(days=366),
                datetime.combine(contract_year_start(now.date(), self._start()), datetime.min.time(), BRUSSELS),
            )
            result = await get_instance(self.hass).async_add_executor_job(
                statistics_during_period, self.hass, begin, None, {self._source}, "month", None, {"change"}
            )
        except Exception as err:  # noqa: BLE001 - de berekening mag nooit falen om een terugblik
            _LOGGER.warning("Historiek van %s niet beschikbaar: %s", self._source, err)
            return {}
        history: dict[str, float] = {}
        for row in result.get(self._source, []):
            change, start = row.get("change"), row.get("start")
            if change is None or start is None:
                continue
            moment = start if isinstance(start, datetime) else datetime.fromtimestamp(start, BRUSSELS)
            history[moment.astimezone(BRUSSELS).strftime("%Y-%m")] = max(float(change), 0.0) * factor
        conf = {**self._entry.data, **self._entry.options}
        history, ignored = plausible_months(history, settings_for(self._energy, conf)[0])
        if ignored and ignored != self._ignored_months:
            _LOGGER.warning(
                "Historiek van %s: onwaarschijnlijk verbruik in %s genegeerd (meetfout of verkeerd jaarverbruik?)",
                self._source, ", ".join(ignored),
            )
        self._ignored_months = ignored
        return history

    # --- capaciteitstarief ---------------------------------------------------------

    @callback
    def _peak_changed(self, event: Event[EventStateChangedData]) -> None:
        if self._record_peak(event.data["new_state"]):
            self.async_write_ha_state()

    def _record_peak(self, state) -> bool:
        """Bewaar de hoogste maandpiek van de lopende maand. True als die gestegen is."""
        if state is None:
            return False
        try:
            value = float(state.state)
        except (TypeError, ValueError):
            return False
        unit = state.attributes.get("unit_of_measurement")
        factor = {"W": 0.001, "kW": 1.0}.get(unit)
        if factor is None or value < 0:
            return False
        kw = round(value * factor, 3)
        now = dt_util.now(BRUSSELS)
        key = now.strftime("%Y-%m")
        prev = self._peaks.get((now.replace(day=1) - timedelta(days=1)).strftime("%Y-%m"))
        # vlak na middernacht op de 1e kan de teller nog de piek van vorige maand tonen
        if now.day == 1 and now.hour == 0 and prev is not None and kw >= prev:
            return False
        if kw <= self._peaks.get(key, -1.0):
            return False
        self._peaks[key] = kw
        return True

    def _capacity(self) -> list[CapacityMonth] | None:
        """Vaste netkosten per maand van het contractjaar, volgens de gemeten maandpieken."""
        if not self._peak_source or not self._tariffs_ready:
            return None
        conf = {**self._entry.data, **self._entry.options}
        postcode = str(conf.get(CONF_POSTCODE) or "")
        today = dt_util.now(BRUSSELS).date()
        if capacity_tariff(postcode, today.year) is None:
            return None
        fill = float(conf.get(CONF_ELEC_PEAK) or DEFAULT_PEAK_KW)
        months = contract_months(today, self._start())
        peaks = month_peaks(months, self._peaks, fill, today)
        vat = settings_for(self._energy, conf)[1].vat_percent
        return capacity_costs(months, peaks, lambda y: capacity_tariff(postcode, y), vat)

    def _advance(self) -> float:
        return self._advance_plan()[0]

    def _month_prices(self, ed: EnergyData) -> dict[str, float]:
        """Prijs per kWh per maand. Een vast contract houdt één prijs (de recentste/ingangsmaand).
        Met een eigen tariefplan krijgen de maanden vanaf zijn ingangsdatum de prijs van het plan
        met de index van die maand (de lopende index voor maanden die nog komen)."""
        conf = {**self._entry.data, **self._entry.options}
        annual_kwh, taxes = settings_for(self._energy, conf)
        prices: dict[str, float] = {}
        plan = self._plan()
        if plan is not None:
            today = dt_util.now(BRUSSELS).date()
            for m in contract_months(today, self._start()):
                if not plan.active(m) and not (m.year, m.month) == (plan.start.year, plan.start.month):
                    continue
                key = m.strftime("%Y-%m")
                offer = self._plan_offer(plan, self.coordinator.index.for_month(key), m)
                if offer is None:
                    continue
                try:
                    prices[key] = compute(offer.energy_rate, offer.fixed_charge, annual_kwh, taxes).price_per_kwh
                except (CregScanError, ValueError):
                    continue
        if not ed.series or ed.series[-1].type == "VAST":
            return prices
        plan_prices = dict(prices)
        for o in ed.series:
            try:
                prices[o.month.strftime("%Y-%m")] = compute(
                    o.energy_rate, o.fixed_charge, annual_kwh, taxes
                ).price_per_kwh
            except (CregScanError, ValueError):
                continue
        prices.update(plan_prices)  # het plan gaat voor vanaf zijn ingangsdatum
        return prices

    def _settlement(self):
        res = self._costs()
        if res is None or self._advance() <= 0:
            return None
        self._roll_month()
        now = dt_util.now(BRUSSELS)
        days = calendar.monthrange(now.year, now.month)[1]
        monthly = {**self._months, self._month: self._cost}
        fixed_by_month = None
        if (capacity := self._capacity()) is not None:
            vat = 1 + settings_for(self._energy, {**self._entry.data, **self._entry.options})[1].vat_percent / 100
            supplier = res[1].supplier_fixed_year * vat / 12
            fixed_by_month = {c.month: supplier + c.cost for c in capacity}
        return settle(
            now.date(), self._start(), monthly, res[1], self._advance(), (days - now.day) / days,
            prices=self._month_prices(res[0]), kwh_history=self._kwh_history,
            advance_before=self._advance_plan()[1], advance_since=self._advance_plan()[2],
            fixed_by_month=fixed_by_month,
        )

    @property
    def native_value(self) -> float | None:
        st = self._settlement()
        return st.settlement if st else None

    @property
    def available(self) -> bool:
        return self._settlement() is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        st = self._settlement()
        if st is None:
            return None
        return {
            "bron": self._source,
            "contractjaar_start": st.period_start.isoformat(),
            "contractjaar_einde": st.period_end.isoformat(),
            "voorschot_per_maand": advance_for_month(
                date(dt_util.now(BRUSSELS).year, dt_util.now(BRUSSELS).month, 1), *self._advance_plan()
            ),
            **(
                {"voorschot_vorig": self._advance_plan()[1], "voorschot_vanaf": self._advance_plan()[2].isoformat()}
                if self._advance_plan()[2] and self._advance_plan()[1] > 0
                else {}
            ),
            "afrekening_verwacht": next_settlement(
                dt_util.now(BRUSSELS).date(), self._start(), self._settle_days()
            )[2].isoformat(),
            "voorschotten_betaald_tot_nu": st.advances_paid,
            "voorschotten_contractjaar": st.advances_year,
            "kost_tot_nu_incl_vaste_kosten": st.cost_to_date,
            "saldo_tot_nu": st.balance_to_date,
            "verwachte_jaarkost": st.projected_cost,
            "maanden_gemeten": st.measured_months,
            "maanden_uit_historiek": st.history_months,
            "seizoenspatroon": st.seasonal,
            **({"genegeerde_maanden": self._ignored_months} if self._ignored_months else {}),
            **self._capacity_attributes(),
        }

    def _capacity_attributes(self) -> dict[str, Any]:
        capacity = self._capacity()
        if capacity is None:
            return {}
        key = dt_util.now(BRUSSELS).strftime("%Y-%m")
        current = next((c for c in capacity if c.month == key), None)
        attrs: dict[str, Any] = {
            "piekbron": self._peak_source,
            "vaste_netkosten_contractjaar": round(sum(c.cost for c in capacity), 2),
            "gemeten_maandpieken_kw": dict(sorted(self._peaks.items())[-13:]),
        }
        if current is not None:
            attrs["maandpiek_deze_maand_kw"] = self._peaks.get(key)
            attrs["gemiddelde_maandpiek_kw"] = current.average_kw
            attrs["vaste_netkosten_deze_maand"] = current.cost
        return attrs
