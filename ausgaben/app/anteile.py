"""Eigenanteil: Ausgaben, von denen nur ein Teil auf einen selbst entfaellt (z. B. geteiltes Abo).

Je Eintrag steht in eintraege.anteil der Faktor (0..1) des eigenen Anteils; NULL heisst
"noch nicht geprueft", 1 heisst voller Betrag. Auswertungen rechnen mit betrag_eur * anteil.
Regeln je Haendler (Tabelle anteil_regeln) setzen den Anteil fuer neue Eintraege automatisch,
entweder als Bruchteil (1/6, 50 %) oder als fester Betrag (2,67).

Dritte Art "ha": der eigene Anteil kommt als Betrag aus Home Assistant (Summe einer oder mehrerer Entitaeten,
z. B. die Ladekosten der eigenen Autos im Vormonat). Die App liest die Werte regelmaessig und merkt sie sich je
Monat (ha_monatswerte, Monat = Vormonat zum Lesezeitpunkt). Eine Buchung bekommt den Wert fuer den Monat vor
ihrem Buchungsmonat (Tibber-Abbuchung im Dezember -> Ladekosten November). Bis der Wert da ist, bleibt der Anteil
offen (NULL = voller Betrag). anteil_info haelt fest, woher der Anteil stammt; eine Aenderung von Hand loescht es,
dann fasst die App den Eintrag nicht mehr an.
"""
import json
import logging
import os
import re
from datetime import date, datetime, timedelta
from fractions import Fraction

import httpx

from . import db, kategorisierung

log = logging.getLogger("ausgaben.anteile")
CORE = os.environ.get("AUSGABEN_CORE", "http://supervisor/core/api")
ENTITAET = re.compile(r"^[a-z_]+\.[a-z0-9_]+$")


def lesen(text):
    """'1/6' -> ('bruch', 0.1667); '50 %' -> ('bruch', 0.5); '2,67' -> ('betrag', 2.67); '' -> None."""
    t = (text or "").strip().replace("€", "").replace(" ", "").replace(",", ".")
    if not t:
        return None
    m = re.fullmatch(r"(\d+)/(\d+)", t)
    if m:
        z, n = int(m.group(1)), int(m.group(2))
        if n == 0 or z > n or z == 0:
            raise ValueError("Bruch zwischen 1/n und 1/1 angeben, z. B. 1/6")
        return "bruch", z / n
    m = re.fullmatch(r"(\d+(?:\.\d+)?)%", t)
    if m:
        p = float(m.group(1))
        if not 0 < p <= 100:
            raise ValueError("Prozent zwischen 1 und 100 angeben")
        return "bruch", p / 100
    try:
        w = float(t)
    except ValueError:
        raise ValueError("Anteil als Bruch (1/6), Prozent (50 %) oder Betrag (2,67) angeben")
    if w <= 0:
        raise ValueError("Betrag muss größer als 0 sein")
    return "betrag", round(w, 2)


def faktor(art, wert, betrag):
    if art == "bruch":
        return min(1.0, max(0.0, wert))
    if not betrag:
        return 1.0
    return min(1.0, round(wert, 2) / abs(betrag))


def text(art, wert, ha_entitaeten=None):
    if art == "ha":
        n = len([x for x in (ha_entitaeten or "").split(",") if x])
        return f"aus Home Assistant ({n} {'Wert' if n == 1 else 'Werte'})"
    if art == "betrag":
        return f"{wert:.2f}".replace(".", ",") + " €"
    f = Fraction(wert).limit_denominator(12)
    if abs(float(f) - wert) < 1e-6 and f.denominator > 1:
        return f"{f.numerator}/{f.denominator}"
    return f"{wert * 100:g} %".replace(".", ",")


def schluessel(e):
    return kategorisierung.normalisiere(e.get("haendler_roh") or e.get("bezeichnung") or "")


def _passt(muster, s):
    return bool(s) and (s == muster or s.startswith(muster + " "))


def regel_fuer(e, regeln=None):
    s = schluessel(e)
    for r in regeln if regeln is not None else alle_regeln():
        if _passt(r["muster"], s):
            return r
    return None


