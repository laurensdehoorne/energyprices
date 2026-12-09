"""Config flow + sensoren in een echte Home Assistant-testomgeving (CREG Scan nagebootst).

Draaien:
    uv run --python 3.13 --with pytest-homeassistant-custom-component python -m pytest -q \
        -o asyncio_mode=auto -p no:cacheprovider tests_ha
"""
import json
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pytest
from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er

from custom_components.energieprijzen.cregscan import monthly_series, parse_hits
from custom_components.energieprijzen.const import DOMAIN

FIX = Path(__file__).parent.parent / "tests" / "fixtures"


def load(name):
    return json.loads((FIX / name).read_text("utf-8"))


class FakeClient:
    def __init__(self, session):
        pass

    async def current_month(self):
        return date(2026, 11, 1)

    async def market(self, category, region_code, month):
        name = "market_elek_vl.json" if category.startswith("elek") else "market_gas_vl.json"
        return parse_hits(load(name))

    async def history(self, category, region_code, provider, product):
        assert category == "elek_afn_resid"
        return monthly_series(parse_hits(load("history_ecopower_elek.json")))


@pytest.fixture(autouse=True)
def _enable(enable_custom_integrations):
    yield


async def _start(hass):
    return await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})


async def test_volledige_flow_met_postcode_en_voorstellen(hass):
    with patch("custom_components.energieprijzen.config_flow.CregScanClient", FakeClient), patch(
        "custom_components.energieprijzen.coordinator.CregScanClient", FakeClient
    ), patch("custom_components.energieprijzen.config_flow.dt_util.now") as now:
        now.return_value = __import__("datetime").datetime(2026, 12, 6)
        r = await _start(hass)
        assert r["step_id"] == "user"

        # ongeldige en onbekende postcode
        r = await hass.config_entries.flow.async_configure(
            r["flow_id"], {"region": "vlaanderen", "segment": "resid", "postcode": "85"}
        )
        assert r["errors"] == {"postcode": "invalid_postcode"}
        r = await hass.config_entries.flow.async_configure(
            r["flow_id"], {"region": "vlaanderen", "segment": "resid", "postcode": "1000"}
        )
        assert r["errors"] == {"postcode": "unknown_postcode"}

        r = await hass.config_entries.flow.async_configure(
            r["flow_id"], {"region": "vlaanderen", "segment": "resid", "postcode": "8500"}
        )
        assert r["step_id"] == "electricity"
        options = [o["value"] for o in r["data_schema"].schema["elektriciteit_product"].config["options"]]
        assert "ECOPOWER|GROENE BURGERSTROOM (onbep. duur, variabel)" in options
        r = await hass.config_entries.flow.async_configure(
            r["flow_id"],
            {"elektriciteit_product": "ECOPOWER|GROENE BURGERSTROOM (onbep. duur, variabel)"},
        )
        assert r["step_id"] == "gas"
        r = await hass.config_entries.flow.async_configure(r["flow_id"], {"gas_product": "geen"})
        assert r["step_id"] == "consumption"
        r = await hass.config_entries.flow.async_configure(
            r["flow_id"], {"elektriciteit_kwh_per_jaar": 3500, "elektriciteit_maandpiek_kw": 4}
        )
        assert r["step_id"] == "pricing"
        assert "Fluvius West" in r["description_placeholders"]["suggestie"]
        defaults = {str(k): k.default() for k in r["data_schema"].schema}
        assert defaults["elektriciteit_net_variabel"] == pytest.approx(0.0631937)  # 2026
        assert defaults["elektriciteit_net_vast"] == pytest.approx(17.85 + 57.099573 * 4, abs=0.01)
        assert defaults["elektriciteit_btw"] == 6.0
        assert defaults["elektriciteit_heffingen"] == pytest.approx((4.22 + 1.1 + 0.392) / 100)  # nov 2026

        r = await hass.config_entries.flow.async_configure(r["flow_id"], defaults)
        assert r["type"] == FlowResultType.CREATE_ENTRY
        assert r["data"]["postcode"] == "8500"
        await hass.async_block_till_done()

        reg = er.async_get(hass)
        ids = {e.unique_id: e.entity_id for e in reg.entities.values() if e.platform == DOMAIN}
        assert set(ids) == {"vlaanderen_resid_electricity_prijs", "vlaanderen_resid_electricity_maandkost"}
        prijs = hass.states.get(ids["vlaanderen_resid_electricity_prijs"])
        maand = hass.states.get(ids["vlaanderen_resid_electricity_maandkost"])
        # energie 0,19 + net 0,0631937 + heffingen 0,0643261, + 6% btw
        assert float(prijs.state) == pytest.approx((0.19 + 0.0631937 + 0.05712) * 1.06, abs=1e-4)
        assert float(maand.state) > 50
        assert prijs.attributes["leverancier"] == "ECOPOWER"
        assert len(prijs.attributes["geschiedenis"]) == 30


