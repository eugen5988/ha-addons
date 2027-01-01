"""Kontostände und Kontoumsätze der verbundenen Banken und von Trade Republic.

Sie kommen beim normalen Umsatzabruf mit (gleiche Anmeldung, kein zusätzlicher Login). Gezeigt werden alle Konten eines
Zugangs, auch solche, deren Umsätze nicht übernommen werden (z. B. Tagesgeld). `zaehlt=0` nimmt ein Konto aus der Summe.
Je Tag bleibt ein Wert in `kontostand_verlauf`. `kontostand_frueher` hält davon getrennt Werte aus der Zeit vor dem ersten
Abruf (Bondora: von dort, Depot: nachgerechnet, siehe depotverlauf.py). Sie erscheinen nur im Verlauf des einzelnen Kontos,
nie im Gesamtvermögen: Dort fehlen die Werte der anderen Konten aus dieser Zeit, die Kurve wäre falsch.

`kontoumsaetze` hält alle gelieferten Buchungen, auch Umbuchungen und Gutschriften, getrennt von den Einträgen: Sie zählen
in keiner Auswertung. `ref` ist gleich `eintraege.quelle_ref`, darüber findet die Anzeige den passenden Eintrag.

Seite „Vermögen“: Jede Zeile gehört zu einer `klasse` (KLASSEN). Eigene Posten (Auto, Kredit …) haben `bank_id=0` und den
Schlüssel „hand:…“; Schulden stehen negativ in `betrag`. `bank_id` NULL heißt Trade Republic.
"""
import calendar
import json
import math
import re
import uuid
from datetime import date, datetime, timedelta

from . import db

SCHEMA = """
CREATE TABLE IF NOT EXISTS kontostaende (
    id INTEGER PRIMARY KEY,
    schluessel TEXT NOT NULL UNIQUE,
    bank_id INTEGER,
    name TEXT NOT NULL DEFAULT '',
    eigener_name TEXT DEFAULT '',
    betrag REAL NOT NULL,
    waehrung TEXT NOT NULL DEFAULT 'EUR',
    stand TEXT,
    abgerufen TEXT NOT NULL,
    zaehlt INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS kontostand_verlauf (
    konto INTEGER NOT NULL,
    tag TEXT NOT NULL,
    betrag REAL NOT NULL,
    PRIMARY KEY (konto, tag)
);
CREATE TABLE IF NOT EXISTS kontostand_frueher (
    konto INTEGER NOT NULL,
    tag TEXT NOT NULL,
    betrag REAL NOT NULL,
    PRIMARY KEY (konto, tag)
);
CREATE TABLE IF NOT EXISTS kontoumsaetze (
    ref TEXT PRIMARY KEY,
    schluessel TEXT NOT NULL,
    datum TEXT NOT NULL,
    betrag REAL NOT NULL,
    waehrung TEXT NOT NULL DEFAULT 'EUR',
    name TEXT NOT NULL DEFAULT '',
    zweck TEXT NOT NULL DEFAULT '',
    art TEXT NOT NULL DEFAULT '',
    iban TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS kontoumsaetze_konto ON kontoumsaetze(schluessel, datum);
CREATE TABLE IF NOT EXISTS depot_positionen (
    isin TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    boerse TEXT NOT NULL DEFAULT '',
    typ TEXT NOT NULL DEFAULT '',
    anteile REAL NOT NULL,
    kaufkurs REAL,
    kurs REAL,
    kurs_vom TEXT
);
"""
TR = "tr"
DEPOT = "tr-depot"
HAND = 0
BONDORA = -1  # bank_id der Konten aus bondora.py
DEPOT_RECHNUNG = 2  # Stand der Berechnung in depotverlauf.py; ältere Ergebnisse werden beim Start verworfen
KLASSEN = ("konto", "anlage", "sachwert", "schuld")


