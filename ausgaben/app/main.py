"""Ausgaben - Webserver (Ingress in Home Assistant + optional direkter Port fuer die iPhone-Web-App)."""
import asyncio
import gzip
import hmac
import json
import logging
import os
import re
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta

import uvicorn
from fastapi import Body, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import aktualisierung, anteile, auswertung, beleg, bondora, db, diagnose, tls, export, fints_sync, kategorisierung, ki_nutzung, kontostand, logos, monatsbericht, next_import, sprache, tr_sync, ueberweisung, umbuchung, waehrung
from .einstellungen import optionen

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("ausgaben")
diagnose.protokoll_einrichten()  # letzte Protokollzeilen für die Diagnose-Datei
STATIC = os.path.join(os.path.dirname(__file__), "static")
INGRESS_IP = "172.30.32.2"
_sensor_flag = asyncio.Event()
_loop = None


def sensoren_aktualisieren():
    """Aus Request-Handlern aufrufen (auch aus Worker-Threads): Sensoren zeitnah neu senden."""
    if _loop is not None:
        _loop.call_soon_threadsafe(_sensor_flag.set)


# ---------------------------------------------------------------- Hintergrund

async def _tr_schleife():
    await asyncio.sleep(20)
    while True:
        try:
            neue = await asyncio.to_thread(tr_sync.synchronisiere)
            for i in neue:
                e = db.q1(auswertung.BASIS_SELECT + "WHERE e.id=?", (i,))
                await asyncio.to_thread(auswertung.ereignis_neue_ausgabe, e)
            if neue:
                sensoren_aktualisieren()
        except Exception:  # noqa: BLE001
            log.exception("TR-Schleife")
        await asyncio.sleep(tr_sync.intervall() * 60)


async def _sensor_schleife():
    while True:
        try:
            await asyncio.to_thread(anteile.neue_anwenden)
            if anteile.ha_regeln():
                await asyncio.to_thread(anteile.ha_lesen_und_merken)
            await asyncio.to_thread(auswertung.sensoren_senden)
            await asyncio.to_thread(waehrung.offene_kurse_nachholen)
            await asyncio.to_thread(monatsbericht.faellig_senden)
        except Exception:  # noqa: BLE001
            log.exception("Sensor-Schleife")
        _sensor_flag.clear()
        try:
            await asyncio.wait_for(_sensor_flag.wait(), 300)
            await asyncio.sleep(2)  # kurz sammeln
        except asyncio.TimeoutError:
            pass


def _nach_bankabruf(ids):
    """Wird aus dem Bank-Thread aufgerufen: Ereignisse senden, Sensoren auffrischen."""
    for i in ids:
        e = db.q1(auswertung.BASIS_SELECT + "WHERE e.id=?", (i,))
        if e:
            auswertung.ereignis_neue_ausgabe(e)
    sensoren_aktualisieren()


async def _bank_schleife():
    await asyncio.sleep(60)
    while True:
        try:
            for bank_id in await asyncio.to_thread(fints_sync.faellige_abrufe):
                log.info("Taeglicher Bankabruf fuer Bank %s", bank_id)
                fints_sync.job_starten(bank_id, "abruf")
        except Exception:  # noqa: BLE001
            log.exception("Bank-Schleife")
        try:
            if await asyncio.to_thread(bondora.faellig):
                await asyncio.to_thread(bondora.abrufen)
        except Exception:  # noqa: BLE001
            log.exception("Bondora-Abruf")
        await asyncio.sleep(60)


async def _update_schleife():
    """Alle 6 Stunden bei Home Assistant nachsehen, ob es eine neue Add-on-Version gibt; nach einer Neuinstallation öfter,
    bis Home Assistant das Add-on kennt."""
    await asyncio.sleep(90)
    while True:
        try:
            await asyncio.to_thread(aktualisierung.pruefen, False)
        except Exception:  # noqa: BLE001
            log.exception("Update-Schleife")
        await asyncio.sleep(6 * 3600 if aktualisierung.stand["entitaet"] else 20 * 60)


@asynccontextmanager
async def lebenszyklus(_app):
    global _loop
    _loop = asyncio.get_running_loop()
    db.verbindung()
    fints_sync.schema_anlegen()
    kontostand.schema_anlegen()
    ki_nutzung.schema_anlegen()
    logos.schema_anlegen()
    ueberweisung.schema_anlegen()
    umbuchung.bestand_bereinigen()
    kategorisierung.paypal_bestand()
    logos.im_hintergrund()
    fints_sync.nach_abruf = _nach_bankabruf
    tr_sync.nach_abruf = _nach_bankabruf
    tr_sync.migrieren()
    anteile.neue_anwenden()
    aufgaben = [asyncio.create_task(_tr_schleife()), asyncio.create_task(_sensor_schleife()),
                asyncio.create_task(_bank_schleife()), asyncio.create_task(_update_schleife())]
    yield
    for a in aufgaben:
        a.cancel()


app = FastAPI(title="Ausgaben", lifespan=lebenszyklus, docs_url=None, redoc_url=None)


@app.middleware("http")
async def zugriff(request: Request, call_next):
    pfad = request.url.path
    offen = not pfad.startswith("/api/") or pfad == "/api/auth"
    ingress = request.client and request.client.host == INGRESS_IP
    if not ingress and request.url.hostname:
        tls.adresse_lernen(request.url.hostname)
    if not offen and not ingress:
        token = optionen().get("zugriffs_token") or ""
        mitgegeben = request.headers.get("x-ausgaben-token") or request.cookies.get("ausgaben_token") or ""
        if not token or not hmac.compare_digest(token, mitgegeben):
            return JSONResponse({"detail": "token"}, status_code=401)
    return await call_next(request)


@app.post("/api/auth")
def auth(daten: dict = Body(...)):
    token = optionen().get("zugriffs_token") or ""
    if not token or not hmac.compare_digest(token, str(daten.get("token", ""))):
        raise HTTPException(401, "Token falsch")
    antwort = JSONResponse({"ok": True})
    antwort.set_cookie("ausgaben_token", token, max_age=3600 * 24 * 365, httponly=True, samesite="strict")
    return antwort


# ---------------------------------------------------------------- Meta & Status

# Layout → (Einstellung mit der Farbe dieses Layouts, Farbe ohne eigene Wahl)
LAYOUTS = {"klassisch": ("design", "salbei"), "ios": ("design_ios", "system")}


def darstellung():
    """Layout, Farbe und Startseite. Jedes Layout merkt sich seine Farbe; „design“ ist die des gewählten Layouts."""
    layout = db.einstellung("layout", "klassisch")
    if layout not in LAYOUTS:
        layout = "klassisch"
    farben = {name: db.einstellung(schluessel, standard) for name, (schluessel, standard) in LAYOUTS.items()}
    return {"layout": layout, "design": farben[layout], "farben": farben, "modus": db.einstellung("design_modus", "auto"),
            "startseite": db.einstellung("startseite", "uebersicht")}


def kategorien_sortiert():
    """Kategorien in Anzeige-Reihenfolge. Einstellung kat_auto: „12m“ (Standard) bzw. „alle“ = laufend nach Anzahl der
    Einträge, „aus“ = eigene Reihenfolge (kategorien.sortierung, entscheidet sonst nur bei Gleichstand)."""
    kats = db.q("SELECT k.*, (SELECT COUNT(*) FROM eintraege e WHERE e.kategorie_id=k.id) anzahl "
                "FROM kategorien k ORDER BY archiviert, sortierung, name")
    art = db.einstellung("kat_auto") or "12m"
    if art == "aus":
        return kats
    seit = (date.today() - timedelta(days=365)).isoformat() if art == "12m" else "0000"
    n = {r["kategorie_id"]: r["n"] for r in db.q(
        "SELECT kategorie_id, COUNT(*) n FROM eintraege WHERE datum >= ? AND kategorie_id IS NOT NULL GROUP BY kategorie_id", (seit,))}
    return sorted(kats, key=lambda k: (k["archiviert"], k["einnahme"], -n.get(k["id"], 0)))


@app.get("/api/meta")
def meta():
    opt = optionen()
    return {
        "kategorien": kategorien_sortiert(),
        "kat_auto": db.einstellung("kat_auto") or "12m",
        "konten": db.q("SELECT * FROM konten ORDER BY archiviert, id"),
        "waehrungen": waehrung.WAEHRUNGEN,
        "kennzahlen": auswertung.kennzahlen(),
        "ki": {"aktiv": bool(opt.get("ki_aktiv") and opt.get("anthropic_api_key")),
               "modell": opt.get("claude_modell"), "letzter_fehler": db.einstellung("ki_letzter_fehler", ""),
               "kosten_monat_eur": ki_nutzung.monat_eur()},
        "tr": tr_sync.konfig(),
        "einstellungen": {"mehrdeutig": kategorisierung.mehrdeutige_muster(), "wohnort": db.einstellung("ki_wohnort") or "",
                          "wk_fix": json.loads(db.einstellung("wk_fix") or "null"),
                          "wk_ignoriert": json.loads(db.einstellung("wk_ignoriert") or "null"),
                          "paypal_me": db.einstellung("paypal_me") or "",
                          "bargeld_ignorieren": kategorisierung.bargeld_ignorieren(),
                          "einnahmen_erfassen": kategorisierung.einnahmen_erfassen(),
                          "einnahmen_uebersicht": db.einstellung("einnahmen_uebersicht") != "0",
                          "einnahmen_eintraege": db.einstellung("einnahmen_eintraege") != "0"},
        "anzahl_gesamt": db.q1("SELECT COUNT(*) n FROM eintraege")["n"],
        "version": addon_version(),
        "update": {"verfuegbar": aktualisierung.stand["verfuegbar"], "neueste": aktualisierung.stand["neueste"]},
        "darstellung": darstellung(),
        "kontostand": kontostand.zusammenfassung(),
        "banken": {"anzahl": db.q1("SELECT COUNT(*) n FROM banken")["n"],
                   "offen_nachholen": db.q1("SELECT COUNT(*) n FROM bank_nachholen WHERE status='offen'")["n"],
                   "fehler": [r["name"] for r in db.q("SELECT name FROM banken WHERE meldung<>'' AND aktiv=1")]},
    }


@app.get("/api/ping")
def ping():
    """Verbindungstest der Web-App (am Service Worker vorbei, nie aus dem Cache)."""
    return JSONResponse({"ok": True, "version": addon_version(), "fassung": _app_version()}, headers={"Cache-Control": "no-store"})


@app.get("/api/kennzahlen")
def kennzahlen():
    return auswertung.kennzahlen()


# ---------------------------------------------------------------- Eintraege

FELDER = ("datum", "betrag", "waehrung", "kategorie_id", "bezeichnung", "notiz", "konto_id")


def _eintrag_laden(eid):
    e = db.q1(auswertung.BASIS_SELECT + "WHERE e.id=?", (eid,))
    if not e:
        raise HTTPException(404, "Eintrag nicht gefunden")
    return e