def alle_regeln():
    return db.q("SELECT * FROM anteil_regeln ORDER BY LENGTH(muster) DESC")


# Aus Next übernommene Einträge enthalten schon den eigenen Betrag: Regeln fassen sie nie an, nur eine Änderung am Eintrag selbst
OHNE_NEXT = "COALESCE(quelle,'') <> 'next'"


def neue_anwenden():
    """Setzt den Anteil fuer alle noch ungeprueften Eintraege. Gibt die Zahl geaenderter Eintraege zurueck."""
    offen = db.q("SELECT id, datum, quelle, betrag, haendler_roh, bezeichnung FROM eintraege WHERE anteil IS NULL")
    if not offen:
        return 0
    regeln = alle_regeln()
    werte = []
    for e in offen:
        r = regel_fuer(e, regeln) if regeln and e["quelle"] != "next" else None
        if r and r["art"] != "ha" and r["ab"] and e["datum"][:10] < r["ab"]:
            r = None  # nachgeholter Umsatz aus der Zeit vor der Regel
        if r and r["art"] == "ha":
            continue  # kommt aus Home Assistant, sobald der Monatswert da ist (ha_anwenden)
        werte.append((faktor(r["art"], r["wert"], e["betrag"]) if r else 1.0, e["id"]))
    db.transaktion(lambda c: c.executemany("UPDATE eintraege SET anteil=? WHERE id=?", werte))
    if any(r["art"] == "ha" for r in regeln):
        ha_anwenden()
    return sum(1 for f, _ in werte if f < 1)


def regel_setzen(e, art, wert, rueckwirkend=False):
    """Regel fuer den Haendler dieses Eintrags anlegen oder aendern.

    Die Regel gilt fuer neue Eintraege. Bestehende Eintraege behalten ihren gespeicherten Anteil,
    ausser denen ab dem Datum dieses Eintrags (z. B. bereits gebuchte spaetere Monate).
    Mit rueckwirkend=True werden alle Eintraege des Haendlers umgestellt. Eintraege aus Next bleiben immer, wie sie sind.
    """
    muster = schluessel(e)
    if not muster:
        raise ValueError("Für diesen Eintrag lässt sich kein Händler erkennen")
    name = e.get("bezeichnung") or e.get("haendler_roh") or muster
    db.x("INSERT INTO anteil_regeln(muster, name, art, wert, geaendert, ab) VALUES (?,?,?,?,?,?) "
         "ON CONFLICT(muster) DO UPDATE SET art=excluded.art, wert=excluded.wert, name=excluded.name, "
         "geaendert=excluded.geaendert, ha_entitaeten=NULL, ab=excluded.ab",
         (muster, name, art, wert, db.jetzt_iso(), None if rueckwirkend else e["datum"][:10]))
    sql, args = f"SELECT id, betrag, haendler_roh, bezeichnung FROM eintraege WHERE {OHNE_NEXT}", ()
    if not rueckwirkend:
        sql, args = sql + " AND datum >= ?", (e["datum"],)
    werte = [(faktor(art, wert, x["betrag"]), x["id"]) for x in db.q(sql, args) if _passt(muster, schluessel(x))]
    db.transaktion(lambda c: c.executemany("UPDATE eintraege SET anteil=?, anteil_info=NULL WHERE id=?", werte))
    return muster


def regel_loeschen(rid, rueckwirkend=False):
    r = db.q1("SELECT * FROM anteil_regeln WHERE id=?", (rid,))
    if not r:
        return
    db.x("DELETE FROM anteil_regeln WHERE id=?", (rid,))
    db.x("DELETE FROM ha_monatswerte WHERE muster=?", (r["muster"],))
    if rueckwirkend:
        ids = [(x["id"],) for x in db.q("SELECT id, haendler_roh, bezeichnung FROM eintraege WHERE anteil < 1")
               if _passt(r["muster"], schluessel(x))]
        db.transaktion(lambda c: c.executemany("UPDATE eintraege SET anteil=1 WHERE id=?", ids))


def _next_geteilt(muster):
    return [x["id"] for x in db.q("SELECT id, haendler_roh, bezeichnung FROM eintraege WHERE quelle='next' AND anteil < 1") if _passt(muster, schluessel(x))]


