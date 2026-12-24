"""CSV-Import für „Altbestand nachholen“: Banking4-, DKB- und comdirect-Exporte lesen, Durchsicht mit
Duplikaterkennung (von Hand/Next erfasst, schon per FinTS geholt), Umbuchungen, Nur Einnahmen, Wiederholung.
Alle Daten hier sind erfunden."""
import json
from datetime import date
import os
import sys
import tempfile

T = tempfile.mkdtemp(prefix="ausgaben_test_")
json.dump({"ki_aktiv": False, "pytr_verzeichnis": T, "zugriffs_token": "test"}, open(T + "/opt.json", "w"))
os.environ.update(AUSGABEN_DB=T + "/t.db", AUSGABEN_OPTIONEN=T + "/opt.json", AUSGABEN_TLS=T + "/tls")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ausgaben"))
from fastapi.testclient import TestClient  # noqa: E402
from app import csv_import, db  # noqa: E402
from app.main import app  # noqa: E402


def pruef(name, bed):
    print(("OK   " if bed else "FEHL ") + name)
    assert bed, name


BANKING4 = (
    "Chevron;SplitIcon;CategoryIcon;EntryDate;PayeePayerName;Purpose;Category;Value;EntryBalance;FlagIcon;NotesIcon\r\n"
    ";Einzelbuchung;;15.07.2026;Muster Baumarkt GmbH;Girokartenumsatz;;-353,16;1.000,00;Unerledigt;\r\n"
    ";Einzelbuchung;;14.07.2026;PayPal Europe S.a.r.l. et Cie;1043 PP.1234.PP . SHOP, Ihr Einkauf bei SHOP;;-14,99;1.353,16;Unerledigt;\r\n"
    ";Einzelbuchung;Umbuchung;01.07.2026;Max Muster, Erika Muster;Dauerauftrag auf Tagesgeld;Umbuchung;-50,00;1.368,15;Unerledigt;\r\n"
    ";Einzelbuchung;;30.06.2026;Familienkasse;Kindergeld KG123;;255,00;1.418,15;Unerledigt;\r\n"
    ';Einzelbuchung;;29.06.2026;"Bäckerei ""Zum Korn""\n/Musterstadt//DE";Girokartenumsatz;;-1.234,50;1.163,15;Erledigt;\r\n'
    ";Einzelbuchung;;01.04.2026;;Abrechnung 31.03.2026 siehe Anlage;;0,00;2.397,65;Unerledigt;\r\n"
    ";Einzelbuchung;;10.02.2021;Muster Versand AG;Bestellung 4711;;-19,90;2.397,65;Unerledigt;\r\n"
).encode("cp1252")

DKB = (
    '"Girokonto";"DE00 1234 5678 9012 3456 78"\n""\n"Kontostand vom 01.08.2026:";"1.000,00 €"\n""\n'
    '"Buchungsdatum";"Wertstellung";"Status";"Zahlungspflichtige*r";"Zahlungsempfänger*in";"Verwendungszweck";'
    '"Umsatztyp";"IBAN";"Betrag (€)";"Gläubiger-ID";"Mandatsreferenz";"Kundenreferenz"\n'
    '"01.08.26";"01.08.26";"Gebucht";"Max Muster";"Stadtwerke Muster";"Abschlag Strom";"Ausgang";"DE11111111111111111111";"-80,00 €";"";"";""\n'
    '"02.08.26";"02.08.26";"Vorgemerkt";"Max Muster";"Kiosk";"Zeitung";"Ausgang";"";"-3,00 €";"";"";""\n'
    '"03.08.26";"03.08.26";"Gebucht";"Arbeitgeber GmbH";"Max Muster";"Lohn/Gehalt 07/2026";"Eingang";"DE22222222222222222222";"3.100,00 €";"";"";""\n'
).encode("utf-8-sig")

COMDIRECT = (
    ';\n"Umsätze Girokonto";"Zeitraum: 30 Tage";\n"Neuer Kontostand";"1.000,00 EUR";\n\n'
    '"Buchungstag";"Wertstellung (Valuta)";"Vorgang";"Buchungstext";"Umsatz in EUR";\n'
    '"05.08.2026";"05.08.2026";"Lastschrift / Belastung";"Auftraggeber: Musterversicherung AG Buchungstext: Beitrag 08/2026";"-45,10";\n'
    '"Alter Kontostand";"955,00 EUR";\n'
).encode("cp1252")

