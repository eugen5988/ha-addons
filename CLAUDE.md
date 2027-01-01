# Hinweise für Änderungen an diesem Repository

Home-Assistant-Add-on-Repository. Add-ons: `ausgaben/` (Haushaltsbuch) und `whatsapp_archiv/` (Medien-Viewer).
Der Nutzer spricht Deutsch; Oberfläche, Texte, Commit-Nachrichten und Changelog auf Deutsch.

## Feste Regeln

- **Jede Änderung bekommt eine neue Version** in `<addon>/config.yaml` und einen Eintrag oben in
  `<addon>/CHANGELOG.md` (nur beim Add-on, das sich ändert). Der Nutzer aktualisiert über den App Store („Aktualisieren“).
- **Slug `ausgaben` nie ändern.** Daran hängen Datenspeicher (`/data`) und Panel-Adresse.
  Der Anzeigename (`name`, `panel_title`, `manifest.json`, `<title>`) darf sich ändern.
- **Cache-Busting:** Bei Änderungen an `app/static/*` die Zahl `?v=N` in `app/static/index.html`
  erhöhen (alle drei Vorkommen: `app.css`, `ios.css`, `app.js`).
- Keine persönlichen Daten in den Code (Namen, Orte, Telefonnummern, IBANs). Solche Dinge sind
  Einstellungen in der App.
- Zugangsdaten (Banken, PINs) liegen in der SQLite-Datenbank, API-Key und Token in den Add-on-Optionen.

## Aufbau `ausgaben/app`

- `main.py` – FastAPI, Endpunkte, Hintergrundschleifen (TR, Banken, Sensoren), Zugriffsschutz
  (Ingress-IP frei, sonst Token)
- `db.py` – SQLite-Schema und Hilfsfunktionen (`q`, `q1`, `x`, `einstellung`, `setze_einstellung`)
- `kategorisierung.py` – Regel → Verlauf → Claude; `frage_claude`
- PayPal-Lastschriften: `kategorisierung.paypal_ziel` macht aus Gegenpartei + Zweck „PayPal *Händler“ (`eintraege.haendler_roh`, wie bei Kartenzahlungen); `u["gegenpartei"]`
  bleibt der Text der Bank (daraus entsteht `ref`)
- `beleg.py` – Kassenbon-Scan (Claude Vision)
- `tls.py` – eigene CA und Serverzertifikat (Port 8443), lernt aufgerufene Adressen
- `static/sw.js` – Service Worker (Offline-Start, letzte API-Antworten); Warteschlange für Offline-Einträge in `app.js`
- Einnahmen: Kategorien mit `kategorien.einnahme=1` (Betrag negativ gespeichert), Erkennung von Gutschriften über
  `kategorien.begriffe` (`kategorisierung.einnahme_kategorie`); alle Ausgaben-Summen schließen sie über
  `auswertung.OHNE_AUSGEBLENDETE` aus, `/api/einnahmen` liefert sie getrennt
- Einnahmen von Trade Republic: `tr_sync._einnahme` (Überweisungen, Zinsen, Dividenden; `_ist_ertrag`). Frühere: `alle_umsaetze_starten(einnahmen=True)` sucht
  (`_funde`, nur im Speicher), `GET/POST /api/tr/einnahmen` zeigt und übernimmt; sie dürfen vor „Laufend übernehmen ab“ liegen (`_VOR_AB`)
- Quellen der Einnahmen (Arbeitgeber 1/2): `auswertung._einnahmen_zeilen` (eigener Name → Absender → Konto), Namen in `einnahme_quellen`, neue Einnahmen bekommen ihn über
  `kategorisierung.einnahme_name`; `GET /api/einnahmen/verlauf`, `POST /api/einnahmen/quelle`. `app.js`: `verlaufEinnahmen`, gestapelte Balken über `teile` in `balken()`, Farben `--q1`…`--q5`
- `anteile.py` – Eigenanteil je Eintrag (`eintraege.anteil`) und Regeln je Händler; Summen über `auswertung.BETRAG`.
  Regeln gelten ab `anteil_regeln.ab` und nie für `quelle='next'` (`OHNE_NEXT`, dort steht schon der eigene Betrag)
