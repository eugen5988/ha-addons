"""Suche in den Einträgen: Datum, Zeitraum, Monat, „Titel“ in Anführungszeichen, Wörter und Beträge. Daten erfunden."""
import json
import os
import sys
import tempfile

T = tempfile.mkdtemp(prefix="ausgaben_test_")
json.dump({"ki_aktiv": False, "pytr_verzeichnis": T, "zugriffs_token": "test"}, open(T + "/opt.json", "w"))
os.environ.update(AUSGABEN_DB=T + "/t.db", AUSGABEN_OPTIONEN=T + "/opt.json", AUSGABEN_TLS=T + "/tls")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ausgaben"))
from fastapi.testclient import TestClient  # noqa: E402
from app import auswertung, db  # noqa: E402
from app.main import app  # noqa: E402


def pruef(name, bed):
    print(("OK   " if bed else "FEHL ") + name)
    assert bed, name


z = auswertung.suche_zerlegen
pruef("Einzelnes Datum", z("22.02.2023")[:2] == ("2023-02-22", "2023-02-22"))
pruef("Zeitraum mit Titel", z('22.02.2023 - 25.02.2023 "Wez"') == ("2023-02-22", "2023-02-25", ["Wez"], [], []))
pruef("Zeitraum mit „bis“ und kurzem Jahr", z("1.3.23 bis 5.3.23")[:2] == ("2023-03-01", "2023-03-05"))
pruef("Monat", z("02.2023 Wez") == ("2023-02-01", "2023-02-28", [], ["Wez"], []))
pruef("Deutsche Anführungszeichen", z("„Muster Laden“ 12,99")[2:] == (["Muster Laden"], ["12,99"], []))
pruef("Betrag bleibt Betrag", z("12.50") == (None, None, [], ["12.50"], []))
for q in ('22€', '"22€"', '22 €', '€22', '22,00 EUR', '„22€“'):
    pruef(f"Genauer Betrag: {q}", z(q) == (None, None, [], [], [22.0]))
pruef("Jahr allein", z("2023 Wez") == ("2023-01-01", "2023-12-31", [], ["Wez"], []))
pruef("Jahre als Zeitraum", z("2022 - 2023")[:2] == ("2022-01-01", "2023-12-31"))
pruef("Datum bleibt Datum", z("22.02.2023")[:2] == ("2023-02-22", "2023-02-22") and z("2023-02")[:2] == ("2023-02-01", "2023-02-28"))
pruef("Andere Zahlen bleiben Zahlen", z("1234")[3] == ["1234"] and z("2023€")[4] == [2023.0])
pruef("Monatsname mit Jahr", z("März 2024") == ("2024-03-01", "2024-03-31", [], [], []))
pruef("Abkürzung und kurzes Jahr", z("feb. 24 Wez")[:2] == ("2024-02-01", "2024-02-29") and z("maerz 2024")[0] == "2024-03-01")
pruef("Monatsbereich", z("März 2024 - Mai 2024")[:2] == ("2024-03-01", "2024-05-31"))
from datetime import date as _d
pruef("Monat allein = letzter bis heute", auswertung._monatsnamen_ersetzen("Dezember", _d(2026, 12, 23)) == "12.2026"
      and auswertung._monatsnamen_ersetzen("Dezember", _d(2026, 11, 2)) == "12.2025")
pruef("Monatsname im Titel bleibt", z('"Mai Bar"') == (None, None, ["Mai Bar"], [], []) and z("Maibaum")[3] == ["Maibaum"])
pruef("Betrag mit Cent und Wort", z("Wez 12,50€") == (None, None, [], ["Wez"], [12.5]))
pruef("Ungültiges Datum bleibt Text", z("31.02.2023")[:2] == (None, None))

