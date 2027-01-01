"""Abruf der Trade-Republic-Umsaetze ueber pytr (inoffizielle WebSocket-API).

Zugangsdaten (Telefonnummer, optional PIN), Startdatum, Intervall und Aktiv-Schalter liegen wie
bei den FinTS-Banken in der Add-on-Datenbank und werden in der App gepflegt (Mehr -> Banken).
Die Sitzungs-Cookies legt pytr im pytr-Verzeichnis ab (Standard /homeassistant/pytr/.pytr).
"""
import asyncio
import fnmatch
import json
import logging
import os
import re
import threading
from collections import Counter
from datetime import datetime, timedelta, timezone

from . import db, depotverlauf, kategorisierung, kontostand, waehrung
from .einstellungen import optionen

log = logging.getLogger("ausgaben.tr")

STANDARD_TYPEN = ["CARD_*", "BANK_TRANSACTION_OUTGOING", "*DIRECT_DEBIT*", "PAYMENT_OUTBOUND*"]
STANDARD_IGNORIEREN = ["CARD_VERIFICATION"]
ABBRUCH_STATUS = {"CANCELED", "CANCELLED", "FAILED", "DECLINED", "REJECTED", "REVERSED"}
MAX_SEITEN = 60

_sync_lock = threading.Lock()
status = {"zustand": "unbekannt", "letzter_abruf": None, "letzte_meldung": "", "neu_letzter_abruf": 0,
          "typen_letzter_abruf": {}}
umsaetze_status = {"zustand": "inaktiv", "gelesen": 0, "meldung": "", "phase": ""}
_funde = None  # gefundene frühere Einnahmen bis zur Übernahme
login_status = {"zustand": "inaktiv", "meldung": ""}
_login_api = None
nach_abruf = None  # Rueckruf aus main.py: nach_abruf(liste_neuer_eintrag_ids)


def _telefon_normalisieren(tel):
    tel = re.sub(r"[^\d+]", "", tel or "")
    if tel.startswith("00"):
        tel = "+" + tel[2:]
    elif tel.startswith("0"):
        tel = "+49" + tel[1:]
    elif tel and not tel.startswith("+"):
        tel = "+" + tel
    return tel


def _pytr_dir():
    return os.path.join(optionen()["pytr_verzeichnis"], ".pytr")


def migrieren():
    """Einmalig beim Start: vorhandene Zugangsdaten aus der pytr-Datei (bisheriger Sensor bzw.
    Version 1.1.0 mit Add-on-Optionen) in die App uebernehmen."""
    if db.einstellung("tr_telefon") is not None:
        return
    opt = optionen()
    tel, pin = _telefon_normalisieren(opt.get("tr_telefon")), (opt.get("tr_pin") or "").strip()
    if not tel:
        try:
            with open(os.path.join(_pytr_dir(), "credentials")) as f:
                zeilen = [z.strip() for z in f.read().splitlines()]
            tel, pin = zeilen[0], (zeilen[1] if len(zeilen) > 1 else "")
        except (OSError, IndexError):
            return
    if not tel:
        return
    db.setze_einstellung("tr_telefon", tel)
    db.setze_einstellung("tr_pin", pin)
    if db.einstellung("tr_aktiv") is None:
        db.setze_einstellung("tr_aktiv", "1" if opt.get("tr_aktiv", True) else "0")
    if db.einstellung("tr_intervall") is None:
        db.setze_einstellung("tr_intervall", opt.get("tr_intervall_minuten") or 15)
    log.info("TR-Zugangsdaten aus %s in die App uebernommen", _pytr_dir())


def eingerichtet():
    return bool(db.einstellung("tr_telefon"))


def aktiv():
    return eingerichtet() and db.einstellung("tr_aktiv", "1") == "1"


def intervall():
    try:
        return min(1440, max(5, int(db.einstellung("tr_intervall") or 15)))
    except ValueError:
        return 15


def _maskiert(tel):
    return tel[:6] + " … " + tel[-3:] if len(tel) > 9 else tel


def _ab_iso():
    ab = db.einstellung("tr_import_ab")
    return ab[:19] if ab else None


# Nur Ausgaben: nachgeholte Einnahmen (Zinsen …) stehen nicht in den Next-Daten und dürfen älter sein
_VOR_AB = ("quelle='tr' AND datum < ? AND (kategorie_id IS NULL OR kategorie_id NOT IN "
           "(SELECT id FROM kategorien WHERE einnahme=1))")


