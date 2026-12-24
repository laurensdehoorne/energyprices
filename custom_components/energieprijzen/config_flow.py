"""Config flow: gewest + postcode, producten, verbruik en kosten buiten het leverancierstarief.

Voor Vlaanderen (particulier) worden netkosten en heffingen voorgesteld op basis van de
postcode (netbeheerder) en het verbruik; alles blijft aanpasbaar.
"""
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from .const import (
    BRUSSELS,
    CONF_ELEC_ADVANCE,
    CONF_ELEC_ADVANCE_FROM,
    CONF_ELEC_ADVANCE_PREV,
    CONF_ELEC_CARD,
    CONF_ELEC_INDEX_SENSOR,
    CONF_ELEC_KWH,
    CONF_ELEC_METER,
    CONF_ELEC_PLAN_ADDER,
    CONF_ELEC_PLAN_FACTOR,
    CONF_ELEC_PLAN_FEE,
    CONF_ELEC_PLAN_FIXED_KWH,
    CONF_ELEC_PLAN_FIXED_PRICE,
    CONF_ELEC_PLAN_FROM,
    CONF_ELEC_SETTLE_DAYS,
    CONF_GAS_SETTLE_DAYS,
    DEFAULT_SETTLE_DAYS,
    CONF_ELEC_LEVIES,
    CONF_ELEC_NET_FIXED,
    CONF_ELEC_NET_VAR,
    CONF_ELEC_PEAK,
    CONF_ELEC_PEAK_METER,
    CONF_ELEC_PRODUCT,
    CONF_ELEC_START,
    CONF_ELEC_VAT,
    CONF_GAS_ADVANCE,
    CONF_GAS_ADVANCE_FROM,
    CONF_GAS_ADVANCE_PREV,
    CONF_GAS_CARD,
    CONF_GAS_KWH,
    CONF_GAS_KWH_PER_M3,
    CONF_GAS_METER,
    CONF_GAS_LEVIES,
    CONF_GAS_NET_FIXED,
    CONF_GAS_NET_VAR,
    CONF_GAS_PRODUCT,
    CONF_GAS_START,
    CONF_GAS_VAT,
    CONF_POSTCODE,
    CONF_REGION,
    CONF_SEGMENT,
    DEFAULT_ELEC_KWH,
    DEFAULT_ELEC_VAT,
    DEFAULT_GAS_KWH,
    DEFAULT_GAS_KWH_PER_M3,
    DEFAULT_GAS_VAT,
    DEFAULT_REGION,
    DEFAULT_SEGMENT,
    DOMAIN,
    NO_PRODUCT,
    REGIONS,
    SEGMENTS,
)
from .cregscan import CregScanClient, CregScanError, category_for
from .presets import DEFAULT_PEAK_KW, operators_for, preload, suggest, valid_postcode

ELEC_TAX_FIELDS = (CONF_ELEC_NET_VAR, CONF_ELEC_LEVIES, CONF_ELEC_NET_FIXED, CONF_ELEC_VAT)
GAS_TAX_FIELDS = (CONF_GAS_NET_VAR, CONF_GAS_LEVIES, CONF_GAS_NET_FIXED, CONF_GAS_VAT)

# veld -> (standaardwaarde, eenheid)
FIELD_META: dict[str, tuple[float, str]] = {
    CONF_ELEC_KWH: (DEFAULT_ELEC_KWH, "kWh/jaar"),
    CONF_ELEC_PEAK: (DEFAULT_PEAK_KW, "kW"),
    CONF_ELEC_NET_VAR: (0.0, "EUR/kWh"),
    CONF_ELEC_LEVIES: (0.0, "EUR/kWh"),
    CONF_ELEC_NET_FIXED: (0.0, "EUR/jaar"),
    CONF_ELEC_VAT: (DEFAULT_ELEC_VAT, "%"),
    CONF_GAS_KWH: (DEFAULT_GAS_KWH, "kWh/jaar"),
    CONF_GAS_KWH_PER_M3: (DEFAULT_GAS_KWH_PER_M3, "kWh/m³"),
    CONF_GAS_NET_VAR: (0.0, "EUR/kWh"),
    CONF_GAS_LEVIES: (0.0, "EUR/kWh"),
    CONF_GAS_NET_FIXED: (0.0, "EUR/jaar"),
    CONF_GAS_VAT: (DEFAULT_GAS_VAT, "%"),
}


