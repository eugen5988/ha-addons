"""Mehrdeutige Händler (landen in „Prüfen“): PayPal-Sonderregel, Privatpersonen, „!“ für ohne Ausnahme."""
import os
import sys
import tempfile

os.environ["AUSGABEN_DB"] = os.path.join(tempfile.mkdtemp(), "t.db")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ausgaben"))
from app import kategorisierung as k  # noqa: E402

FAELLE = ["PAYPAL *christinawiebe92", "PAYPAL *christina.loewen", "PayPal Europe S.a.r.l. et Cie S.C.A", "PAYPAL *SPOTIFY",
          "PAYPAL *audible.de", "PAYPAL *max@web.de", "Amazon Mktp DE", "Rewe"]


def pruef(name, bed):
    print(("OK   " if bed else "FEHL ") + name)
    assert bed, name


def ergebnis(muster):
    k.mehrdeutige_muster = lambda: muster
    return [k.ist_mehrdeutig(h) for h in FAELLE]


pruef("Standard: PayPal ohne Händler und an Privatpersonen prüfen, mit Händler nicht",
      ergebnis(k.STANDARD_MEHRDEUTIG) == [True, True, True, False, False, True, True, False])
pruef("paypal! prüft jede PayPal-Zahlung", ergebnis(["paypal!"]) == [True, True, True, True, True, True, False, False])
pruef("amazon! wirkt nur auf Amazon", ergebnis(["amazon!"]) == [False, False, False, False, False, False, True, False])
# Eine gelernte Regel darf mehrdeutige Händler nicht an „Prüfen“ vorbeischleusen
from app import db  # noqa: E402
db.init() if hasattr(db, "init") else None
k.mehrdeutige_muster = lambda: k.STANDARD_MEHRDEUTIG
kat = db.q1("SELECT id FROM kategorien LIMIT 1")
kat_id = kat["id"] if kat else None
db.x("INSERT OR REPLACE INTO regeln(muster, kategorie_id, bezeichnung, quelle, geaendert) VALUES (?,?,?,?,?)",
     (k.normalisiere("PAYPAL *christinawiebe92"), kat_id, "Linus Weinbar", "nutzer", "2026-12-01T00:00:00"))
e = {"haendler_roh": "PAYPAL *christinawiebe92", "betrag": 33.9, "waehrung": "EUR", "datum": "2026-12-03T17:03", "typ": "ausgabe"}
k.frage_claude = lambda *a, **kw: []  # ohne KI
try:
    k.kategorisiere([e])
except Exception:  # noqa: BLE001 - KI-Teil ohne Schlüssel darf fehlen
    pass
pruef("Gelernte Regel wird bei PayPal-Privatperson ignoriert", e.get("kategorisiert_durch") != "regel" and e.get("bezeichnung") != "Linus Weinbar")
pruef("PayPal-Privatperson landet in Prüfen", e.get("pruefen") == 1)

# KI-Vorschlag bei PayPal-Privatperson: Kategorie ja, Name bleibt „PayPal“
e = {"haendler_roh": "PAYPAL *denniswiebe810", "betrag": 6.0, "waehrung": "EUR", "datum": "2026-12-12T18:34", "typ": "ausgabe"}
k.frage_claude = lambda *a, **kw: {0: {"kategorie_id": kat_id, "bezeichnung": "Spotify Eugen", "sicherheit": 0.45}}
k.kategorisiere([e])
pruef("PayPal-Privatperson: Name neutral", e["bezeichnung"] == "PayPal")
pruef("PayPal-Privatperson: Kategorie als Vorschlag, prüfen", e["kategorie_id"] == kat_id and e["pruefen"] == 1)
print("Alle Tests für mehrdeutige Händler bestanden")
