# Innebandy för Home Assistant

> **Varning:** Integrationen använder inget officiellt, dokumenterat API. Den kan
> sluta fungera utan förvarning, och användningen kan stå i strid med
> innebandy.se:s villkor – använd på eget ansvar.

Visar matcher för en innebandyhall eller ett lag från stats.innebandy.se som
kalender och sensorer i Home Assistant.

## Installation (HACS)
1. HACS → Integrationer → ⋮ → Anpassade arkiv → lägg till repot som *Integration*.
2. Installera **Innebandy** och starta om Home Assistant.
3. Inställningar → Enheter & tjänster → Lägg till integration → **Innebandy**.
4. Välj hall eller lag och sök på namnet.

## Ta bort
Inställningar → Enheter & tjänster → Innebandy → ⋮ → *Ta bort*. Avinstallera
sedan via HACS och starta om Home Assistant.

## Vad den gör
**Kalender** per hall eller lag med alla matcher för säsongen.

**Sensorer**
| Sensor | Värde | Attribut i urval |
|---|---|---|
| Nästa match | starttid | lag, hall, tävling, koordinater, TV- och biljettlänk, domare |
| Pågående match | ställning | periodresultat, skott, utvisningar, senaste mål |
| Senaste resultat | slutresultat | periodresultat, utfall, publik |
| Senaste utfall (lag) | vinst/oavgjort/förlust | – |
| Trupp (lag) | antal spelare | spelare (namn, nummer, position, kapten, matcher, mål, assist, poäng), ledare (namn, roll) |
| Tabell *tävling* (lag) | placering | poäng, matcher, målskillnad, hela tabellen |
| *Spelare* (lag, valfritt) | poäng | mål, assist, matcher, utvisningsminuter |

Matchsensorerna visar lagets logga. Hela tabellen (`table`) och truppen
(`players`, `leaders`) sparas inte i historiken. Tabellsensorer skapas för lagets tävlingar vid start; en ny
tävling under säsongen kräver omladdning av integrationen.

**Händelseentitet** per lag/hall (Matchhändelser) med händelsetyperna
avspark, mål, assist, utvisning, periodpaus, periodstart, slutsignal och
matchändring. Kan väljas direkt i automationsredigeraren (Utlösare → Entitet
→ Händelse); attributen innehåller match, ställning, spelare och lag.

**Event**
- Alla event innehåller `entry_id`, `name` (lagets/hallens namn) och
  `object_type`, så en automation kan lyssna på alla lag samtidigt.
- `innebandy_match_event`: `goal`, `assist`, `penalty`, `match_started`,
  `period_ended`, `period_started`, `match_ended` – med match, ställning,
  period, tid och (för mål, assist, utvisning) spelare och lag.
- `innebandy_match_changed`: `time`, `venue`, `cancelled`, `postponed` –
  med gammalt och nytt värde.

Händelser som redan fanns när Home Assistant startade skickas inte.

**Tjänst**
- `innebandy.refresh`: uppdatera direkt. Valfritt: `config_entry_id` (en
  post, annars alla) och `include_standings: true` (även tabell och
  spelarstatistik). Användbart i en knapp eller automation strax före match.

**Uppdatering**
- Utan match i närheten: lag var 3:e timme (varje timme om nästa match är
  inom ett dygn), hallar var 6:e timme (var 3:e). Integrationen vaknar när
  förfönstret 30 minuter före avspark börjar.
- Kring och under match: enligt valt intervall (30 s, 60 s eller 2 min;
  standard 60 s för lag och 2 min för hallar) via
  `livematches` för den aktuella tävlingen, med en full hämtning var 15:e
  minut.
- Mål, utvisningar och skott: när ställning eller status ändras, och annars
  var 3:e uppdatering. Kan stängas av (av som standard för hallar).
- Tabell och spelarstatistik: vid start och direkt efter slutsignal.

**Alternativ** (kugghjulet): säsongs-ID (0 = automatiskt), uppdateringsintervall
under match, matchhändelser på/av och, för lag, spelar-ID:n att följa.
Byt hall/lag: ⋮ → *Konfigurera om*.

Exempel på automationer finns i `examples/`.

## API
Integrationen använder IBIS API v2 (api.innebandy.se). Specen finns här:
<https://api.innebandy.se/v2/swagger/v2/swagger.json>

## Tider
Matchtider från API:et saknar tidszon och tolkas som svensk lokal tid
(Europe/Stockholm) samt normaliseras till UTC internt.

## Felsökning
- **Debugloggning:** Inställningar → Enheter & tjänster → Innebandy → ⋮ →
  *Aktivera felsökningsloggning*. Loggar varje anrop (metod, sökväg, HTTP-status,
  svarstid), token-förnyelser, retries och en sammanfattning
  per uppdatering (antal matcher, live, antal anrop, nästa intervall).
  Token, hemligheter och request-body loggas aldrig. Alternativt i YAML:
  ```yaml
  logger:
    logs:
      custom_components.innebandy: debug
  ```
- **Diagnostik:** ⋮ → *Ladda ned diagnostik*. Innehåller status för
  coordinator och autentisering, API-räknare (anrop, retries, fel, senaste status, cacheträffar; gemensamma för alla poster)
  och antal matcher per status – inga namn, ID:n eller hemligheter.