- Anteil aus HA: `anteil_regeln.art='ha'` mit `ha_entitaeten` (Summe) und `ab`; `anteile.ha_lesen_und_merken` (Sensor-Schleife)
  speichert je Regel den Wert als Vormonat in `ha_monatswerte`, `ha_anwenden` setzt `eintraege.anteil` + `anteil_info`
  („HA JJJJ-MM: Wert“) für Buchungen im Folgemonat; Handänderung löscht `anteil_info`. Core-Zugriff `anteile._core_get`
- `monatsbericht.py` – Bericht des Vormonats am 1. über einen HA-Dienst (`notify.*` / `telegram_bot.send_message`, Text in
  HTML), `faellig_senden` aus der Sensor-Schleife; Fix-Erkennung als Port von `wiederkehrendErkennen` (app.js) – gleich halten.
  Listen „von Hand fix“/„ignoriert“ als Einstellungen `wk_fix`/`wk_ignoriert`
  Jahresbericht: `jahr_daten`/`jahr_text`, nur im Januar, eigene Einstellungen `jahresbericht_aktiv`/`jahresbericht_gesendet`,
  Dienst und Uhrzeit gemeinsam; Kern beider Berichte in `_zeitraum`
- `ki_nutzung.py` – Tokenzählung und Kostenrechnung (Listenpreise in `STANDARD_PREISE`)
- `tr_sync.py` – Trade Republic über pytr; Zugangsdaten in der DB, Sitzung im pytr-Verzeichnis
- `fints_sync.py` – DKB, comdirect, andere über python-fints (Jobs mit TAN/App-Freigabe, Nachholen)
  TAN-Abfragen sind nummeriert (`Job.tan_nr`); `tan_eingeben` stellt den Zustand sofort um, `auftragStarten` in `app.js` zeigt eine beantwortete
  Nummer nie erneut (Test: `tests/test_tan.py`). Fehlertext: nur 9xxx/3938 sind Fehler der Bank, sonst `_fehlertext`; genau ein zweiter Versuch
  nur bei Netzfehlern (`Job._noch_einmal`, Test: `tests/test_bankfehler.py`)
- `comdirect.py` – comdirect über die REST API der Bank (`banken.api_id/api_secret`, `fints_sync.api_aktiv`), nur lesen: `Job._sitzung_api` nutzt `Zugang` wie einen
  FinTS-Client, Überweisen bleibt bei FinTS. Nur Adressen aus `ERLAUBT`; fünf unbestätigte Freigaben sperren das Banking → `MAX_OFFEN`/`halt`, vor dem Anfordern zählen,
  nie automatisch wiederholen. Token nur im Speicher. Kennungen `bank<id>:api-…`; `_weg_gewechselt` ordnet Umsätze vom anderen Weg zu (`bank_ref_gleich`), Tag = Wertstellung
  wie bei FinTS (Test: `tests/test_comdirect.py`)
- `umbuchung.py` – eigene Konten: `iban_trennen` (MT940 klebt die IBAN vor den Namen; `u["gegen_roh"]` = Text der Bank, nur daraus wird `ref`
  gebildet, sonst kämen alle Umsätze doppelt), Kontoinhaber aus der Anmeldung (`konto_inhaber`, nicht in die Diagnose), gemerkte Empfänger
  (`umbuchung_empfaenger`, `POST /api/eintraege/{id}/umbuchung`); gilt in `fints_sync._art` und `tr_sync._an_sich_selbst` (Test: `tests/test_umbuchung.py`)
- `ueberweisung.py` – Umbuchen/Überweisen über FinTS (`Job` mit `art: ueberweisung`, Tabelle `ueberweisungen`), ab Werk aus (`ueberweisen_aktiv`).
  Nie automatisch wiederholen: `kennung` aus der App, `Job.gesendet`; Ergebnis steht in `Job.ergebnis` (ok nur bei 0xxx, abgelehnt bei 9xxx,
  sonst „unklar“) und gilt auch bei Fehlern danach. Empfängerprüfung = `tan_art: empfaenger`. Nie Empfänger, IBAN oder Betrag protokollieren.
  Einreichen in `fints_zahlung.py` (`Einreichung`), nicht mit `simple_sepa_transfer`: Format je Auftrag aus HICCSS vor HISPAS (comdirect nur
  pain.001.003.03, sonst 9110), Empfängerprüfung nach Codes (3945/3090/3091, Nachfragen, Prüfbericht), HKCUM für Konten, die nur intern umbuchen.
  Kein Eintrag beim Überweisen (kommt mit dem Abruf). Trade Republic/Bondora nur als Ziel. Rechte je Konto in `fints_koennen_<bank>` (`koennen_merken`: alle HIUPD eines Kontos
  zusammen, comdirect führt mehrere Unterkonten unter einer Nummer; UPD-Verwendung beachten; Leseweg geändert → `RECHTE_FASSUNG` erhöhen). Gesperrte Konten blass zeigen, nie verschweigen.
  `app.js`: `ueberweisen(art, ksId)`, `zahlungLesen` (GiroCode), `qrScannen` (`static/jsqr.js`, unverändert von npm `jsqr` 1.4.0).
  Tests: `tests/test_ueberweisung.py` (echte python-fints-Nachrichten, nachgestellte Bank), `tests/test_zahlung.js`
