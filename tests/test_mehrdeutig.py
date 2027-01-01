"""Mehrdeutige Händler (landen in „Prüfen“): PayPal-Sonderregel, Privatpersonen, „!“ für ohne Ausnahme."""
import os
import sys
import tempfile

os.environ["AUSGABEN_DB"] = os.path.join(tempfile.mkdtemp(), "t.db")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ausgaben"))
from app import kategorisierung as k  # noqa: E402

FAELLE = ["PAYPAL *erikamuster92", "PAYPAL *erika.beispiel", "PayPal Europe S.a.r.l. et Cie S.C.A", "PAYPAL *SPOTIFY",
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
     (k.normalisiere("PAYPAL *erikamuster92"), kat_id, "Weinbar Muster", "nutzer", "2026-12-01T00:00:00"))
e = {"haendler_roh": "PAYPAL *erikamuster92", "betrag": 21.5, "waehrung": "EUR", "datum": "2026-12-03T17:03", "typ": "ausgabe"}
k.frage_claude = lambda *a, **kw: []  # ohne KI
try:
    k.kategorisiere([e])
except Exception:  # noqa: BLE001 - KI-Teil ohne Schlüssel darf fehlen
    pass
pruef("Gelernte Regel wird bei PayPal-Privatperson ignoriert", e.get("kategorisiert_durch") != "regel" and e.get("bezeichnung") != "Weinbar Muster")
pruef("PayPal-Privatperson landet in Prüfen", e.get("pruefen") == 1)

# KI-Vorschlag bei PayPal-Privatperson: Kategorie ja, Name bleibt „PayPal“
e = {"haendler_roh": "PAYPAL *maxbeispiel810", "betrag": 6.0, "waehrung": "EUR", "datum": "2026-12-12T18:34", "typ": "ausgabe"}
k.frage_claude = lambda *a, **kw: {0: {"kategorie_id": kat_id, "bezeichnung": "Spotify Max", "sicherheit": 0.45}}
k.kategorisiere([e])
pruef("PayPal-Privatperson: Name neutral", e["bezeichnung"] == "PayPal")
pruef("PayPal-Privatperson: Kategorie als Vorschlag, prüfen", e["kategorie_id"] == kat_id and e["pruefen"] == 1)

# PayPal-Lastschrift: Händler aus dem Verwendungszweck
PP = "PayPal Europe S.a.r.l. et Cie S.C.A"
for zweck, soll in [
    ("1012345678901/PP.1234.PP/. Musterflix.com, Ihr Einkauf bei Musterflix.com", "PayPal *Musterflix.com"),
    ("PP.1234.PP . MUSTERTON, Ihr Einkauf bei MUSTERTON", "PayPal *MUSTERTON"),
    ("1012345678901/PP.1234.PP/. Musterflix.com, Ihr Ein kauf bei Musterfl ix.com", "PayPal *Musterflix.com"),
    ("1012345678901/PP.1234.PP/. , Ihr Einkauf bei Laden Beispiel EREF: 1012345", "PayPal *Laden Beispiel"),
    ("Ihr Einkauf bei Laden Beispiel", "PayPal *Laden Beispiel"),
    ("1012345678901/PP.1234.PP/. Muster", "PayPal *Muster"),
    ("1012345678901/PP.1234.PP/. Ihr Einkauf bei ", PP),
    ("1012345678901 PAYPAL", PP), ("ABBUCHUNG VOM PAYPAL-KONTO", PP), ("PP.1234.PP/. Guthaben aufladen", PP), ("", PP), (None, PP)]:
    pruef(f"PayPal-Zweck {zweck!r} -> {soll}", k.paypal_ziel(PP, zweck) == soll)
pruef("Andere Händler und Kartenzahlungen unverändert", k.paypal_ziel("Rewe", "PP.1.PP/. X") == "Rewe" and k.paypal_ziel("PAYPAL *SPOTIFY", "PP.1.PP/. X") == "PAYPAL *SPOTIFY")

# Ganzer Weg: Bankabruf -> Regel über den Schalter -> nächster Abruf ordnet richtig ein, andere PayPal-Händler nicht
from datetime import date  # noqa: E402
from app import fints_sync, main  # noqa: E402
from app.kontostand import schema_anlegen as ks_schema  # noqa: E402
fints_sync.schema_anlegen(); ks_schema()
k.frage_claude = lambda *a, **kw: {}
bank = fints_sync.bank_anlegen({"vorlage": "dkb", "login": "x"})


