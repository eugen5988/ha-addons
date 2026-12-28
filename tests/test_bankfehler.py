"""Fehler beim Bankabruf: wahrer Grund statt harmloser Hinweise, genau ein zweiter Versuch bei Netzfehlern. Alles erfunden, ohne Netz."""
import json
import os
import sys
import tempfile

T = tempfile.mkdtemp(prefix="ausgaben_test_")
json.dump({"ki_aktiv": False, "pytr_verzeichnis": T, "zugriffs_token": "test"}, open(T + "/opt.json", "w"))
os.environ.update(AUSGABEN_DB=T + "/t.db", AUSGABEN_OPTIONEN=T + "/opt.json", AUSGABEN_TLS=T + "/tls")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ausgaben"))

from fastapi.testclient import TestClient  # noqa: E402
from fints.exceptions import FinTSConnectionError  # noqa: E402
from app import db, fints_sync  # noqa: E402
from app.main import app  # noqa: E402


def pruef(name, bed):
    print(("OK   " if bed else "FEHL ") + name)
    assert bed, name


class TAN:
    decoupled, challenge, challenge_matrix = False, "TAN eingeben", None


class Antwort:
    def __init__(self, code, text):
        self.code, self.text = code, text


HINWEISE = [("3060", "Bitte beachten Sie die enthaltenen Warnungen/Hinweise."), ("3076", "Starke Kundenauthentifizierung nicht notwendig."),
            ("3920", "Zugelassene Ein- und Zwei-Schritt-Verfahren für den Benutzer")]


class Bank:
    """`ablauf`: je Anmeldung eine Ausnahme oder None; `codes`: Antworten der Bank bei jeder Anmeldung"""
    NeedTANResponse = TAN
    ablauf, codes, anmeldungen, tan = [], HINWEISE, 0, False

    def __init__(self, *a, **kw):
        self.init_tan_response = TAN() if Bank.tan else None

    def _process_response(self, dialog, segment, response):
        pass

    def __enter__(self):
        Bank.anmeldungen += 1
        for c in Bank.codes:
            self._process_response(None, None, Antwort(*c))
        return self

    def __exit__(self, *a):
        pass

    def get_current_tan_mechanism(self):
        return "940"

    def send_tan(self, r, tan):
        return None

    def get_transactions(self, konto, von, bis):
        e = Bank.ablauf[min(Bank.anmeldungen, len(Bank.ablauf)) - 1]
        if e:
            raise e
        return []

    def deconstruct(self, including_private=False):
        return b"z"


fints_sync.ClientKlasse = Bank
fints_sync.WIEDERHOLEN_NACH = 0.01


def abruf(*ablauf, codes=HINWEISE, tan=False):
    Bank.ablauf, Bank.codes, Bank.anmeldungen, Bank.tan = ablauf, codes, 0, tan
    j = fints_sync.job_starten(bid, "abruf")
    if tan:
        while j.zustand != "tan_noetig" and j.is_alive():
            j.join(.01)
        j.tan_eingeben("1")
    j.join(10)
    return j


with TestClient(app):
    db.setze_einstellung("fints_produkt_id", "TESTID")
    bid = fints_sync.bank_anlegen({"name": "Testbank", "blz": "12030000", "url": "https://bank.invalid/fints", "login": "nutzer",
                                   "pin": "1234", "pin_speichern": True})["id"]
    konto = {"schluessel": "DE00000000000000000001", "iban": "DE00000000000000000001", "bic": "X", "accountnumber": "1",
             "subaccount": None, "blz": "12030000", "name": "Testkonto", "aktiv": True}
    db.x("UPDATE banken SET konten=?, tan_verfahren='940', tan_verfahren_liste=?, tan_medium='' WHERE id=?",
         (json.dumps([konto]), json.dumps([{"code": "940", "name": "App"}]), bid))

    j = abruf(ValueError("Unerwartete Antwort"))
    pruef("Harmlose Hinweise verdecken den Grund nicht", j.zustand == "fehler" and "Unerwartete Antwort" in j.meldung and "3076" not in j.meldung)
    pruef("Unbekannter Fehler: kein zweiter Versuch", Bank.anmeldungen == 1)

    j = abruf(FinTSConnectionError("Could not connect to FinTS endpoint: reset"), None)
    pruef("Verbindung abgebrochen: zweiter Versuch klappt", j.zustand == "fertig" and Bank.anmeldungen == 2)
    j = abruf(FinTSConnectionError("Could not connect to FinTS endpoint: Read timed out."))
    pruef("Zweimal abgebrochen: Schluss mit klarer Meldung", j.zustand == "fehler" and Bank.anmeldungen == 2 and "nicht rechtzeitig" in j.meldung)
    j = abruf(FinTSConnectionError("Bad status code 503"))
    pruef("Störung der Bank: einmal wiederholt, so benannt", Bank.anmeldungen == 2 and "Störung" in j.meldung)
    j = abruf(FinTSConnectionError("Bad status code 400"))
    pruef("HTTP 400: kein zweiter Versuch", j.zustand == "fehler" and Bank.anmeldungen == 1)

    j = abruf(FinTSConnectionError("reset"), codes=[*HINWEISE, ("9942", "PIN ungültig")])
    pruef("Abgelehnte PIN: nie noch einmal, Code der Bank in der Meldung", Bank.anmeldungen == 1 and "9942" in j.meldung and "3076" not in j.meldung)
    j = abruf(FinTSConnectionError("reset"), codes=[("3938", "Zugang gesperrt")])
    pruef("Gesperrter Zugang: nie noch einmal, wird gemeldet", Bank.anmeldungen == 1 and "3938" in j.meldung)
    j = abruf(FinTSConnectionError("reset"), tan=True)
    pruef("Nach einer TAN kein zweiter Versuch", j.zustand == "fehler" and Bank.anmeldungen == 1)

print("Alle Bankfehler-Tests bestanden")
