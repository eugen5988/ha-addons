"""Umbuchen und Überweisen: Prüfungen, genau ein Auftrag, eindeutiges Ergebnis. Die Bank ist nachgestellt, die Nachrichten baut und
liest aber die echte Bibliothek (python-fints). Alle Daten erfunden."""
import json
import os
import re
import sys
import tempfile
import time
from types import SimpleNamespace as N

T = tempfile.mkdtemp(prefix="ausgaben_test_")
json.dump({"ki_aktiv": False, "pytr_verzeichnis": T, "zugriffs_token": "test"}, open(T + "/opt.json", "w"))
os.environ.update(AUSGABEN_DB=T + "/t.db", AUSGABEN_OPTIONEN=T + "/opt.json", AUSGABEN_TLS=T + "/tls")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ausgaben"))

from fastapi.testclient import TestClient  # noqa: E402
from fints.client import FinTS3PinTanClient, NeedTANResponse, NeedVOPResponse  # noqa: E402
from fints.message import FinTSCustomerMessage, FinTSInstituteMessage  # noqa: E402
from fints.types import SegmentSequence  # noqa: E402
from app import db, diagnose, fints_sync, kontostand, ueberweisung  # noqa: E402
from app.main import app  # noqa: E402


def pruef(name, bed):
    print(("OK   " if bed else "FEHL ") + name)
    assert bed, name


def iban(blz, konto):
    bban = f"{blz}{konto:010d}"
    return f"DE{98 - int(bban + '131400') % 97:02d}{bban}"


GIRO, TAGESGELD, FREMD, DEPOT = iban("99999999", 1), iban("99999999", 2), iban("88888888", 3), iban("10012345", 4)
H = {"X-Ausgaben-Token": "test"}
PAIN = "urn?:iso?:std?:iso?:20022?:tech?:xsd?:pain.001.001.09"
BPD = (f"HICCSS:10:1:4+1+1+1'HIIPZS:14:1:4+1+1+1'HISPAS:11:1:4+1+1+1+J:N:N:{PAIN}'HIPINS:12:1:4+1+1+1+5:20:6:Name::HKCCS:J:HKIPZ:J'").encode("latin-1")
VOPS = "HIVPPS:13:1:4+1+1+1+1:N:V:N:N:sepade.pain.002.001.10.xsd:HKCCS'".encode()


class Dialog:
    """Statt der Verbindung zur Bank: schreibt jede Nachricht mit und antwortet nach Drehbuch."""
    open = True

    def __init__(self, klient):
        self.k = klient

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def send(self, *segmente):
        m = FinTSCustomerMessage(self)
        for s in segmente:
            m += s
        Klient.gesendet.append(m)
        antwort = Klient.drehbuch.pop(0)
        if isinstance(antwort, Exception):
            raise antwort
        nr = {s.header.type: s.header.number for s in segmente}
        text = re.sub(r"\{(\w+)\}", lambda t: str(nr[t[1]]), antwort)
        erg = FinTSInstituteMessage(segments=text.encode("latin-1"))
        self.k.process_response_message(self, erg)
        return erg


class Klient(FinTS3PinTanClient):
    NeedTANResponse, NeedVOPResponse = NeedTANResponse, NeedVOPResponse
    gesendet, drehbuch, vop, abmelden, anmeldungen = [], [], False, None, 0

    def __init__(self, *a, **k):  # ohne Verbindung
        Klient.anmeldungen += 1
        self.bpd, self.upd = SegmentSequence(BPD + (VOPS if Klient.vop else b"")), SegmentSequence(b"")
        self.selected_security_function, self.selected_tan_medium, self.init_tan_response = "902", "", None
        self.pin, self.bank_identifier, self._bootstrap_mode, self.response_callbacks = N(block=lambda: None), None, False, []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        if Klient.abmelden:
            raise Klient.abmelden

    def _get_dialog(self, lazy_init=False):
        return Dialog(self)

    def get_tan_mechanisms(self):
        return {"902": N(VERSION=7, challenge_structured=False)}

    def get_current_tan_mechanism(self):
        return "902"

    def is_tan_media_required(self):
        return False

    def get_balance(self, konto):
        return None

    def deconstruct(self, **k):
        return b"z"