def _validieren(d, teilweise=False):
    if not teilweise or "betrag" in d:
        try:
            d["betrag"] = round(float(str(d.get("betrag")).replace(",", ".")), 2)
        except (TypeError, ValueError):
            raise HTTPException(422, "Betrag fehlt oder ist keine Zahl")
    if not teilweise or "datum" in d:
        roh = d.get("datum") or datetime.now().replace(second=0, microsecond=0).isoformat()
        try:
            d["datum"] = datetime.fromisoformat(roh).replace(microsecond=0).isoformat()
        except ValueError:
            raise HTTPException(422, "Datum ungueltig")
    if "bezeichnung" in d:
        d["bezeichnung"] = (d["bezeichnung"] or "").strip()[:120]
    return d


@app.get("/api/eintraege")
def eintraege(request: Request):
    p = dict(request.query_params)
    where, args = auswertung.filter_sql(p)
    limit = min(int(p.get("limit", 200)), 2000)
    offset = int(p.get("offset", 0))
    reihenfolge = "e.datum ASC, e.id ASC" if p.get("sortierung") == "alt" else "e.datum DESC, e.id DESC"
    basis = auswertung.BASIS_SELECT
    if p.get("sortierung") == "betrag":
        reihenfolge = f"{auswertung.BETRAG} DESC, e.datum DESC, e.id DESC"  # eindeutig, sonst fehlt beim Nachladen etwas
    elif p.get("sortierung") == "haeufig":
        # gleiche Namen zusammen, die häufigsten zuerst (gezählt über alle Treffer, nicht nur die Seite)
        name = "LOWER(COALESCE(NULLIF(e.bezeichnung, ''), e.haendler_roh, ''))"
        basis = basis.replace("SELECT ", f"SELECT COUNT(*) OVER (PARTITION BY {name}) gleiche, ", 1)
        reihenfolge = f"gleiche DESC, {name}, e.datum DESC, e.id DESC"
    zeilen = db.q(basis + f"WHERE {where} ORDER BY {reihenfolge} LIMIT ? OFFSET ?",
                  args + [limit, offset])
    # Summe = Ausgaben; Einnahmen getrennt (außer es ist ausdrücklich eine Einnahme-Kategorie gefiltert)
    nur_ausgaben = "" if p.get("kategorie") else f" AND {auswertung.OHNE_EINNAHMEN}"
    summe = db.q1(f"SELECT COALESCE(SUM({auswertung.BETRAG}),0) s, COUNT(*) n FROM eintraege e "
                  f"LEFT JOIN kategorien k ON k.id=e.kategorie_id WHERE {where}{nur_ausgaben}", args)
    ein = db.q1(f"SELECT COALESCE(-SUM(COALESCE(e.betrag_eur,0)),0) s, COUNT(*) n FROM eintraege e "
                f"LEFT JOIN kategorien k ON k.id=e.kategorie_id WHERE {where} AND {auswertung.NUR_EINNAHMEN}", args) if not p.get("kategorie") else {"s": 0, "n": 0}
    muster = kategorisierung.mehrdeutige_muster()
    for z in zeilen:  # mehrdeutige Händler (PayPal & Co.) werden nicht gelernt: Häkchen dann ausblenden
        z["mehrdeutig"] = bool(z.get("haendler_roh")) and kategorisierung.ist_mehrdeutig(z["haendler_roh"], muster)
        if z["mehrdeutig"] and kategorisierung.von_hand_merkbar(z["haendler_roh"]):
            z.update(mehrdeutig=False, regel_von_hand=True)  # Schalter da, geht aber nicht von selbst an
    return {"eintraege": zeilen, "summe": round(summe["s"], 2), "anzahl": summe["n"] + ein["n"],
            "einnahmen": round(ein["s"], 2)}


@app.get("/api/eintraege/{eid}")
def eintrag_lesen(eid: int):
    return _eintrag_laden(eid)


_KEIN_ANTEIL = object()


def _anteil_lesen(d):
    """Liest d['anteil_text'] vor dem Speichern (Fehler sollen nichts halb speichern)."""
    if "anteil_text" not in d:
        return _KEIN_ANTEIL
    try:
        return anteile.lesen(d.get("anteil_text"))
    except ValueError as e:
        raise HTTPException(422, str(e))


def _anteil_uebernehmen(eid, anteil, d):
    e = _eintrag_laden(eid)
    if anteil is _KEIN_ANTEIL:
        anteile.neue_anwenden()
        return
    f = anteile.faktor(anteil[0], anteil[1], e["betrag"]) if anteil else 1.0
    db.x("UPDATE eintraege SET anteil=?, anteil_info=NULL WHERE id=?", (f, eid))  # von Hand: HA fasst ihn nicht mehr an
    if d.get("anteil_regel"):
        if anteil:
            anteile.regel_setzen(e, anteil[0], anteil[1], rueckwirkend=bool(d.get("anteil_rueckwirkend")))
        else:
            r = anteile.regel_fuer(e)
            if r:
                anteile.regel_loeschen(r["id"], rueckwirkend=bool(d.get("anteil_rueckwirkend")))


@app.get("/api/anteile")
def anteile_liste():
    return anteile.regeln_liste()


@app.get("/api/anteile/ha")
def anteil_ha_auswahl(eintrag: int):
    """Für „Mein Anteil aus Home Assistant“: Zahlen-Entitäten zur Auswahl, bestehende Regel, betroffener Monat."""
    e = _eintrag_laden(eintrag)
    r = anteile.regel_fuer(e)
    gewaehlt = [x for x in ((r or {}).get("ha_entitaeten") or "").split(",") if x] if r and r["art"] == "ha" else []
    try:
        liste = anteile.ha_auswahl()
    except Exception as ex:  # noqa: BLE001
        raise HTTPException(503, f"Home Assistant nicht erreichbar: {ex}")
    return {"entitaeten": liste, "gewaehlt": gewaehlt, "monat": anteile.vormonat(e["datum"]),
            "vormonat_jetzt": anteile.vormonat(datetime.now().date()), "haendler": anteile.schluessel(e)}


@app.post("/api/eintraege/{eid}/anteil_ha")
def anteil_ha_setzen(eid: int, d: dict = Body(...)):
    """Eigenanteil dieses Händlers künftig aus HA (Summe der Entitäten, Stand Vormonat); leere Liste entfernt die Regel."""
    e = _eintrag_laden(eid)
    if not d.get("entitaeten"):
        r = anteile.regel_fuer(e)
        if r and r["art"] == "ha":
            anteile.regel_loeschen(r["id"])
            db.x("UPDATE eintraege SET anteil=1, anteil_info=NULL WHERE id=?", (eid,))
        sensoren_aktualisieren()
        return {"eintrag": _eintrag_laden(eid)}
    try:
        _, summe = anteile.ha_regel_setzen(e, d["entitaeten"])
    except ValueError as ex:
        raise HTTPException(422, str(ex))
    except Exception as ex:  # noqa: BLE001
        raise HTTPException(503, f"Home Assistant nicht erreichbar: {ex}")
    sensoren_aktualisieren()
    return {"eintrag": _eintrag_laden(eid), "summe": summe}


@app.post("/api/anteile/{rid}/next_voll")
def anteil_next_voll(rid: int):
    n = anteile.next_voll(rid)
    sensoren_aktualisieren()
    return {"anzahl": n}


@app.delete("/api/anteile/{rid}")
def anteil_loeschen(rid: int, rueckwirkend: bool = False):
    anteile.regel_loeschen(rid, rueckwirkend)
    sensoren_aktualisieren()
    return {"ok": True}


def _offen_setzen(eid, d):
    """Markierung „Noch offen“ setzen oder entfernen, wenn mitgeschickt."""
    if "offen" in d:
        db.x("UPDATE eintraege SET offen=? WHERE id=?", (1 if d.get("offen") else 0, eid))


def _fix_lesen(wert):
    """Fix/variabel eines Eintrags: 1, 0 oder None (automatisch)"""
    if wert is None or wert == "":
        return None
    if wert in (0, 1, "0", "1"):
        return int(wert)
    raise HTTPException(422, "Fix muss 1, 0 oder leer sein")


def _fix_setzen(eid, d):
    if "fix" in d:
        db.x("UPDATE eintraege SET fix=? WHERE id=?", (_fix_lesen(d["fix"]), eid))


@app.post("/api/eintraege/{eid}/offen")
def eintrag_offen(eid: int, d: dict = Body(default={})):
    _eintrag_laden(eid)
    db.x("UPDATE eintraege SET offen=?, geaendert=? WHERE id=?", (1 if d.get("offen", True) else 0, db.jetzt_iso(), eid))
    return _eintrag_laden(eid)


@app.post("/api/eintraege")
def eintrag_anlegen(d: dict = Body(...)):
    ref = str(d.get("client_ref") or "")[:64]
    if ref:  # Offline-Warteschlange: doppelt gesendete Eintraege nicht doppelt anlegen
        vorhanden = db.q1("SELECT id FROM eintraege WHERE quelle_ref=?", ("app:" + ref,))
        if vorhanden:
            return _eintrag_laden(vorhanden["id"])
    roh, anteil = d, _anteil_lesen(d)
    _fix_lesen(d.get("fix"))
    d = _validieren({k: d.get(k) for k in FELDER + ("kurs",) if k in d})
    if d.get("kurs"):
        d["kurs_manuell"] = True
    waehrung.umrechnen(d)
    jetzt = db.jetzt_iso()
    eid, _ = db.x(
        "INSERT INTO eintraege(datum, betrag, waehrung, kurs, betrag_eur, kategorie_id, bezeichnung, notiz, "
        "konto_id, quelle, quelle_ref, pruefen, kategorisiert_durch, erstellt, geaendert) "
        "VALUES (?,?,?,?,?,?,?,?,?,'manuell',?,?,'nutzer',?,?)",
        (d["datum"], d["betrag"], d["waehrung"], d["kurs"], d["betrag_eur"], d.get("kategorie_id"),
         d.get("bezeichnung", ""), d.get("notiz", ""), _konto_vorhanden(d.get("konto_id")),
         ("app:" + ref) if ref else None, 1 if roh.get("pruefen") else 0, jetzt, jetzt))
    _anteil_uebernehmen(eid, anteil, roh)
    _offen_setzen(eid, roh)
    _fix_setzen(eid, roh)
    sensoren_aktualisieren()
    return _eintrag_laden(eid)


