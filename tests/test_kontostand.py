"""Kontostand: Abruf mit den Umsätzen (Banken, Trade Republic), Summe, Fehlerfälle. Alles erfunden, ohne Netz."""
import asyncio
import json
import os
import sys
import tempfile
from datetime import date, timedelta

T = tempfile.mkdtemp(prefix="ausgaben_test_")
json.dump({"ki_aktiv": False, "pytr_verzeichnis": T, "zugriffs_token": "test"}, open(T + "/opt.json", "w"))
os.environ.update(AUSGABEN_DB=T + "/t.db", AUSGABEN_OPTIONEN=T + "/opt.json", AUSGABEN_TLS=T + "/tls")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ausgaben"))

from fastapi.testclient import TestClient  # noqa: E402
from fints.parser import FinTS3Parser  # noqa: E402
from mt940.models import Amount, Balance  # noqa: E402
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

    bpd = FinTS3Parser().parse_message(b"HIKAZS:23:7:4+20+1+1+450:J:N'")  # Bank hält 450 Tage vor

    def __init__(self, *a, **kw):
        pass

    def __enter__(self):
        Bank.logins += 1
        return self

    def __exit__(self, *a):
        pass

    def get_current_tan_mechanism(self):
        return "940"

    umsaetze, zeitraeume = {}, []

    def get_transactions(self, konto, von, bis):
        Bank.zeitraeume.append((konto.iban, (bis - von).days))
        r = Bank.umsaetze.get(konto.iban, [])
        if isinstance(r, Exception):
            raise r
        return r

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


def umsatz(tag, betrag, name, zweck=""):
    return {"amount": Amount(str(abs(betrag)), "C" if betrag > 0 else "D", "EUR"), "date": tag, "applicant_name": name,
            "purpose": zweck, "posting_text": "Überweisung"}


