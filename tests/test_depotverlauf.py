"""Verlauf je Anlage-Konto: früheren Depotwert aus Geschäften und Kursen nachrechnen (Trade Republic nachgebaut),
Speicherung getrennt vom Gesamtvermögen. Alle Daten erfunden."""
import asyncio
import json
import os
import random
import sys
import tempfile
from datetime import date, datetime, timedelta

T = tempfile.mkdtemp(prefix="ausgaben_test_")
json.dump({"ki_aktiv": False, "pytr_verzeichnis": T, "zugriffs_token": "test"}, open(T + "/opt.json", "w"))
os.environ.update(AUSGABEN_DB=T + "/t.db", AUSGABEN_OPTIONEN=T + "/opt.json", AUSGABEN_TLS=T + "/tls")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ausgaben"))
from fastapi.testclient import TestClient  # noqa: E402
from app import db, depotverlauf, kontostand, tr_sync  # noqa: E402
from app.main import app  # noqa: E402


def pruef(name, bed):
    print(("OK   " if bed else "FEHL ") + name)
    assert bed, name


A, B, C = "DE000AAAAAA1", "IE000BBBBBB2", "US000CCCCCC3"
H = {"X-Ausgaben-Token": "test"}


def ereignis(tag, isin, wert, typ="TRADING_TRADE_EXECUTED", **k):
    return {"id": f"{tag}{isin}{typ}", "timestamp": f"{tag}T10:00:00.000+0000", "eventType": typ, "title": "x", "status": "EXECUTED",
            "icon": f"logos/{isin}/v2" if isin else "logos/bank/v2", "amount": {"value": wert, "currency": "EUR"}, **k}


h = depotverlauf.handel([
    ereignis("2026-03-01", A, 50, "SAVEBACK_AGGREGATE"), ereignis("2026-02-01", A, -100), ereignis("2026-02-02", A, 7, "CREDIT"),
    ereignis("2026-02-03", "", -20, "CARD_TRANSACTION"), ereignis("2026-02-04", A, -100, status="CANCELED"),
    ereignis("2026-02-05", B, 80, "", subtitle="Verkaufsorder"), ereignis("2026-02-06", B, None, "SSP_SECURITIES_TRANSFER_INCOMING")], tr_sync.ABBRUCH_STATUS)
pruef("Geschäfte erkannt, Dividende, Karte und Storniertes nicht", h == [
    ("2026-02-01", A, -100, None), ("2026-02-05", B, 80, None), ("2026-02-06", B, None, None), ("2026-03-01", A, -50, None)])
h = depotverlauf.handel([ereignis("2026-02-01", A, 100, id="2", timestamp="2026-02-01T15:00:00.000+0000"), ereignis("2026-02-01", A, -100, id="1"),
                         ereignis("2026-02-01", A, -100, id="1"), ereignis("2026-02-02", B, 99, "SSP_CORPORATE_ACTION_CASH", subtitle="Tilgung")])
pruef("Reihenfolge nach Uhrzeit, nichts doppelt, Tilgung wie Verkauf", [g[2] for g in h] == [-100, 100, 99])

ms = lambda t: int(datetime.fromisoformat(t + "T12:00:00").timestamp() * 1000)  # noqa: E731
reihe = depotverlauf.kursreihe([
    {"resolution": "604800000", "aggregates": [{"time": ms("2025-12-15"), "close": "90"}, {"time": ms("2025-12-29"), "close": "99"}]},
    {"resolution": "86400000", "aggregates": [{"time": ms("2026-01-01"), "close": "100"}, {"time": ms("2026-01-02"), "close": "0"}, {"time": ms("2026-01-05"), "close": "110"}]}])
pruef("Tageskurse gehen vor, Wochenkurs gilt am Freitag, 0 ist kein Kurs", reihe == [("2025-12-19", 90), ("2026-01-01", 100), ("2026-01-05", 110)])

tage = [f"2026-01-{t:02d}" for t in range(1, 11)]
fest = lambda k: [(t, k) for t in tage]  # noqa: E731
rechnen = lambda bestand, geschaefte, kurse, letzte={}: depotverlauf.nachrechnen(bestand, [(*g, None)[:4] for g in geschaefte], kurse, letzte, "2026-01-09")  # noqa: E731
w, ohne, _ = rechnen({A: 3}, [("2026-01-03", A, -100), ("2026-01-06", A, -200)], {A: fest(100)})
pruef("Käufe: 0 → 1 → 3 Stück", (w, ohne) == ({"2026-01-03": 100, "2026-01-04": 100, "2026-01-05": 100, "2026-01-06": 300, "2026-01-07": 300, "2026-01-08": 300}, 0))
w, *_ = rechnen({A: 2.9}, [("2026-01-03", A, -100), ("2026-01-06", A, -200)], {A: fest(100)})
pruef("Gebühren verschoben den Bestand: kein Rest vor dem ersten Kauf", min(w) == "2026-01-03" and w["2026-01-08"] == 290)
w, *_ = rechnen({}, [("2026-01-03", B, -100), ("2026-01-06", B, 98)], {B: fest(10)})
pruef("Ganz verkauft: danach 0", (w["2026-01-05"], w["2026-01-06"], w["2026-01-08"]) == (100, 0, 0))
w, *_ = rechnen({A: 5}, [("2026-01-04", A, None)], {A: fest(10)})
pruef("Übertragenes zählt ab der Übertragung", min(w) == "2026-01-04" and w["2026-01-04"] == 50)
w, ohne, _ = rechnen({A: 1, C: 2}, [("2026-01-03", C, -40), ("2026-01-03", A, -100)], {A: fest(100)}, {C: 20})
pruef("Ohne Kursverlauf gilt der letzte Kurs", (w["2026-01-03"], ohne) == (140, 1))
pruef("Nichts bekannt: leer", rechnen({}, [], {}) == ({}, 0, 0))


