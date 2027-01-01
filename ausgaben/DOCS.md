# Ausgaben

Haushaltsbuch für Home Assistant, als Ersatz für die iOS-App „Next“.

## Erste Schritte

1. Add-on installieren und starten, in der Info-Ansicht **„In Seitenleiste anzeigen“** einschalten.
2. Optional in der **Konfiguration**: Anthropic-API-Key für die KI und einen Zugriffs-Token für die
   iPhone-Web-App eintragen.
3. In der App unter **Mehr → Konten & Banken** Trade Republic, DKB, comdirect oder andere Banken verbinden.
4. Optional unter **Mehr → Import** die Daten aus Next übernehmen.

## Optionen

| Option | Bedeutung |
|---|---|
| Anthropic API-Key | Für KI-Kategorisierung und Kassenbon-Scan (console.anthropic.com). Leer = nur Regeln und Verlauf. |
| Claude-Modell | Standard `claude-haiku-5-5`. |
| KI-Kategorisierung | Unbekannte Händler von Claude einordnen lassen. |
| pytr-Verzeichnis | Ordner für die Trade-Republic-Sitzung (Standard `/homeassistant/pytr`). |
| Zugriffs-Token | Für die Web-App über Port 8199. Leer = direkter Zugriff gesperrt. |
| Sensor-Präfix | Basis der Entity-IDs, Standard `allgemein_finanzen_ausgaben`. |

## Banken

Alle Zugangsdaten werden in der App eingerichtet (Mehr → Konten & Banken):

- **Trade Republic:** Telefonnummer und PIN, Bestätigung in der TR-App. Abruf im eingestellten Intervall.
- **DKB, comdirect, andere (FinTS):** Anmeldename und PIN. Nötig ist eine kostenlose
  FinTS-Produkt-ID (fints.org → Hersteller → Produktregistrierung). Die DKB verlangt bei jedem
  Abruf eine Freigabe in der App.
- **comdirect ohne Grafik:** Per FinTS verlangt comdirect eine photoTAN-Grafik, die ein zweites Gerät braucht. Mit der eigenen
  Schnittstelle (REST API) genügt eine Freigabe in der photoTAN-App: auf der comdirect-Webseite im Persönlichen Bereich für die
  REST API registrieren, Client-ID und Client-Secret unter Mehr → Konten & Banken → comdirect eintragen. Umbuchen und Überweisen
  läuft weiter über FinTS. Der Zugang könnte auch Wertpapieraufträge erteilen; die App ruft nur Kontostände und Umsätze ab,
  gespeichert ist er aber wie die PIN. Nach fünf unbestätigten Freigaben sperrt comdirect das Online-Banking, die App hört nach drei auf.
- Die PIN kann gespeichert werden. Sie liegt dann unverschlüsselt in der Datenbank und damit auch
  in Backups.
- Überweisungen an eigene Konten zählen nicht als Ausgabe. Die App erkennt sie an der IBAN verbundener Konten, am Namen des
  Kontoinhabers (meldet die Bank bei der Anmeldung), an gemerkten Empfängern und an Umbuchungsbegriffen
  (Mehr → Konten & Banken → „Umbuchungen und FinTS-Zugang“). Rutscht eine durch: im Eintrag
  „Ist eine Umbuchung …“ antippen. Wer Überweisungen an sich selbst als Ausgabe sehen will
  (z. B. auf ein nicht verbundenes Gemeinschaftskonto), schaltet die Erkennung des Kontoinhabers dort ab.

## Umbuchen und Überweisen

Mehr → Vermögen → „Umbuchen“ oder „Überweisen“, ebenso auf der Seite jedes Bankkontos.

- Geht von Konten verbundener FinTS-Banken aus. Trade Republic und Bondora können nur Ziel sein, weil es dort keine offizielle
  Schnittstelle zum Überweisen gibt. Die IBAN des Trade-Republic-Kontos einmal unter „Auf“ eintragen.
- Daten für eine Überweisung: IBAN eintippen oder einfügen, QR-Code scannen (GiroCode auf Rechnungen) oder früheren Empfänger wählen.
- Freigegeben wird bei der Bank, in der Banking-App oder mit einer TAN. Manche Banken fragen zweimal (Anmeldung und Auftrag).
- „Angenommen“ heißt, die Bank hat den Auftrag bestätigt. Bei „Unklar“ (z. B. Verbindung abgebrochen) zuerst in der App der Bank
  nachsehen, bevor du es noch einmal versuchst.