@app.put("/api/eintraege/{eid}")
def eintrag_aendern(eid: int, d: dict = Body(...)):
    anteil = _anteil_lesen(d)
    _fix_lesen(d.get("fix"))
    alt = _eintrag_laden(eid)
    neu = _validieren({k: d[k] for k in FELDER + ("kurs",) if k in d}, teilweise=True)
    zusammen = {**alt, **neu}
    if "kurs" in neu and neu["kurs"]:
        zusammen["kurs_manuell"] = True
    if any(k in neu for k in ("betrag", "waehrung", "datum", "kurs")):
        if not ("kurs" in neu and neu["kurs"]) and ("waehrung" in neu or "datum" in neu):
            zusammen["kurs_manuell"] = False
        elif "kurs" not in neu:
            zusammen["kurs_manuell"] = True  # nur Betrag geaendert -> bisherigen Kurs behalten
        waehrung.umrechnen(zusammen)
    kategorie_geaendert = "kategorie_id" in neu and neu["kategorie_id"] != alt["kategorie_id"]
    bez_geaendert = "bezeichnung" in neu and neu["bezeichnung"] != alt["bezeichnung"]
    db.x(
        "UPDATE eintraege SET datum=?, betrag=?, waehrung=?, kurs=?, betrag_eur=?, kategorie_id=?, bezeichnung=?, "
        "notiz=?, konto_id=?, pruefen=0, kategorisiert_durch=?, geaendert=? WHERE id=?",
        (zusammen["datum"], zusammen["betrag"], zusammen["waehrung"], zusammen["kurs"], zusammen["betrag_eur"],
         zusammen["kategorie_id"], zusammen["bezeichnung"], zusammen.get("notiz") or "", zusammen["konto_id"],
         "nutzer" if (kategorie_geaendert or bez_geaendert or alt["quelle"] == "manuell") else alt["kategorisiert_durch"],
         db.jetzt_iso(), eid))
    # Schalter „Künftig genauso einordnen“: regel_lernen = Stellung, regel_ausdruecklich = von Hand umgelegt
    ausdruecklich = bool(d.get("regel_ausdruecklich"))
    if d.get("regel_lernen", True):
        if kategorie_geaendert or bez_geaendert or ausdruecklich or (
                d.get("regel_lernen") is True and not kategorisierung.regel_stand(alt["haendler_roh"])["regel"]):
            kategorisierung.lerne_aus_korrektur(zusammen, ausdruecklich)
    elif ausdruecklich:
        kategorisierung.nicht_merken(zusammen)
    _anteil_uebernehmen(eid, anteil, d)
    _offen_setzen(eid, d)
    _fix_setzen(eid, d)
    sensoren_aktualisieren()
    return _eintrag_laden(eid)


@app.get("/api/eintraege/{eid}/regel")
def eintrag_regel(eid: int):
    return kategorisierung.regel_stand(_eintrag_laden(eid)["haendler_roh"])


@app.delete("/api/eintraege/{eid}")
def eintrag_loeschen(eid: int):
    e = _eintrag_laden(eid)
    if e["quelle_ref"] and e["quelle"] in ("tr", "bank"):
        # Merken, damit der naechste Abruf den Umsatz nicht wieder anlegt
        db.setze_einstellung(f"geloescht:{e['quelle_ref']}", db.jetzt_iso())
    db.x("DELETE FROM eintraege WHERE id=?", (eid,))
    sensoren_aktualisieren()
    return {"ok": True}


@app.post("/api/eintraege/{eid}/bestaetigen")
def eintrag_bestaetigen(eid: int):
    e = _eintrag_laden(eid)
    db.x("UPDATE eintraege SET pruefen=0, geaendert=? WHERE id=?", (db.jetzt_iso(), eid))
    if e["kategorisiert_durch"] in ("ki", "verlauf"):
        kategorisierung.lerne_aus_korrektur(e)
    sensoren_aktualisieren()
    return _eintrag_laden(eid)


@app.post("/api/eintraege/{eid}/aufteilen")
def eintrag_aufteilen(eid: int, d: dict = Body(...)):
    """d = {"teile": [{"betrag", "kategorie_id", "bezeichnung"}, ...]} - Summe muss dem Original entsprechen."""
    e = _eintrag_laden(eid)
    teile = d.get("teile") or []
    if len(teile) < 2:
        raise HTTPException(422, "Mindestens zwei Teile angeben")
    try:
        betraege = [round(float(str(t["betrag"]).replace(",", ".")), 2) for t in teile]
    except (KeyError, TypeError, ValueError):
        raise HTTPException(422, "Betrag in einem Teil ungueltig")
    if abs(sum(betraege) - e["betrag"]) > 0.009:
        raise HTTPException(422, f"Die Teile ergeben {sum(betraege):.2f}, das Original {e['betrag']:.2f}")

    original = e.get("betrag_original") if e.get("betrag_original") is not None else e["betrag"]

    def ausfuehren(c):
        jetzt = db.jetzt_iso()
        kurs = e["kurs"]
        ids = []
        for n, (t, b) in enumerate(zip(teile, betraege)):
            werte = (b, round(b * kurs, 2) if kurs else None, t.get("kategorie_id"),
                     (t.get("bezeichnung") or e["bezeichnung"])[:120])
            if n == 0:
                c.execute("UPDATE eintraege SET betrag=?, betrag_eur=?, kategorie_id=?, bezeichnung=?, pruefen=0, "
                          "kategorisiert_durch='nutzer', betrag_original=?, geaendert=? WHERE id=?", (*werte, original, jetzt, eid))
                ids.append(eid)
            else:
                ref = f'{e["quelle_ref"]}#{n}' if e["quelle_ref"] else None
                ids.append(c.execute(
                    "INSERT INTO eintraege(datum, betrag, betrag_eur, kategorie_id, bezeichnung, waehrung, kurs, notiz, "
                    "konto_id, quelle, quelle_ref, haendler_roh, pruefen, kategorisiert_durch, betrag_original, erstellt, geaendert, fix) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,0,'nutzer',?,?,?,?)",
                    (e["datum"], *werte, e["waehrung"], kurs, e["notiz"], e["konto_id"], e["quelle"], ref,
                     e["haendler_roh"], original, jetzt, jetzt, e["fix"])).lastrowid)
        return ids

    ids = db.transaktion(ausfuehren)
    sensoren_aktualisieren()
    return {"ids": ids}


@app.post("/api/pruefen/alle_bestaetigen")
def alle_bestaetigen(d: dict = Body(default={})):
    ids = d.get("ids")
    if ids:
        db.x(f"UPDATE eintraege SET pruefen=0 WHERE id IN ({','.join('?' * len(ids))}) AND kategorie_id IS NOT NULL",
             [int(i) for i in ids])
    else:
        db.x("UPDATE eintraege SET pruefen=0 WHERE pruefen=1 AND kategorie_id IS NOT NULL")
    sensoren_aktualisieren()
    return {"ok": True}


@app.post("/api/pruefen/neu_kategorisieren")
def neu_kategorisieren():
    offen = db.q("SELECT id, haendler_roh, bezeichnung, betrag, waehrung, datum FROM eintraege "
                 "WHERE pruefen=1 AND haendler_roh IS NOT NULL")
    kategorisierung.kategorisiere(offen)
    for e in offen:
        db.x("UPDATE eintraege SET kategorie_id=?, bezeichnung=?, pruefen=?, ki_sicherheit=?, kategorisiert_durch=? "
             "WHERE id=?", (e.get("kategorie_id"), e.get("bezeichnung"), e.get("pruefen", 1),
                            e.get("ki_sicherheit"), e.get("kategorisiert_durch"), e["id"]))
    sensoren_aktualisieren()
    return {"bearbeitet": len(offen)}


@app.get("/api/vorschlaege")
def vorschlaege(q: str = ""):
    """Autovervollstaendigung fuer die Bezeichnung inkl. ueblicher Kategorie und letztem Betrag.

    Reihenfolge: Treffer am Anfang irgendeines Wortes („Sim“ → „Bäckerei Simon“), darin die häufigsten zuerst;
    Treffer mitten im Wort („Kasimir“) kommen danach."""
    q = q.strip()
    if not q:
        return []
    treffer = db.q("SELECT bezeichnung, kategorie_id, COUNT(*) n, MAX(datum) zuletzt FROM eintraege "
                   "WHERE bezeichnung LIKE ? AND kategorie_id IS NOT NULL GROUP BY bezeichnung, kategorie_id", (f"%{q}%",))
    wortanfang = re.compile(r"(?<!\w)" + re.escape(q), re.IGNORECASE)
    treffer.sort(key=lambda r: r["zuletzt"], reverse=True)  # bei gleicher Häufigkeit der jüngste
    treffer.sort(key=lambda r: (not wortanfang.search(r["bezeichnung"]), -r["n"]))
    for r in treffer[:8]:
        r["letzter_betrag"] = db.q1("SELECT betrag FROM eintraege WHERE bezeichnung=? ORDER BY datum DESC LIMIT 1",
                                    (r["bezeichnung"],))["betrag"]
    return treffer[:8]


@app.get("/api/schnellerfassung")
def schnellerfassung(name: str = "", betrag: float = 0, einnahme: int = 0):
    """Kategorie für die Schnelleingabe („Glühwein 12“): zuerst die häufigste Kategorie eigener Einträge mit
    genau dieser Bezeichnung, sonst wie bei Bankumsätzen (Regel → Verlauf → KI)."""
    name = name.strip()[:120]
    if not name:
        return {"kategorie_id": None, "quelle": None}
    v = db.q1("SELECT e.kategorie_id, COUNT(*) n FROM eintraege e JOIN kategorien k ON k.id=e.kategorie_id "
              "WHERE e.bezeichnung = ? COLLATE NOCASE AND k.archiviert=0 AND COALESCE(k.einnahme,0)=? "
              "GROUP BY e.kategorie_id ORDER BY n DESC, MAX(e.datum) DESC LIMIT 1", (name, 1 if einnahme else 0))
    if v:
        # übliche Schreibweise aus den eigenen Einträgen („katzenfutter“ → „Katzenfutter“)
        w = db.q1("SELECT bezeichnung, COUNT(*) n FROM eintraege WHERE bezeichnung = ? COLLATE NOCASE AND kategorie_id=? "
                  "GROUP BY bezeichnung ORDER BY n DESC, MAX(datum) DESC LIMIT 1", (name, v["kategorie_id"]))
        return {"kategorie_id": v["kategorie_id"], "quelle": "verlauf", "bezeichnung": w["bezeichnung"] if w else None}
    if einnahme:
        k = kategorisierung.einnahme_kategorie(name)
        return {"kategorie_id": k["id"] if k else None, "quelle": "begriffe" if k else None}
    e = [{"haendler_roh": name, "betrag": abs(betrag or 0), "waehrung": "EUR", "datum": date.today().isoformat(),
          "typ": "manuell"}]
    kategorisierung.kategorisiere(e)
    return {"kategorie_id": e[0].get("kategorie_id"), "quelle": e[0].get("kategorisiert_durch")}


# ---------------------------------------------------------------- Auswertung

@app.get("/api/auswertung/zeitreihe")
def zeitreihe(request: Request):
    p = dict(request.query_params)
    einheit = p.get("einheit", "tag")
    if einheit not in ("tag", "woche", "monat", "jahr"):
        raise HTTPException(422, "einheit: tag|woche|monat|jahr")
    return auswertung.zeitreihe(p, einheit)


@app.get("/api/auswertung/suchverlauf")
def suchverlauf(request: Request):
    p = dict(request.query_params)
    return auswertung.suchverlauf(p, "tag" if p.get("einheit") == "tag" else "monat")


def _begriffe(text):
    """Erkennungsbegriffe einer Einnahme-Kategorie: klein, Komma-getrennt, ohne Doppelte."""
    teile = [t.strip().lower() for t in str(text or "").replace(";", ",").replace("\n", ",").split(",")]
    return ", ".join(dict.fromkeys(t for t in teile if t))[:400]