# Mehrere Geschäfte an einem Tag: Es zählt der Stand am Abend (bis 1.73.0 verdoppelte sich der Wert)
hin = [("2026-01-03", A, -1000, 10), ("2026-01-05", A, 1000, 10), ("2026-01-05", A, -1000, 10)]
pruef("Verkauft und am selben Tag zurückgekauft: Wert bleibt", set(rechnen({A: 10}, hin, {A: fest(100)})[0].values()) == {1000})
pruef("Kauf in zwei Teilen", set(rechnen({A: 10}, [("2026-01-05", A, -500), ("2026-01-05", A, -500)], {A: fest(100)})[0].values()) == {1000})
w, _, unklar = rechnen({A: 10, B: 5}, [("2026-01-05", A, -1000)], {A: fest(100), B: fest(100)})
pruef("Bestand ohne bekannten Kauf zählt früher nicht mit, wird aber gemeldet", (max(w.values()), unklar) == (1000, 1))
w, *_ = rechnen({A: 10}, [("2026-01-03", A, -1000, 1)], {A: fest(100)})
pruef("Stückzahl vor einem Split: Schätzung aus dem bereinigten Kurs", w["2026-01-04"] == 1000)

# Gegenprobe: zufälliger Handel mit bekanntem Ergebnis, ganze Umschichtungen zwischen drei Papieren, oft am selben Tag
for genau in (True, False):
    schlimm = 0
    for saat in range(40):
        z = random.Random(saat)
        kurs = {i: [z.uniform(20, 200)] for i in (A, B, C)}
        for _ in range(299):
            for k in kurs.values():
                k.append(k[-1] * z.uniform(0.985, 1.016))
        tag = lambda n: (date(2026, 1, 1) + timedelta(days=n)).isoformat()  # noqa: E731
        stand, geld, geschaefte, wahr = {A: 0, B: 0, C: 0}, 50000, [], {}
        for n in range(300):
            for _ in range(z.choice([0, 0, 0, 0, 1, 2, 3])):
                i = z.choice([A, B, C])
                p = kurs[i][n] * z.uniform(0.99, 1.01)
                if stand[i]:
                    m = stand[i] if z.random() < 0.7 else stand[i] / 2
                    stand[i] -= m
                    geld += m * p - 1
                    geschaefte.append((tag(n), i, round(m * p - 1, 2), m if genau else None))
                elif geld > 100:
                    m = (geld - 1) * z.choice([0.5, 1]) / p
                    stand[i] += m
                    geld -= m * p + 1
                    geschaefte.append((tag(n), i, -round(m * p + 1, 2), m if genau else None))
            wahr[tag(n)] = sum(stand[i] * kurs[i][n] for i in stand)
        w, *_ = depotverlauf.nachrechnen({i: m for i, m in stand.items() if m}, geschaefte, {i: [(tag(n), k) for n, k in enumerate(r)] for i, r in kurs.items()}, {}, tag(300))
        schlimm = max(schlimm, max(abs(w[t] - wahr[t]) for t in w) / max(wahr.values()))
    print(f"     größte Abweichung {'mit' if genau else 'ohne'} Stückzahlen: {schlimm:.1%}")
    pruef("Gegenprobe " + ("mit Stückzahlen auf 0,5 %" if genau else "geschätzt auf 10 %"), schlimm < (0.005 if genau else 0.10))

