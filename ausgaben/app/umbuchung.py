"""Überweisungen an sich selbst erkennen: Kontoinhaber (meldet die Bank bei jeder Anmeldung) und von Hand gemerkte Empfänger.

Viele Banken (MT940, z. B. DKB) liefern die IBAN des Empfängers vor dem Namen, ohne Trennung: „DE…Max Muster“.
`iban_trennen` zerlegt das. Für die Prüfsumme der Umsätze (`ref`) muss weiter der ursprüngliche Text gelten,
sonst kämen alle Umsätze noch einmal.
"""
import json
import re
import unicodedata

from . import db, kategorisierung

IBAN_LAENGE = {"DE": 22, "AT": 20, "CH": 21, "LI": 21, "LU": 20, "NL": 18, "BE": 16, "FR": 27, "IT": 27, "ES": 24, "PT": 25,
               "IE": 22, "GB": 22, "DK": 18, "SE": 24, "NO": 15, "FI": 18, "EE": 20, "LV": 21, "LT": 20, "PL": 28, "CZ": 24,
               "SK": 24, "HU": 28, "SI": 19, "HR": 21, "RO": 24, "BG": 22, "GR": 27, "CY": 28, "MT": 31, "MC": 27, "SM": 27}
ANREDEN = {"herr", "herrn", "frau", "dr", "prof", "und", "u"}


def iban_gueltig(iban):
    if IBAN_LAENGE.get(iban[:2]) != len(iban) or not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]+", iban):
        return False
    return int("".join(str(int(z, 36)) for z in iban[4:] + iban[:4])) % 97 == 1


def iban_trennen(text):
    """'DE…Max Muster' -> ('DE…', 'Max Muster'); ohne gültige IBAN am Anfang ('', text)."""
    text = (text or "").strip()
    iban = text[:IBAN_LAENGE.get(text[:2], 0)]
    return (iban, text[len(iban):].strip(" ,;/")) if iban and iban_gueltig(iban) else ("", text)


def _teile(name):
    """Namensteile ohne Reihenfolge: „Müller, Max“ = „MAX MUELLER“."""
    t = (name or "").lower().replace("ß", "ss")
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode()
    t = re.sub(r"([aou])e", r"\1", t)
    return frozenset(w for w in re.findall(r"[a-z]+", t) if w not in ANREDEN)


def _liste(schluessel):
    return json.loads(db.einstellung(schluessel) or "[]")


def inhaber():
    return _liste("konto_inhaber")


def inhaber_merken(namen):
    alt = inhaber()
    neu = alt + [n for n in dict.fromkeys(x.strip() for x in namen if x and x.strip()) if n not in alt]
    if neu != alt:
        db.setze_einstellung("konto_inhaber", json.dumps(neu, ensure_ascii=False))


def eigener_name_aktiv():
    return db.einstellung("umbuchung_eigener_name") != "0"


def empfaenger():
    return _liste("umbuchung_empfaenger")


def empfaenger_setzen(namen):
    db.setze_einstellung("umbuchung_empfaenger",
                         json.dumps(list(dict.fromkeys(n.strip() for n in namen if n and n.strip())), ensure_ascii=False))


def gleicher_empfaenger(a, b):
    ta = _teile(a)
    return ta == _teile(b) if ta else (a or "").strip() == (b or "").strip()


def ist_eigenes_konto(name):
    """Nur für abgehende Buchungen: Empfänger ist der Kontoinhaber selbst oder ein gemerkter Empfänger."""
    if not (name or "").strip():
        return False
    if any(gleicher_empfaenger(name, e) for e in empfaenger()):
        return True
    t = _teile(name)  # nur vollständige Namen (mindestens zwei Teile), nie bloß ein Nachname
    return len(t) >= 2 and eigener_name_aktiv() and any(t == _teile(i) for i in inhaber())


def bestand_bereinigen():
    """Einmalig (1.82.0): IBAN vor dem Namen aus vorhandenen Einträgen, Regeln und Umsatzlisten entfernen."""
    if db.einstellung("iban_namen_bereinigt"):
        return

    def ausfuehren(c):
        norm = kategorisierung.normalisiere
        muster = {}
        for i, roh, bez in c.execute("SELECT id, haendler_roh, bezeichnung FROM eintraege WHERE quelle='bank'").fetchall():
            iban, name = iban_trennen(roh)
            b_iban, b_name = iban_trennen(bez)
            if iban and name:
                muster[norm(roh)] = norm(name)
                c.execute("UPDATE eintraege SET haendler_roh=? WHERE id=?", (name, i))
            if b_iban and b_name:
                c.execute("UPDATE eintraege SET bezeichnung=? WHERE id=?", (b_name, i))
        for i, name, bez in c.execute("SELECT id, gegenpartei, bezeichnung FROM bank_nachholen").fetchall():
            iban, rest = iban_trennen(name)
            if iban and rest:
                b = iban_trennen(bez)
                c.execute("UPDATE bank_nachholen SET gegenpartei=?, iban_gegen=COALESCE(NULLIF(iban_gegen,''),?), bezeichnung=? "
                          "WHERE id=?", (rest, iban, b[1] or bez, i))
        for ref, name in c.execute("SELECT ref, name FROM kontoumsaetze").fetchall():
            iban, rest = iban_trennen(name)
            if iban and rest:
                c.execute("UPDATE kontoumsaetze SET name=?, iban=COALESCE(NULLIF(iban,''),?) WHERE ref=?", (rest, iban, ref))
        for alt, neu in muster.items():
            if not neu or alt == neu:
                continue
            for tabelle in ("regeln", "anteil_regeln"):  # gibt es die Regel unter dem Namen schon, bleibt diese
                c.execute(f"UPDATE OR IGNORE {tabelle} SET muster=? WHERE muster=?", (neu, alt))
                c.execute(f"DELETE FROM {tabelle} WHERE muster=?", (alt,))
            c.execute("UPDATE OR IGNORE einstellungen SET schluessel=? WHERE schluessel=?", (f"regel_aus:{neu}", f"regel_aus:{alt}"))
        for i, bez in c.execute("SELECT id, bezeichnung FROM regeln").fetchall():
            iban, name = iban_trennen(bez)
            if iban and name:
                c.execute("UPDATE regeln SET bezeichnung=? WHERE id=?", (name, i))
        c.execute("INSERT OR REPLACE INTO einstellungen(schluessel, wert) VALUES ('iban_namen_bereinigt', '1')")
    db.transaktion(ausfuehren)
