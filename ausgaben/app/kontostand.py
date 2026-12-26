"""Kontostände und Kontoumsätze der verbundenen Banken und von Trade Republic.

Sie kommen beim normalen Umsatzabruf mit (gleiche Anmeldung, kein zusätzlicher Login). Gezeigt werden alle Konten eines
Zugangs, auch solche, deren Umsätze nicht übernommen werden (z. B. Tagesgeld). `zaehlt=0` nimmt ein Konto aus der Summe.
Je Tag bleibt ein Wert in `kontostand_verlauf`.

`kontoumsaetze` hält alle gelieferten Buchungen, auch Umbuchungen und Gutschriften, getrennt von den Einträgen: Sie zählen
in keiner Auswertung. `ref` ist gleich `eintraege.quelle_ref`, darüber findet die Anzeige den passenden Eintrag.
"""
import json
import re
from datetime import date, datetime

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


def schema_anlegen():
    db.verbindung().executescript(SCHEMA)


def _bank_schluessel(bank_id, konto):
    return f"bank{bank_id}:{konto}"


def merken(schluessel, name, betrag, waehrung="EUR", stand=None, bank_id=None, zaehlt=1):
    """Aktuellen Stand speichern; eigener Name und „zählt“ bleiben erhalten (`zaehlt` gilt nur beim ersten Mal)."""
    db.x("INSERT INTO kontostaende(schluessel, bank_id, name, betrag, waehrung, stand, abgerufen, zaehlt) VALUES (?,?,?,?,?,?,?,?) "
         "ON CONFLICT(schluessel) DO UPDATE SET name=excluded.name, betrag=excluded.betrag, waehrung=excluded.waehrung, "
         "stand=excluded.stand, abgerufen=excluded.abgerufen",
         (schluessel, bank_id, name, round(float(betrag), 2), waehrung or "EUR", stand, db.jetzt_iso(), zaehlt))
    kid = db.q1("SELECT id FROM kontostaende WHERE schluessel=?", (schluessel,))["id"]
    db.x("INSERT INTO kontostand_verlauf(konto, tag, betrag) VALUES (?,?,?) "
         "ON CONFLICT(konto, tag) DO UPDATE SET betrag=excluded.betrag", (kid, date.today().isoformat(), round(float(betrag), 2)))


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
    """positionen: Liste mit isin, name, boerse, typ, anteile, kaufkurs, kurs (None = gerade kein Kurs, dann gilt der letzte).
    Der Depotwert zählt anfangs nicht in die Summe: Er ist kein verfügbares Geld und schwankt mit den Kursen."""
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
    merken(DEPOT, "Depot", db.q1("SELECT COALESCE(SUM(ROUND(anteile*kurs, 2)), 0) s FROM depot_positionen")["s"], zaehlt=0)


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


def entfernen(bank_id=None):
    """Bank bzw. (ohne bank_id) Trade Republic getrennt."""
    wo, args = ("bank_id=?", (bank_id,)) if bank_id is not None else ("bank_id IS NULL", ())
    db.x(f"DELETE FROM kontostand_verlauf WHERE konto IN (SELECT id FROM kontostaende WHERE {wo})", args)
    db.x(f"DELETE FROM kontostaende WHERE {wo}", args)
    db.x("DELETE FROM kontoumsaetze WHERE schluessel LIKE ?", (f"bank{bank_id}:%" if bank_id is not None else f"{TR}%",))
    if bank_id is None:
        db.x("DELETE FROM depot_positionen")


def aendern(kid, d):
    if not db.q1("SELECT id FROM kontostaende WHERE id=?", (kid,)):
        raise KeyError("Konto nicht gefunden")
    if "eigener_name" in d:
        db.x("UPDATE kontostaende SET eigener_name=? WHERE id=?", ((d["eigener_name"] or "").strip()[:60], kid))
    if "zaehlt" in d:
        db.x("UPDATE kontostaende SET zaehlt=? WHERE id=?", (int(bool(d["zaehlt"])), kid))


def zusammenfassung():
    """Für /api/meta: Summe der mitzählenden Euro-Konten und ältester Abruf."""
    r = db.q1("SELECT COUNT(*) n, COALESCE(SUM(betrag),0) s, MIN(abgerufen) seit FROM kontostaende "
              "WHERE zaehlt=1 AND waehrung='EUR'")
    d = db.q1("SELECT betrag FROM kontostaende WHERE schluessel=? AND zaehlt=0", (DEPOT,))
    return {"summe": round(r["s"], 2), "anzahl": r["n"], "abgerufen": r["seit"],
            "mit_depot": round(r["s"] + d["betrag"], 2) if d else None,
            "uebersicht": db.einstellung("kontostand_uebersicht") != "0"}


def liste():
    """Alle Konten in der Reihenfolge der Zugänge; `betrag` ist None, solange die Bank keinen Stand geliefert hat."""
    da = {r["schluessel"]: r for r in db.q("SELECT * FROM kontostaende ORDER BY id")}
    konten = []

    def zeile(r, bank, konto_id, grund=""):
        konten.append({"id": r.get("id"), "bank": bank, "konto_id": konto_id, "name": r["name"],
                       "eigener_name": r.get("eigener_name") or "", "betrag": r.get("betrag"),
                       "waehrung": r.get("waehrung") or "EUR", "stand": r.get("stand"), "abgerufen": r.get("abgerufen"),
                       "zaehlt": bool(r.get("zaehlt", 1)), "grund": grund, "depot": r.get("schluessel") == DEPOT})

    if db.einstellung("tr_telefon"):
        for r in [r for s, r in da.items() if r["bank_id"] is None] or [{"name": "Guthaben"}]:
            zeile(r, "Trade Republic", db.konto_id("auto_tr"))
    for b in db.q("SELECT id, name, konten, konto_id FROM banken ORDER BY id"):
        grund = "Die Bank verlangt dafür jedes Mal eine Freigabe" if db.einstellung(f"saldo_tan_{b['id']}") else ""
        for k in json.loads(b["konten"] or "[]"):
            r = da.get(_bank_schluessel(b["id"], k["schluessel"]))
            zeile({**(r or {}), "name": k["name"]}, b["name"], b["konto_id"], "" if r else grund)
    return {**zusammenfassung(), "konten": konten}
