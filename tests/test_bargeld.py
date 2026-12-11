"""Bargeldabhebungen: werden bei Trade Republic und Banken nicht als Ausgabe übernommen (abschaltbar)."""
import json
import os
import sys
import tempfile
from datetime import date, datetime, timezone

T = tempfile.mkdtemp(prefix="ausgaben_test_")
json.dump({"ki_aktiv": False, "pytr_verzeichnis": T}, open(T + "/opt.json", "w"))
os.environ.update(AUSGABEN_DB=T + "/t.db", AUSGABEN_OPTIONEN=T + "/opt.json")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ausgaben"))
from app import db, fints_sync, kategorisierung, tr_sync  # noqa: E402

db.verbindung()
fints_sync.schema_anlegen()


def pruef(name, bed):
    print(("OK   " if bed else "FEHL ") + name)
    assert bed, name


ist = kategorisierung.ist_bargeldabhebung
pruef("TR-Typ ATM", ist("CARD_SUCCESSFUL_ATM_WITHDRAWAL"))
for text in ["BARGELDAUSZAHLUNG", "Auszahlung GAA", "GA-Auszahlung Sparkasse", "Bargeld-Auszahlung", "Geldautomat Minden",
             "Abhebung", "ATM 1234 Berlin", "Cash withdrawal"]:
    pruef(f"Bank-Text {text!r}", ist("", text))
for text in ["REWE Markt", "Batman Shop", "Gaststätte Atmosphäre", "Lastschrift Stadtwerke", "Garage"]:
    pruef(f"keine Abhebung: {text!r}", not ist("CARD_TRANSACTION", text))

# Trade Republic
grenze = datetime(2026, 12, 1, tzinfo=timezone.utc)
atm = {"id": "x1", "eventType": "CARD_SUCCESSFUL_ATM_WITHDRAWAL", "timestamp": "2026-12-10T14:00:00.000+0000",
       "title": "Sparkasse", "amount": {"value": -300.0, "currency": "EUR"}, "status": "EXECUTED"}
kauf = {"id": "x2", "eventType": "CARD_TRANSACTION", "timestamp": "2026-12-10T15:00:00.000+0000",
        "title": "Rossmann", "amount": {"value": -16.26, "currency": "EUR"}, "status": "EXECUTED"}
ids = tr_sync._verarbeiten([atm, kauf], grenze)
pruef("TR: nur der Einkauf übernommen", len(ids) == 1 and not db.q1("SELECT 1 FROM eintraege WHERE quelle_ref='tr:x1'"))

db.setze_einstellung("bargeld_ignorieren", "0")
tr_sync._verarbeiten([atm], grenze)
pruef("TR: abgeschaltet -> Abhebung übernommen", db.q1("SELECT 1 FROM eintraege WHERE quelle_ref='tr:x1'"))
db.setze_einstellung("bargeld_ignorieren", "1")
tr_sync._verarbeiten([atm], grenze)
pruef("TR: wieder an -> vorhandene Abhebung beim Abruf entfernt", not db.q1("SELECT 1 FROM eintraege WHERE quelle_ref='tr:x1'"))
tr_sync._verarbeiten([atm], grenze)
pruef("TR: kommt nicht wieder", not db.q1("SELECT 1 FROM eintraege WHERE quelle_ref='tr:x1'"))

# Bank (FinTS)
konto = db.konto_id("Bargeld")
bank = {"id": 9, "konto_id": konto}


def umsatz(text, betrag):
    return {"konto": "DE00", "datum": "2026-12-10", "betrag_konto": betrag, "waehrung": "EUR", "gegenpartei": "",
            "zweck": text, "buchungstext": "", "iban_gegen": ""}


r = fints_sync._laufend_speichern(bank, [umsatz("BARGELDAUSZAHLUNG GA 1234", -200.0), umsatz("Edeka", -12.5)], date(2026, 12, 1))
pruef("Bank: Abhebung als Umbuchung ausgelassen", r["neu"] == 1 and r["umbuchungen"] == 1)
pruef("Bank: Gutschrift am Automaten (Einzahlung) bleibt Gutschrift",
      fints_sync._art(umsatz("Einzahlung Geldautomat", 50.0), set(), []) == "gutschrift")

# Einnahmen: weder laufend noch beim Nachholen
r = fints_sync._laufend_speichern(bank, [umsatz("Rückzahlung Kinokarten", 25.0)], date(2026, 12, 1))
pruef("Laufend: unbekannte Gutschrift nicht übernommen", r["neu"] == 0 and r["gutschriften"] == 1)
bank_n = {"id": 1, "konto_id": konto}
erg = fints_sync._nachholen_speichern(bank_n, [{**umsatz("Erstattung Finanzamt", 1980.0), "ref": "n1"},
                                               {**umsatz("Mediamarkt", -99.0), "ref": "n2"}])
pruef("Nachholen: Einnahme nicht in der Durchsicht", erg["gutschrift"] == 1 and erg["neu"] == 1
      and not db.q1("SELECT 1 FROM bank_nachholen WHERE ref='n1'"))

# comdirect: „Übertrag / Überweisung“ ist der Buchungstext jeder Überweisung, keine Umbuchung
b = fints_sync.umbuchung_begriffe()
ueberweisung = {**umsatz("Miete Dezember", -1290.0), "gegenpartei": "Max Vermieter", "buchungstext": "Übertrag / Überweisung"}
pruef("comdirect-Überweisung ist Ausgabe", fints_sync._art(ueberweisung, set(), b) == "ausgabe")
pruef("…auch in Großschrift ohne Umlaut", fints_sync._art({**ueberweisung, "buchungstext": "UEBERTRAG / UEBERWEISUNG"}, set(), b) == "ausgabe")
pruef("Echte Umbuchung bleibt Umbuchung", fints_sync._art({**ueberweisung, "zweck": "Übertrag auf eigenes Konto"}, set(), b) == "umbuchung")
pruef("Eigene IBAN bleibt Umbuchung", fints_sync._art({**ueberweisung, "iban_gegen": "DE001"}, {"DE001"}, b) == "umbuchung")
print("Alle Bargeld-Tests bestanden")
