"""comdirect-Schnittstelle: Anmeldung mit Freigabe per Mitteilung, Bremse gegen Sperrung, keine doppelten Umsätze beim Wechsel
von und zu FinTS. Die Bank ist nachgestellt, alle Daten sind erfunden."""
import json
import logging
import os
import sys
import tempfile
from datetime import date, timedelta
from urllib.parse import parse_qs

T = tempfile.mkdtemp(prefix="ausgaben_test_")
json.dump({"ki_aktiv": False, "pytr_verzeichnis": T, "zugriffs_token": "test"}, open(T + "/opt.json", "w"))
os.environ.update(AUSGABEN_DB=T + "/t.db", AUSGABEN_OPTIONEN=T + "/opt.json", AUSGABEN_TLS=T + "/tls")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ausgaben"))

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from app import comdirect, db, fints_sync  # noqa: E402
from app.main import app  # noqa: E402

comdirect.ABFRAGE_TAKT = 0.01


def pruef(name, bed):
    print(("OK   " if bed else "FEHL ") + name)
    assert bed, name


IBAN, IBAN2 = "DE02120300000000202051", "DE12500105170648489890"
heute = date.today()
tag = lambda n: (heute - timedelta(days=n)).isoformat()  # noqa: E731


def api_umsatz(ref, tage, betrag, name="", zweck="", wert=None, art="Lastschrift / Belastung"):
    p = {"holderName": name, "iban": "DE99000000000000000000", "bic": None} if name else None
    return {"reference": ref, "bookingStatus": "BOOKED", "bookingDate": tag(tage), "valutaDate": wert or tag(tage), "amount": {"value": str(betrag), "unit": "EUR"},
            "remitter": None, "deptor": p if betrag > 0 else None, "creditor": p if betrag < 0 else None,
            "remittanceInfo": f"01{zweck:<35}" if zweck else None, "transactionType": {"key": "X", "text": art}}


class Bank:
    def __init__(self):
        self.pin, self.secret, self.umsaetze, self.wege, self.challenges = "123456", "geheim-secret-1", [], [], 0
        self.antwort, self.typ, self.wartet, self.push_moeglich = "AUTHENTICATED", "P_TAN_PUSH", 2, True
        self.aktiv = self.voll = False

    def __call__(self, r):
        weg = r.url.path
        self.wege.append((r.method, weg))
        assert r.url.host == "api.comdirect.de" and r.url.scheme == "https"
        J = lambda d, s=200, h=None: httpx.Response(s, json=d, headers=h or {})  # noqa: E731
        if weg == "/oauth/token":
            f = {k: v[0] for k, v in parse_qs(r.content.decode()).items()}
            if f["client_secret"] != self.secret:
                return J({"error": "invalid_client"}, 401)
            if f["grant_type"] == "password":
                self.aktiv = self.voll = False
                return J({"access_token": "t1", "refresh_token": "r1"}) if f["password"] == self.pin else J({"error": "invalid_grant"}, 400)
            if f["grant_type"] == "cd_secondary":
                if not self.aktiv or f["token"] != "t1":
                    return J({"error": "invalid"}, 400)
                self.voll = True
                return J({"access_token": "t2", "refresh_token": "r2"})
            return J({"access_token": "t2", "refresh_token": "r2"}) if self.voll and f["refresh_token"] == "r2" else J({"error": "invalid_grant"}, 400)
        info = json.loads(r.headers["x-http-request-info"])["clientRequestId"]
        assert len(info["sessionId"]) == 32 and len(info["requestId"]) == 9
        if weg == comdirect.SITZUNGEN:
            return J([{"identifier": "S-1", "sessionTanActive": False, "activated2FA": False}])
        if weg.endswith("/validate"):
            self.challenges += 1
            typ = "P_TAN_PUSH" if "x-once-authentication-info" in r.headers else self.typ
            self.rest = self.wartet
            return J({"identifier": "S-1"}, 201, {"x-once-authentication-info": json.dumps(
                {"id": "77", "typ": typ, "availableTypes": ["P_TAN"] + (["P_TAN_PUSH"] if self.push_moeglich else []),
                 "link": {"href": "/api/session/v1/authentications/AB12", "method": "GET"}})})
        if "/authentications/" in weg:
            self.rest -= 1
            return J({"authenticationId": "AB12", "status": "PENDING" if self.rest >= 0 else self.antwort})
        if r.method == "PATCH":
            assert json.loads(r.headers["x-once-authentication-info"]) == {"id": "77"}
            self.aktiv = True
            return J({"identifier": "S-1", "sessionTanActive": True, "activated2FA": True})
        assert r.headers["authorization"] == "Bearer t2" and self.voll
        if weg.endswith("/balances"):
            return J({"paging": {"index": 0, "matches": 2}, "values": [
                {"accountId": "UUID-1", "account": {"accountId": "UUID-1", "iban": IBAN, "accountDisplayId": "202051", "accountType": {"text": "Girokonto"}}, "balance": {"value": "1234.56", "unit": "EUR"}},
                {"accountId": "UUID-2", "account": {"accountId": "UUID-2", "iban": IBAN2, "accountDisplayId": "648489890", "accountType": {"text": "Tagesgeld"}}, "balance": {"value": "500", "unit": "EUR"}}]})
        assert weg == "/api/banking/v1/accounts/UUID-1/transactions" and r.url.params["transactionState"] == "BOOKED"
        ab = int(r.url.params["paging-first"])
        alle = [u for u in self.umsaetze if u["bookingDate"] >= r.url.params["min-bookingDate"]]
        return J({"paging": {"index": ab, "matches": len(alle)}, "values": alle[ab:ab + 2]})  # kleine Seiten


