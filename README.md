# BMW laadkosten (Liantis Lia)

Home Assistant-integratie die elke maand je **thuisladen** uit BMW CarData haalt, er een PDF van maakt en die als onkost indient in **Liantis Lia**.

> **Lees dit eerst**
> - Dit is **geen officieel product** van BMW of Liantis. Voor Lia wordt de web-API gebruikt die de website zelf gebruikt. Die kan zonder waarschuwing veranderen; kijk ook de gebruiksvoorwaarden na.
> - De PDF is een eigen overzicht op basis van BMW-gegevens, **niet** de export uit de BMW-app. Spreek met je werkgever af dat dit aanvaard wordt.
> - Jij blijft verantwoordelijk voor wat er wordt ingediend. Begin met automatisch indienen **uit**.

## Wat het doet

1. Op de ingestelde dag (standaard de 2e) de laadsessies van de vorige maand ophalen.
2. Enkel sessies op je **thuisadres** aanrekenen, aan het tarief dat jij instelt.
3. Een PDF op 1 A4 maken (`MM-JJJJ power export <naam>.pdf`).
4. Controleren, en bij twijfel **niets** indienen.
5. Indienen in Lia, daarna de aangifte en bijlage teruglezen en vergelijken.
6. Je verwittigen, bij succes én bij problemen.

## Vereisten

