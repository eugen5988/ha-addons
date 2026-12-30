"""Überweisungen auf eigene Konten: IBAN vor dem Namen (MT940), Kontoinhaber, gemerkte Empfänger. Alle Daten erfunden."""
import hashlib
import json
import os
import sys
import tempfile
from datetime import date, datetime, timezone

T = tempfile.mkdtemp(prefix="ausgaben_test_")
json.dump({"ki_aktiv": False, "pytr_verzeichnis": T, "zugriffs_token": "test"}, open(T + "/opt.json", "w"))
os.environ.update(AUSGABEN_DB=T + "/t.db", AUSGABEN_OPTIONEN=T + "/opt.json", AUSGABEN_TLS=T + "/tls")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ausgaben"))

import mt940  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from app import db, fints_sync, tr_sync, umbuchung  # noqa: E402
from app.main import app  # noqa: E402


def pruef(name, bed):
    print(("OK   " if bed else "FEHL ") + name)
    assert bed, name


def iban(blz, konto):
    bban = f"{blz}{konto:010d}"
    return f"DE{98 - int(bban + '131400') % 97:02d}{bban}"


FREMD, DEPOT, EIGEN = iban("99999999", 1234567), iban("99999999", 7654321), iban("99999999", 42)
H = {"X-Ausgaben-Token": "test"}

pruef("IBAN und Name getrennt", umbuchung.iban_trennen(FREMD + "Max Muster") == (FREMD, "Max Muster"))
pruef("Nur IBAN", umbuchung.iban_trennen(FREMD) == (FREMD, ""))
pruef("Falsche Prüfsumme bleibt stehen", umbuchung.iban_trennen("DE00999999990001234567Max") == ("", "DE00999999990001234567Max"))
pruef("Händler bleibt unverändert", umbuchung.iban_trennen("DEICHMANN SCHUHE 1234567890123") == ("", "DEICHMANN SCHUHE 1234567890123"))