def vor_stichtag():
    """Anzahl TR-Eintraege vor „Laufend übernehmen ab“ (z. B. nach einem Abruf vor dem Next-Import)."""
    ab = _ab_iso()
    if not ab:
        return 0
    return db.q1(f"SELECT COUNT(*) n FROM eintraege WHERE {_VOR_AB}", (ab,))["n"]


def vor_stichtag_entfernen():
    """TR-Eintraege vor dem Stichtag loeschen (die Zeit davor kommt aus Next). Gibt die Anzahl zurueck."""
    ab = _ab_iso()
    if not ab:
        return 0
    return db.x(f"DELETE FROM eintraege WHERE {_VOR_AB}", (ab,))[1]


def konfig():
    """Fuer die Web-App, ohne PIN."""
    tel = db.einstellung("tr_telefon") or ""
    zustand = status["zustand"] if tel else "nicht_eingerichtet"
    return {**status, "zustand": zustand, "eingerichtet": bool(tel),
            "letzter_abruf": status["letzter_abruf"] or db.einstellung("tr_letzter_abruf"), "telefon": tel, "telefon_anzeige": _maskiert(tel),
            "pin_gespeichert": bool(db.einstellung("tr_pin")), "aktiv": aktiv(), "intervall": intervall(),
            "import_ab": db.einstellung("tr_import_ab"), "vor_stichtag": vor_stichtag(), "login": login_status,
            "typen": _typen()[0], "ignorieren": _typen()[1]}


def konfig_speichern(d):
    if "telefon" in d:
        tel = _telefon_normalisieren(d["telefon"])
        if len(tel) < 8:
            raise ValueError("Telefonnummer mit Ländervorwahl eingeben, z. B. +49 170 1234567")
        if tel != db.einstellung("tr_telefon"):
            status.update(zustand="login_noetig", letzte_meldung="Neue Telefonnummer - bitte anmelden")
            login_status.update(zustand="inaktiv", meldung="")
        db.setze_einstellung("tr_telefon", tel)
    if "pin" in d:
        pin = re.sub(r"\s", "", d["pin"] or "")
        if pin and not re.fullmatch(r"\d{4}", pin):
            raise ValueError("Die PIN von Trade Republic hat 4 Ziffern")
        db.setze_einstellung("tr_pin", pin)
    if "aktiv" in d:
        db.setze_einstellung("tr_aktiv", "1" if d["aktiv"] else "0")
    if "intervall" in d:
        db.setze_einstellung("tr_intervall", min(1440, max(5, int(d["intervall"] or 15))))
    if "import_ab" in d:
        ab = (d["import_ab"] or "").strip()
        if ab:
            datetime.fromisoformat(ab)  # ValueError bei Unsinn
        db.setze_einstellung("tr_import_ab", ab or None)
    for schluessel in ("typen", "ignorieren"):
        if schluessel in d:
            db.setze_einstellung(f"tr_{schluessel}", json.dumps([s.strip() for s in d[schluessel] if s.strip()]))
    return konfig()


def entfernen():
    """Zugang trennen: Zugangsdaten und Sitzung loeschen. Uebernommene Eintraege bleiben."""
    tel = db.einstellung("tr_telefon") or ""
    if tel:
        try:
            os.remove(os.path.join(_pytr_dir(), f"cookies.{tel}.txt"))
        except OSError:
            pass
    db.setze_einstellung("tr_telefon", "")
    db.setze_einstellung("tr_pin", "")
    kontostand.entfernen()
    status.update(zustand="unbekannt", letzter_abruf=None, letzte_meldung="", neu_letzter_abruf=0,
                  typen_letzter_abruf={})
    login_status.update(zustand="inaktiv", meldung="")


def _api(pin=None):
    os.environ["HOME"] = optionen()["pytr_verzeichnis"]
    os.makedirs(_pytr_dir(), exist_ok=True)
    from pytr.api import TradeRepublicApi  # nach HOME, weil pytr den Pfad beim Import festlegt
    tel = db.einstellung("tr_telefon") or ""
    # Ohne PIN reicht ein Platzhalter: Fuer das Fortsetzen der Sitzung braucht pytr nur die Cookies.
    return TradeRepublicApi(phone_no=tel, pin=pin or db.einstellung("tr_pin") or "0000",
                            save_cookies=True, use_v2_login=True)


def _typen():
    roh_t, roh_i = db.einstellung("tr_typen"), db.einstellung("tr_ignorieren")
    return (json.loads(roh_t) if roh_t else STANDARD_TYPEN,
            json.loads(roh_i) if roh_i else STANDARD_IGNORIEREN)


