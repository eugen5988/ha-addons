"""Überweisungen und Umbuchungen über FinTS (SEPA, `fints_sync.Job` mit art „ueberweisung“).

Grundsätze
- Ausgeschaltet, bis der Nutzer es ausdrücklich erlaubt (`ueberweisen_aktiv`).
- Ein Auftrag wird höchstens einmal abgeschickt: `kennung` kommt aus der App (doppelter Tipp, Zeitüberschreitung), und nach dem
  Absenden gibt es nie einen zweiten Versuch.
- Das Ergebnis ist eindeutig: „ok“ nur mit Bestätigung der Bank (0xxx), „abgelehnt“ bei 9xxx, „abgebrochen“ vor dem Absenden,
  sonst „unklar“ – dann muss der Nutzer bei der Bank nachsehen.
- Es entsteht kein Eintrag: Den bringt der nächste Umsatzabruf, sonst stünde alles doppelt da.
- Trade Republic und Bondora sind nur Ziel, nie Quelle: Dort gibt es keine offizielle Schnittstelle zum Überweisen.
"""
import json
import logging
import re
import unicodedata
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from text_unidecode import unidecode

from . import db, umbuchung

log = logging.getLogger("ausgaben.fints")

SCHEMA = """
CREATE TABLE IF NOT EXISTS ueberweisungen (
    id INTEGER PRIMARY KEY,
    kennung TEXT NOT NULL UNIQUE,
    art TEXT NOT NULL,
    bank_id INTEGER NOT NULL,
    von TEXT NOT NULL,
    iban TEXT NOT NULL,
    name TEXT NOT NULL,
    betrag TEXT NOT NULL,
    zweck TEXT DEFAULT '',
    echtzeit INTEGER DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'laeuft',
    meldung TEXT DEFAULT '',
    erstellt TEXT NOT NULL,
    beendet TEXT
);
"""
TR_BLZ = "10012345"
NICHT_UEBERWIESEN = re.compile(r"lastschrift|direct ?debit|karte|card|entgelt|abschluss|zins", re.I)
KEINE_ECHTZEIT = "Die Bank bietet für dieses Konto über FinTS keine Echtzeitüberweisung an"
UNKLAR = "Es ist nicht sicher, ob der Auftrag ausgeführt wurde. Sieh in der App deiner Bank nach, bevor du es noch einmal versuchst."


def schema_anlegen():
    db.verbindung().executescript(SCHEMA)
    # Add-on mitten in einem Auftrag neu gestartet: Ausgang unbekannt
    db.x("UPDATE ueberweisungen SET status='unklar', meldung=?, beendet=? WHERE status='laeuft'", (UNKLAR, db.jetzt_iso()))


def aktiv():
    return db.einstellung("ueberweisen_aktiv") == "1"


def _iban(text):
    return re.sub(r"[^A-Za-z0-9]", "", str(text or "")).upper()


def sepa_text(text):
    """Nur Zeichen, die jede Bank im SEPA-Raum annimmt; Umlaute wie im Bankverkehr üblich (ö -> oe, sonst macht die Bibliothek o daraus)."""
    text = str(text or "")
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("Ä", "Ae"), ("Ö", "Oe"), ("Ü", "Ue"), ("ß", "ss"), ("€", "EUR")):
        text = text.replace(a, b)
    text = unidecode(unicodedata.normalize("NFC", text))
    return re.sub(r"\s+", " ", re.sub(r"[^A-Za-z0-9/?:().,'+&*$% -]", " ", text)).strip()


def iban_kurz(iban):
    return f"{iban[:4]} … {iban[-4:]}"


# ---------------------------------------------------------------- Was die Bank kann

RECHTE_FASSUNG = 2  # bis 1.83.1 (ohne Angabe) falsch gelesen, wenn mehrere Unterkonten dieselbe Kontonummer haben


def koennen(bank_id):
    return {k: v for k, v in json.loads(db.einstellung(f"fints_koennen_{bank_id}") or "{}").items() if v.get("fassung") == RECHTE_FASSUNG}