def next_voll(rid):
    """Einträge aus Next zu dieser Regel wieder voll zählen (bis 1.88.0 hat eine Regel sie mit umgestellt). Die Regel bleibt."""
    r = db.q1("SELECT muster FROM anteil_regeln WHERE id=?", (rid,))
    ids = _next_geteilt(r["muster"]) if r else []
    db.transaktion(lambda c: c.executemany("UPDATE eintraege SET anteil=1, anteil_info=NULL WHERE id=?", [(i,) for i in ids]))
    return len(ids)


def regeln_liste():
    aus = [{**r, "text": text(r["art"], r["wert"], r.get("ha_entitaeten")), "next_geteilt": len(_next_geteilt(r["muster"]))} for r in alle_regeln()]
    return sorted(aus, key=lambda r: (r["name"] or r["muster"]).lower())


# ---------------------------------------------------------------- Anteil aus Home Assistant

def _core_get(pfad):
    """GET an die Home-Assistant-API (über den Supervisor). Für Tests austauschbar."""
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        raise RuntimeError("Keine Verbindung zu Home Assistant (nur im Add-on verfügbar)")
    r = httpx.get(f"{CORE}/{pfad}", headers={"Authorization": f"Bearer {token}"}, timeout=10)
    r.raise_for_status()
    return r.json()


def _zahl(zustand):
    try:
        return float(str(zustand).replace(",", "."))
    except (TypeError, ValueError):
        return None


def ha_auswahl():
    """Zahlen-Entitäten aus HA zur Auswahl; Euro-Werte zuerst."""
    aus = []
    for z in _core_get("states"):
        eid, wert = z.get("entity_id", ""), _zahl(z.get("state"))
        if wert is None or eid.split(".")[0] not in ("input_number", "sensor", "number"):
            continue
        attr = z.get("attributes") or {}
        einheit = attr.get("unit_of_measurement") or ""
        euro = einheit in ("€", "EUR") or attr.get("device_class") == "monetary"
        aus.append({"entity_id": eid, "name": attr.get("friendly_name") or eid, "wert": wert, "einheit": einheit, "euro": euro})
    return sorted(aus, key=lambda x: (not x["euro"], x["name"].lower()))


def ha_lesen(entitaeten):
    """Summe der Entitäten → (summe, {entity_id: wert}). Fehler, wenn eine fehlt oder keine Zahl ist."""
    teile = {}
    for eid in entitaeten:
        z = _core_get(f"states/{eid}")
        wert = _zahl(z.get("state"))
        if wert is None:
            raise ValueError(f"{eid} hat gerade keinen Zahlenwert ({z.get('state')})")
        teile[eid] = wert
    return round(sum(teile.values()), 2), teile


