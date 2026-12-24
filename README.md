# Energieprijzen (Home Assistant)

Volgt de **variabele (en dynamische) tarieven van Belgische energieleveranciers** voor elektriciteit en aardgas, rekent **netkosten, heffingen en btw** erbij en geeft de **prijs per kWh** en de **geschatte maandkost**. Gebaseerd op de opzet van [ha-creg-tarief](https://github.com/laurensdehoorne/ha-creg-tarief).

## Waar komen de cijfers vandaan?
Van [CREG Scan](https://www.cregscan.be): de CREG verzamelt maandelijks de tariefkaarten van alle leveranciers, voor Vlaanderen, Brussel en Wallonië, met historiek per product.

- CREG Scan geeft per product de **jaarkost in EUR voor het standaardverbruik** (particulier: 3.500 kWh elektriciteit, 17.000 kWh aardgas; kmo: 50.000 / 100.000 kWh), **incl. vaste kost, excl. btw, netkosten en taksen**.
- Daaruit leidt de integratie de **energieprijs per kWh** af: `(jaarkost − vaste kost) ÷ standaardverbruik`. Controleer die waarde eens tegen je eigen contract.
- CREG Scan laadt zijn gegevens uit een **niet-gedocumenteerde interne API** met de sleutel die de site zelf aan elke bezoeker meegeeft. Die kan zonder verwittiging wijzigen. De integratie faalt dan luid: de sensoren worden **niet beschikbaar**, nooit een fout getal.
- CREG Scan wordt maandelijks bijgewerkt (de maand van het aanbod staat in het attribuut `maand`). Is een product stopgezet of ontbreekt de nieuwste maand, dan wordt de sensor niet beschikbaar.

## Netkosten, heffingen en btw: voorgesteld op basis van je postcode
Die staan niet in CREG Scan. Bij het instellen vraag je naar je **postcode** en je verbruik; voor **Vlaanderen (particulier, digitale meter)** wordt dan voorgesteld, alle bedragen **excl. btw** en aanpasbaar:

| Veld | Voorstel komt van |
|---|---|
| Netkosten per kWh | distributie + transmissie van je netbeheerder (Fluvius-regio via postcode), **Vlaamse Nutsregulator** |
| Vaste netkosten per jaar | databeheer + **capaciteitstarief × je gemiddelde maandpiek (kW)**, zelfde bron. Standaard 2,5 kW; vul de maandpiek van je afrekening in. Voor gas: vaste term van je verbruiksklasse + databeheer |
| Variabele netkosten gas | distributie van je klasse + transportkosten (0,156 c/kWh, controle: tariefkaart Energie.be mei 2026) |
| Heffingen per kWh | federale bijzondere accijns **op de datum van vandaag** (geen verbruiksschijven voor elektriciteit; voor gas twee schijven rond 12 MWh), groenestroom- en WKK-bijdrage |
| Vast contract | kies je een vast product, dan geef je de **ingangsdatum** in: de energieprijs blijft die van de ingangsmaand (CREG Scan bewaart elke maand de prijs van het product). Tekende je eerder dan de levering begon (bv. tariefkaart van maart, start in mei), vul dan ook de **maand van je tariefkaart** in: die bepaalt de prijs, de ingangsdatum blijft het contractjaar en de afrekening bepalen. Voor variabele en dynamische producten volgt de prijs de laatste maand |
| Kost per maand | kies je (optioneel) een totaalteller, bv. HomeWizard P1 (`Energy import`, `Gas`), dan krijg je een sensor **Kost verbruik deze maand**: elke wijziging van de teller keer de prijs per kWh van dat ogenblik, opnieuw op 0 elke maand. Gas in m³ gaat via de omrekeningsfactor van je factuur (standaard 10,55 kWh/m³). De vaste kosten staan in de attributen. Geef je ook de **ingangsdatum** en het **voorschot per maand (incl. btw)** in, dan toont de sensor in de attributen het verschil tussen je voorschot en de kost tot nu (verbruik + vaste kosten, vanaf de ingangsdatum in de eerste maand) |
| Voorschotten en jaarafrekening | Met een totaalteller, een **ingangsdatum** en een **voorschot per maand** krijg je ook de sensor **Verwachte jaarafrekening** (positief = bij te betalen, negatief = terug te krijgen). Het contractjaar loopt van verjaardag tot verjaardag van de ingangsdatum (zonder ingangsdatum: kalenderjaar). Voorschotten: één per maand, de huidige maand telt al mee. Is je voorschot gewijzigd, vul dan het **vorige voorschot** en de datum **vanaf wanneer het nieuwe geldt** in: het vorige bedrag telt tot die maand, het nieuwe vanaf die maand (de attributen `voorschot_vorig` en `voorschot_vanaf` tonen dit). Het verbruik per maand wordt gemeten en bewaard. Afgesloten maanden zonder eigen meting (bv. vóór je de integratie installeerde) halen het echte verbruik uit de recorder-statistieken van je teller, gewaardeerd tegen de prijs van díe maand. Maanden die nog komen volgen het verbruik van dezelfde maand een jaar eerder, als de statistieken de voorbije 12 maanden volledig kennen; anders jaarverbruik ÷ 12 (dan is gas in de winter een onderschatting). Zonder recorder-statistieken valt alles terug op jaarverbruik ÷ 12. In de attributen: `voorschotten_betaald_tot_nu`, `kost_tot_nu_incl_vaste_kosten`, `saldo_tot_nu`, `verwachte_jaarkost`, `maanden_gemeten`, `maanden_uit_historiek`, `seizoenspatroon` |
| Capaciteitstarief per maandpiek | Kies je (optioneel) een sensor met de **maandpiek van de lopende maand** (W of kW, bv. HomeWizard P1 `Peak demand current month`), dan rekent de **Verwachte jaarafrekening** de vaste netkosten elektriciteit per maand zoals Fluvius: databeheer + capaciteitstarief × **gemiddelde maandpiek** (rollend gemiddelde van de 12 laatste maandpieken, elk minstens 2,5 kW), met de nettarieven van het jaar van die maand (de verhoging op 1 januari telt dus mee). De integratie bewaart zelf de hoogste waarde per maand. Maanden zonder meting (vóór je de sensor koppelde) krijgen de **gemiddelde maandpiek** uit de instellingen (zie je afrekening); maanden die nog komen de piek van dezelfde maand een jaar eerder, anders die gemiddelde maandpiek; de lopende maand de hoogste van de piek tot nu en die verwachting. Het veld *vaste netkosten per jaar* blijft gelden voor de maandkost-sensoren en zonder piekteller. Attributen: `maandpiek_deze_maand_kw`, `gemiddelde_maandpiek_kw`, `vaste_netkosten_deze_maand`, `vaste_netkosten_contractjaar` (incl. btw), `gemeten_maandpieken_kw` |
| Eigen tariefplan (elektriciteit) | Voor een product dat niet in CREG Scan staat, bv. EnergyVision «Goedkope stroom 1.800 kWh vast»: in de opties een **ingangsdatum**, het **aantal kWh per kalenderjaar aan vaste prijs** met die **vaste prijs**, en voor de rest **factor × index + opslag** (bv. 1,12 × Belpex + 0,02 EUR/kWh), plus de **vaste vergoeding per jaar**, alles excl. btw. De **index** komt uit een spotprijssensor (bv. Nord Pool `Current price`, EUR/kWh): per uur de gemiddelde spotprijs uit de recorder-statistieken, gewogen naar je verbruik van dat uur uit de totaalteller. Dat benadert de Belpex-RLP-M van de leverancier; wie verbruik naar goedkope uren verschuift, ziet een iets lagere index dan op de factuur. Vanaf de ingangsdatum vervangt het plan het CREG Scan-product; de prijs per kWh is het gemiddelde over je jaarverbruik (vast deel + variabel deel). In de jaarafrekening krijgen de maanden vanaf de ingangsdatum de prijs van het plan met de index van die maand (maanden die nog komen: de lopende index). Attribuut `tariefplan` op de prijssensor |
| Volgende jaarafrekening | Met een **ingangsdatum** krijg je de sensor **Volgende jaarafrekening** (datum): einde van het contractjaar + het ingestelde aantal **dagen tot de afrekening** (standaard 16: EnergyVision rekende de periode tot 30/11 af op 16/12). Kort na het einde van een contractjaar is dat nog de afrekening van dat jaar. Attributen: `periode_start`, `periode_einde`, `dagen_tot_afrekening`, `betaling_verwacht` (factuurdatum + 15 dagen). Ook als attribuut `afrekening_verwacht` op de Verwachte jaarafrekening |
| Btw | 6 % elektriciteit en gas (bevestigd op een gasfactuur) |

- **Netbeheerder per postcode:** [Fluvius open data](https://fluvius.opendatasoft.com/api/v2/catalog/datasets/1_23-dnb-per-gemeente-en-per-sector/exports/json). Ondersteund: de acht Fluvius-netten in Vlaanderen. Postcodes in Brussel en Wallonië worden geweigerd als je Vlaanderen kiest; kies je daar een ander gewest, dan vul je de bedragen zelf in. Gas in Baarle-Hertog (Enexis) heeft geen voorstel.
- **Nettarieven** komen uit de officiële Excel-bestanden van de [Vlaamse Nutsregulator](https://www.vlaamsenutsregulator.be/elektriciteit-en-aardgas/nettarieven/hoeveel-bedragen-de-distributienettarieven) (2025, 2026 en 2027) en volgen het kalenderjaar. Controle: de bedragen van Fluvius West 2025 komen overeen met een echte afrekening.
- **Federale accijns** staat in `data/levies.json` per ingangsdatum, volgens de wet van 25 oktober 2026 betreffende de energienorm ([Belgisch Staatsblad 30.10.2026](https://emis.vito.be/sites/emis/files/legislation/91/2026/sb301026-1.pdf)) en de programmawet van 30 mei 2026. Elektriciteit: 4,60 c/kWh vanaf 1 aug 2026, 4,22 vanaf 1 nov 2026, 3,92 vanaf 1 jan 2027. Gas: 1,031 c/kWh voor de eerste 12 MWh en 1,116 daarboven (2027: 1,139 en 1,224). Sinds 1 aug 2026 is de aparte energiebijdrage voor huishoudens afgeschaft (ze zit in de accijns). De integratie meldt de eerstvolgende wijziging. Het Energiefonds is voor residentiële afnemers 0 euro ([vlaanderen.be](https://www.vlaanderen.be/bijdrage-energiefonds-heffing-op-afnamepunten-van-elektriciteit/tarief-van-de-bijdrage-energiefonds)).
- **Groenestroom- en WKK-bijdrage** (1,10 + 0,392 c/kWh) zijn kosten van je leverancier. Ze komen uit een afrekening van 2025 en zijn **niet voor 2026 geverifieerd**; controleer ze op je factuur.
- **Niet inbegrepen:** de bijdrage energiefonds voor niet-gedomicilieerden, de analoge of tweevoudige meter, en kmo-tarieven. Het btw-tarief staat standaard op 6 % voor elektriciteit en gas; controleer het als de wet wijzigt.

Zolang je de voorgestelde bedragen niet nakijkt, is de prijs een inschatting.

**Laat je een AI-assistent dit instellen?** Verwijs hem naar [AGENTS.md](AGENTS.md): welke gegevens hij nodig heeft, waar ze op je factuur staan, de valkuilen en hoe hij het resultaat controleert.

### Gegevens vernieuwen (elk jaar)
```bash
uv run --with openpyxl python scripts/build_network_data.py <map met xlsx> <dnb.json>
```
met de `Distributienettarieven_elektriciteit_<jaar>.xlsx` en `…_aardgas_<jaar>.xlsx` van de regulator en de JSON-export van de Fluvius-dataset. Voeg daarna in `data/levies.json` een regel met de nieuwe ingangsdatum toe als de accijnzen wijzigen.

## Installatie (HACS)
1. HACS → ⋮ → *Aangepaste repositories* → URL van deze repository, categorie **Integratie**.
2. Installeer *Energieprijzen* en herstart Home Assistant.
3. Instellingen → Apparaten & diensten → *Integratie toevoegen* → **Energieprijzen**: kies gewest, profiel en postcode, dan je elektriciteits- en/of gascontract, dan je verbruik; daarna controleer je de voorgestelde netkosten en heffingen.

Per energiesoort krijg je twee sensoren:

- **Prijs per kWh** (`EUR/kWh`): variabel deel incl. netkosten, heffingen en btw. Dit is wat een extra kWh je kost.
- **Geschatte maandkost** (`EUR`): `jaarkost ÷ 12`, met je ingevulde jaarverbruik en alle vaste kosten.

Attributen (o.a.): `leverancier`, `product`, `maand`, `energieprijs_excl_btw`, `verandering_t_o_v_vorige_maand_pct`, `markt_goedkoopste_energieprijs`, `markt_mediaan_energieprijs` en `geschiedenis` (per maand: energieprijs, prijs per kWh, maandkost met je huidige instellingen).

## Beperkingen
- Je volgt **één contract per energiesoort** per gewest/profiel.
- De maandkost gaat uit van een gelijkmatig verbruik (jaarverbruik ÷ 12).
- De historiek in `geschiedenis` is herberekend met je *huidige* netkosten en btw.

## Tests
```bash
uv run --python 3.12 --with pytest python -m pytest -q tests
uv run --python 3.13 --with pytest-homeassistant-custom-component python -m pytest -q -o asyncio_mode=auto -p no:cacheprovider tests_ha
```
De eerste draait op opgeslagen API-antwoorden (`tests/fixtures/`), de tweede doorloopt de config flow en de sensoren in een echte Home Assistant-testomgeving.

*Niet-officiële integratie; geen product van de CREG.*
