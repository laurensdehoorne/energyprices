"""Energieprijzen: variabele tarieven van Belgische leveranciers (CREG Scan) volgen."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import CONF_ELEC_PRODUCT, CONF_GAS_PRODUCT, NO_PRODUCT
from .coordinator import STORAGE_VERSION, EnergieprijzenCoordinator, storage_key

PLATFORMS = ["sensor"]

type EnergieprijzenConfigEntry = ConfigEntry[EnergieprijzenCoordinator]


def selected_products(entry: ConfigEntry) -> dict[str, str]:
    """{'electricity': sleutel, 'gas': sleutel} voor de energiesoorten die gekozen zijn."""
    products = {}
    if (key := entry.data.get(CONF_ELEC_PRODUCT, NO_PRODUCT)) != NO_PRODUCT:
        products["electricity"] = key
    if (key := entry.data.get(CONF_GAS_PRODUCT, NO_PRODUCT)) != NO_PRODUCT:
        products["gas"] = key
    return products


async def async_setup_entry(hass: HomeAssistant, entry: EnergieprijzenConfigEntry) -> bool:
    coordinator = EnergieprijzenCoordinator(hass, entry, selected_products(entry))
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # Gewijzigde opties (verbruik, netkosten, btw) → opnieuw laden.
    entry.async_on_unload(entry.add_update_listener(_options_updated))
    return True


async def _options_updated(hass: HomeAssistant, entry: EnergieprijzenConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: EnergieprijzenConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: EnergieprijzenConfigEntry) -> None:
    """Bewaarde gegevens opruimen als de integratie verwijderd wordt."""
    await Store(hass, STORAGE_VERSION, storage_key(entry)).async_remove()