- In der App erscheint die Ausgabe mit dem nächsten Umsatzabruf, Umbuchungen zählen nicht als Ausgabe.
- **Sicherheit:** Ab Werk ausgeschaltet. Manche Banken führen Umbuchungen zwischen eigenen Konten ohne Freigabe aus. Ist die PIN
  gespeichert, könnte sie also jeder auslösen, der die App öffnen kann. Den Port 8443 nie im Router freigeben, die App-Sperre
  nutzen und den Schalter unter Konten & Banken ausschalten, wenn du die Funktion nicht brauchst.

## Vermögen

Mehr → Vermögen zeigt Konten, Depot, Sachwerte und Schulden zusammen, mit Verlaufskurve ab dem ersten Abruf.
Kontostände und Depot kommen bei jedem Abruf der Umsätze mit (gleiche Anmeldung). Verlangt eine Bank für den Kontostand
eine eigene Freigabe, fragt die App ihn nicht weiter ab.

- **Verfügbar / Angelegt:** Bei einem Bankkonto unter „Bearbeiten“ umstellen, z. B. für Festgeld. Das Depot gilt immer als angelegt.
- **Neuer Posten:** Auto, Haus, Bargeld usw. Den Wert pflegst du selbst.
- **Zinsen:** Eigene Posten unter Verfügbar und Angelegt können einen Zinssatz haben. Der Betrag wächst dann täglich, sodass nach
  einem Jahr der Zinssatz erreicht ist. Gedacht für Konten ohne Bankanbindung. Nach Ein- und Auszahlungen den neuen Betrag eintragen.
- **Bondora verbinden:** Go & Grow mit E-Mail und Passwort. Die App liest einmal am Tag Wert, Einzahlungen und Ertrag, mehr nicht.
  Bondora hat seine offizielle API am 30.09.2025 abgeschaltet; genutzt wird der Zugang der Webseite. Er kann jederzeit ausfallen,
  und die Nutzungsbedingungen von Bondora solltest du vorher selbst prüfen. Nach einer abgelehnten Anmeldung, einem verlangten Code
  oder einer Roboter-Prüfung hält der Abruf an, bis du dich neu anmeldest. Passwort (abschaltbar) und Sitzung liegen
  unverschlüsselt in der Datenbank.
- **Neue Schuld:** Restschuld, dazu freiwillig Monatsrate, Tag der Rate, Zinssatz und ursprünglicher Betrag. Mit Rate sinkt die
  Restschuld an jedem Ratentag um Rate minus Zinsen (Zinssatz ÷ 12). Das ist eine Näherung, ab und zu mit dem Kontoauszug abgleichen.
  Ausgaben entstehen dadurch nicht, die Rate kommt weiter als Umsatz von der Bank.
- **Verlauf:** Ein Anlage-Konto antippen zeigt seine Kurve. Bei Bondora kommt der frühere Verlauf von dort. Trade Republic gibt keinen
  Verlauf des Depotwerts heraus; „Früheren Verlauf laden“ rechnet ihn aus Käufen, Verkäufen und damaligen Kursen nach (bis zu fünf Jahre,
  Stückzahlen aus den Abrechnungen, Tagesschlusskurse, also ungefähr). Werte vor dem ersten Abruf zählen nicht in der Kurve des Gesamtvermögens, weil dort
  die Stände der anderen Konten aus dieser Zeit fehlen.
- **Auge:** verdeckt die Beträge auf der Anzeige dieses Geräts. Das ist nur ein Sichtschutz, kein Zugriffsschutz.

Alle Werte liegen unverschlüsselt in der Datenbank und damit auch in Backups.

„Alle Umsätze“ (auch unter Konten & Banken) zeigt die Buchungen aller Konten in einer Liste. Antippen eines Kontos zeigt seine Umsätze. „Alle abrufen“ holt alles, was die Bank noch bereithält; je Konto kann
dafür eine Freigabe in der Banking-App nötig sein. Diese Umsätze zählen in keiner Auswertung.

Kontostände und Umsätze (auch Gehalt, Empfänger und IBANs) liegen wie alles andere unverschlüsselt in der
Datenbank und in Backups.

## Kategorien

Reihenfolge: gelernte Zuordnung → eigener Verlauf → Claude. Unsichere Fälle und mehrdeutige Händler
(PayPal ohne Ziel, Amazon …) landen in **Prüfen**. Bei PayPal-Lastschriften liest die App den Händler aus dem
Verwendungszweck („Ihr Einkauf bei …“), Zuordnungen gelten dann je Händler. Bestätigte Vorschläge werden zu Regeln, sodass
Claude mit der Zeit seltener gefragt wird. Verbrauch und Kosten der KI stehen unter
Mehr → KI-Kategorisierung.

## Monats- und Jahresbericht

Unter Mehr → Monats- & Jahresbericht verschickt die App Zusammenfassungen über einen Dienst aus Home Assistant
(zum Beispiel Telegram):