async def test_zonder_product_wordt_afgebroken(hass):
    with patch("custom_components.energieprijzen.config_flow.CregScanClient", FakeClient):
        r = await _start(hass)
        r = await hass.config_entries.flow.async_configure(
            r["flow_id"], {"region": "vlaanderen", "segment": "resid", "postcode": "8500"}
        )
        r = await hass.config_entries.flow.async_configure(r["flow_id"], {"elektriciteit_product": "geen"})
        r = await hass.config_entries.flow.async_configure(r["flow_id"], {"gas_product": "geen"})
        assert r["type"] == FlowResultType.ABORT and r["reason"] == "no_product"


GAS_KEY = "ENERGIE.BE|GAS VAST ONLINE (1 jaar, vast)"


class FixedGasClient(FakeClient):
    async def market(self, category, region_code, month):
        from custom_components.energieprijzen.cregscan import Offer

        return [Offer("gas_resid", "ENERGIE.BE", "GAS VAST ONLINE (1 jaar, vast)", 1, "VAST",
                      date(2026, 11, 1), date(2026, 11, 1), 1719.0, 33.02)]

    async def history(self, category, region_code, provider, product):
        from custom_components.energieprijzen.cregscan import Offer

        return [
            Offer(category, provider, product, i, "VAST", date(2026, m, 1), date(2026, m, 1), cost, 33.02)
            for i, (m, cost) in enumerate([(3, 769.0), (5, 1021.0), (11, 1719.0)])
        ]


async def test_vast_gascontract_met_ingangsdatum(hass):
    with patch("custom_components.energieprijzen.config_flow.CregScanClient", FixedGasClient), patch(
        "custom_components.energieprijzen.coordinator.CregScanClient", FixedGasClient
    ), patch("custom_components.energieprijzen.config_flow.dt_util.now") as now:
        now.return_value = __import__("datetime").datetime(2026, 12, 6)
        r = await _start(hass)
        r = await hass.config_entries.flow.async_configure(
            r["flow_id"], {"region": "vlaanderen", "segment": "resid", "postcode": "8500"}
        )
        r = await hass.config_entries.flow.async_configure(r["flow_id"], {"elektriciteit_product": "geen"})
        options = [o["value"] for o in r["data_schema"].schema["gas_product"].config["options"]]
        assert GAS_KEY in options  # vaste contracten staan nu in de lijst
        r = await hass.config_entries.flow.async_configure(r["flow_id"], {"gas_product": GAS_KEY})
        assert r["step_id"] == "consumption"
        assert "gas_ingangsdatum" in {str(k) for k in r["data_schema"].schema}
        r = await hass.config_entries.flow.async_configure(
            r["flow_id"], {"gas_kwh_per_jaar": 17000, "gas_ingangsdatum": "2026-05-12"}
        )
        defaults = {str(k): k.default() for k in r["data_schema"].schema}
        r = await hass.config_entries.flow.async_configure(r["flow_id"], defaults)
        assert r["type"] == FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()

        reg = er.async_get(hass)
        ids = {e.unique_id: e.entity_id for e in reg.entities.values() if e.platform == DOMAIN}
        prijs = hass.states.get(ids["vlaanderen_resid_gas_prijs"])
        # prijs van mei 2026: (1021 - 33,02) / 17000 = 0,05812 EUR/kWh, niet die van november
        assert prijs.attributes["energieprijs_excl_btw"] == pytest.approx(0.05812, abs=1e-5)
        assert prijs.attributes["ingangsdatum"] == "2026-05-12"