with TestClient(app) as c:
    db.setze_einstellung("tr_telefon", "+491700000000")
    heute = date.today()
    vor = lambda n: (heute - timedelta(days=n)).isoformat()  # noqa: E731

    class TR:
        """Kennt A (Bestand) und B (verkauft); für C kommt kein Kursverlauf."""
        def __init__(self):
            self.q, self.nr, self.neu, self.gefragt = [], 0, False, []

        def antwort(self, art, r):
            self.nr += 1
            if r is not None:
                self.q.append((str(self.nr), {"type": art}, r))
            return str(self.nr)

        async def instrument_details(self, isin):
            assert not self.neu
            return self.antwort("instrument", {"shortName": "Verkauft", "exchangeIds": ["LSX"], "typeId": "stock"})

        async def timeline_detail_v2(self, nr):
            self.abrechnungen = getattr(self, "abrechnungen", 0) + 1
            return self.antwort("timelineDetailV2", {"sections": [{"title": "Übersicht", "data": [
                {"title": "Aktien", "detail": {"text": "10,5" if A in nr else "5"}}, {"title": "Gebühr", "detail": {"text": "1,00 €"}}]}]})

        async def subscribe(self, p):
            assert self.neu and p["type"] == "aggregateHistoryLight" and "resolution" not in p
            self.gefragt.append((p["id"], p["range"]))
            if p["id"].startswith(C):
                return self.antwort(p["type"], None)
            tage = range(364, -1, -1) if p["range"] == "1y" else range(1095, 0, -7)
            return self.antwort(p["type"], {"resolution": "86400000" if p["range"] == "1y" else "604800000",
                                            "aggregates": [{"time": ms(vor(n)), "close": "50"} for n in tage]})

        async def recv(self):
            if not self.q:
                await asyncio.sleep(60)
            return self.q.pop(0)

        async def unsubscribe(self, sid):
            pass

        async def close(self):
            self.neu = False

    async def neue_verbindung(tr):
        tr.neu = True

    tr_sync._verbinden_kurse = neue_verbindung
    warten = asyncio.wait_for
    tr_sync.asyncio.wait_for = lambda a, t: warten(a, 0.3 if t == 25 else t)
    items = [ereignis(vor(800), A, -500), ereignis(vor(700), B, -250), ereignis(vor(200), B, 250), ereignis(vor(100), A, -500), ereignis(vor(50), C, -30)]
    try:
        asyncio.run(tr_sync._depot_verlauf(TR(), items))
        fehler = ""
    except RuntimeError as e:
        fehler = str(e)
    pruef("Ohne heutigen Depotwert: verständliche Meldung", "zuerst" in fehler)

    kontostand.depot_merken([{"isin": A, "name": "Fonds", "boerse": "LSX", "typ": "fund", "anteile": 20, "kaufkurs": 50, "kurs": 50},
                             {"isin": C, "name": "Neu", "boerse": "LSX", "typ": "stock", "anteile": 1, "kaufkurs": 30, "kurs": 31}])
    kid = db.q1("SELECT id FROM kontostaende WHERE schluessel='tr-depot'")["id"]
    lesen = lambda: c.get(f"/api/kontostand/{kid}/verlauf", headers=H).json()  # noqa: E731
    v = lesen()
    pruef("Vorher nur der heutige Wert", v["punkte"] == [[heute.isoformat(), 1031]] and not v["geschaetzt"] and v["depot"])
    gesamt = c.get("/api/kontostand", headers=H).json()["verlauf"]

    tr = TR()
    asyncio.run(tr_sync._depot_verlauf(tr, items))
    v = lesen()
    werte = dict(v["punkte"])
    am = lambda n: [b for t, b in v["punkte"] if t <= vor(n)][-1]  # noqa: E731
    pruef("Abrechnung je Geschäft gelesen", tr.abrechnungen == 5 and items[0]["stueck"] == 10.5)
    pruef("Je Wertpapier letztes Jahr und fünf Jahre gefragt", len(tr.gefragt) == 6)
    pruef("Wert zu jeder Zeit: 10 A, mit B, ohne B, 20 A, mit C", (am(790), am(600), am(150), am(60), am(10)) == (500, 750, 500, 1000, 1031))
    pruef("Beginnt mit dem ersten Kauf, endet mit dem echten Wert", vor(800) <= v["punkte"][0][0] <= vor(790) and v["punkte"][-1] == [heute.isoformat(), 1031])
    kontostand.schema_anlegen()
    pruef("Neustart: richtige Werte bleiben", lesen()["punkte"] == v["punkte"])
    pruef("Als geschätzt gekennzeichnet, fehlender Kursverlauf gezählt", v["geschaetzt"] and v["ohne_kurse"] == 1 and v["echt_ab"] == heute.isoformat())
    pruef("Gesamtvermögen bleibt unberührt", c.get("/api/kontostand", headers=H).json()["verlauf"] == gesamt)
    pruef("Unbekanntes Konto", c.get("/api/kontostand/9999/verlauf", headers=H).status_code == 404)
    vorher = lesen()

    class Leer(TR):
        async def subscribe(self, p):
            return self.antwort(p["type"], None)
    try:
        asyncio.run(tr_sync._depot_verlauf(Leer(), items))
        fehler = ""
    except RuntimeError as e:
        fehler = str(e)
    pruef("Keine Kursverläufe: Meldung, bisherige Werte bleiben", "keine Kursverläufe" in fehler and lesen() == vorher)

    db.setze_einstellung("depot_verlauf", json.dumps({"geladen": "x", "ohne": 1}))
    kontostand.schema_anlegen()
    pruef("Umstieg von 1.73.0: falsche Werte verworfen, echte bleiben", lesen()["punkte"] == [[heute.isoformat(), 1031]] and not lesen()["geschaetzt"])

    kontostand.entfernen()
    pruef("Trade Republic getrennt: alles weg", db.q1("SELECT COUNT(*) n FROM kontostand_frueher")["n"] == 0 and not db.einstellung("depot_verlauf"))

print("Alle Tests zum Depotverlauf bestanden")