@app.get("/api/einnahmen")
def einnahmen(von: str, bis: str, einheit: str = "monat"):
    return auswertung.einnahmen(von, bis, "jahr" if einheit == "jahr" else "monat")


@app.get("/api/einnahmen/verlauf")
def einnahmen_verlauf(von: str, bis: str, einheit: str = "monat"):
    return auswertung.einnahmen_verlauf(von[:10], bis[:10], "jahr" if einheit == "jahr" else "monat")


@app.post("/api/einnahmen/quelle")
def einnahme_quelle(d: dict = Body(...)):
    """{"quelle", "name"}: Absender benennen → {"anzahl", "vorher", "quellen"}; {"vorher", "quellen"} macht es rückgängig."""
    if d.get("vorher") is not None:
        return auswertung.einnahme_quelle_zurueck(d["vorher"], d.get("quellen") or [])
    name = (d.get("name") or "").strip()[:120]
    if not name:
        raise HTTPException(422, "Bitte einen Namen eingeben")
    try:
        return auswertung.einnahme_quelle_benennen(d.get("quelle"), name)
    except KeyError:
        raise HTTPException(404, "Diese Quelle gibt es nicht mehr")


@app.get("/api/auswertung/kategorien")
def kategorien_auswertung(request: Request):
    return auswertung.nach_kategorien(dict(request.query_params))


@app.get("/api/auswertung/kategorie_verlauf")
def kategorie_verlauf(kategorie: int, monate: int = 13):
    von = (date.today().replace(day=1) - timedelta(days=31 * (monate - 1))).replace(day=1)
    return auswertung.zeitreihe({"von": von.isoformat(), "kategorie": kategorie}, "monat")


# ---------------------------------------------------------------- Kategorien, Konten, Regeln

@app.post("/api/kategorien")
def kategorie_anlegen(d: dict = Body(...)):
    name = (d.get("name") or "").strip()
    if not name:
        raise HTTPException(422, "Name fehlt")
    if db.q1("SELECT id FROM kategorien WHERE name=?", (name,)):
        raise HTTPException(409, "Kategorie gibt es schon")
    kid, _ = db.x("INSERT INTO kategorien(name, icon, farbe, beschreibung, sortierung, ausblenden, einnahme, begriffe, fix) "
                  "VALUES (?,?,?,?,?,?,?,?,?)",
                  (name, d.get("icon") or "🏷️", d.get("farbe") or "#6B7A8F", d.get("beschreibung") or "",
                   int(d.get("sortierung") or 500), int(bool(d.get("ausblenden"))), int(bool(d.get("einnahme"))),
                   _begriffe(d.get("begriffe")), int(bool(d.get("fix")) and not d.get("einnahme"))))
    return db.q1("SELECT * FROM kategorien WHERE id=?", (kid,))


@app.put("/api/kategorien/{kid}")
def kategorie_aendern(kid: int, d: dict = Body(...)):
    alt = db.q1("SELECT * FROM kategorien WHERE id=?", (kid,))
    if not alt:
        raise HTTPException(404, "Kategorie nicht gefunden")
    felder = ("name", "icon", "farbe", "beschreibung", "sortierung", "archiviert", "ausblenden", "einnahme", "begriffe", "fix")
    neu = {**alt, **{k: d[k] for k in felder if k in d}}
    db.x("UPDATE kategorien SET name=?, icon=?, farbe=?, beschreibung=?, sortierung=?, archiviert=?, ausblenden=?, "
         "einnahme=?, begriffe=?, fix=? WHERE id=?",
         (neu["name"].strip(), neu["icon"], neu["farbe"], neu["beschreibung"], int(neu["sortierung"]),
          int(bool(neu["archiviert"])), int(bool(neu["ausblenden"])), int(bool(neu["einnahme"])),
          _begriffe(neu.get("begriffe")), int(bool(neu.get("fix")) and not neu["einnahme"]), kid))
    sensoren_aktualisieren()
    return db.q1("SELECT * FROM kategorien WHERE id=?", (kid,))


@app.post("/api/kategorien/reihenfolge")
def kategorien_reihenfolge(d: dict = Body(...)):
    """Neue Reihenfolge per Ziehen: {"ids": [...]} in gewünschter Reihenfolge → sortierung 10, 20, 30 …"""
    ids = [int(i) for i in d.get("ids") or []]
    if not ids:
        raise HTTPException(422, "Keine Kategorien angegeben")
    db.transaktion(lambda c: c.executemany("UPDATE kategorien SET sortierung=? WHERE id=?",
                                           [((n + 1) * 10, i) for n, i in enumerate(ids)]))
    db.setze_einstellung("kat_auto", "aus")  # von Hand sortiert: nicht mehr automatisch
    return {"anzahl": len(ids)}


@app.post("/api/kategorien/nach_haeufigkeit")
def kategorien_nach_haeufigkeit(d: dict = Body(default={})):
    """Laufend nach Häufigkeit sortieren: {"zeitraum": "12m"|"alle"|"aus"}; die eigene Reihenfolge bleibt gespeichert.
    Antwort mit "vorher" (bisherige Einstellung) für Rückgängig."""
    art = d.get("zeitraum", "12m")
    if art not in ("12m", "alle", "aus"):
        raise HTTPException(422, "Unbekannter Zeitraum")
    vorher = db.einstellung("kat_auto") or "12m"
    db.setze_einstellung("kat_auto", art)
    return {"vorher": vorher, "reihenfolge": [{"id": k["id"], "name": k["name"]} for k in kategorien_sortiert()]}


def _auswahl_ids(d):
    """Markierte Einträge: {"ids": [...]} oder alle Treffer der Liste {"filter": {...}, "ausser": [...]}."""
    if d.get("ids") is not None:
        return [int(i) for i in d["ids"]]
    f = {k: v for k, v in (d.get("filter") or {}).items() if v not in ("", None, False)}
    if not any(f.get(k) for k in ("q", "kategorie", "konto", "von", "bis", "pruefen", "offen", "herkunft")):
        raise HTTPException(422, "Ohne Suche oder Filter würden alle Einträge getroffen – bitte erst filtern")
    where, args = auswertung.filter_sql(f)
    ausser = {int(i) for i in d.get("ausser") or []}
    return [r["id"] for r in db.q(f"SELECT e.id FROM eintraege e LEFT JOIN kategorien k ON k.id=e.kategorie_id "
                                  f"WHERE {where}", args) if r["id"] not in ausser]


def _in_bloecken(ids, n=500):
    for i in range(0, len(ids), n):
        yield ids[i:i + n]


@app.post("/api/eintraege/loeschen")
def eintraege_loeschen(d: dict = Body(...)):
    """Mehrere Einträge löschen. Antwort enthält die gelöschten Zeilen („papierkorb“) für Rückgängig.
    TR- und Bank-Umsätze werden gemerkt, damit der nächste Abruf sie nicht wieder anlegt."""
    ids = _auswahl_ids(d)
    zeilen = []
    for block in _in_bloecken(ids):
        zeilen += db.q(f"SELECT * FROM eintraege WHERE id IN ({','.join('?' * len(block))})", block)
    jetzt = db.jetzt_iso()
    merken = [(f"geloescht:{e['quelle_ref']}", jetzt) for e in zeilen if e["quelle_ref"] and e["quelle"] in ("tr", "bank")]

    def ausfuehren(c):
        c.executemany("INSERT OR REPLACE INTO einstellungen(schluessel, wert) VALUES (?, ?)", merken)
        c.executemany("DELETE FROM eintraege WHERE id=?", [(e["id"],) for e in zeilen])
    db.transaktion(ausfuehren)
    sensoren_aktualisieren()
    log.info("%d Einträge gelöscht (Mehrfachauswahl)", len(zeilen))
    return {"anzahl": len(zeilen), "papierkorb": zeilen}


def _umbuchung_gleiche(eid):
    e = _eintrag_laden(eid)
    if e["quelle"] not in ("tr", "bank") or not (e["haendler_roh"] or "").strip() or e["betrag"] <= 0:
        raise HTTPException(422, "Das geht nur bei abgehenden Umsätzen von einer Bank")
    zeilen = db.q("SELECT id, haendler_roh, betrag_eur FROM eintraege WHERE quelle IN ('tr','bank') AND betrag>0")
    return e, [z for z in zeilen if z["id"] == eid or umbuchung.gleicher_empfaenger(z["haendler_roh"], e["haendler_roh"])]


@app.get("/api/eintraege/{eid}/umbuchung")
def umbuchung_vorschau(eid: int):
    e, gleiche = _umbuchung_gleiche(eid)
    return {"empfaenger": e["haendler_roh"], "anzahl": len(gleiche), "summe": round(sum(z["betrag_eur"] or 0 for z in gleiche), 2)}


@app.post("/api/eintraege/{eid}/umbuchung")
def umbuchung_merken(eid: int, d: dict = Body({})):
    """Empfänger als eigenes Konto merken und den Eintrag (mit alle=true auch die übrigen an ihn) entfernen."""
    e, gleiche = _umbuchung_gleiche(eid)
    umbuchung.empfaenger_setzen(umbuchung.empfaenger() + [e["haendler_roh"]])
    return {**eintraege_loeschen({"ids": [z["id"] for z in gleiche] if d.get("alle") else [eid]}), "empfaenger": e["haendler_roh"]}


@app.post("/api/eintraege/wiederherstellen")
def eintraege_wiederherstellen(d: dict = Body(...)):
    """Rückgängig für /api/eintraege/loeschen: dieselben Zeilen mit denselben IDs wieder einfügen."""
    spalten = {r["name"] for r in db.q("PRAGMA table_info(eintraege)")}
    zeilen = [{k: v for k, v in e.items() if k in spalten} for e in d.get("eintraege") or [] if isinstance(e, dict) and e.get("id")]
    for e in zeilen:
        if e.get("konto_id"):
            e["konto_id"] = _konto_vorhanden(e["konto_id"])

    def ausfuehren(c):
        n = 0
        for e in zeilen:
            da = c.execute("SELECT erstellt, betrag, quelle_ref FROM eintraege WHERE id=?", (e["id"],)).fetchone()
            if da and tuple(da) == (e.get("erstellt"), e.get("betrag"), e.get("quelle_ref")):
                continue  # schon wiederhergestellt
            if da:  # SQLite hat die Nummer inzwischen einem neuen Eintrag gegeben
                e = {k: v for k, v in e.items() if k != "id"}
            namen = list(e)
            n += c.execute(f"INSERT OR IGNORE INTO eintraege({','.join(namen)}) VALUES ({','.join('?' * len(namen))})",
                           [e[k] for k in namen]).rowcount
            if e.get("quelle_ref"):
                c.execute("DELETE FROM einstellungen WHERE schluessel=?", (f"geloescht:{e['quelle_ref']}",))
        return n
    n = db.transaktion(ausfuehren)
    sensoren_aktualisieren()
    return {"anzahl": n}