- **Monatsbericht** am 1. jedes Monats über den Vormonat, mit den 5 größten variablen Ausgaben und Kategorien
- **Jahresbericht** am 1. Januar über das ganze Vorjahr, mit jeweils den 10 größten, dem Durchschnitt pro Monat und dem
  Vergleich mit dem Jahr davor (nur wenn dort in jedem Monat etwas erfasst ist)

Dienst und Uhrzeit gelten für beide. War Home Assistant am 1. aus, wird der Bericht bis zum 3. nachgeholt. Die Berichte
enthalten Beträge und Händlernamen und laufen über den gewählten Dienst, bei Telegram also über dessen Server.

## Eigenanteil

Zahlst du etwas komplett, bekommst aber Geld von anderen zurück (z. B. ein geteiltes Abo), trägst du
im Eintrag unter **„Mein Anteil“** z. B. `1/6`, `50 %` oder `2,67` ein. Das gilt nur für diesen Eintrag. Mit dem Häkchen „Ab jetzt für alle Einträge …“ gilt es ab diesem Eintrag
für alle Einträge des Händlers; frühere behalten ihren Anteil, außer du hakst „Auch frühere Einträge umstellen“ an. Einträge aus Next ändert eine Regel nie. Auswertungen und Sensoren rechnen dann nur mit deinem Anteil.

## Web-App auf dem iPhone

1. In der Konfiguration einen Zugriffs-Token setzen (beliebige lange Zeichenfolge).
2. Unter **Netzwerk** ist Port 8199 vorbelegt (bei Bedarf ändern).
3. `http://<HA-Adresse>:8199` in Safari öffnen, Token eingeben, **Teilen → Zum Home-Bildschirm**.
4. Unterwegs über Tailscale mit freigegebener Subnetz-Route erreichbar.

### App-Sperre

Unter Mehr → App-Sperre (nur auf iPhone und iPad) lässt sich die App mit einer PIN sperren. Die Sperre gilt nur für dieses Gerät und schützt vor
Blicken, wenn jemand das entsperrte Gerät in der Hand hat. Sie ersetzt weder den Code des iPhones noch den Zugriffs-Token.
Face ID bzw. Touch ID gibt es zusätzlich, wenn die App über einen Namen geöffnet ist, z. B. `https://homeassistant.local:8443`; bei IP-Adressen
lässt Apple das nicht zu. PIN vergessen oder zehnmal falsch eingegeben: Die App meldet sich auf dem Gerät ab und verlangt wieder den Token.

## Offline-Betrieb (HTTPS)

Offline startet die Web-App nur über HTTPS. Das Add-on bringt dafür ein eigenes Zertifikat mit (Port 8443):

1. In Safari `http://<HA-Adresse>:8199/zertifikat.crt` öffnen und das Profil laden.
2. Einstellungen → Allgemein → VPN & Geräteverwaltung → „Ausgaben Add-on CA“ installieren.
3. Einstellungen → Allgemein → Info → Zertifikatsvertrauenseinstellungen → „Ausgaben Add-on CA“ einschalten.
4. `https://<HA-Adresse>:8443` in Safari öffnen, Token eingeben, zum Home-Bildschirm hinzufügen.

Die Schritte stehen mit den passenden Adressen auch in der App unter Mehr → Offline & HTTPS.

## Sensoren und Ereignis

- `sensor.<präfix>_heute`, `_woche`, `_monat`, `_jahr`, `_zu_prufen`
- Ereignis `ausgaben_neuer_eintrag` bei jedem neuen automatischen Umsatz (mit Betrag, Kategorie,
  Bezeichnung).

Beispiel für eine Kachel, die zur App führt (`<slug>` ist der Teil der Adresse in der Seitenleiste,
z. B. `abcd1234_ausgaben`):

```yaml
type: tile
entity: sensor.allgemein_finanzen_ausgaben_monat
name: Ausgaben Monat
tap_action:
  action: navigate
  navigation_path: /<slug>
```

Mit `?ansicht=…` öffnet die Kachel direkt eine Seite: `pruefen`, `neu` (Eintrag erfassen), `uebersicht`, `eintraege`,
`bilanz`, `verlauf`, `vermoegen`, `banken`, `wiederkehrend`. Ohne Angabe kommt die Startseite aus Mehr → Startseite.

```yaml
type: tile
entity: sensor.allgemein_finanzen_ausgaben_zu_prufen
name: Ausgaben prüfen
tap_action:
  action: navigate
  navigation_path: /<slug>?ansicht=pruefen
```

## Daten

Die Datenbank liegt unter `/data/ausgaben.db` und ist Teil jedes Home-Assistant-Backups.
Exporte landen auf Wunsch unter `/share/ausgaben`.
