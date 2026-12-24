"""Kontostände der verbundenen Banken und von Trade Republic.

Sie kommen beim normalen Umsatzabruf mit (gleiche Anmeldung, kein zusätzlicher Login). Gezeigt werden alle Konten eines
Zugangs, auch solche, deren Umsätze nicht übernommen werden (z. B. Tagesgeld). `zaehlt=0` nimmt ein Konto aus der Summe.
Je Tag bleibt ein Wert in `kontostand_verlauf`.
"""
import json
from datetime import date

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
"""
TR = "tr"


def schema_anlegen():
    db.verbindung().executescript(SCHEMA)


def _bank_schluessel(bank_id, konto):
    return f"bank{bank_id}:{konto}"


def merken(schluessel, name, betrag, waehrung="EUR", stand=None, bank_id=None):
    """Aktuellen Stand speichern; eigener Name und „zählt“ bleiben erhalten."""
    db.x("INSERT INTO kontostaende(schluessel, bank_id, name, betrag, waehrung, stand, abgerufen) VALUES (?,?,?,?,?,?,?) "
         "ON CONFLICT(schluessel) DO UPDATE SET name=excluded.name, betrag=excluded.betrag, waehrung=excluded.waehrung, "
         "stand=excluded.stand, abgerufen=excluded.abgerufen",
         (schluessel, bank_id, name, round(float(betrag), 2), waehrung or "EUR", stand, db.jetzt_iso()))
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


def entfernen(bank_id=None):
    """Bank bzw. (ohne bank_id) Trade Republic getrennt."""
    wo, args = ("bank_id=?", (bank_id,)) if bank_id is not None else ("bank_id IS NULL", ())
    db.x(f"DELETE FROM kontostand_verlauf WHERE konto IN (SELECT id FROM kontostaende WHERE {wo})", args)
    db.x(f"DELETE FROM kontostaende WHERE {wo}", args)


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
    return {"summe": round(r["s"], 2), "anzahl": r["n"], "abgerufen": r["seit"],
            "uebersicht": db.einstellung("kontostand_uebersicht") != "0"}


def liste():
    """Alle Konten in der Reihenfolge der Zugänge; `betrag` ist None, solange die Bank keinen Stand geliefert hat."""
    da = {r["schluessel"]: r for r in db.q("SELECT * FROM kontostaende ORDER BY id")}
    konten = []

    def zeile(r, bank, konto_id, grund=""):
        konten.append({"id": r.get("id"), "bank": bank, "konto_id": konto_id, "name": r["name"],
                       "eigener_name": r.get("eigener_name") or "", "betrag": r.get("betrag"),
                       "waehrung": r.get("waehrung") or "EUR", "stand": r.get("stand"), "abgerufen": r.get("abgerufen"),
                       "zaehlt": bool(r.get("zaehlt", 1)), "grund": grund})

    if db.einstellung("tr_telefon"):
        for r in [r for s, r in da.items() if r["bank_id"] is None] or [{"name": "Guthaben"}]:
            zeile(r, "Trade Republic", db.konto_id("auto_tr"))
    for b in db.q("SELECT id, name, konten, konto_id FROM banken ORDER BY id"):
        grund = "Die Bank verlangt dafür jedes Mal eine Freigabe" if db.einstellung(f"saldo_tan_{b['id']}") else ""
        for k in json.loads(b["konten"] or "[]"):
            r = da.get(_bank_schluessel(b["id"], k["schluessel"]))
            zeile({**(r or {}), "name": k["name"]}, b["name"], b["konto_id"], "" if r else grund)
    return {**zusammenfassung(), "konten": konten}
