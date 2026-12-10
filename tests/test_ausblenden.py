"""Kategorien „In Auswertungen ausblenden“: fehlen in Übersicht, Verlauf, Kennzahlen und Sensoren, nicht in Einträge."""
import json
import os
import sys
import tempfile
from datetime import date

T = tempfile.mkdtemp(prefix="ausgaben_test_")
json.dump({"ki_aktiv": False, "pytr_verzeichnis": T, "zugriffs_token": "test"}, open(T + "/opt.json", "w"))
os.environ.update(AUSGABEN_DB=T + "/t.db", AUSGABEN_OPTIONEN=T + "/opt.json", AUSGABEN_TLS=T + "/tls")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ausgaben"))
from fastapi.testclient import TestClient  # noqa: E402
from app import auswertung  # noqa: E402
from app.main import app  # noqa: E402


def pruef(name, bed):
    print(("OK   " if bed else "FEHL ") + name)
    assert bed, name


H = {"X-Ausgaben-Token": "test"}
heute = date.today().isoformat()
with TestClient(app) as c:
    privat = c.post("/api/kategorien", headers=H, json={"name": "Privat", "icon": "🔒"}).json()
    andere = c.get("/api/meta", headers=H).json()["kategorien"][0]
    for kid, betrag in ((privat["id"], 130.0), (andere["id"], 20.0)):
        c.post("/api/eintraege", headers=H, json={"datum": heute + "T10:00", "betrag": betrag, "waehrung": "EUR",
                                                  "kategorie_id": kid, "bezeichnung": "Test", "konto_id": 1})
    pruef("Vorher: Monat zählt beides", c.get("/api/meta", headers=H).json()["kennzahlen"]["monat"][0] == 150.0)

    r = c.put(f"/api/kategorien/{privat['id']}", headers=H, json={"ausblenden": 1})
    pruef("Ausblenden gespeichert", r.json()["ausblenden"] == 1)
    m = c.get("/api/meta", headers=H).json()
    pruef("Kennzahlen ohne Privat", m["kennzahlen"]["monat"][0] == 20.0 and m["kennzahlen"]["heute"] == 20.0)
    kats = c.get("/api/auswertung/kategorien", headers=H, params={"von": heute, "bis": heute}).json()
    pruef("Übersicht-Kategorien ohne Privat", [k["id"] for k in kats["kategorien"]] == [andere["id"]] and kats["gesamt"] == 20.0)
    reihe = c.get("/api/auswertung/zeitreihe", headers=H, params={"von": heute, "bis": heute, "einheit": "monat"}).json()
    pruef("Verlauf ohne Privat", reihe[0]["summe"] == 20.0)
    reihe_p = c.get("/api/auswertung/zeitreihe", headers=H, params={"von": heute, "einheit": "monat", "kategorie": privat["id"]}).json()
    pruef("Ausdrücklich gewählt: Privat sichtbar", reihe_p[0]["summe"] == 130.0)
    pruef("Einträge zeigen weiterhin beides", c.get("/api/eintraege", headers=H).json()["anzahl"] == 2)
    pruef("Einträge mit auswertung=1 ohne Privat", c.get("/api/eintraege", headers=H, params={"auswertung": 1}).json()["anzahl"] == 1)

    gesendet = {}
    auswertung._ha = lambda pfad, d: gesendet.__setitem__(pfad.split("sensor.")[-1], d)
    auswertung.sensoren_senden()
    monat = next(v for k, v in gesendet.items() if k.endswith("_monat"))
    pruef("Sensor Monat ohne Privat", monat["state"] == 20.0 and all(x["kategorie"] != "Privat" for x in monat["attributes"]["letzte"]))
    letzte1 = next(v for k, v in gesendet.items() if k.endswith("_letzte_1"))
    pruef("Watch-Sensor letzte_1 nicht Privat", letzte1["attributes"].get("kategorie") != "Privat")

    c.put(f"/api/kategorien/{privat['id']}", headers=H, json={"ausblenden": 0})
    pruef("Wieder einblenden", c.get("/api/meta", headers=H).json()["kennzahlen"]["monat"][0] == 150.0)
print("Alle Ausblenden-Tests bestanden")
