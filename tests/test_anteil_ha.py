"""Eigenanteil aus Home Assistant: Summe von Entitäten, Stand Vormonat, angewendet auf die Buchung im Folgemonat
(z. B. Tibber-Abbuchung im Dezember → eigene Ladekosten November). HA wird nachgebaut. Alle Daten erfunden."""
import json
import os
import sys
import tempfile
from datetime import datetime

T = tempfile.mkdtemp(prefix="ausgaben_test_")
json.dump({"ki_aktiv": False, "pytr_verzeichnis": T, "zugriffs_token": "test"}, open(T + "/opt.json", "w"))
os.environ.update(AUSGABEN_DB=T + "/t.db", AUSGABEN_OPTIONEN=T + "/opt.json", AUSGABEN_TLS=T + "/tls")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ausgaben"))
from fastapi.testclient import TestClient  # noqa: E402
from app import anteile, db  # noqa: E402
from app.main import app  # noqa: E402


def pruef(name, bed):
    print(("OK   " if bed else "FEHL ") + name)
    assert bed, name


HA = {"input_number.auto_a_vormonat_eur": "120.5", "input_number.auto_b_vormonat_eur": "30.25",
      "sensor.temperatur": "21.3", "input_number.kaputt": "unavailable"}


def core_get(pfad):
    if pfad == "states":
        return [{"entity_id": k, "state": v, "attributes": {"friendly_name": k.split(".")[1],
                 "unit_of_measurement": "€" if "eur" in k else "°C"}} for k, v in HA.items()]
    eid = pfad.split("/", 1)[1]
    if eid not in HA:
        raise RuntimeError("404")
    return {"entity_id": eid, "state": HA[eid]}


anteile._core_get = core_get
# In den ersten 15 Minuten eines Monats liest die App absichtlich nichts – der Test soll auch dann laufen
_lesen = anteile.ha_lesen_und_merken
anteile.ha_lesen_und_merken = lambda jetzt=None: _lesen(jetzt or datetime.now().replace(hour=12))
heute = datetime.now()
monat_jetzt = heute.strftime("%Y-%m")
vormonat = anteile.vormonat(heute.date())

with TestClient(app) as c:
    H = {"X-Ausgaben-Token": "test"}
    kat = db.q1("SELECT id FROM kategorien WHERE einnahme=0")["id"]

    def eintrag(datum, betrag, roh="LASTSCHRIFT STROMANBIETER GMBH"):
        eid, _ = db.x("INSERT INTO eintraege(datum, betrag, waehrung, betrag_eur, kategorie_id, bezeichnung, haendler_roh) "
                      "VALUES (?, ?, 'EUR', ?, ?, 'Strom', ?)", (datum, betrag, betrag, kat, roh))
        return eid

    alt = eintrag("2024-03-20T10:00:00", 200)            # alte Abbuchung: bleibt voll
    db.x("UPDATE eintraege SET anteil=1 WHERE id=?", (alt,))
    jetzt = eintrag(f"{monat_jetzt}-02T10:00:00", 300)   # Abbuchung in diesem Monat → Wert Vormonat

    # vorher von Hand: fester Betrag unter kürzerem Muster (z. B. aus einem Eintrag ohne Händlertext)
    db.x("INSERT INTO anteil_regeln(muster, name, art, wert) VALUES ('lastschrift', 'Strom', 'betrag', 125.33)")
    a = c.get(f"/api/anteile/ha?eintrag={jetzt}", headers=H).json()
    pruef("Auswahl: Euro-Werte zuerst, nur Zahlen", [x["entity_id"] for x in a["entitaeten"]][:2] ==
          ["input_number.auto_a_vormonat_eur", "input_number.auto_b_vormonat_eur"]
          and "input_number.kaputt" not in [x["entity_id"] for x in a["entitaeten"]])
    pruef("Monat der Buchung = Vormonat", a["monat"] == vormonat == a["vormonat_jetzt"])

    pruef("Ungültige Entität abgelehnt", c.post(f"/api/eintraege/{jetzt}/anteil_ha", headers=H,
                                                json={"entitaeten": ["input_number.kaputt"]}).status_code == 422)
    r = c.post(f"/api/eintraege/{jetzt}/anteil_ha", headers=H,
               json={"entitaeten": ["input_number.auto_a_vormonat_eur", "input_number.auto_b_vormonat_eur"]}).json()
    e = r["eintrag"]
    pruef("Anteil = Summe / Betrag", abs(e["anteil"] - 150.75 / 300) < 1e-9 and r["summe"] == 150.75)
    pruef("Herkunft vermerkt", e["anteil_info"] == f"HA {vormonat}: 150.75")
    pruef("Ältere Buchung unverändert", db.q1("SELECT anteil FROM eintraege WHERE id=?", (alt,))["anteil"] == 1)
    pruef("Fester Betrag wurde ersetzt", [x["art"] for x in c.get("/api/anteile", headers=H).json()] == ["ha"])
    pruef("Regel in der Liste", any(x["art"] == "ha" and "2 Werte" in x["text"] for x in c.get("/api/anteile", headers=H).json()))

    # Wert ändert sich nachträglich (z. B. Grundgebühr beim Monatsabschluss) → Anteil zieht nach
    HA["input_number.auto_a_vormonat_eur"] = "130.5"
    anteile.ha_lesen_und_merken()
    pruef("Späterer Monatsabschluss zieht nach", abs(db.q1("SELECT anteil FROM eintraege WHERE id=?", (jetzt,))["anteil"] - 160.75 / 300) < 1e-9)

    # Neue Abbuchung desselben Händlers: Anteil automatisch, sobald neu angelegt
    neu = eintrag(f"{monat_jetzt}-03T10:00:00", 100)
    anteile.neue_anwenden()
    pruef("Neuer Eintrag: Anteil höchstens voller Betrag", db.q1("SELECT anteil FROM eintraege WHERE id=?", (neu,))["anteil"] == 1.0)

    # Monatswert fehlt (Buchung im nächsten Monat, HA noch nicht weiter) → bleibt offen
    naechster = (heute.replace(day=28) + __import__("datetime").timedelta(days=5)).strftime("%Y-%m")
    spaeter = eintrag(f"{naechster}-15T10:00:00", 250)
    anteile.neue_anwenden()
    pruef("Ohne Monatswert bleibt der Anteil offen", db.q1("SELECT anteil FROM eintraege WHERE id=?", (spaeter,))["anteil"] is None)

    # Von Hand geändert → HA fasst ihn nicht mehr an
    c.put(f"/api/eintraege/{jetzt}", headers=H, json={"anteil_text": "50 %", "anteil_regel": False})
    HA["input_number.auto_b_vormonat_eur"] = "40"
    anteile.ha_lesen_und_merken()
    x = db.q1("SELECT anteil, anteil_info FROM eintraege WHERE id=?", (jetzt,))
    pruef("Handänderung bleibt", x["anteil"] == 0.5 and x["anteil_info"] is None)

    # Regel entfernen
    r = c.post(f"/api/eintraege/{neu}/anteil_ha", headers=H, json={"entitaeten": []}).json()
    pruef("Regel entfernt", not any(x["art"] == "ha" for x in c.get("/api/anteile", headers=H).json()) and r["eintrag"]["anteil"] == 1)

    # Monatswechsel-Minuten werden ausgelassen
    pruef("Kein Lesen kurz nach Mitternacht am 1.", anteile.ha_lesen_und_merken(datetime(2027, 1, 1, 0, 5)) == 0)

print("Alle HA-Anteil-Tests bestanden")
