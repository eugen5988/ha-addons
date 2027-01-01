"""SQLite-Datenbank des Ausgaben-Add-ons (liegt in /data, ist damit Teil der HA-Backups)."""
import os
import sqlite3
import threading
from datetime import datetime

DB_PFAD = os.environ.get("AUSGABEN_DB", "/data/ausgaben.db")
_lock = threading.RLock()
_conn = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS kategorien (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    icon TEXT DEFAULT '🏷️',
    farbe TEXT DEFAULT '#6B7A8F',
    beschreibung TEXT DEFAULT '',
    sortierung INTEGER DEFAULT 100,
    archiviert INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS konten (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    typ TEXT DEFAULT 'manuell',
    icon TEXT DEFAULT '💳',
    archiviert INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS eintraege (
    id INTEGER PRIMARY KEY,
    datum TEXT NOT NULL,
    betrag REAL NOT NULL,
    waehrung TEXT NOT NULL DEFAULT 'EUR',
    kurs REAL,
    betrag_eur REAL,
    kategorie_id INTEGER REFERENCES kategorien(id),
    bezeichnung TEXT NOT NULL DEFAULT '',
    notiz TEXT DEFAULT '',
    konto_id INTEGER REFERENCES konten(id),
    quelle TEXT DEFAULT 'manuell',
    quelle_ref TEXT UNIQUE,
    quelle_status TEXT,
    haendler_roh TEXT,
    pruefen INTEGER DEFAULT 0,
    ki_sicherheit REAL,
    kategorisiert_durch TEXT,
    erstellt TEXT,
    geaendert TEXT
);
CREATE INDEX IF NOT EXISTS ix_eintraege_datum ON eintraege(datum);
CREATE INDEX IF NOT EXISTS ix_eintraege_kat ON eintraege(kategorie_id);
CREATE INDEX IF NOT EXISTS ix_eintraege_pruefen ON eintraege(pruefen);
CREATE TABLE IF NOT EXISTS anteil_regeln (
    id INTEGER PRIMARY KEY,
    muster TEXT NOT NULL UNIQUE,
    name TEXT,
    art TEXT NOT NULL,
    wert REAL NOT NULL,
    geaendert TEXT
);
CREATE TABLE IF NOT EXISTS regeln (
    id INTEGER PRIMARY KEY,
    muster TEXT NOT NULL UNIQUE,
    kategorie_id INTEGER REFERENCES kategorien(id),
    bezeichnung TEXT,
    mehrdeutig INTEGER DEFAULT 0,
    treffer INTEGER DEFAULT 0,
    quelle TEXT DEFAULT 'nutzer',
    geaendert TEXT
);
CREATE TABLE IF NOT EXISTS kurse (
    datum TEXT NOT NULL,
    waehrung TEXT NOT NULL,
    kurs REAL NOT NULL,
    PRIMARY KEY (datum, waehrung)
);
CREATE TABLE IF NOT EXISTS einstellungen (
    schluessel TEXT PRIMARY KEY,
    wert TEXT
);
"""

STANDARD_KONTEN = [
    ("Trade Republic", "auto_tr", "🟦"),
    ("Bargeld", "manuell", "💶"),
    ("Kreditkarte", "manuell", "💳"),
    ("Sonstiges Konto", "manuell", "🏦"),
]

# Fallback, falls noch kein Next-Import gelaufen ist
# Name, Symbol, Farbe, Sortierung, Erkennungsbegriffe für Gutschriften (Komma-getrennt, klein)
STANDARD_EINNAHMEN = [
    ("Gehalt", "💼", "#2E7D5B", 900, "gehalt, lohn, bezüge, bezuege, entgelt"),
    ("Elterngeld", "👶", "#3C8D6E", 910, "elterngeld"),
    ("Kindergeld", "🧒", "#4A9C80", 920, "kindergeld, familienkasse"),
    ("Sonstige Einnahmen", "💶", "#5AA98F", 930, ""),
]

STANDARD_KATEGORIEN = [
    ("Lebensmittel & Drogerie", "🛒", "#3C8D5A"),
    ("Essen & Snacks", "🥨", "#D08A2E"),
    ("Wohnen & Nebenkosten", "🏠", "#4C6EAD"),
    ("Kleidung", "👕", "#B5527D"),
    ("Auto", "🚗", "#5B6770"),
    ("Tanken & Laden", "⚡", "#2E9AA6"),
    ("Abos & Streaming", "📺", "#7A5BC4"),
    ("Freizeit & Sport", "🏸", "#5E9E2F"),
    ("Urlaub", "🏖️", "#E0A21B"),
    ("Geschenke & Spenden", "🎁", "#C8463D"),
    ("Sonstiges", "📦", "#8A8F98"),
]


def jetzt_iso():
    return datetime.now().replace(microsecond=0).isoformat()


def verbindung():
    global _conn
    if _conn is None:
        os.makedirs(os.path.dirname(DB_PFAD) or ".", exist_ok=True)
        _conn = sqlite3.connect(DB_PFAD, check_same_thread=False, isolation_level=None)
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.execute("PRAGMA foreign_keys=ON")
        _conn.executescript(SCHEMA)
        _spalten_ergaenzen(_conn)
        _initialbefuellung(_conn)
    return _conn


def _spalten_ergaenzen(c):
    """Spalten, die nach der ersten Version dazugekommen sind."""
    vorhanden = {r[1] for r in c.execute("PRAGMA table_info(eintraege)")}
    if "anteil" not in vorhanden:
        c.execute("ALTER TABLE eintraege ADD COLUMN anteil REAL")
    if "betrag_original" not in vorhanden:  # Betrag vor dem Aufteilen (bleibt bei weiterem Aufteilen erhalten)
        c.execute("ALTER TABLE eintraege ADD COLUMN betrag_original REAL")
    if "offen" not in vorhanden:  # "Noch offen": Betrag kann sich noch ändern / Eintrag evtl. wieder weg
        c.execute("ALTER TABLE eintraege ADD COLUMN offen INTEGER DEFAULT 0")
    if "anteil_info" not in vorhanden:  # Herkunft des Anteils, z. B. „HA 2026-11: 201.28“ (anteile.ha_anwenden)
        c.execute("ALTER TABLE eintraege ADD COLUMN anteil_info TEXT")
    if "fix" not in vorhanden:  # 1 = Fixkosten, 0 = variabel, NULL = automatisch; geht jeder Regel und Kategorie vor
        c.execute("ALTER TABLE eintraege ADD COLUMN fix INTEGER")
    regel_spalten = {r[1] for r in c.execute("PRAGMA table_info(anteil_regeln)")}
    for name in ("ha_entitaeten", "ab"):  # Anteil aus Home Assistant
        if name not in regel_spalten:
            c.execute(f"ALTER TABLE anteil_regeln ADD COLUMN {name} TEXT")
    # Eigener Name je Absender einer Einnahme (z. B. zwei Arbeitgeber), siehe kategorisierung.einnahme_absender
    c.execute("CREATE TABLE IF NOT EXISTS einnahme_quellen (kategorie_id INTEGER NOT NULL, absender TEXT NOT NULL, "
              "name TEXT NOT NULL, PRIMARY KEY (kategorie_id, absender))")
    c.execute("CREATE TABLE IF NOT EXISTS ha_monatswerte (muster TEXT NOT NULL, monat TEXT NOT NULL, wert REAL NOT NULL, "
              "teile TEXT, stand TEXT, PRIMARY KEY (muster, monat))")
    if "ausblenden" not in {r[1] for r in c.execute("PRAGMA table_info(kategorien)")}:
        # In Übersicht, Verlauf, Fix & variabel und HA-Sensoren nicht mitzählen (z. B. „Privat“)
        c.execute("ALTER TABLE kategorien ADD COLUMN ausblenden INTEGER DEFAULT 0")
    kat_spalten = {r[1] for r in c.execute("PRAGMA table_info(kategorien)")}
    if "fix" not in kat_spalten:
        # Fix & variabel: alle Einträge dieser Kategorie zählen als Fixkosten (z. B. Miete)
        c.execute("ALTER TABLE kategorien ADD COLUMN fix INTEGER DEFAULT 0")
    if "einnahme" not in kat_spalten:
        # Einnahme-Kategorien (Gehalt, Elterngeld …): zählen nie als Ausgabe; begriffe erkennen Bank-Gutschriften
        c.execute("ALTER TABLE kategorien ADD COLUMN einnahme INTEGER DEFAULT 0")
        c.execute("ALTER TABLE kategorien ADD COLUMN begriffe TEXT DEFAULT ''")


def _initialbefuellung(c):
    if c.execute("SELECT COUNT(*) FROM konten").fetchone()[0] == 0:
        c.executemany("INSERT INTO konten(name, typ, icon) VALUES (?,?,?)", STANDARD_KONTEN)
    if c.execute("SELECT COUNT(*) FROM kategorien").fetchone()[0] == 0:
        c.executemany(
            "INSERT INTO kategorien(name, icon, farbe, sortierung) VALUES (?,?,?,?)",
            [(n, i, f, k * 10) for k, (n, i, f) in enumerate(STANDARD_KATEGORIEN)],
        )
    # Einnahme-Kategorien einmalig anlegen (auch bei bestehenden Datenbanken); gelöschte nicht wiederbeleben
    if not c.execute("SELECT 1 FROM einstellungen WHERE schluessel='einnahmen_angelegt'").fetchone():
        c.executemany("INSERT OR IGNORE INTO kategorien(name, icon, farbe, sortierung, einnahme, begriffe) "
                      "VALUES (?,?,?,?,1,?)", STANDARD_EINNAHMEN)
        c.execute("INSERT OR REPLACE INTO einstellungen(schluessel, wert) VALUES ('einnahmen_angelegt', '1')")
    # „Zinsen“ kam später dazu: einmalig ergänzen, außer eine Einnahme-Kategorie erkennt Zinsen schon
    if not c.execute("SELECT 1 FROM einstellungen WHERE schluessel='zinsen_angelegt'").fetchone():
        if not c.execute("SELECT 1 FROM kategorien WHERE einnahme=1 AND LOWER(COALESCE(begriffe,'')) LIKE '%zins%'").fetchone():
            begriffe = "zinsen, zinszahlung, zinsgutschrift"
            c.execute("INSERT OR IGNORE INTO kategorien(name, icon, farbe, sortierung, einnahme, begriffe) "
                      "VALUES ('Zinsen', '🪙', '#52A388', 925, 1, ?)", (begriffe,))
            c.execute("UPDATE kategorien SET begriffe=? WHERE name='Zinsen' AND einnahme=1 AND COALESCE(begriffe,'')=''", (begriffe,))
        c.execute("INSERT OR REPLACE INTO einstellungen(schluessel, wert) VALUES ('zinsen_angelegt', '1')")


def q(sql, params=()):
    with _lock:
        return [dict(r) for r in verbindung().execute(sql, params).fetchall()]


def q1(sql, params=()):
    with _lock:
        r = verbindung().execute(sql, params).fetchone()
        return dict(r) if r else None


def x(sql, params=()):
    with _lock:
        cur = verbindung().execute(sql, params)
        return cur.lastrowid, cur.rowcount


def transaktion(func):
    """Fuehrt func(conn) atomar aus."""
    with _lock:
        c = verbindung()
        c.execute("BEGIN")
        try:
            erg = func(c)
            c.execute("COMMIT")
            return erg
        except Exception:
            c.execute("ROLLBACK")
            raise


def einstellung(schluessel, standard=None):
    r = q1("SELECT wert FROM einstellungen WHERE schluessel=?", (schluessel,))
    return r["wert"] if r else standard


def setze_einstellung(schluessel, wert):
    x(
        "INSERT INTO einstellungen(schluessel, wert) VALUES (?,?) "
        "ON CONFLICT(schluessel) DO UPDATE SET wert=excluded.wert",
        (schluessel, None if wert is None else str(wert)),
    )


def konto_id(typ_oder_name):
    r = q1("SELECT id FROM konten WHERE typ=? OR name=? ORDER BY id LIMIT 1", (typ_oder_name, typ_oder_name))
    return r["id"] if r else None
