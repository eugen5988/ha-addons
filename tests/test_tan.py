"""TAN-Eingabe beim Bankabruf: jede Abfrage der Bank erscheint genau einmal. Alles erfunden, ohne Netz."""
import json
import os
import sys
import tempfile
import threading
import time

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


class TAN:
    decoupled = False
    challenge = "Bitte die Grafik mit der App scannen."
    challenge_matrix = ("image/png", b"bild")


class Bank:
    """Verlangt TANs bei der Anmeldung (`anmeldung` Stück) und antwortet erst, wenn `antwort` gesetzt ist."""
    NeedTANResponse = TAN
    anmeldung, erhalten, antwort = 1, [], threading.Event()

    def __init__(self, *a, **kw):
        self.init_tan_response = TAN()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def get_current_tan_mechanism(self):
        return "902"

    def send_tan(self, r, tan):
        Bank.erhalten.append(tan)
        Bank.antwort.wait(10)
        Bank.antwort.clear()
        return TAN() if len(Bank.erhalten) < Bank.anmeldung else None

    def get_transactions(self, konto, von, bis):
        return []

    def deconstruct(self, including_private=False):
        return b"z"


H = {"X-Ausgaben-Token": "test"}
fints_sync.ClientKlasse = Bank


def warte(bid, bed):
    for _ in range(200):
        s = c.get(f"/api/banken/{bid}/auftrag", headers=H).json()
        if bed(s):
            return s
        time.sleep(.02)
    raise AssertionError(f"Zustand nicht erreicht: {s}")


def senden(bid, tan):
    return c.post(f"/api/banken/{bid}/tan", headers=H, json={"tan": tan}).json()


with TestClient(app) as c:
    db.setze_einstellung("fints_produkt_id", "TESTID")
    bid = fints_sync.bank_anlegen({"name": "Testbank", "blz": "12030000", "url": "https://bank.invalid/fints", "login": "nutzer",
                                   "pin": "1234", "pin_speichern": True})["id"]
    konto = {"schluessel": "DE00000000000000000001", "iban": "DE00000000000000000001", "bic": "X", "accountnumber": "1",
             "subaccount": None, "blz": "12030000", "name": "Testkonto", "aktiv": True}
    db.x("UPDATE banken SET konten=?, tan_verfahren='902', tan_verfahren_liste=?, tan_medium='' WHERE id=?",
         (json.dumps([konto]), json.dumps([{"code": "902", "name": "photoTAN"}]), bid))

    c.post(f"/api/banken/{bid}/auftrag", headers=H, json={"art": "abruf"})
    s = warte(bid, lambda s: s["zustand"] == "tan_noetig")
    pruef("Bank verlangt eine TAN, mit Grafik", s["tan_art"] == "code" and s["tan_nr"] == 1 and s["tan_bild"])
    s = senden(bid, "111111")
    pruef("Nach dem Senden wird nicht mehr nach einer TAN gefragt", s["zustand"] == "laeuft" and s["tan_art"] is None)
    warte(bid, lambda s: Bank.erhalten == ["111111"])
    s = c.get(f"/api/banken/{bid}/auftrag", headers=H).json()
    pruef("Auch solange die Bank noch nicht geantwortet hat", s["zustand"] == "laeuft" and "TAN gesendet" in s["meldung"])
    senden(bid, "111111")  # doppelt getippt
    Bank.antwort.set()
    s = warte(bid, lambda s: s["zustand"] in ("fertig", "fehler"))
    pruef("Abruf fertig, TAN nur einmal gesendet", s["zustand"] == "fertig" and Bank.erhalten == ["111111"])

    Bank.anmeldung, Bank.erhalten = 2, []
    c.post(f"/api/banken/{bid}/auftrag", headers=H, json={"art": "abruf"})
    warte(bid, lambda s: s["zustand"] == "tan_noetig")
    senden(bid, "222222")
    senden(bid, "222222")
    Bank.antwort.set()
    s = warte(bid, lambda s: s["tan_nr"] == 2)
    s = warte(bid, lambda s: s["zustand"] == "tan_noetig")
    pruef("Echte zweite Abfrage der Bank kommt durch", s["tan_nr"] == 2 and s["tan_bild"])
    pruef("Doppelt Getipptes beantwortet sie nicht", Bank.erhalten == ["222222"])
    senden(bid, "333333")
    Bank.antwort.set()
    s = warte(bid, lambda s: s["zustand"] in ("fertig", "fehler"))
    pruef("Danach fertig", s["zustand"] == "fertig" and Bank.erhalten == ["222222", "333333"])

    Bank.anmeldung, Bank.erhalten = 1, []
    c.post(f"/api/banken/{bid}/auftrag", headers=H, json={"art": "abruf"})
    warte(bid, lambda s: s["zustand"] == "tan_noetig")
    c.post(f"/api/banken/{bid}/tan", headers=H, json={"abbrechen": True})
    s = warte(bid, lambda s: s["zustand"] == "fehler")
    pruef("Abbrechen geht weiterhin", s["meldung"] == "Abgebrochen" and Bank.erhalten == [])

print("Alle TAN-Tests bestanden")
