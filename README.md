# Svenskalag för Home Assistant

Read-only integration mot Svenskalags officiella API. Hämtar dina kommande aktiviteter (träningar, matcher, m.m.) och visar dem i Home Assistant.

## Entiteter

| Entitet | Typ | Beskrivning |
|---|---|---|
| Nästa aktivitet | Sensor (timestamp) | Starttid för nästa aktivitet. Detaljer som titel, lag, motståndare, plats och samling finns som attribut. |
| Kommande aktiviteter | Sensor | Antal kommande, ej inställda aktiviteter i hela kalenderfönstret (ca 180 dagar). |
| Svar krävs | Binär sensor | På när det finns en kallelse utan svar och svarsfristen inte har gått ut. Listar aktiviteterna med länk till svarssidan. |
| Kallelse saknas | Binär sensor | På när en kommande aktivitet inom 14 dagar saknar en utskickad kallelse. Listar aktiviteterna med titel, typ och planerat utskicksdatum (om känt). Går igenom *alla* kommande aktiviteter, inte bara nästa träning/match. |
| Poäng (aktuell säsong) | Sensor | Poäng i den aktuella säsongen, från lagets egen statistiksida. Matcher, vinster, oavgjorda, förluster, segrar efter förlängning och målskillnad som attribut. Okänt innan säsongen har någon poäng. |
| Aktiviteter | Kalender | Alla aktiviteter i Home Assistants kalender, inställda och flyttade markeras i titeln. |

## Installation

### Via HACS (eget repo)
1. I HACS: Integrationer → menyn uppe till höger → Anpassade arkiv.
2. Lägg till din repo-URL, kategori *Integration*.
3. Installera *Svenskalag* och starta om Home Assistant.

### Manuellt
Kopiera mappen `custom_components/svenskalag` till `config/custom_components/` och starta om.

## Koppla

### Användarnamn och lösenord (rekommenderas för lag)

1. Lägg till integrationen och välj *Användarnamn och lösenord*. Ange sajtens adress (till exempel `www.ingaroif.se`), användarnamn och lösenord.
2. Välj det första laget i listan, som hämtas från föreningens offentliga meny. Inloggningen kontrolleras mot det laget.
3. Fler lag lägger du till med **Lägg till lag** på integrationens sida. Den listan hämtas inloggad och innehåller även dolda och interna sidor (markerade). Saknas laget i listan, eller går listan inte att läsa, skriver du lagets slug själv, till exempel `ingaroif-innebandy-innebandyp2015`. Slugen finns i lagets adress.
4. Varje lag visas som en undergrupp under inloggningen, med egna entiteter och statistik.

Lägg gärna till nya lag senare på samma sätt. Lag som redan är tillagda kan inte läggas till igen.

### Personnyckel (API)

1. Skapa en personnyckel under *Kopplingar till andra tjänster* i Svenskalag. Nyckeln börjar med `slc_`.
2. Lägg till integrationen och välj *Personnyckel (API)*. En personnyckel ger en enda post utan lag.

## Uppdateringar

- Data hämtas med det inställda intervallet (standard 12 timmar), plus en extra gång en timme före varje aktivitets start, vid start och vid slut.
- Vid inloggning med användarnamn och lösenord sparas aktivitetssidorna (tid, plats, inställd) mellan uppdateringarna: de hämtas om högst en gång per dygn för aktiviteter inom 7 dagar och en gång per vecka för övriga. En ändring eller inställd aktivitet längre fram kan alltså synas först efter upp till en vecka. Närvaro och kallelser för aktiviteter inom 4 veckor läses högst en gång per dygn, plus en timme före start, vid start och vid slut.
- Kalendersidorna för innevarande och nästa månad läses vid varje uppdatering, senare månader högst en gång per vecka.
- De sparade aktivitetssidorna ligger kvar efter omstart (i Home Assistants `.storage`, utan namn på personer). Första gången, när inget finns sparat, läses bara sidorna för innevarande och nästa månad så att Home Assistants uppstart inte fördröjs; resten hämtas i en extra uppdatering 2 minuter senare.

## Begränsningar

- Integrationen kan inte svara på kallelser. API:et har ingen skrivfunktion för svar, så svar görs i Svenskalag (länken finns i attributet `reply_url`).
- Medlemslistor (`/members`) och inställningar för medlemsperioder ingår inte. De kräver andra nycklar och riktar sig till föreningsadministratörer.
- Om nyckeln återkallas visas en omautentiseringsförfrågan i Home Assistant.
- Senaste nyheten och Poäng (aktuell säsong) kräver inloggning med användarnamn och lösenord – de finns inte med en personnyckel.

## Exempel: automation

```yaml
automation:
  - alias: Påminnelse om svar på kallelse
    trigger:
      - platform: state
        entity_id: binary_sensor.svenskalag_svar_kravs
        to: "on"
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
            {{ a.title }} ({{ as_datetime(a.start).strftime('%-d %B kl. %H:%M') }})
            {% endfor %}
    mode: single
```

Fönstret (hur många dagar innan en aktivitet som räknas som "för sent") är satt till 14 dagar i integrationen. Hör av dig om du vill ha det konfigurerbart istället.

## Felsökning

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

## Kalender

Kalendern visar aktiviteter ett helt säsongsfönster framåt, cirka 180 dagar. Vid webbinloggning läses närvaro och kallelsedetaljer bara för de aktiviteter/serier som ligger inom 4 veckor, eftersom vardera kräver ett eget anrop. Längre fram visas kalenderhändelsen utan antal anmälda, och kallelsedatumet kommer då från aktivitetssidans egna uppgifter istället för utskickslistan (något mindre exakt, men kräver inget extra anrop).

Kallelse och antal anmälda visas i kalenderhändelsens beskrivning när de är kända. Kallelsedatum, mottagare och planerade automatiska kallelser läses från sajtens utskickslista per serie (`inviteRows`) när aktiviteten ligger inom 4 veckor, annars från serien på aktivitetssidan. Visas ingen kallelse har den inte registrerats där.

## Utveckling och tester

Två testsviter, som körs var för sig:

- `tests/` – snabba enhetstester där Home Assistant ersätts av stubbar. Körs med `uv sync --group test && uv run pytest`.
- `tests_ha/` – integrationstester mot en riktig Home Assistant via [pytest-homeassistant-custom-component](https://github.com/MatthewFlamm/pytest-homeassistant-custom-component): config flow, reauth, options, lag (subentries), uppsättning av posten, entiteter, statistik, felhantering och repairs. Kräver en nyare Python (se `tests.yml`):

  ```bash
  uv venv --python 3.14 .venv-ha
  uv pip install --python .venv-ha -r requirements_test_ha.txt
  .venv-ha/bin/python -m pytest tests_ha
  ```

Ingen av sviterna går mot Svenskalag på riktigt; alla anrop mockas och testdata är påhittad.