def _spalte_zuruecksetzen(spalte, vorher):
    """Rückgängig einer Massenänderung: [[id, alter_wert, altes_pruefen], ...] (ohne das dritte Feld bleibt „prüfen“)."""
    db.transaktion(lambda c: c.executemany(
        f"UPDATE eintraege SET {spalte}=?, pruefen=COALESCE(?, pruefen) WHERE id=?",
        [(z[1], int(z[2]) if len(z) > 2 else None, int(z[0])) for z in vorher]))
    sensoren_aktualisieren()
    return {"anzahl": len(vorher)}


@app.post("/api/eintraege/kategorie")
def eintraege_kategorie_setzen(d: dict = Body(...)):
    """Massenänderung: alle Einträge, die der Filter der Liste trifft, in eine Kategorie verschieben.
    {"filter": {...wie /api/eintraege...}, "kategorie_id": n} → {"anzahl", "vorher": [[id, alte_kategorie, pruefen], ...],
    "regeln": [[muster, alte_kategorie], ...]}. Von Hand gewählt heißt geprüft: „prüfen“ geht weg, auch wenn die Kategorie
    schon stimmte. {"vorher", "regeln"} macht eine Änderung rückgängig."""
    if d.get("vorher") is not None:
        for muster, k in d.get("regeln") or []:
            db.x("UPDATE regeln SET kategorie_id=? WHERE muster=?", (int(k), str(muster)))
        return _spalte_zuruecksetzen("kategorie_id", [[z[0], None if z[1] is None else int(z[1]), *z[2:]] for z in d["vorher"]])
    ziel = db.q1("SELECT id FROM kategorien WHERE id=?", (int(d.get("kategorie_id") or 0),))
    if not ziel:
        raise HTTPException(404, "Kategorie nicht gefunden")
    zeilen = []
    for block in _in_bloecken(_auswahl_ids(d)):
        zeilen += db.q(f"SELECT id, kategorie_id, pruefen, bezeichnung, haendler_roh FROM eintraege WHERE id IN ({','.join('?' * len(block))})", block)
    aendern = [z for z in zeilen if z["kategorie_id"] != ziel["id"] or z["pruefen"]]
    db.transaktion(lambda c: c.executemany("UPDATE eintraege SET kategorie_id=?, pruefen=0, geaendert=? WHERE id=?",
                                           [(ziel["id"], db.jetzt_iso(), z["id"]) for z in aendern]))
    # Beim Umbenennen gelernte Regeln mitziehen, sonst bekämen künftige Einträge Namen von jetzt, aber die alte Kategorie
    regeln = {}
    for z in aendern:
        muster = kategorisierung.normalisiere(z["haendler_roh"] or "")
        if not muster or muster in regeln or z["kategorie_id"] in (None, ziel["id"]):
            continue
        if db.q1("SELECT 1 FROM regeln WHERE muster=? AND kategorie_id=? AND bezeichnung=?",
                 (muster, z["kategorie_id"], z["bezeichnung"])):
            db.x("UPDATE regeln SET kategorie_id=?, geaendert=? WHERE muster=?", (ziel["id"], db.jetzt_iso(), muster))
            regeln[muster] = z["kategorie_id"]
    sensoren_aktualisieren()
    return {"anzahl": len(aendern), "vorher": [[z["id"], z["kategorie_id"], z["pruefen"]] for z in aendern],
            "regeln": [list(r) for r in regeln.items()]}


@app.post("/api/eintraege/fix")
def eintraege_fix_setzen(d: dict = Body(...)):
    """Massenänderung fix/variabel: {"ids"|"filter"+"ausser", "fix": 1|0|null} → {"anzahl", "vorher": [[id, alter_wert], ...]}.
    Einnahmen bleiben unberührt. {"vorher": …} macht es rückgängig."""
    if d.get("vorher") is not None:
        return _spalte_zuruecksetzen("fix", [[z[0], _fix_lesen(z[1])] for z in d["vorher"]])
    if "fix" not in d:
        raise HTTPException(422, "Fix fehlt")
    wert = _fix_lesen(d["fix"])
    zeilen = []
    for block in _in_bloecken(_auswahl_ids(d)):
        zeilen += db.q("SELECT e.id, e.fix FROM eintraege e LEFT JOIN kategorien k ON k.id=e.kategorie_id "
                       f"WHERE COALESCE(k.einnahme, 0)=0 AND e.id IN ({','.join('?' * len(block))})", block)
    aendern = [z for z in zeilen if z["fix"] != wert]
    db.transaktion(lambda c: c.executemany("UPDATE eintraege SET fix=?, geaendert=? WHERE id=?",
                                           [(wert, db.jetzt_iso(), z["id"]) for z in aendern]))
    return {"anzahl": len(aendern), "vorher": [[z["id"], z["fix"]] for z in aendern]}


@app.post("/api/eintraege/bezeichnung")
def eintraege_bezeichnung_setzen(d: dict = Body(...)):
    """Massenänderung des Namens: {"ids"|"filter"+"ausser", "bezeichnung", "merken", "geprueft"} → {"anzahl", "vorher", "gelernt"}.
    „merken“: künftige Einträge derselben Händler bekommen den Namen auch (Regel wie bei einer Korrektur, nicht bei
    PayPal & Co.). „geprueft“: „prüfen“ geht weg, außer bei Einträgen ohne Kategorie.
    {"vorher": [[id, alter_name, pruefen], ...]} macht es rückgängig (nicht die Regeln)."""
    if d.get("vorher") is not None:
        return _spalte_zuruecksetzen("bezeichnung", d["vorher"])
    name = (d.get("bezeichnung") or "").strip()[:120]
    if not name:
        raise HTTPException(422, "Bitte einen Namen eingeben")
    zeilen = []
    for block in _in_bloecken(_auswahl_ids(d)):
        zeilen += db.q(f"SELECT id, bezeichnung, haendler_roh, kategorie_id, pruefen FROM eintraege WHERE id IN ({','.join('?' * len(block))})", block)
    fertig = lambda z: bool(d.get("geprueft") and z["pruefen"] and z["kategorie_id"])  # noqa: E731
    aendern = [z for z in zeilen if z["bezeichnung"] != name or fertig(z)]
    db.transaktion(lambda c: c.executemany("UPDATE eintraege SET bezeichnung=?, pruefen=?, geaendert=? WHERE id=?", [
        (name, 0 if fertig(z) else z["pruefen"], db.jetzt_iso(), z["id"]) for z in aendern]))
    gelernt = set()
    if d.get("merken"):
        for z in zeilen:
            muster = kategorisierung.normalisiere(z["haendler_roh"] or "")
            if muster and muster not in gelernt and not kategorisierung.ist_mehrdeutig(z["haendler_roh"]) and z["kategorie_id"]:
                kategorisierung.lerne_aus_korrektur({**z, "bezeichnung": name}, True)
                gelernt.add(muster)
    sensoren_aktualisieren()
    log.info("%d Einträge umbenannt in „%s“", len(aendern), name)
    return {"anzahl": len(aendern), "vorher": [[z["id"], z["bezeichnung"], z["pruefen"]] for z in aendern], "gelernt": len(gelernt)}


@app.post("/api/kategorien/{kid}/zusammenfuehren")
def kategorie_zusammenfuehren(kid: int, d: dict = Body(...)):
    ziel = int(d["ziel"])
    if ziel == kid:
        raise HTTPException(422, "Ziel ist dieselbe Kategorie")

    def ausfuehren(c):
        c.execute("UPDATE eintraege SET kategorie_id=? WHERE kategorie_id=?", (ziel, kid))
        c.execute("UPDATE regeln SET kategorie_id=? WHERE kategorie_id=?", (ziel, kid))
        c.execute("UPDATE OR IGNORE einnahme_quellen SET kategorie_id=? WHERE kategorie_id=?", (ziel, kid))
        c.execute("DELETE FROM kategorien WHERE id=?", (kid,))

    db.transaktion(ausfuehren)
    sensoren_aktualisieren()
    return {"ok": True}


@app.get("/api/kontostand")
def kontostaende():
    return kontostand.liste()


@app.put("/api/kontostand/{kid}")
def kontostand_aendern(kid: int, d: dict = Body(...)):
    return _vermoegen(kontostand.aendern, kid, d)


@app.post("/api/kontostand")
def vermoegen_posten_anlegen(d: dict = Body(...)):
    """Eigener Posten: {"name", "betrag", "klasse": konto|anlage|sachwert|schuld, "icon"}"""
    return _vermoegen(kontostand.anlegen, d)


@app.delete("/api/kontostand/{kid}")
def vermoegen_posten_loeschen(kid: int):
    return _vermoegen(kontostand.loeschen, kid)


def _vermoegen(aktion, *args):
    try:
        aktion(*args)
    except KeyError as e:
        raise HTTPException(404, str(e.args[0]))
    except ValueError as e:
        raise HTTPException(422, str(e))
    return kontostand.liste()


@app.get("/api/kontostand/alle/umsaetze")
def kontoumsaetze_alle(request: Request):
    """Über Jahre kommen viele Zeilen zusammen: gepackt ausliefern, sonst dauert es unterwegs."""
    daten = json.dumps(kontostand.alle_umsaetze(), ensure_ascii=False, separators=(",", ":")).encode()
    if "gzip" not in request.headers.get("accept-encoding", ""):
        return Response(daten, media_type="application/json")
    return Response(gzip.compress(daten, 5), media_type="application/json", headers={"Content-Encoding": "gzip", "Vary": "Accept-Encoding"})


@app.get("/api/kontostand/{kid}/umsaetze")
def kontoumsaetze(kid: int):
    try:
        return kontostand.umsaetze(kid)
    except KeyError:
        raise HTTPException(404, "Konto nicht gefunden")


@app.get("/api/kontostand/{kid}/verlauf")
def kontoverlauf(kid: int):
    try:
        return kontostand.konto_verlauf(kid)
    except KeyError:
        raise HTTPException(404, "Konto nicht gefunden")


@app.post("/api/tr/umsaetze")
def tr_umsaetze_laden(depot: bool = False, einnahmen: bool = False):
    if not tr_sync.eingerichtet():
        raise HTTPException(422, "Trade Republic ist nicht eingerichtet")
    return tr_sync.alle_umsaetze_starten(depot, einnahmen)


@app.get("/api/tr/einnahmen")
def tr_einnahmen_vorschau():
    return JSONResponse({"funde": tr_sync.einnahmen_vorschau()}, headers={"Cache-Control": "no-store"})


@app.post("/api/tr/einnahmen")
def tr_einnahmen_uebernehmen(d: dict = Body(...)):
    try:
        ab = date.fromisoformat(str(d.get("ab") or "2000-01-01")[:10])
    except ValueError:
        raise HTTPException(422, "Datum ungültig")
    neue = tr_sync.einnahmen_uebernehmen(ab.isoformat())
    sensoren_aktualisieren()
    return {"neu": len(neue)}


@app.get("/api/tr/umsaetze")
def tr_umsaetze_stand():
    return JSONResponse(tr_sync.umsaetze_status, headers={"Cache-Control": "no-store"})