def _passt(upd, k):
    """Wie sicher eine Kontoangabe der Bank (HIUPD) zu einem Konto gehört: 3 IBAN, 2 Nummer und Unterkonto, 1 nur Nummer, 0 gar nicht."""
    info = getattr(upd, "account_information", None)
    iban, eigene = _iban(getattr(upd, "iban", None)), _iban(k.get("iban"))
    if iban and eigene:
        return 3 if iban == eigene else 0
    nummer = str(getattr(info, "account_number", None) or "").lstrip("0")
    if not nummer or nummer != str(k.get("accountnumber") or "").lstrip("0"):
        return 0
    return 2 if (getattr(info, "subaccount_number", None) or "") == (k.get("subaccount") or "") else 1


def koennen_merken(bank_id, f, konten):
    """Aus der Antwort auf die Anmeldung: Kontoinhaber und ob das Konto überweisen darf. Keine zusätzliche Abfrage.
    comdirect nennt unter einer Kontonummer mehrere Unterkonten (z. B. Girokonto und Karte): Alles, was zum selben Konto gehört,
    zählt zusammen, sonst nähme die Karte dem Girokonto die Rechte."""
    echtzeit = f.bpd.find_segment_highest_version("HIIPZS", [1]) is not None
    sepa_bank = f.bpd.find_segment_first("HICCSS") is not None
    intern_bank = f.bpd.find_segment_highest_version("HICUMS", [1]) is not None
    # UPD-Verwendung 1: Was die Bank nicht aufführt, kann trotzdem erlaubt sein
    abschliessend = getattr(getattr(getattr(f, "upa", None), "upd_usage", None), "name", "") != "UPD_INCONCLUSIVE"
    angaben = {}
    for upd in f.upd.find_segments("HIUPD"):
        punkte = [_passt(upd, k) for k in konten]
        for k, p in zip(konten, punkte):
            if p and p == max(punkte):
                angaben.setdefault(k["schluessel"], []).append((p, upd))
    erg = {}
    for nr, k in enumerate(konten, 1):
        upds = [u for _, u in sorted(angaben.get(k["schluessel"], []), key=lambda x: -x[0])]
        if not upds:
            continue
        erlaubt = {str(a.transaction) for u in upds for a in getattr(u, "allowed_transactions", None) or [] if getattr(a, "transaction", None)}
        offen = not erlaubt or (not abschliessend and "HKCUM" not in erlaubt)  # die Bank sagt nichts dazu
        erg[k["schluessel"]] = {
            "fassung": RECHTE_FASSUNG,
            "sepa": sepa_bank and (offen or "HKCCS" in erlaubt),
            "intern": intern_bank and "HKCUM" in erlaubt,  # Umbuchung auf eigene Konten derselben Bank, z. B. vom Tagesgeld
            "echtzeit": echtzeit and ("HKIPZ" in erlaubt or (offen and "HKCCS" not in erlaubt) or (None if offen else False)),  # None = unbekannt
            "inhaber": list(dict.fromkeys(n for u in upds for n in (getattr(u, "name_account_owner_1", None), getattr(u, "name_account_owner_2", None)) if n))}
        # Ohne Kontonummer: genug, um bei einem fehlenden Konto den Grund zu sehen
        log.info("Zahlungsrechte %s, Konto %d von %d: %s (%d Angaben, %s)", bank_id, nr, len(konten),
                 ", ".join(sorted(erlaubt & {"HKCCS", "HKCUM", "HKIPZ"})) or "nichts genannt", len(upds), "abschließend" if abschliessend else "nicht abschließend")
    if erg:
        db.setze_einstellung(f"fints_koennen_{bank_id}", json.dumps(erg, ensure_ascii=False))


def lesbarer_name(name):
    """'MUSTER, MAX' -> 'MAX MUSTER', ohne Anrede: So vergleicht die Empfängerbank den Namen."""
    name = re.sub(r"\s+", " ", (name or "")).strip()
    name = re.sub(r"^(herrn?|frau)\s+", "", name, flags=re.I)
    m = re.fullmatch(r"([^,]+),\s*([^,]+)", name)
    return f"{m[2]} {m[1]}" if m else name


# ---------------------------------------------------------------- Konten und Empfänger

def eigene_konten():
    return json.loads(db.einstellung("eigene_konten") or "[]")