# ---- Lesen
u, info = csv_import.lesen(BANKING4)
pruef("Banking4 erkannt", info["format"] == "Banking4" and info["zeilen"] == 6 and info["uebersprungen"] == 1)
pruef("Zeitraum der Datei", info["von"] == "2021-02-10" and info["bis"] == "2026-07-15")
pruef("Beträge mit Tausenderpunkt und Vorzeichen", [x["betrag_konto"] for x in u][:5] == [-353.16, -14.99, -50.0, 255.0, -1234.5])
pruef("Zeilenumbruch im Namen bereinigt", u[4]["gegenpartei"] == 'Bäckerei "Zum Korn" /Musterstadt//DE')
pruef("Banking4-Kategorie Umbuchung", u[2]["art_vorgabe"] == "umbuchung" and u[0]["art_vorgabe"] is None)

u, info = csv_import.lesen(DKB)
pruef("DKB erkannt (Vorspann, vorgemerkt ausgelassen)", info["format"] == "DKB" and info["zeilen"] == 2)
pruef("DKB: Empfänger bei Ausgabe, Zahler bei Gutschrift", u[0]["gegenpartei"] == "Stadtwerke Muster" and u[1]["gegenpartei"] == "Arbeitgeber GmbH")
pruef("DKB: zweistelliges Jahr, IBAN, Umsatztyp", u[0]["datum"] == "2026-08-01" and u[0]["iban_gegen"].startswith("DE11") and u[0]["buchungstext"] == "Ausgang")

u, info = csv_import.lesen(COMDIRECT)
pruef("comdirect erkannt, Summenzeile ausgelassen", info["format"] == "comdirect" and info["zeilen"] == 1 and u[0]["betrag_konto"] == -45.1)
pruef("comdirect: Buchungstext als Zweck", "Musterversicherung" in u[0]["zweck"])

for kaputt in (b"Hallo;Welt\n1;2\n", b""):
    try:
        csv_import.lesen(kaputt)
        pruef("Fremde Datei abgelehnt", False)
    except ValueError:
        pruef("Fremde Datei abgelehnt", True)

