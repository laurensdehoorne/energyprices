"""Bouwt de gegevensbestanden in custom_components/energieprijzen/data/.

Bronnen (beide officieel, jaarlijks te vernieuwen):
- Vlaamse Nutsregulator: `Distributienettarieven elektriciteit/aardgas <jaar>.xlsx`
  (https://www.vlaamsenutsregulator.be/elektriciteit-en-aardgas/nettarieven/hoeveel-bedragen-de-distributienettarieven)
- Fluvius open data: dataset `1_23-dnb-per-gemeente-en-per-sector` (JSON-export)
  (https://fluvius.opendatasoft.com/api/v2/catalog/datasets/1_23-dnb-per-gemeente-en-per-sector/exports/json)

Gebruik (dev-only, vereist openpyxl):
    uv run --with openpyxl python scripts/build_network_data.py <map met xlsx> <dnb.json>

De xlsx-bestanden heten `Distributienettarieven_elektriciteit_<jaar>.xlsx` en
`Distributienettarieven_aardgas_<jaar>.xlsx`.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import openpyxl

OUT = Path(__file__).parent.parent / "custom_components" / "energieprijzen" / "data"
DNBS = [
    "Fluvius Antwerpen",
    "Fluvius Halle-Vilvoorde",
    "Fluvius Imewo",
    "Fluvius Kempen",
    "Fluvius Limburg",
    "Fluvius Midden-Vlaanderen",
    "Fluvius West",
    "Fluvius Zenne-Dijle",
]


def norm(value) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def label_of(row) -> str:
    """Eerste niet-lege tekstcel van de rij (de kolom van het label verschilt per jaar)."""
    return next((norm(c) for c in row if isinstance(c, str) and norm(c)), "")


def numbers(row) -> list[float]:
    return [float(c) for c in row if isinstance(c, (int, float))]


def parse_electricity(path: Path) -> dict:
    """Eerste blok van het overzicht: 'Exclusief btw | Digitale meter'."""
    ws = openpyxl.load_workbook(path, data_only=True).worksheets[0]
    rows = [[c for c in r] for r in ws.iter_rows(values_only=True)]
    start = next(i for i, r in enumerate(rows) if label_of(r).startswith("Exclusief btw"))
    block = {}
    for r in rows[start + 1 : start + 8]:
        label = label_of(r)
        vals = numbers(r)
        if len(vals) != len(DNBS):
            continue
        if label.startswith("Capaciteitstarief") and "capaciteit" not in block:
            block["capaciteit"] = vals
        elif label == "Totaal kWh-tarief":
            block["kwh"] = vals
        elif label.startswith("Tarief databeheer"):
            block["databeheer"] = vals
    missing = {"capaciteit", "kwh", "databeheer"} - set(block)
    if missing:
        raise SystemExit(f"{path.name}: rijen ontbreken: {missing}")
    return {
        dnb: {
            "capaciteit_eur_kw_jaar": round(block["capaciteit"][i], 6),
            "kwh_eur_mwh": round(block["kwh"][i], 5),
            "databeheer_eur_jaar": round(block["databeheer"][i], 2),
        }
        for i, dnb in enumerate(DNBS)
    }


def parse_gas(path: Path) -> dict:
    """Eerste blok (excl. btw): per netbeheerder 3 klassen (vaste term + proportioneel) + databeheer."""
    ws = openpyxl.load_workbook(path, data_only=True).worksheets[0]
    rows = [[c for c in r] for r in ws.iter_rows(values_only=True)]
    start = next(i for i, r in enumerate(rows) if label_of(r).startswith("Exclusief btw"))
    out = {}
    for r in rows[start + 1 :]:
        label = label_of(r)
        if label.startswith("Inclusief"):
            break
        if label in DNBS:
            v = numbers(r)
            if len(v) != 7:
                raise SystemExit(f"{path.name}: {label} heeft {len(v)} waarden, verwacht 7")
            out[label] = {
                "klassen": [
                    {"max_kwh": 5000, "vast_eur_jaar": round(v[0], 2), "prop_eur_mwh": round(v[1], 5)},
                    {"max_kwh": 150000, "vast_eur_jaar": round(v[2], 2), "prop_eur_mwh": round(v[3], 5)},
                    {"max_kwh": 1000000, "vast_eur_jaar": round(v[4], 2), "prop_eur_mwh": round(v[5], 5)},
                ],
                "databeheer_eur_jaar": round(v[6], 2),
            }
    if set(out) != set(DNBS):
        raise SystemExit(f"{path.name}: netbeheerders {set(DNBS) - set(out)} ontbreken")
    return out


def build_postcodes(dnb_json: Path) -> dict:
    """postcode -> netbeheerder voor elektriciteit en gas; dubbelzinnig of onbekend -> null."""
    rows = json.loads(dnb_json.read_text("utf-8"))
    seen: dict[str, dict[str, set]] = {}
    for r in rows:
        entry = seen.setdefault(str(r["code"]), {"elektriciteit": set(), "gas": set()})
        entry["elektriciteit"].add(r.get("dnbelectricity"))
        entry["gas"].add(r.get("dnbgas"))
    out = {}
    for code, sets in sorted(seen.items()):
        res = {}
        for energy, names in sets.items():
            # alleen Fluvius-netten hebben tarieven in onze gegevens
            res[energy] = next(iter(names)) if len(names) == 1 and next(iter(names)) in DNBS else None
        out[code] = res
    return out


def main(xlsx_dir: Path, dnb_json: Path) -> None:
    OUT.mkdir(exist_ok=True)
    tariffs = {}
    for path in sorted(xlsx_dir.glob("Distributienettarieven_elektriciteit_*.xlsx")):
        year = path.stem.rsplit("_", 1)[1]
        gas_path = xlsx_dir / f"Distributienettarieven_aardgas_{year}.xlsx"
        elec, gas = parse_electricity(path), parse_gas(gas_path)
        tariffs[year] = {
            dnb: {"elektriciteit": elec[dnb], "gas": gas[dnb]} for dnb in DNBS
        }
    (OUT / "network_tariffs.json").write_text(
        json.dumps(tariffs, ensure_ascii=False, indent=1, sort_keys=True) + "\n", "utf-8"
    )
    postcodes = build_postcodes(dnb_json)
    (OUT / "postcodes.json").write_text(
        json.dumps(postcodes, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n", "utf-8"
    )
    print("jaren:", sorted(tariffs), "| postcodes:", len(postcodes))


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
