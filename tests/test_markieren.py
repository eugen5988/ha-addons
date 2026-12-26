"""Markieren in der Einträge-Liste: mehrere löschen (mit Rückgängig), alle Treffer eines Filters außer einzelnen,
Kategorie für die Auswahl, TR-/Bank-Umsätze bleiben gelöscht. Alle Daten erfunden."""
import json
import os
import sys
import tempfile

T = tempfile.mkdtemp(prefix="ausgaben_test_")
json.dump({"ki_aktiv": False, "pytr_verzeichnis": T, "zugriffs_token": "test"}, open(T + "/opt.json", "w"))
os.environ.update(AUSGABEN_DB=T + "/t.db", AUSGABEN_OPTIONEN=T + "/opt.json", AUSGABEN_TLS=T + "/tls")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ausgaben"))
from fastapi.testclient import TestClient  # noqa: E402
from app import db  # noqa: E402
from app.main import app  # noqa: E402


def pruef(name, bed):
    print(("OK   " if bed else "FEHL ") + name)
    assert bed, name


with TestClient(app) as c:
    H = {"X-Ausgaben-Token": "test"}
    kats = db.q("SELECT id FROM kategorien WHERE einnahme=0 ORDER BY id")
    a, b = kats[0]["id"], kats[1]["id"]
    ids = []
    for i in range(8):
        eid, _ = db.x("INSERT INTO eintraege(datum, betrag, waehrung, betrag_eur, kategorie_id, bezeichnung, pruefen, quelle, quelle_ref, notiz) "
                      "VALUES (?, ?, 'EUR', ?, ?, ?, ?, ?, ?, ?)",
                      (f"2024-01-0{i + 1}T10:00:00", 10 + i, 10 + i, a, f"Laden {i}", int(i < 5),
                       "bank" if i == 0 else "manuell", "bank:x1" if i == 0 else None, "Notiz" if i == 2 else None))
        ids.append(eid)
    anzahl = lambda: db.q1("SELECT COUNT(*) n FROM eintraege")["n"]

    r = c.post("/api/eintraege/loeschen", headers=H, json={"ids": ids[:3]}).json()
    pruef("Drei markierte gelöscht", r["anzahl"] == 3 and anzahl() == 5)
    pruef("Bank-Umsatz gemerkt", db.einstellung("geloescht:bank:x1"))
    w = c.post("/api/eintraege/wiederherstellen", headers=H, json={"eintraege": r["papierkorb"]}).json()
    e2 = db.q1("SELECT * FROM eintraege WHERE id=?", (ids[2],))
    pruef("Rückgängig: gleiche IDs und Inhalte", w["anzahl"] == 3 and anzahl() == 8 and e2["notiz"] == "Notiz" and e2["pruefen"] == 1)
    pruef("Rückgängig: Bank-Merker entfernt", not db.einstellung("geloescht:bank:x1"))

    pruef("Alle ohne Filter abgelehnt", c.post("/api/eintraege/loeschen", headers=H, json={"filter": {}}).status_code == 422 and anzahl() == 8)
    r = c.post("/api/eintraege/loeschen", headers=H, json={"filter": {"pruefen": 1}, "ausser": [ids[1]]}).json()
    rest = {x["id"] for x in db.q("SELECT id FROM eintraege")}
    pruef("Alle „zu prüfen“ außer einem gelöscht", r["anzahl"] == 4 and rest == {ids[1], *ids[5:]})

    r = c.post("/api/eintraege/kategorie", headers=H, json={"ids": [ids[5], ids[6]], "kategorie_id": b}).json()
    pruef("Kategorie für Auswahl", r["anzahl"] == 2 and db.q1("SELECT kategorie_id k FROM eintraege WHERE id=?", (ids[7],))["k"] == a)
    c.post("/api/eintraege/kategorie", headers=H, json={"vorher": r["vorher"]})
    pruef("Kategorie rückgängig", db.q1("SELECT COUNT(*) n FROM eintraege WHERE kategorie_id=?", (b,))["n"] == 0)

    # Name für mehrere ändern, mit Regel für künftige Einträge und Rückgängig
    db.x("UPDATE eintraege SET haendler_roh='TIBBER DEUTSCHLAND GMBH' WHERE id IN (?, ?)", (ids[5], ids[6]))
    db.x("UPDATE eintraege SET haendler_roh='PayPal Europe S.a.r.l.' WHERE id=?", (ids[7],))
    pruef("Leerer Name abgelehnt", c.post("/api/eintraege/bezeichnung", headers=H, json={"ids": [ids[5]], "bezeichnung": " "}).status_code == 422)
    r = c.post("/api/eintraege/bezeichnung", headers=H, json={"ids": ids[5:8], "bezeichnung": "Strom Auto", "merken": True}).json()
    namen = {x["bezeichnung"] for x in db.q("SELECT bezeichnung FROM eintraege WHERE id IN (?,?,?)", tuple(ids[5:8]))}
    pruef("Drei umbenannt", r["anzahl"] == 3 and namen == {"Strom Auto"})
    regel = db.q1("SELECT bezeichnung FROM regeln WHERE muster=?", (__import__("app.kategorisierung", fromlist=["x"]).normalisiere("TIBBER DEUTSCHLAND GMBH"),))
    pruef("Regel gelernt, PayPal nicht", r["gelernt"] == 1 and regel and regel["bezeichnung"] == "Strom Auto")
    c.post("/api/eintraege/bezeichnung", headers=H, json={"vorher": r["vorher"]})
    pruef("Name rückgängig", db.q1("SELECT bezeichnung FROM eintraege WHERE id=?", (ids[5],))["bezeichnung"] == "Laden 5")

    # Massenänderung heißt geprüft; Rückgängig stellt „prüfen“ und die Regel wieder her
    eins = lambda i: db.q1("SELECT kategorie_id k, bezeichnung n, pruefen p FROM eintraege WHERE id=?", (i,))  # noqa: E731
    kat_setzen = lambda body: c.post("/api/eintraege/kategorie", headers=H, json=body).json()  # noqa: E731
    name_setzen = lambda body: c.post("/api/eintraege/bezeichnung", headers=H, json=body).json()  # noqa: E731
    regel_kat = lambda: db.q1("SELECT kategorie_id k FROM regeln WHERE bezeichnung='Bäcker Neu'")["k"]  # noqa: E731
    db.x("UPDATE eintraege SET pruefen=1, kategorie_id=?, haendler_roh='BAECKER MUSTER 77' WHERE id IN (?, ?)", (a, ids[5], ids[6]))
    db.x("UPDATE eintraege SET pruefen=1, kategorie_id=NULL WHERE id=?", (ids[7],))
    r = kat_setzen({"ids": [ids[5]], "kategorie_id": a})
    pruef("Gleiche Kategorie gewählt: geprüft", r["anzahl"] == 1 and eins(ids[5])["p"] == 0)
    kat_setzen({"vorher": r["vorher"], "regeln": r["regeln"]})
    pruef("Rückgängig: wieder zu prüfen", eins(ids[5])["p"] == 1)
    name_setzen({"ids": ids[5:7], "bezeichnung": "Bäcker Neu", "merken": True})
    pruef("Nur Name, ohne „geprüft“: bleibt zu prüfen", eins(ids[5]) == {"k": a, "n": "Bäcker Neu", "p": 1} and regel_kat() == a)
    r = kat_setzen({"ids": ids[5:7], "kategorie_id": b})
    pruef("Danach Kategorie: gelernte Regel zieht mit", regel_kat() == b and eins(ids[6]) == {"k": b, "n": "Bäcker Neu", "p": 0})
    kat_setzen({"vorher": r["vorher"], "regeln": r["regeln"]})
    pruef("Rückgängig auch für die Regel", regel_kat() == a and eins(ids[6])["k"] == a)
    r = name_setzen({"ids": ids[5:8], "bezeichnung": "Bäcker Neu", "geprueft": True})
    pruef("Name mit „geprüft“: nur ohne Kategorie bleibt es", [eins(i)["p"] for i in ids[5:8]] == [0, 0, 1])
    name_setzen({"vorher": r["vorher"]})
    pruef("Rückgängig im alten Format (ohne prüfen)", name_setzen({"vorher": [[ids[5], "Alt"]]})["anzahl"] == 1 and eins(ids[5]) == {"k": a, "n": "Alt", "p": 1})

    # Kategorien nach Häufigkeit sortieren (Ausgaben und Einnahmen je für sich), mit Rückgängig
    alle = db.q("SELECT id, einnahme FROM kategorien WHERE archiviert=0 ORDER BY sortierung, name")
    aus = [k["id"] for k in alle if not k["einnahme"]]
    oft, alt = aus[-1], aus[-2]   # bisher hinten
    for i in range(5):
        db.x("INSERT INTO eintraege(datum, betrag, waehrung, betrag_eur, kategorie_id, bezeichnung) VALUES (date('now'), 1, 'EUR', 1, ?, 'x')", (oft,))
    for i in range(9):
        db.x("INSERT INTO eintraege(datum, betrag, waehrung, betrag_eur, kategorie_id, bezeichnung) VALUES ('2015-01-01', 1, 'EUR', 1, ?, 'x')", (alt,))
    meta = lambda: c.get("/api/meta", headers=H).json()
    ids_jetzt = lambda: [k["id"] for k in meta()["kategorien"]]
    pruef("Ohne Zutun: 12 Monate, häufigste vorne", meta()["kat_auto"] == "12m" and ids_jetzt()[0] == oft)
    dritte = aus[-3]
    for i in range(6):
        db.x("INSERT INTO eintraege(datum, betrag, waehrung, betrag_eur, kategorie_id, bezeichnung) VALUES (date('now'), 1, 'EUR', 1, ?, 'x')", (dritte,))
    pruef("Passt sich neuen Einträgen von selbst an", ids_jetzt()[:2] == [dritte, oft])
    r = c.post("/api/kategorien/nach_haeufigkeit", headers=H, json={"zeitraum": "alle"}).json()
    pruef("Alle: 9 alte ganz vorne", ids_jetzt()[0] == alt and r["vorher"] == "12m" and r["reihenfolge"][0]["id"] == alt)
    ein = [k["einnahme"] for k in meta()["kategorien"] if not k["archiviert"]]
    pruef("Einnahmen bleiben hinter den Ausgaben", ein == sorted(ein))
    eigene = [k["id"] for k in db.q("SELECT id FROM kategorien ORDER BY archiviert, sortierung, name")]
    c.post("/api/kategorien/reihenfolge", headers=H, json={"ids": eigene})
    pruef("Ziehen: eigene Reihenfolge, Automatik aus", meta()["kat_auto"] == "aus" and ids_jetzt() == eigene)
    c.post("/api/kategorien/nach_haeufigkeit", headers=H, json={"zeitraum": "12m"})
    c.post("/api/kategorien/nach_haeufigkeit", headers=H, json={"zeitraum": "aus"})
    pruef("Eigene Reihenfolge bleibt erhalten", ids_jetzt() == eigene)
    pruef("Unbekannter Zeitraum abgelehnt", c.post("/api/kategorien/nach_haeufigkeit", headers=H, json={"zeitraum": "x"}).status_code == 422)

print("Alle Markieren-Tests bestanden")