def number_schema(fields: tuple[str, ...], current: dict[str, Any]) -> vol.Schema:
    schema: dict[Any, Any] = {}
    for name in fields:
        default, unit = FIELD_META[name]
        schema[vol.Required(name, default=current.get(name, default))] = selector.NumberSelector(
            selector.NumberSelectorConfig(
                min=0, step="any", mode=selector.NumberSelectorMode.BOX, unit_of_measurement=unit
            )
        )
    return vol.Schema(schema)


def meter_fields(data: dict[str, Any], current: dict[str, Any]) -> dict[Any, Any]:
    """Optionele totaalteller per energiesoort (bv. HomeWizard P1) voor de maandkost."""
    out: dict[Any, Any] = {}
    for product_key, meter_key in ((CONF_ELEC_PRODUCT, CONF_ELEC_METER), (CONF_GAS_PRODUCT, CONF_GAS_METER)):
        if _has(data, product_key):
            suggested = current.get(meter_key)
            key = vol.Optional(meter_key, description={"suggested_value": suggested} if suggested else None)
            out[key] = selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor"))
    if _has(data, CONF_ELEC_PRODUCT):
        # maandpiek van de lopende maand voor het capaciteitstarief (bv. HomeWizard «Peak demand current month»)
        suggested = current.get(CONF_ELEC_PEAK_METER)
        key = vol.Optional(CONF_ELEC_PEAK_METER, description={"suggested_value": suggested} if suggested else None)
        out[key] = selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor", device_class="power"))
    if _has(data, CONF_GAS_PRODUCT):
        out[vol.Required(CONF_GAS_KWH_PER_M3, default=current.get(CONF_GAS_KWH_PER_M3, DEFAULT_GAS_KWH_PER_M3))] = (
            selector.NumberSelector(
                selector.NumberSelectorConfig(min=1, max=20, step="any", mode=selector.NumberSelectorMode.BOX, unit_of_measurement="kWh/m³")
            )
        )
    return out


PLAN_NUMBERS = (
    (CONF_ELEC_PLAN_FIXED_KWH, 0.0, "kWh/jaar"),
    (CONF_ELEC_PLAN_FIXED_PRICE, 0.0, "EUR/kWh"),
    (CONF_ELEC_PLAN_FACTOR, 1.0, None),
    (CONF_ELEC_PLAN_ADDER, 0.0, "EUR/kWh"),
    (CONF_ELEC_PLAN_FEE, 0.0, "EUR/jaar"),
)


def plan_fields(data: dict[str, Any], current: dict[str, Any]) -> dict[Any, Any]:
    """Eigen tariefplan elektriciteit (product dat niet in CREG Scan staat), excl. btw."""
    if not _has(data, CONF_ELEC_PRODUCT):
        return {}
    out: dict[Any, Any] = {}
    start = current.get(CONF_ELEC_PLAN_FROM)
    out[vol.Optional(CONF_ELEC_PLAN_FROM, description={"suggested_value": start} if start else None)] = selector.DateSelector()
    for key, default, unit in PLAN_NUMBERS:
        out[vol.Optional(key, default=current.get(key, default))] = selector.NumberSelector(
            selector.NumberSelectorConfig(
                min=0, step="any", mode=selector.NumberSelectorMode.BOX, **({"unit_of_measurement": unit} if unit else {})
            )
        )
    sensor = current.get(CONF_ELEC_INDEX_SENSOR)
    out[vol.Optional(CONF_ELEC_INDEX_SENSOR, description={"suggested_value": sensor} if sensor else None)] = (
        selector.EntitySelector(selector.EntitySelectorConfig(domain="sensor"))
    )
    return out