@app.post("/api/konten")
def konto_anlegen(d: dict = Body(...)):
    name = (d.get("name") or "").strip()
    if not name:
        raise HTTPException(422, "Name fehlt")
    kid, _ = db.x("INSERT INTO konten(name, typ, icon, webseite) VALUES (?, 'manuell', ?, ?)",
                  (name, d.get("icon") or "💳", (d.get("webseite") or "").strip() or None))
    logos.im_hintergrund()
    return db.q1("SELECT * FROM konten WHERE id=?", (kid,))


@app.put("/api/konten/{kid}")
def konto_aendern(kid: int, d: dict = Body(...)):
    alt = db.q1("SELECT * FROM konten WHERE id=?", (kid,))
    if not alt:
        raise HTTPException(404, "Konto nicht gefunden")
    neu = {**alt, **{k: d[k] for k in ("name", "icon", "archiviert", "webseite") if k in d}}
    webseite = (neu.get("webseite") or "").strip() or None
    if webseite and not logos.adresse({**neu, "webseite": webseite}):
        raise HTTPException(422, "Webseite nicht erkannt – z. B. sparkasse-musterstadt.de")
    db.x("UPDATE konten SET name=?, icon=?, archiviert=?, webseite=? WHERE id=?",
         (neu["name"], neu["icon"], int(bool(neu["archiviert"])), webseite, kid))
    if webseite != alt.get("webseite") or d.get("logo_neu"):
        if webseite != alt.get("webseite"):
            db.x("UPDATE konten SET logo_stand=NULL WHERE id=?", (kid,))
        logos.aktualisieren(erzwingen=bool(d.get("logo_neu")), nur_id=kid)  # direkt, damit die Antwort das Logo schon hat
    return db.q1("SELECT * FROM konten WHERE id=?", (kid,))


def _konto_loeschpruefung(kid):
    """Was am Konto hängt: Anzahl Einträge, mögliche Ziele zum Verschieben und ggf. der Grund, warum es bleiben muss."""
    k = db.q1("SELECT * FROM konten WHERE id=?", (kid,))
    if not k:
        raise HTTPException(404, "Konto nicht gefunden")
    n = db.q1("SELECT COUNT(*) n FROM eintraege WHERE konto_id=?", (kid,))["n"]
    sperre = ""
    if k["typ"] == "auto_tr":
        sperre = "Trade Republic lässt sich nur archivieren – neue Umsätze brauchen dieses Konto."
    elif db.q1("SELECT 1 FROM banken WHERE konto_id=?", (kid,)):
        sperre = "Dieses Konto gehört zu einer verbundenen Bank. Zuerst unter Mehr → Konten & Banken die Bank entfernen."
    elif k["typ"] == "manuell" and not k["archiviert"] and \
            not db.q1("SELECT 1 FROM konten WHERE typ='manuell' AND archiviert=0 AND id<>?", (kid,)):
        sperre = "Mindestens ein manuelles Konto muss bleiben, z. B. für Bargeld."
    # Abgerufene Umsätze nie auf ein anderes automatisches Konto: Dessen Abruf richtet sich nach seinem neuesten Umsatz
    abgerufen = db.q1("SELECT 1 FROM eintraege WHERE konto_id=? AND quelle IN ('bank','tr') LIMIT 1", (kid,))
    ziele = db.q("SELECT id, name, icon FROM konten WHERE id<>? AND archiviert=0" + (" AND typ='manuell'" if abgerufen else "")
                 + " ORDER BY id", (kid,))
    return {"eintraege": n, "sperre": sperre, "ziele": ziele}


@app.get("/api/konten/{kid}/loeschen")
def konto_loeschpruefung(kid: int):
    return _konto_loeschpruefung(kid)


@app.delete("/api/konten/{kid}")
def konto_loeschen(kid: int, ziel: int | None = None):
    """Konto löschen; Einträge gehen nie verloren, sondern wandern vorher auf das Konto `ziel`."""
    p = _konto_loeschpruefung(kid)
    if p["sperre"]:
        raise HTTPException(409, p["sperre"])
    if p["eintraege"] and ziel not in {z["id"] for z in p["ziele"]}:
        raise HTTPException(422, f"Zuerst wählen, wohin die {p['eintraege']} Einträge sollen")

    def ausfuehren(c):
        if p["eintraege"]:
            c.execute("UPDATE eintraege SET konto_id=? WHERE konto_id=?", (ziel, kid))
        c.execute("DELETE FROM konten WHERE id=?", (kid,))
    db.transaktion(ausfuehren)
    return {"ok": True, "verschoben": p["eintraege"]}


def _konto_vorhanden(kid):
    """Konto-ID, falls es das Konto noch gibt (Offline-Einträge und Rückgängig können ein gelöschtes nennen), sonst Bargeld."""
    return kid if kid and db.q1("SELECT 1 FROM konten WHERE id=?", (kid,)) else db.konto_id("Bargeld")


@app.get("/api/regeln")
def regeln():
    return db.q("SELECT r.*, k.name kategorie, k.icon kategorie_icon FROM regeln r "
                "LEFT JOIN kategorien k ON k.id=r.kategorie_id ORDER BY r.geaendert DESC")


@app.put("/api/regeln/{rid}")
def regel_aendern(rid: int, d: dict = Body(...)):
    alt = db.q1("SELECT * FROM regeln WHERE id=?", (rid,))
    if not alt:
        raise HTTPException(404, "Regel nicht gefunden")
    neu = {**alt, **{k: d[k] for k in ("kategorie_id", "bezeichnung", "mehrdeutig") if k in d}}
    db.x("UPDATE regeln SET kategorie_id=?, bezeichnung=?, mehrdeutig=?, geaendert=? WHERE id=?",
         (neu["kategorie_id"], neu["bezeichnung"], int(bool(neu["mehrdeutig"])), db.jetzt_iso(), rid))
    return {"ok": True}


@app.delete("/api/regeln/{rid}")
def regel_loeschen(rid: int):
    db.x("DELETE FROM regeln WHERE id=?", (rid,))
    return {"ok": True}


@app.put("/api/einstellungen")
def einstellungen_speichern(d: dict = Body(...)):
    if "mehrdeutig" in d:
        db.setze_einstellung("mehrdeutig", json.dumps([s.strip().lower() for s in d["mehrdeutig"] if s.strip()]))
    if str(d.get("layout")) in LAYOUTS:
        db.setze_einstellung("layout", d["layout"])
    if "design" in d:  # Farbe des (gerade gesetzten) Layouts
        schluessel, standard = LAYOUTS[darstellung()["layout"]]
        db.setze_einstellung(schluessel, re.sub(r"[^a-z0-9_-]", "", str(d["design"]).lower())[:30] or standard)
    if d.get("design_modus") in ("auto", "hell", "dunkel"):
        db.setze_einstellung("design_modus", d["design_modus"])
    if d.get("startseite") in ("uebersicht", "eintraege", "bilanz", "verlauf"):
        db.setze_einstellung("startseite", d["startseite"])
    if "wohnort" in d:
        db.setze_einstellung("ki_wohnort", str(d["wohnort"] or "").strip()[:60])
    for schalter in ("einnahmen_erfassen", "einnahmen_uebersicht", "einnahmen_eintraege"):
        if schalter in d:
            db.setze_einstellung(schalter, "1" if d[schalter] else "0")
    if d.get("kontostand_uebersicht") in ("aus", "verfuegbar", "gesamt"):
        db.setze_einstellung("kontostand_uebersicht", {"aus": "0", "verfuegbar": "1", "gesamt": "gesamt"}[d["kontostand_uebersicht"]])
    if "bargeld_ignorieren" in d:
        db.setze_einstellung("bargeld_ignorieren", "1" if d["bargeld_ignorieren"] else "0")
    if "paypal_me" in d:
        db.setze_einstellung("paypal_me", paypal_me_name(d["paypal_me"]))
    for liste in ("wk_fix", "wk_ignoriert"):  # Wiederkehrende: von Hand fix / ignoriert (auch für den Monatsbericht)
        if isinstance(d.get(liste), list):
            db.setze_einstellung(liste, json.dumps([str(x)[:200] for x in d[liste]][:2000]))
    return meta()


# ---------------------------------------------------------------- Monatsbericht

@app.get("/api/sprache")
def sprache_lesen(neu: int = 0):
    """Gibt es in Home Assistant eine deutsche Spracherkennung?"""
    try:
        return {"erkennung": sprache.erkennung(neu=bool(neu))}
    except Exception as e:  # noqa: BLE001 - dann eben Browser oder Tastatur
        log.info("Spracherkennung in HA nicht abfragbar: %s", e)
        return {"erkennung": None}


@app.post("/api/sprache")
async def sprache_umwandeln(request: Request):
    """Rohes PCM (16 kHz, 16 Bit, mono) → {"text"}."""
    pcm = b""
    async for teil in request.stream():
        pcm += teil
        if len(pcm) > sprache.MAX_BYTES:
            raise HTTPException(413, "Aufnahme zu lang")
    if len(pcm) < 3200 or len(pcm) % 2:
        raise HTTPException(422, "Keine brauchbare Aufnahme")
    try:
        return {"text": await asyncio.to_thread(sprache.umwandeln, pcm)}
    except LookupError as e:
        raise HTTPException(409, str(e))
    except Exception as e:  # noqa: BLE001
        log.warning("Spracherkennung fehlgeschlagen: %s", e)
        raise HTTPException(503, "Spracherkennung in Home Assistant hat nicht geantwortet")


@app.get("/api/monatsbericht")
def monatsbericht_lesen(monat: str = ""):
    if monat and not re.fullmatch(r"\d{4}-\d{2}", monat):
        raise HTTPException(422, "Monat bitte als JJJJ-MM")
    d = monatsbericht.daten(monat or None)
    j = monatsbericht.jahr_daten()
    return {"jahr": {"aktiv": db.einstellung("jahresbericht_aktiv") == "1", "gesendet": db.einstellung("jahresbericht_gesendet") or "",
                     "name": j["name"], "text": monatsbericht.jahr_text(j)},
            "aktiv": db.einstellung("monatsbericht_aktiv") == "1", "dienst": db.einstellung("monatsbericht_dienst") or "",
            "zeit": db.einstellung("monatsbericht_zeit") or "08:00", "gesendet": db.einstellung("monatsbericht_gesendet") or "",
            "daten": d, "text": monatsbericht.text(d)}


@app.get("/api/monatsbericht/dienste")
def monatsbericht_dienste():
    try:
        return monatsbericht.dienste()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(503, f"Home Assistant nicht erreichbar: {e}")


