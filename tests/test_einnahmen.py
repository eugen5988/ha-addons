"""Einnahmen: Kategorien mit Erkennungsbegriffen, Import (Bank laufend/nachholen, Trade Republic), getrennt von Ausgaben."""
import json
import os
import sys
import tempfile
from datetime import date, datetime, timezone

T = tempfile.mkdtemp(prefix="ausgaben_test_")
json.dump({"ki_aktiv": False, "pytr_verzeichnis": T, "zugriffs_token": "test"}, open(T + "/opt.json", "w"))
os.environ.update(AUSGABEN_DB=T + "/t.db", AUSGABEN_OPTIONEN=T + "/opt.json", AUSGABEN_TLS=T + "/tls")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ausgaben"))
from fastapi.testclient import TestClient  # noqa: E402
from app import db, fints_sync, kategorisierung, tr_sync  # noqa: E402
from app.main import app  # noqa: E402


def pruef(name, bed):
    print(("OK   " if bed else "FEHL ") + name)
    assert bed, name


H = {"X-Ausgaben-Token": "test"}
with TestClient(app) as c:
    kats = {k["name"]: k for k in c.get("/api/meta", headers=H).json()["kategorien"]}
    pruef("Standard-Ausgabenkategorien da", "Lebensmittel & Drogerie" in kats or len([k for k in kats.values() if not k["einnahme"]]) > 5)
    pruef("Einnahme-Kategorien angelegt", all(kats[n]["einnahme"] == 1 for n in ("Gehalt", "Elterngeld", "Kindergeld", "Sonstige Einnahmen")))
    pruef("Familienkasse -> Kindergeld", kategorisierung.einnahme_kategorie("FAMILIENKASSE NRW", "KG 123")["name"] == "Kindergeld")
    pruef("Lohn/Gehalt -> Gehalt", kategorisierung.einnahme_kategorie("Firma GmbH", "LOHN/GEHALT 12/2026")["name"] == "Gehalt")
    pruef("Unbekannt -> keine", kategorisierung.einnahme_kategorie("Dennis", "Kino") is None)
    pruef("KI bekommt keine Einnahme-Kategorien", all(k["name"] not in ("Gehalt", "Kindergeld")
                                                      for k in db.q("SELECT name FROM kategorien WHERE archiviert=0 AND COALESCE(einnahme,0)=0")))

    # Bank laufend
    konto = db.konto_id("Bargeld")
    bank = {"id": 9, "konto_id": konto}

    def umsatz(gegen, zweck, betrag, ref):
        return {"konto": "DE00", "datum": date.today().isoformat(), "betrag_konto": betrag, "waehrung": "EUR",
                "gegenpartei": gegen, "zweck": zweck, "buchungstext": "Gutschrift" if betrag > 0 else "Lastschrift",
                "iban_gegen": "", "ref": ref}

    r = fints_sync._laufend_speichern(bank, [umsatz("Arbeitgeber GmbH", "Gehalt 12/2026", 3000.0, "g1"),
                                             umsatz("Familienkasse", "Kindergeld", 255.0, "g2"),
                                             umsatz("Dennis", "Kino zurück", 12.0, "g3"),
                                             umsatz("REWE", "Einkauf", -40.0, "a1")], date(2026, 1, 1))
    pruef("Laufend: 2 Einnahmen + 1 Ausgabe, Rest ausgelassen", r["neu"] == 3 and r["einnahmen"] == 2 and r["gutschriften"] == 1)
    g = db.q1("SELECT e.betrag, e.bezeichnung, e.pruefen, k.name FROM eintraege e JOIN kategorien k ON k.id=e.kategorie_id WHERE e.betrag=-3000")
    pruef("Gehalt als Einnahme gespeichert (negativ, ohne Prüfen)", g["betrag"] == -3000.0 and g["name"] == "Gehalt" and g["pruefen"] == 0)

    # Trade Republic: eingehende Überweisung mit Gehalt
    tr_sync._verarbeiten([{"id": "t1", "eventType": "BANK_TRANSACTION_INCOMING", "timestamp": datetime.now(timezone.utc).isoformat(),
                           "title": "Arbeitgeber GmbH", "subtitle": "Gehalt", "amount": {"value": 100.0, "currency": "EUR"},
                           "status": "EXECUTED"},
                          {"id": "t2", "eventType": "BANK_TRANSACTION_INCOMING", "timestamp": datetime.now(timezone.utc).isoformat(),
                           "title": "Max", "subtitle": "Pizza", "amount": {"value": 10.0, "currency": "EUR"}, "status": "EXECUTED"}],
                         datetime(2026, 1, 1, tzinfo=timezone.utc))
    pruef("TR: Gehalt übernommen, Pizza-Rückzahlung nicht",
          db.q1("SELECT 1 FROM eintraege WHERE quelle_ref='tr:t1'") and not db.q1("SELECT 1 FROM eintraege WHERE quelle_ref='tr:t2'"))

    # Auswertungen: Einnahmen zählen nie als Ausgabe
    m = c.get("/api/meta", headers=H).json()
    pruef("Monat zählt nur Ausgaben", m["kennzahlen"]["monat"][0] == 40.0)
    heute = date.today().isoformat()
    pruef("Übersicht-Kategorien ohne Einnahmen", c.get("/api/auswertung/kategorien", headers=H,
                                                    params={"von": heute, "bis": heute}).json()["gesamt"] == 40.0)
    e = c.get("/api/einnahmen", headers=H, params={"von": heute, "bis": heute}).json()
    pruef("Einnahmen-Summe und -Kategorien", e["gesamt"] == 3355.0 and e["kategorien"][0]["name"] == "Gehalt" and e["reihe"][0]["summe"] == 3355.0)
    liste = c.get("/api/eintraege", headers=H).json()
    pruef("Einträge: Summe nur Ausgaben, Einnahmen extra", liste["summe"] == 40.0 and liste["einnahmen"] == 3355.0 and liste["anzahl"] == 4)
    such = c.get("/api/eintraege", headers=H, params={"q": "Kindergeld"}).json()
    pruef("Suche findet Einnahme (mit Kategorie-Suche)", such["anzahl"] == 1 and such["einnahmen"] == 255.0)
    ohne = c.get("/api/eintraege", headers=H, params={"einnahmen": 0}).json()
    pruef("Einträge ohne Einnahmen (Einstellung)", ohne["anzahl"] == 1)
    pruef("Kategorie Gehalt gefiltert zeigt Gehalt", c.get("/api/eintraege", headers=H, params={"kategorie": kats["Gehalt"]["id"]}).json()["anzahl"] == 2)

    # Abschalten
    c.put("/api/einstellungen", headers=H, json={"einnahmen_erfassen": False})
    r = fints_sync._laufend_speichern(bank, [umsatz("Arbeitgeber GmbH", "Gehalt 01/2027", 3000.0, "g9")], date(2026, 1, 1))
    pruef("Erfassen aus: Gehalt ausgelassen", r["neu"] == 0)
    c.put("/api/einstellungen", headers=H, json={"einnahmen_erfassen": True})

    # Nachholen: erkannte Einnahme wird angeboten
    erg = fints_sync._nachholen_speichern({"id": 1, "konto_id": konto},
                                          [umsatz("Elterngeldstelle", "Elterngeld Jona", 1200.0, "n1"),
                                           umsatz("Max", "Rückzahlung", 30.0, "n2")])
    pruef("Nachholen: Elterngeld angeboten, Rückzahlung nicht", erg["einnahme"] == 1 and erg["gutschrift"] == 1)

    # Nachholen nur Einnahmen: erkannte vorgewählt, weitere Gutschriften angeboten, Ausgaben ausgelassen
    erg = fints_sync._nachholen_speichern({"id": 1, "konto_id": konto},
                                          [umsatz("Familienkasse", "Kindergeld 03/2026", 250.0, "m1"),
                                           umsatz("Bundeskasse", "Zahlung", 1980.0, "m2"),
                                           umsatz("REWE", "Einkauf", -30.0, "m3"),
                                           umsatz("Max", "Übertrag auf eigenes Konto", -100.0, "m4")], nur_einnahmen=True)
    pruef("Nur Einnahmen: 1 erkannt, 1 weitere, 2 ausgelassen",
          erg["einnahme"] == 1 and erg["weitere_gutschriften"] == 1 and erg["ausgelassen"] == 2 and erg["ausgabe"] == 0)
    w = db.q1("SELECT n.*, k.name kn FROM bank_nachholen n JOIN kategorien k ON k.id=n.kategorie_id WHERE n.art='gutschrift'")
    pruef("Weitere Gutschrift als Sonstige Einnahmen vorbelegt", w["kn"] == "Sonstige Einnahmen" and w["betrag"] == -1980.0)
    pruef("Ergebnistext", fints_sync._ergebnis_text("nachholen", erg).startswith("2 Gutschriften zur Durchsicht bereit"))
    fints_sync.nachholen_uebernehmen([{"id": w["id"]}])
    pruef("Übernommen als Einnahme", c.get("/api/einnahmen", headers=H, params={"von": w["datum"], "bis": w["datum"]}).json()["gesamt"] >= 1980.0)

    # Gehalt mit Umbuchungs-Begriff (eigener Name) im Zweck bleibt Einnahme
    db.setze_einstellung("umbuchung_begriffe", json.dumps(["muster name"]))
    erg = fints_sync._nachholen_speichern({"id": 1, "konto_id": konto},
                                          [umsatz("Firma AG", "Gehalt 10/2026 Muster Name", 4100.0, "u1")], nur_einnahmen=True)
    pruef("Gehalt trotz Umbuchungs-Begriff erkannt", erg["einnahme"] == 1 and erg["ausgelassen"] == 0)

    # früher verworfene Gutschrift wird bei „Nur Einnahmen“ wieder angeboten
    alt = [umsatz("Familienkasse", "Kindergeld 09/2026", 255.0, "v1")]
    fints_sync._nachholen_speichern({"id": 1, "konto_id": konto}, alt)
    db.x("UPDATE bank_nachholen SET status='verworfen' WHERE zweck='Kindergeld 09/2026'")
    erg = fints_sync._nachholen_speichern({"id": 1, "konto_id": konto}, [dict(x) for x in alt], nur_einnahmen=True)
    pruef("Verworfene Gutschrift neu angeboten", erg["einnahme"] == 1)

    # schon als Erstattung übernommene Gutschrift wird als Einnahme eingeordnet
    u = umsatz("Familienkasse", "Kindergeld 08/2026", 255.0, "x")
    fints_sync._referenzen({"id": 1}, [u])
    andere = db.q1("SELECT id FROM kategorien WHERE einnahme=0 LIMIT 1")["id"]
    db.x("INSERT INTO eintraege(datum, betrag, waehrung, betrag_eur, kategorie_id, bezeichnung, quelle, quelle_ref, konto_id) "
         "VALUES (?, -255, 'EUR', -255, ?, 'Erstattung', 'bank', ?, ?)", (u["datum"], andere, u["ref"], konto))
    erg = fints_sync._nachholen_speichern({"id": 1, "konto_id": konto}, [umsatz("Familienkasse", "Kindergeld 08/2026", 255.0, "x")], nur_einnahmen=True)
    k = db.q1("SELECT k.einnahme FROM eintraege e JOIN kategorien k ON k.id=e.kategorie_id WHERE e.quelle_ref=?", (u["ref"],))
    pruef("Vorhandener Eintrag umgestellt", erg["umgestellt"] == 1 and k["einnahme"] == 1)
    pruef("Ergebnistext nennt Umstellung", "als Einnahme eingeordnet" in fints_sync._ergebnis_text("nachholen", erg))

    # Kategorie-Begriffe pflegen
    r = c.put(f"/api/kategorien/{kats['Sonstige Einnahmen']['id']}", headers=H, json={"begriffe": "Bundeskasse; Rente\nBUNDESKASSE"})
    pruef("Begriffe bereinigt", r.json()["begriffe"] == "bundeskasse, rente")
print("Alle Einnahmen-Tests bestanden")
