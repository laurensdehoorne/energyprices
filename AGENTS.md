# Richtlijnen voor AI-assistenten

Voor elke AI die deze integratie voor iemand **instelt**, **nakijkt** of **aanpast**. Achtergrond bij elk veld staat in [README.md](README.md).

## Basisregels
1. **Werk vanaf de afrekening en de tariefkaart, niet vanuit je geheugen.** Tarieven, accijnzen en formules wijzigen. Ontbreekt een gegeven, vraag het of laat het voorstel staan en zeg dat het een voorstel is.
2. **Lees eerst de huidige instellingen** en noteer ze, zodat je kunt terugkeren. Wijzig alleen wat niet klopt.
3. **Gebruik de opties van de integratie** (Instellingen → Apparaten & diensten → Energieprijzen → Configureren, of de options flow via de API). Bewerk nooit `.storage`.
4. **Verberg een fout niet met een ander veld.** Verlaag bv. de heffingen niet om een verkeerde energieprijs te compenseren.
5. **Controleer het resultaat met een echte factuur** (zie onder) voor je zegt dat het klopt.
6. **Zet geen persoonlijke gegevens in deze repository**: geen facturen, EAN-codes, klantnummers, adressen of namen, ook niet in tests of issues.

## Wat je nodig hebt
- Laatste afrekening van elektriciteit en/of gas, met de detailpagina's.
- Tariefkaart van het contract: productnaam, maand, vast/variabel, formule en index.
- Datum waarop het contract getekend is **en** waarop de levering begon.
- Huidig voorschot, vorig voorschot en vanaf wanneer het wijzigde.
- Entiteiten in Home Assistant: totaalteller afname, gasteller, maandpiek van de lopende maand.

## Velden invullen

| Veld | Waar het vandaan komt | Let op |
|---|---|---|
| `*_ingangsdatum` | begin van de **levering** (factuur: contractduur of periode) | bepaalt het contractjaar en de jaarafrekening |
| `*_tariefkaart` | maand van de **tariefkaart** waarop getekend is (vaak in de productnaam, bv. «03/26») | alleen vast contract en alleen als die maand verschilt van de start; bepaalt de prijs |
| `*_kwh_per_jaar` | verbruik van 12 volle maanden | niet een factuur van enkele maanden doortrekken: gas zit vooral in de winter |
| `*_net_variabel` | netkosten per kWh | enkel het deel **per kWh**; zie valkuilen |
| `*_net_vast` | vaste netkosten per jaar (databeheer, vaste term, bij elektriciteit ook capaciteitstarief) | per jaar, niet per factuurperiode |
| `*_heffingen` | accijns en bijdragen per kWh | zonder btw |
| `*_btw` | percentage op de factuur | |
| `elektriciteit_maandpiek_kw` | **gemiddelde** maandpiek op de afrekening | niet de hoogste piek |
| `gas_kwh_per_m3` | kWh ÷ m³ op de gasfactuur | de standaard 10,55 klopt niet overal |
| `*_voorschot`, `*_voorschot_vorig`, `*_voorschot_vanaf` | voorschotbedragen op de factuur | **incl.** btw; vul bij een wijziging alle drie in |
| `*_afrekening_dagen` | factuurdatum min einde van de periode | |
| `*_meter` | totaalteller (`total_increasing`), kWh of m³ | geen vermogen (W) en geen dagteller |
| `elektriciteit_piek_meter` | maandpiek van de **lopende** maand, W of kW | geen actueel vermogen |
| `elektriciteit_plan_*`, `elektriciteit_index_sensor` | tariefkaart van een product dat niet in CREG Scan staat | reken €/MWh en cent om naar **EUR/kWh** (20 €/MWh = 0,02); index = spotprijs **excl. btw** |

Alle bedragen zijn **excl. btw**, behalve de voorschotten.

## Valkuilen
- **Getekend in maart, levering vanaf mei:** ingangsdatum = mei, tariefkaart = maart. Alleen de ingangsdatum invullen geeft de prijs van mei.
- **Gemiddelde prijs op de factuur** (totaal ÷ kWh) is niet de prijs per kWh van de sensor: daar zit de vaste kost in. Vergelijk met `energieprijs_excl_btw`.
- **De post «transport en distributie» bevat ook vaste kosten.** Deel ze niet zomaar door het aantal kWh.
- **Maandgemiddelde of gewogen index:** «Belpex-RLP» is gewogen, «Belpex-M» niet altijd. De integratie weegt met het eigen verbruik; dat is een benadering van RLP. Kijk op de tariefkaart welke index geldt.
- **Tussentijdse afrekening:** de sensor *Verwachte jaarafrekening* rekent het hele contractjaar en kent ze niet. Zeg dat erbij.
- **«Kost verbruik deze maand» wordt niet herrekend** na een prijswijziging: wat al geteld is, blijft staan tot de 1e van de volgende maand.
- **Opties worden in één keer opgeslagen.** Stuur via de API dus alle bestaande waarden mee: een weggelaten veld valt terug op de waarde van bij de installatie, of verdwijnt.
- **Sensor niet beschikbaar** is vaak bewust: product stopgezet, of CREG Scan heeft de nieuwe maand nog niet. Zoek de oorzaak, vul geen verzonnen prijs in.

## Controle met een factuur
Neem verbruik en periode van de factuur en reken, met de attributen van *Prijs per kWh*:

```text
vast per jaar = (vaste_kost_leverancier_per_jaar + *_net_vast) × (1 + btw)
verwacht      = kWh × prijs per kWh + vast per jaar × dagen ÷ 365
```

Vergelijk met het factuurbedrag **vóór aftrek van de voorschotten**, incl. btw. Bij een vast contract hoort het verschil klein te zijn (richtwaarde: hoogstens 1 %). Is het groter, controleer dan in deze volgorde:
1. `energieprijs_excl_btw` tegenover de tariefkaart → tariefkaartmaand of product;
2. kWh per m³;
3. vaste netkosten;
4. heffingen (kunnen tijdens de periode gewijzigd zijn) en btw.

Bij een variabel contract verschilt de prijs per maand: reken per maand met `geschiedenis`.

## Bij verlenging of een nieuw contract
- Zelfde product, nieuwe termijn: pas ingangsdatum en tariefkaart allebei aan.
- Ander product: dat kies je bij het toevoegen van de integratie, niet in de opties. Overleg eerst: verwijderen en opnieuw toevoegen wist de instellingen.
- Elk jaar in januari: nieuwe nettarieven en heffingen nakijken.

## Rapporteer aan de gebruiker
Kort: wat was fout, oude en nieuwe waarde, het resultaat van de factuurcontrole en wat nog een schatting is. Herstart Home Assistant alleen met akkoord. Geef cijfers, geen financieel advies.

## Code aanpassen
- `pricing.py`, `cregscan.py`, `presets.py` en `const.py` blijven vrij van Home Assistant-imports.
- Liever `unavailable` dan een fout getal.
- Een nieuw veld vraagt: `const.py`, `config_flow.py`, `strings.json`, `translations/nl.json` en `en.json` (zowel `config` als `options`), README, dit bestand en een test.
- Een leeg nieuw veld mag bestaande installaties niet veranderen.
- Verhoog `version` in `manifest.json` en draai beide testreeksen uit de README.
