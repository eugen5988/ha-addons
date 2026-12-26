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
    # Uhrzeit umstellen, die heute schon vorbei ist: nicht sofort abrufen (käme überraschend als Freigabe aufs Handy)
    db.x("UPDATE banken SET letzter_auto_tag=NULL, abruf_uhrzeit='23:59' WHERE id=?", (bid,))
    fints_sync.bank_aendern(bid, {"abruf_uhrzeit": "00:00"})
    pruef("Neue Uhrzeit schon vorbei: erst ab morgen", fints_sync.faellige_abrufe() == [])
    db.x("UPDATE banken SET letzter_auto_tag='2020-01-01' WHERE id=?", (bid,))
    pruef("Am nächsten Tag wieder fällig", fints_sync.faellige_abrufe() == [bid])
    c.post("/api/aktualisieren", headers=H)
    pruef("Wieder aktiv: Abruf beim Herunterziehen", gestartet == [bid])
    db.x("UPDATE banken SET zustand=? WHERE id=?", (b"alt", bid))
    r = c.put(f"/api/banken/{bid}", headers=H, json={"blz": "20041155"})
    pruef("BLZ änderbar, alte Bankparameter verworfen",
          r.json()["blz"] == "20041155" and db.q1("SELECT zustand FROM banken WHERE id=?", (bid,))["zustand"] is None)
    # PayPal.me-Name: ganzer Link oder Name, nur Buchstaben und Ziffern
    for eingabe, soll in [("https://www.paypal.me/MaxMuster/", "MaxMuster"), ("paypal.me/Max-Muster", "MaxMuster"),
                          ("MaxMuster", "MaxMuster"), ("https://paypal.com/paypalme/Max12/5EUR", "Max12"), ("", "")]:
        r = c.put("/api/einstellungen", headers=H, json={"paypal_me": eingabe})
        pruef(f"PayPal.me-Name aus {eingabe!r}", r.json()["einstellungen"]["paypal_me"] == soll)

# Echte Bankantwort sichtbar machen statt python-fints' „PIN falsch?“ bzw. nacktem „Bad status code 400“
import threading  # noqa: E402
from http.server import BaseHTTPRequestHandler, HTTPServer  # noqa: E402
from fints.client import FinTS3PinTanClient  # noqa: E402


class Bank400(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(400); self.end_headers(); self.wfile.write(b"Produkt-ID unbekannt")

    def log_message(self, *a):
        pass


srv = HTTPServer(("127.0.0.1", 0), Bank400)
threading.Thread(target=srv.serve_forever, daemon=True).start()
sammler = fints_sync._Bankmeldungen()
f = FinTS3PinTanClient("12030000", "nutzer", "1234", f"http://127.0.0.1:{srv.server_port}/fints", product_id="TEST")
fints_sync._antworten_mitschreiben(f, sammler)
try:
    f.fetch_tan_mechanisms()
except Exception:  # noqa: BLE001
    pass
srv.shutdown()
pruef("HTTP 400 mit Begründung der Bank", sammler.erklaerung() == "Bank lehnt die Anfrage ab: HTTP 400 – Produkt-ID unbekannt")


class Antwort:
    def __init__(self, code, text):
        self.code, self.text = code, text


class FakeClient:
    def _process_response(self, dialog, segment, response):
        if response.code.startswith("9"):
            raise RuntimeError("Error during dialog initialization, PIN wrong?")


fc, sammler = FakeClient(), fints_sync._Bankmeldungen()
fints_sync._antworten_mitschreiben(fc, sammler)
try:
    fc._process_response(None, None, Antwort("9078", "Produkt nicht zugelassen"))
except RuntimeError:
    pass
pruef("9078 statt „PIN falsch“", sammler.erklaerung().startswith("Bank meldet: 9078 Produkt nicht zugelassen (Die Bank kennt die Produkt-ID nicht"))
print("Alle Bank-Tests bestanden", datetime.now().strftime("%H:%M"))