def _passt(typ, muster):
    return any(fnmatch.fnmatchcase(typ, m) for m in muster)


async def _timeline(tr, grenze, max_seiten=MAX_SEITEN):
    items, after = [], None
    for _ in range(max_seiten):
        sub_id = await tr.timeline_transactions(after)
        while True:
            _sid, sub, resp = await asyncio.wait_for(tr.recv(), 30)
            if sub.get("type") == "timelineTransactions":
                break
        await tr.unsubscribe(sub_id)
        seite = resp.get("items", [])
        items.extend(seite)
        umsaetze_status["gelesen"] += len(seite)
        try:
            kontostand.tr_umsaetze(seite, ABBRUCH_STATUS)
        except Exception:  # noqa: BLE001 - die Umsatzliste darf den Abruf nicht stören
            log.exception("TR-Umsatzliste")
        after = (resp.get("cursors") or {}).get("after")
        if not after or not seite:
            break
        if _zeit(seite[-1]["timestamp"]) < grenze:
            break
    await _guthaben(tr)
    await _depot(tr)
    try:
        await tr.close()
    except Exception:  # noqa: BLE001
        pass
    return items


async def _guthaben(tr):
    """Guthaben in derselben Verbindung mitnehmen; ein Fehler hier stört den Umsatzabruf nicht."""
    try:
        sub_id = await tr.cash()
        while True:
            _sid, sub, resp = await asyncio.wait_for(tr.recv(), 10)
            if sub.get("type") == "cash":
                break
        kontostand.tr_merken(resp)
        await tr.unsubscribe(sub_id)
    except Exception as e:  # noqa: BLE001
        log.warning("TR-Guthaben nicht abrufbar: %s", str(e)[:200] or e.__class__.__name__)


# Anleihen notieren in Prozent, der Kaufkurs kommt aber je Euro Nennwert
_ANLEIHE = re.compile(r"\b(jan|feb|mär|mar|apr|mai|may|jun|jul|aug|sep|okt|oct|nov|dez|dec)[a-zäé]*\.?\s+20\d\d", re.IGNORECASE)


def _kurs_bereinigt(kurs, kaufkurs, name, typ):
    anleihe = "bond" in typ.lower() or bool(_ANLEIHE.search(name))
    # Der Vergleich schützt Fonds, die nur wie eine Anleihe heißen („… Dec 2028“)
    return kurs / 100 if anleihe and (not kaufkurs or kurs > 20 * kaufkurs) else kurs


async def _antworten(tr, offen, art, fertig=None):
    """Antworten zu den Anfragen `offen` ({id: position}) sammeln; ein Fehler betrifft nur seine Position.
    `fertig` mitgeben, wenn bei einem Abbruch das schon Gelesene zählen soll."""
    fertig = [] if fertig is None else fertig
    while offen:
        try:
            sid, sub, resp = await tr.recv()
        except ValueError as e:  # pytr.TradeRepublicError
            if offen.pop(getattr(e, "subscription_id", None), None) is None:
                raise
            continue
        if sub.get("type") == art and sid in offen:
            fertig.append((offen.pop(sid), resp))
            await tr.unsubscribe(sid)
    return fertig


async def _depot(tr):
    """Wertpapiere und Kurse in derselben Verbindung mitnehmen; ein Fehler hier stört den Umsatzabruf nicht."""
    if not hasattr(tr, "compact_portfolio"):
        return
    try:
        await asyncio.wait_for(_depot_lesen(tr), 25)
    except Exception as e:  # noqa: BLE001
        log.warning("TR-Depot nicht abrufbar: %s", str(e)[:200] or e.__class__.__name__)


