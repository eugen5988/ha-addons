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
from fints.client import FinTS3PinTanClient, NeedTANResponse  # noqa: E402
from fints.message import FinTSCustomerMessage, FinTSInstituteMessage  # noqa: E402
from fints.types import SegmentSequence  # noqa: E402
from app import db, diagnose, fints_sync, fints_zahlung, kontostand, ueberweisung  # noqa: E402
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
    NeedTANResponse = NeedTANResponse
    gesendet, drehbuch, vop, abmelden, anmeldungen, bpd_bytes = [], [], False, None, 0, BPD

    def __init__(self, *a, **k):  # ohne Verbindung
        Klient.anmeldungen += 1
        self.bpd, self.upd = SegmentSequence(Klient.bpd_bytes + (VOPS if Klient.vop else b"")), SegmentSequence(b"")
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


def hivpp(ergebnis="", name="", vop_id="vop1", nachfrage="", bericht=""):
    """HIVPP: VOP-ID, gültig bis, Polling-ID, Berichtsformat, Bericht, Ergebnis, Hinweis, Wartezeit"""
    b = lambda t: f"@{len(t)}@{t}" if t else ""  # noqa: E731
    return f"HIVPP:5:1:{{HKVPP}}+{b(vop_id)}++{b(nachfrage)}++{b(bericht)}+{FREMD if ergebnis else ''}::{name}::{ergebnis}++{'1' if nachfrage else ''}'"