def schema_anlegen():
    db.verbindung().executescript(SCHEMA)
    spalten = {r["name"] for r in db.q("PRAGMA table_info(kontostaende)")}
    if "icon" not in spalten:
        db.x("ALTER TABLE kontostaende ADD COLUMN icon TEXT DEFAULT ''")
    if "rate" not in spalten:  # Schulden: Monatsrate, Tag der Rate, Sollzins in %, ursprünglicher Betrag, nächste Rate
        for s in ("rate REAL NOT NULL DEFAULT 0", "rate_tag INTEGER NOT NULL DEFAULT 1", "zins REAL NOT NULL DEFAULT 0",
                  "anfang REAL", "naechste TEXT"):
            db.x(f"ALTER TABLE kontostaende ADD COLUMN {s}")
    if "basis_tag" not in spalten:  # Guthaben mit Zinsen: Tag, an dem `anfang` von Hand eingetragen wurde
        db.x("ALTER TABLE kontostaende ADD COLUMN basis_tag TEXT")
    if "klasse" not in spalten:
        db.x("ALTER TABLE kontostaende ADD COLUMN klasse TEXT NOT NULL DEFAULT 'konto'")
        # Bis 1.64.0 zählte das Depot nicht mit; jetzt steht es getrennt von den Konten unter „Angelegt“
        db.x("UPDATE kontostaende SET klasse='anlage', zaehlt=1 WHERE schluessel=?", (DEPOT,))
    alt = json.loads(db.einstellung("depot_verlauf") or "{}")
    if alt and alt.get("stand") != DEPOT_RECHNUNG:  # 1.73.0 rechnete bei mehreren Geschäften an einem Tag falsch
        db.x("DELETE FROM kontostand_frueher WHERE konto IN (SELECT id FROM kontostaende WHERE schluessel=?)", (DEPOT,))
        db.setze_einstellung("depot_verlauf", "")


def _bank_schluessel(bank_id, konto):
    return f"bank{bank_id}:{konto}"


def merken(schluessel, name, betrag, waehrung="EUR", stand=None, bank_id=None, klasse="konto"):
    """Aktuellen Stand speichern; eigener Name, „zählt“ und Klasse bleiben erhalten (`klasse` gilt nur beim ersten Mal)."""
    db.x("INSERT INTO kontostaende(schluessel, bank_id, name, betrag, waehrung, stand, abgerufen, klasse) VALUES (?,?,?,?,?,?,?,?) "
         "ON CONFLICT(schluessel) DO UPDATE SET name=excluded.name, betrag=excluded.betrag, waehrung=excluded.waehrung, "
         "stand=excluded.stand, abgerufen=excluded.abgerufen",
         (schluessel, bank_id, name, round(float(betrag), 2), waehrung or "EUR", stand, db.jetzt_iso(), klasse))
    kid = db.q1("SELECT id FROM kontostaende WHERE schluessel=?", (schluessel,))["id"]
    db.x("INSERT INTO kontostand_verlauf(konto, tag, betrag) VALUES (?,?,?) "
         "ON CONFLICT(konto, tag) DO UPDATE SET betrag=excluded.betrag", (kid, date.today().isoformat(), round(float(betrag), 2)))


def frueher_merken(schluessel, werte):
    """werte: {tag: betrag}; ersetzt die bisherigen. Leer ändert nichts."""
    r = db.q1("SELECT id FROM kontostaende WHERE schluessel=?", (schluessel,))
    if not r or not werte:
        return

    def speichern(c):
        c.execute("DELETE FROM kontostand_frueher WHERE konto=?", (r["id"],))
        c.executemany("INSERT INTO kontostand_frueher(konto, tag, betrag) VALUES (?,?,?)", [(r["id"], t, b) for t, b in werte.items()])
    db.transaktion(speichern)


def erster_tag(schluessel):
    """Erster echt erfasster Tag eines Kontos."""
    return db.q1("SELECT MIN(v.tag) t FROM kontostand_verlauf v JOIN kontostaende k ON k.id=v.konto WHERE k.schluessel=?", (schluessel,))["t"]