with TestClient(app) as c:
    H = {"X-Ausgaben-Token": "test"}
    kat = db.q1("SELECT id FROM kategorien WHERE einnahme=0")["id"]
    for d, b, n in [("2023-02-21", 5, "Wez"), ("2023-02-22", 12.5, "Wez"), ("2023-02-24", 8, "Bäcker Wezel"),
                    ("2023-02-25", 3, "Wez"), ("2023-02-26", 4, "Wez"), ("2023-03-01", 7, "Kiosk")]:
        db.x("INSERT INTO eintraege(datum, betrag, waehrung, betrag_eur, kategorie_id, bezeichnung, haendler_roh) "
             "VALUES (?, ?, 'EUR', ?, ?, ?, 'WEZ MARKT')", (d + "T10:00:00", b, b, kat, n))
    liste = lambda q: [(e["datum"][:10], e["bezeichnung"]) for e in c.get("/api/eintraege", params={"q": q}, headers=H).json()["eintraege"]]
    pruef("API: Datum", liste("22.02.2023") == [("2023-02-22", "Wez")])
    pruef("API: Zeitraum + Titel", sorted(liste('22.02.2023 - 25.02.2023 "Wez"')) ==
          [("2023-02-22", "Wez"), ("2023-02-24", "Bäcker Wezel"), ("2023-02-25", "Wez")])
    pruef("API: Titel nur in der Bezeichnung", liste('"Kiosk"') == [("2023-03-01", "Kiosk")] and liste('"MARKT"') == [])
    pruef("API: Monat", len(liste("02.2023")) == 5)
    pruef("API: genauer Betrag", liste('"12,50€"') == [("2023-02-22", "Wez")] and liste("8€") == [("2023-02-24", "Bäcker Wezel")])
    pruef("API: 5€ findet nicht 15 oder 50", [b for _, b in liste("5€")] == ["Wez"])
    pruef("API: Datum + Betrag", liste("02.2023 12,50") == [("2023-02-22", "Wez")])

    # Filter Herkunft: CSV-Import (Bank mit Referenz „datei…“) getrennt vom Bankabruf
    for quelle, ref, n in [("bank", "datei:abc", "Aus Datei"), ("bank", "bank:xyz", "Vom Abruf"), ("tr", "tr:1", "TR-Kauf"),
                           ("next", None, "Alt"), (None, None, "Handeintrag")]:
        db.x("INSERT INTO eintraege(datum, betrag, waehrung, betrag_eur, kategorie_id, bezeichnung, quelle, quelle_ref) "
             "VALUES ('2024-05-01T10:00:00', 1, 'EUR', 1, ?, ?, ?, ?)", (kat, n, quelle, ref))
    her = lambda h: {e["bezeichnung"] for e in c.get("/api/eintraege", params={"herkunft": h, "von": "2024-05-01"}, headers=H).json()["eintraege"]}
    pruef("Herkunft CSV-Import", her("csv") == {"Aus Datei"})
    pruef("Herkunft Bankabruf", her("bank") == {"Vom Abruf"})
    pruef("Herkunft TR / Next / von Hand", her("tr") == {"TR-Kauf"} and her("next") == {"Alt"} and her("hand") == {"Handeintrag"})
    ids = [e["id"] for e in c.get("/api/eintraege", params={"herkunft": "csv"}, headers=H).json()["eintraege"]]
    r = c.post("/api/eintraege/loeschen", headers=H, json={"filter": {"herkunft": "csv"}}).json()
    pruef("Alle CSV-Importe markieren und löschen", r["anzahl"] == len(ids) == 1 and not her("csv"))

    # Sortierung „häufigste Namen“ (z. B. auf der Prüfen-Seite): Gruppen nach Anzahl, gezählt über alle Treffer
    r = c.get("/api/eintraege", params={"sortierung": "haeufig", "von": "2023-02-01", "bis": "2023-03-31", "limit": 2}, headers=H).json()
    pruef("Häufigste Namen zuerst, Anzahl über alle Treffer", [(e["bezeichnung"], e["gleiche"]) for e in r["eintraege"]] == [("Wez", 4), ("Wez", 4)])

    # Vorschläge: Wortanfang zählt überall gleich, dann die Häufigkeit; Treffer mitten im Wort danach
    for name, n in [("Simkarte", 1), ("Bäckerei Simon", 6), ("Simon", 2), ("Kasimir", 9), ("Zubehör (Sim-Set)", 3)]:
        for i in range(n):
            db.x("INSERT INTO eintraege(datum, betrag, waehrung, betrag_eur, kategorie_id, bezeichnung) "
                 "VALUES (?, ?, 'EUR', 1, ?, ?)", (f"2024-06-{i + 1:02d}T10:00:00", i + 1, kat, name))
    v = c.get("/api/vorschlaege", params={"q": "Sim"}, headers=H).json()
    pruef("Vorschläge: häufigster Name mit passendem Wort zuerst",
          [x["bezeichnung"] for x in v] == ["Bäckerei Simon", "Zubehör (Sim-Set)", "Simon", "Simkarte", "Kasimir"])
    pruef("Vorschläge: Anzahl und letzter Betrag", (v[0]["n"], v[0]["letzter_betrag"]) == (6, 6))
    pruef("Vorschläge: Sonderzeichen", c.get("/api/vorschlaege", params={"q": "(Sim"}, headers=H).json()[0]["bezeichnung"] == "Zubehör (Sim-Set)")

    # Verlauf der Treffer: gleiche Summen wie die Liste, Einnahmen getrennt
    ein = db.q1("SELECT id FROM kategorien WHERE einnahme=1")["id"]
    db.x("INSERT INTO kategorien(name, ausblenden) VALUES ('Verborgen', 1)")
    verb = db.q1("SELECT id FROM kategorien WHERE name='Verborgen'")["id"]
    for d, b, k, ant in [("2025-01-05", 30, kat, None), ("2025-01-20", 10, kat, 0.5), ("2025-03-02", 20, verb, None), ("2025-03-03", -100, ein, None)]:
        db.x("INSERT INTO eintraege(datum, betrag, waehrung, betrag_eur, kategorie_id, bezeichnung, anteil) "
             "VALUES (?, ?, 'EUR', ?, ?, 'Stromtest', ?)", (d + "T10:00:00", b, b, k, ant))
    sv = lambda **p: c.get("/api/auswertung/suchverlauf", params={"q": "Stromtest", **p}, headers=H).json()
    r, l = sv(), c.get("/api/eintraege", params={"q": "Stromtest"}, headers=H).json()
    pruef("Verlauf je Monat", [(x["periode"], x["ausgaben"], x["einnahmen"], x["anzahl"], x["anzahl_ein"]) for x in r] ==
          [("2025-01", 35, 0, 2, 0), ("2025-03", 20, 100, 2, 1)])
    pruef("Verlauf und Liste gleich", (sum(x["ausgaben"] for x in r), sum(x["einnahmen"] for x in r)) == (l["summe"], l["einnahmen"]))
    pruef("Verlauf je Tag und mit Zeitraum", [x["periode"] for x in sv(einheit="tag", von="2025-01-06", bis="2025-03-02")] == ["2025-01-20", "2025-03-02"])

print("Alle Such-Tests bestanden")