def eigenes_konto_merken(d):
    iban, name = _iban(d.get("iban")), (d.get("name") or "").strip()[:60]
    if not umbuchung.iban_gueltig(iban):
        raise ValueError("Die IBAN stimmt nicht – bitte noch einmal vergleichen")
    liste = [k for k in eigene_konten() if k["iban"] != iban]
    liste.append({"iban": iban, "name": name or ("Trade Republic" if iban[4:12] == TR_BLZ else iban_kurz(iban)),
                  "inhaber": (d.get("inhaber") or "").strip()[:70]})
    db.setze_einstellung("eigene_konten", json.dumps(liste, ensure_ascii=False))


def eigenes_konto_loeschen(iban):
    db.setze_einstellung("eigene_konten", json.dumps([k for k in eigene_konten() if k["iban"] != _iban(iban)], ensure_ascii=False))


def _bankkonten():
    """Alle Konten der verbundenen Banken mit IBAN, dazu letzter Kontostand."""
    stand = {r["schluessel"]: r for r in db.q("SELECT id, schluessel, betrag, waehrung, eigener_name FROM kontostaende")}
    for b in db.q("SELECT id, name, konten, konto_id, pin FROM banken ORDER BY id"):
        kann = koennen(b["id"])
        for k in json.loads(b["konten"] or "[]"):
            if not k.get("iban"):
                continue
            s, kk = stand.get(f"bank{b['id']}:{k['schluessel']}") or {}, kann.get(k["schluessel"]) or {}
            inhaber = [lesbarer_name(n) for n in kk.get("inhaber") or []]
            yield {"iban": k["iban"].upper(), "name": s.get("eigener_name") or b["name"], "bank": b["name"],
                   "bank_id": b["id"], "schluessel": k["schluessel"], "bic": k.get("bic") or "", "konto_id": b["konto_id"], "ks_id": s.get("id"),
                   "betrag": s.get("betrag"), "waehrung": s.get("waehrung") or "EUR", "pin_gespeichert": bool(b["pin"]),
                   "sepa": kk.get("sepa", not k.get("nur_api")), "intern": bool(kk.get("intern")), "echtzeit": kk.get("echtzeit") if kk.get("sepa", True) else False, "inhaber": inhaber[0] if inhaber else ""}


def _umsatz_empfaenger():
    """Empfänger früherer Überweisungen, neueste zuerst: (iban, name, datum)."""
    gesehen = {}
    for r in db.q("SELECT iban, name, art, datum FROM kontoumsaetze WHERE betrag<0 AND iban<>'' AND name<>'' ORDER BY datum DESC"):
        if r["iban"] not in gesehen and not NICHT_UEBERWIESEN.search(r["art"] or "") and umbuchung.iban_gueltig(r["iban"]):
            gesehen[r["iban"]] = (r["iban"], r["name"], r["datum"][:10])
    return list(gesehen.values())