@app.put("/api/monatsbericht")
def monatsbericht_einstellen(d: dict = Body(...)):
    if "dienst" in d:
        if d["dienst"] and not monatsbericht.DIENST.match(d["dienst"]):
            raise HTTPException(422, "Unbekannter Dienst")
        db.setze_einstellung("monatsbericht_dienst", d["dienst"] or "")
    if "zeit" in d:
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(d["zeit"])):
            raise HTTPException(422, "Uhrzeit bitte als HH:MM")
        db.setze_einstellung("monatsbericht_zeit", d["zeit"])
    for feld, name, zuletzt in (("aktiv", "monatsbericht", monatsbericht.vormonat), ("jahr_aktiv", "jahresbericht", monatsbericht.vorjahr)):
        if feld not in d:
            continue
        if d[feld] and not db.einstellung("monatsbericht_dienst"):
            raise HTTPException(422, "Bitte zuerst einen Dienst wählen")
        db.setze_einstellung(f"{name}_aktiv", "1" if d[feld] else "0")
        if d[feld] and not db.einstellung(f"{name}_gesendet"):
            # beim Einschalten nicht sofort den letzten Bericht nachschicken – erst am nächsten 1.
            db.setze_einstellung(f"{name}_gesendet", zuletzt())
    return monatsbericht_lesen()


