# Changelog

## [0.2.5] - 2026-12-07
### Tillagt
- Händelseentitet **Matchhändelser** per lag/hall (avspark, mål, assist, utvisning, periodpaus, periodstart, slutsignal, matchändring) – valbar som utlösare i automationsredigeraren
- `innebandy_match_event` och `innebandy_match_changed` innehåller `entry_id`, `name` och `object_type`, så en automation kan lyssna på alla lag och se vilket det gäller
- Exempel: `examples/notis_alla_lag.yaml` (alla lag via eventbussen) och `examples/notis_handelseentitet.yaml` (via händelseentiteterna)

## [0.1.2] - 2026-12-06
### Tillagt
- Sensor **Trupp** (lag): antal spelare; spelare (namn, nummer, position, kapten, matcher, mål, assist, poäng) och ledare (namn, roll) som attribut som inte sparas i historiken. Ålder, födelseår, bilder, personnummer och kontaktuppgifter läses aldrig in. Uppdateras vid start och efter slutsignal
- **Senaste resultat** visar lagnamnen runt målen, t.ex. "Testlag A 4 – 2 Testlag B" (tidigare bara "4 – 2")
- Debuglogg vid start visar integrationens version (`Innebandy 0.1.1 startar`); versionen finns även i diagnostiken
- Kalender: årskull/klass först i rubriken, t.ex. "P2015 · Testlag B – Testlag A", hämtad ur tävlingsnamnet (lagfälten innehåller ingen årskull). Även som attribut `team_class`
- Debuglogg för tabell visar antal rader i `StandingsRows` och fälten i första raden

### Fixat
- Lag- och tävlingsnamn utan avslutande mellanslag (API:et skickar t.ex. "Testlag A ")
- HA-tester med två poster: första `async_setup` laddar alla poster för domänen, så den andra startas inte separat

## [0.1.1] - 2026-12-04
### Tillagt
- Tjänsten `innebandy.refresh` (uppdatera direkt, en eller alla poster, valfritt med tabell och spelarstatistik); översatta fel vid okänd eller ej laddad post
- `examples/dashboard_kort.yaml`: Markdown-kort med nästa och pågående match, senaste resultat, tabell och knapp för uppdatering
- HA-tester för tjänsten (`tests_ha/test_services.py`)
- HA-tester (`tests_ha/test_platforms.py`): delad klient, kalenderhändelser via `calendar.get_events`, sensorattribut, schemaläggning för hallar, live-intervall från alternativ och omladdning vid ändrade alternativ
- Tabellsensorer läggs till automatiskt för tävlingar som tillkommer under säsongen (ingen omladdning)
- Testtäckningsrapport i CI-jobbet `pytest-ha`
- Kalender: lagbeteckning (t.ex. årskull) i rubriken via lagets kortnamn; det bevakade laget visas med namnet från sökträffen. Åldersklass läggs till i beskrivningen
- Debuglogg visar lagfälten i första matchen (namn, kortnamn, åldersklass, kategori)

### Färre anrop
- En API-klient delas mellan alla Innebandy-poster: ett token och en handshake för alla, och samma GET inom 20 sekunder (eller samtidigt) görs bara en gång
- Token-förnyelse skyddas med lås, så samtidiga poster inte hämtar var sitt token
- Hallar uppdateras glesare än lag: var 6:e timme (var 3:e om match inom ett dygn), live-intervall 2 min och matchhändelser av som standard, full hämtning under match var 30:e minut
- Uppdatering schemaläggs efter nästa match: var 3:e timme, varje timme om nästa match är inom ett dygn, och väckning när förfönstret före avspark börjar (tidigare var 15:e minut)
- Tabell och spelarstatistik hämtas bara vid start och efter slutsignal (reserv en gång per dygn; nytt försök efter en timme om ingen tabell kom)
- Matchdetaljer hämtas bara vid ändrad ställning eller status, och annars var 3:e uppdatering
- Nytt alternativ: uppdateringsintervall under match (30 s, 60 s, 2 min; standard 60 s)
- Nytt alternativ: matchhändelser på/av – av ger inga detaljanrop under match
- Hallar använder `livematches` (filtrerat på hall) kring och under match i stället för hela säsongens lista

### Ändrat (projektregler)
- Lagsökning: alla ord i söktexten ska finnas i namnet eller föreningen (i stället för hela texten i namnet); ger filtret inget visas API:ets träffar
- Listan över skickade händelser rensas till pågående matcher (växer inte över säsongen)
- mypy `strict`: hela paketet kontrolleras i `pytest-ha` (med Home Assistants typer), moduler utan HA i quality-jobbet
- **Senaste utfall** är avstängd som standard (finns även som attribut `outcome` på Senaste resultat)
- Inga beräkningar i properties: kalenderhändelser, live-värde, tabellplacering, spelarpoäng och spelarbild förberäknas i `IbisData`
- Pågående match utan mål visar `0 – 0` i stället för den oöversatta texten `live`
- Tabell- och spelarsensorer använder `entity_description`
- `Final` på alla modulkonstanter, `@callback` på synkrona coordinator-metoder, `PARALLEL_UPDATES = 0`
- `Any` borttaget där exakta typer finns (kvar endast för rå JSON och HA:s `user_input`)
- `quality_scale.yaml` med status per regel; avsnitt "Ta bort" i README

