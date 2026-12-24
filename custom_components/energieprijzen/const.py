"""Constanten voor Energieprijzen."""
from zoneinfo import ZoneInfo

DOMAIN = "energieprijzen"
TIMEZONE = "Europe/Brussels"
BRUSSELS = ZoneInfo(TIMEZONE)

# CREG Scan (https://www.cregscan.be) laadt zijn gegevens uit deze interne,
# niet-gedocumenteerde API. De sleutel hieronder levert de site zelf aan elke
# bezoeker mee in zijn JavaScript; hij is niet voor ons uitgegeven. Verandert de
# site, dan kan dit zonder verwittiging breken: de sensoren worden dan
# onbeschikbaar (nooit een fout getal).
API_URL = "https://www.creg.be/cregscan-api/elastic"
CURRENT_MONTH_URL = "https://www.creg.be/nl/cregscan-api/elastic/current-month/creg"
API_AUTH = "Basic Y3JlZy1iZS1kODp4MEIzdDVicHlvbmlHNzhQRkxKdg=="
SOURCE_URL = "https://www.cregscan.be/nl/cheapest_products/elek_afn/resid/VL"

CONF_REGION = "region"
CONF_SEGMENT = "segment"
CONF_POSTCODE = "postcode"
CONF_ELEC_PRODUCT = "elektriciteit_product"
CONF_GAS_PRODUCT = "gas_product"
CONF_ELEC_KWH = "elektriciteit_kwh_per_jaar"
CONF_ELEC_PEAK = "elektriciteit_maandpiek_kw"
CONF_GAS_KWH = "gas_kwh_per_jaar"
CONF_ELEC_START = "elektriciteit_ingangsdatum"  # alleen voor vaste contracten
CONF_GAS_START = "gas_ingangsdatum"
# optioneel, vast contract: maand van de tariefkaart waarop je tekende, als die verschilt
# van de maand waarin de levering begon (leeg = ingangsdatum)
CONF_ELEC_CARD = "elektriciteit_tariefkaart"
CONF_GAS_CARD = "gas_tariefkaart"
CONF_ELEC_METER = "elektriciteit_meter"  # optioneel: totaalteller in kWh (bv. HomeWizard P1)
CONF_GAS_METER = "gas_meter"  # optioneel: totaalteller in m3 of kWh
# optioneel: maandpiek van de lopende maand (W of kW, bv. HomeWizard P1 «Peak demand current month»)
CONF_ELEC_PEAK_METER = "elektriciteit_piek_meter"
# Eigen tariefplan elektriciteit (product dat niet in CREG Scan staat), vanaf een datum:
# eerste N kWh per kalenderjaar aan een vaste prijs, de rest aan factor × index + opslag.
# Alle bedragen excl. btw; de index (EUR/kWh) komt uit een spotprijssensor (bv. Nord Pool).
CONF_ELEC_PLAN_FROM = "elektriciteit_plan_vanaf"
CONF_ELEC_PLAN_FIXED_KWH = "elektriciteit_plan_vast_kwh"
CONF_ELEC_PLAN_FIXED_PRICE = "elektriciteit_plan_vaste_prijs"
CONF_ELEC_PLAN_FACTOR = "elektriciteit_plan_factor"
CONF_ELEC_PLAN_ADDER = "elektriciteit_plan_opslag"
CONF_ELEC_PLAN_FEE = "elektriciteit_plan_vergoeding"
CONF_ELEC_INDEX_SENSOR = "elektriciteit_index_sensor"
CONF_GAS_KWH_PER_M3 = "gas_kwh_per_m3"
CONF_ELEC_ADVANCE = "elektriciteit_voorschot"  # EUR/maand incl. btw
CONF_GAS_ADVANCE = "gas_voorschot"
# Voorschot per periode: het vorige bedrag geldt tot (niet incl.) de maand van `vanaf`
CONF_ELEC_ADVANCE_PREV = "elektriciteit_voorschot_vorig"
CONF_ELEC_ADVANCE_FROM = "elektriciteit_voorschot_vanaf"
CONF_GAS_ADVANCE_PREV = "gas_voorschot_vorig"
CONF_GAS_ADVANCE_FROM = "gas_voorschot_vanaf"
# dagen tussen het einde van het contractjaar en de jaarafrekening (factuurdatum)
CONF_ELEC_SETTLE_DAYS = "elektriciteit_afrekening_dagen"
CONF_GAS_SETTLE_DAYS = "gas_afrekening_dagen"
DEFAULT_SETTLE_DAYS = 16  # afrekening EnergyVision: periode tot 30/11, factuur 16/12
PAYMENT_DAYS = 15  # betaaltermijn van een factuur
CONF_ELEC_NET_VAR = "elektriciteit_net_variabel"
CONF_ELEC_LEVIES = "elektriciteit_heffingen"
CONF_ELEC_NET_FIXED = "elektriciteit_net_vast"
CONF_ELEC_VAT = "elektriciteit_btw"
CONF_GAS_NET_VAR = "gas_net_variabel"
CONF_GAS_LEVIES = "gas_heffingen"
CONF_GAS_NET_FIXED = "gas_net_vast"
CONF_GAS_VAT = "gas_btw"

NO_PRODUCT = "geen"
DEFAULT_REGION = "vlaanderen"
DEFAULT_SEGMENT = "resid"
# gewest -> code in de CREG Scan-index
REGIONS = {"vlaanderen": "VL", "brussel": "BXL", "wallonie": "WA"}
# particulier / kmo-zelfstandige
SEGMENTS = ("resid", "prof")

# Standaardverbruik waarop CREG Scan de jaarkost berekent (kWh per jaar).
REFERENCE_KWH = {
    "elek_afn_resid": 3500,
    "gas_resid": 17000,
    "elek_afn_prof": 50000,
    "gas_prof": 100000,
}

# Beginwaarden; vul je eigen cijfers in vanuit je factuur / de tarieven van je
# netbeheerder. Netkosten en heffingen staan op 0 omdat ze per netbeheerder en
# per jaar verschillen.
DEFAULT_ELEC_KWH = 3500
DEFAULT_GAS_KWH = 17000
DEFAULT_ELEC_VAT = 6.0
DEFAULT_GAS_VAT = 6.0
DEFAULT_GAS_KWH_PER_M3 = 10.55  # omrekening m3 -> kWh; zie je factuur
