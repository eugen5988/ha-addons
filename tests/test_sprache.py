"""Spracheingabe über Home Assistant: passende stt-Entität finden, Aufnahme weiterreichen, Fehlerfälle. HA nachgebaut."""
import json
import os
import sys
import tempfile

T = tempfile.mkdtemp(prefix="ausgaben_test_")
json.dump({"ki_aktiv": False, "pytr_verzeichnis": T, "zugriffs_token": "test"}, open(T + "/opt.json", "w"))
os.environ.update(AUSGABEN_DB=T + "/t.db", AUSGABEN_OPTIONEN=T + "/opt.json", AUSGABEN_TLS=T + "/tls")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ausgaben"))
from fastapi.testclient import TestClient  # noqa: E402
from app import sprache  # noqa: E402
from app.main import app  # noqa: E402


def pruef(name, bed):
    print(("OK   " if bed else "FEHL ") + name)
    assert bed, name


STT = {"stt.kaputt": None, "stt.englisch": ["en"], "stt.faster_whisper": ["de", "en"]}
ANFRAGEN = []


def core(methode, pfad, inhalt=None, kopf=None, frist=10):
    if pfad == "states":
        return [{"entity_id": "light.a", "state": "on"}] + [{"entity_id": e, "state": "unknown", "attributes": {}} for e in STT]
    eid = pfad.split("/")[1]
    if methode == "GET":
        if STT[eid] is None:
            raise RuntimeError("500")
        return {"languages": STT[eid]}
    ANFRAGEN.append((eid, inhalt, kopf))
    return {"text": " Fleischerei 12 Euro 50. ", "result": "success"}


sprache._core = core
TON = b"\x01\x00" * 16000

with TestClient(app) as c:
    H = {"X-Ausgaben-Token": "test"}
    e = c.get("/api/sprache?neu=1", headers=H).json()["erkennung"]
    pruef("Deutsche Erkennung gefunden, kaputte übersprungen", e["entitaet"] == "stt.faster_whisper" and e["sprache"] == "de")
    r = c.post("/api/sprache", headers=H, content=TON)
    pruef("Text zurück", r.json() == {"text": "Fleischerei 12 Euro 50."})
    pruef("Ton unverändert mit Kopfzeile weitergereicht", ANFRAGEN[0][1] == TON and "language=de" in ANFRAGEN[0][2]["X-Speech-Content"])
    pruef("Zu kurz abgelehnt", c.post("/api/sprache", headers=H, content=b"12").status_code == 422)
    pruef("Zu lang abgelehnt", c.post("/api/sprache", headers=H, content=b"\0" * (sprache.MAX_BYTES + 2)).status_code == 413)
    pruef("Ohne Token kein Zugriff", c.post("/api/sprache", content=TON).status_code in (401, 403))
    STT.clear()
    pruef("Keine Erkennung eingerichtet", c.get("/api/sprache?neu=1", headers=H).json()["erkennung"] is None)
    pruef("Dann klare Meldung", c.post("/api/sprache", headers=H, content=TON).status_code == 409)

print("Alle Sprach-Tests bestanden")