- `kontostand.py` – Kontostände (`kontostaende`, je Tag ein Wert in `kontostand_verlauf`): `fints_sync.Job._salden` und
  `tr_sync._guthaben` holen sie in der Sitzung des Umsatzabrufs, Fehler dort nie weiterreichen; verlangt die Bank eine TAN,
  Einstellung `saldo_tan_<bank>`. Alle Konten des Zugangs, auch nicht übernommene; Summe in `/api/meta`. Nicht in die Diagnose-Datei.
  Umsatzliste je Konto in `kontoumsaetze` (`ref` = `eintraege.quelle_ref`), nie in Auswertungen; Vollabruf `Job._alle_umsaetze`
  (`art: umsaetze`, Tage aus `_speicherzeitraum`) bzw. `tr_sync.alle_umsaetze_starten`; Seite `kontoUmsaetze(kid)` in `app.js`,
  `kid = "alle"` = alle Konten (`GET /api/kontostand/alle/umsaetze`, gepackt; Einstieg `alleUmsaetze(von)`).
  Depot: `tr_sync._depot` (compactPortfolioByType → instrument → ticker, Namen/Handelsplatz aus `depot_positionen` wiederverwendet),
  Kontozeile `tr-depot` mit `klasse='anlage'`; fehlt ein Kurs, gilt der letzte. Anleihen: Kurs in Prozent (`_kurs_bereinigt`)
  Seite „Vermögen“ (`kontostandAnsicht`): `klasse` je Zeile (konto/anlage/sachwert/schuld), eigene Posten `bank_id=0` (NULL = Trade
  Republic!), Schulden negativ; `raten_buchen` senkt sie am Ratentag (läuft beim Lesen, holt nach), `zinsen_buchen` lässt eigene Guthaben mit `zins` täglich ab `anfang`/`basis_tag` wachsen, `verlauf()` füllt Lücken auf.
  `summe` = nur verfügbar, `gesamt` = alles. Beträge auf der Seite mit Klasse `zahl`, damit `body.verdeckt` greift
- Verlauf je Anlage-Konto: `GET /api/kontostand/{id}/verlauf` (`kontostand.konto_verlauf`); Werte vor dem ersten Abruf in `kontostand_frueher`, nie
  im Gesamtverlauf. Bondora liefert sie (`_verlauf_lesen`, einmal am Tag), beim Depot rechnet `depotverlauf.py` rückwärts aus Geschäften und Kursen
  (Stückzahlen aus `timelineDetailV2`, gelesen von `pytr.event`; Rechenweg geändert → `kontostand.DEPOT_RECHNUNG` erhöhen, dann verfallen alte Werte)
  (`tr_sync._depot_verlauf`, Kurse über `aggregateHistoryLight` in eigener Verbindung mit `connect 34`, pytr nutzt 31). In `app.js`:
  `werteKurve` (auch Gesamtvermögen) und `kontoVerlauf`
- `bondora.py` – Go & Grow über den Zugang der Webseite (Keycloak-Formular → `form_post` → `/investor/api/v2/gogrow`), nur lesen; Zeilen in
  `kontostaende` mit `bank_id=-1`. Nur Adressen unter goandgrow.eu, Passwort nur an `SSO`; nach Ablehnung/Code/Roboter-Prüfung kein
  automatischer neuer Versuch (`HALT`), Prüfungen nie umgehen. Die SSO-Sitzung lebt länger als die der API: dann kommt statt des Formulars gleich die `form_post`-Seite. Adressen der Anmeldung nie protokollieren (Filter auf `httpx`)