- Home Assistant 2025.8 of nieuwer. Vanaf 2026.11 zit de **Marketplace** ingebouwd; bij oudere versies heb je [HACS](https://hacs.xyz) nodig.
- Een (gratis) **GitHub-account**: nodig om een repository via een link toe te voegen.
- Een BMW waarvan jij **hoofdgebruiker** bent in MyBMW, en een EU-account.
- Een Liantis-login met **gebruikersnaam en wachtwoord** (itsme/eID werkt niet automatisch), met de module Onkosten.

## Instellen

### 1. BMW CarData-client aanmaken

1. Meld je aan op de MyBMW-website van je land (bv. `bmw.be` → MyBMW).
2. Kies je wagen → **BMW CarData**. Lees en aanvaard de voorwaarden.
3. Onder *Technische toegang tot BMW CarData* → **CarData-client aanmaken**.
4. Vink **Toegang tot de CarData API aanvragen** aan.
5. Kopieer de **Client-ID**. Wacht een paar minuten voor je verdergaat.

Klik **niet** op "Apparaat authenticeren": dat doet de integratie.

### 2. De integratie installeren

**Home Assistant 2026.11 of nieuwer (Marketplace)** - je moet beheerder zijn:

1. **Instellingen → Marketplace**.
2. Rechtsboven **Add from link** (toevoegen via link).
3. Vul in: `https://github.com/amandoippel/ha-bmw-laadkosten` → **Add**. Vraagt hij een type, kies **Integration**.
4. Vraagt de Marketplace om GitHub te koppelen: volg de stappen (aanmelden met een code).
5. Open **BMW laadkosten** en installeer.
6. **Herstart** Home Assistant.
7. **Instellingen → Apparaten & diensten → Integratie toevoegen → BMW laadkosten**.

**Ouder (HACS):** HACS → menu rechtsboven → *Aangepaste repositories* → dezelfde link, type *Integratie* → installeren, herstarten, integratie toevoegen.

### 3. De wizard

1. Plak de client-ID.
2. Open de BMW-link, meld je aan, en klik daarna op *Verzenden* (de link is 5 minuten geldig).
3. Vul je Lia-gebruikersnaam en -wachtwoord in.
4. Vul de instellingen in:

| Instelling | Uitleg |
|---|---|
| Nummerplaat | komt op de PDF en in de omschrijving |
| Naam | komt in de bestandsnaam |
| Wagen | optioneel |
| Thuisadres | kies uit de adressen die BMW kent; **enkel dit adres wordt vergoed** |
| Naam thuislocatie | tekst in de PDF |
| Tarief (EUR/kWh) | BMW geeft dit niet door. Vraag het aan je werkgever en pas het aan als het wijzigt |
| Dag en tijdstip | dag 1 tot 8 van de maand |
| Omschrijving | standaard `Opladen {nummerplaat}`; `{maand}` kan ook |
| Onkostentype | standaard `MISC_EXPENSES` (Diverse onkosten) |
| Maximumbedrag | hoger wordt nooit ingediend |
| Melding via | bv. `notify.mobile_app_mijn_gsm` |
| Automatisch indienen | uit = enkel PDF en melding |

Later aanpassen: **Configureren** bij de integratie.

### 4. Eerst testen

1. Druk op **Voorbeeld vorige maand**. Er wordt niets ingediend, maar aanmelden bij Lia en de dubbelcontrole worden wel getest.
2. Open de PDF via de melding en vergelijk met de BMW-app.
3. Klopt alles, zet dan **Automatisch indienen** aan.

Een specifieke maand kan via de actie `bmw_laadkosten.run`:

```yaml
action: bmw_laadkosten.run
data:
  month: "2026-10"
  submit: false   # true = echt indienen
```

## Updates

Verandert BMW of Liantis iets, dan verschijnt de aangepaste versie als update onder **Instellingen → Updates**. Installeren en Home Assistant herstarten volstaat; je instellingen blijven behouden.

**Volledig automatisch** (aanbevolen als je er niet naar wil omkijken):

[![Blueprint importeren](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Famandoippel%2Fha-bmw-laadkosten%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fbmw_laadkosten%2Fauto_update.yaml)

1. Importeer de blueprint en maak er een automatisering van.
2. Kies de update-entiteit van BMW laadkosten en een tijdstip, bv. 's nachts.

Let op: Home Assistant **herstart** dan vanzelf, en code van de beheerder van deze repository wordt zonder jouw nazicht uitgevoerd, met toegang tot je Home Assistant. Zet dit enkel aan als je die beheerder vertrouwt.

Nieuwe versies worden niet meteen gezien: de Marketplace controleert toegevoegde repositories ongeveer om de 48 uur.

### Een nieuwe versie uitbrengen (beheerder)

Verhoog `version` in `custom_components/bmw_laadkosten/manifest.json` en push naar `main`. Slagen alle tests, dan maakt GitHub zelf de release.

## Wanneer er niets wordt ingediend

- de maand is niet afgelopen, of BMW geeft niet alle gegevens;
- een sessie mist energie of locatie;
- er is geen enkele thuissessie, of het bedrag is hoger dan je maximum;
- Lia heeft al een aangifte voor die maand (zelfde omschrijving en bedrag, of de maand in de bestandsnaam/omschrijving, bv. `10-2026`);
- aanmelden mislukt of Liantis vraagt een extra stap.

Bij een fout probeert de integratie het dagelijks opnieuw, tot 20 dagen na de run-dag (niet na een geweigerde aanmelding). Raakt de verbinding weg **tijdens** het indienen, dan krijgt de maand de status *onzeker*: er wordt niet automatisch opnieuw ingediend. Kijk dan zelf in Lia.

> Heb je een maand al met de hand ingediend met een andere omschrijving en bestandsnaam, dan herkent de dubbelcontrole die mogelijk niet. Zet in dat geval `04-2026` (de betreffende maand) in de bestandsnaam of omschrijving.

## Beperkingen

- BMW CarData gaat ongeveer **60 dagen** terug (vastgesteld door te testen) en laat 50 verzoeken per dag toe.
- Nieuwe CarData-clients geven bij het koppelen soms enkele keren een fout; opnieuw proberen helpt meestal, anders de client wissen en opnieuw aanmaken.
- Sessies met onvolledige meetgegevens worden meegeteld en apart vermeld.
- De BMW-koppeling wordt automatisch ververst. Staat Home Assistant langer dan twee weken uit, dan moet je opnieuw koppelen.

## Waar staan je gegevens?

- Wachtwoord en BMW-tokens staan in de configuratie van Home Assistant (`.storage/core.config_entries`). Home Assistant **versleutelt dat bestand niet**: wie bij je configuratiemap of een onversleutelde back-up kan, kan ze lezen. Gebruik versleutelde back-ups, tweestapsverificatie op Home Assistant en een uniek wachtwoord.
- De PDF's staan in `config/bmw_laadkosten/`, niet in `www`. De link in een melding werkt 7 dagen **zonder aanmelden**; deel hem niet.
- Er gaat niets naar derden behalve naar BMW en Liantis.

## Ontwikkelen

```bash
pip install aiohttp reportlab pypdf pytest && pytest
pip install pytest-homeassistant-custom-component && pytest tests_ha -c /dev/null --rootdir . --asyncio-mode=auto
```
