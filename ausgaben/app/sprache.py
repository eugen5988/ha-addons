"""Spracheingabe über Home Assistant: Die App nimmt auf (16 kHz, 16 Bit, mono, rohes PCM), HA wandelt mit seiner
Spracherkennung (Entität stt.*, z. B. Whisper-Add-on oder HA Cloud) in Text um. Ton wird nicht gespeichert.

Nötig, weil die Spracherkennung des iPhones in Home-Bildschirm-Apps nach der ersten Aufnahme taub bleibt (WebKit 321436).
"""
import logging
import os
import re
import time

import httpx

log = logging.getLogger("ausgaben.sprache")
CORE = os.environ.get("AUSGABEN_CORE", "http://supervisor/core/api")
MAX_BYTES = 16000 * 2 * 20  # 20 Sekunden
_merker = {"zeit": 0.0, "wert": None}


def _core(methode, pfad, inhalt=None, kopf=None, frist=10):
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        raise RuntimeError("Keine Verbindung zu Home Assistant (nur im Add-on verfügbar)")
    r = httpx.request(methode, f"{CORE}/{pfad}", content=inhalt, timeout=frist,
                      headers={"Authorization": f"Bearer {token}", **(kopf or {})})
    r.raise_for_status()
    return r.json()


def erkennung(neu=False):
    """{"entitaet", "name", "sprache"} der ersten Spracherkennung mit Deutsch, sonst None. 60 s gemerkt."""
    if not neu and time.monotonic() - _merker["zeit"] < 60 and _merker["zeit"]:
        return _merker["wert"]
    wert = None
    for z in _core("GET", "states"):
        eid = z.get("entity_id", "")
        if not re.fullmatch(r"stt\.[a-z0-9_]+", eid) or z.get("state") == "unavailable":
            continue
        try:
            sprachen = _core("GET", f"stt/{eid}").get("languages") or []
        except Exception as e:  # noqa: BLE001 - nächste Erkennung probieren
            log.info("Spracherkennung %s: %s", eid, e)
            continue
        deutsch = sorted((s for s in sprachen if re.split(r"[-_]", s.lower())[0] == "de"),
                         key=lambda s: s.lower().replace("_", "-") not in ("de-de", "de"))
        if deutsch:
            wert = {"entitaet": eid, "name": (z.get("attributes") or {}).get("friendly_name") or eid, "sprache": deutsch[0]}
            break
    _merker.update(zeit=time.monotonic(), wert=wert)
    return wert


def umwandeln(pcm):
    e = erkennung()
    if not e:
        raise LookupError("In Home Assistant ist keine Spracherkennung mit Deutsch eingerichtet")
    r = _core("POST", f"stt/{e['entitaet']}", inhalt=pcm, frist=45, kopf={
        "Content-Type": "audio/wav",
        "X-Speech-Content": "format=wav; codec=pcm; sample_rate=16000; bit_rate=16; channel=1; language=" + e["sprache"]})
    if r.get("result") != "success":
        return ""
    return (r.get("text") or "").strip()