@app.post("/api/monatsbericht/senden")
def monatsbericht_testen(d: dict = Body(default={})):
    try:
        daten = monatsbericht.senden(d.get("monat") or None, d.get("dienst") or None, "jahr" if d.get("art") == "jahr" else "monat")
    except ValueError as e:
        raise HTTPException(422, str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(503, f"Senden fehlgeschlagen: {e}")
    return {"name": daten["name"]}


def paypal_me_name(text):
    """Nimmt „Name“, „paypal.me/Name“ oder einen ganzen Link; PayPal.me-Namen sind nur Buchstaben und Ziffern."""
    t = str(text or "").strip().rstrip("/")
    t = re.sub(r"^(https?://)?(www\.)?paypal\.(me|com/paypalme)/", "", t, flags=re.I).split("/")[0]
    return re.sub(r"[^A-Za-z0-9]", "", t)[:20]


# ---------------------------------------------------------------- Trade Republic

@app.get("/api/tr")
def tr_konfig():
    return tr_sync.konfig()


@app.put("/api/tr")
def tr_speichern(d: dict = Body(...)):
    try:
        return tr_sync.konfig_speichern(d)
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.delete("/api/tr")
def tr_entfernen():
    tr_sync.entfernen()
    return {"ok": True}


@app.post("/api/tr/vor_stichtag_entfernen")
def tr_vor_stichtag_entfernen():
    anzahl = tr_sync.vor_stichtag_entfernen()
    sensoren_aktualisieren()
    return {"entfernt": anzahl, "status": tr_sync.konfig()}


@app.post("/api/tr/abrufen")
async def tr_abrufen(voll: bool = False):
    if not tr_sync.eingerichtet():
        raise HTTPException(422, "Trade Republic ist noch nicht eingerichtet")
    neue = await asyncio.to_thread(tr_sync.synchronisiere, voll, True)
    for i in neue:
        e = db.q1(auswertung.BASIS_SELECT + "WHERE e.id=?", (i,))
        await asyncio.to_thread(auswertung.ereignis_neue_ausgabe, e)
    sensoren_aktualisieren()
    return {"neu": len(neue), "status": tr_sync.konfig()}


@app.post("/api/tr/login")
async def tr_login(d: dict = Body(default={})):
    if d.get("code"):
        return await asyncio.to_thread(tr_sync.login_code, str(d["code"]))
    try:
        return await asyncio.to_thread(tr_sync.login_starten, d.get("pin"), bool(d.get("pin_speichern")))
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.get("/api/tr/login")
def tr_login_status():
    return tr_sync.login_status


# ---------------------------------------------------------------- KI

@app.post("/api/ki/test")
def ki_test(d: dict = Body(default={})):
    beispiel = d.get("haendler") or "BACKSTUBE SONNE GMBH 0815"
    e = [{"haendler_roh": beispiel, "betrag": 4.2, "waehrung": "EUR", "datum": date.today().isoformat()}]
    if not optionen().get("anthropic_api_key"):
        raise HTTPException(422, "Kein API-Key in den Add-on-Optionen")
    antwort = kategorisierung.frage_claude([{"nr": 0, "haendler": beispiel, "betrag": 4.2, "waehrung": "EUR",
                                             "datum": date.today().isoformat()}], zweck="test")
    if not antwort:
        raise HTTPException(502, db.einstellung("ki_letzter_fehler") or "Keine Antwort")
    a = antwort[0]
    k = db.q1("SELECT name FROM kategorien WHERE id=?", (a["kategorie_id"],))
    return {"haendler": e[0]["haendler_roh"], "kategorie": k["name"] if k else None, **a}


# ---------------------------------------------------------------- Kassenbon

@app.post("/api/beleg")
async def beleg_lesen(d: dict = Body(...)):
    try:
        return await asyncio.to_thread(beleg.lesen, d.get("bild") or "")
    except beleg.BelegFehler as e:
        raise HTTPException(422, str(e))


@app.get("/api/ki/nutzung")
async def ki_nutzung_abfragen():
    return await asyncio.to_thread(ki_nutzung.uebersicht)


@app.put("/api/ki/preise")
def ki_preise(d: dict = Body(...)):
    modell = (d.get("modell") or optionen().get("claude_modell") or "").strip()
    if not modell:
        raise HTTPException(422, "Modell fehlt")
    try:
        if d.get("standard"):
            ki_nutzung.preis_setzen(modell, None, None)
        else:
            ki_nutzung.preis_setzen(modell, float(str(d["eingabe"]).replace(",", ".")),
                                    float(str(d["ausgabe"]).replace(",", ".")))
    except (KeyError, ValueError) as e:
        raise HTTPException(422, f"Preis ungültig: {e}")
    return ki_nutzung.uebersicht()


# ---------------------------------------------------------------- Import / Export

@app.post("/api/import/next")
async def import_next(datei: UploadFile = File(...), bis: str = Form(""), tr_folgetag: str = Form("")):
    inhalt = await datei.read()
    if bis:
        try:
            date.fromisoformat(bis[:10])
        except ValueError:
            raise HTTPException(422, "Stichtag ungueltig")
    try:
        erg = await asyncio.to_thread(next_import.importiere, inhalt, bis or None, tr_folgetag in ("1", "true", "on"))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(422, f"Import fehlgeschlagen: {e}")
    sensoren_aktualisieren()
    return erg


# ---------------------------------------------------------------- Banken (FinTS)

def _bank_oder_404(bank_id):
    try:
        return fints_sync.bank_laden(bank_id)
    except KeyError:
        raise HTTPException(404, "Bank nicht gefunden")


@app.post("/api/banken/{bank_id}/csv")
async def bank_csv(bank_id: int, datei: UploadFile = File(...), konto: str = Form(""), nur_einnahmen: str = Form(""),
                   von: str = Form(""), bis: str = Form("")):
    """Altbestand aus einer CSV-Datei (z. B. Banking4-Export) zur Durchsicht – wenn die Bank per FinTS nicht weit
    genug zurückliefert. Nichts wird direkt übernommen."""
    _bank_oder_404(bank_id)
    inhalt = await datei.read()
    if len(inhalt) > 30_000_000:
        raise HTTPException(413, "Datei zu groß (höchstens 30 MB)")
    for tag in (von, bis):
        if tag:
            try:
                date.fromisoformat(tag[:10])
            except ValueError:
                raise HTTPException(422, "Datum ungültig")
    try:
        return await asyncio.to_thread(fints_sync.csv_nachholen, bank_id, inhalt, konto,
                                       nur_einnahmen in ("1", "true", "on"), von[:10] or None, bis[:10] or None)
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.get("/api/banken")
def banken():
    return {"banken": fints_sync.alle_banken(), "vorlagen": fints_sync.VORLAGEN,
            "produkt_id": fints_sync.produkt_id(), "umbuchung_begriffe": fints_sync.umbuchung_begriffe(),
            "umbuchung_empfaenger": umbuchung.empfaenger(), "umbuchung_eigener_name": umbuchung.eigener_name_aktiv(),
            "konto_inhaber": umbuchung.inhaber(), "ueberweisen_aktiv": ueberweisung.aktiv(), "protokoll": db.einstellung("fints_protokoll") == "1"}


@app.put("/api/banken/einstellungen")
def banken_einstellungen(d: dict = Body(...)):
    if "produkt_id" in d:
        db.setze_einstellung("fints_produkt_id", (d["produkt_id"] or "").strip())
    if "protokoll" in d:
        db.setze_einstellung("fints_protokoll", "1" if d["protokoll"] else "0")
    if "umbuchung_begriffe" in d:
        db.setze_einstellung("umbuchung_begriffe",
                             json.dumps([s.strip().lower() for s in d["umbuchung_begriffe"] if s.strip()]))
    if "umbuchung_empfaenger" in d:
        umbuchung.empfaenger_setzen(d["umbuchung_empfaenger"])
    if "umbuchung_eigener_name" in d:
        db.setze_einstellung("umbuchung_eigener_name", "1" if d["umbuchung_eigener_name"] else "0")
    return banken()


@app.post("/api/banken")
def bank_anlegen(d: dict = Body(...)):
    try:
        b = fints_sync.bank_anlegen(d)
        logos.im_hintergrund()
    except ValueError as e:
        raise HTTPException(422, str(e))
    return fints_sync.bank_oeffentlich(b)


@app.put("/api/banken/{bank_id}")
def bank_aendern(bank_id: int, d: dict = Body(...)):
    _bank_oder_404(bank_id)
    try:
        return fints_sync.bank_oeffentlich(fints_sync.bank_aendern(bank_id, d))
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


@app.delete("/api/banken/{bank_id}")
def bank_loeschen(bank_id: int):
    _bank_oder_404(bank_id)
    fints_sync.bank_loeschen(bank_id)
    return {"ok": True}


@app.post("/api/banken/{bank_id}/auftrag")
def bank_auftrag(bank_id: int, d: dict = Body(...)):
    b = _bank_oder_404(bank_id)
    art = d.get("art")
    if art not in ("einrichten", "abruf", "nachholen", "umsaetze"):
        raise HTTPException(422, "art: einrichten|abruf|nachholen|umsaetze")
    if art == "nachholen" and not d.get("von"):
        raise HTTPException(422, "Startdatum fuer das Nachholen fehlt")
    if not (d.get("pin") or b["pin"]):
        raise HTTPException(422, "PIN fehlt")
    if not fints_sync.abrufbar(b):
        raise HTTPException(422, "Zuerst die FinTS-Produkt-ID eintragen")
    return fints_sync.job_starten(bank_id, art, d.get("pin"), d.get("von"), d.get("bis"),
                                  nur_einnahmen=bool(d.get("nur_einnahmen"))).status()


@app.get("/api/banken/{bank_id}/auftrag")
def bank_auftrag_status(bank_id: int):
    j = fints_sync.job(bank_id)
    return j.status() if j else {"zustand": "keiner"}


@app.post("/api/banken/{bank_id}/tan")
def bank_tan(bank_id: int, d: dict = Body(...)):
    j = fints_sync.job(bank_id)
    if not j or not j.is_alive():
        raise HTTPException(409, "Kein laufender Auftrag")
    if d.get("abbrechen"):
        j.abbrechen()
    elif "empfaenger" in d:
        j.empfaenger_antwort(d["empfaenger"] is True)
    else:
        j.tan_eingeben(str(d.get("tan") or ""))
    return j.status()


# ---------------------------------------------------------------- Überweisen und Umbuchen

@app.get("/api/ueberweisen")
def ueberweisen_daten():
    return ueberweisung.daten()


@app.put("/api/ueberweisen")
def ueberweisen_schalten(d: dict = Body(...)):
    db.setze_einstellung("ueberweisen_aktiv", "1" if d.get("aktiv") is True else "0")
    log.info("Überweisungen %s", "erlaubt" if ueberweisung.aktiv() else "ausgeschaltet")
    return {"aktiv": ueberweisung.aktiv()}


@app.post("/api/ueberweisen/pruefen")
def ueberweisen_pruefen(d: dict = Body(...)):
    """Vor der Bestätigung: Angaben prüfen und so zurückgeben, wie sie an die Bank gehen."""
    try:
        a = ueberweisung.pruefen(d)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    return {**a, "doppelt": ueberweisung.doppelt(a)}


@app.post("/api/ueberweisen")
def ueberweisen(d: dict = Body(...)):
    try:
        return fints_sync.ueberweisung_starten(d).status()
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


@app.post("/api/ueberweisen/konten")
def eigenes_konto(d: dict = Body(...)):
    try:
        ueberweisung.eigenes_konto_merken(d)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    return ueberweisung.daten()


@app.delete("/api/ueberweisen/konten/{iban}")
def eigenes_konto_weg(iban: str):
    ueberweisung.eigenes_konto_loeschen(iban)
    return ueberweisung.daten()


@app.post("/api/aktualisieren")
async def alles_aktualisieren():
    """Zum Aktualisieren gezogen: Trade Republic sofort abrufen, Banken mit gespeicherter PIN im Hintergrund."""
    banken = []
    for r in db.q("SELECT id, name FROM banken WHERE aktiv=1 AND COALESCE(pin,'')<>'' ORDER BY id"):
        if fints_sync.abrufbar(fints_sync.bank_laden(r["id"])):
            banken.append({"id": r["id"], "name": r["name"], **fints_sync.job_starten(r["id"], "abruf").status()})
    try:  # läuft nach der Frist im Hintergrund weiter
        await asyncio.wait_for(asyncio.to_thread(bondora.beim_aktualisieren), 12)
    except asyncio.TimeoutError:
        pass
    tr = None
    if tr_sync.eingerichtet():
        try:
            neue = await asyncio.wait_for(asyncio.to_thread(tr_sync.synchronisiere, False, True), 40)
            for i in neue:
                e = db.q1(auswertung.BASIS_SELECT + "WHERE e.id=?", (i,))
                await asyncio.to_thread(auswertung.ereignis_neue_ausgabe, e)
            k = tr_sync.konfig()
            tr = {"neu": len(neue), "zustand": k["zustand"], "meldung": k.get("letzte_meldung") or ""}
        except asyncio.TimeoutError:
            tr = {"neu": 0, "zustand": "laeuft", "meldung": "Trade Republic antwortet langsam, der Abruf läuft weiter"}
        sensoren_aktualisieren()
    return {"tr": tr, "banken": banken, "bondora": bondora.status() if bondora.eingerichtet() else None}


@app.get("/api/bondora")
def bondora_status():
    return bondora.status()


@app.post("/api/bondora")
def bondora_verbinden(d: dict = Body(...)):
    """{"mail", "passwort", "speichern"}: anmelden und abrufen; gespeichert wird nur bei Erfolg."""
    try:
        bondora.verbinden(str(d.get("mail") or ""), str(d.get("passwort") or ""), bool(d.get("speichern", True)))
    except bondora.Fehler as e:
        raise HTTPException(422, str(e))
    return bondora.status()


@app.post("/api/bondora/abrufen")
def bondora_abrufen():
    bondora.abrufen()
    return bondora.status()


@app.delete("/api/bondora")
def bondora_entfernen():
    bondora.entfernen()
    return bondora.status()


@app.get("/api/nachholen")
def nachholen(bank_id: int = 0):
    return fints_sync.nachholen_liste(bank_id or None)


@app.post("/api/nachholen/uebernehmen")
def nachholen_uebernehmen(d: dict = Body(...)):
    n = fints_sync.nachholen_uebernehmen(d.get("eintraege") or [])
    v = fints_sync.nachholen_verwerfen(d.get("verwerfen") or [])
    sensoren_aktualisieren()
    return {"uebernommen": n, "verworfen": v}


@app.post("/api/admin/zuruecksetzen")
def zuruecksetzen(d: dict = Body(...)):
    """Loescht alle Eintraege. Kategorien, Konten und Einstellungen bleiben erhalten."""
    if (d.get("bestaetigung") or "").strip().upper() != "LÖSCHEN":
        raise HTTPException(422, "Zur Bestaetigung LÖSCHEN eintippen")

    def ausfuehren(c):
        anzahl = c.execute("DELETE FROM eintraege").rowcount
        # Merker fuer einzeln geloeschte TR-Umsaetze verwerfen, damit ein neuer Abruf alles holt
        c.execute("DELETE FROM einstellungen WHERE schluessel LIKE 'geloescht:%'")
        if d.get("regeln_loeschen"):
            c.execute("DELETE FROM regeln")
            c.execute("DELETE FROM einstellungen WHERE schluessel LIKE 'regel_aus:%'")
        return anzahl

    anzahl = db.transaktion(ausfuehren)
    if "tr_import_ab" in d:
        db.setze_einstellung("tr_import_ab", d["tr_import_ab"] or None)
    log.info("Alle Eintraege geloescht (%s)", anzahl)
    sensoren_aktualisieren()
    return {"geloescht": anzahl, "tr_import_ab": db.einstellung("tr_import_ab")}


@app.get("/api/export")
def export_datei(request: Request):
    p = dict(request.query_params)
    stempel = datetime.now().strftime("%Y-%m-%d")
    if p.get("ablage"):
        # Fuer die HA-App auf dem iPhone, wo Downloads aus dem Ingress-Rahmen oft nicht gehen
        os.makedirs("/share/ausgaben", exist_ok=True)
        endung = "csv" if p.get("format") == "csv" else "xlsx"
        pfad = f"/share/ausgaben/ausgaben_{datetime.now().strftime('%Y-%m-%d_%H%M')}.{endung}"
        inhalt = export.csv_text(p).encode("utf-8") if endung == "csv" else export.xlsx(p)
        with open(pfad, "wb") as f:
            f.write(inhalt)
        return {"pfad": pfad}
    if p.get("format") == "csv":
        return Response(export.csv_text(p), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="ausgaben_{stempel}.csv"'})
    return Response(export.xlsx(p),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="ausgaben_{stempel}.xlsx"'})


@app.post("/api/diagnose")
def diagnose_datei(d: dict = Body(default={})):
    """Diagnose-Datei (JSON) mit Einträgen, Einstellungen und Protokoll – ohne Zugangsdaten."""
    jahre = d.get("jahre")
    text = diagnose.erstellen(client=d.get("app") or {}, jahre=int(jahre) if jahre else None,
                              notizen=d.get("notizen", True) is not False, version=addon_version())
    name = f"ausgaben_diagnose_{datetime.now().strftime('%Y-%m-%d_%H%M')}.json"
    if d.get("ablage"):
        os.makedirs("/share/ausgaben", exist_ok=True)
        with open(f"/share/ausgaben/{name}", "w", encoding="utf-8") as f:
            f.write(text)
        return {"pfad": f"/share/ausgaben/{name}"}
    return Response(text, media_type="application/json; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


@app.get("/api/kurs")
def kurs(waehrung_code: str, datum: str = ""):
    return {"kurs": waehrung.kurs(datum or date.today().isoformat(), waehrung_code)}


# ---------------------------------------------------------------- Frontend

@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC, "index.html"), headers={"Cache-Control": "no-cache"})


ADDON_ORDNER = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def addon_version():
    """Version aus config.yaml (im Container neben dem app-Ordner)."""
    import re as _re
    try:
        m = _re.search(r'^version:\s*"?([^"\n]+)"?', open(os.path.join(ADDON_ORDNER, "config.yaml"), encoding="utf-8").read(), _re.M)
        return m.group(1).strip() if m else "?"
    except OSError:
        return "?"


def changelog():
    """CHANGELOG.md als Liste [{version, punkte}] (neueste zuerst)."""
    try:
        text = open(os.path.join(ADDON_ORDNER, "CHANGELOG.md"), encoding="utf-8").read()
    except OSError:
        return []
    eintraege = []
    for zeile in text.splitlines():
        if zeile.startswith("## "):
            eintraege.append({"version": zeile[3:].strip(), "punkte": []})
        elif eintraege and zeile.startswith("- "):
            eintraege[-1]["punkte"].append(zeile[2:].strip())
        elif eintraege and zeile.startswith("  ") and eintraege[-1]["punkte"]:
            eintraege[-1]["punkte"][-1] += " " + zeile.strip()
    return eintraege


@app.get("/api/version")
def version_info():
    aktualisierung.neuerungen_nachladen()
    return {"version": addon_version(), "aenderungen": changelog(), "update": aktualisierung.oeffentlich()}


@app.post("/api/update/pruefen")
async def update_pruefen():
    await asyncio.to_thread(aktualisierung.pruefen, True)
    return aktualisierung.oeffentlich()


@app.post("/api/update/installieren")
def update_installieren(d: dict = Body(default={})):
    try:
        aktualisierung.installieren(bool(d.get("backup")))
    except RuntimeError as e:
        raise HTTPException(409, str(e)) from e
    return aktualisierung.oeffentlich()


def _app_version():
    import re as _re
    m = _re.search(r"\?v=(\d+)", open(os.path.join(STATIC, "index.html")).read())
    return m.group(1) if m else "0"


@app.get("/sw.js")
def service_worker():
    text = open(os.path.join(STATIC, "sw.js")).read().replace("__VERSION__", _app_version())
    return Response(text, media_type="application/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/zertifikat.crt")
def zertifikat():
    return Response(tls.ca_pem(), media_type="application/x-x509-ca-cert",
                    headers={"Content-Disposition": 'attachment; filename="Ausgaben-Zertifikat.crt"'})


@app.get("/api/https")
def https_status():
    return tls.status()


@app.put("/api/https")
def https_setzen(d: dict = Body(...)):
    tls.eigene_setzen(d.get("eigene") or [])
    return tls.status()


app.mount("/static", StaticFiles(directory=STATIC), name="static")


async def _server_starten():
    """HTTP auf 8099 (Ingress und direkter Port) und HTTPS auf 8443 (Web-App mit Offline-Betrieb)."""
    zertifikat, schluessel = tls.sicherstellen()
    http = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=8099, log_level="warning", proxy_headers=False))
    https = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=tls.PORT, log_level="warning", proxy_headers=False,
                                          lifespan="off", ssl_certfile=zertifikat, ssl_keyfile=schluessel))
    https.config.load()
    tls.ssl_kontext = https.config.ssl
    await asyncio.gather(http.serve(), https.serve())


if __name__ == "__main__":
    asyncio.run(_server_starten())