def konto_verlauf(kid):
    """Verlauf eines einzelnen Kontos: {"punkte": [[tag, betrag], …], "echt_ab", …}; echte Tageswerte gehen vor."""
    r = db.q1("SELECT id, schluessel, bank_id FROM kontostaende WHERE id=?", (kid,))
    if not r:
        raise KeyError("Konto nicht gefunden")
    fortschreiben()
    echt = {x["tag"]: x["betrag"] for x in db.q("SELECT tag, betrag FROM kontostand_verlauf WHERE konto=?", (kid,))}
    ab = min(echt, default="9999")
    # Nachgerechnetes endet am ersten echten Tag; Werte von Bondora füllen auch spätere Lücken
    frueher = {x["tag"]: x["betrag"] for x in db.q("SELECT tag, betrag FROM kontostand_frueher WHERE konto=?", (kid,))
               if x["tag"] < ab or r["bank_id"] == BONDORA}
    info = json.loads(db.einstellung("depot_verlauf") or "{}") if r["schluessel"] == DEPOT else {}
    return {"punkte": [[t, b] for t, b in sorted({**frueher, **echt}.items())], "echt_ab": ab if echt else None,
            "depot": r["schluessel"] == DEPOT, "geschaetzt": bool(frueher) and r["schluessel"] == DEPOT,
            "geladen": info.get("geladen"), "ohne_kurse": info.get("ohne", 0), "unklar": info.get("unklar", 0)}


def _verlauf_loeschen(wo, args):
    for tabelle in ("kontostand_verlauf", "kontostand_frueher"):
        db.x(f"DELETE FROM {tabelle} WHERE konto IN (SELECT id FROM kontostaende WHERE {wo})", args)


def bank_merken(bank_id, konto, saldo):
    """saldo: mt940-Balance von python-fints (Betrag schon mit Vorzeichen). Gibt False zurück, wenn die Bank keinen liefert."""
    menge = getattr(saldo, "amount", None)
    if menge is None or getattr(menge, "amount", None) is None:
        return False
    tag = getattr(saldo, "date", None)
    merken(_bank_schluessel(bank_id, konto["schluessel"]), konto["name"], menge.amount, menge.currency,
           str(tag)[:10] if tag else None, bank_id)
    return True


def tr_merken(antwort):
    """Antwort der TR-Abfrage „cash“: Liste mit amount und currencyId."""
    for i, c in enumerate(antwort if isinstance(antwort, list) else []):
        if isinstance(c, dict) and c.get("amount") is not None:
            merken(TR if i == 0 else f"{TR}{i}", "Guthaben", c["amount"], c.get("currencyId"))


def depot_merken(positionen):
    """positionen: Liste mit isin, name, boerse, typ, anteile, kaufkurs, kurs (None = gerade kein Kurs, dann gilt der letzte)."""
    if not positionen and not db.q1("SELECT 1 FROM kontostaende WHERE schluessel=?", (DEPOT,)):
        return  # kein Depot
    jetzt = db.jetzt_iso()

    def speichern(c):
        alt = {r[0]: (r[1], r[2]) for r in c.execute("SELECT isin, kurs, kurs_vom FROM depot_positionen")}
        c.execute("DELETE FROM depot_positionen")
        for p in positionen:
            kurs, vom = (p["kurs"], jetzt) if p["kurs"] is not None else alt.get(p["isin"], (None, None))
            c.execute("INSERT OR REPLACE INTO depot_positionen(isin, name, boerse, typ, anteile, kaufkurs, kurs, kurs_vom) "
                      "VALUES (?,?,?,?,?,?,?,?)", (p["isin"], p["name"], p["boerse"], p["typ"], p["anteile"], p["kaufkurs"], kurs, vom))
    db.transaktion(speichern)
    merken(DEPOT, "Depot", db.q1("SELECT COALESCE(SUM(ROUND(anteile*kurs, 2)), 0) s FROM depot_positionen")["s"], klasse="anlage")


def depot_bekannt():
    """Name, Handelsplatz und Art je ISIN aus dem letzten Abruf – ändert sich nicht, muss also nicht neu geholt werden."""
    return {r["isin"]: r for r in db.q("SELECT isin, name, boerse, typ FROM depot_positionen WHERE boerse<>''")}