async def test_maandkost_uit_gasmeter(hass):
    hass.states.async_set("sensor.p1_gas", "100.0", {"unit_of_measurement": "m³"})
    with patch("custom_components.energieprijzen.config_flow.CregScanClient", FixedGasClient), patch(
        "custom_components.energieprijzen.coordinator.CregScanClient", FixedGasClient
    ), patch("custom_components.energieprijzen.config_flow.dt_util.now") as now:
        now.return_value = __import__("datetime").datetime(2026, 12, 6)
        r = await _start(hass)
        r = await hass.config_entries.flow.async_configure(
            r["flow_id"], {"region": "vlaanderen", "segment": "resid", "postcode": "8500"}
        )
        r = await hass.config_entries.flow.async_configure(r["flow_id"], {"elektriciteit_product": "geen"})
        r = await hass.config_entries.flow.async_configure(r["flow_id"], {"gas_product": GAS_KEY})
        r = await hass.config_entries.flow.async_configure(
            r["flow_id"],
            {"gas_kwh_per_jaar": 17000, "gas_ingangsdatum": "2026-05-12",
             "gas_meter": "sensor.p1_gas", "gas_kwh_per_m3": 10.0, "gas_voorschot": 120.0},
        )
        defaults = {str(k): k.default() for k in r["data_schema"].schema}
        r = await hass.config_entries.flow.async_configure(r["flow_id"], defaults)
        await hass.async_block_till_done()

    reg = er.async_get(hass)
    ids = {e.unique_id: e.entity_id for e in reg.entities.values() if e.platform == DOMAIN}
    cost_id = ids["vlaanderen_resid_gas_verbruikskost_maand"]
    price = float(hass.states.get(ids["vlaanderen_resid_gas_prijs"]).state)
    assert float(hass.states.get(cost_id).state) == 0.0  # eerste stand: niets boeken

    hass.states.async_set("sensor.p1_gas", "102.5", {"unit_of_measurement": "m³"})
    await hass.async_block_till_done()
    assert float(hass.states.get(cost_id).state) == pytest.approx(2.5 * 10.0 * price, abs=0.01)

    hass.states.async_set("sensor.p1_gas", "unavailable", {"unit_of_measurement": "m³"})
    hass.states.async_set("sensor.p1_gas", "103.5", {"unit_of_measurement": "m³"})
    await hass.async_block_till_done()
    assert float(hass.states.get(cost_id).state) == pytest.approx(3.5 * 10.0 * price, abs=0.01)
    attrs = hass.states.get(cost_id).attributes
    assert "vaste_kosten_per_maand" in attrs and attrs["voorschot_per_maand"] == 120.0
    assert attrs["ingangsdatum"] == "2026-05-12"
    assert attrs["verschil_met_voorschot_tot_nu"] == pytest.approx(120.0 - attrs["kost_tot_nu_incl_vaste_kosten"], abs=0.01)


