"""Konten löschen: Einträge wandern mit, verbundene Konten sind geschützt."""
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


H = {"X-Ausgaben-Token": "test"}
with TestClient(app) as c:
    konten = lambda: {k["name"]: k["id"] for k in c.get("/api/meta", headers=H).json()["konten"]}  # noqa: E731
    weg = lambda kid, ziel=None: c.delete(f"/api/konten/{kid}" + (f"?ziel={ziel}" if ziel else ""), headers=H)  # noqa: E731
    neu = lambda konto, ref=None: c.post("/api/eintraege", headers=H, json={  # noqa: E731
        "datum": "2026-12-01T10:00", "betrag": 5 if ref else 7, "waehrung": "EUR", "bezeichnung": "Test", "konto_id": konto, "client_ref": ref}).json()
    k = konten()
    pruef("Leeres Konto löschen", weg(k["Sonstiges Konto"]).status_code == 200 and "Sonstiges Konto" not in konten())
    e = neu(k["Kreditkarte"])
    p = c.get(f"/api/konten/{k['Kreditkarte']}/loeschen", headers=H).json()
    pruef("Prüfung nennt Einträge und Ziele", p["eintraege"] == 1 and k["Bargeld"] in [z["id"] for z in p["ziele"]])
    pruef("Mit Einträgen nur mit Ziel", weg(k["Kreditkarte"]).status_code == 422 and weg(k["Kreditkarte"], 999).status_code == 422
          and weg(k["Kreditkarte"], k["Kreditkarte"]).status_code == 422 and "Kreditkarte" in konten())
    papierkorb = c.post("/api/eintraege/loeschen", headers=H, json={"ids": [neu(k["Kreditkarte"])["id"]]}).json()["papierkorb"]
    pruef("Mit Ziel gelöscht", weg(k["Kreditkarte"], k["Bargeld"]).json()["verschoben"] == 1)
    pruef("Eintrag ist umgezogen", c.get(f"/api/eintraege/{e['id']}", headers=H).json()["konto_id"] == k["Bargeld"])
    pruef("Offline-Eintrag mit gelöschtem Konto kommt an", neu(k["Kreditkarte"], "x1")["konto_id"] == k["Bargeld"])
    r = c.post("/api/eintraege/wiederherstellen", headers=H, json={"eintraege": papierkorb})
    pruef("Rückgängig nach dem Löschen des Kontos", r.status_code == 200 and r.json()["anzahl"] == 1)
    pruef("Neuer Eintrag mit derselben Nummer bleibt daneben",
          sorted(x["betrag"] for x in db.q("SELECT betrag FROM eintraege")) == [5, 7, 7])
    pruef("Letztes manuelles Konto bleibt", weg(k["Bargeld"], k["Trade Republic"]).status_code == 409)
    pruef("Trade Republic bleibt", weg(k["Trade Republic"], k["Bargeld"]).status_code == 409)
    b, _ = db.x("INSERT INTO konten(name, typ, icon) VALUES ('Testbank', 'auto_fints', '🏦')")
    db.x("INSERT INTO banken(name, blz, url, login, konto_id) VALUES ('Testbank', '1', 'https://bank.invalid', 'x', ?)", (b,))
    pruef("Konto einer verbundenen Bank bleibt", weg(b).status_code == 409 and "Bank entfernen" in weg(b).json()["detail"])
    db.x("DELETE FROM banken")
    db.x("UPDATE eintraege SET konto_id=?, quelle='bank' WHERE id=?", (b, e["id"]))
    pruef("Abgerufene Umsätze nicht auf ein automatisches Konto", weg(b, k["Trade Republic"]).status_code == 422)
    pruef("Bank entfernt: Konto löschbar", weg(b, k["Bargeld"]).status_code == 200 and "Testbank" not in konten())
    pruef("Unbekanntes Konto: 404", weg(999).status_code == 404)
print("Alle Konten-Tests bestanden")