def depot():
    """Positionen nach Wert, mit Gewinn/Verlust gegenüber dem durchschnittlichen Kaufkurs."""
    liste = db.q("SELECT isin, name, anteile, kaufkurs, kurs, kurs_vom FROM depot_positionen")
    for p in liste:
        p["wert"] = None if p["kurs"] is None else round(p["anteile"] * p["kurs"], 2)
        p["einstand"] = round(p["anteile"] * p["kaufkurs"], 2) if p["kaufkurs"] else None
        p["gewinn"] = None if p["wert"] is None or p["einstand"] is None else round(p["wert"] - p["einstand"], 2)
    liste.sort(key=lambda p: -(p["wert"] or 0))
    mit = [p for p in liste if p["gewinn"] is not None]
    return {"positionen": liste, "gewinn": round(sum(p["gewinn"] for p in mit), 2) if mit else None,
            "einstand": round(sum(p["einstand"] for p in mit), 2)}


def _umsaetze_speichern(zeilen):
    """zeilen: (ref, schluessel, datum, betrag, waehrung, name, zweck, art, iban); betrag aus Sicht des Kontos."""
    if not zeilen:
        return 0
    vorher = db.q1("SELECT COUNT(*) n FROM kontoumsaetze")["n"]
    db.transaktion(lambda c: c.executemany(
        "INSERT INTO kontoumsaetze(ref, schluessel, datum, betrag, waehrung, name, zweck, art, iban) VALUES (?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(ref) DO UPDATE SET datum=excluded.datum, betrag=excluded.betrag, name=excluded.name, "
        "zweck=excluded.zweck, art=excluded.art, iban=excluded.iban", zeilen))
    return db.q1("SELECT COUNT(*) n FROM kontoumsaetze")["n"] - vorher


def bank_umsaetze(bank_id, umsaetze):
    """umsaetze: wie aus fints_sync._umsatz, mit gesetzter `ref`. Gibt die Anzahl neuer zurück."""
    return _umsaetze_speichern([
        (u["ref"], _bank_schluessel(bank_id, u["konto"]), u["datum"], round(u["betrag_konto"], 2), u["waehrung"],
         u["gegenpartei"], u["zweck"], u["buchungstext"], u["iban_gegen"]) for u in umsaetze])


