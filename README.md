<img src="custom_components/bieralarm/brand/icon@2x.png" width="128" align="right" alt="">

# BierAlarm

[![Home Assistant Marketplace](https://img.shields.io/badge/Home%20Assistant-Marketplace-41BDF5.svg?logo=homeassistant&logoColor=white)](https://www.home-assistant.io/integrations/marketplace/)
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2025.8%2B-18BCF2.svg?logo=homeassistant&logoColor=white)](https://www.home-assistant.io/)
[![Integration](https://img.shields.io/badge/Typ-Integration-blue.svg)](#installation)
[![Version](https://img.shields.io/github/v/release/Urtyp50/BierAlarm?filter=v*&label=Version)](https://github.com/Urtyp50/BierAlarm/releases)

Home-Assistant-Integration, die **Bieraktionen** in den Flugblättern österreichischer Supermärkte findet. Sie zeigt sie in einer eigenen Seite in der Seitenleiste an und schlägt Alarm, wenn deine Lieblingsmarke in Aktion ist oder der Literpreis unter dein Limit fällt.

## Screenshots

| Home Assistant (Dashboard-Karte) | App: Übersicht | App: Aktionen und Alarme |
|---|---|---|
| <img src="docs/screenshots/home-assistant.png" width="260" alt="BierAlarm-Karte in Home Assistant"> | <img src="docs/screenshots/app-uebersicht.png" width="260" alt="BierAlarm-App mit Umkreis-Karte"> | <img src="docs/screenshots/app-alarme.png" width="260" alt="BierAlarm-App mit Preis-Alarm und Sorten"> |

Beispielort: Stephansplatz, Wien. Die App sieht auf iPhone und Android gleich aus.

## Was es kann

| Markt | Quelle | KI nötig? |
|---|---|---|
| PENNY | Bier-Kategorie auf penny.at (strukturierte Daten) | Nein |
| Lidl | Bieraktion-Kategorie auf lidl.at, je Region (Ost/West/Süd) | Nein |
| MPREIS | Seite „Bier in Aktion“ auf mpreis.at | Nein |
| BILLA / BILLA PLUS | PDF-Flugblatt von billa.at, gelesen über die Anordnung auf der Seite | Nein |
| INTERSPAR | PDF-Download des Regional-Flugblatts auf flugblatt.interspar.at | Nein |
| HOFER | PDF-Download des Katalogs auf katalog.hofer.at (diese und nächste Woche). Das PDF (ca. 45 MB) wird nur geladen, wenn laut Seitentext Bier drin ist, und dann einmal pro Woche. | Nein |
| Eigene Flugblätter | Beliebige PDF-Links (nur `https://`, bis 30 MB und 80 Seiten) | Nur wenn die Anordnung nicht erkannt wird |

- **Preis pro 20er-Kiste**: Jede Aktion wird auf 20 × 0,5 l (10 Liter) umgerechnet, damit Dosen, Träger und Kisten vergleichbar sind (ohne Pfand)
- **Seitenleiste „BierAlarm“**: alle Aktionen als Karten, sortierbar nach Kistenpreis, Preis, Rabatt oder Ablauf, mit Filter nach Markt und Suche
- **Sensoren**: `sensor.bieralarm_bieraktionen` (Anzahl plus Liste), `sensor.bieralarm_bester_preis_pro_20er_kiste` und `sensor.bieralarm_bester_literpreis`
- **Umkreis** (`number.bieralarm_radius`, auch in der Karte mit − / + änderbar): nur Märkte mit einer Filiale im Umkreis (z. B. 7 km) um den Standort aus den Home-Assistant-Einstellungen. Die Filialen kommen einmal pro Woche von OpenStreetMap; dabei wird nur ein grob gerundeter Bereich abgefragt. Für die Adresse des Startpunkts in der Karte geht einmalig eine auf ca. 100 m gerundete Position an OpenStreetMap (Nominatim).
- **Preis-Alarm** (`number.bieralarm_alarm_below_crate_price`): Glocke und Benachrichtigung, wenn eine 20er-Kiste höchstens so viel kostet. 0 = nur die gewählten Sorten.
- **Sorten-Schalter**: `switch.bieralarm_alarm_zipfer_urtyp`, `switch.bieralarm_alarm_zipfer_marzen` usw., ein Schalter pro Biersorte: an = benachrichtigen. Jeder Schalter zeigt das Produktfoto der letzten Aktion dieser Sorte. Sie sind mit *Lieblingsmarken* in den Einstellungen verbunden. Dort trägst du auch eigene Sorten ein; nur die Marke (z. B. `Zipfer`) heißt alle Sorten.
- **Rabatt auf alle Biere**: Aktionen wie „bis zu 25 % auf Bier“ oder „… auf alle Getränke“ erscheinen als Banner in Karte und Seitenleiste, mit Tagen und Bedingungen, und lösen einmal eine Benachrichtigung aus, wenn du Sorten oder einen Preis-Alarm gewählt hast. Gesucht wird bei allen Märkten: in den PDF-Flugblättern (BILLA, BILLA PLUS, INTERSPAR, HOFER, eigene PDFs) als Text oder als große Prozentzahl neben „BIER“, und auf den Seiten von PENNY, Lidl und MPREIS als Text. Steht eine Aktion nur als Bild im Flugblatt, wird sie nicht erkannt.
- **Alkoholgehalt** in % vol bei jeder Aktion: aus den Angaben des Markts, sonst ein typischer Wert der Sorte (in der Karte mit „ca.“ markiert)
- **Filter für Dashboards**: `text.bieralarm_filter` (Suchtext, z. B. `Urtyp`) und `select.bieralarm_store_filter` (Markt)
- **Alarm**: Benachrichtigung über eine `notify`-Entität (z. B. dein Handy) oder als Home-Assistant-Meldung. Jede Aktion wird nur einmal gemeldet.
- **Events** `bieralarm_new_deal` (neue Bieraktion) und `bieralarm_new_promo` (Rabatt auf alle Biere) für eigene Automationen
- **Aktion** `bieralarm.refresh`, optional mit `reanalyse: true`, damit alle PDFs neu gelesen werden (nur für Admins, weil dabei große PDFs geladen und eventuell kostenpflichtige KI-Anfragen gestellt werden)

### So werden PDF-Flugblätter gelesen

1. BierAlarm lädt das PDF und liest Text samt Position auf der Seite, ganz ohne KI.
2. Jeder Biername wird dem großen Preis darunter zugeordnet, dazu Packung, Aktion („6+6“, „-39 %“) und Normalpreis. Gültig-von/bis kommt von der Seite („von Do, 19.11. bis Mi, 25.11.“ oder „Am Fr. 4.12. & Sa. 5.12.“), sonst vom Titelblatt. Hat eine Kachel einen „Do, Mo – Mi“- und einen „Fr & Sa“-Preis, werden beide als eigene Aktion gezeigt.
3. Eine riesige Prozentzahl neben einem großen „BIER“ ist ein Rabatt auf alle Biere; die Bedingungen kommen aus der Fußnote daneben.
4. Nur wenn so kein Bier gefunden wird und eine **KI-Aufgabe** (`ai_task`) eingestellt ist, liest die KI die Bier-Seiten.
5. Das Ergebnis wird pro Flugblatt gespeichert, das PDF wird also nur einmal pro Woche geladen.

## Web-App (PWA) fürs Handy

**https://urtyp50.github.io/BierAlarm/** im Browser öffnen und „Zum Home-Bildschirm“ wählen (iPhone: Safari → Teilen; Android: Chrome → ⋮). Dann sieht sie aus wie eine App, ohne Sideloading und ohne Ablaufdatum. **Schritt für Schritt für iPhone, iPad und Android: [Web-App auf den Home-Bildschirm legen](docs/web-app-installieren.md).**

- dieselbe Karte wie in Home Assistant: Bestpreise, Rabatt-Banner, Umkreis-Karte, Suche, Markt-Filter, Sorten, Preis-Alarm und „ausblenden“ für Biere, die du nicht sehen willst
- beim ersten Öffnen kommt die Region aus dem Standort des Handys (oben links mit 📍); eine von Hand gewählte Region bleibt, 📍 schaltet zurück auf den Standort. Ohne Standort gilt Wien.
- oben herunterziehen lädt die Aktionen neu
- deine Sorten, dein Umkreis und dein Standort bleiben im Browser; für Karte und Filialen geht nur eine gerundete Position an OpenStreetMap
- die Aktionen liest GitHub Actions dreimal täglich (`pwa/build_data.py`, `.github/workflows/pwa.yml`)
- Benachrichtigung beim Öffnen, wenn es neue Treffer gibt (wo der Browser das erlaubt; auf dem iPhone ab iOS 16.4 nur als Home-Bildschirm-App)

## App für iPhone und Android (ohne Home Assistant)

Unter [Releases](https://github.com/Urtyp50/BierAlarm/releases) gibt es BierAlarm als eigene App fürs iPhone (`.ipa`) und für Android (`.apk`). **Fürs iPhone nur per Sideloading, mit [Apples Einschränkungen](#iphone-sideloading-und-apples-einschränkungen) (u. a. Neu-Signieren alle 7 Tage).** Sie ist aufgebaut wie die Dashboard-Karte und liest dieselben Flugblätter direkt am Handy:

- billigste 20er-Kiste, Literpreis und Märkte auf einen Blick
- Umkreis-Karte mit den Filialen in der Nähe: Startpunkt ist der aktuelle Standort des Handys (nach Freigabe), sonst eine Adresse oder PLZ aus den Einstellungen; − / + für den Radius
- Suche und Markt-Filter, alle Aktionen mit Preis pro 20er-Kiste, Entfernung und Preisbalken
- „Benachrichtigen bei“: Sorten antippen (mit Produktfoto), Preis-Alarm für jede Kiste; aufgeklappt hat jede Sorte die Checkbox „ausblenden“ (dann nicht in der Liste und kein Alarm); Biere in Aktion, die nicht in der Sortenliste stehen (z. B. Gambrinus), bekommen automatisch einen eigenen Eintrag
- Banner für Rabatte auf alle Biere („bis zu 25 % auf Bier“) und auf alle Biere einer Marke („bis zu 50 % auf alle Zipfer-Biere“); Antippen öffnet die Flugblatt-Seite
- Benachrichtigung beim Öffnen der App (neu geladen höchstens alle 3 Stunden)

**Android:** `BierAlarm-….apk` am Handy herunterladen, öffnen und „Unbekannte Apps installieren“ für den Browser erlauben.

### iPhone: Sideloading und Apples Einschränkungen

> [!WARNING]
> **Die iPhone-App gibt es nicht im App Store.** Sie wird per *Sideloading* mit deiner eigenen, kostenlosen Apple-ID installiert. Apple erlaubt das nur mit diesen Einschränkungen:
>
> - **Nach 7 Tagen startet die App nicht mehr.** Die Signatur einer kostenlosen Apple-ID gilt nur 7 Tage. Die App bleibt am iPhone (mit deinen Einstellungen), öffnet sich aber erst wieder, wenn sie neu signiert wurde.
> - **Höchstens 3 selbst installierte Apps** gleichzeitig pro Apple-ID, und höchstens 10 neue App-IDs pro Woche.
> - **Erneuern ist Pflicht:** AltStore erneuert im Hintergrund, wenn der Computer mit AltServer im selben WLAN ist. SideStore erneuert am iPhone selbst. Mit Sideloadly musst du alle 7 Tage neu installieren.
> - **Entwicklermodus:** Ab iOS 16 einmal einschalten (*Einstellungen → Datenschutz & Sicherheit → Entwicklermodus*, danach Neustart).
> - **Keine Push-Nachrichten im Hintergrund:** Die App prüft und benachrichtigt nur, wenn du sie öffnest (höchstens alle 3 Stunden neu geladen).
> - **Keine automatischen Updates:** Eine neue Version installierst du wieder per Sideloading.
>
> Ohne diese Einschränkungen ginge es nur mit einem bezahlten Apple-Entwickler-Account (99 € pro Jahr) oder über den App Store. Bequemer ist am iPhone die **Home Assistant Companion App**: Sie zeigt die Dashboard-Karte und schickt die BierAlarm-Benachrichtigungen ohne Ablaufdatum.

**So geht's:**

1. Unter [Releases](https://github.com/Urtyp50/BierAlarm/releases) die Datei `BierAlarm-….ipa` herunterladen.
2. Mit [AltStore](https://altstore.io), [SideStore](https://sidestore.io) oder [Sideloadly](https://sideloadly.io) und deiner Apple-ID aufs iPhone bringen. Die `.ipa` ist unsigniert, das jeweilige Programm signiert sie mit deiner Apple-ID.
3. Einmal den Entwicklermodus einschalten (siehe oben) und die App öffnen. Beim ersten Start fragt sie nach dem Standort und nach Mitteilungen.

Der App-Code liegt in `android/` (Kivy, gemeinsam für beide), `ios/build.sh` baut daraus die iPhone-App. GitHub Actions baut die `.ipa` bei einem Tag `ios-v…` (`ios.yml`) und die `.apk` bei einem Tag `android-v…` (`android.yml`) und legt sie als Vorabversion unter Releases ab. Die `.apk` ist ab 0.13.13 mit einem festen Schlüssel signiert, neue Versionen installieren sich also über die alte. Beim Wechsel von einer älteren Version die App einmal deinstallieren.

## Versionen

Integration, iPhone-App, Android-App und Web-App tragen immer dieselbe Versionsnummer (aktuell **0.13.14**; `tests/test_versions.py` prüft das). Releases: `v…` (Home Assistant), `ios-v…` und `android-v…` (Apps, als Vorabversion); die Web-App zeigt ihre Version unten an.

## Installation

### Über den Marketplace

BierAlarm gibt es im **Marketplace** von Home Assistant (ab Home Assistant 2026.11, ersetzt HACS):

1. *Einstellungen → Marketplace*, nach **BierAlarm** suchen
2. **Installieren** wählen und bestätigen; die Einrichtung öffnet sich danach von selbst, ohne Neustart
3. Später einrichten: *Einstellungen → Geräte & Dienste → Integration hinzufügen → BierAlarm*

Updates kommen ebenfalls über den Marketplace; danach Home Assistant neu starten (eine Reparaturmeldung erinnert daran). Wer BierAlarm früher über HACS installiert hatte, muss nichts tun: Home Assistant übernimmt es beim Update auf 2026.11 automatisch in den Marketplace.

### Manuell (ältere Home-Assistant-Versionen ab 2025.8)

Den Ordner `custom_components/bieralarm` nach `config/custom_components/` kopieren und Home Assistant neu starten.

## Dashboard-Karte

Die Karte `custom:bieralarm-card` kommt mit der Integration mit, es muss keine Ressource eingetragen werden. Sie findet ihre Entitäten selbst:

```yaml
type: custom:bieralarm-card
```

Sie zeigt den besten Kistenpreis, eine kleine Karte mit den Filialen im Umkreis und der Adresse des Startpunkts, Suche und Markt-Filter, alle Aktionen mit Preis pro 20er-Kiste und Entfernung sowie die Sorten-Schalter, gruppiert nach Marke.

**Datenschutz der Umkreis-Karte:** Die Kartenbilder lädt dein Browser direkt von OpenStreetMap (`tile.openstreetmap.org`). Dabei sieht OpenStreetMap, welcher Kartenausschnitt rund um dein Zuhause geladen wird (auf einige hundert Meter genau), deine IP-Adresse und, weil OpenStreetMap das verlangt, die Adresse deiner Home-Assistant-Seite (z. B. `https://meinhaus.duckdns.org`). Wer das nicht möchte, schaltet die Karte ab; Umkreis und Entfernungen funktionieren weiter:

```yaml
type: custom:bieralarm-card
map: false
```

## Einstellungen

| Option | Bedeutung |
|---|---|
| Märkte | Welche Märkte durchsucht werden |
| Lidl-Region | Ost (Wien/NÖ/Bgld), West (OÖ/Sbg/T/Vbg) oder Süd (Stmk/Ktn) |
| Region (BILLA, INTERSPAR) | Bevorzugtes Regional-Flugblatt (Burgenland bekommt bei INTERSPAR das Wiener Flugblatt) |
| KI-Aufgabe | Optional, nur als Reserve für ungewöhnliche PDF-Flugblätter |
| Umkreis | z. B. `7` km um dein Zuhause, `0` = alle Märkte |
| Lieblingsmarken | z. B. `Gösser, Stiegl, Ottakringer` |
| Alarm unter Literpreis | z. B. `1,50` €/l |
| Benachrichtigung an | `notify`-Entität, leer = Home-Assistant-Meldung |
| Weitere PDF-Flugblatt-Links | Ein `https://`-Link pro Zeile |

Ein Alarm kommt, wenn eine **Lieblingsmarke** in Aktion ist **oder** ein Bier **unter dem Literpreis** liegt.

## Beispiel-Automation

```yaml
triggers:
  - trigger: event
    event_type: bieralarm_new_deal
actions:
  - action: notify.mobile_app_handy
    data:
      title: "🍺 {{ trigger.event.data.title }}"
      message: >
        {{ trigger.event.data.store }}: € {{ trigger.event.data.price }}
        ({{ trigger.event.data.price_per_liter }} €/l) bis {{ trigger.event.data.valid_to }}
```

## Grenzen

- Die Seiten von **SPAR** und **hofer.at** sperren automatische Abrufe. INTERSPAR und HOFER sind über ihre frei abrufbaren Flugblätter dabei, SPAR/EUROSPAR-Märkte nicht. HOFER-Wochenendaktionen gelten oft nur an den angegebenen Tagen (z. B. Fr. und Sa.). **Lagerhaus** zeigt Preise nur je Genossenschaft über einen internen Suchdienst und ist deshalb auch nicht dabei. Wenn du ein PDF-Flugblatt davon als Link hast, kannst du es unter *Weitere PDF-Flugblatt-Links* eintragen.
- Die Seiten werden alle 6 Stunden abgefragt. Ändert ein Markt seine Webseite, kann ein Leser ausfallen. Die anderen laufen weiter, und der Fehler steht in der Seitenleiste.
- Preise sind ohne Gewähr und teils exklusive Pfand. KI-gelesene Angebote sind mit **KI** markiert und sollten im Flugblatt gegengeprüft werden.
- Inoffiziell, keine Verbindung zu PENNY, Lidl, MPREIS, BILLA, INTERSPAR oder HOFER.

## Entwicklung

Nur die Leser (schnell, ohne Home Assistant):

```bash
pip install pytest pypdf
pytest tests/test_parsers.py
```

Alles, inklusive Test in einem echten Home-Assistant-Kern:

```bash
pip install pytest-homeassistant-custom-component pypdf home-assistant-frontend
pytest
```

Die Testdaten in `tests/fixtures` sind auf die reinen Angebotsdaten gekürzte Seiten aus KW 47/2026.