- `csv_import.py` – CSV-Exporte (Banking4, DKB, comdirect …) für „Altbestand nachholen“ aus Datei
  (`POST /api/banken/{id}/csv` → `fints_sync.csv_nachholen` → Durchsicht); Duplikate auch gegen Bank-Einträge des Kontos
  und bei PayPal/Klarna & Co. mit ±14 Tagen. Gleicher Tag und Betrag wird nur ausgelassen, wenn der Inhalt passt
  (`fints_sync._inhalt_abgleichen`: Namen → gelernte Kategorie → `kategorisierung.gleich_pruefen`, sonst Durchsicht; `bank_nachholen.abgleich`). Testdaten nur erfunden, nie echte Exporte ins Repo
- `logos.py` – Konto-Logos: Symbol der Bank-Webseite (`konten.webseite`, sonst Trade Republic bzw. FinTS-Server-Domain),
  nur https, kein SVG, mit Pillow auf 64×64 PNG, als data-URL in `konten.logo` (kommt mit `/api/meta`, auch offline);
  `kontoSymbol(k)` in `app.js` zeigt Logo oder Emoji. Kontoauswahl in Formularen immer mit `kontoFeld(select)` (Systemmenüs können keine
  Bilder zeigen); Liste über einem offenen Blatt: `zweitesBlatt(html, knopf)`
- Mehr → oberste Zeile „Ausgaben“ (`#m-app`, einziger Weg zu Version und Updates) öffnet „Version & Änderungen“; liest `config.yaml` und `CHANGELOG.md` (im Image per Dockerfile kopiert); Changelog-Punkte als `- ` unter `## Version`.
- `aktualisierung.py` – Updates aus der App über Core (`homeassistant.update_entity` = Store-Reload, `update.install`); der Supervisor verbietet Selbst-Updates direkt
- `diagnose.py` – Diagnose-Datei (`POST /api/diagnose`, Mehr → Verwaltung): Einträge, Einstellungen, Protokoll (Ringpuffer);
  Zugangsdaten werden entfernt und zusätzlich überall im Text ersetzt, IBANs gekürzt. Neue geheime Einstellungen in
  `GEHEIME_EINSTELLUNGEN` eintragen!
- Aufteilen (`aufteilen` in `app.js`): `teilLesen` versteht Betrag, „50 %“, „1/3“ und „0,5“ (Test: `tests/test_zahlung.js`); Vorschlagsliste gemeinsam mit `erfassen` über `vorschlaegeZeigen`;
  zurück zum Eintrag über `blattMerken()` (legt ein Blatt samt Eingaben beiseite, Knopf `data-zurueck`)
- `eintraege.fix` (1 fix, 0 variabel, NULL automatisch) geht in „Fix & variabel“ und Monatsbericht allem vor (`fixGesetzt` in `app.js`,
  `ist_fix` in `monatsbericht.py`); Massenänderung `POST /api/eintraege/fix`
- `kategorien.fix=1`: Kategorie zählt in „Fix & variabel“ immer als fix (`katFix` in `app.js`); Massenänderung über
  `POST /api/eintraege/kategorie` (Filter wie die Liste, Rückgängig per `vorher`)
- Reihenfolge der Kategorien: `main.kategorien_sortiert()` (Einstellung `kat_auto`: 12m = Standard, alle, aus = eigene `sortierung`);
  `app.js` übernimmt die Reihenfolge aus `/api/meta`, Ziehen schaltet auf „aus“
- Übersicht: Kategorie antippen klappt `kategorieDetail` auf (Top 5, letzte fünf Zeiträume); offene Kategorie in `S.katOffen`, bleibt beim Blättern offen.
  Farbband (`bandWaehlen`, `S.bandAuswahl`): nur diese Kategorie, gleich aufgeklappt; zurück über Band, Zeile oder `#kat-alle`