async def _depot_lesen(tr):
    sid = await tr.compact_portfolio()
    antwort = await _antworten(tr, {sid: None}, "compactPortfolioByType") if sid is not None else []
    if not antwort or "categories" not in antwort[0][1]:  # sonst sähe ein geändertes Format wie ein leeres Depot aus
        raise RuntimeError("keine brauchbare Antwort auf die Depot-Abfrage")
    bekannt, positionen = kontostand.depot_bekannt(), []
    for gruppe in antwort[0][1].get("categories") or []:
        for p in gruppe.get("positions") or []:
            isin, anteile = p.get("isin") or p.get("instrumentId"), float(p.get("netSize") or 0)
            if isin and anteile:
                b = bekannt.get(isin) or {}
                positionen.append({"isin": isin, "anteile": anteile, "kaufkurs": float(p.get("averageBuyIn") or 0) or None, "kurs": None,
                                   "name": b.get("name") or p.get("name") or isin, "boerse": b.get("boerse") or "", "typ": b.get("typ") or ""})
    for p, r in await _antworten(tr, {await tr.instrument_details(p["isin"]): p for p in positionen if not p["boerse"]}, "instrument"):
        plaetze = r.get("exchangeIds") or []
        p.update(name=r.get("shortName") or p["name"], typ=str(r.get("typeId") or ""),
                 boerse="LSX" if "LSX" in plaetze else plaetze[0] if plaetze else "")
    offen = {await tr.ticker(p["isin"], exchange=p["boerse"]): p for p in positionen if p["boerse"]}
    kurse = []
    try:
        await asyncio.wait_for(_antworten(tr, offen, "ticker", kurse), 10)
    except asyncio.TimeoutError:
        log.info("TR-Depot: %d von %d Kursen fehlen", len(offen), len(positionen))
    for p, r in kurse:
        p["kurs"] = _kurs_aus(p, r)
    for p in positionen:
        if p["kurs"] is None:
            p["boerse"] = ""  # Handelsplatz beim nächsten Mal neu erfragen
    kontostand.depot_merken(positionen)


def _kurs_aus(p, r):
    kurs = float(((r.get("last") or {}).get("price")) or ((r.get("bid") or {}).get("price")) or 0)
    return _kurs_bereinigt(kurs, p["kaufkurs"], p["name"], p["typ"]) if kurs else None


async def _verbinden_kurse(tr):
    """Kursverläufe gibt es nur mit einer neueren Protokollversion, als pytr sie beim Verbinden nennt (31); alles andere
    läuft weiter mit 31. Deshalb hier eine eigene Verbindung mit derselben Sitzung, nur zum Lesen."""
    import ssl

    import certifi
    import websockets
    cookies = "; ".join(f"{k.name}={k.value}" for k in tr._websession.cookies if k.domain.endswith("traderepublic.com"))
    ws = await websockets.connect("wss://api.traderepublic.com", ssl=ssl.create_default_context(cafile=certifi.where()),
                                  additional_headers={"Cookie": cookies})
    await ws.send("connect 34 " + json.dumps({"locale": "de", "platformId": "webtrading", "platformVersion": "chrome - 94.0.4606",
                                              "clientId": "app.traderepublic.com", "clientVersion": "5582"}))
    if await ws.recv() != "connected":
        await ws.close()
        raise RuntimeError("Trade Republic lehnt die Verbindung für Kursverläufe ab")
    tr._ws = ws


async def _sammeln(tr, offen, art, sekunden):
    """Wie `_antworten`, aber mit Zeitgrenze: Was bis dahin da ist, zählt."""
    fertig = []
    try:
        await asyncio.wait_for(_antworten(tr, offen, art, fertig), sekunden)
    except asyncio.TimeoutError:
        log.info("TR %s: %d Antworten fehlen", art, len(offen))
    return fertig


def _stueckzahl(ereignis, abrechnung):
    """Stückzahl aus der Abrechnung; das Lesen übernimmt pytr (kennt die verschiedenen Formate)."""
    from pytr.event import Event
    try:
        n = Event.from_dict({"subtitle": "", **ereignis, "details": abrechnung}).shares
        return abs(float(n)) if n else None
    except Exception:  # noqa: BLE001 - dann wird geschätzt
        return None


async def _abrechnungen(tr, items):
    """Trägt bei Käufen, Verkäufen und Übertragungen die Stückzahl als `stueck` ein."""
    offen_items = depotverlauf.braucht_abrechnung(items, ABBRUCH_STATUS)
    genau = 0
    for n in range(0, len(offen_items), 40):
        offen = {await tr.timeline_detail_v2(it["id"]): it for it in offen_items[n:n + 40]}
        for it, r in await _sammeln(tr, offen, "timelineDetailV2", 25):
            it["stueck"] = _stueckzahl(it, r)
            genau += bool(it["stueck"])
    return genau


