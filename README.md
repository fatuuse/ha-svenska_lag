# Svenskalag för Home Assistant

[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2025.10+-blue?logo=home-assistant)](https://www.home-assistant.io/)
[![Release](https://img.shields.io/github/v/release/fatuuse/ha-svenska_lag)](https://github.com/fatuuse/ha-svenska_lag/releases)
[![HACS](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://hacs.xyz)
[![Tester och kontroller](https://img.shields.io/github/check-runs/fatuuse/ha-svenska_lag/main?label=tester)](https://github.com/fatuuse/ha-svenska_lag/actions)
[![Installationer](https://img.shields.io/badge/dynamic/json?label=installationer&query=%24.svenskalag.total&url=https%3A%2F%2Fanalytics.home-assistant.io%2Fcustom_integrations.json)](https://analytics.home-assistant.io/custom_integrations.json)
[![Svenskalag Drift](https://img.shields.io/website?url=https%3A%2F%2Fwww.svenskalag.se/blogg/driftinformation/1030183&label=Svenskalag%20drift&up_message=uppe&down_message=nere)]([https://api.svenskalag.se](https://www.svenskalag.se/blogg/driftinformation/1030183))

Hämtar lagens kommande aktiviteter (träningar, matcher, möten m.m.) från Svenskalag och visar dem i Home Assistant, via personnyckelns API eller med användarnamn och lösenord. Aktiviteter, kalender och sensorer läses bara. Tjänsterna för att skicka SMS och svara på kallelser skickar något till föreningen och kräver inloggning med användarnamn och lösenord (se *Vem får köra tjänsterna*).

## Entiteter

| Entitet | Typ | Beskrivning |
|---|---|---|
| Nästa aktivitet | Sensor (timestamp) | Starttid för nästa aktivitet. Detaljer som titel, lag, motståndare, plats och samling finns som attribut. |
| Kommande aktiviteter | Sensor | Antal kommande, ej inställda aktiviteter i hela kalenderfönstret (standard 180 dagar, går att ändra under Inställningar). |
| Kallelse saknas | Binär sensor | På när en kommande aktivitet inom 14 dagar (går att ändra) saknar en utskickad kallelse. Listar aktiviteterna med titel, typ och planerat utskicksdatum (om känt). Går igenom *alla* kommande aktiviteter, inte bara nästa träning/match. |
| Poäng (aktuell säsong) | Sensor | Poäng i den aktuella säsongen, från lagets egen statistiksida. Matcher, vinster, oavgjorda, förluster, segrar efter förlängning och målskillnad som attribut. Okänt innan säsongen har någon poäng. |
| Nästa möte | Sensor (timestamp) | Starttid för nästa möte (typ Möten), med detaljer som attribut. |
| Nästa tävling | Sensor (timestamp) | Starttid för nästa tävling (typ Tävlingar, ej matcher), med detaljer som attribut. |
| Obesvarade kallelser | Sensor | Antal kommande kallelser som väntar på svar. Med personnyckel: ditt eget svar saknas och svarstiden har inte gått ut. Med användarnamn och lösenord: någon i familjen står som *Ej svarat* på en aktivitet inom 7 dagar (attributet `unanswered` visar vem). Varje aktivitet har `activity_id`, som kan skickas till `svenskalag.reply`. |
| Aktiviteter | Kalender | Alla aktiviteter i Home Assistants kalender, inställda och flyttade markeras i titeln. |

### Sensorer efter typ av lag

Med användarnamn och lösenord läses lagets idrott och kalenderns typfilter av. Det avgör vilka sensorer som är på från början:

| Typ av lag | Känns igen på | På från början |
|---|---|---|
| Lagidrott (innebandy, fotboll …) | Typfiltret har *Matcher* | Träning och match |
| Scoutkår | Idrotten är *Scouting* | Nästa möte |
| Övriga idrotter (friidrott, golf, orientering …) | Inget av ovan | Träning och Nästa tävling |

Poäng (aktuell säsong) är avstängd från början för alla lag, eftersom yngre lag spelar utan tabell. Slå på den när laget har en serie. Statistiksidan hämtas bara för lagidrott och bara när sensorn är på. Övriga sensorer finns kvar men är avstängda och kan slås på under entiteten. Med personnyckel, eller om sidan inte gick att läsa, är träning och match på som tidigare. Regeln gäller bara när sensorn skapas: redan befintliga sensorer behåller sitt läge.

Träningssensorerna räknar bara aktiviteter av typen Träningar, plus aktiviteter utan känd typ. Möten och tävlingar räknas inte längre som träning.

## Installation

### Via HACS (eget repo)
[![Lägg till i HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=fatuuse&repository=ha-svenska_lag&category=integration)

Eller för hand:
1. I HACS: Integrationer → menyn uppe till höger → Anpassade arkiv.
2. Lägg till `https://github.com/fatuuse/ha-svenska_lag`, kategori *Integration*.
3. Installera *Svenskalag* och starta om Home Assistant.

### Manuellt
Kopiera mappen `custom_components/svenskalag` till `config/custom_components/` och starta om.

## Koppla

### Användarnamn och lösenord (rekommenderas för lag)

1. Lägg till integrationen och välj *Användarnamn och lösenord*. Ange sajtens adress (till exempel `www.exempelklubb.se`), användarnamn och lösenord. Inloggningen gäller per förening: lägg till en koppling för varje förening (till exempel en för fotbollsklubben och en för scoutkåren) och lagen under respektive koppling. Du kan också skriva föreningens namn i adressfältet, till exempel `exempelklubb`, och välja föreningen i en lista från Svenskalags föreningssökning. Har föreningen ingen egen domän kan du även ange `www.svenskalag.se/<förening>` direkt. Då hämtas lagväljaren från föreningens sida, och föreningens egen sida finns med först i listan.
2. Välj det första laget i listan, som hämtas från föreningens offentliga meny. Inloggningen kontrolleras mot det laget.
3. Fler lag lägger du till med **Lägg till lag** på integrationens sida. Den listan hämtas inloggad och innehåller även dolda och interna sidor (markerade). Saknas laget i listan, eller går listan inte att läsa, skriver du lagets slug själv, till exempel `exempelklubb-fotboll-fotbollf2016`. Slugen finns i lagets adress.
4. Varje lag visas som en undergrupp under inloggningen, med egna entiteter och statistik.

Lägg gärna till nya lag senare på samma sätt. Lag som redan är tillagda kan inte läggas till igen.

### Personnyckel (API)

1. Skaffa en personnyckel (börjar med `slc_`). Enligt Svenskalags API-dokumentation skapas den under *Kopplingar till andra tjänster*, men den menyn finns inte för alla konton. Hittar du den inte, fråga Svenskalags support. Använd annars inloggning med användarnamn och lösenord.
2. Lägg till integrationen och välj *Personnyckel (API)*. En personnyckel ger en enda post utan lag.

Med personnyckel får aktiviteterna även attributet `withdraw_deadline` (sista tid att ångra en anmälan). Det finns inte vid inloggning med användarnamn och lösenord.

## Uppdateringar

- Data hämtas med det inställda intervallet (standard 12 timmar), plus en extra gång en timme före varje aktivitets start, vid start och vid slut.
- Vid inloggning med användarnamn och lösenord läses aktiviteterna direkt från kalenderns månadssidor (titel, tid, plats, inställd). Bara för aktiviteter från i går till 7 dagar framåt hämtas även aktivitetens egen sida, för samlingstid, samlingsplats och motståndare; den sparas och hämtas om högst en gång per dygn. Längre fram saknas därför samlingsuppgifter tills aktiviteten är inom en vecka.
- Kalendersidorna för innevarande och nästa månad läses vid varje uppdatering, senare månader högst en gång per vecka.
- De sparade aktivitetssidorna ligger kvar efter omstart (i Home Assistants `.storage`, utan namn på personer).
- Har kontot inte administratörsrätt i laget (till exempel som förälder) läses aktiviteterna från kalendern, och samlingstid, antal kallade och antal anmälda från aktivitetens sida. Sidor som sajten nekar (redigering, närvaro, kallelsedetaljer, SMS) frågas inte efter igen förrän Home Assistant startas om. Typen gissas då ur titeln, så "Scoutmöte" blir Möte, medan en titel som "Julfest" saknar typ.
- Inloggningens cookies sparas på samma ställe, så integrationen slipper logga in på nytt efter en omstart. Om sajten inte längre godtar dem loggar den in som vanligt. Cookies visas aldrig i loggar eller diagnostik.

## Begränsningar

- Integrationen kan inte svara på kallelser. API:et har ingen skrivfunktion för svar, så svar görs i Svenskalag (länken finns i attributet `reply_url`).
- Medlemslistor (`/members`) och inställningar för medlemsperioder ingår inte. De kräver andra nycklar och riktar sig till föreningsadministratörer.
- Om nyckeln återkallas visas en omautentiseringsförfrågan i Home Assistant.
- Senaste nyheten och Poäng (aktuell säsong) kräver inloggning med användarnamn och lösenord – de finns inte med en personnyckel.
- Stänger du av Senaste nyheten eller Poäng (aktuell säsong) hämtas inte nyhets- respektive statistiksidan. Slår du på sensorn igen laddas integrationen om och sidan hämtas igen.

## Exempel: automation

```yaml
automation:
  - alias: Påminnelse om svar på kallelse
    trigger:
      - platform: numeric_state
        entity_id: sensor.svenskalag_kallelser_att_svara_pa
        above: 0
    action:
      - action: notify.mobile_app_din_telefon
        data:
          title: "Svar krävs i Svenskalag"
          message: "Du har en kallelse som väntar på svar."
```

Entity-id:na beror på ditt namn. Kontrollera dem under Inställningar → Entiteter.

### Varning om få spelare anmälda till match

Notis en vald dag innan match om färre spelare (ej ledare) än ett visst antal är anmälda. Bygger på sensorn *Anmälda nästa match* och dess attribut `starts_at`, `title` och `players` (antal anmälda spelare, utan ledare).

```yaml
automation:
  - alias: Varning - få spelare anmälda till match
    description: Notis 5 dagar innan match om färre än angivet antal spelare är anmälda
    variables:
      min_spelare: 9
    trigger:
      - platform: time
        at: "09:00:00"
    condition:
      - condition: template
        value_template: >
          {% set starts = state_attr('sensor.svenskalag_anmalda_nasta_match', 'starts_at') %}
          {{ starts is not none and (as_datetime(starts).date() - now().date()).days == 5 }}
      - condition: template
        value_template: >
          {% set players = state_attr('sensor.svenskalag_anmalda_nasta_match', 'players') %}
          {{ players is not none and players | int < min_spelare }}
    action:
      - action: notify.mobile_app_din_telefon
        data:
          title: "Få anmälda till matchen"
          message: >
            Endast {{ state_attr('sensor.svenskalag_anmalda_nasta_match', 'players') }}
            av minst {{ min_spelare }} spelare anmälda till
            {{ state_attr('sensor.svenskalag_anmalda_nasta_match', 'title') }} om 5 dagar.
    mode: single
```

`min_spelare` och antalet dagar (`5`) står högst upp/i triggerlogiken och är lätta att ändra. Villkoret `players is not none` krävs eftersom attributet blir okänt om sajten inte visar medlemstyp per person den dagen.

### Ny nyhet på laget

Notis när sensorn *Senaste nyheten* byter till en ny artikel. Bygger på att sensorns state (titeln) ändras, och använder attributen `teaser` och `url` i meddelandet.

```yaml
automation:
  - alias: Ny nyhet på laget
    description: Notis när en ny nyhet publiceras
    trigger:
      - platform: state
        entity_id: sensor.svenskalag_senaste_nyheten
    condition:
      - condition: template
        value_template: >
          {{ trigger.from_state is not none and trigger.to_state is not none and
             trigger.from_state.state not in ['unknown', 'unavailable'] and
             trigger.to_state.state not in ['unknown', 'unavailable'] and
             trigger.from_state.state != trigger.to_state.state }}
    action:
      - action: notify.mobile_app_din_telefon
        data:
          title: "Ny nyhet: {{ trigger.to_state.state }}"
          message: "{{ state_attr('sensor.svenskalag_senaste_nyheten', 'teaser') }}"
          data:
            url: "{{ state_attr('sensor.svenskalag_senaste_nyheten', 'url') }}"
    mode: single
```

Villkoret utesluter `unknown`/`unavailable` så automationen inte triggar vid omstart av Home Assistant eller tillfälliga fel, bara när titeln faktiskt byts till en ny artikel.

### Ingen kallelse utskickad i tid

Notis när sensorn *Kallelse saknas* går på. Den täcker *alla* kommande aktiviteter inom 14 dagar, inte bara den allra närmaste matchen eller träningen – så om två matcher ligger tätt efter varandra missas ingen av dem bara för att den ena redan har fått sin kallelse.

```yaml
automation:
  - alias: Ingen kallelse utskickad i tid
    description: Notis när någon kommande aktivitet saknar kallelse
    trigger:
      - platform: state
        entity_id: binary_sensor.svenskalag_kallelse_saknas
        to: "on"
    action:
      - action: notify.mobile_app_din_telefon
        data:
          title: "Kallelse saknas"
          message: >
            {% for a in state_attr('binary_sensor.svenskalag_kallelse_saknas', 'activities') %}
            {{ a.title }} ({{ as_datetime(a.start).strftime('%d/%m kl. %H:%M') }})
            {% endfor %}
    mode: single
```

Fönstret (hur många dagar innan en aktivitet som räknas som "för sent") är 14 dagar som standard. Ändra det under integrationens *Konfigurera*, 1–60 dagar.

### Ny kallelse att svara på, alla inloggningar

Notis när någon av sensorerna `sensor.svenskalag_*_kallelser_att_svara_pa` ökar. Sensorn kommer från *Mina sidor › Kallelser* och räknar obesvarade kallelser för hela inloggningen (du själv och kopplade barn), med antalet per person i attributet `per_person`. Alla lag under samma inloggning har därför samma värde, och de ökar samtidigt. `mode: single` med en kort paus på slutet gör att det blir en notis, inte en per lag. Inloggningar och lag som läggs till senare kommer med automatiskt.

```yaml
automation:
  - alias: Ny kallelse att svara på
    description: Notis när en inloggning får en ny obesvarad kallelse
    trigger:
      - platform: event
        event_type: state_changed
    condition:
      - condition: template
        value_template: >
          {% set e = trigger.event.data %}
          {{ e.entity_id is match('sensor.svenskalag_.+_kallelser_att_svara_pa$')
             and e.old_state is not none and e.new_state is not none
             and e.old_state.state | is_number and e.new_state.state | is_number
             and e.new_state.state | int > e.old_state.state | int }}
    action:
      - variables:
          sensor: "{{ trigger.event.data.entity_id }}"
          per_person: "{{ state_attr(sensor, 'per_person') or {} }}"
      - action: notify.mobile_app_din_telefon
        data:
          title: "Ny kallelse att svara på"
          message: >
            {% for namn, antal in per_person.items() if antal | int > 0 %}
            {{ namn }}: {{ antal }}
            {% else %}
            {{ states(sensor) }} kallelser väntar på svar.
            {% endfor %}
      # Swallows the same increase on the login's other teams.
      - delay: "00:01:00"
    mode: single
    max_exceeded: silent
```

Villkoret kräver att både det gamla och det nya värdet är siffror, så automationen inte triggar vid omstart (`unknown`/`unavailable`). Den triggar bara när antalet ökar, alltså inte när du har svarat.

Daglig påminnelse så länge något är obesvarat. En sensor per inloggning räcker, eftersom lagen under samma inloggning har samma värde:

```yaml
automation:
  - alias: Obesvarade kallelser, daglig påminnelse
    trigger:
      - platform: time
        at: "18:00:00"
    variables:
      totalt: >
        {% set ns = namespace(per_person={}) %}
        {% for s in states.sensor
             | selectattr('entity_id', 'match', 'sensor.svenskalag_.+_kallelser_att_svara_pa$') %}
          {% set ns.per_person = dict(ns.per_person, **(s.attributes.per_person or {})) %}
        {% endfor %}
        {{ ns.per_person }}
    condition:
      - condition: template
        value_template: "{{ totalt.values() | map('int') | sum > 0 }}"
    action:
      - action: notify.mobile_app_din_telefon
        data:
          title: "Obesvarade kallelser"
          message: >
            {% for namn, antal in totalt.items() if antal | int > 0 %}
            {{ namn }}: {{ antal }}
            {% endfor %}
    mode: single
```

Byt `notify.mobile_app_din_telefon` mot din egen notify-tjänst.

## Tjänst: svara på kallelse

`svenskalag.reply` svarar på en kallelse för någon på kontot, på samma sätt som knapparna *Kommer* och *Kan ej* på aktivitetssidan. Kräver inloggning med användarnamn och lösenord.

| Fält | Beskrivning |
|---|---|
| `device_id` | Laget aktiviteten hör till. |
| `activity_id` | Aktivitetens id, attributet `activity_id` på aktivitetssensorerna (till exempel *Nästa träning*). |
| `response` | `attending` (kommer), `not_attending` (kan ej) eller `no_reply` (ta tillbaka svaret). |
| `person` | Namnet som det står i `member_replies`. Kan utelämnas när bara en person på kontot är kallad. |
| `comment` | Valfri kommentar till ledarna, högst 100 tecken. |
| `confirm` | Måste vara `true`. Svaret skickas till föreningen i kontots namn. |

Vem som får köra den beskrivs under *Vem får köra tjänsterna* nedan. Efter svaret läses lagets svarsruta om, och `member_replies` uppdateras direkt utan en full hämtning.

```yaml
action: svenskalag.reply
data:
  device_id: <lagets enhet>
  activity_id: "{{ state_attr('sensor.svenskalag_ib_p15_nasta_traning', 'activity_id') }}"
  person: Test Barn
  response: attending
  confirm: true
```

## Vem får köra tjänsterna

`svenskalag.send_sms` och `svenskalag.reply` skickar något till föreningen i kontots namn, så de kräver två saker:

- **Vem:** ett anrop från en inloggad användare måste komma från en administratör i Home Assistant, till exempel en knapp i en instrumentpanel, ett skript som administratören kör eller *Utvecklarverktyg › Åtgärder*. En automation som startar av sig själv (på en tid eller en sensor) har ingen användare och nekas, om inte inloggningen tillåter det: slå på **Tillåt tjänster från automationer** under integrationens *Konfigurera*. Inställningen gäller per inloggning och är avstängd från början. Anrop från en inloggad användare som inte är administratör nekas alltid.
- **`confirm: true`** i varje anrop.

Tänk på att en felaktig automation kan förbruka lagets SMS-kvot eller svara fel på kallelser. Begränsa automationen, till exempel med ett villkor eller `mode: single`.

## Felsökning

- **Lösenordet eller personnyckeln slutar fungera:** Home Assistant ber dig logga in igen automatiskt (aviseringen *Autentisera igen*). Formuläret visar vilken inloggning det gäller. Ange det nya lösenordet eller den nya personnyckeln, så laddas integrationen om.

Aktivera debug-loggning i `configuration.yaml`:

```yaml
logger:
  default: warning
  logs:
    custom_components.svenskalag: debug
```

Starta om Home Assistant och se loggen under Inställningar → System → Loggar. Lösenord och token loggas aldrig.

För en diagnosfil att skicka vid frågor: Inställningar → Enheter & tjänster → Svenskalag → menyn med tre punkter → Ladda ner diagnostik. Den innehåller inställningar, status och antal aktiviteter, men inga lösenord, token eller aktivitetstitlar.

## Administrativa sidor

Med användarnamn och lösenord läser integrationen också:

- **Gratis-SMS kvar** (köpta SMS som attribut) från kontrollpanelens SMS-sida. Visar *okänd* om inloggningen saknar administratörsrättigheter. Sensorn är avstängd som standard. SMS-sidan är stor (över 1 MB) och hämtas bara när sensorn är påslagen: högst en gång per vecka, och direkt efter att `svenskalag.send_sms` har skickat.
- **Kallelser att svara på** från *Mina sidor › Kallelser*: summan av obesvarade kallelser för alla personer på kontot (du själv och kopplade barn). Attributet `per_person` visar antalet per person, med namnen som de står på sidan (till exempel "Till mig" och barnens förnamn). Kräver ingen administratörsrättighet. Namn läses inte. Sidan gäller hela inloggningen, så den hämtas en gång och delas av inloggningens lag.

## Deltagare och ledare

Sensorerna *Anmälda nästa träning* och *Anmälda nästa match* har attributen `players` och `leaders`, som delar upp de anmälda i spelare och ledare (spelare är alla utom ledare, samma definition som Svenskalags eget formulär för kallelser). Uppdelningen bygger på medlemstypen i närvarosidans data och kräver att varje person där har ett medlemstyp-fält. Om sajten inte visar det blir attributen `null`, medan totalantalet (sensorns state) fortsätter att visas som vanligt.

Vid inloggning med användarnamn och lösenord har aktiviteter inom 7 dagar även attributet `member_replies`: varje person på kontot som är kallad (du själv och kopplade barn) med sitt svar, `yes`, `no` eller `unanswered`. Det läses från aktivitetens sida högst en gång per dygn per aktivitet. Namnen visas som på sajten och hamnar inte i loggar eller diagnostik.

## Kalender

Kalendern visar aktiviteter 180 dagar framåt som standard. Ändra det under integrationens *Konfigurera*, 14–365 dagar. Ett kortare fönster ger färre sidhämtningar (en per månad). Vid webbinloggning läses närvaro och kallelsedetaljer bara för de aktiviteter/serier som ligger inom 4 veckor, eftersom vardera kräver ett eget anrop. Längre fram visas kalenderhändelsen utan antal anmälda, och kallelsedatumet kommer då från aktivitetssidans egna uppgifter istället för utskickslistan (något mindre exakt, men kräver inget extra anrop).

Platshållare i kalendern som säger att aktiviteten inte blir av, till exempel *Sportlov – inget scoutmöte*, *Ingen träning* eller *Träning inställd*, räknas som inställda. De visas i kalendern men räknas inte som nästa möte, träning eller aktivitet.

Kallelse och antal anmälda visas i kalenderhändelsens beskrivning när de är kända. Kallelsedatum, mottagare och planerade automatiska kallelser läses från sajtens utskickslista per serie (`inviteRows`) när aktiviteten ligger inom 4 veckor, annars från serien på aktivitetssidan. Visas ingen kallelse har den inte registrerats där.

## Utveckling och tester

Två testsviter, som körs var för sig:

- `tests/` – snabba enhetstester där Home Assistant ersätts av stubbar. Körs med `uv sync --group test && uv run pytest`.
- `scripts/release_notes.py` – plockar ut versionens avsnitt ur `CHANGELOG.md` till releasens anteckningar. Körs av `release.yml` efter att zippen laddats upp. Rubriken kan vara `## 0.3.8`, `## v0.3.8` eller `## [0.3.8] - datum`. Saknas filen eller avsnittet behålls GitHubs automatiska anteckningar.
- `scripts/live_check.py` – kontrollerar varje månad (arbetsflödet *Svenskalag live check*, går också att köra för hand) att de publika sidorna integrationen läser fortfarande ser ut som väntat: föreningssökningen, en förenings laglista, en lagkalender (idrott och typfilter) och att sidor utan inloggning inte ser inloggade ut. Ingen inloggning och inga hemligheter. Kör lokalt med `python scripts/live_check.py` (kräver aiohttp).
- `tests_ha/` – integrationstester mot en riktig Home Assistant via [pytest-homeassistant-custom-component](https://github.com/MatthewFlamm/pytest-homeassistant-custom-component): config flow, reauth, options, lag (subentries), uppsättning av posten, entiteter, statistik, felhantering och repairs. Kräver en nyare Python (se `tests.yml`):

  ```bash
  uv venv --python 3.14 .venv-ha
  uv pip install --python .venv-ha -r requirements_test_ha.txt
  .venv-ha/bin/python -m pytest tests_ha
  ```

Ingen av sviterna går mot Svenskalag på riktigt; alla anrop mockas och testdata är påhittad.
