"""Diagnose-Datei: Einträge, Einstellungen und Protokoll in einer JSON-Datei, damit sich Fehler ohne Zugriff
auf das System nachvollziehen lassen. Zugangsdaten werden nicht mitgegeben (PINs, Telefonnummer,
Zugangsnummern, Token, API-Key, FinTS-Produkt-ID); IBANs werden gekürzt."""
import collections
import json
import logging
import platform
import re
import sys
from datetime import datetime, timedelta
from importlib import metadata

from . import db
from .einstellungen import optionen

# Einstellungen, die nie in die Datei gehören
GEHEIME_EINSTELLUNGEN = {"tr_pin", "tr_telefon", "fints_produkt_id", "bondora_mail", "bondora_passwort", "bondora_sitzung", "bondora_konten", "konto_inhaber", "eigene_konten"}
GEHEIM_MUSTER = re.compile(r"pin|passw|token|secret|api_key|produkt", re.I)
IBAN = re.compile(r"\b([A-Z]{2}\d{2})([A-Z0-9]{8,26})([A-Z0-9]{4})\b")


class Ringpuffer(logging.Handler):
    """Letzte Protokollzeilen im Speicher (gehen beim Neustart verloren)."""

    def __init__(self, groesse=1500):
        super().__init__(logging.INFO)
        self.zeilen = collections.deque(maxlen=groesse)
        self.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))

    def emit(self, record):
        try:
            self.zeilen.append(self.format(record))
        except Exception:  # noqa: BLE001 - Protokoll darf nie stören
            pass


puffer = Ringpuffer()


def protokoll_einrichten():
    wurzel = logging.getLogger()
    if puffer not in wurzel.handlers:
        wurzel.addHandler(puffer)


def _geheimnisse():
    """Werte, die nirgends in der Datei auftauchen dürfen (auch nicht in Notizen oder Protokollzeilen)."""
    werte = {db.einstellung(k) for k in GEHEIME_EINSTELLUNGEN}
    opt = optionen()
    werte |= {opt.get("anthropic_api_key"), opt.get("zugriffs_token")}
    try:
        for b in db.q("SELECT pin, login, kunden_id, api_id, api_secret FROM banken"):
            werte |= {b["pin"], b["login"], b["kunden_id"], b["api_id"], b["api_secret"]}
    except Exception:  # noqa: BLE001 - Tabelle fehlt ohne Banken
        pass
    tel = db.einstellung("tr_telefon") or ""
    if tel.startswith("+49"):
        werte.add("0" + tel[3:])  # auch in nationaler Schreibweise
    return sorted({w.strip() for w in werte if w and len(w.strip()) >= 4}, key=len, reverse=True)


def _paket(name):
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def _tabelle(sql, args=()):
    zeilen = db.q(sql, args)
    if not zeilen:
        return {"spalten": [], "zeilen": []}
    spalten = list(zeilen[0].keys())
    return {"spalten": spalten, "zeilen": [[z[s] for s in spalten] for z in zeilen]}


def erstellen(client=None, jahre=None, notizen=True, version=""):
    """jahre: nur Einträge der letzten n Jahre (None = alle)."""
    von = (datetime.now() - timedelta(days=365 * jahre)).date().isoformat() if jahre else "0000"
    einst = {}
    for r in db.q("SELECT schluessel, wert FROM einstellungen ORDER BY schluessel"):
        geheim = r["schluessel"] in GEHEIME_EINSTELLUNGEN or r["schluessel"].startswith("fints_koennen_") or GEHEIM_MUSTER.search(r["schluessel"])
        einst[r["schluessel"]] = ("gesetzt" if r["wert"] else "leer") if geheim else r["wert"]
    opt = optionen()
    add_on = {k: (("gesetzt" if v else "leer") if GEHEIM_MUSTER.search(k) else v) for k, v in opt.items()}

    banken = []
    try:
        for b in db.q("SELECT * FROM banken ORDER BY id"):
            b = dict(b)
            for k in ("pin", "login", "kunden_id", "api_id", "api_secret"):
                b[k] = f"gesetzt ({len(b[k])} Zeichen)" if b.get(k) else "leer"
            b["zustand"] = "gespeichert" if b.get("zustand") else "leer"
            for k in ("konten", "tan_verfahren_liste"):
                try:
                    b[k] = json.loads(b[k] or "[]")
                except ValueError:
                    pass
            banken.append(b)
        nachholen = _tabelle("SELECT * FROM bank_nachholen ORDER BY id DESC LIMIT 3000")
    except Exception:  # noqa: BLE001
        nachholen = {"spalten": [], "zeilen": []}

    spalten = "e.*" if notizen else ", ".join(
        f"e.{s}" for s in (r["name"] for r in db.q("PRAGMA table_info(eintraege)")) if s != "notiz")
    eintraege = _tabelle(f"SELECT {spalten} FROM eintraege e WHERE e.datum >= ? ORDER BY e.datum, e.id", (von,))

    statistik = {
        "eintraege_gesamt": db.q1("SELECT COUNT(*) n FROM eintraege")["n"],
        "je_quelle": db.q("SELECT quelle, COUNT(*) n, MIN(datum) erster, MAX(datum) letzter FROM eintraege GROUP BY quelle"),
        "je_konto": db.q("SELECT konto_id, COUNT(*) n, MIN(datum) erster, MAX(datum) letzter FROM eintraege GROUP BY konto_id"),
        "zu_pruefen": db.q1("SELECT COUNT(*) n FROM eintraege WHERE pruefen=1")["n"],
    }
    daten = {
        "art": "ausgaben-diagnose",
        "hinweis": "Zugangsdaten entfernt, IBANs gekürzt. Enthält Einträge mit Bezeichnungen"
                   + (" und Notizen." if notizen else " (ohne Notizen)."),
        "erstellt": datetime.now().replace(microsecond=0).isoformat(),
        "version": version,
        "umgebung": {"python": sys.version.split()[0], "system": platform.platform(),
                     "pakete": {p: _paket(p) for p in ("fastapi", "pytr", "fints", "anthropic", "uvicorn")}},
        "zeitraum_eintraege": {"von": None if not jahre else von, "anzahl": len(eintraege["zeilen"])},
        "statistik": statistik,
        "einstellungen": einst,
        "add_on_optionen": add_on,
        "kategorien": db.q("SELECT * FROM kategorien ORDER BY sortierung, id"),
        "konten": [{**k, "logo": bool(k.get("logo"))} for k in db.q("SELECT * FROM konten ORDER BY id")],
        "regeln": db.q("SELECT * FROM regeln ORDER BY id"),
        "anteil_regeln": db.q("SELECT * FROM anteil_regeln ORDER BY id"),
        "banken": banken,
        "bank_nachholen": nachholen,
        "app": client or {},
        "protokoll": list(puffer.zeilen),
        "eintraege": eintraege,
    }
    text = json.dumps(daten, ensure_ascii=False, default=str, separators=(",", ":"))
    # Letzte Sicherung: geheime Werte überall ersetzen, IBANs kürzen (gleich gekürzt bleiben sie vergleichbar)
    for g in _geheimnisse():
        text = text.replace(g, "***")
    return IBAN.sub(lambda m: f"{m.group(1)}…{m.group(3)}", text)