# ---- Durchsicht über die API
H = {"X-Ausgaben-Token": "test"}
with TestClient(app) as c:
    from app import fints_sync
    kats = {k["name"]: k for k in c.get("/api/meta", headers=H).json()["kategorien"]}
    andere = next(k["id"] for k in kats.values() if not k["einnahme"])
    bar = db.konto_id("Bargeld")
    giro, _ = db.x("INSERT INTO konten(name, typ, icon) VALUES ('Testgiro', 'bank', '🏦')")
    bank_id, _ = db.x("INSERT INTO banken(name, blz, url, login, pin, konten, konto_id) VALUES (?,?,?,?,?,?,?)",
                      ("Testbank", "12345678", "https://fints.example", "1", "", json.dumps([{"schluessel": "DE00", "name": "Giro", "aktiv": True}]), giro))

    def eintrag(datum, betrag, quelle="manuell", konto=None, ref=None, bez="vorhanden", kat=None):
        eid, _ = db.x("INSERT INTO eintraege(datum, betrag, waehrung, betrag_eur, kategorie_id, bezeichnung, quelle, quelle_ref, konto_id) "
                      "VALUES (?, ?, 'EUR', ?, ?, ?, ?, ?, ?)", (datum + "T10:00:00", betrag, betrag, kat or andere, bez, quelle, ref, konto))
        return eid

    # vorhandene Einträge
    eintrag("2026-07-14", 353.16, konto=bar)                # von Hand, einen Tag früher, Bargeld-Konto
    eintrag("2026-07-05", 14.99, konto=bar)                 # PayPal-Kauf 9 Tage vor der Abbuchung
    eintrag("2026-06-29", 1234.5, "bank", giro, "bank7:alt")  # schon per Bankabruf da (gleiches Konto)
    next_id = eintrag("2021-02-10", 19.9, "next", bez="Muster Versand")  # aus Next: gleicher Tag, Betrag und Name
    eintrag("2026-07-01", 50.0, konto=bar)                  # gleicher Tag/Betrag, aber Umbuchung → bleibt Umbuchung

    def hochladen(daten, **form):
        return c.post(f"/api/banken/{bank_id}/csv", headers=H, files={"datei": ("umsaetze.csv", daten, "text/csv")},
                      data={"konto": "DE00", **form})

    def offen():
        return {z["betrag"]: z for z in c.get(f"/api/nachholen?bank_id={bank_id}", headers=H).json()}

    r = hochladen(BANKING4)
    pruef("Import angenommen", r.status_code == 200)
    r = r.json()
    o = offen()
    pruef("Text nennt Datei, Zeitraum und Ausgelassene", "Banking4" in r["text"] and "10.02.2021" in r["text"] and "gibt es schon genau so" in r["text"])
    pruef("Next: gleicher Tag und Betrag → gar nicht angeboten", 19.9 not in o and r["schon_erfasst"] == 2)
    pruef("Schon per Bankabruf da (gleiches Konto, gleicher Tag) → gar nicht angeboten", 1234.5 not in o)
    pruef("Einen Tag daneben → angeboten, aber abgewählt", o[353.16]["duplikat_id"] is not None)
    pruef("PayPal 9 Tage später → angeboten, abgewählt", o[14.99]["duplikat_id"] is not None)
    pruef("Kindergeld als Einnahme", o[-255.0]["art"] == "einnahme")
    pruef("Umbuchung bleibt Umbuchung", o[50.0]["art"] == "umbuchung")
    pruef("Nichts direkt übernommen", db.q1("SELECT COUNT(*) n FROM eintraege WHERE quelle='bank'")["n"] == 1)

    # Durchsicht mit Suche: nur über die Treffer entscheiden, der Rest bleibt offen
    vorher = len(c.get(f"/api/nachholen?bank_id={bank_id}", headers=H).json())
    r = c.post("/api/nachholen/uebernehmen", headers=H, json={"eintraege": [], "verwerfen": [o[50.0]["id"]]}).json()
    pruef("Teilentscheidung lässt den Rest offen", r == {"uebernommen": 0, "verworfen": 1}
          and len(c.get(f"/api/nachholen?bank_id={bank_id}", headers=H).json()) == vorher - 1)
    db.x("UPDATE bank_nachholen SET status='offen' WHERE id=?", (o[50.0]["id"],))

    r2 = hochladen(BANKING4).json()
    pruef("Dieselbe Datei nochmal: nichts doppelt", r2["neu"] == 0)

    # Zwei gleiche Käufe am selben Tag, nur einer von Hand erfasst → einer fällt weg, der andere ist neu
    eintrag("2025-03-12", 3.5, konto=giro, bez="Bäckerei")
    zwei = ("Chevron;SplitIcon;CategoryIcon;EntryDate;PayeePayerName;Purpose;Category;Value;EntryBalance;FlagIcon;NotesIcon\r\n"
            ";Einzelbuchung;;12.03.2025;Bäckerei;Kaffee;;-3,50;1,00;Unerledigt;\r\n"
            ";Einzelbuchung;;12.03.2025;Bäckerei;Kaffee;;-3,50;1,00;Unerledigt;\r\n").encode("cp1252")
    r3 = hochladen(zwei).json()
    kaffee = [z for z in c.get(f"/api/nachholen?bank_id={bank_id}", headers=H).json() if z["betrag"] == 3.5]
    pruef("Zwei gleiche Käufe, einer erfasst: 1 weg, 1 neu", r3["schon_erfasst"] == 1 and len(kaffee) == 1 and kaffee[0]["duplikat_id"] is None)

    # Bar bezahlt (anderes Konto) am selben Tag mit gleichem Betrag: nicht weglassen, nur abwählen
    eintrag("2025-04-01", 6.0, konto=bar)
    bar_csv = ("Chevron;SplitIcon;CategoryIcon;EntryDate;PayeePayerName;Purpose;Category;Value;EntryBalance;FlagIcon;NotesIcon\r\n"
               ";Einzelbuchung;;01.04.2025;PAYPAL *freund;Spotify;;-6,00;1,00;Unerledigt;\r\n").encode("cp1252")
    r4 = hochladen(bar_csv).json()
    z6 = [z for z in c.get(f"/api/nachholen?bank_id={bank_id}", headers=H).json() if z["betrag"] == 6.0]
    pruef("Anderes Konto: angeboten und abgewählt statt weggelassen", r4["schon_erfasst"] == 0 and z6 and z6[0]["duplikat_id"])

    # Übernehmen, dann holt der Bankabruf dieselben Buchungen: nicht doppelt
    fints_sync.nachholen_uebernehmen([{"id": o[-255.0]["id"]}, {"id": o[19.9 if 19.9 in o else 353.16]["id"]}])
    bank = fints_sync.bank_laden(bank_id)
    fints = [{"konto": "DE00", "datum": "2026-06-30", "betrag_konto": 255.0, "waehrung": "EUR", "gegenpartei": "FAMILIENKASSE",
              "zweck": "KINDERGELD KG123 anders formatiert", "buchungstext": "Gutschrift", "iban_gegen": ""}]
    e = fints_sync._nachholen_speichern(bank, [dict(x) for x in fints])
    pruef("Bankabruf nach Datei-Import: Kindergeld nicht doppelt", e["neu"] == 0 and e["schon_erfasst"] == 1)
    lauf = fints_sync._laufend_speichern(bank, [dict(x) for x in fints], date(2026, 1, 1))
    pruef("Laufender Abruf nach Datei-Import: nicht doppelt", lauf["neu"] == 0 and lauf["schon_aus_datei"] == 1)

    # Gleicher Tag und Betrag, aber inhaltlich verschieden: Namen → gelernte Kategorie → KI
    from app import kategorisierung
    tanken = next(k["id"] for k in kats.values() if not k["einnahme"] and k["id"] != andere)
    db.x("INSERT INTO regeln(muster, kategorie_id, bezeichnung) VALUES ('aral', ?, 'Tanken')", (tanken,))
    eintrag("2025-05-02", 61.2, "next", bez="Tanken", kat=tanken)       # gelernte Kategorie passt → weg, ohne KI
    eintrag("2025-05-03", 42.0, "next", bez="Restaurant Adria")         # KI: anderer Kauf
    eintrag("2025-05-04", 17.5, "next", bez="Geschenk Oma")             # KI: derselbe Kauf
    eintrag("2025-05-05", 9.99, "next", bez="Kino")                     # KI antwortet nicht → ungeprüft
    gefragt = []

    def ki(paare):
        gefragt.extend(p["buchung"]["haendler"] for p in paare)
        return {p["nr"]: p["buchung"]["haendler"] != "Shell Station" for p in paare if p["buchung"]["haendler"] != "Unbekannt"}
    kategorisierung.gleich_pruefen = ki
    inhalt = ("Chevron;SplitIcon;CategoryIcon;EntryDate;PayeePayerName;Purpose;Category;Value;EntryBalance;FlagIcon;NotesIcon\r\n"
              ";Einzelbuchung;;02.05.2025;ARAL Station 123;Kartenzahlung;;-61,20;1,00;Unerledigt;\r\n"
              ";Einzelbuchung;;03.05.2025;Shell Station;Kartenzahlung;;-42,00;1,00;Unerledigt;\r\n"
              ";Einzelbuchung;;04.05.2025;Amazon Payments;Bestellung;;-17,50;1,00;Unerledigt;\r\n"
              ";Einzelbuchung;;05.05.2025;Unbekannt;;;-9,99;1,00;Unerledigt;\r\n").encode("cp1252")
    r7 = hochladen(inhalt).json()
    z = {x["betrag"]: x for x in c.get(f"/api/nachholen?bank_id={bank_id}", headers=H).json() if x["datum"].startswith("2025-05")}
    pruef("Gelernte Kategorie passt → ausgelassen, ohne KI", 61.2 not in z and "ARAL Station 123" not in gefragt)
    pruef("KI: anderer Kauf → angeboten, als neu markiert", z[42.0]["abgleich"] == "anders" and z[42.0]["duplikat_id"])
    pruef("KI: derselbe Kauf → ausgelassen", 17.5 not in z)
    pruef("Ohne KI-Antwort → angeboten, ungeprüft", z[9.99]["abgleich"] == "unklar")
    pruef("Ergebnis zählt richtig", r7["schon_erfasst"] == 2 and r7["anders"] == 1 and r7["duplikate"] == 1)
    pruef("Ergebnistext nennt anderen Kauf", "anderer Kauf" in r7["text"])

    r5 = hochladen(DKB, nur_einnahmen="1").json()
    pruef("Nur Einnahmen: nur das Gehalt", r5["neu"] == 1 and r5["einnahme"] == 1 and r5["ausgelassen"] == 1)

    r6 = hochladen(COMDIRECT, von="2026-09-01")
    pruef("Zeitraum ohne Umsätze → verständlicher Fehler", r6.status_code == 422 and "Zeitraum" in r6.json()["detail"])
    pruef("Fremde Datei → 422", hochladen(b"kein,csv\n1,2\n").status_code == 422)
    pruef("Unbekannte Bank → 404", c.post("/api/banken/999/csv", headers=H, files={"datei": ("a.csv", BANKING4)}).status_code == 404)
print("Alle CSV-Import-Tests bestanden")