async def _depot_verlauf(tr, items):
    """Früheren Depotwert nachrechnen (depotverlauf.py) und speichern. Gibt die Anzahl der Tage zurück."""
    genau = await _abrechnungen(tr, items)
    geschaefte = depotverlauf.handel(items, ABBRUCH_STATUS)
    papiere = {p["isin"]: p for p in db.q("SELECT isin, name, boerse, typ, anteile, kaufkurs, kurs FROM depot_positionen")}
    bestand = {i: p["anteile"] for i, p in papiere.items()}
    ab = kontostand.erster_tag(kontostand.DEPOT)
    if not ab:
        raise RuntimeError("Der heutige Depotwert fehlt noch, bitte zuerst Trade Republic abrufen")
    fremd = sorted({h[1] for h in geschaefte} - set(papiere))  # inzwischen verkauft
    for i in fremd:
        papiere[i] = {"isin": i, "name": "", "boerse": "LSX", "typ": "", "kaufkurs": None, "kurs": None}
    if fremd:
        for i, r in await _sammeln(tr, {await tr.instrument_details(i): i for i in fremd}, "instrument", 20):
            plaetze = r.get("exchangeIds") or []
            papiere[i].update(name=r.get("shortName") or "", typ=str(r.get("typeId") or ""),
                              boerse="LSX" if "LSX" in plaetze or not plaetze else plaetze[0])
    await tr.close()
    await _verbinden_kurse(tr)
    antworten = {}
    try:
        fragen = [(i, bereich) for i in papiere for bereich in ("1y", "max")]
        for n in range(0, len(fragen), 40):
            offen = {await tr.subscribe({"type": "aggregateHistoryLight", "range": b, "id": f"{i}.{papiere[i]['boerse'] or 'LSX'}"}): i
                     for i, b in fragen[n:n + 40]}
            for i, r in await _sammeln(tr, offen, "aggregateHistoryLight", 25):
                antworten.setdefault(i, []).append(r)
    finally:
        await tr.close()
    kurse = {}
    for i, liste in antworten.items():
        p = papiere[i]
        kurse[i] = [(t, _kurs_bereinigt(k, p["kaufkurs"], p["name"], p["typ"])) for t, k in depotverlauf.kursreihe(liste)]
    if papiere and not any(kurse.values()):
        raise RuntimeError("Trade Republic liefert gerade keine Kursverläufe")
    werte, ohne, unklar = depotverlauf.nachrechnen(bestand, geschaefte, kurse, {i: p["kurs"] or p["kaufkurs"] for i, p in papiere.items()}, ab)
    log.info("Depotverlauf: %d Geschäfte (%d mit Stückzahl aus der Abrechnung), %d Wertpapiere, davon %d ohne Kursverlauf, "
             "%d mit ungeklärtem Bestand, %d Tage", len(geschaefte), genau, len(papiere), ohne, unklar, len(werte))
    kontostand.frueher_merken(kontostand.DEPOT, werte)
    db.setze_einstellung("depot_verlauf", json.dumps({"geladen": db.jetzt_iso(), "ohne": ohne, "unklar": unklar, "stand": kontostand.DEPOT_RECHNUNG}))
    return len(werte)


def _zeit(ts):
    ts = ts.replace("Z", "+00:00")
    if len(ts) > 5 and ts[-5] in "+-" and ts[-3] != ":":
        ts = ts[:-2] + ":" + ts[-2:]
    return datetime.fromisoformat(ts)


def _grenze(voll=False):
    ab = db.einstellung("tr_import_ab")
    lokal_tz = datetime.now().astimezone().tzinfo
    import_ab = datetime.fromisoformat(ab).replace(tzinfo=lokal_tz) if ab else datetime.now(timezone.utc) - timedelta(days=60)
    if voll:
        return import_ab
    letzter = db.q1("SELECT MAX(datum) d FROM eintraege WHERE quelle='tr'")
    if letzter and letzter["d"]:
        return max(import_ab, datetime.fromisoformat(letzter["d"]).replace(tzinfo=lokal_tz) - timedelta(days=10))
    return import_ab


def synchronisiere(voll=False, manuell=False):
    """Blockierend. Gibt Liste neuer Eintrags-IDs zurueck."""
    if not eingerichtet() or not (manuell or aktiv()):
        return []
    if not _sync_lock.acquire(blocking=False):
        return []
    try:
        try:
            tr = _api()
            if not tr.resume_websession():
                status.update(zustand="login_noetig", letzte_meldung="Sitzung abgelaufen - bitte neu anmelden")
                return []
        except ValueError as e:
            status.update(zustand="login_noetig", letzte_meldung=str(e)[:200])
            return []
        grenze = _grenze(voll)
        items = asyncio.run(asyncio.wait_for(_timeline(tr, grenze), 300))
        neue_ids = _verarbeiten(items, grenze)
        status.update(zustand="ok", letzter_abruf=db.jetzt_iso(), neu_letzter_abruf=len(neue_ids),
                      letzte_meldung=f"{len(items)} Ereignisse gelesen, {len(neue_ids)} neu",
                      typen_letzter_abruf=dict(Counter(i.get("eventType") for i in items)))
        db.setze_einstellung("tr_letzter_abruf", status["letzter_abruf"])
        return neue_ids
    except Exception as e:  # noqa: BLE001
        log.exception("TR-Abruf fehlgeschlagen")
        status.update(zustand="fehler", letzte_meldung=str(e)[:300])
        return []
    finally:
        _sync_lock.release()


