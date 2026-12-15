"""Diagnose-Datei (ohne Zugangsdaten), Massenänderung der Kategorie mit Rückgängig, Kategorie „immer fix“."""
import json
import os
import sys
import tempfile

T = tempfile.mkdtemp(prefix="ausgaben_test_")
json.dump({"ki_aktiv": False, "pytr_verzeichnis": T, "zugriffs_token": "geheimes-token-123",
           "anthropic_api_key": "sk-ant-testschluessel-xyz"}, open(T + "/opt.json", "w"))
os.environ.update(AUSGABEN_DB=T + "/t.db", AUSGABEN_OPTIONEN=T + "/opt.json", AUSGABEN_TLS=T + "/tls")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ausgaben"))
from fastapi.testclient import TestClient  # noqa: E402
from app import db  # noqa: E402
from app.main import app  # noqa: E402


def pruef(name, bed):
    print(("OK   " if bed else "FEHL ") + name)
    assert bed, name


H = {"X-Ausgaben-Token": "geheimes-token-123"}
with TestClient(app) as c:
    kats = {k["name"]: k for k in c.get("/api/meta", headers=H).json()["kategorien"]}
    wohnen = next(k for k in kats.values() if not k["einnahme"])
    konto = db.konto_id("Bargeld")

    # Zugangsdaten anlegen, die nie in der Datei landen dürfen
    db.setze_einstellung("tr_pin", "4711")
    db.setze_einstellung("tr_telefon", "+4915112345678")
    db.setze_einstellung("fints_produkt_id", "ABCDEF1234567890XYZ")
    db.x("INSERT INTO banken(name, blz, url, login, pin, konten) VALUES (?,?,?,?,?,?)",
         ("comdirect", "20041144", "https://fints.example", "43211234", "98765",
          json.dumps([{"iban": "DE93200411440123454800", "name": "Girokonto"}])))
    for i, (bez, betrag, notiz) in enumerate([("Miete", 1290, "Dauerauftrag"), ("Miete", 1290, ""), ("Mieterverein Beitrag", 80, ""),
                                              ("REWE", 42.1, "Notiz mit PIN 98765 und Telefon 015112345678")]):
        c.post("/api/eintraege", headers=H, json={"datum": f"2026-1{i % 2}-0{i + 1}T10:00", "betrag": betrag, "waehrung": "EUR",
                                                    "kategorie_id": wohnen["id"], "bezeichnung": bez, "notiz": notiz, "konto_id": konto})

    # Diagnose-Datei
    r = c.post("/api/diagnose", headers=H, json={"app": {"speicher": {"ausgaben_wk_fix": ["miete"]}}})
    pruef("Diagnose: JSON-Datei", r.status_code == 200 and "attachment" in r.headers["content-disposition"])
    text = r.text
    d = json.loads(text)
    for geheim in ("4711", "+4915112345678", "015112345678", "ABCDEF1234567890XYZ", "43211234", "98765",
                   "geheimes-token-123", "sk-ant-testschluessel-xyz"):
        pruef(f"Diagnose enthält nicht {geheim[:6]}…", geheim not in text)
    pruef("IBAN gekürzt", "DE93200411440123454800" not in text and "DE93…4800" in text)
    pruef("Einträge vollständig", d["zeitraum_eintraege"]["anzahl"] == 4 and "bezeichnung" in d["eintraege"]["spalten"])
    pruef("Kategorien und Einstellungen dabei", len(d["kategorien"]) >= 5 and d["einstellungen"]["tr_pin"] == "gesetzt")
    pruef("Bank ohne PIN", d["banken"][0]["pin"].startswith("gesetzt") and d["banken"][0]["blz"] == "20041144")
    pruef("Geräte-Einstellungen dabei", d["app"]["speicher"]["ausgaben_wk_fix"] == ["miete"])
    pruef("Protokoll dabei", isinstance(d["protokoll"], list))
    d2 = json.loads(c.post("/api/diagnose", headers=H, json={"notizen": False}).text)
    pruef("Ohne Notizen", "notiz" not in d2["eintraege"]["spalten"])
    r = c.post("/api/diagnose", headers=H, json={"jahre": 1})
    pruef("Nur letztes Jahr", r.status_code == 200)

    # Massenänderung
    r = c.post("/api/eintraege/kategorie", headers=H, json={"filter": {}, "kategorie_id": wohnen["id"]})
    pruef("Ohne Filter abgelehnt", r.status_code == 422)
    miete = c.post("/api/kategorien", headers=H, json={"name": "Miete", "icon": "🔑", "fix": 1}).json()
    pruef("Kategorie mit „immer fix“ angelegt", miete["fix"] == 1)
    r = c.post("/api/eintraege/kategorie", headers=H, json={"filter": {"q": "Miete Dauerauftrag"}, "kategorie_id": miete["id"]}).json()
    pruef("Massenänderung trifft nur passende", r["anzahl"] == 1)
    r = c.post("/api/eintraege/kategorie", headers=H, json={"filter": {"q": "miete"}, "kategorie_id": miete["id"]}).json()
    pruef("Massenänderung: übrige verschoben (Mieterverein inklusive)", r["anzahl"] == 2)
    c.post("/api/eintraege/kategorie", headers=H, json={"vorher": r["vorher"]})
    n = db.q1("SELECT COUNT(*) n FROM eintraege WHERE kategorie_id=?", (miete["id"],))["n"]
    pruef("Rückgängig stellt alte Kategorie wieder her", n == 1)
    k = c.put(f"/api/kategorien/{miete['id']}", headers=H, json={"fix": 0}).json()
    pruef("Fix-Schalter abwählbar", k["fix"] == 0 and k["icon"] == "🔑")
    k = c.put(f"/api/kategorien/{kats['Gehalt']['id']}", headers=H, json={"fix": 1}).json()
    pruef("Einnahme-Kategorie nie fix", k["fix"] == 0)

    # Reihenfolge per Ziehen
    ids = [k["id"] for k in c.get("/api/meta", headers=H).json()["kategorien"] if not k["archiviert"]]
    neu = [ids[2], ids[0], ids[1]] + ids[3:]
    pruef("Reihenfolge gesichert", c.post("/api/kategorien/reihenfolge", headers=H, json={"ids": neu}).status_code == 200)
    jetzt = [k["id"] for k in c.get("/api/meta", headers=H).json()["kategorien"] if not k["archiviert"]]
    pruef("Meta liefert neue Reihenfolge", jetzt[:3] == neu[:3])
    pruef("Leere Reihenfolge abgelehnt", c.post("/api/kategorien/reihenfolge", headers=H, json={"ids": []}).status_code == 422)

    # Schnelleingabe „Glühwein 12“: Kategorie aus eigenen Einträgen, Einnahmen über Begriffe
    for i in range(2):
        c.post("/api/eintraege", headers=H, json={"datum": f"2026-12-0{i + 1}T18:00", "betrag": 4, "waehrung": "EUR",
                                                    "kategorie_id": wohnen["id"], "bezeichnung": "Glühwein", "konto_id": konto})
    r = c.get("/api/schnellerfassung", headers=H, params={"name": "glühwein", "betrag": 12}).json()
    pruef("Schnelleingabe: Kategorie aus Einträgen", r["kategorie_id"] == wohnen["id"] and r["quelle"] == "verlauf")
    pruef("Schnelleingabe: übliche Schreibweise", r["bezeichnung"] == "Glühwein")
    r = c.get("/api/schnellerfassung", headers=H, params={"name": "Familienkasse", "einnahme": 1}).json()
    pruef("Schnelleingabe: Einnahme über Begriffe", r["kategorie_id"] == kats["Kindergeld"]["id"])
    r = c.get("/api/schnellerfassung", headers=H, params={"name": "Zuckerwatte"}).json()
    pruef("Schnelleingabe: unbekannt ohne KI", r["kategorie_id"] is None)
print("Alle Diagnose-Tests bestanden")
