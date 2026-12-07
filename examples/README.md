# Exempel

| Fil | Vad den gör |
|---|---|
| `spelare_mal_assist_blueprint.yaml` | Blueprint: notis när vald spelare gör mål eller assist |
| `spelare_mal_assist.yaml` | Samma sak som vanlig automation |
| `slutsignal_och_mal.yaml` | Notis vid slutsignal, blinka lampa vid mål |
| `dashboard_kort.yaml` | Dashboardkort: nästa och pågående match, senaste resultat, tabell och uppdateringsknapp |
| `notis_alla_lag.yaml` | Notis för alla lag och hallar: avspark, mål, assist, utvisning, periodpaus, slutsignal, matchändring |
| `notis_handelseentitet.yaml` | Mål och slutsignal via händelseentiteterna (går även att bygga i automationsredigeraren) |
| `matchandring.yaml` | Notis när en match flyttas, byter hall, ställs in eller skjuts upp |

Blueprinten kopieras till `config/blueprints/automation/innebandy/`. Övriga
filer klistras in via YAML-läget i automationsredigeraren.

## Spelare: mål eller assist

Under pågående match hämtar integrationen matchens händelser och skickar
ett Home Assistant-event för varje nytt mål, ett för målskytten och ett för
den som assisterade:

```yaml
event_type: innebandy_match_event
data:
  type: goal          # goal | assist (även penalty, match_started, period_ended, period_started, match_ended)
  player: "Spelare Test"
  player_id: 333333
  team: "Testlag A"
  match: "Testlag A – Testlag B"
  match_id: 1
  event_id: 10
  score: "2 – 1"
  period: 2
  time: "04:07"
  penalty: null       # utvisningens namn för type: penalty
```

Varje mål skickas bara en gång. Mål som redan fanns när Home Assistant
startade skickas inte. Eventen kommer bara för matcher som integrationen
bevakar, alltså hallens eller lagets matcher.

Testa: Utvecklarverktyg → Händelser → lyssna på `innebandy_match_event`.

Spelar-ID: sök på spelaren på stats.innebandy.se – ID:t står i adressen.
ID är säkrare än namn om två spelare heter likadant.

## Fördröjning
Under pågående match pollas API:et var 30:e sekund, så notisen kan komma
upp till ungefär 30 sekunder efter att målet registrerats i Ibis.
