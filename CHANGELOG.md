# Ändringslogg

Versionsrubrikerna används av `release.yml` som anteckningar för respektive GitHub-release. Äldre versioner än 0.3.2 finns bara i GitHubs releaser.

## [Unreleased]

## [0.3.12] - 2026-12-31

### Tillagt
- SMS kan skickas till en enskild medlem (`recipient_type: member` med `member_user_id`).
  Medlemmen måste finnas i lagets SMS-lista, annars skickas inget.

### Rättat
- Tjänsterna `send_sms` och `reply` registrerades med lambda, så Home Assistant
  körde aldrig handlern. Nu registreras en wrapper som awaitas.

## [0.3.11] - 2026-12-29

### Rättat
- Tjänsterna `send_sms` och `reply` gav ett internt fel (AttributeError) för ett lag vars inloggning inte startat eller var avladdad; nu ges *laget hittades inte*.
- Diagnostik gick inte att hämta för en inloggning som inte startat.
- Ärendet om oläsbara sidor under *Reparationer* tas bort när inloggningen laddas ur eller tas bort.
- *Kallelse saknas* slog på för alla kommande aktiviteter på lag där kontot inte är administratör (kallelserna syns inte där). Sensorn visar nu okänt för sådana lag.
- Tjänsten `send_sms` misslyckades med *Kunde inte läsa medlemslistan* när sajtens session hade gått ut sedan senaste uppdateringen (det vanliga fallet). Nu loggar den in igen först.
- Ett trasigt JSON-svar från personnyckelns API gav ett oväntat fel med stackspår; nu ett vanligt uppdateringsfel.

## [0.3.10] - 2026-12-28

### Övrigt
- README har märken för Home Assistant-version, release, HACS, tester, installationer och Svenskalags API, och en knapp för att lägga till repot i HACS.
- Ruff, formatkontroll och mypy körs i samma jobb som enhetstesterna; `quality.yml` är borttagen.

## [0.3.9] - 2026-12-27

### Rättat
- Närvarosidan hämtas inte för lag där kontot inte är administratör (sajten svarar då med *Aktiviteten är borttagen*). Det sparar ett anrop per aktivitet och tar bort en felaktig varning.
- En aktivitet utan anmälningslista ger inte längre en varning; det gör det bara om ingen sida har listan.
- Aktiviteter med *inställd* i titeln hämtar inte närvarosidan.

## [0.3.8] - 2026-12-24

### Nytt
- Tjänsten `svenskalag.reply` svarar på kallelser (Kommer, Kan ej, ta tillbaka svaret) för någon i familjen.
- Inställningen *Tillåt tjänster från automationer* låter `send_sms` och `reply` köras från automationer. Den är avstängd från början och gäller per inloggning.
- *Obesvarade kallelser* fungerar med användarnamn och lösenord och listar vem i familjen som inte har svarat. Aktivitetssensorerna har fått attributet `activity_id`.
- Releasens anteckningar hämtas från den här filen.
- Ett ärende under *Reparationer* visas när ett lags sidor inte går att läsa (troligen ändrad sajt). Det försvinner när sidorna går att läsa igen.
- En hämtning som misslyckas på grund av nätverksfel, tidsgräns eller serverfel (5xx) görs om en gång efter 2 sekunder. Inloggning, SMS och svar på kallelser görs aldrig om.

### Ändrat
- Platshållare som *Sportlov – inget scoutmöte* eller *Träning inställd* räknas som inställda.
- Lagen startar parallellt. Varje lag har egna kakor men delar Home Assistants anslutningar.
- `recorder` är inte längre ett krav; statistiken hoppas över om den saknas.
- Kräver Home Assistant 2025.10 eller senare.
- Kalenderhändelser utan sluttid får 30 minuter, och kalendervyn visar händelser som överlappar det valda intervallet.
- Inloggning, sidhämtning och sparade kakor ligger i den nya modulen `web_auth.py`. Beteendet är oförändrat.
- Ett lags sparade sidor och kakor raderas när laget tas bort från inloggningen.

### Rättat
- Återautentisering laddar inte om posten två gånger. Det är varnat för sedan Home Assistant 2026.6 och ger fel från 2026.12.

## [0.3.7] - 2026-12-22

### Ändrat
- `web_client.py` är uppdelad i `web_pages`, `web_calendar`, `web_activity` och `web_search`. Beteendet är oförändrat.
- Personnycklar utan namn heter *Svenskalag* i stället för *Okänd*, och krockar inte längre med varandra.

### Rättat
- Kalenderns beskrivning visar inte längre det egna laget, visar samlingen bara när den är före start och skriver datum med siffror.
- Datumformatet fungerar på Home Assistant OS (musl).

## [0.3.6] - 2026-12-21

### Rättat
- Kalendern skapades inte i nyare Home Assistant, eftersom `initial_color` saknades i beskrivningen.

## [0.3.5] - 2026-12-20

### Nytt
- Fönstren för kalendern (standard 180 dagar) och *Kallelse saknas* (standard 14 dagar) går att ställa in under *Konfigurera*.
- Formuläret för att autentisera igen visar vilken inloggning det gäller.
- Månatliga körningar av hassfest och HA-testerna, och en månatlig kontroll av de publika sidorna (`scripts/live_check.py`).

### Ändrat
- Binärsensorn *Svar krävs* är borttagen. Den gamla entiteten tas bort automatiskt.
- *Poäng (aktuell säsong)* är avstängd från början.
- Nyhets- och statistiksidan hämtas inte när deras sensor är avstängd.
- Felmeddelanden går att översätta.

## [0.3.4] - 2026-12-19

### Ändrat
- Inbjudningar hämtas en gång per typ och uppdatering i stället för en gång per aktivitet.
- *Lägg till lag* använder inloggningen som redan är igång.
- Statistiksidan hämtas bara för lagidrotter.
- Debug-loggen visar lagtypen.

## [0.3.3] - 2026-12-18

### Nytt
- Lagets typ känns igen: lagidrott, scoutkår eller övrig idrott. Typen avgör vilka sensorer som är på från början.
- Nya sensorer: *Nästa möte* och *Nästa tävling*.

### Ändrat
- Träningssensorerna räknar inte längre möten och tävlingar.

## [0.3.2]

### Nytt
- Familjens egna svar (`member_replies`) på aktiviteter inom 7 dagar.
- Inloggningen sparas mellan omstarter.
- Föreningssökning vid inloggning, och stöd för föreningar under `www.svenskalag.se/<förening>`.

### Ändrat
- Inloggning som förälder, utan administratörsrättigheter, läser aktiviteter från kalendern. Samling, antal kallade och anmälda hämtas från aktivitetssidan.
- Aktivitetens typ gissas från titeln när den saknas.