with TestClient(app) as c:
    bid = fints_sync.bank_anlegen({"name": "Testbank", "blz": "99999999", "url": "https://bank.invalid/fints", "login": "n", "pin": "1"})["id"]
    db.x("UPDATE banken SET konten=? WHERE id=?", (json.dumps([{"schluessel": EIGEN, "iban": EIGEN, "aktiv": True}]), bid))
    bank = fints_sync.bank_laden(bid)

    # echte MT940-Zerlegung der Bibliothek: Feld ?31 (IBAN) landet vor ?32 (Name)
    def buchung(tag, betrag, name, iban_, zweck, vz="D"):
        return f":61:2612{tag}12{tag}{vz}{betrag}NTRFNONREF\n:86:177?00Überweisung?20{zweck}?30TESTDEFF?31{iban_}?32{name}\n"
    roh = (":20:START\n:25:99999999/42\n:28C:1/1\n:60F:C261201EUR1000,00\n"
           + buchung("10", "150,00", "Max Muster", DEPOT, "Sparplaene") + buchung("11", "80,00", "Handwerk Beispiel GmbH", FREMD, "Rechnung 7")
           + buchung("12", "20,00", "Wer auch immer", EIGEN, "Tagesgeld") + ":62F:C261212EUR750,00\n-")
    def umsaetze():
        return [fints_sync._umsatz(t, {"schluessel": EIGEN}) for t in mt940.parse(roh)]
    u = umsaetze()
    pruef("Bank klebt die IBAN vor den Namen", u[0]["gegen_roh"] == DEPOT + "Max Muster")
    pruef("Name und IBAN erkannt", (u[0]["gegenpartei"], u[0]["iban_gegen"]) == ("Max Muster", DEPOT))
    fints_sync._referenzen(bank, u)
    alt = hashlib.sha1("|".join([str(bid), EIGEN, "2026-12-10", "-150.00", DEPOT + "Max Muster", "Sparplaene", "1"]).encode()).hexdigest()[:20]
    pruef("Kennung wie vor 1.82.0 (keine Doppelten)", u[0]["ref"] == f"bank{bid}:{alt}")

    class Klient:
        def get_information(self):
            return {"accounts": [{"owner_name": ["MUSTER, MAX"]}, {"owner_name": []}]}
    begriffe = fints_sync.umbuchung_begriffe()
    arten = lambda: [fints_sync._art(x, {EIGEN}, begriffe) for x in umsaetze()]  # noqa: E731
    pruef("Ohne Inhaber: Überweisung an unbekanntes Konto ist Ausgabe", arten() == ["ausgabe", "ausgabe", "umbuchung"])
    fints_sync.Job._inhaber_merken(None, Klient())
    pruef("Kontoinhaber gemerkt", umbuchung.inhaber() == ["MUSTER, MAX"])
    pruef("An sich selbst = Umbuchung", arten() == ["umbuchung", "ausgabe", "umbuchung"])
    pruef("Anderer Vorname, bloßer Nachname, Zusatz: keine Umbuchung",
          not any(umbuchung.ist_eigenes_konto(n) for n in ("Anna Muster", "Muster", "Max Muster Bau", "", None)))
    c.put("/api/banken/einstellungen", headers=H, json={"umbuchung_eigener_name": False})
    pruef("Abschaltbar", arten()[0] == "ausgabe")
    r = fints_sync._laufend_speichern(bank, umsaetze(), date(2026, 12, 1))
    pruef("Übernommen, Name ohne IBAN", r["neu"] == 2 and db.q1("SELECT 1 FROM eintraege WHERE haendler_roh='Max Muster' AND bezeichnung='Max Muster'"))

    # Im Eintrag „Ist eine Umbuchung“ mit Rückgängig
    e1 = db.q1("SELECT * FROM eintraege WHERE haendler_roh='Max Muster'")
    db.x("INSERT INTO eintraege(datum, betrag, betrag_eur, konto_id, quelle, quelle_ref, haendler_roh, bezeichnung) "
         "VALUES ('2026-11-10T00:00:00', 150, 150, ?, 'bank', 'bank1:frueher', 'MUSTER MAX', 'Sparplan')", (bank["konto_id"],))
    v = c.get(f"/api/eintraege/{e1['id']}/umbuchung", headers=H).json()
    pruef("Vorschau: beide Einträge", v == {"empfaenger": "Max Muster", "anzahl": 2, "summe": 300.0})
    r = c.post(f"/api/eintraege/{e1['id']}/umbuchung", headers=H, json={"alle": True}).json()
    pruef("Entfernt und gemerkt", r["anzahl"] == 2 and umbuchung.empfaenger() == ["Max Muster"] and arten()[0] == "umbuchung")
    pruef("Kommt beim nächsten Abruf nicht wieder", fints_sync._laufend_speichern(bank, umsaetze(), date(2026, 12, 1))["neu"] == 0)
    c.post("/api/eintraege/wiederherstellen", headers=H, json={"eintraege": r["papierkorb"]})
    c.put("/api/banken/einstellungen", headers=H, json={"umbuchung_empfaenger": []})
    pruef("Rückgängig", db.q1("SELECT COUNT(*) n FROM eintraege WHERE haendler_roh IN ('Max Muster','MUSTER MAX')")["n"] == 2)
    hand = c.post("/api/eintraege", headers=H, json={"datum": "2026-12-01T10:00:00", "betrag": 5, "waehrung": "EUR", "bezeichnung": "Eis"}).json()
    nr = hand.get("id") or hand.get("eintrag", {}).get("id")
    pruef("Nicht für Einträge von Hand", c.get(f"/api/eintraege/{nr}/umbuchung", headers=H).status_code == 422)

    # Trade Republic
    c.put("/api/banken/einstellungen", headers=H, json={"umbuchung_eigener_name": True})
    def tr(nr, titel, wert=-100.0, typ="PAYMENT_OUTBOUND"):
        return {"id": nr, "eventType": typ, "timestamp": "2026-12-15T10:00:00.000+0000", "title": titel, "subtitle": "Gesendet",
                "amount": {"value": wert, "currency": "EUR"}, "status": "EXECUTED"}
    tr_sync._verarbeiten([tr("a", "Max Muster"), tr("b", "Bondora AS"), tr("c", "Vermieter Beispiel"),
                          tr("d", "Trade Republic Shop", typ="CARD_TRANSACTION")], datetime(2026, 12, 1, tzinfo=timezone.utc))
    da = {r["quelle_ref"] for r in db.q("SELECT quelle_ref FROM eintraege WHERE quelle='tr'")}
    pruef("TR: eigene Konten ausgelassen, Rest übernommen", da == {"tr:c", "tr:d"})

    # Bestand vor 1.82.0 einmalig bereinigen
    kat = db.q1("SELECT id FROM kategorien LIMIT 1")["id"]
    alt_name = FREMD + "Handwerk Beispiel GmbH"
    from app.kategorisierung import normalisiere, regel_stand  # noqa: E402
    db.x("DELETE FROM einstellungen WHERE schluessel='iban_namen_bereinigt'")
    db.x("UPDATE eintraege SET haendler_roh=?, bezeichnung='Dach' WHERE haendler_roh='Handwerk Beispiel GmbH'", (alt_name,))
    db.x("INSERT INTO regeln(muster, kategorie_id, bezeichnung) VALUES (?,?,?)", (normalisiere(alt_name), kat, alt_name))
    umbuchung.bestand_bereinigen()
    e = db.q1("SELECT * FROM eintraege WHERE bezeichnung='Dach'")
    regel = db.q("SELECT muster, kategorie_id, bezeichnung FROM regeln WHERE muster LIKE '%handwerk%'")
    pruef("Bestand: Name bereinigt, eigene Bezeichnung bleibt", e["haendler_roh"] == "Handwerk Beispiel GmbH")
    pruef("Bestand: Regel zieht mit", [dict(r) for r in regel] == [{"muster": normalisiere("Handwerk Beispiel GmbH"), "kategorie_id": kat, "bezeichnung": "Handwerk Beispiel GmbH"}])

    db.setze_einstellung("umbuchung_begriffe", json.dumps(["umbuchung"]))
    db.x("DELETE FROM einstellungen WHERE schluessel='umbuchung_bondora'")
    fints_sync.schema_anlegen(); fints_sync.schema_anlegen()
    pruef("Bondora auch in gesicherter Liste, einmal", fints_sync.umbuchung_begriffe() == ["umbuchung", "bondora"])
    db.setze_einstellung("umbuchung_begriffe", json.dumps(["umbuchung"]))
    fints_sync.schema_anlegen()
    pruef("Wieder gelöschter Begriff bleibt weg", fints_sync.umbuchung_begriffe() == ["umbuchung"])
print("Alle Umbuchungs-Tests bestanden")
