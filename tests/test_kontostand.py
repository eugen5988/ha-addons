"""Kontostand: Abruf mit den Umsätzen (Banken, Trade Republic), Summe, Fehlerfälle. Alles erfunden, ohne Netz."""
import asyncio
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
from mt940.models import Balance  # noqa: E402
from app import db, diagnose, fints_sync, kontostand, tr_sync  # noqa: E402
from app.main import app  # noqa: E402


def pruef(name, bed):
    print(("OK   " if bed else "FEHL ") + name)
    assert bed, name


H = {"X-Ausgaben-Token": "test"}
IBANS = ["DE00000000000000000001", "DE00000000000000000002", "DE00000000000000000003"]


class TAN:
    decoupled = True


class Bank:
    """Nachbau von FinTS3PinTanClient; `salden` je IBAN: Balance, None (keine Angabe), TAN oder eine Ausnahme."""
    NeedTANResponse = TAN
    salden, abfragen, logins, umsatz_ok = {}, [], 0, True

    def __init__(self, *a, **kw):
        pass

    def __enter__(self):
        Bank.logins += 1
        return self

    def __exit__(self, *a):
        pass

    def get_current_tan_mechanism(self):
        return "940"

    def get_transactions(self, konto, von, bis):
        return []

    def get_balance(self, konto):
        Bank.abfragen.append(konto.iban)
        r = Bank.salden[konto.iban]
        if isinstance(r, Exception):
            raise r
        return r

    def deconstruct(self, including_private=False):
        return b"z"


def balance(status, betrag, waehrung="EUR"):
    return Balance(status, betrag, date(2026, 12, 24), currency=waehrung)


def abruf(bid):
    Bank.abfragen, Bank.logins = [], 0
    job = fints_sync.Job(bid, "abruf")
    job.run()
    return job


fints_sync.ClientKlasse = Bank
fints_sync.Job._verfahren_waehlen = lambda self, f, bank: None