- Übersicht: Balken antippen zeigt darunter `balkenTop` (Top 3, „Weitere Ausgaben“ → Einträge); gewählter Balken in `S.balkenOffen`
- Überschriften: `.abschnitt` über dem Kasten (Textfarbe, rechts `.neben`), im Kasten `.kd-titel`/`.block h2` und bei Tagen `.tag-kopf` in Grau. Nie eine Abschnittsüberschrift in den Kasten
- Tabs: uebersicht, eintraege, bilanz (`fixVariabelAnsicht`, Seite `FV_SEITE`), mehr. Verlauf ist Unterseite von „Mehr“ (oder `S.tab = "verlauf"` aus der Übersicht)
- Haushaltsbilanz oben: `fvKopf(d)`, zwei Säulen; Betrag im Teil, unter 44 px Höhe daneben mit Linie (`.bk-daneben`; fehlt etwas, zwischen den Säulen: `.bk-mitte`); Farben `--fix`/`--variabel`
- Haushaltsbilanz: stehende Zeitraumzeile `.fv-fest`; Teile immer in `fvMitAnker(() => …)` einsetzen (hält Abschnitt bzw. offene Kategorie über
  `data-anker` an ihrem Platz), nach jedem `await` `fvNr` prüfen; offene Kategorien in `S.fv.offen`
- App-Sperre am Ende von `app.js` (`sperre()`, `pinFeld`, `sperreZeigen`): nur iOS, nur im Browser (`ausgaben_sperre`, PBKDF2), reiner Sichtschutz; Face ID über
  WebAuthn ohne Server, geht nie über IP-Adressen. `ausgaben_sperre*` nicht in die Diagnose-Datei
- Runterziehen: auf Unterseiten `$(".kopf").ziehen = () => Promise` setzen (Konto: `kontoAktualisieren`, Vermögen: `allesAktualisieren`)
- Umsatzabruf: immer `abrufBlatt({ banken, tr, starten, danach })` in `app.js` (ein Kasten je Quelle, TAN/Freigabe darin); `toast` nur für kurze Bestätigungen
  oder wenn das Fenster zu ist. `auftragStarten` fragt nur die PIN ab und öffnet es. In die Banking-App nie von selbst wechseln, nur über den Knopf (`q.app`: `TR_APP`, sonst `bankApp` mit der App-Store-Nummer aus `VORLAGEN`). Offene Seiten laden nach einem Update selbst neu (`fassungPruefen`,
  vergleicht `?v=` mit `fassung` aus `/api/ping`)
- Haushaltsbilanz: Kategorie voller Gutschriften ohne `einnahme=1` → Hinweis mit `alsEinnahme()`; „So lassen“ je Gerät in `ausgaben_gutschrift_bleibt`
- Scrollen: nie `window.scrollY/scrollTo/scrollBy`, immer `rolle.y/zu/um/max` (`app.js`). In der iOS-Web-App (`navigator.standalone` → `html.rolle`)
  scrollt `body` in sich und das Fenster steht still; sonst das Fenster. `scroll`-Zuhörer am Fenster brauchen `capture: true`. body nie `padding` geben (verschiebt sticky)
- `versatzAusgleichen()` in `app.js`: iOS-26-Fehler WebKit 297779 (feste Leisten wandern nach dem Schließen der Tastatur); misst `visualViewport.offsetTop`,
  setzt `--versatz` und `html.versetzt`. Neue `position: fixed`/`sticky`-Elemente am Ende von `app.css` eintragen
- Schalter „Künftig genauso einordnen“ (`#regel`, `regelZeigen` in `app.js`): an = Regel vorhanden, geht bei Änderung (und bei „prüfen“) von selbst an; Stand aus `/api/eintraege/{id}/regel`, abgeschaltet je
  Händler in der Einstellung `regel_aus:<muster>`. `PUT` mit `regel_lernen` (Stellung) und `regel_ausdruecklich` (von Hand umgelegt); ausgeschaltet
  bei anderer gemerkter Kategorie = nur Ausnahme, Regel bleibt (`kategorisierung.nicht_merken`)
- Suche: `auswertung.suche_zerlegen` (Datum/Zeitraum/Monat, „Titel“ nur in der Bezeichnung, „22€“ genauer Betrag, „2023“ Jahr, „März 2024“ Monat, Rest Wörter/Betrag);
  Vorschläge unter dem Suchfeld: `suchVorschlaege()` (`/api/vorschlaege`, Kategorien aus `S.meta`);
  gleiche Regeln offline in `sucheZerlegen` (`app.js`) – beide gleich halten
- Durchsicht (`nachholenAnsicht`): Suche im Browser mit `sucheZerlegen` + `suchePasst` (auch von `offlineFiltern` genutzt). Mit Suchtext
  entscheidet der Knopf nur über die Treffer, nie über ausgeblendete Umsätze; `S.nach` hält Auswahl/Änderungen bis zur Entscheidung