def daten():
    """Alles für die Formulare „Umbuchen“ und „Überweisen“."""
    konten = list(_bankkonten())
    ich = next((k["inhaber"] for k in konten if k["inhaber"]), "") or next((lesbarer_name(n) for n in umbuchung.inhaber()), "")
    tr = db.q1("SELECT id FROM konten WHERE typ='auto_tr'") if db.einstellung("tr_telefon") else None
    ziele, bekannt = [{**k, "inhaber": k["inhaber"] or ich} for k in konten], {k["iban"] for k in konten}

    def fremd(iban, name, inhaber, gemerkt):
        ist_tr = iban[4:12] == TR_BLZ
        ziele.append({"iban": iban, "name": name, "bank": "", "bank_id": None, "schluessel": None, "betrag": None, "gemerkt": gemerkt,
                      "konto_id": tr["id"] if ist_tr and tr else None, "tr": ist_tr, "inhaber": inhaber or ich})
        bekannt.add(iban)
    for k in eigene_konten():
        if k["iban"] not in bekannt:
            fremd(k["iban"], k["name"], k.get("inhaber"), True)
    umsatz = _umsatz_empfaenger()
    for iban, name, _tag in umsatz:  # eigene Konten, auf die schon überwiesen wurde
        if iban not in bekannt and umbuchung.ist_eigenes_konto(name):
            fremd(iban, "Trade Republic" if iban[4:12] == TR_BLZ else name, lesbarer_name(name), False)

    guthaben = db.q1("SELECT betrag, waehrung FROM kontostaende WHERE schluessel='tr'") if tr else None  # = kontostand.TR
    tr_ziele = [z for z in ziele if z.get("tr")]
    if guthaben and len(tr_ziele) == 1:  # bei mehreren ist nicht klar, welches das verbundene ist
        tr_ziele[0].update(betrag=guthaben["betrag"], waehrung=guthaben["waehrung"])

    empfaenger, da = [], set(bekannt)
    letzte = db.q("SELECT * FROM ueberweisungen ORDER BY id DESC LIMIT 200")
    for iban, name, tag in [(r["iban"], r["name"], r["erstellt"][:10]) for r in letzte if r["status"] == "ok"] + umsatz:
        if iban not in da:
            da.add(iban)
            empfaenger.append({"iban": iban, "name": name, "tag": tag})
    empfaenger.sort(key=lambda e: e["tag"], reverse=True)
    namen = {k["iban"]: k["name"] for k in ziele}
    von = {(k["bank_id"], k["schluessel"]): k["name"] for k in konten}
    return {"aktiv": aktiv(), "quellen": [k for k in konten if k["sepa"] or k["intern"]], "gesperrt": [k for k in konten if not k["sepa"] and not k["intern"]], "ziele": ziele, "empfaenger": empfaenger[:300],
            "inhaber": ich, "tr_fehlt": bool(tr) and not any(z.get("tr") for z in ziele),
            "letzte": [{**{f: r[f] for f in ("id", "art", "iban", "name", "zweck", "echtzeit", "status", "meldung", "erstellt")},
                        "betrag": float(r["betrag"]), "von": von.get((r["bank_id"], r["von"]), ""),
                        "ziel": namen.get(r["iban"], "") if r["art"] == "umbuchung" else ""} for r in letzte[:30]]}


def eigene_ibans():
    return {k["iban"] for k in eigene_konten()}


# ---------------------------------------------------------------- Auftrag

def pruefen(d):
    """Eingaben aus der App prüfen und als Auftrag zurückgeben; ValueError mit Text für den Nutzer."""
    if not aktiv():
        raise ValueError("Überweisungen sind ausgeschaltet (Mehr → Konten & Banken)")
    kennung = str(d.get("kennung") or "")
    if not re.fullmatch(r"[A-Za-z0-9-]{8,64}", kennung):
        raise ValueError("Der Auftrag ist unvollständig, bitte neu eingeben")
    quelle = next((k for k in _bankkonten() if k["bank_id"] == d.get("bank_id") and k["schluessel"] == d.get("von")), None)
    if not quelle:
        raise ValueError("Bitte wählen, von welchem Konto das Geld kommt")
    iban = _iban(d.get("iban"))
    if not quelle["sepa"] and not quelle["intern"]:
        raise ValueError("Von diesem Konto erlaubt die Bank keine Überweisungen über FinTS")
    if not quelle["sepa"] and iban not in {k["iban"] for k in _bankkonten() if k["bank_id"] == quelle["bank_id"]}:
        raise ValueError(f"Von diesem Konto erlaubt die Bank nur Umbuchungen auf deine anderen Konten bei {quelle['bank']}")
    if not umbuchung.iban_gueltig(iban):
        raise ValueError("Die IBAN stimmt nicht – bitte noch einmal vergleichen")
    if iban == quelle["iban"]:
        raise ValueError("Beide Konten sind dasselbe")
    name = sepa_text(d.get("name"))
    if not name:
        raise ValueError("Bitte den Namen des Empfängers eingeben")
    if len(name) > 70:
        raise ValueError("Der Name ist zu lang (höchstens 70 Zeichen)")
    # Leer erlaubt das SEPA-Format nicht
    zweck = sepa_text(d.get("zweck")) or ("Umbuchung" if d.get("art") == "umbuchung" else "Ueberweisung")
    if len(zweck) > 140:
        raise ValueError("Der Verwendungszweck ist zu lang (höchstens 140 Zeichen)")
    try:
        betrag = Decimal(str(d.get("betrag")))
    except InvalidOperation:
        betrag = Decimal("NaN")
    if not betrag.is_finite() or betrag <= 0 or betrag != betrag.quantize(Decimal("0.01")) or betrag > Decimal("999999.99"):
        raise ValueError("Bitte einen gültigen Betrag eingeben")
    if d.get("echtzeit") and quelle["echtzeit"] is False:  # None = noch unbekannt, klärt sich bei der Anmeldung
        raise ValueError(KEINE_ECHTZEIT)
    auftrag = {"kennung": kennung, "art": "umbuchung" if d.get("art") == "umbuchung" else "ueberweisung", "bank_id": quelle["bank_id"],
               "von": quelle["schluessel"], "iban": iban, "name": name, "betrag": f"{betrag:.2f}", "zweck": zweck,
               "echtzeit": int(bool(d.get("echtzeit")))}
    if not quelle["bic"]:
        raise ValueError("Zu diesem Konto fehlt die BIC – bitte die Bank unter Konten & Banken einmal neu einrichten")
    _sepa_probe(auftrag, quelle)
    return auftrag