fints_sync.ClientKlasse = Klient
echt_warten = fints_sync.threading.Event.wait
fints_sync.threading.Event.wait = lambda self, timeout=None: echt_warten(self, 0.02 if timeout == 3 else timeout)
APP = "HIRMS:3:2:{HKTAN}+3955::Bitte in der App freigeben'HITAN:4:7:{HKTAN}+4++ref1+Bitte freigeben'"
WARTET = "HIRMS:3:2:{HKTAN}+3956::Noch nicht freigegeben'HITAN:4:7:{HKTAN}+S++ref1'"
FERTIG = "HIRMS:3:2:{HKTAN}+0020::Auftrag ausgeführt'HITAN:4:7:{HKTAN}+S++ref1'"
CODE = "HIRMS:3:2:{HKTAN}+0030::Auftrag empfangen'HITAN:4:7:{HKTAN}+4++ref1+TAN eingeben'"


def vop(ergebnis, name=""):
    return "HIRMS:3:2:{HKTAN}+3945::Freigabe ohne VOP-Bestätigung nicht möglich'HIVPP:5:1:{HKVPP}+@4@vop1+++++:::".replace(":::", f"{FREMD}::{name}::{ergebnis}") + "'"


with TestClient(app) as c:
    db.setze_einstellung("fints_produkt_id", "TESTID")
    bid = fints_sync.bank_anlegen({"name": "Testbank", "blz": "99999999", "url": "https://bank.invalid/f", "login": "n", "pin": "1", "pin_speichern": True})["id"]
    db.x("UPDATE banken SET tan_verfahren='902', tan_verfahren_liste='[{\"code\":\"902\",\"name\":\"App\"}]', tan_medium='', konten=? WHERE id=?",
         (json.dumps([{"schluessel": i, "iban": i, "bic": "TESTDEFFXXX", "accountnumber": str(n), "subaccount": None, "blz": "99999999", "name": f"Konto {n}", "aktiv": True}
                      for n, i in enumerate((GIRO, TAGESGELD), 1)]), bid))
    zaehler = [0]

    def auftrag(**k):
        zaehler[0] += 1
        return {"kennung": f"test-{zaehler[0]:06d}", "art": "ueberweisung", "bank_id": bid, "von": GIRO, "iban": FREMD, "name": "Jörg Müller",
                "betrag": "12.50", "zweck": "Rechnung 7 – Größe", **k}

    def senden(d, warten=True):
        r = c.post("/api/ueberweisen", headers=H, json=d)
        assert r.status_code == 200, r.text
        j = fints_sync.job(bid)
        if warten:
            j.join(10)
        return j

    def bis(j, art):
        for _ in range(500):
            if j.zustand == "tan_noetig" and j.tan_art == art:
                return
            time.sleep(0.01)
        raise AssertionError(f"{art} nicht erreicht: {j.status()}")

    def stand(j):
        return db.q1("SELECT status, meldung FROM ueberweisungen WHERE id=?", (j.auftrag["id"],))

    # ---- Schalter und Eingaben
    r = c.post("/api/ueberweisen", headers=H, json=auftrag())
    pruef("Ab Werk ausgeschaltet", r.status_code == 422 and "ausgeschaltet" in r.json()["detail"] and Klient.anmeldungen == 0)
    pruef("Nur mit Token", c.post("/api/ueberweisen", json=auftrag()).status_code == 401 and c.get("/api/ueberweisen").status_code == 401)
    c.put("/api/ueberweisen", headers=H, json={"aktiv": True})
    for name, k in {"Betrag 0": {"betrag": 0}, "negativer Betrag": {"betrag": "-5"}, "halbe Cent": {"betrag": "1.005"}, "kein Betrag": {"betrag": "NaN"},
                    "falsche IBAN": {"iban": FREMD[:-1] + ("1" if FREMD[-1] != "1" else "2")}, "dasselbe Konto": {"iban": GIRO}, "ohne Name": {"name": " "},
                    "fremdes Ausgangskonto": {"von": FREMD}, "zu langer Zweck": {"zweck": "x" * 141}, "ohne Kennung": {"kennung": ""}}.items():
        pruef(f"Abgelehnt: {name}", c.post("/api/ueberweisen", headers=H, json=auftrag(**k)).status_code == 422)
    pruef("Dabei nie bei der Bank angemeldet", Klient.anmeldungen == 0 and db.q1("SELECT COUNT(*) n FROM ueberweisungen")["n"] == 0)
    p = c.post("/api/ueberweisen/pruefen", headers=H, json=auftrag()).json()
    pruef("Umlaute wie im Bankverkehr", (p["name"], p["zweck"], p["betrag"], p["doppelt"]) == ("Joerg Mueller", "Rechnung 7 - Groesse", "12.50", None))

    # ---- Freigabe in der App
    Klient.drehbuch[:] = [APP, WARTET, FERTIG]
    d = auftrag()
    j = senden(d)
    pruef("Freigabe in der App: angenommen", j.zustand == "fertig" and stand(j)["status"] == "ok")
    xml = next(s for s in Klient.gesendet[0].segments if s.header.type == "HKCCS").sepa_pain_message.decode()
    pruef("Genau dieser Auftrag ging an die Bank", all(t in xml for t in (f"<IBAN>{FREMD}</IBAN>", f"<IBAN>{GIRO}</IBAN>", ">12.50<", "Joerg Mueller", "Rechnung 7 - Groesse")) and "HKIPZ" not in str(Klient.gesendet))
    pruef("Einmal eingereicht", sum(s.header.type == "HKCCS" for m in Klient.gesendet for s in m.segments) == 1)
    vorher = len(Klient.gesendet)
    pruef("Dieselbe Kennung noch einmal: kein zweiter Auftrag", senden(d) is j and len(Klient.gesendet) == vorher)
    fints_sync._jobs.clear()
    r = c.post("/api/ueberweisen", headers=H, json=d)
    pruef("Auch nach einem Neustart nicht", r.status_code == 422 and "gibt es schon" in r.json()["detail"] and len(Klient.gesendet) == vorher)
    pruef("Hinweis auf gleichen Auftrag", c.post("/api/ueberweisen/pruefen", headers=H, json=auftrag()).json()["doppelt"]["status"] == "ok")
    pruef("Kein Eintrag angelegt", db.q1("SELECT COUNT(*) n FROM eintraege WHERE quelle='bank'")["n"] == 0)

    # ---- TAN-Eingabe
    Klient.drehbuch[:] = [CODE, "HIRMS:3:2:{HKTAN}+0010::Auftrag entgegengenommen'"]
    j = senden(auftrag(), False)
    bis(j, "code")
    r = c.post("/api/ueberweisen", headers=H, json=auftrag())
    pruef("Währenddessen kein weiterer Auftrag", r.status_code == 422 and "läuft gerade" in r.json()["detail"])
    c.post(f"/api/banken/{bid}/tan", headers=H, json={"tan": "123456"})
    j.join(10)
    pruef("TAN: angenommen", stand(j)["status"] == "ok")
    Klient.drehbuch[:] = [CODE, "HIRMS:3:2:{HKTAN}+9941::TAN ungültig'"]
    j = senden(auftrag(), False)
    bis(j, "code")
    j.tan_eingeben("000")
    j.join(10)
    pruef("Falsche TAN: abgelehnt mit Grund der Bank", stand(j)["status"] == "abgelehnt" and "9941 TAN ungültig" in j.meldung and j.zustand == "fehler")
    pruef("Zugang gilt nicht als gestört", not fints_sync.bank_laden(bid)["meldung"])
    Klient.drehbuch[:] = [CODE]
    j = senden(auftrag(), False)
    bis(j, "code")
    c.post(f"/api/banken/{bid}/tan", headers=H, json={"abbrechen": True})
    j.join(10)
    pruef("Abbruch vor der TAN: nichts überwiesen", stand(j)["status"] == "abgebrochen")

    # ---- Unsicherer Ausgang
    Klient.drehbuch[:] = [APP] + [WARTET] * 400
    j = senden(auftrag(), False)
    bis(j, "app")
    j.abbrechen()
    j.join(10)
    pruef("Abbruch, während die App fragt: unklar, Hinweis auf offene Anfrage", stand(j)["status"] == "unklar" and "lehne sie dort ab" in j.meldung)
    from fints.connection import FinTSConnectionError
    Klient.anmeldungen, vorher = 0, len(Klient.gesendet)
    Klient.drehbuch[:] = [FinTSConnectionError("Read timed out")]
    j = senden(auftrag())
    pruef("Verbindung weg nach dem Absenden: unklar, nie ein zweiter Versuch", stand(j)["status"] == "unklar" and Klient.anmeldungen == 1 and len(Klient.gesendet) == vorher + 1)
    Klient.drehbuch[:], Klient.abmelden = [APP, FERTIG], FinTSConnectionError("weg")
    j = senden(auftrag())
    Klient.abmelden = None
    pruef("Fehler beim Abmelden ändert das Ergebnis nicht", stand(j)["status"] == "ok" and j.zustand == "fertig")
    Klient.drehbuch[:] = ["HIRMS:3:2:{HKCCS}+3905::Hinweis'"]
    pruef("Nur ein Hinweis der Bank ist keine Bestätigung", stand(senden(auftrag()))["status"] == "unklar")
    Klient.drehbuch[:] = ["HIRMS:3:2:{HKCCS}+9210::Limit überschritten'HIRMS:4:2:{HKTAN}+9050::Fehlerhaft'"]
    j = senden(auftrag())
    pruef("Von der Bank abgelehnt", stand(j)["status"] == "abgelehnt" and "Limit überschritten" in j.meldung)
    Klient.drehbuch[:] = ["HIRMS:3:2:{HKCCS}+0020::Auftrag ausgeführt'HIRMS:4:2:{HKTAN}+3076::Keine starke Authentifizierung nötig'"]
    pruef("Ohne Freigabe ausgeführt", stand(senden(auftrag()))["status"] == "ok")

    # ---- Empfängerprüfung
    Klient.vop = True
    Klient.drehbuch[:] = [vop("RVMC", "Joerg Maier"), CODE, "HIRMS:3:2:{HKTAN}+0020::Auftrag ausgeführt'"]
    vorher = len(Klient.gesendet)
    j = senden(auftrag(), False)
    bis(j, "empfaenger")
    pruef("Name ähnlich: Nutzer wird gefragt", "Joerg Maier" in j.tan_text and len(Klient.gesendet) == vorher + 1)
    c.post(f"/api/banken/{bid}/tan", headers=H, json={"empfaenger": True})
    bis(j, "code")
    j.tan_eingeben("1")
    j.join(10)
    pruef("Trotzdem überwiesen", stand(j)["status"] == "ok" and any(s.header.type == "HKVPA" for s in Klient.gesendet[-2].segments))
    Klient.drehbuch[:] = [vop("RVNM")]
    j = senden(auftrag(), False)
    bis(j, "empfaenger")
    pruef("Name passt nicht: deutliche Warnung", "Betrug" in j.tan_text)
    c.post(f"/api/banken/{bid}/tan", headers=H, json={"empfaenger": False})
    j.join(10)
    pruef("Nicht überwiesen", stand(j)["status"] == "abgebrochen" and not Klient.drehbuch)
    Klient.drehbuch[:] = [vop("PDNG").replace("3945", "0010")]
    pruef("Prüfung noch nicht fertig: nie als ausgeführt melden", stand(senden(auftrag()))["status"] == "unklar")
    Klient.vop = False

    # ---- Echtzeit nur, wenn die Bank sie anbietet
    pruef("Echtzeit unbekannt: abgelehnt", c.post("/api/ueberweisen", headers=H, json=auftrag(echtzeit=True)).status_code == 422)
    HIUPD = f"HIUPD:7:6:4+{{}}::280:99999999+{{}}+K1+1+EUR+MUSTER, MAX++Giro++{{}}'"
    upd = SegmentSequence((HIUPD.format(1, GIRO, "HKCCS:1+HKIPZ:1") + HIUPD.format(2, TAGESGELD, "HKSAL:1")).encode())
    ueberweisung.koennen_merken(bid, N(bpd=SegmentSequence(BPD), upd=upd), fints_sync.bank_laden(bid)["konten"])
    kann = ueberweisung.koennen(bid)
    pruef("Rechte je Konto gelesen", kann[GIRO] == {"sepa": True, "echtzeit": True, "inhaber": ["MUSTER, MAX"]} and not kann[TAGESGELD]["sepa"])
    Klient.gesendet.clear()
    Klient.drehbuch[:] = ["HIRMS:3:2:{HKIPZ}+0020::Ausgeführt'"]
    pruef("Echtzeit als eigener Auftrag", stand(senden(auftrag(echtzeit=True)))["status"] == "ok" and Klient.gesendet[0].segments[0].header.type == "HKIPZ")
    pruef("Absender lesbar", "<Nm>MAX MUSTER</Nm>" in Klient.gesendet[0].segments[0].sepa_pain_message.decode())

    # ---- Umbuchen
    kontostand._umsaetze_speichern([("a", f"bank{bid}:{GIRO}", "2026-12-01", -50.0, "EUR", "Max Muster", "Sparplan", "Überweisung", DEPOT),
                                    ("b", f"bank{bid}:{GIRO}", "2026-12-02", -20.0, "EUR", "Anna Beispiel", "Essen", "Überweisung", iban("88888888", 9)),
                                    ("c", f"bank{bid}:{GIRO}", "2026-12-03", -30.0, "EUR", "Strom AG", "Abschlag", "Lastschrift", iban("88888888", 8))])
    db.setze_einstellung("konto_inhaber", json.dumps(["MUSTER, MAX"]))
    d = c.get("/api/ueberweisen", headers=H).json()
    pruef("Nur erlaubte Konten als Quelle, alle als Ziel", [k["iban"] for k in d["quellen"]] == [GIRO] and {GIRO, TAGESGELD, DEPOT} == {k["iban"] for k in d["ziele"]})
    ziel = next(k for k in d["ziele"] if k["iban"] == DEPOT)
    pruef("Eigenes Konto aus früheren Überweisungen", ziel["name"] == "Trade Republic" and ziel["inhaber"] == "Max Muster")
    pruef("Bekannte Empfänger ohne eigene Konten und Lastschriften", [e["name"] for e in d["empfaenger"] if e["iban"] != FREMD] == ["Anna Beispiel"])
    Klient.drehbuch[:] = [APP, FERTIG]
    j = senden(auftrag(art="umbuchung", iban=DEPOT, name="Max Muster", zweck=""))
    pruef("Umbuchung ausgeführt, Konto gemerkt", stand(j)["status"] == "ok" and DEPOT in fints_sync._eigene_ibans() and j.auftrag["zweck"] == "Umbuchung")
    u = {"konto": GIRO, "betrag_konto": -12.5, "gegenpartei": "Irgendwer", "zweck": "", "buchungstext": "", "iban_gegen": DEPOT}
    pruef("Der Umsatz dazu zählt nicht als Ausgabe", fints_sync._art(u, fints_sync._eigene_ibans(), []) == "umbuchung")
    pruef("Eigenes Konto mit falscher IBAN abgelehnt", c.post("/api/ueberweisen/konten", headers=H, json={"iban": "DE1", "name": "x"}).status_code == 422)
    c.delete(f"/api/ueberweisen/konten/{DEPOT}", headers=H)
    pruef("Eigenes Konto entfernt", not ueberweisung.eigene_konten())

    # ---- Protokoll und Diagnose
    db.setze_einstellung("eigene_konten", json.dumps([{"iban": DEPOT, "name": "Geheimkonto", "inhaber": "Max Muster"}]))
    text = json.dumps(diagnose.erstellen(), ensure_ascii=False, default=str)
    pruef("Empfänger und Aufträge stehen nicht in der Diagnose", not any(t in text for t in ("Joerg Mueller", "Geheimkonto", FREMD, "MUSTER, MAX")))
    db.x("UPDATE ueberweisungen SET status='laeuft' WHERE id=1")
    ueberweisung.schema_anlegen()
    pruef("Neustart mitten im Auftrag: unklar", db.q1("SELECT status FROM ueberweisungen WHERE id=1")["status"] == "unklar")
print("Alle Überweisungs-Tests bestanden")
