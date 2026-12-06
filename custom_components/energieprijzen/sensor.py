"""Sensoren: prijs per kWh en geschatte maandkost, voor elektriciteit en gas."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import SensorEntity, SensorEntityDescription, SensorStateClass
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import EnergieprijzenConfigEntry
from .const import CONF_ELEC_START, CONF_GAS_START, DOMAIN, SOURCE_URL
from .coordinator import EnergieprijzenCoordinator, EnergyData
from datetime import date

from .cregscan import CregScanError, Offer, market_stats, pick_offer
from .pricing import Costs, compute, settings_for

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

ICONS = {"electricity": "mdi:flash", "gas": "mdi:fire"}


async def async_setup_entry(
    hass: HomeAssistant, entry: EnergieprijzenConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        EnergieprijzenSensor(coordinator, entry, energy, desc)
        for energy in coordinator.products
        for desc in DESCRIPTIONS
    )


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

    def _offer(self, ed: EnergyData) -> Offer | None:
        """Vast contract: de prijs van de ingangsmaand; anders de laatste maand."""
        if ed.series[-1].type == "VAST" and (start := self._start()):
            return pick_offer(ed.series, start)
        return ed.series[-1]

    def _energy_data(self) -> EnergyData | None:
        if not self.coordinator.last_update_success or not self.coordinator.data:
            return None
        ed = self.coordinator.data.energies.get(self._energy)
        if ed is None or not ed.series:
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
        if latest.type == "VAST":
            attrs["ingangsdatum"] = self._start().isoformat() if self._start() else None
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
        return attrs
