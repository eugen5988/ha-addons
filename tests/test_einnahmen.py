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
    pruef("Unbekannt -> keine", kategorisierung.einnahme_kategorie("Max", "Kino") is None)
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
                                             umsatz("Max", "Kino zurück", 12.0, "g3"),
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

    # Trade Republic: Zinsen laufend und frühere (danach wieder entfernt, damit die Summen unten stimmen)
    def ereignis(i, typ, titel, unter, wert, zeit, status="EXECUTED"):
        return {"id": i, "eventType": typ, "timestamp": zeit, "title": titel, "subtitle": unter,
                "amount": {"value": wert, "currency": "EUR"}, "status": status}
    pruef("Kategorie Zinsen angelegt", kats["Zinsen"]["einnahme"] == 1 and "zinsen" in kats["Zinsen"]["begriffe"])
    jetzt = datetime.now(timezone.utc).isoformat()
    name = lambda ref: (db.q1("SELECT k.name FROM eintraege e JOIN kategorien k ON k.id=e.kategorie_id WHERE quelle_ref=?", (ref,)) or {}).get("name")
    tr_sync._verarbeiten([ereignis("z1", "INTEREST_PAYOUT", "Zinsen", "2 % p.a.", 5.5, jetzt), ereignis("z2", None, "Zinsen", "", 4.5, jetzt),
                          ereignis("z3", "INTEREST_CHARGE", "Zinsen", "", -3, jetzt), ereignis("z4", "CREDIT", "Muster AG", "Bardividende", 7, jetzt),
                          ereignis("z5", "TRADE_INVOICE", "Zinsen ETF", "Verkaufsorder", 90, jetzt)], datetime(2026, 1, 1, tzinfo=timezone.utc))
    pruef("TR: Zinsen übernommen, auch ohne Ereignistyp", name("tr:z1") == name("tr:z2") == "Zinsen")
    pruef("TR: Sollzinsen, Dividende ohne Begriff und Verkauf nicht", not any(name(f"tr:{z}") for z in ("z3", "z4", "z5")))
    db.x("UPDATE kategorien SET begriffe=begriffe || ', dividende' WHERE name='Zinsen'")
    pruef("TR: Dividende mit Begriff", tr_sync._einnahme(ereignis("z4", "CREDIT", "Muster AG", "Bardividende", 7, jetzt), "CREDIT")["name"] == "Zinsen")
    db.x("DELETE FROM eintraege WHERE quelle_ref IN ('tr:z1','tr:z2')")

    alt = [ereignis(f"y{m}", "INTEREST_PAYOUT", "Zinsen", "", 10 + m, f"2024-0{m}-01T08:00:00.000+0000") for m in range(1, 6)]
    alt += [ereignis("y9", "INTEREST_PAYOUT", "Zinsen", "", 99, "2024-08-01T08:00:00.000+0000", "CANCELED")]
    db.setze_einstellung("geloescht:tr:y1", "1")
    db.x("INSERT INTO eintraege(datum, betrag, waehrung, betrag_eur, kategorie_id, bezeichnung, quelle) VALUES ('2024-02-02T10:00:00', -12, 'EUR', -12, ?, 'Zinsen', 'manuell')", (kats["Zinsen"]["id"],))
    pruef("Vorschau ohne Suche", c.get("/api/tr/einnahmen", headers=H).json()["funde"] is None)
    tr_sync._funde = tr_sync._einnahmen_suchen(alt)
    f = c.get("/api/tr/einnahmen", headers=H).json()["funde"]
    pruef("Frühere: ohne Gelöschte, Abgebrochene und von Hand Erfasste", [(x["datum"][:7], x["betrag"]) for x in f] == [("2024-03", 13), ("2024-04", 14), ("2024-05", 15)])
    db.setze_einstellung("tr_import_ab", "2026-01-01T00:00:00")
    pruef("Frühere ab Datum übernommen", c.post("/api/tr/einnahmen", headers=H, json={"ab": "2024-04-01"}).json()["neu"] == 2 and not name("tr:y3"))
    pruef("… und nicht als „vor dem Stichtag“ gemeldet oder entfernt", tr_sync.vor_stichtag() == 0 and tr_sync.vor_stichtag_entfernen() == 0 and name("tr:y5") == "Zinsen")
    pruef("Zweites Übernehmen legt nichts doppelt an", c.post("/api/tr/einnahmen", headers=H, json={}).json()["neu"] == 0)
    db.x("DELETE FROM eintraege WHERE datum < '2025-01-01'")
    db.setze_einstellung("tr_import_ab", "")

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
                                          [umsatz("Elterngeldstelle", "Elterngeld Kind", 1200.0, "n1"),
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
    # Quellen: zwei Arbeitgeber unterscheiden, benennen, für künftige merken
    db.x("DELETE FROM eintraege")
    db.setze_einstellung("einnahmen_erfassen", "1")
    g, z = kats["Gehalt"]["id"], kats["Zinsen"]["id"]
    for d, b, k, n, roh in [("2025-01-28", 3000, g, "Gehalt", "FIRMA A GMBH"), ("2025-02-26", 3100, g, "Gehalt", "Firma A GmbH"), ("2025-02-27", 2000, g, "Gehalt", "Firma B"),
                            ("2025-02-01", 5, z, "Zinsen", "Zinsen")]:
        db.x("INSERT INTO eintraege(datum, betrag, waehrung, betrag_eur, kategorie_id, bezeichnung, haendler_roh, konto_id, quelle) VALUES (?,?,'EUR',?,?,?,?,?,'bank')",
             (d + "T00:00:00", -b, -b, k, n, roh, konto))
    lesen = lambda **p: c.get("/api/einnahmen/verlauf", headers=H, params={"von": "2025-01-01", "bis": "2025-12-31", **p}).json()
    v = lesen()
    pruef("Zwei Arbeitgeber getrennt, Zinsen nach Konto", [(q["name"], q["summe"], q["benannt"]) for q in v["quellen"]] == [("Firma A GmbH", 6100, False), ("Firma B", 2000, False), ("Bargeld", 5, False)])
    pruef("Je Monat und je Jahr", len(v["reihe"]) == 4 and len(lesen(einheit="jahr")["reihe"]) == 3)
    nennen = lambda **d: c.post("/api/einnahmen/quelle", headers=H, json=d)
    r = nennen(quelle=v["quellen"][0]["quelle"], name="Gehalt Eins").json()
    pruef("Quelle benannt", r["anzahl"] == 2 and lesen()["quellen"][0]["name"] == "Gehalt Eins" and lesen()["quellen"][0]["benannt"])
    fints_sync._laufend_speichern(bank, [umsatz("FIRMA A GMBH", "LOHN/GEHALT 01", 3200.0, "q1"), umsatz("Firma C", "Gehalt", 900.0, "q2")], date(2026, 1, 1))
    pruef("Künftige bekommen den Namen, andere nicht", [db.q1("SELECT bezeichnung b FROM eintraege WHERE betrag=?", (x,))["b"] for x in (-3200, -900)] == ["Gehalt Eins", "Gehalt"])
    nennen(vorher=r["vorher"], quellen=r["quellen"])
    pruef("Rückgängig", lesen()["quellen"][0]["name"] == "Firma A GmbH" and not db.q("SELECT 1 FROM einnahme_quellen"))
    pruef("Ungültiges abgelehnt", (nennen(quelle="x", name="y").status_code, nennen(quelle="x", name=" ").status_code) == (404, 422))
    nennen(quelle=v["quellen"][0]["quelle"], name="Gehalt"); nennen(quelle=v["quellen"][1]["quelle"], name="Lohn"); nennen(quelle=v["quellen"][0]["quelle"], name="Lohn")
    pruef("Gleicher Name fasst zusammen", [(q["name"], q["summe"]) for q in lesen()["quellen"]] == [("Lohn", 8100), ("Bargeld", 5)])
    pruef("TR-Zinsen: Name je Konto", kategorisierung.einnahme_absender("Zinsen", "Zinsen", 7) == "konto:7")

print("Alle Einnahmen-Tests bestanden")