def abruf(tag, betrag, zweck):
    u = fints_sync._umsatz({"amount": -betrag, "date": f"2026-12-{tag:02d}", "purpose": zweck, "applicant_name": PP}, {"schluessel": "K"})
    erg = fints_sync._laufend_speichern(bank, [u], date(2026, 12, 1))
    return db.q1("SELECT * FROM eintraege WHERE quelle_ref=?", (u["ref"],)), erg


flix = "10%d/PP.1234.PP/. Musterflix.com, Ihr Einkauf bei Musterflix.com"
e1, _ = abruf(2, 6.99, flix % 1)
pruef("Erster Umsatz: Händler erkannt, zu prüfen", e1["haendler_roh"] == "PayPal *Musterflix.com" and e1["pruefen"] == 1)
main.eintrag_aendern(e1["id"], {"kategorie_id": kat_id, "bezeichnung": "Musterflix", "regel_lernen": True, "regel_ausdruecklich": True})
e2, _ = abruf(5, 7.99, flix % 2)
pruef("Nächster Umsatz: per Regel eingeordnet, ohne Prüfen", (e2["kategorisiert_durch"], e2["bezeichnung"], e2["kategorie_id"], e2["pruefen"]) == ("regel", "Musterflix", kat_id, 0))
e3, _ = abruf(6, 12.0, "103/PP.1234.PP/. Anderer Laden, Ihr Einkauf bei Anderer Laden")
pruef("Anderer PayPal-Händler bleibt zu prüfen", e3["pruefen"] == 1 and e3["kategorisiert_durch"] != "regel")
pruef("Derselbe Umsatz kommt nicht doppelt", abruf(5, 7.99, flix % 2)[1]["neu"] == 0)
# Bestand: alte Schreibweise wird einmalig umgestellt
db.x("UPDATE eintraege SET haendler_roh=? WHERE id IN (?,?)", (PP, e1["id"], e2["id"]))
db.setze_einstellung("paypal_ziele", None)
k.paypal_bestand()
alt = db.q1("SELECT * FROM eintraege WHERE id=?", (e1["id"],))
pruef("Bestand umgestellt, Name und Kategorie unverändert", (alt["haendler_roh"], alt["bezeichnung"], alt["kategorie_id"]) == ("PayPal *Musterflix.com", "Musterflix", kat_id))
db.x("DELETE FROM regeln")
e4, _ = abruf(9, 8.99, flix % 4)
pruef("Auch ohne Regel: aus dem Verlauf erkannt", e4["kategorisiert_durch"] == "verlauf" and e4["bezeichnung"] == "Musterflix")

# „paypal!“: jede Zahlung prüfen – außer es gibt eine von Hand eingeschaltete Regel für den Händler
k.mehrdeutige_muster = lambda: ["paypal!", "amazon"]
db.x("DELETE FROM regeln")
main.eintrag_aendern(e1["id"], {"bezeichnung": "Musterflix 2", "regel_lernen": True})
pruef("paypal!: von selbst wird nichts gemerkt", not db.q1("SELECT 1 FROM regeln"))
e5, _ = abruf(11, 9.99, flix % 5)
pruef("paypal!: ohne Regel prüfen", e5["pruefen"] == 1)
main.eintrag_aendern(e5["id"], {"kategorie_id": kat_id, "bezeichnung": "Musterflix", "regel_lernen": True, "regel_ausdruecklich": True})
e6, _ = abruf(12, 10.99, flix % 6)
pruef("paypal!: Regel von Hand gilt", (e6["kategorisiert_durch"], e6["pruefen"]) == ("regel", 0))
e7, _ = abruf(13, 11.99, "107/PP.1234.PP/. Noch ein Laden, Ihr Einkauf bei Noch ein Laden")
pruef("paypal!: andere weiter prüfen", e7["pruefen"] == 1)
pruef("Privatperson nie merkbar", not k.von_hand_merkbar("PayPal *erika.beispiel") and not k.von_hand_merkbar(PP) and not k.von_hand_merkbar("Rewe"))
print("Alle Tests für mehrdeutige Händler bestanden")
