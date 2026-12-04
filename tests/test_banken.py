"""Bank deaktivieren: kein täglicher Abruf, kein Abruf beim Herunterziehen, kein Fehlerhinweis; Zugang bleibt."""
import json
import os
import sys
import tempfile
from datetime import datetime

T = tempfile.mkdtemp(prefix="ausgaben_test_")
json.dump({"ki_aktiv": False, "pytr_verzeichnis": T, "zugriffs_token": "test"}, open(T + "/opt.json", "w"))
os.environ.update(AUSGABEN_DB=T + "/t.db", AUSGABEN_OPTIONEN=T + "/opt.json", AUSGABEN_TLS=T + "/tls")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ausgaben"))

from fastapi.testclient import TestClient  # noqa: E402
from app import db, fints_sync  # noqa: E402
from app.main import app  # noqa: E402


def pruef(name, bed):
    print(("OK   " if bed else "FEHL ") + name)
    assert bed, name


gestartet = []


class FakeJob:
    def status(self):
        return {"zustand": "laeuft"}


fints_sync.job_starten = lambda bid, art, **kw: gestartet.append(bid) or FakeJob()
H = {"X-Ausgaben-Token": "test"}

with TestClient(app) as c:
    db.setze_einstellung("fints_produkt_id", "TESTID")
    b = fints_sync.bank_anlegen({"name": "Testbank", "blz": "12030000", "url": "https://bank.invalid/fints",
                                 "login": "nutzer", "pin": "1234", "pin_speichern": True, "abruf_uhrzeit": "00:00"})
    bid = b["id"]
    db.x("UPDATE banken SET meldung='Zugang gesperrt' WHERE id=?", (bid,))
    pruef("Neue Bank ist aktiv", c.get("/api/banken", headers=H).json()["banken"][0]["aktiv"] == 1)
    pruef("Fehler aktiver Bank wird gemeldet", c.get("/api/meta", headers=H).json()["banken"]["fehler"] == ["Testbank"])

    r = c.put(f"/api/banken/{bid}", headers=H, json={"aktiv": 0})
    pruef("Deaktivieren gespeichert", r.status_code == 200 and r.json()["aktiv"] == 0)
    pruef("PIN und Zugang bleiben", r.json()["pin_gespeichert"] and r.json()["login"] == "nutzer")
    pruef("Kein täglicher Abruf", fints_sync.faellige_abrufe() == [])
    c.post("/api/aktualisieren", headers=H)
    pruef("Kein Abruf beim Herunterziehen", gestartet == [])
    pruef("Kein Fehlerhinweis für deaktivierte Bank", c.get("/api/meta", headers=H).json()["banken"]["fehler"] == [])

    c.put(f"/api/banken/{bid}", headers=H, json={"aktiv": 1})
    db.x("UPDATE banken SET letzter_auto_tag=NULL WHERE id=?", (bid,))
    pruef("Wieder aktiv: täglicher Abruf fällig", fints_sync.faellige_abrufe() == [bid])
    c.post("/api/aktualisieren", headers=H)
    pruef("Wieder aktiv: Abruf beim Herunterziehen", gestartet == [bid])
    # PayPal.me-Name: ganzer Link oder Name, nur Buchstaben und Ziffern
    for eingabe, soll in [("https://www.paypal.me/MaxMuster/", "MaxMuster"), ("paypal.me/Max-Muster", "MaxMuster"),
                          ("MaxMuster", "MaxMuster"), ("https://paypal.com/paypalme/Max12/5EUR", "Max12"), ("", "")]:
        r = c.put("/api/einstellungen", headers=H, json={"paypal_me": eingabe})
        pruef(f"PayPal.me-Name aus {eingabe!r}", r.json()["einstellungen"]["paypal_me"] == soll)
print("Alle Bank-Tests bestanden", datetime.now().strftime("%H:%M"))