def vormonat(tag):
    """'2026-12-21' → '2026-11'."""
    d = date.fromisoformat(str(tag)[:10])
    return (d.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")


def ha_regeln():
    return [r for r in alle_regeln() if r["art"] == "ha"]


def ha_lesen_und_merken(jetzt=None):
    """Werte aller HA-Regeln lesen und als Monatswert (Vormonat) merken; danach anwenden. Fehler nur ins Protokoll."""
    jetzt = jetzt or datetime.now()
    if jetzt.day == 1 and jetzt.hour == 0 and jetzt.minute < 15:
        return 0  # Monatswechsel in HA läuft gerade – Werte erst danach lesen
    monat = vormonat(jetzt.date())
    geaendert = 0
    for r in ha_regeln():
        try:
            summe, teile = ha_lesen([x for x in (r["ha_entitaeten"] or "").split(",") if x])
        except Exception as e:  # noqa: BLE001
            log.info("Anteil aus HA für %s nicht gelesen: %s", r["name"] or r["muster"], e)
            continue
        alt = db.q1("SELECT wert FROM ha_monatswerte WHERE muster=? AND monat=?", (r["muster"], monat))
        if alt and abs(alt["wert"] - summe) < 0.005:
            continue
        db.x("INSERT INTO ha_monatswerte(muster, monat, wert, teile, stand) VALUES (?,?,?,?,?) "
             "ON CONFLICT(muster, monat) DO UPDATE SET wert=excluded.wert, teile=excluded.teile, stand=excluded.stand",
             (r["muster"], monat, summe, json.dumps(teile), jetzt.isoformat(timespec="seconds")))
        geaendert += 1
    if geaendert:
        ha_anwenden()
    return geaendert


def ha_anwenden():
    """Anteil für Einträge mit HA-Regel setzen: noch offene und bisher automatisch gesetzte (ab Regelbeginn)."""
    werte = []
    for r in ha_regeln():
        monate = {m["monat"]: m["wert"] for m in db.q("SELECT monat, wert FROM ha_monatswerte WHERE muster=?", (r["muster"],))}
        for e in db.q("SELECT id, datum, betrag, haendler_roh, bezeichnung, anteil, anteil_info FROM eintraege "
                      f"WHERE (anteil IS NULL OR anteil_info LIKE 'HA %') AND betrag > 0 AND {OHNE_NEXT}"):
            if not _passt(r["muster"], schluessel(e)):
                continue
            if r["ab"] and e["datum"][:10] < r["ab"]:
                if e["anteil"] is None:
                    werte.append((1.0, None, e["id"]))  # älter als die Regel: voller Betrag wie bisher
                continue
            m = vormonat(e["datum"])
            if m not in monate:
                continue  # Wert für diesen Monat (noch) nicht bekannt
            f = min(1.0, max(0.0, monate[m] / e["betrag"]))
            info = f"HA {m}: {monate[m]:.2f}"
            if e["anteil"] is None or abs(e["anteil"] - f) > 1e-9 or e["anteil_info"] != info:
                werte.append((f, info, e["id"]))
    if werte:
        db.transaktion(lambda c: c.executemany("UPDATE eintraege SET anteil=?, anteil_info=? WHERE id=?", werte))
    return len(werte)


def ha_regel_setzen(e, entitaeten):
    """HA-Regel für den Händler dieses Eintrags; gilt ab dessen Datum. Liest sofort den aktuellen Vormonatswert."""
    muster = schluessel(e)
    if not muster:
        raise ValueError("Für diesen Eintrag lässt sich kein Händler erkennen")
    entitaeten = [x.strip() for x in entitaeten if x and x.strip()]
    if not entitaeten or not all(ENTITAET.match(x) for x in entitaeten):
        raise ValueError("Bitte mindestens einen Wert aus Home Assistant wählen")
    summe, _ = ha_lesen(entitaeten)  # Fehler (nicht erreichbar, kein Zahlenwert) gleich melden
    name = e.get("bezeichnung") or e.get("haendler_roh") or muster
    # ersetzt jede Regel, die bisher für diesen Eintrag galt (z. B. ein fester Betrag unter kürzerem Muster)
    for r in alle_regeln():
        if r["muster"] != muster and _passt(r["muster"], muster):
            db.x("DELETE FROM anteil_regeln WHERE id=?", (r["id"],))
    db.x("INSERT INTO anteil_regeln(muster, name, art, wert, geaendert, ha_entitaeten, ab) VALUES (?,?,?,?,?,?,?) "
         "ON CONFLICT(muster) DO UPDATE SET art=excluded.art, wert=excluded.wert, name=excluded.name, "
         "geaendert=excluded.geaendert, ha_entitaeten=excluded.ha_entitaeten, ab=excluded.ab",
         (muster, name, "ha", 0, db.jetzt_iso(), ",".join(entitaeten), e["datum"][:10]))
    # dieser Eintrag (und spätere) werden neu berechnet, auch wenn ihr Anteil von Hand gesetzt war
    ids = [(x["id"],) for x in db.q(f"SELECT id, haendler_roh, bezeichnung FROM eintraege WHERE datum >= ? AND {OHNE_NEXT}", (e["datum"][:10],))
           if _passt(muster, schluessel(x))]
    db.transaktion(lambda c: c.executemany("UPDATE eintraege SET anteil=NULL, anteil_info=NULL WHERE id=?", ids))
    db.x("DELETE FROM ha_monatswerte WHERE muster=?", (muster,))
    ha_lesen_und_merken()
    ha_anwenden()
    return muster, summe