def alle_umsaetze_starten(depot=False, einnahmen=False):
    """Die ganze Zeitleiste für die Umsatzliste unter Kontostand holen (Hintergrund); legt keine Einträge an.
    Mit `depot` danach den früheren Depotwert nachrechnen, mit `einnahmen` frühere Einnahmen suchen (einnahmen_vorschau)."""
    global _funde
    if einnahmen:
        _funde = None
    if umsaetze_status["zustand"] != "laeuft":
        umsaetze_status.update(zustand="laeuft", gelesen=0, meldung="", phase="")
        threading.Thread(target=_alle_umsaetze, args=(depot, einnahmen), daemon=True).start()
    return umsaetze_status


async def _zeitleiste_und_depot(tr, depot, einnahmen=False):
    global _funde
    items = await _timeline(tr, datetime(2000, 1, 1, tzinfo=timezone.utc), 1000)
    if einnahmen:
        _funde = _einnahmen_suchen(items)
        return f"{len(_funde)} frühere Einnahmen gefunden" if _funde else "Keine weiteren Einnahmen gefunden"
    if not depot:
        return f"{umsaetze_status['gelesen']} Ereignisse gelesen"
    umsaetze_status["phase"] = "kurse"
    tage = await _depot_verlauf(tr, items)
    return "Verlauf geladen" if tage else "Für die Zeit davor gibt es keine Werte"


def _alle_umsaetze(depot=False, einnahmen=False):
    if not _sync_lock.acquire(timeout=120):
        umsaetze_status.update(zustand="fehler", meldung="Es läuft gerade ein anderer Abruf – bitte gleich noch einmal")
        return
    try:
        umsaetze_status["gelesen"] = 0
        tr = _api()
        if not tr.resume_websession():
            status.update(zustand="login_noetig", letzte_meldung="Sitzung abgelaufen - bitte neu anmelden")
            umsaetze_status.update(zustand="login_noetig", meldung="Anmeldung bei Trade Republic abgelaufen")
            return
        meldung = asyncio.run(asyncio.wait_for(_zeitleiste_und_depot(tr, depot, einnahmen), 1200))
        umsaetze_status.update(zustand="fertig", meldung=meldung)
    except Exception as e:  # noqa: BLE001
        log.exception("TR-Umsätze")
        umsaetze_status.update(zustand="fehler", meldung=str(e)[:200] or "Trade Republic antwortet nicht")
    finally:
        _sync_lock.release()


def _handeintrag_gleich(betrag, datum):
    tag = datetime.fromisoformat(datum).date()
    r = db.q1("SELECT id FROM eintraege WHERE quelle='manuell' AND ABS(betrag - ?) < 0.005 AND datum >= ? AND datum < ? "
              "ORDER BY ABS(julianday(datum) - julianday(?)) LIMIT 1",
              (betrag, (tag - timedelta(days=2)).isoformat(), (tag + timedelta(days=3)).isoformat(), datum))
    return r["id"] if r else None


def _ist_ertrag(it, typ):
    """Zinsen und Dividenden. Der Ereignistyp fehlt bei manchen Einträgen, dann entscheiden Titel und Untertitel."""
    return typ == "CREDIT" or any(w in typ for w in ("INTEREST", "DIVIDEND", "CORPORATE_ACTION")) or \
        (it.get("title") or "").strip().lower() == "zinsen" or "dividende" in (it.get("subtitle") or "").lower()


def _einnahme(it, typ):
    """Eingehende Überweisung, Zinsen oder Dividende, die eine Einnahme-Kategorie erkennt (z. B. Gehalt) – sonst None."""
    wert = (it.get("amount") or {}).get("value")
    if not (isinstance(wert, (int, float)) and wert > 0):
        return None
    if not kategorisierung.einnahmen_erfassen():
        return None
    if not any(w in typ.upper() for w in ("INCOMING", "INBOUND")) and not _ist_ertrag(it, typ.upper()):
        return None
    return kategorisierung.einnahme_kategorie(it.get("title"), it.get("subtitle"))