- Verlauf der Treffer (`suchVerlauf`/`svZeichnen` in `app.js`, `auswertung.suchverlauf`): gleiche Filter und Summen wie die Liste. Balken antippen setzt den echten
  Filter „Zeitraum“ (`S.suche.wahl` merkt den vorherigen), damit Markieren und Massenänderung nur das Sichtbare treffen; lösen mit `svLoesen()`
- Filter „Herkunft“: `auswertung.HERKUNFT` (hand/csv/bank/tr/next; CSV = `quelle='bank'` mit `quelle_ref LIKE 'datei%'`),
  offline `herkunftPasst` in `app.js` – beide gleich halten
- Markieren: `S.auswahl` + `auswahlStarten/auswahlZeigen` in `app.js` (Leiste `#auswahl-leiste`, `body.markieren`);
  `POST /api/eintraege/loeschen` (`ids` oder `filter`+`ausser`, Antwort `papierkorb`), `/api/eintraege/wiederherstellen`,
  `/api/eintraege/bezeichnung` (Name, optional `merken` → Regel je Händler, Rückgängig per `vorher`); beide Massenänderungen nehmen „prüfen“ weg (Name nur mit `geprueft`), Kategorie zieht gelernte Regeln mit
- Zielseite beim Öffnen: `zielseite()` in `app.js` (`#pruefen` oder `?ansicht=pruefen`, im HA-Panel aus der Adresse des
  Elternfensters gelesen, weil HA nichts an das Add-on weiterreicht)
- Seite „Konten & Banken“: `kontenAnsicht` (verbundene Banken inkl. Trade Republic und Bondora, dazu selbst geführte Konten); Name/Logo des
  Kontos einer Bank über `kontoZeile` auf ihrer Seite. Es gibt keine getrennten Seiten „Konten“ und „Banken“ mehr
- Konto löschen: `main._konto_loeschpruefung` (Sperren, Ziele), Einträge wandern immer auf ein anderes Konto
- `next_import.py`, `export.py`, `auswertung.py`, `waehrung.py`, `einstellungen.py`
- `static/` – Web-App ohne Build-Schritt (`index.html`, `app.js`, `app.css`, Symbole)
- Zwei Layouts (Mehr → Design): „Klassisch“ = nur `app.css`, „iOS“ = zusätzlich `ios.css`, das ausschließlich unter `html.ios`
  wirkt (prüft `tests/test_design.py`). Umschalten: `designAnwenden(farbe, modus, layout)`, Server `main.darstellung()` (`LAYOUTS`,
  je Layout eine eigene Farbe). In `app.js`: `istIos()`; `.nur-ios`/`.nur-klassisch` für Textteile, `.gruppe` = Felder, die im
  iOS-Layout eine gemeinsame Karte bilden, `checkZeile` mit „<b>Titel</b> – Erklärung“, Auswahllisten als Menü über
  `sheetOeffnen(html, { menue: knopf })`, kleiner Titel beim Scrollen `#titelleiste` (oben deckend, nie `backdrop-filter` am oberen Rand: iOS 26 macht sonst die Statusleiste durchsichtig). Symbole sind selbst gezeichnet (`--i-…` in
  `ios.css`), keine SF Symbols. **Neue Oberflächenteile immer in beiden Layouts ansehen**, hell und dunkel
- Drück-Feedback wie in iOS: `druckFeedback()` in `app.js` setzt `.gedrueckt`/`.losgelassen` auf Knöpfe; das Aussehen je
  Knopfart (Listenzeile grau, Textknopf blass, Kachel gibt nach) steht in `app.css` unter „Drück-Feedback“ – neue
  Listen- oder Kachel-Klassen dort ergänzen
- `sprache.py` – Spracherkennung über HA (`stt.*`, `GET/POST /api/sprache`, rohes PCM 16 kHz); Ton nie speichern
- Spracheingabe: `spracheingabe()` in `app.js`: HA (`spracheUeberHa`, eigene Aufnahme) → Browser (iOS nur einmal je App-Start,
  WebKit 321436) → Tastatur-Mikrofon; `gesprochenLesen()` macht aus „12 Euro 50“ einen
  Betrag und läuft vor jeder Schnelleingabe (`schnellLesen`)