bank = Bank()
comdirect.transport = httpx.MockTransport(bank)


def lauf(bid, art="abruf", **kw):
    j = fints_sync.Job(bid, art, **kw)
    fints_sync._jobs[bid] = j
    j.run()
    return j


def vergessen():
    comdirect._gemerkt.clear()  # sonst entfällt die Freigabe


def eintraege():
    return db.q1("SELECT COUNT(*) n FROM eintraege WHERE quelle='bank'")["n"]


# ---- Umsätze lesen
z = comdirect.verwendungszweck
pruef("Zweck mit Zeilenumbruch", z("01Auszahlung                         \n02Musterbank 00102434/Beispielstrasse\n032026-01-23T12:56:40 KFN 1") ==
      "Auszahlung Musterbank 00102434/Beispielstrasse 2026-01-23T12:56:40 KFN 1")
pruef("Zweck ohne Zeilenumbruch, Wort über die Zeile", z("01" + "Rechnung 4711 vom Januar fuer Muster" [:35] + "02" + "rmann Beispiel") .startswith("Rechnung 4711 vom Januar fuer Must"))
pruef("Nicht angegebene Referenz fällt weg", z(f"01{'Miete':<35}02{'End-to-End-Ref.:':<35}03nicht angegeben") == "Miete")
pruef("Auch mit zusammengeschobenen Leerzeichen", z("01Uebertrag auf Girokonto 02End-to-End-Ref.: 03nicht angegeben") == "Uebertrag auf Girokonto")
pruef("Leerer Zweck", z(None) == "")
u = comdirect.umsatz({**api_umsatz("R", 1, -5), "valutaDate": "2026-02-30"})
pruef("Unmögliche Wertstellung: Buchungstag", u["date"] == tag(1))