def _einnahmen_suchen(items):
    """Frühere Einnahmen aus der ganzen Zeitleiste, die noch nicht erfasst sind (auch nicht von Hand oder über eine Bank)."""
    funde = []
    for it in items:
        k, ref = _einnahme(it, it.get("eventType") or ""), f'tr:{it.get("id")}'
        if not k or it.get("deleted") or it.get("hidden") or (it.get("status") or "").upper() in ABBRUCH_STATUS:
            continue
        if db.q1("SELECT 1 FROM eintraege WHERE quelle_ref=?", (ref,)) or db.einstellung(f"geloescht:{ref}"):
            continue
        tag, betrag = _zeit(it["timestamp"]).astimezone().date(), round(float(it["amount"]["value"]), 2)
        if db.q1("SELECT 1 FROM eintraege WHERE quelle<>'tr' AND ABS(betrag + ?) < 0.005 AND datum >= ? AND datum < ?",
                 (betrag, (tag - timedelta(days=2)).isoformat(), (tag + timedelta(days=3)).isoformat())):
            continue
        funde.append({"it": it, "datum": tag.isoformat(), "betrag": betrag, "kategorie": k["name"]})
    return sorted(funde, key=lambda f: f["datum"])


def einnahmen_vorschau():
    """Was „Frühere Einnahmen holen“ gefunden hat; None = noch nicht gesucht."""
    return None if _funde is None else [{x: f[x] for x in ("datum", "betrag", "kategorie")} for f in _funde]


def einnahmen_uebernehmen(ab):
    """Gefundene Einnahmen ab einem Tag als Einträge anlegen."""
    global _funde
    funde, _funde = _funde or [], None
    with _sync_lock:
        return _verarbeiten([f["it"] for f in funde if f["datum"] >= ab], datetime(2000, 1, 1, tzinfo=timezone.utc))


def _an_sich_selbst(it, typ, wert):
    """Ausgehende Überweisung auf ein eigenes Konto (Kontoinhaber, gemerkter Empfänger, Umbuchungsbegriff)."""
    if wert >= 0 or not any(w in typ.upper() for w in ("OUTGOING", "OUTBOUND")):
        return False
    from . import fints_sync, umbuchung
    text = f'{it.get("title") or ""} {it.get("subtitle") or ""}'.lower()
    return umbuchung.ist_eigenes_konto(it.get("title")) or \
        any(b and b != "trade republic" and b in text for b in fints_sync.umbuchung_begriffe())


def _verarbeiten(items, grenze):
    typen, ignorieren = _typen()
    konto = db.konto_id("auto_tr")
    neue, einnahmen = [], []
    for it in items:
        typ = it.get("eventType") or ""
        einnahme = _einnahme(it, typ)
        if einnahme is None and (not _passt(typ, typen) or _passt(typ, ignorieren)):
            continue
        ref = f'tr:{it.get("id")}'
        st = (it.get("status") or "").upper()
        vorhanden = db.q1("SELECT id, kategorisiert_durch FROM eintraege WHERE quelle_ref=?", (ref,))
        if kategorisierung.bargeld_ignorieren() and kategorisierung.ist_bargeldabhebung(typ, it.get("title"), it.get("subtitle")):
            if vorhanden:  # schon importierte Abhebung entfernen und nicht wieder holen
                db.x("DELETE FROM eintraege WHERE id=?", (vorhanden["id"],))
                db.setze_einstellung(f"geloescht:{ref}", "bargeld")
            continue
        if it.get("deleted") or it.get("hidden") or st in ABBRUCH_STATUS:
            if vorhanden:
                db.x("DELETE FROM eintraege WHERE id=?", (vorhanden["id"],))
            continue
        if not vorhanden and db.einstellung(f"geloescht:{ref}"):
            continue
        if vorhanden:
            db.x("UPDATE eintraege SET quelle_status=? WHERE id=?", (st, vorhanden["id"]))
            continue
        zeit = _zeit(it["timestamp"])
        if zeit < grenze:
            continue
        menge = it.get("amount") or {}
        wert = menge.get("value")
        if not isinstance(wert, (int, float)) or wert == 0:
            continue
        if _an_sich_selbst(it, typ, wert):
            continue
        (einnahmen if einnahme else neue).append({
            **({"kategorie_id": einnahme["id"], "bezeichnung": kategorisierung.einnahme_name(einnahme, it.get("title"), konto), "kategorisiert_durch": "regel",
                "ki_sicherheit": 1.0, "pruefen": 0} if einnahme else {}),
            "datum": zeit.astimezone().replace(tzinfo=None, microsecond=0).isoformat(),
            "betrag": round(-float(wert), 2),  # Ausgaben positiv, Erstattungen negativ
            "waehrung": menge.get("currency") or "EUR",
            "haendler_roh": (it.get("title") or "").strip(),
            "notiz": (it.get("subtitle") or "") if typ != "CARD_TRANSACTION" else "",
            "typ": typ,
            "quelle_ref": ref,
            "quelle_status": st,
        })
    if not neue and not einnahmen:
        return []
    if neue:
        kategorisierung.kategorisiere(neue)
    ids = []
    jetzt = db.jetzt_iso()
    for e in neue + einnahmen:
        dup = _handeintrag_gleich(e["betrag"], e["datum"]) if e["betrag"] > 0 else None
        if dup:
            # z. B. Kassenbon schon von Hand erfasst: nicht doppelt zaehlen lassen, sondern zur Pruefung vorlegen
            e["pruefen"] = 1
            e["notiz"] = f"Mögliches Duplikat von Eintrag {dup} (von Hand erfasst). " + (e.get("notiz") or "")
        waehrung.umrechnen(e)
        neu_id, anz = db.x(
            "INSERT OR IGNORE INTO eintraege(datum, betrag, waehrung, kurs, betrag_eur, kategorie_id, bezeichnung, "
            "notiz, konto_id, quelle, quelle_ref, quelle_status, haendler_roh, pruefen, ki_sicherheit, "
            "kategorisiert_durch, erstellt, geaendert) VALUES (?,?,?,?,?,?,?,?,?,'tr',?,?,?,?,?,?,?,?)",
            (e["datum"], e["betrag"], e["waehrung"], e["kurs"], e["betrag_eur"], e.get("kategorie_id"),
             e.get("bezeichnung") or e["haendler_roh"], e.get("notiz", ""), konto, e["quelle_ref"],
             e["quelle_status"], e["haendler_roh"], e.get("pruefen", 1), e.get("ki_sicherheit"),
             e.get("kategorisiert_durch"), jetzt, jetzt),
        )
        if anz:
            ids.append(neu_id)
    return ids


