"""CSV-Import für „Altbestand nachholen“: Banking4-, DKB- und comdirect-Exporte lesen, Durchsicht mit
Duplikaterkennung (von Hand/Next erfasst, schon per FinTS geholt), Umbuchungen, Nur Einnahmen, Wiederholung.
Alle Daten hier sind erfunden."""
import json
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
    kats = {k["name"]: k for k in c.get("/api/meta", headers=H).json()["kategorien"]}
    giro = db.konto_id("Bargeld")
    bank_id, _ = db.x("INSERT INTO banken(name, blz, url, login, pin, konten, konto_id) VALUES (?,?,?,?,?,?,?)",
                      ("Testbank", "12345678", "https://fints.example", "1", "", json.dumps([{"schluessel": "DE00", "name": "Giro", "aktiv": True}]), giro))
    andere = next(k["id"] for k in kats.values() if not k["einnahme"])
    # von Hand (z. B. aus Next) erfasst: Baumarkt am Kauftag, PayPal-Kauf 9 Tage vor der Abbuchung
    for datum, betrag, bez in (("2026-07-14T10:00", 353.16, "Baumarkt"), ("2026-07-05T10:00", 14.99, "Shop-Kauf")):
        c.post("/api/eintraege", headers=H, json={"datum": datum, "betrag": betrag, "waehrung": "EUR", "kategorie_id": andere,
                                                    "bezeichnung": bez, "konto_id": 1})
    # schon per FinTS geholt (Bank-Eintrag desselben Kontos, andere Referenz)
    db.x("INSERT INTO eintraege(datum, betrag, waehrung, betrag_eur, kategorie_id, bezeichnung, quelle, quelle_ref, konto_id) "
         "VALUES ('2026-06-29T00:00:00', 1234.5, 'EUR', 1234.5, ?, 'Bäckerei', 'bank', 'bankX:alt', ?)", (andere, giro))

    def hochladen(daten, **form):
        return c.post(f"/api/banken/{bank_id}/csv", headers=H, files={"datei": ("umsaetze.csv", daten, "text/csv")},
                      data={"konto": "DE00", **form})

    r = hochladen(BANKING4)
    pruef("Import angenommen", r.status_code == 200)
    r = r.json()
    zeilen = {z["bezeichnung"] or z["gegenpartei"]: z for z in c.get(f"/api/nachholen?bank_id={bank_id}", headers=H).json()}
    nach_betrag = {z["betrag"]: z for z in zeilen.values()}
    pruef("Text nennt Datei und Zeitraum", "Banking4" in r["text"] and "10.02.2021" in r["text"])
    pruef("Baumarkt: von Hand erfasst → Duplikat", nach_betrag[353.16]["duplikat_id"] is not None)
    pruef("PayPal 9 Tage später → trotzdem Duplikat", nach_betrag[14.99]["duplikat_id"] is not None)
    pruef("Schon per FinTS geholt → Duplikat", nach_betrag[1234.5]["duplikat_id"] is not None)
    pruef("Neuer alter Umsatz (2021) → neu", nach_betrag[19.9]["duplikat_id"] is None and nach_betrag[19.9]["art"] == "ausgabe")
    pruef("Kindergeld als Einnahme", nach_betrag[-255.0]["art"] == "einnahme")
    pruef("Umbuchung aus Banking4-Kategorie", nach_betrag[50.0]["art"] == "umbuchung")
    pruef("Nichts direkt übernommen", db.q1("SELECT COUNT(*) n FROM eintraege WHERE quelle='bank'")["n"] == 1)

    r2 = hochladen(BANKING4).json()
    pruef("Dieselbe Datei nochmal: nichts doppelt", r2["neu"] == 0)

    r3 = hochladen(DKB, nur_einnahmen="1").json()
    pruef("Nur Einnahmen: nur das Gehalt", r3["neu"] == 1 and r3["einnahme"] == 1 and r3["ausgelassen"] == 1)

    r4 = hochladen(COMDIRECT, von="2026-09-01")
    pruef("Zeitraum ohne Umsätze → verständlicher Fehler", r4.status_code == 422 and "Zeitraum" in r4.json()["detail"])
    r5 = hochladen(b"kein,csv\n1,2\n")
    pruef("Fremde Datei → 422", r5.status_code == 422)
    pruef("Unbekannte Bank → 404", c.post("/api/banken/999/csv", headers=H, files={"datei": ("a.csv", BANKING4)}).status_code == 404)
print("Alle CSV-Import-Tests bestanden")