def tr_umsaetze(items, abbruch=()):
    """Ereignisse der TR-Zeitleiste mit Betrag; abgebrochene verschwinden wieder."""
    zeilen = []
    for it in items:
        ref, menge = f"tr:{it.get('id')}", it.get("amount") or {}
        if it.get("deleted") or it.get("hidden") or (it.get("status") or "").upper() in abbruch:
            db.x("DELETE FROM kontoumsaetze WHERE ref=?", (ref,))
        elif isinstance(menge.get("value"), (int, float)) and menge["value"]:
            wann = datetime.fromisoformat(re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", it["timestamp"].replace("Z", "+00:00")))
            zeilen.append((ref, TR, wann.astimezone().replace(tzinfo=None, microsecond=0).isoformat(),
                           round(float(menge["value"]), 2), menge.get("currency") or "EUR", (it.get("title") or "").strip(),
                           (it.get("subtitle") or "").strip(), "", ""))
    return _umsaetze_speichern(zeilen)


def hat_umsaetze(bank_id, konto):
    return bool(db.q1("SELECT 1 FROM kontoumsaetze WHERE schluessel=? LIMIT 1", (_bank_schluessel(bank_id, konto),)))


def umsaetze(kid):
    """Alle Buchungen eines Kontos, neueste zuerst, mit dem daraus entstandenen Eintrag (falls es einen gibt)."""
    r = db.q1("SELECT * FROM kontostaende WHERE id=?", (kid,))
    if not r:
        raise KeyError("Konto nicht gefunden")
    if r["schluessel"] == DEPOT:
        return {"bank_id": None, "umsaetze": [], "depot": depot()}
    return {"bank_id": r["bank_id"], "umsaetze": db.q(
        "SELECT u.ref, u.datum, u.betrag, u.waehrung, u.name, u.zweck, u.art, u.iban, e.id eintrag, e.kategorie_id, "
        "e.bezeichnung FROM kontoumsaetze u LEFT JOIN eintraege e ON e.quelle_ref=u.ref "
        "WHERE u.schluessel=? ORDER BY u.datum DESC, u.rowid", (r["schluessel"],))}


def alle_umsaetze():
    """Buchungen aller Konten in einer Liste, neueste zuerst; `konto` = Zeile in `kontostaende`."""
    return {"bank_id": None, "umsaetze": db.q(
        "SELECT u.ref, u.datum, u.betrag, u.waehrung, u.name, u.zweck, u.art, u.iban, e.id eintrag, e.kategorie_id, "
        "e.bezeichnung, k.id konto FROM kontoumsaetze u LEFT JOIN eintraege e ON e.quelle_ref=u.ref "
        "LEFT JOIN kontostaende k ON k.schluessel=u.schluessel ORDER BY substr(u.datum,1,10) DESC, k.id, u.datum DESC, u.rowid")}


def entfernen(bank_id=None):
    """Bank bzw. (ohne bank_id) Trade Republic getrennt."""
    wo, args = ("bank_id=?", (bank_id,)) if bank_id is not None else ("bank_id IS NULL", ())
    _verlauf_loeschen(wo, args)
    db.x(f"DELETE FROM kontostaende WHERE {wo}", args)
    db.x("DELETE FROM kontoumsaetze WHERE schluessel LIKE ?", (f"bank{bank_id}:%" if bank_id is not None else f"{TR}%",))
    if bank_id is None:
        db.x("DELETE FROM depot_positionen")
        db.setze_einstellung("depot_verlauf", "")


def bondora_konto_weg(schluessel):
    _verlauf_loeschen("schluessel=? AND bank_id=?", (schluessel, BONDORA))
    db.x("DELETE FROM kontostaende WHERE schluessel=? AND bank_id=?", (schluessel, BONDORA))


def _zahl(wert, feld, hoechstens=1e10):
    try:
        x = float(wert or 0)
    except (TypeError, ValueError):
        raise ValueError(f"{feld}: bitte eine Zahl eingeben") from None
    if not math.isfinite(x) or abs(x) >= hoechstens:
        raise ValueError(f"{feld}: der Wert ist zu groß")
    return x


def _eigener_posten(d):
    """Eingaben eines eigenen Postens prüfen → Spaltenwerte. Schulden werden negativ gespeichert."""
    klasse = d.get("klasse")
    p = {"name": str(d.get("name") or "").strip()[:60], "klasse": klasse, "icon": str(d.get("icon") or "").strip()[:8],
         "rate": 0, "rate_tag": 1, "zins": 0, "anfang": None, "naechste": None, "basis_tag": None}
    if not p["name"]:
        raise ValueError("Bitte einen Namen eingeben")
    if klasse not in KLASSEN:
        raise ValueError("Unbekannte Art")
    if d.get("betrag") in (None, ""):
        raise ValueError("Bitte einen Betrag eingeben")
    p["betrag"] = _zahl(d["betrag"], "Betrag")
    if klasse == "schuld":
        p["betrag"] = -abs(p["betrag"])
        p["rate"], p["zins"] = abs(_zahl(d.get("rate"), "Monatsrate")), abs(_zahl(d.get("zins"), "Zinssatz", 100))
        p["anfang"] = abs(_zahl(d.get("anfang"), "Ursprünglicher Betrag")) or None
        p["rate_tag"] = min(31, max(1, int(_zahl(d.get("rate_tag"), "Tag der Rate") or 1)))
        if p["rate"]:
            if p["betrag"] and p["rate"] <= -p["betrag"] * p["zins"] / 1200:
                raise ValueError("Die Rate deckt nicht einmal die Zinsen – bitte Rate und Zinssatz prüfen")
            heute = date.today()
            n = _ratentag(heute.year, heute.month, p["rate_tag"])
            p["naechste"] = (n if n > heute else _monat_weiter(n, p["rate_tag"])).isoformat()
    elif klasse in ("konto", "anlage"):
        p["zins"] = abs(_zahl(d.get("zins"), "Zinssatz", 100))
        if p["zins"]:
            p.update(anfang=p["betrag"], basis_tag=date.today().isoformat(), naechste=(date.today() + timedelta(days=1)).isoformat())
    return p


def _ratentag(jahr, monat, tag):
    return date(jahr, monat, min(tag, calendar.monthrange(jahr, monat)[1]))


def _monat_weiter(d, tag, monate=1):
    m = d.month - 1 + monate
    return _ratentag(d.year + m // 12, m % 12 + 1, tag)


def raten_buchen():
    """Schulden mit Monatsrate: Restschuld an jedem fälligen Ratentag um Rate minus Zinsen senken (holt Versäumtes nach)."""
    heute = date.today()
    for r in db.q("SELECT * FROM kontostaende WHERE klasse='schuld' AND rate>0 AND betrag<0 AND naechste<=?", (heute.isoformat(),)):
        betrag, faellig = r["betrag"], date.fromisoformat(r["naechste"])
        while faellig <= heute and betrag < 0:
            betrag = min(0.0, round(betrag * (1 + r["zins"] / 1200) + r["rate"], 2))
            db.x("INSERT INTO kontostand_verlauf(konto, tag, betrag) VALUES (?,?,?) "
                 "ON CONFLICT(konto, tag) DO UPDATE SET betrag=excluded.betrag", (r["id"], faellig.isoformat(), betrag))
            faellig = _monat_weiter(faellig, r["rate_tag"])
        # „naechste“ in der Bedingung: zwei gleichzeitige Aufrufe buchen dieselbe Rate nicht doppelt
        db.x("UPDATE kontostaende SET betrag=?, naechste=?, abgerufen=? WHERE id=? AND naechste=?",
             (betrag, faellig.isoformat(), db.jetzt_iso(), r["id"], r["naechste"]))


def zinsen_buchen():
    """Eigene Guthaben mit Zinssatz: täglicher Zuwachs, sodass nach einem Jahr genau der Zinssatz erreicht ist. Gerechnet wird
    immer ab dem eingetragenen Betrag (`anfang`, `basis_tag`), damit sich Cent-Rundungen nicht aufsummieren."""
    heute = date.today()
    for r in db.q("SELECT * FROM kontostaende WHERE bank_id=0 AND klasse IN ('konto','anlage') AND zins>0 AND anfang>0 AND naechste<=?",
                  (heute.isoformat(),)):
        basis, tag, betrag = date.fromisoformat(r["basis_tag"]), date.fromisoformat(r["naechste"]), r["betrag"]
        while tag <= heute:
            betrag = round(r["anfang"] * (1 + r["zins"] / 100) ** ((tag - basis).days / 365), 2)
            db.x("INSERT INTO kontostand_verlauf(konto, tag, betrag) VALUES (?,?,?) "
                 "ON CONFLICT(konto, tag) DO UPDATE SET betrag=excluded.betrag", (r["id"], tag.isoformat(), betrag))
            tag += timedelta(days=1)
        db.x("UPDATE kontostaende SET betrag=?, naechste=?, abgerufen=? WHERE id=? AND naechste=?",
             (betrag, tag.isoformat(), db.jetzt_iso(), r["id"], r["naechste"]))


def fortschreiben():
    raten_buchen()
    zinsen_buchen()


def schuldenfrei(r):
    """Monat der letzten Rate („JJJJ-MM“) bei gleichbleibender Rate; None ohne Rate, ohne Restschuld oder nach über 100 Jahren."""
    if not r.get("rate") or not r.get("naechste") or r["betrag"] >= 0:
        return None
    rest, zins = -r["betrag"], r["zins"] / 1200
    if zins and r["rate"] <= rest * zins:
        return None
    raten = math.ceil(round(-math.log(1 - rest * zins / r["rate"]) / math.log(1 + zins) if zins else rest / r["rate"], 6))
    return _monat_weiter(date.fromisoformat(r["naechste"]), 1, raten - 1).isoformat()[:7] if raten <= 1200 else None


POSTEN_FELDER = ("name", "betrag", "klasse", "icon", "rate", "rate_tag", "zins", "anfang")


def _posten_speichern(schluessel, p):
    merken(schluessel, p["name"], p["betrag"], bank_id=HAND, klasse=p["klasse"])
    felder = ("klasse", "icon", "rate", "rate_tag", "zins", "anfang", "naechste", "basis_tag")
    db.x(f"UPDATE kontostaende SET {', '.join(f + '=?' for f in felder)} WHERE schluessel=?", (*(p[f] for f in felder), schluessel))


def anlegen(d):
    schluessel = f"hand:{uuid.uuid4().hex}"
    _posten_speichern(schluessel, _eigener_posten(d))
    if d.get("zaehlt") is False:
        db.x("UPDATE kontostaende SET zaehlt=0 WHERE schluessel=?", (schluessel,))


def loeschen(kid):
    r = db.q1("SELECT bank_id FROM kontostaende WHERE id=?", (kid,))
    if not r:
        raise KeyError("Posten nicht gefunden")
    if r["bank_id"] != HAND:
        raise ValueError("Nur eigene Posten lassen sich löschen")
    _verlauf_loeschen("id=?", (kid,))
    db.x("DELETE FROM kontostaende WHERE id=?", (kid,))


def aendern(kid, d):
    fortschreiben()
    r = db.q1("SELECT * FROM kontostaende WHERE id=?", (kid,))
    if not r:
        raise KeyError("Konto nicht gefunden")
    if r["bank_id"] == HAND and any(f in d for f in POSTEN_FELDER):
        p = _eigener_posten({**r, **d})
        if r["basis_tag"] and p["basis_tag"] and (p["betrag"], p["zins"]) == (r["betrag"], r["zins"]):
            p.update({f: r[f] for f in ("anfang", "basis_tag", "naechste")})  # nur umbenannt: Zinsrechnung läuft weiter
        _posten_speichern(r["schluessel"], p)
    elif r["schluessel"] != DEPOT and d.get("klasse") in ("konto", "anlage"):
        db.x("UPDATE kontostaende SET klasse=? WHERE id=?", (d["klasse"], kid))
    if "eigener_name" in d:
        db.x("UPDATE kontostaende SET eigener_name=? WHERE id=?", ((d["eigener_name"] or "").strip()[:60], kid))
    if "zaehlt" in d:
        db.x("UPDATE kontostaende SET zaehlt=? WHERE id=?", (int(bool(d["zaehlt"])), kid))


def uebersicht():
    """Was die Zeile in der Übersicht zeigt: „verfuegbar“, „gesamt“ oder „aus“."""
    e = db.einstellung("kontostand_uebersicht")
    return "aus" if e == "0" else "gesamt" if e == "gesamt" else "verfuegbar"


def zusammenfassung():
    """Für /api/meta: Summen der mitzählenden Euro-Posten (`summe` = verfügbar, `gesamt` = alles abzüglich Schulden)."""
    fortschreiben()
    klassen = {r["klasse"]: round(r["s"], 2) for r in db.q(
        "SELECT klasse, SUM(betrag) s FROM kontostaende WHERE zaehlt=1 AND waehrung='EUR' GROUP BY klasse")}
    r = db.q1("SELECT COUNT(*) n, MIN(CASE WHEN bank_id IS NOT 0 THEN abgerufen END) seit FROM kontostaende WHERE zaehlt=1 AND waehrung='EUR'")
    return {"summe": klassen.get("konto", 0), "gesamt": round(sum(klassen.values()), 2), "klassen": klassen,
            "anzahl": r["n"], "abgerufen": r["seit"], "uebersicht": uebersicht()}


def verlauf():
    """Tageswerte je Klasse: [{"tag", "konto", "anlage", "sachwert", "schuld"}, …]. Fehlt an einem Tag ein Wert, gilt der
    letzte davor. Vor dem ersten Wert eines Postens gilt dieser erste – sonst spränge die Kurve, wenn ein Konto dazukommt."""
    werte, klasse = {}, {}
    for r in db.q("SELECT v.konto, v.tag, v.betrag, k.klasse FROM kontostand_verlauf v JOIN kontostaende k ON k.id=v.konto "
                  "WHERE k.zaehlt=1 AND k.waehrung='EUR' ORDER BY v.tag"):
        werte.setdefault(r["tag"], {})[r["konto"]] = r["betrag"]
        klasse[r["konto"]] = r["klasse"]
    stand = {}
    for tag in werte:
        for konto, betrag in werte[tag].items():
            stand.setdefault(konto, betrag)
    punkte = []
    for tag, neu in werte.items():
        stand.update(neu)
        p = {"tag": tag, **dict.fromkeys(KLASSEN, 0.0)}
        for konto, betrag in stand.items():
            p[klasse[konto]] += betrag
        punkte.append({k: v if k == "tag" else round(v, 2) for k, v in p.items()})
    return punkte


def ausgaben_im_monat():
    """Durchschnitt der letzten bis zu 12 vollen Monate mit Ausgaben; None, wenn es weniger als 3 sind."""
    from . import auswertung
    bis = date.today().replace(day=1)
    r = db.q1(f"SELECT COUNT(DISTINCT substr(e.datum, 1, 7)) n, SUM({auswertung.BETRAG}) s FROM eintraege e "
              f"WHERE e.datum >= ? AND e.datum < ? AND {auswertung.OHNE_AUSGEBLENDETE}",
              (bis.replace(year=bis.year - 1).isoformat(), bis.isoformat()))
    return round(r["s"] / r["n"], 2) if r["n"] >= 3 and r["s"] > 0 else None


def liste():
    """Alle Posten in der Reihenfolge der Zugänge; `betrag` ist None, solange die Bank keinen Stand geliefert hat."""
    fortschreiben()
    da = {r["schluessel"]: r for r in db.q("SELECT * FROM kontostaende ORDER BY id")}
    konten = []

    def zeile(r, bank, konto_id, grund="", gewinn=None):
        ist_depot = r.get("schluessel") == DEPOT
        konten.append({"id": r.get("id"), "bank": bank, "konto_id": konto_id, "name": r["name"],
                       "eigener_name": r.get("eigener_name") or "", "betrag": r.get("betrag"),
                       "waehrung": r.get("waehrung") or "EUR", "stand": r.get("stand"), "abgerufen": r.get("abgerufen"),
                       "zaehlt": bool(r.get("zaehlt", 1)), "grund": grund, "depot": ist_depot,
                       "klasse": r.get("klasse") or "konto", "icon": r.get("icon") or "", "hand": r.get("bank_id") == HAND, "fints": bool(r.get("fints")),
                       "bondora": r.get("bank_id") == BONDORA, "gewinn": depot()["gewinn"] if ist_depot else gewinn,
                       **{f: r.get(f) for f in ("rate", "rate_tag", "zins", "anfang", "naechste", "basis_tag")},
                       "schuldenfrei": schuldenfrei(r) if r.get("klasse") == "schuld" else None})

    if db.einstellung("tr_telefon"):
        for r in [r for r in da.values() if r["bank_id"] is None] or [{"name": "Guthaben"}]:
            zeile(r, "Trade Republic", db.konto_id("auto_tr"))
    for b in db.q("SELECT id, name, konten, konto_id FROM banken ORDER BY id"):
        grund = "Die Bank verlangt dafür jedes Mal eine Freigabe" if db.einstellung(f"saldo_tan_{b['id']}") else ""
        for k in json.loads(b["konten"] or "[]"):
            r = da.get(_bank_schluessel(b["id"], k["schluessel"]))
            zeile({**(r or {}), "name": k["name"], "fints": True}, b["name"], b["konto_id"], "" if r else grund)
    ertrag = {k["schluessel"]: k["ertrag"] for k in json.loads(db.einstellung("bondora_konten") or "[]")}
    for r in da.values():
        if r["bank_id"] == BONDORA:
            zeile(r, "Bondora", None, gewinn=ertrag.get(r["schluessel"]))
    for r in da.values():
        if r["bank_id"] == HAND:
            zeile(r, "", None)
    return {**zusammenfassung(), "konten": konten, "verlauf": verlauf(), "ausgaben_monat": ausgaben_im_monat()}