# ---------------------------------------------------------------- Anmeldung aus der App heraus

def login_starten(pin=None, pin_speichern=False):
    """Startet die v2-Anmeldung. Bestaetigung erfolgt in der Trade-Republic-App."""
    global _login_api
    if not eingerichtet():
        login_status.update(zustand="zugangsdaten_fehlen", meldung="Zuerst Trade Republic einrichten")
        return login_status
    pin = re.sub(r"\s", "", pin or "")
    if pin and pin_speichern:
        konfig_speichern({"pin": pin})
    pin = pin or db.einstellung("tr_pin") or ""
    api = _api(pin)
    try:
        if api.resume_websession():
            login_status.update(zustand="ok", meldung="Sitzung ist noch gültig")
            status.update(zustand="ok")
            return login_status
    except Exception:  # noqa: BLE001
        log.debug("Sitzung nicht fortsetzbar", exc_info=True)
    if not pin:
        login_status.update(zustand="pin_noetig", meldung="PIN eingeben")
        return login_status
    try:
        api.initiate_weblogin()
    except Exception as e:  # noqa: BLE001
        login_status.update(zustand="fehler", meldung=_login_fehlertext(e))
        return login_status
    _login_api = api
    if api.weblogin_needs_authenticator:
        login_status.update(zustand="code_noetig", meldung="Code aus der Authenticator-App eingeben")
    else:
        login_status.update(zustand="warte", meldung="Anmeldung in der Trade-Republic-App bestätigen")
        threading.Thread(target=_login_abschliessen, daemon=True).start()
    return login_status


def _login_fehlertext(e):
    t = str(e) or e.__class__.__name__
    if "PIN" in t.upper() or "401" in t or "INVALID" in t.upper():
        return f"Anmeldung abgelehnt - Telefonnummer oder PIN prüfen ({t[:120]})"
    return t[:300]


def _login_abschliessen(code=None):
    try:
        _login_api.complete_weblogin(code)
        login_status.update(zustand="ok", meldung="Angemeldet")
        status.update(zustand="ok", letzte_meldung="Angemeldet - Abruf startet")
        threading.Thread(target=_abruf_nach_login, daemon=True).start()
    except Exception as e:  # noqa: BLE001
        login_status.update(zustand="fehler", meldung=_login_fehlertext(e))


def _abruf_nach_login():
    ids = synchronisiere(manuell=True)
    if nach_abruf:
        try:
            nach_abruf(ids)
        except Exception:  # noqa: BLE001
            log.exception("Rueckruf nach TR-Abruf")


def login_code(code):
    if login_status["zustand"] != "code_noetig" or _login_api is None:
        return login_status
    _login_abschliessen(code)
    return login_status
