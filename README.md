# Svenskalag för Home Assistant

Read-only integration mot Svenskalags officiella API. Hämtar dina kommande aktiviteter (träningar, matcher, m.m.) och visar dem i Home Assistant.

## Entiteter

| Entitet | Typ | Beskrivning |
|---|---|---|
| Nästa aktivitet | Sensor (timestamp) | Starttid för nästa aktivitet. Detaljer som titel, lag, motståndare, plats och samling finns som attribut. |
| Kommande aktiviteter | Sensor | Antal kommande, ej inställda aktiviteter de närmaste 60 dagarna. |
| Svar krävs | Binär sensor | På när det finns en kallelse utan svar och svarsfristen inte har gått ut. Listar aktiviteterna med länk till svarssidan. |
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
2. Integrationen visar nu inloggningen. Lägg till varje lag med **Lägg till lag** i integrationens sida och ange lagets slug, till exempel `ingaroif-innebandy-innebandyp2015`. Slugen finns i lagets adress.
3. Varje lag visas som en undergrupp under inloggningen, med egna entiteter och statistik.

Lägg gärna till nya lag senare på samma sätt. Lag som redan är tillagda kan inte läggas till igen.

### Personnyckel (API)

1. Skapa en personnyckel under *Kopplingar till andra tjänster* i Svenskalag. Nyckeln börjar med `slc_`.
2. Lägg till integrationen och välj *Personnyckel (API)*. En personnyckel ger en enda post utan lag.

## Begränsningar

- Integrationen kan inte svara på kallelser. API:et har ingen skrivfunktion för svar, så svar görs i Svenskalag (länken finns i attributet `reply_url`).
- Medlemslistor (`/members`) och inställningar för medlemsperioder ingår inte. De kräver andra nycklar och riktar sig till föreningsadministratörer.
- Om nyckeln återkallas visas en omautentiseringsförfrågan i Home Assistant.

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

### Få anmälda till nästa match

Notis om färre än 9 deltagare är anmälda 6 dagar före match. Bygger på sensorn *Deltagare anmälda nästa match* och dess attribut `starts_at` och `title`.

```yaml
automation:
  - alias: Få anmälda till nästa match (6 dagar kvar)
    description: Notis om färre än 9 deltagare är anmälda 6 dagar före match
    trigger:
      - platform: time
        at: "18:00:00"
    condition:
      - condition: template
        value_template: >
          {% set match_time = state_attr('sensor.svenskalag_deltagare_anmalda_nasta_match', 'starts_at') %}
          {{ match_time is not none and
             (as_datetime(match_time).date() - now().date()).days == 6 }}
      - condition: numeric_state
        entity_id: sensor.svenskalag_deltagare_anmalda_nasta_match
        below: 9
    action:
      - action: notify.mobile_app_din_telefon
        data:
          title: "Få anmälda till matchen"
          message: >
            Bara {{ states('sensor.svenskalag_deltagare_anmalda_nasta_match') }} deltagare
            anmälda till matchen {{ state_attr('sensor.svenskalag_deltagare_anmalda_nasta_match', 'title') }}
            om 6 dagar ({{ as_datetime(state_attr('sensor.svenskalag_deltagare_anmalda_nasta_match', 'starts_at')).strftime('%-d %B kl. %H:%M') }}).
```

Triggern kör varje dag klockan 18:00 och kontrollerar om matchen är exakt 6 dagar bort. `numeric_state`-villkoret kräver att sensorn har ett tal, så det slår inte till om värdet är okänt.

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

Med användarnamn och lösenord läser integrationen också några siffror från kontrollpanelens SMS-sida: gratis-SMS kvar (köpta SMS finns som attribut), nya ansökningar och kallelser att svara på. Sensorerna visar *okänd* om inloggningen saknar administratörsrättigheter.

## Deltagare och ledare

Sensorerna för nästa träning och match delar nu upp de anmälda i deltagare och ledare, där deltagare är alla utom ledare (samma definition som Svenskalags eget formulär för kallelser). Uppdelningen bygger på medlemstypen i närvarosidans data och kräver att varje person där har ett medlemstyp-fält. Om sajten inte visar det blir uppdelningen okänd, medan totalantalet fortsätter att visas som vanligt.

## Kalender

Kalendern visar aktiviteter ett helt säsongsfönster framåt, cirka 180 dagar. Närvaro läses för de aktiviteter som ligger inom 60 dagar, eftersom den kräver ett eget anrop per aktivitet. Längre fram visas kalenderhändelsen utan antal anmälda.

Kallelse och antal anmälda visas i kalenderhändelsens beskrivning när de är kända. Kallelsedatum, mottagare och planerade automatiska kallelser läses från sajtens utskickslista per serie (`inviteRows`), samma källa som kallelsens status på sajten. Visas ingen kallelse har den inte registrerats där.