def abruf(bid, art="abruf"):
    Bank.abfragen, Bank.logins, Bank.zeitraeume = [], 0, []
    job = fints_sync.Job(bid, art)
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

    # Alle Umsätze eines Kontos
    lesen = lambda kid: c.get(f"/api/kontostand/{kid}/umsaetze", headers=H).json()["umsaetze"]  # noqa: E731
    heute = date.today()
    alt = heute - timedelta(days=300)
    Bank.umsaetze = {IBANS[0]: [umsatz(alt, -20, "Laden Alt"), umsatz(alt, 1500, "Arbeitgeber", "Lohn")],
                     IBANS[1]: [umsatz(alt, 50, "Eigenes Konto", "Umbuchung")], IBANS[2]: RuntimeError("kein Umsatzabruf")}
    vorher = db.q1("SELECT COUNT(*) n FROM eintraege")["n"]
    job = abruf(bid, "umsaetze")
    pruef("Alle Konten in einer Anmeldung", Bank.logins == 1 and [z[0] for z in Bank.zeitraeume] == IBANS)
    pruef("So weit zurück, wie die Bank vorhält", {z[1] for z in Bank.zeitraeume} == {450})
    pruef("Konto ohne Umsatzabruf hält die anderen nicht auf", job.zustand == "fertig" and "3 Umsätze" in job.meldung and "0003" in job.meldung)
    pruef("Auch Gutschriften, Vorzeichen wie auf dem Konto", sorted(u["betrag"] for u in lesen(k1)) == [-20, 1500])
    pruef("Konten getrennt", [u["name"] for u in lesen(k2)] == ["Eigenes Konto"])
    pruef("Keine Einträge angelegt", db.q1("SELECT COUNT(*) n FROM eintraege")["n"] == vorher)
    abruf(bid, "umsaetze")
    pruef("Zweiter Abruf: nichts doppelt", len(lesen(k1)) == 2)

    Bank.umsaetze[IBANS[0]] = [umsatz(heute, -12.5, "Laden Neu")]
    Bank.umsaetze[IBANS[1]] = [umsatz(heute, 5, "Zinsen")]
    Bank.umsaetze[IBANS[2]] = []
    abruf(bid)
    neu = lesen(k1)[0]
    pruef("Laufender Abruf ergänzt die Liste, mit Eintrag", len(lesen(k1)) == 3 and neu["name"] == "Laden Neu" and neu["eintrag"])
    pruef("Eintrag dazu lesbar", c.get(f"/api/eintraege/{neu['eintrag']}", headers=H).json()["betrag"] == 12.5)
    pruef("Abgewähltes Konto bleibt aktuell, ohne Einträge", lesen(k2)[0]["name"] == "Zinsen" and not lesen(k2)[0]["eintrag"])
    pruef("Unbekanntes Konto: 404", c.get("/api/kontostand/999/umsaetze", headers=H).status_code == 404)
    pruef("Speicherzeitraum unbekannt: ein Jahr", fints_sync._speicherzeitraum(object()) == 365)
    alle_fehler = dict.fromkeys(IBANS, RuntimeError("nein"))
    Bank.umsaetze = alle_fehler
    pruef("Kein Konto lesbar: Fehler", abruf(bid, "umsaetze").zustand == "fehler")
    Bank.umsaetze = {}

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

    def ereignis(i, wert, zustand="EXECUTED"):
        return {"id": i, "timestamp": "2026-12-01T10:00:00.000+0000", "title": f"Titel {i}", "subtitle": "Kauf", "status": zustand,
                "amount": {"value": wert, "currency": "EUR"}}

    kontostand.tr_umsaetze([ereignis("a", -10), ereignis("b", 3), ereignis("c", 0), {"id": "d", "timestamp": "2026-12-01T10:00:00Z"}], tr_sync.ABBRUCH_STATUS)
    tr_id = d["konten"][0]["id"]
    pruef("TR: Ereignisse mit Betrag", sorted(u["betrag"] for u in lesen(tr_id)) == [-10, 3])
    kontostand.tr_umsaetze([ereignis("a", -10, "CANCELED")], tr_sync.ABBRUCH_STATUS)
    pruef("TR: Abgebrochenes verschwindet", [u["betrag"] for u in lesen(tr_id)] == [3])

    # Depot
    class Fehler(ValueError):
        def __init__(self, sid):
            super().__init__("weg")
            self.subscription_id = sid

    class Depot(TR):
        positionen, kurse, gefragt = [], {}, []

        def neu(self, art, antwort):
            self.nr = getattr(self, "nr", 10) + 1
            self._q.append((str(self.nr), {"type": art}, antwort))
            return str(self.nr)

        async def recv(self):
            if not self._q:
                await asyncio.sleep(60)  # wie TR: keine Antwort mehr
            sid, sub, r = self._q.pop(0)
            if r == "Fehler":
                raise Fehler(sid)
            return sid, sub, r

        async def compact_portfolio(self):
            if isinstance(Depot.positionen, Exception):
                raise Depot.positionen
            return self.neu("compactPortfolioByType", {"categories": [{"positions": Depot.positionen[:1]}, {"positions": Depot.positionen[1:]}]})

        async def instrument_details(self, isin):
            Depot.gefragt.append(isin)
            return self.neu("instrument", {"shortName": f"Name {isin}", "exchangeIds": ["XYZ", "LSX"]})

        async def ticker(self, isin, exchange="LSX"):
            assert exchange == "LSX"
            r = Depot.kurse[isin]
            if r is None:  # bleibt ohne Antwort
                self.nr = getattr(self, "nr", 10) + 1
                return str(self.nr)
            return self.neu("ticker", r if r == "Fehler" else {"last": {"price": str(r)}})

    def depot_abruf():
        Depot.gefragt = []
        asyncio.run(tr_sync._timeline(Depot([{"currencyId": "EUR", "amount": 99.5}]), None))
        x = c.get("/api/kontostand", headers=H).json()
        zeile = next((k for k in x["konten"] if k["depot"]), None)
        return x, zeile, zeile and c.get(f"/api/kontostand/{zeile['id']}/umsaetze", headers=H).json()["depot"]

    pruef("Leeres Depot: keine Zeile", depot_abruf()[1] is None)
    pos = lambda i, n, k: {"isin": i, "netSize": str(n), "averageBuyIn": str(k)}  # noqa: E731
    Depot.positionen = [pos("AA", 2, 100), pos("BB", 0.5, 40), pos("CC", 0, 5)]
    Depot.kurse = {"AA": 150, "BB": 30}
    x, z, dep = depot_abruf()
    pruef("Depotwert, zählt zunächst nicht mit", (z["betrag"], z["zaehlt"], x["summe"], x["mit_depot"]) == (315, False, 999.5, 1314.5))
    pruef("Positionen nach Wert, mit Gewinn; Bestand 0 fehlt", [(p["name"], p["wert"], p["gewinn"]) for p in dep["positionen"]]
          == [("Name AA", 300, 100), ("Name BB", 15, -5)] and (dep["gewinn"], dep["einstand"]) == (95, 220))
    Depot.kurse = {"AA": 160, "BB": "Fehler"}
    x, z, dep = depot_abruf()
    pruef("Namen nicht erneut erfragt", Depot.gefragt == [])
    pruef("Fehler bei einem Kurs: der letzte gilt", z["betrag"] == 335 and dep["positionen"][1]["kurs"] == 30)
    warten = asyncio.wait_for
    tr_sync.asyncio.wait_for = lambda a, t: warten(a, 0.2 if t == 10 else t)
    Depot.kurse = {"AA": 170, "BB": None}
    x, z, dep = depot_abruf()
    tr_sync.asyncio.wait_for = warten
    pruef("Kurs bleibt aus: die anderen zählen trotzdem", z["betrag"] == 355)
    Depot.positionen = RuntimeError("weg")
    pruef("Depot nicht abrufbar: letzter Stand bleibt", depot_abruf()[1]["betrag"] == 355)
    c.put(f"/api/kontostand/{z['id']}", headers=H, json={"zaehlt": True})
    x = depot_abruf()[0]
    pruef("Auf Wunsch in der Summe", (x["summe"], x["mit_depot"]) == (1354.5, None))
    Depot.positionen = []
    pruef("Alles verkauft: 0", depot_abruf()[1]["betrag"] == 0)
    kb = tr_sync._kurs_bereinigt
    pruef("Anleihe in Prozent, Fonds mit Jahreszahl nicht", (kb(98.5, 0.97, "Feb. 2030", ""), kb(5.2, 5.0, "iBonds Dec 2028", ""), kb(300, 10, "Aktie", ""))
          == (0.985, 5.2, 300))

    kontostand.merken("bank1:usd", "Dollar", 5000, "USD", None, bid)
    pruef("Fremdwährung nicht in der Euro-Summe", c.get("/api/kontostand", headers=H).json()["summe"] == 999.5)
    c.put("/api/einstellungen", headers=H, json={"kontostand_uebersicht": False})
    pruef("In der Übersicht abschaltbar", c.get("/api/meta", headers=H).json()["kontostand"]["uebersicht"] is False)
    pruef("Ohne Token kein Zugriff", c.get("/api/kontostand").status_code == 401)
    pruef("Kontostände nicht in der Diagnose-Datei", not any(w in c.post("/api/diagnose", headers=H, json={}).text for w in ("kontostaende", "Arbeitgeber")))

    c.delete("/api/tr", headers=H)
    fints_sync.bank_loeschen(bid)
    pruef("Zugänge entfernt: Stände und Verlauf weg", c.get("/api/kontostand", headers=H).json()["konten"] == []
          and db.q1("SELECT (SELECT COUNT(*) FROM kontostaende) + (SELECT COUNT(*) FROM kontostand_verlauf) + (SELECT COUNT(*) FROM kontoumsaetze) + (SELECT COUNT(*) FROM depot_positionen) n")["n"] == 0)
print("Alle Kontostand-Tests bestanden")