### Fixat
- Tabell tolkas även när svaret är en lista (rader eller grupper) – tidigare blev det 0 tabeller trots HTTP 200
- Debuglogg visar svarets form och antal tolkade rader för tabell och spelarstatistik
- Config flow: sökträffar med samma namn går att skilja åt – visar relaterat objekt, antal matcher i säsongen (hallar) och ID; hallar med flest matcher först
- Oväntat svar (inte en lista) från hallens matcher ger fel i stället för tyst 0 matcher
- Debuglogg visar svarets form (antal poster eller nycklar) för hall- och tävlingsmatcher

## [0.1.0] - 2026-12-03
### Fixat
- `MatchStatus` följer API-specen: 2 = pågår, 3 = periodpaus. Tidigare räknades bara 3 som live och pågående matcher (2) blev okända
- Aktuell säsong läses från `IsCurrentSeason` (enligt specen)
- Integrationen stänger inte längre HA:s aiohttp-session själv (HA förbjuder det; sessionen stängs av HA vid avstängning). Config flow använder en session per flöde
- Matchdetaljer och tabeller kastas inte bort om klassen laddats på nytt (kontroll mot undantag i stället för typ)
- mypy-fel i `summaries.py` (typ för tabellattributet)

### Tillagt
- Sensor **Senaste resultat** (slutresultat, periodresultat, utfall) och för lag **Senaste utfall** (vinst/oavgjort/förlust)
- Tabellsensor per tävling för lag (placering, poäng, målskillnad; hela tabellen som attribut som inte sparas i historiken)
- Spelarsensorer: följ spelare via spelar-ID i alternativen (poäng, mål, assist, matcher, utvisningsminuter, bild)
- Fler attribut: periodresultat, TV- och biljettlänk, domare, publik, hallens koordinater, lagets logga som bild
- Pågående match: skott, utvisningar per lag och senaste mål
- Fler event-typer i `innebandy_match_event`: `penalty`, `match_started`, `period_ended`, `period_started`, `match_ended`
- Nytt event `innebandy_match_changed` när en match får ny tid eller hall, ställs in eller skjuts upp
- Snabbpolling från 30 min före avspark; för lag via `livematches` för aktiva tävlingar
- Mål och utvisningar känns igen via `/matcheventtypes` (reserv: ställningen ökar)
- Tabell och spelarstatistik hämtas var 6:e timme och efter slutsignal
- Event `innebandy_match_event` för varje nytt mål och assist under pågående match, från `matches/{id}` (`Events`). Mål som fanns före start skickas inte
- Debugloggning per API-anrop (metod, sökväg, status, svarstid), token-förnyelse, retries och sammanfattning per uppdatering – utan token/hemligheter
- `diagnostics.py`: coordinator-status, autentiseringsstatus, API-räknare (`ApiStats`) och matchstatistik, utan namn/ID:n
- `exceptions.py`: `IbisError`, `IbisApiError`, `IbisConnectionError`, `IbisAuthError`
- `entity.py`: gemensam basklass (`has_entity_name`, `unique_id`, `DeviceInfo` som tjänst)
- Översatta felmeddelanden (`exceptions`) för `UpdateFailed`/`ConfigEntryError`, översatt typval (selector) och options-strängar
- `async_migrate_entry`-stub, update listener som laddar om vid ändrad säsong
- Automatisk säsong: options-värde 0 (standard) hämtar aktuell säsong från `/public/seasons`, fallback 44
- Reconfigure-flöde: byt hall/lag utan att ta bort integrationen (Repairs-texten pekar dit)
- Live-polling för lag hämtar bara tävlingar med pågående match och slår ihop med övriga
- HA-tester i `tests_ha/` (config flow, reconfigure, options, setup/unload, sensorer, retry, Repairs, diagnostik) och CI-jobb `pytest-ha`
- `examples/spelare_mal_assist/`: blueprint och automation för notis när en spelare gör mål eller assist
- Nya tester: saknat lag/hall ger 404-fel, cache av tävlingar, timeout → `IbisConnectionError`, startkit-fel → `IbisAuthError`, API-räknare
- Brand-ikon i `custom_components/innebandy/brand/` (`icon.png`, `icon@2x.png`) för HACS och Home Assistant
- `categories` i `manifest.json`

### Ändrat
- Sensorer: `entity_description`; **Nästa match** är `TIMESTAMP` (datetime), ingen `state_class`, `None` i stället för "none"
- Nätverksfel, timeouts och token-fel fångas och blir `UpdateFailed` (retry) i stället för ohanterade undantag; config flow visar `cannot_connect`
- Egen aiohttp-session per config entry (egen cookiejar för handshake), stängs vid unload; config flow använder kortlivade sessioner
- Lagets tävlingar cachas i 6 h och tävlingarnas matcher hämtas parallellt
- 404 för hall/lag ger fel (och Repairs-issue) i stället för tom lista
- Repairs-issue-ID baseras på entry-ID
- `strings.json` på engelska; `sv.json`/`en.json` kompletta
- Entity-attribut förberäknas i coordinatorn (`IbisData`), inga beräkningar i properties
- Inga `assert` eller `# type: ignore` kvar i integrationen; options flow utan egen `__init__`
- `hacs.json`: kräver Home Assistant 2025.2; `manifest.json`: `integration_type: service`
- Testdata använder påhittade namn och ID:n
- Alla exempel ligger direkt i `examples/` med egna filnamn
- HACS installerar från release-zippen `innebandy.zip` (`zip_release`) i stället för repots källkod