def contract_fields(
    data: dict[str, Any], current: dict[str, Any], fixed: set[str] | None = None
) -> dict[Any, Any]:
    """Ingangsdatum (verplicht voor een vast contract), tariefkaart en maandelijks voorschot incl. btw."""
    out: dict[Any, Any] = {}
    for product_key, start_key, card_key, advance_key, prev_key, from_key, days_key in (
        (CONF_ELEC_PRODUCT, CONF_ELEC_START, CONF_ELEC_CARD, CONF_ELEC_ADVANCE, CONF_ELEC_ADVANCE_PREV, CONF_ELEC_ADVANCE_FROM, CONF_ELEC_SETTLE_DAYS),
        (CONF_GAS_PRODUCT, CONF_GAS_START, CONF_GAS_CARD, CONF_GAS_ADVANCE, CONF_GAS_ADVANCE_PREV, CONF_GAS_ADVANCE_FROM, CONF_GAS_SETTLE_DAYS),
    ):
        if not _has(data, product_key):
            continue
        is_fixed = (data[product_key] in fixed) if fixed is not None else (start_key in data)
        start = current.get(start_key)
        if is_fixed:
            key = vol.Required(start_key, default=start) if start else vol.Required(start_key)
        else:
            key = vol.Optional(start_key, description={"suggested_value": start} if start else None)
        out[key] = selector.DateSelector()
        if is_fixed:
            # getekend op een tariefkaart van een andere maand dan de start van de levering
            card = current.get(card_key)
            out[vol.Optional(card_key, description={"suggested_value": card} if card else None)] = selector.DateSelector()
        out[vol.Optional(advance_key, default=current.get(advance_key, 0))] = selector.NumberSelector(
            selector.NumberSelectorConfig(min=0, step="any", mode=selector.NumberSelectorMode.BOX, unit_of_measurement="EUR/maand")
        )
        # voorschot per periode: het vorige bedrag geldt tot de maand waarin het nieuwe ingaat
        out[vol.Optional(prev_key, default=current.get(prev_key, 0))] = selector.NumberSelector(
            selector.NumberSelectorConfig(min=0, step="any", mode=selector.NumberSelectorMode.BOX, unit_of_measurement="EUR/maand")
        )
        from_value = current.get(from_key)
        out[vol.Optional(from_key, description={"suggested_value": from_value} if from_value else None)] = selector.DateSelector()
        # jaarafrekening: zoveel dagen na het einde van het contractjaar
        out[vol.Optional(days_key, default=current.get(days_key, DEFAULT_SETTLE_DAYS))] = selector.NumberSelector(
            selector.NumberSelectorConfig(min=0, max=120, step=1, mode=selector.NumberSelectorMode.BOX, unit_of_measurement="dagen")
        )
    return out


def _has(data: dict[str, Any], product_key: str) -> bool:
    return data.get(product_key, NO_PRODUCT) != NO_PRODUCT


def _tax_fields(data: dict[str, Any]) -> tuple[str, ...]:
    fields: tuple[str, ...] = ()
    if _has(data, CONF_ELEC_PRODUCT):
        fields += ELEC_TAX_FIELDS
    if _has(data, CONF_GAS_PRODUCT):
        fields += GAS_TAX_FIELDS
    return fields


def _consumption_fields(data: dict[str, Any]) -> tuple[str, ...]:
    fields: tuple[str, ...] = ()
    if _has(data, CONF_ELEC_PRODUCT):
        fields += (CONF_ELEC_KWH, CONF_ELEC_PEAK)
    if _has(data, CONF_GAS_PRODUCT):
        fields += (CONF_GAS_KWH,)
    return fields


def _suggestions(data: dict[str, Any]) -> tuple[dict[str, float], list[str]]:
    """Voorgestelde waarden en toelichting voor de gekozen energiesoorten."""
    if data.get(CONF_REGION) != "vlaanderen" or data.get(CONF_SEGMENT) != "resid":
        return {}, ["Geen voorstel beschikbaar voor dit gewest of profiel: vul de bedragen zelf in."]
    today = dt_util.now(BRUSSELS).date()
    postcode = data[CONF_POSTCODE]
    values: dict[str, float] = {}
    notes: list[str] = []
    for energy, product_key, kwh_key, label in (
        ("electricity", CONF_ELEC_PRODUCT, CONF_ELEC_KWH, "Elektriciteit"),
        ("gas", CONF_GAS_PRODUCT, CONF_GAS_KWH, "Gas"),
    ):
        if not _has(data, product_key):
            continue
        sug = suggest(
            energy,
            postcode,
            today,
            float(data[kwh_key]),
            float(data.get(CONF_ELEC_PEAK, DEFAULT_PEAK_KW)),
        )
        if sug is None:
            notes.append(f"{label}: geen voorstel voor deze postcode (netbeheerder onbekend of niet ondersteund).")
            continue
        values.update(sug.values)
        notes.append(f"{label}: {sug.operator}, nettarieven {sug.tariff_year}. " + " ".join(sug.notes))
    return values, notes


class EnergieprijzenConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._fixed: set[str] = set()  # product-sleutels met type VAST

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry):
        return EnergieprijzenOptionsFlow()

    async def _product_options(self, energy: str) -> list[selector.SelectOptionDict]:
        client = CregScanClient(async_get_clientsession(self.hass))
        category = category_for(energy, self._data[CONF_SEGMENT])
        month = await client.current_month()
        offers = await client.market(category, REGIONS[self._data[CONF_REGION]], month)
        seen: dict[str, str] = {}
        for o in offers:
            if o.type == "VAST":
                self._fixed.add(o.key)
            seen.setdefault(o.key, f"{o.provider} — {o.product}")
        options = [
            selector.SelectOptionDict(value=key, label=label)
            for key, label in sorted(seen.items(), key=lambda kv: kv[1].lower())
        ]
        return [selector.SelectOptionDict(value=NO_PRODUCT, label="—")] + options

    async def async_step_user(self, user_input=None):
        errors: dict[str, str] = {}
        await self.hass.async_add_executor_job(preload)  # geen blokkerende read in de event loop
        if user_input is not None:
            postcode = str(user_input[CONF_POSTCODE]).strip()
            if not valid_postcode(postcode):
                errors[CONF_POSTCODE] = "invalid_postcode"
            elif user_input[CONF_REGION] == "vlaanderen" and operators_for(postcode) is None:
                errors[CONF_POSTCODE] = "unknown_postcode"
            else:
                self._data.update({**user_input, CONF_POSTCODE: postcode})
                return await self.async_step_electricity()
        schema = vol.Schema(
            {
                vol.Required(CONF_REGION, default=DEFAULT_REGION): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=list(REGIONS), mode="dropdown", translation_key="region"
                    )
                ),
                vol.Required(CONF_SEGMENT, default=DEFAULT_SEGMENT): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=list(SEGMENTS), mode="dropdown", translation_key="segment"
                    )
                ),
                vol.Required(CONF_POSTCODE): selector.TextSelector(),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def _product_step(self, step_id: str, conf_key: str, energy: str, user_input, next_step):
        if user_input is not None:
            self._data.update(user_input)
            return await next_step()
        try:
            options = await self._product_options(energy)
        except (CregScanError, Exception):  # noqa: BLE001
            return self.async_abort(reason="cannot_connect")
        schema = vol.Schema(
            {
                vol.Required(conf_key, default=NO_PRODUCT): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=options, mode="dropdown")
                )
            }
        )
        return self.async_show_form(step_id=step_id, data_schema=schema)

    async def async_step_electricity(self, user_input=None):
        return await self._product_step(
            "electricity", CONF_ELEC_PRODUCT, "electricity", user_input, self.async_step_gas
        )

    async def async_step_gas(self, user_input=None):
        return await self._product_step(
            "gas", CONF_GAS_PRODUCT, "gas", user_input, self._after_products
        )

    async def _after_products(self):
        if not _consumption_fields(self._data):
            return self.async_abort(reason="no_product")
        return await self.async_step_consumption()

    async def async_step_consumption(self, user_input=None):
        if user_input is not None:
            self._data.update(user_input)
            return await self.async_step_pricing()
        schema = number_schema(_consumption_fields(self._data), {})
        # Een vast contract houdt de prijs van de maand waarin het inging.
        extra: dict[Any, Any] = {**contract_fields(self._data, {}, self._fixed), **meter_fields(self._data, {})}
        return self.async_show_form(
            step_id="consumption", data_schema=schema.extend(extra) if extra else schema
        )

    async def async_step_pricing(self, user_input=None):
        if user_input is not None:
            data = {**self._data, **user_input}
            await self.async_set_unique_id(f"{data[CONF_REGION]}_{data[CONF_SEGMENT]}")
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=f"Energieprijzen {data[CONF_REGION].capitalize()}", data=data
            )
        values, notes = _suggestions(self._data)
        return self.async_show_form(
            step_id="pricing",
            data_schema=number_schema(_tax_fields(self._data), values),
            description_placeholders={"suggestie": "\n".join(notes)},
        )


class EnergieprijzenOptionsFlow(config_entries.OptionsFlow):
    """Verbruik, netkosten, heffingen en btw achteraf aanpassen."""

    async def async_step_init(self, user_input=None):
        entry = self.config_entry
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        current = {**entry.data, **entry.options}
        fields: tuple[str, ...] = ()
        if _has(entry.data, CONF_ELEC_PRODUCT):
            fields += (CONF_ELEC_KWH, CONF_ELEC_PEAK) + ELEC_TAX_FIELDS
        if _has(entry.data, CONF_GAS_PRODUCT):
            fields += (CONF_GAS_KWH,) + GAS_TAX_FIELDS
        schema = number_schema(fields, current)
        extra: dict[Any, Any] = {
            **contract_fields(entry.data, current), **meter_fields(entry.data, current), **plan_fields(entry.data, current)
        }
        return self.async_show_form(
            step_id="init", data_schema=schema.extend(extra) if extra else schema
        )