with TestClient(app) as c:
    H = {"X-Ausgaben-Token": "test"}
    b = fints_sync.bank_anlegen({"vorlage": "comdirect", "login": "12345678", "pin": "123456", "pin_speichern": True, "import_ab": tag(60)})
    bid = b["id"]
    # Stand aus der FinTS-Zeit: ein Konto, dazu ein Unterkonto, das die Schnittstelle nicht kennt
    db.x("UPDATE banken SET konten=? WHERE id=?", (json.dumps([
        {"schluessel": IBAN, "iban": IBAN, "bic": "TESTDEFF", "accountnumber": "202051", "subaccount": "Girokonto", "blz": "12030000", "name": "Giro", "aktiv": True},
        {"schluessel": "x:9:Karte", "iban": None, "bic": None, "accountnumber": "999", "subaccount": "Karte", "blz": "12030000", "name": "Karte", "aktiv": True}]), bid))
    db.setze_einstellung(f"saldo_tan_{bid}", "1")
    vorher_bank = fints_sync.bank_laden(bid)

    def fints(*umsaetze):
        """Umsätze, wie der FinTS-Abruf sie speichert."""
        roh = [fints_sync._umsatz({"amount": b_, "date": t, "purpose": zw, "applicant_name": n, "posting_text": "Kartenverfügung"}, {"schluessel": IBAN}) for t, b_, n, zw in umsaetze]
        erg = fints_sync._laufend_speichern(vorher_bank, roh, heute - timedelta(days=60))
        fints_sync.kontostand.bank_umsaetze(bid, roh)
        return erg, roh

    _, alt = fints((tag(5), -20.0, "Supermarkt Muster", "Einkauf 1"), (tag(5), -20.0, "Baeckerei Beispiel", "Einkauf 2"), (tag(4), -33.33, "", "TANKSTELLE NORD"),
                   (tag(3), -9.99, "Streamingdienst", "Abo"), (tag(3), -7.5, "Kiosk", "geloescht"))
    pruef("Fünf Einträge aus FinTS", eintraege() == 5)
    kiosk = next(u for u in alt if u["gegenpartei"] == "Kiosk")["ref"]
    db.x("DELETE FROM eintraege WHERE quelle_ref=?", (kiosk,))
    db.setze_einstellung(f"geloescht:{kiosk}", "1")

    # ---- Zugang eintragen
    r = c.put(f"/api/banken/{bid}", headers=H, json={"api_id": "nur-eins"})
    pruef("Nur eine Angabe: abgelehnt", r.status_code == 422)
    pruef("Ohne Produkt-ID kein FinTS-Abruf", c.post(f"/api/banken/{bid}/auftrag", headers=H, json={"art": "abruf"}).status_code == 422)
    r = c.put(f"/api/banken/{bid}", headers=H, json={"api_id": "User_TESTKENNUNG", "api_secret": " geheim-secret-1 "})
    pruef("Zugang gespeichert, aber nie ausgeliefert", r.json()["api"] and "geheim-secret-1" not in r.text and "User_TESTKENNUNG" not in r.text)
    diagnose = c.post("/api/diagnose", headers=H, json={}).text
    pruef("Zugang nicht in der Diagnose-Datei", "geheim-secret-1" not in diagnose and "User_TESTKENNUNG" not in diagnose)
    pruef("Andere Banken haben die Schnittstelle nicht", c.put(f"/api/banken/{fints_sync.bank_anlegen({'vorlage': 'dkb', 'login': 'x'})['id']}", headers=H,
          json={"api_id": "a", "api_secret": "b"}).status_code == 422)

    # ---- Abruf mit Freigabe per Mitteilung; Umsätze in anderer Reihenfolge, Texte leicht anders
    bank.umsaetze = [api_umsatz("K5", 3, -7.5, "Kiosk", "geloescht"), api_umsatz("K4", 3, -9.99, "STREAMINGDIENST AG", "Abo"), api_umsatz("K3", 4, -33.33, "", "TANKSTELLE NORD KARTE"),
                     api_umsatz("K2", 5, -20.0, "Baeckerei Beispiel", "Einkauf 2"), api_umsatz("K1", 5, -20.0, "Supermarkt Muster", "Einkauf 1"), api_umsatz("K6", 1, -12.0, "Buchladen", "Roman")]
    protokoll = []

    class Mit(logging.Handler):
        def emit(self, s):
            protokoll.append(s.getMessage())
    logging.getLogger().addHandler(Mit())
    j = fints_sync.Job(bid, "abruf")
    stände = []
    echt = comdirect.Zugang._freigabe
    comdirect.Zugang._freigabe = lambda self, nr, w: echt(self, nr, lambda s: (w(s), stände.append((j.zustand, j.tan_art))))
    j.run()
    comdirect.Zugang._freigabe = echt
    pruef(f"Abruf fertig ({j.meldung})", j.zustand == "fertig")
    pruef("Währenddessen: Freigabe in der App nötig, danach nicht mehr", ("tan_noetig", "app") in stände and stände[-1] == ("laeuft", None))
    pruef("Nur der neue Umsatz kommt dazu", j.ergebnis["neu"] == 1 and eintraege() == 5)
    pruef("Gelöschtes bleibt gelöscht", not db.q1("SELECT 1 FROM eintraege WHERE haendler_roh='Kiosk'"))
    pruef("Kontostand gespeichert, trotz TAN-Merker aus FinTS", db.q1("SELECT betrag FROM kontostaende WHERE schluessel=?", (f"bank{bid}:{IBAN}",))["betrag"] == 1234.56)
    pruef("Fehlendes Unterkonto wird genannt", j.ergebnis["ohne"] == ["Karte"])
    pruef("Umsatzliste ohne Doppelte", db.q1("SELECT COUNT(*) n FROM kontoumsaetze")["n"] == 6)
    pruef("Nichts Geheimes im Protokoll", not any(x in " ".join(protokoll) for x in ("123456", "geheim-secret-1", "UUID-1", IBAN, "t1", "Buchladen")))
    pruef("Zähler nach Bestätigung auf null", comdirect._offen(bid) == 0)

    # ---- Gleich noch einmal: ohne zweite Freigabe, nichts Neues, auch bei anderer Reihenfolge
    n = bank.challenges
    bank.umsaetze.reverse()
    j = lauf(bid)
    pruef("Zweiter Abruf ohne neue Freigabe, nichts doppelt", j.zustand == "fertig" and bank.challenges == n and j.ergebnis["neu"] == 0 and eintraege() == 5)
    vergessen()
    j = lauf(bid)
    pruef("Später mit Freigabe, nichts doppelt", bank.challenges == n + 1 and j.ergebnis["neu"] == 0)
    # Zwei gleiche Käufe am selben Tag bleiben zwei
    bank.umsaetze += [api_umsatz("K7", 1, -3.2, "Baeckerei Beispiel", "Broetchen"), api_umsatz("K8", 1, -3.2, "Baeckerei Beispiel", "Broetchen")]
    pruef("Zwei gleiche Käufe zählen zweimal", lauf(bid).ergebnis["neu"] == 2)
    # Zurück zu FinTS: dieselben Umsätze, andere Kennungen
    vorher = eintraege()
    erg, _ = fints((tag(1), -12.0, "Buchladen", "Roman"), (tag(1), -3.2, "Baeckerei Beispiel", "Broetchen"), (tag(1), -3.2, "Baeckerei Beispiel", "Broetchen"),
                   (tag(5), -20.0, "Supermarkt Muster", "Einkauf 1"), (tag(0), -1.0, "Neuer Laden", "x"))
    pruef("Wechsel zurück zu FinTS: nur Neues", erg["neu"] == 1 and eintraege() == vorher + 1)
    # Wertstellung weicht ab: gleicher Umsatz an anderem Tag
    fints((tag(8), -55.0, "Moebelhaus Muster", "Regal"))
    bank.umsaetze.append(api_umsatz("K9", 7, -55.0, "Moebelhaus Muster", "Regal"))
    pruef("Wenige Tage Abstand, gleicher Händler: kein zweiter Eintrag", lauf(bid).ergebnis["neu"] == 0)
    fints((tag(12), -4.5, "Eisdiele", "Eis"))
    bank.umsaetze.append(api_umsatz("K10", 10, -4.5, "Parkhaus", "Parken"))
    pruef("Anderer Händler an anderem Tag: eigener Eintrag", lauf(bid).ergebnis["neu"] == 1)

    # ---- Konten neu laden: neue abgewählt, bekannte unverändert
    lauf(bid, "einrichten")
    k = fints_sync.bank_laden(bid)["konten"]
    pruef("Neues Konto abgewählt dazu, altes unverändert", len(k) == 3 and k[0] == vorher_bank["konten"][0] and k[2]["iban"] == IBAN2 and not k[2]["aktiv"])
    j = lauf(bid, "nachholen", von=tag(50))
    pruef("Altbestand nachholen geht auch", j.zustand == "fertig" and [r["gegenpartei"] for r in db.q("SELECT gegenpartei FROM bank_nachholen")] == ["Kiosk"])  # nur das Gelöschte, zur Wahl
    pruef("Alle Umsätze geht auch", lauf(bid, "umsaetze").zustand == "fertig")

    # ---- Bremse gegen Sperrung
    vergessen()
    bank.antwort = "CANCELED"
    n = bank.challenges
    for _ in range(3):
        j = lauf(bid)
    pruef("Abgelehnte Freigabe wird gemeldet", j.zustand == "fehler" and "abgelehnt" in j.meldung and j.ergebnis == {})
    j = lauf(bid)
    pruef("Nach drei unbestätigten ist Schluss", bank.challenges == n + 3 and "Wieder erlauben" in j.meldung)
    j = lauf(bid, pin="123456")
    pruef("Auch nicht mit neu getippter PIN", bank.challenges == n + 3 and j.zustand == "fehler")
    pruef("Grund steht in der App", "drei" in c.get("/api/banken", headers=H).json()["banken"][0]["api_halt"].lower() or "3 Freigaben" in c.get("/api/banken", headers=H).json()["banken"][0]["api_halt"])
    r = c.put(f"/api/banken/{bid}", headers=H, json={"api_freigeben": True})
    bank.antwort = "AUTHENTICATED"
    pruef("Von Hand wieder erlaubt", r.json()["api_halt"] == "" and lauf(bid).zustand == "fertig")
    # Falsche PIN: ein Versuch, dann Halt
    vergessen()
    bank.pin = "654321"
    lauf(bid)
    n = len(bank.wege)
    j = lauf(bid)
    pruef("Falsche PIN: kein zweiter Versuch", len(bank.wege) == n and "PIN" in j.meldung)
    c.put(f"/api/banken/{bid}", headers=H, json={"pin": "654321"})
    pruef("Neue PIN gespeichert: geht wieder", lauf(bid).zustand == "fertig")
    # Falsches Secret
    vergessen()
    bank.secret = "anders"
    pruef("Falsches Secret wird so benannt", "Client-Secret" in lauf(bid).meldung)
    bank.secret = "geheim-secret-1"
    comdirect.freigeben(bid)
    # Bank bietet zuerst die Grafik an
    bank.typ = "P_TAN"
    pruef("Grafik als Standard: Mitteilung wird angefordert", lauf(bid).zustand == "fertig")
    vergessen()
    bank.push_moeglich = False
    pruef("Keine Mitteilungen möglich: verständlicher Hinweis", "Push-Mitteilungen" in lauf(bid).meldung)
    bank.typ, bank.push_moeglich = "P_TAN_PUSH", True
    comdirect.freigeben(bid)
    # Abbrechen
    bank.wartet = 10**6
    j = fints_sync.Job(bid, "abruf")
    j._abbrechen.set()
    j.run()
    pruef("Abbrechen beendet das Warten, zählt aber als unbestätigt", j.meldung == "Abgebrochen" and comdirect._offen(bid) == 1)

    # ---- Nur lesen
    zugang = comdirect.Zugang(bid, "1", "2", "3", "4")
    for m, p in (("POST", "/api/brokerage/v3/orders"), ("GET", "/api/messages/clients/user/v2/documents"), ("DELETE", comdirect.SITZUNGEN), ("GET", "//boese.example/api/session/v1/authentications/1")):
        try:
            zugang._anfrage(m, p, "x")
            ok = False
        except comdirect.Fehler:
            ok = True
        pruef(f"Nicht erlaubt: {m} {p[:32]}", ok)
    pruef("Es wurde nie etwas anderes aufgerufen", all(w.startswith(("/oauth/token", "/api/session/", "/api/banking/")) for _, w in bank.wege))
    c.delete(f"/api/banken/{bid}", headers=H)
    pruef("Bank entfernt: Merker weg", not db.q1("SELECT 1 FROM einstellungen WHERE schluessel LIKE 'comdirect_%' AND COALESCE(wert,'')<>''"))
print("Alle comdirect-Tests bestanden")