def _sepa_probe(a, quelle):
    """Die Nachricht einmal bauen und gegen das SEPA-Schema prüfen, bevor überhaupt eine Verbindung aufgebaut wird."""
    from sepaxml import SepaTransfer
    s = SepaTransfer({"name": "Probe", "IBAN": quelle["iban"], "BIC": quelle["bic"], "batch": False, "currency": "EUR"}, "pain.001.001.03")
    zahlung = {"name": a["name"], "IBAN": a["iban"], "amount": int(Decimal(a["betrag"]) * 100), "description": a["zweck"],
               "execution_date": datetime.now().date()}
    try:
        s.add_payment(zahlung)
        s.export()
    except Exception as e:  # noqa: BLE001
        raise ValueError("Die Angaben passen nicht in eine SEPA-Überweisung – bitte Name und Verwendungszweck prüfen") from e


def anlegen(auftrag):
    """Neuer Auftrag; None, wenn es ihn mit dieser Kennung schon gibt."""
    zeile = {**auftrag, "erstellt": db.jetzt_iso()}
    nr, anzahl = db.transaktion(lambda c: (lambda r: (r.lastrowid, r.rowcount))(c.execute(
        f"INSERT OR IGNORE INTO ueberweisungen({','.join(zeile)}) VALUES ({','.join('?' * len(zeile))})", list(zeile.values()))))
    return nr if anzahl == 1 else None


def abschliessen(nr, status, meldung):
    db.x("UPDATE ueberweisungen SET status=?, meldung=?, beendet=? WHERE id=?", (status, meldung, db.jetzt_iso(), nr))
    r = db.q1("SELECT * FROM ueberweisungen WHERE id=?", (nr,))
    if status == "ok" and r["art"] == "umbuchung" and r["iban"] not in {k["iban"] for k in _bankkonten()} | eigene_ibans():
        eigenes_konto_merken({"iban": r["iban"], "inhaber": r["name"]})  # damit der nächste Abruf sie als Umbuchung erkennt


def doppelt(auftrag):
    """Gleicher Betrag an dieselbe IBAN in den letzten 24 Stunden, der ausgeführt wurde oder vielleicht ausgeführt wurde."""
    seit = (datetime.now() - timedelta(hours=24)).replace(microsecond=0).isoformat()
    return db.q1("SELECT erstellt, status FROM ueberweisungen WHERE iban=? AND betrag=? AND kennung<>? AND status IN ('ok','unklar','laeuft') "
                 "AND erstellt>=? ORDER BY id DESC LIMIT 1", (auftrag["iban"], auftrag["betrag"], auftrag["kennung"], seit))


def auftragsart(a, kann):
    """FinTS-Auftrag: Echtzeit, Überweisung oder – wenn das Konto nur das darf – Umbuchung innerhalb der Bank."""
    if a["echtzeit"]:
        return "HKIPZ"
    return "HKCUM" if not kann.get("sepa", True) and kann.get("intern") else "HKCCS"