async def test_jaarafrekening_gebruikt_historiek(hass):
    hass.states.async_set("sensor.p1_gas", "100.0", {"unit_of_measurement": "m³"})
    # 100 kWh per maand voor elke maand rond nu: het voorbije jaar is dus volledig bekend
    history = {f"{y}-{m:02d}": 100.0 for y in (2025, 2026, 2027) for m in range(1, 13)}

    async def fake_history(self):
        return history

    with patch("custom_components.energieprijzen.config_flow.CregScanClient", FixedGasClient), patch(
        "custom_components.energieprijzen.coordinator.CregScanClient", FixedGasClient
    ), patch("custom_components.energieprijzen.config_flow.dt_util.now") as now, patch(
        "custom_components.energieprijzen.sensor.YearSettlementSensor._fetch_kwh_history", fake_history
    ):
        now.return_value = __import__("datetime").datetime(2026, 12, 6)
        r = await _start(hass)
        r = await hass.config_entries.flow.async_configure(
            r["flow_id"], {"region": "vlaanderen", "segment": "resid", "postcode": "8500"}
        )
        r = await hass.config_entries.flow.async_configure(r["flow_id"], {"elektriciteit_product": "geen"})
        r = await hass.config_entries.flow.async_configure(r["flow_id"], {"gas_product": GAS_KEY})
        r = await hass.config_entries.flow.async_configure(
            r["flow_id"],
            {"gas_kwh_per_jaar": 17000, "gas_ingangsdatum": "2026-05-12",
             "gas_meter": "sensor.p1_gas", "gas_kwh_per_m3": 10.0, "gas_voorschot": 120.0},
        )
        defaults = {str(k): k.default() for k in r["data_schema"].schema}
        r = await hass.config_entries.flow.async_configure(r["flow_id"], defaults)
        await hass.async_block_till_done()

    reg = er.async_get(hass)
    ids = {e.unique_id: e.entity_id for e in reg.entities.values() if e.platform == DOMAIN}
    st = hass.states.get(ids["vlaanderen_resid_gas_jaarafrekening"])
    assert st.attributes["seizoenspatroon"] is True
    assert isinstance(st.attributes["maanden_uit_historiek"], int)
    # 12 x 100 kWh i.p.v. 17.000 kWh: de verwachte jaarkost ligt ver onder de vlakke schatting
    assert st.attributes["verwachte_jaarkost"] < 0.5 * 17000 * float(hass.states.get(ids["vlaanderen_resid_gas_prijs"]).state)


async def test_historiek_wordt_opnieuw_geprobeerd_zodra_de_teller_er_is(hass):
    """Bij een herstart bestaat de teller nog niet: de historiek mag dan niet voorgoed leeg blijven."""
    calls = []
    history = {f"{y}-{m:02d}": 100.0 for y in (2025, 2026, 2027) for m in range(1, 13)}

    async def fake_history(self):
        calls.append(1)
        return history if hass.states.get("sensor.p1_gas") else None

    with patch("custom_components.energieprijzen.config_flow.CregScanClient", FixedGasClient), patch(
        "custom_components.energieprijzen.coordinator.CregScanClient", FixedGasClient
    ), patch("custom_components.energieprijzen.config_flow.dt_util.now") as now, patch(
        "custom_components.energieprijzen.sensor.YearSettlementSensor._fetch_kwh_history", fake_history
    ):
        now.return_value = __import__("datetime").datetime(2026, 12, 6)
        r = await _start(hass)
        r = await hass.config_entries.flow.async_configure(
            r["flow_id"], {"region": "vlaanderen", "segment": "resid", "postcode": "8500"}
        )
        r = await hass.config_entries.flow.async_configure(r["flow_id"], {"elektriciteit_product": "geen"})
        r = await hass.config_entries.flow.async_configure(r["flow_id"], {"gas_product": GAS_KEY})
        r = await hass.config_entries.flow.async_configure(
            r["flow_id"],
            {"gas_kwh_per_jaar": 17000, "gas_ingangsdatum": "2026-05-12",
             "gas_meter": "sensor.p1_gas", "gas_kwh_per_m3": 10.0, "gas_voorschot": 120.0},
        )
        defaults = {str(k): k.default() for k in r["data_schema"].schema}
        r = await hass.config_entries.flow.async_configure(r["flow_id"], defaults)
        await hass.async_block_till_done()

        reg = er.async_get(hass)
        ids = {e.unique_id: e.entity_id for e in reg.entities.values() if e.platform == DOMAIN}
        settle_id = ids["vlaanderen_resid_gas_jaarafrekening"]
        assert not hass.states.get(settle_id) or hass.states.get(settle_id).attributes.get("seizoenspatroon") in (None, False)
        # de teller verschijnt pas nu: de historiek wordt alsnog opgehaald
        hass.states.async_set("sensor.p1_gas", "100.0", {"unit_of_measurement": "m³"})
        await hass.async_block_till_done()
        assert hass.states.get(settle_id).attributes["seizoenspatroon"] is True
    # het huidige voorschot staat ook als eigen sensor op de apparaatpagina
    assert float(hass.states.get(ids["vlaanderen_resid_gas_voorschot"]).state) == 120.0