- Tesla-Browser: `leertasteFuerTesla()` in `app.js` blendet im fokussierten Textfeld den Knopf `#leertaste` ein (`IST_TESLA`)
- Scrollposition beim Zurück: `seitenwechsel(schluessel)` + `scrollSetzen(y)` in `app.js` (Stapel `SEITEN`); neue Seiten,
  die nicht über `unterseite()` laufen, müssen das selbst aufrufen (siehe `pruefenAnsicht`, `mehrAnsicht`)
- App-Wechsel: `neuZeichnen` springt von Unterseiten unter „Mehr“ nie weg. `S.unterseiteAktiv` = neu zeichnen, sonst bleibt die Seite stehen; mit offener Eingabe
  (`eingabeOffen`) immer. `S.unterseiteNeu` nur nach Änderungen an Einträgen. Kein Selbst-Neuladen auf Unterseiten
- Zurück-Geste vom linken Rand und Animation des „‹“-Knopfs: `zurueckGeste`/`zurueckAnimiert` in `app.js`; greift auf
  `.kopf > #zurueck` mit `onclick` (Handler immer per `.onclick =` setzen). Darunter liegt das Abbild der vorherigen Seite
  aus `SEITEN.stapel[].bild`. `html, body { overflow-x: clip }` und `minimum-scale=1` nicht entfernen: Sonst verkleinert iOS beim
  Gleiten die ganze Ansicht

## Aufbau `whatsapp_archiv/app`

- `server.py` – aiohttp, liefert ein vorhandenes Archiv aus (Mac-App „WhatsApp-Archiv“ erzeugt es aus dem
  iPhone-Backup). Archivsuche unter `/media` und `/share`, Zugriffsschutz wie bei Ausgaben (Ingress-IP frei,
  sonst Token per `?t=` oder Cookie `wa_token`). Range-Anfragen für Videos auf iOS.
- `viewer.html` – Viewer-Oberfläche; ersetzt beim Ausliefern die `viewer/index.html` aus dem Archiv, damit
  Verbesserungen per Add-on-Update ankommen. Daten (`viewer/data/*.js`, `viewer/thumbs/`) kommen aus dem Archiv.
- Offline-Betrieb: Cache in `/data/cache` (Viewer-Daten, `thumbs/`, optional `large/`), Abgleich im
  Hintergrund, wenn das NAS erreichbar ist; NAS-Zugriffe laufen mit Timeout in eigenem Thread-Pool
  (hängende SMB-Mounts dürfen den Server nicht blockieren). `/api/status`, `/api/wake` (Wake-on-LAN über
  Core-API, danach Supervisor `/mounts/<name>/reload`). Cache per `backup_exclude` aus Backups ausgenommen.
- `viewer.html` stammt aus der Mac-App (`wa_viewer.PAGE`) – Änderungen an beiden Stellen gleich halten.
- **Slug `whatsapp_archiv` nie ändern.**

## Tests

```bash
pip install -r ausgaben/requirements.txt -r whatsapp_archiv/requirements.txt pillow
python tests/test_tr.py
python tests/test_beleg.py
python tests/test_ki.py
python tests/test_anteile.py
python tests/test_offline.py
python tests/test_update.py
python tests/test_mehrdeutig.py
python tests/test_banken.py
python tests/test_tan.py
python tests/test_bankfehler.py
python tests/test_comdirect.py
python tests/test_bargeld.py
python tests/test_umbuchung.py
python tests/test_ueberweisung.py
python tests/test_ausblenden.py
python tests/test_einnahmen.py
python tests/test_diagnose.py
python tests/test_csv_import.py
python tests/test_logos.py
python tests/test_suche.py
python tests/test_markieren.py
python tests/test_anteil_ha.py
python tests/test_monatsbericht.py
python tests/test_sprache.py
python tests/test_design.py
python tests/test_kontostand.py
python tests/test_konten.py
python tests/test_bondora.py
python tests/test_depotverlauf.py
python tests/test_regel_schalter.py
node tests/test_gesprochen.js
node tests/test_suche_app.js
node tests/test_zahlung.js
python tests/test_whatsapp_archiv.py
```

Die Tests laufen ohne Netz: pytr und die Claude-API werden nachgebaut (`tests/fake_pytr.py`).
GitHub Actions führt sie bei jedem Push aus. Änderungen an der Oberfläche zusätzlich im
iPhone-Format (390×844) prüfen.