def vop(ergebnis, name="", **k):
    return "HIRMS:3:2:{HKVPP}+3090::Ergebnis des Namensabgleichs prüfen'HIRMS:4:2:{HKTAN}+3945::Freigabe ohne VOP-Bestätigung nicht möglich'" + hivpp(ergebnis, name, **k)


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
    typen = lambda ab: [[s.header.type for s in m.segments] for m in Klient.gesendet[ab:]]  # noqa: E731
    fints_zahlung.time = N(monotonic=time.monotonic, sleep=lambda s: None)  # nicht wirklich warten

    Klient.drehbuch[:] = ["HIRMS:3:2:{HKVPP}+0020::Namensabgleich ausgeführt'HIRMS:4:2:{HKTAN}+3945::Freigabe ohne VOP-Bestätigung nicht möglich'" + hivpp("RCVC"), APP, FERTIG]
    vorher = len(Klient.gesendet)
    pruef("Name passt, Bank will Bestätigung: ohne Rückfrage bestätigt", stand(senden(auftrag()))["status"] == "ok" and
          typen(vorher) == [["HKVPP", "HKCCS", "HKTAN"], ["HKVPA", "HKCCS", "HKTAN"], ["HKTAN"]])
    # wie comdirect: kein Ergebnis in HIVPP, nur Codes; Umbuchung ohne Freigabe
    Klient.drehbuch[:] = ["HIRMS:3:2:{HKVPP}+0020::Ausgeführt+3091::VOP-Ausführungsauftrag nicht benötigt'HIRMS:4:2:{HKTAN}+3076::Keine starke Authentifizierung nötig'" + hivpp(vop_id="")]
    vorher = len(Klient.gesendet)
    pruef("comdirect: passt, keine Freigabe nötig, einmal gesendet", stand(senden(auftrag()))["status"] == "ok" and typen(vorher) == [["HKVPP", "HKCCS", "HKTAN"]])
    Klient.drehbuch[:] = ["HIRMS:3:2:{HKVPP}+3091::VOP-Ausführungsauftrag nicht benötigt'HIRMS:4:2:{HKTAN}+0030::Auftrag empfangen'HITAN:6:7:{HKTAN}+4++ref1+TAN eingeben'" + hivpp("RCVC"), "HIRMS:3:2:3+0020::Ausgeführt'"]
    vorher = len(Klient.gesendet)
    j = senden(auftrag(), False)
    bis(j, "code")
    j.tan_eingeben("1")
    j.join(10)
    pruef("comdirect: passt, mit TAN, keine Bestätigung dabei", stand(j)["status"] == "ok" and typen(vorher) == [["HKVPP", "HKCCS", "HKTAN"], ["HKTAN"]])
    # wie Commerzbank: Ergebnis nur im Prüfbericht
    bericht = ("<Document><CstmrPmtStsRpt><OrgnlPmtInfAndSts><TxInfAndSts><TxSts>RVMC</TxSts><OrgnlTxRef><Cdtr><Pty><Nm>Joerg Maier &amp; Co</Nm></Pty></Cdtr>"
               "</OrgnlTxRef></TxInfAndSts></OrgnlPmtInfAndSts></CstmrPmtStsRpt></Document>")
    Klient.drehbuch[:] = [vop("", bericht=bericht), CODE, "HIRMS:3:2:{HKTAN}+0020::Ausgeführt'"]
    j = senden(auftrag(), False)
    bis(j, "empfaenger")
    pruef("Ergebnis nur im Prüfbericht: Name daraus", "Joerg Maier & Co" in j.tan_text)
    j.empfaenger_antwort(True)
    bis(j, "code")
    j.tan_eingeben("1")
    j.join(10)
    pruef("… bestätigt und ausgeführt", stand(j)["status"] == "ok")
    # wie Volksbanken: Ergebnis erst auf Nachfrage
    laeuft = "HIRMS:3:2:{HKVPP}+3040::Es liegen weitere Informationen vor:punkt1'HIRMS:4:2:{HKTAN}+3905::Keine Challenge'" + hivpp(vop_id="", nachfrage="poll1")
    Klient.drehbuch[:] = [laeuft, "HIRMS:3:2:{HKVPP}+3040::Weitere Informationen:punkt2'" + hivpp(vop_id="", nachfrage="poll1"), "HIRMS:3:2:{HKVPP}+0025::Keine Abweichung'" + hivpp("RCVC"), APP, FERTIG]
    vorher = len(Klient.gesendet)
    pruef("Nachfragen, bis das Ergebnis da ist", stand(senden(auftrag()))["status"] == "ok" and
          typen(vorher) == [["HKVPP", "HKCCS", "HKTAN"], ["HKVPP"], ["HKVPP"], ["HKVPA", "HKCCS", "HKTAN"], ["HKTAN"]])
    n = Klient.gesendet[vorher + 2].segments[0]
    pruef("… mit Kennung und Aufsetzpunkt", (n.polling_id, n.aufsetzpunkt) == (b"poll1", "punkt2"))
    fints_zahlung.PRUEFDAUER = 0
    Klient.drehbuch[:] = [laeuft]
    pruef("Prüfung wird nicht fertig: nichts überwiesen", stand(senden(auftrag()))["status"] == "abgelehnt" and "nicht fertig" in fints_sync.job(bid).meldung)
    fints_zahlung.PRUEFDAUER = 60
    Klient.drehbuch[:] = ["HIRMS:3:2:{HKVPP}+0020::Namensabgleich ausgeführt'" + hivpp("RCVC")]
    pruef("Code nur zur Prüfung ist keine Bestätigung des Auftrags", stand(senden(auftrag()))["status"] == "unklar")
    Klient.drehbuch[:] = ["HIRMG:2:2+9050::Die Nachricht enthaelt Fehler.'HIRMS:3:2:{HKCCS}+9110::Technischer Fehler'"]
    pruef("Ganze Nachricht abgelehnt", stand(senden(auftrag()))["status"] == "abgelehnt" and "9110 Technischer Fehler" in fints_sync.job(bid).meldung)
    Klient.vop = False
    Klient.drehbuch[:] = [APP, "HIRMG:2:2+9800::Dialog abgebrochen'HIRMS:3:2:{HKTAN}+9010::Fehler'HITAN:4:7:{HKTAN}+S++ref1'"]
    pruef("Allgemeiner Fehler nach der Freigabe: unklar", stand(senden(auftrag()))["status"] == "unklar" and "9800" in fints_sync.job(bid).meldung)

    # ---- SEPA-Format: was die Bank für den Auftrag nennt, geht der allgemeinen Liste vor
    def sende_mit(bpd, **k):
        Klient.bpd_bytes, vorher = bpd, len(Klient.gesendet)
        Klient.drehbuch[:] = ["HIRMS:3:2:3+0020::Ausgeführt'"]
        j = senden(auftrag(**k))
        Klient.bpd_bytes = BPD
        return j, Klient.gesendet[vorher:]
    DE = PAIN.replace("001.001.09", "001.003.03")
    j, m = sende_mit(BPD.replace(b"HICCSS:10:1:4+1+1+1'", f"HICCSS:10:1:4+1+1+1+{DE}'".encode()))
    s = next(x for x in m[0].segments if x.header.type == "HKCCS")
    xml = s.sepa_pain_message.decode()
    pruef("comdirect: deutsches Format pain.001.003.03", stand(j)["status"] == "ok" and s.sepa_descriptor.endswith("xsd:pain.001.003.03") and
          'xmlns="urn:iso:std:iso:20022:tech:xsd:pain.001.003.03"' in xml and "<BIC>TESTDEFFXXX</BIC>" in xml and "<ReqdExctnDt>1999-01-01</ReqdExctnDt>" in xml and "001.001" not in xml)
    j, m = sende_mit(BPD)
    s = next(x for x in m[0].segments if x.header.type == "HKCCS")
    pruef("Sonst das aktuelle Format der Liste", s.sepa_descriptor.endswith("pain.001.001.09") and "<BICFI>" in s.sepa_pain_message.decode())
    j, m = sende_mit(BPD.replace(b"HICCSS:10:1:4+1+1+1'", f"HICCSS:10:1:4+1+1+1+{DE.replace('003.03', '002.02')}'".encode()))
    pruef("Unbekanntes Format: nichts gesendet", stand(j)["status"] == "abgebrochen" and not m)
    j, m = sende_mit(BPD.replace(b"HICCSS", b"HICDBS"))
    pruef("Bank ohne Überweisungen: nichts gesendet", stand(j)["status"] == "abgebrochen" and not m)

    # ---- Echtzeit nur, wenn die Bank sie anbietet
    pruef("Echtzeit unbekannt: wählbar", c.get("/api/ueberweisen", headers=H).json()["quellen"][0]["echtzeit"] is None)
    j, m = sende_mit(BPD.replace(b"HIIPZS", b"HIDSES"), echtzeit=True)
    pruef("Bank ohne Echtzeit: nichts gesendet, auch nicht normal", stand(j)["status"] == "abgebrochen" and not m)
    HIUPD = f"HIUPD:7:6:4+{{}}::280:99999999+{{}}+K1+1+EUR+MUSTER, MAX++Giro++{{}}'"
    upd = SegmentSequence((HIUPD.format(1, GIRO, "HKCCS:1+HKIPZ:1") + HIUPD.format(2, TAGESGELD, "HKSAL:1")).encode())
    ueberweisung.koennen_merken(bid, N(bpd=SegmentSequence(BPD), upd=upd), fints_sync.bank_laden(bid)["konten"])
    kann = ueberweisung.koennen(bid)
    pruef("Rechte je Konto gelesen", kann[GIRO] == {"fassung": 2, "sepa": True, "intern": False, "echtzeit": True, "inhaber": ["MUSTER, MAX"]} and not kann[TAGESGELD]["sepa"])
    Klient.gesendet.clear()
    Klient.drehbuch[:] = ["HIRMS:3:2:{HKIPZ}+0020::Ausgeführt'"]
    pruef("Echtzeit als eigener Auftrag", stand(senden(auftrag(echtzeit=True)))["status"] == "ok" and Klient.gesendet[0].segments[0].header.type == "HKIPZ")
    pruef("Echtzeit gekennzeichnet", "<LclInstrm><Cd>INST</Cd></LclInstrm>" in Klient.gesendet[0].segments[0].sepa_pain_message.decode())
    pruef("Absender lesbar", "<Nm>MAX MUSTER</Nm>" in Klient.gesendet[0].segments[0].sepa_pain_message.decode())

    # ---- Umbuchen
    kontostand._umsaetze_speichern([("a", f"bank{bid}:{GIRO}", "2026-12-01", -50.0, "EUR", "Max Muster", "Sparplan", "Überweisung", DEPOT),
                                    ("b", f"bank{bid}:{GIRO}", "2026-12-02", -20.0, "EUR", "Anna Beispiel", "Essen", "Überweisung", iban("88888888", 9)),
                                    ("c", f"bank{bid}:{GIRO}", "2026-12-03", -30.0, "EUR", "Strom AG", "Abschlag", "Lastschrift", iban("88888888", 8))])
    db.setze_einstellung("konto_inhaber", json.dumps(["MUSTER, MAX"]))
    d = c.get("/api/ueberweisen", headers=H).json()
    pruef("Nicht erlaubtes Konto wird genannt statt verschwiegen", [k["iban"] for k in d["gesperrt"]] == [TAGESGELD])
    pruef("Nur erlaubte Konten als Quelle, alle als Ziel", [k["iban"] for k in d["quellen"]] == [GIRO] and {GIRO, TAGESGELD, DEPOT} == {k["iban"] for k in d["ziele"]})
    ziel = next(k for k in d["ziele"] if k["iban"] == DEPOT)
    pruef("Eigenes Konto aus früheren Überweisungen", ziel["name"] == "Trade Republic" and ziel["inhaber"] == "Max Muster")
    db.x("INSERT INTO konten (name, typ) VALUES ('TR-Test', 'auto_tr')") if not db.q1("SELECT 1 FROM konten WHERE typ='auto_tr'") else None
    pruef("Trade Republic nicht verbunden: kein Guthaben", ziel["betrag"] is None)
    db.setze_einstellung("tr_telefon", "+490000")
    kontostand.merken("tr", "Trade Republic", 321.5)
    ziel = next(k for k in c.get("/api/ueberweisen", headers=H).json()["ziele"] if k["iban"] == DEPOT)
    pruef("Guthaben bei Trade Republic steht dabei", (ziel["betrag"], ziel["waehrung"]) == (321.5, "EUR"))
    db.setze_einstellung("tr_telefon", None)
    pruef("Bekannte Empfänger ohne eigene Konten und Lastschriften", [e["name"] for e in d["empfaenger"] if e["iban"] != FREMD] == ["Anna Beispiel"])
    Klient.drehbuch[:] = [APP, FERTIG]
    j = senden(auftrag(art="umbuchung", iban=DEPOT, name="Max Muster", zweck=""))
    pruef("Umbuchung ausgeführt, Konto gemerkt", stand(j)["status"] == "ok" and DEPOT in fints_sync._eigene_ibans() and j.auftrag["zweck"] == "Umbuchung")
    u = {"konto": GIRO, "betrag_konto": -12.5, "gegenpartei": "Irgendwer", "zweck": "", "buchungstext": "", "iban_gegen": DEPOT}
    pruef("Der Umsatz dazu zählt nicht als Ausgabe", fints_sync._art(u, fints_sync._eigene_ibans(), []) == "umbuchung")
    pruef("Eigenes Konto mit falscher IBAN abgelehnt", c.post("/api/ueberweisen/konten", headers=H, json={"iban": "DE1", "name": "x"}).status_code == 422)
    c.delete(f"/api/ueberweisen/konten/{DEPOT}", headers=H)
    pruef("Eigenes Konto entfernt", not ueberweisung.eigene_konten())

    # Tagesgeld, das nur Umbuchungen auf eigene Konten derselben Bank darf
    cum = BPD + b"HICUMS:15:1:4+1+1+1'"
    upd = SegmentSequence((HIUPD.format(1, GIRO, "HKCCS:1") + HIUPD.format(2, TAGESGELD, "HKCUM:1+HKSAL:1")).encode())
    ueberweisung.koennen_merken(bid, N(bpd=SegmentSequence(cum), upd=upd), fints_sync.bank_laden(bid)["konten"])
    r = c.post("/api/ueberweisen", headers=H, json=auftrag(von=TAGESGELD))
    pruef("Tagesgeld: nicht an Fremde", r.status_code == 422 and "nur Umbuchungen" in r.json()["detail"])
    j, m = sende_mit(cum, art="umbuchung", von=TAGESGELD, iban=GIRO, name="Max Muster")
    pruef("Tagesgeld aufs Girokonto als interne Umbuchung", stand(j)["status"] == "ok" and m[0].segments[0].header.type == "HKCUM")

    # ---- Mehrere Unterkonten unter einer Kontonummer (comdirect): Die Karte nimmt dem Girokonto nicht die Rechte
    def rechte(konten, *angaben, usage="0"):
        """angaben: (Nummer, Unterkonto, IBAN, Vorgänge)"""
        roh = "".join(f"HIUPD:{n}:6:4+{nr}:{unter}:280:99999999+{i}+K1+1+EUR+MUSTER, MAX++Konto++{v}'" for n, (nr, unter, i, v) in enumerate(angaben, 5))
        upa = SegmentSequence(f"HIUPA:4:4:4+K1+1+{usage}'".encode()).segments[0]
        ueberweisung.koennen_merken(bid, N(bpd=SegmentSequence(cum), upd=SegmentSequence(roh.encode()), upa=upa), konten)
        return {s: (v["sepa"], v["intern"], v["echtzeit"]) for s, v in ueberweisung.koennen(bid).items()}
    kto = lambda i, nr, unter: {"schluessel": i, "iban": i, "accountnumber": nr, "subaccount": unter}
    zwei = [kto(TAGESGELD, "123456700", "Tagesgeld PLUS-Konto"), kto(GIRO, "123456700", "Girokonto")]
    alles, karte = "HKCCS:1+HKIPZ:1+HKSAL:1", "HKSAL:1+HKKAZ:1"
    pruef("Karte unter derselben Nummer, ohne IBAN", rechte(zwei, ("123456700", "Girokonto", "", alles), ("123456700", "Tagesgeld PLUS-Konto", "", "HKCUM:1"),
          ("123456700", "Visa-Karte", "", karte)) == {GIRO: (True, False, True), TAGESGELD: (False, True, False)})
    pruef("Karte unter derselben IBAN", rechte(zwei, ("123456700", "Girokonto", GIRO, alles), ("123456700", "Visa-Karte", GIRO, karte)) == {GIRO: (True, False, True)})
    pruef("Fremde IBAN zählt trotz gleicher Nummer nicht", rechte(zwei[1:], ("123456700", "Girokonto", GIRO, karte), ("123456700", "Zweitkonto", iban("20041111", 9), alles)) == {GIRO: (False, False, False)})
    pruef("Bank führt nicht alles auf: nicht sperren", rechte(zwei[1:], ("123456700", "Girokonto", GIRO, karte), usage="1") == {GIRO: (True, False, True)})
    pruef("Nur Umbuchung genannt: dabei bleibt es", rechte(zwei[1:], ("123456700", "Girokonto", GIRO, "HKCUM:1"), usage="1") == {GIRO: (False, True, False)})
    db.setze_einstellung(f"fints_koennen_{bid}", json.dumps({GIRO: {"sepa": False, "intern": False, "echtzeit": False, "inhaber": []}}))
    pruef("Echtzeit ohne Aussage der Bank bleibt offen", rechte(zwei[1:], ("123456700", "Girokonto", GIRO, "HKCCS:1"), usage="1") == {GIRO: (True, False, None)})
    rechte(zwei[1:], ("123456700", "Girokonto", GIRO, "HKCCS:1"))
    pruef("Echtzeit gesperrt: abgelehnt", c.post("/api/ueberweisen", headers=H, json=auftrag(echtzeit=True)).status_code == 422)
    db.setze_einstellung(f"fints_koennen_{bid}", json.dumps({GIRO: {"sepa": False, "intern": False, "echtzeit": False, "inhaber": []}}))
    pruef("Falsch gelesene Rechte bis 1.83.1 gelten nicht mehr", GIRO in {k["iban"] for k in c.get("/api/ueberweisen", headers=H).json()["quellen"]})

    # ---- Protokoll und Diagnose
    db.setze_einstellung("eigene_konten", json.dumps([{"iban": DEPOT, "name": "Geheimkonto", "inhaber": "Max Muster"}]))
    text = json.dumps(diagnose.erstellen(), ensure_ascii=False, default=str)
    pruef("Empfänger und Aufträge stehen nicht in der Diagnose", not any(t in text for t in ("Joerg Mueller", "Geheimkonto", FREMD, "MUSTER, MAX")))
    db.x("UPDATE ueberweisungen SET status='laeuft' WHERE id=1")
    ueberweisung.schema_anlegen()
    pruef("Neustart mitten im Auftrag: unklar", db.q1("SELECT status FROM ueberweisungen WHERE id=1")["status"] == "unklar")
print("Alle Überweisungs-Tests bestanden")