with TestClient(app) as c:
    db.setze_einstellung("fints_produkt_id", "TESTID")
    pruef("Ohne Bank: leer", c.get("/api/kontostand", headers=H).json()["konten"] == [])
    bid = fints_sync.bank_anlegen({"name": "Testbank", "blz": "12030000", "url": "https://bank.invalid/fints",
                                   "login": "nutzer", "pin": "geheim1", "pin_speichern": True})["id"]
    konten = [{"schluessel": i, "iban": i, "bic": "X", "accountnumber": "1", "subaccount": None, "blz": "12030000",
               "name": f"DE00 … {i[-4:]}", "aktiv": i != IBANS[1]} for i in IBANS]
    db.x("UPDATE banken SET konten=?, zustand=?, tan_verfahren='940' WHERE id=?", (json.dumps(konten), b"z", bid))

    # Unterkonto: lesbare Bezeichnung zeigen, interne Kennung (DKB) nicht – auch in schon gespeicherten Namen
    kennung = "99999xAbCdEf12GhIj/34KlMnOpQr=="
    roh = [{**konten[0], "subaccount": kennung, "name": f"alt ({kennung})"}, {**konten[1], "subaccount": "Tagesgeld PLUS"}, konten[2]]
    db.x("UPDATE banken SET konten=? WHERE id=?", (json.dumps(roh), bid))
    fints_sync.schema_anlegen()
    neu = fints_sync.bank_laden(bid)["konten"]
    pruef("Interne Kennung nicht im Namen", [k["name"] for k in neu] == ["DE00 … 0001", "DE00 … 0002 (Tagesgeld PLUS)", "DE00 … 0003"])
    pruef("Kennung für den Abruf bleibt", neu[0]["subaccount"] == kennung)

    Bank.salden = {IBANS[0]: balance("C", "1200.50"), IBANS[1]: balance("D", "200.25"), IBANS[2]: None}
    job = abruf(bid)
    pruef("Abruf fertig, Meldung bleibt die der Umsätze", job.zustand == "fertig" and "Kontost" not in job.meldung)
    pruef("Nur eine Anmeldung für Umsätze und Kontostand", Bank.logins == 1)
    d = c.get("/api/kontostand", headers=H).json()
    pruef("Auch nicht übernommene Konten, Soll negativ, ohne Angabe None",
          [k["betrag"] for k in d["konten"]] == [1200.5, -200.25, None])
    pruef("Summe in /api/meta", c.get("/api/meta", headers=H).json()["kontostand"]["summe"] == 1000.25 and d["anzahl"] == 2)
    pruef("Stand der Bank", d["konten"][0]["stand"] == "2026-12-24")

    k1, k2 = d["konten"][0]["id"], d["konten"][1]["id"]
    d = c.put(f"/api/kontostand/{k2}", headers=H, json={"eigener_name": " Tagesgeld ", "zaehlt": False}).json()
    pruef("Aus der Summe genommen", d["summe"] == 1200.5 and d["konten"][1]["eigener_name"] == "Tagesgeld")
    pruef("Unbekanntes Konto: 404", c.put("/api/kontostand/999", headers=H, json={}).status_code == 404)
    Bank.salden[IBANS[0]] = balance("C", "900")
    abruf(bid)
    d = c.get("/api/kontostand", headers=H).json()
    pruef("Neuer Stand, Name und Auswahl bleiben",
          (d["summe"], d["konten"][1]["eigener_name"], d["konten"][1]["zaehlt"]) == (900, "Tagesgeld", False))
    pruef("Verlauf: ein Wert je Tag",
          [r["betrag"] for r in db.q("SELECT betrag FROM kontostand_verlauf WHERE konto=?", (k1,))] == [900])

    Bank.salden[IBANS[0]] = RuntimeError("Geschäftsvorfall nicht unterstützt")
    job = abruf(bid)
    pruef("Fehler beim Kontostand: Umsatzabruf gilt trotzdem", job.zustand == "fertig" and not fints_sync.bank_laden(bid)["meldung"])
    pruef("Letzter Stand bleibt", c.get("/api/kontostand", headers=H).json()["summe"] == 900)
    Bank.salden[IBANS[0]] = TAN()
    job = abruf(bid)
    pruef("Freigabe nötig: nicht warten", job.zustand == "fertig" and Bank.abfragen == [IBANS[0]])
    abruf(bid)
    pruef("Freigabe nötig: danach nicht mehr fragen", Bank.abfragen == [])
    pruef("Grund wird genannt", "Freigabe" in c.get("/api/kontostand", headers=H).json()["konten"][2]["grund"])

    # Trade Republic
    class TR:
        def __init__(self, antwort):
            self.antwort, self._q = antwort, []

        async def timeline_transactions(self, after=None):
            self._q.append((1, {"type": "timelineTransactions"}, {"items": [], "cursors": {}}))
            return 1

        async def cash(self):
            if isinstance(self.antwort, Exception):
                raise self.antwort
            self._q.append((2, {"type": "cash"}, self.antwort))
            return 2

        async def recv(self):
            return self._q.pop(0)

        async def unsubscribe(self, sid):
            pass

        async def close(self):
            pass

    db.setze_einstellung("tr_telefon", "+491700000000")
    asyncio.run(tr_sync._timeline(TR([{"accountNumber": "1", "currencyId": "EUR", "amount": 99.5}]), None))
    d = c.get("/api/kontostand", headers=H).json()
    pruef("Trade Republic zählt mit", d["konten"][0]["bank"] == "Trade Republic" and d["summe"] == 999.5)
    pruef("Fehler beim Guthaben stört den Abruf nicht", asyncio.run(tr_sync._timeline(TR(RuntimeError("weg")), None)) == [])

    kontostand.merken("bank1:usd", "Dollar", 5000, "USD", None, bid)
    pruef("Fremdwährung nicht in der Euro-Summe", c.get("/api/kontostand", headers=H).json()["summe"] == 999.5)
    c.put("/api/einstellungen", headers=H, json={"kontostand_uebersicht": False})
    pruef("In der Übersicht abschaltbar", c.get("/api/meta", headers=H).json()["kontostand"]["uebersicht"] is False)
    pruef("Ohne Token kein Zugriff", c.get("/api/kontostand").status_code == 401)
    pruef("Kontostände nicht in der Diagnose-Datei", "kontostaende" not in c.post("/api/diagnose", headers=H, json={}).text)

    c.delete("/api/tr", headers=H)
    fints_sync.bank_loeschen(bid)
    pruef("Zugänge entfernt: Stände und Verlauf weg", c.get("/api/kontostand", headers=H).json()["konten"] == []
          and db.q1("SELECT (SELECT COUNT(*) FROM kontostaende) + (SELECT COUNT(*) FROM kontostand_verlauf) n")["n"] == 0)
print("Alle Kontostand-Tests bestanden")
