"""Monatsbericht: Einnahmen, Ausgaben, Differenz, Ø 12 Monate, Top 5 variable Ausgaben ohne Miete, Text und
Versand über Home Assistant (nachgebaut). Alle Daten erfunden."""
import json
import os
import sys
import tempfile
from datetime import date, datetime

T = tempfile.mkdtemp(prefix="ausgaben_test_")
json.dump({"ki_aktiv": False, "pytr_verzeichnis": T, "zugriffs_token": "test"}, open(T + "/opt.json", "w"))
os.environ.update(AUSGABEN_DB=T + "/t.db", AUSGABEN_OPTIONEN=T + "/opt.json", AUSGABEN_TLS=T + "/tls")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ausgaben"))
from fastapi.testclient import TestClient  # noqa: E402
from app import db, monatsbericht  # noqa: E402
from app.main import app  # noqa: E402


def pruef(name, bed):
    print(("OK   " if bed else "FEHL ") + name)
    assert bed, name


GESENDET = []


def core(methode, pfad, daten=None):
    if pfad == "services":
        return [{"domain": "notify", "services": {"mobile_app_handy": {}, "telegram_ich": {}, "send_message": {}}},
                {"domain": "telegram_bot", "services": {"send_message": {}}}]
    GESENDET.append((pfad, daten))
    return []


monatsbericht._core = core

with TestClient(app) as c:
    H = {"X-Ausgaben-Token": "test"}

    def kat(name, einnahme=0, fix=0):
        kid, _ = db.x("INSERT INTO kategorien(name, icon, einnahme, fix, sortierung) VALUES (?, '🧪', ?, ?, 999)", (name, einnahme, fix))
        return kid

    miete, essen, technik, abo, gehalt = kat("Test Miete"), kat("Test Essen"), kat("Test Technik"), kat("Test Abos"), kat("Test Gehalt", 1)

    def e(tag, betrag, name, k):
        db.x("INSERT INTO eintraege(datum, betrag, waehrung, betrag_eur, kategorie_id, bezeichnung) VALUES (?, ?, 'EUR', ?, ?, ?)",
             (tag + "T10:00:00", betrag, betrag, k, name))

    # 14 Monate: Gehalt, Miete, Abo (wiederkehrend = fix), dazu Einkäufe
    for i in range(14):
        j, m = (2025 + (i + 9) // 12, (i + 9) % 12 + 1)  # Okt 2025 … Nov 2026
        e(f"{j}-{m:02d}-01", -3000, "Gehalt Firma", gehalt)
        e(f"{j}-{m:02d}-02", 1000, "Vermieter", miete)
        e(f"{j}-{m:02d}-05", 12.99, "Streamingdienst", abo)
        e(f"{j}-{m:02d}-10", 300 if i == 13 else 200 + (i * 53) % 150, "Supermarkt", essen)  # schwankt: variabel
    # Berichtsmonat November 2026: variable Einzelposten
    e("2026-11-03", 899, "Fernseher", technik)
    e("2026-11-12", 85, "Restaurant", essen)
    e("2026-11-20", 400, "Nebenkostennachzahlung", miete)   # Miete-Kategorie: nicht in den Top 5
    for n, b in [("Bäcker", 5), ("Kiosk", 3), ("Imbiss", 12), ("Café", 8)]:
        e("2026-11-15", b, n, essen)

    d = monatsbericht.daten("2026-11", heute=date(2026, 12, 1))
    pruef("Einnahmen", d["einnahmen"] == 3000)
    pruef("Ausgaben", d["ausgaben"] == round(1000 + 12.99 + 300 + 899 + 85 + 400 + 28, 2))
    pruef("Differenz", d["differenz"] == round(3000 - d["ausgaben"], 2))
    pruef("Fix erkannt (Miete, Abo)", d["fix"] == 1012.99)
    # Am Eintrag gesetzt geht Automatik und Kategorie vor
    nr = lambda name, tag: db.q1("SELECT id FROM eintraege WHERE bezeichnung=? AND datum LIKE ?", (name, tag + "%"))["id"]  # noqa: E731
    fix = lambda **k: c.post("/api/eintraege/fix", headers=H, json=k)  # noqa: E731
    fixsumme = lambda: monatsbericht.daten("2026-11", heute=date(2026, 12, 1))["fix"]  # noqa: E731
    r1 = fix(ids=[nr("Fernseher", "2026-11-03")], fix=1).json()
    r2 = fix(ids=[nr("Streamingdienst", "2026-11-05")], fix=0).json()
    pruef("Eintrag fix bzw. variabel gesetzt", (r1["anzahl"], r2["anzahl"], fixsumme()) == (1, 1, 1899))
    db.x("UPDATE kategorien SET fix=1 WHERE id=?", (abo,))
    pruef("Eintrag geht der Kategorie vor", fixsumme() == 1899)
    db.x("UPDATE kategorien SET fix=0 WHERE id=?", (abo,))
    for r in (r1, r2):
        fix(vorher=r["vorher"])
    pruef("Rückgängig: wieder automatisch", fixsumme() == 1012.99)
    pruef("Einnahmen bleiben unberührt", fix(ids=[nr("Gehalt Firma", "2026-11-01")], fix=1).json()["anzahl"] == 0)
    pruef("Falscher Wert und „alle ohne Filter“ abgelehnt", [fix(ids=[1], fix=5).status_code, fix(filter={}, fix=1).status_code] == [422, 422])
    x = nr("Fernseher", "2026-11-03")
    pruef("Im Eintrag speichern", c.put(f"/api/eintraege/{x}", headers=H, json={"fix": 1}).json()["fix"] == 1
          and c.put(f"/api/eintraege/{x}", headers=H, json={"notiz": "a"}).json()["fix"] == 1
          and c.put(f"/api/eintraege/{x}", headers=H, json={"fix": None}).json()["fix"] is None)
    neu = c.post("/api/eintraege", headers=H, json={"betrag": 10, "datum": "2020-01-01T10:00", "bezeichnung": "Neu", "kategorie_id": technik, "fix": 1}).json()
    teile = c.post(f"/api/eintraege/{neu['id']}/aufteilen", headers=H, json={"teile": [{"betrag": 4, "kategorie_id": technik}, {"betrag": 6, "kategorie_id": essen}]}).json()["ids"]
    pruef("Neu angelegt und aufgeteilt: Teile bleiben fix", [db.q1("SELECT fix FROM eintraege WHERE id=?", (i,))["fix"] for i in teile] == [1, 1])
    for i in teile:
        c.delete(f"/api/eintraege/{i}", headers=H)
    namen = [t["name"] for t in d["top"]]
    pruef("Top 5: größte variable, ohne Miete", namen == ["Fernseher", "Supermarkt", "Restaurant", "Imbiss", "Café"])
    pruef("Ø 12 Monate über Monate mit Einnahmen", d["schnitt_monate"] == 12 and d["schnitt_differenz"] is not None)
    pruef("Vormonat Oktober", d["vormonat"]["monat"] == "2026-10" and d["vormonat"]["differenz"] == round(3000 - 1012.99 - (200 + 12 * 53 % 150), 2))
    t = monatsbericht.text(d)
    pruef("Text enthält alles", all(x in t for x in ["Finanzen November 2026", "Einnahmen", "Ausgaben", "Differenz",
                                                       "Ø Differenz 12 Monate", "Fernseher", "Sparquote"]))

    # Abo von Hand als „nicht fix“ ignoriert → zählt variabel
    c.put("/api/einstellungen", headers=H, json={"wk_ignoriert": ["streamingdienst"]})
    pruef("Ignoriert zählt variabel", monatsbericht.daten("2026-11", heute=date(2026, 12, 1))["fix"] == 1000)

    # Einstellungen und Versand
    pruef("Dienste aus HA", c.get("/api/monatsbericht/dienste", headers=H).json()[:2] == ["notify.telegram_ich", "telegram_bot.send_message"])
    pruef("Einschalten ohne Dienst abgelehnt", c.put("/api/monatsbericht", headers=H, json={"aktiv": True}).status_code == 422)
    pruef("Fremder Dienst abgelehnt", c.put("/api/monatsbericht", headers=H, json={"dienst": "light.turn_on"}).status_code == 422)
    r = c.put("/api/monatsbericht", headers=H, json={"dienst": "telegram_bot.send_message", "zeit": "07:30", "aktiv": True}).json()
    pruef("Gespeichert", r["aktiv"] and r["zeit"] == "07:30" and r["dienst"] == "telegram_bot.send_message")
    c.post("/api/monatsbericht/senden", headers=H, json={"monat": "2026-11"})
    pruef("Test über telegram_bot mit HTML", GESENDET[-1][0] == "services/telegram_bot/send_message"
          and GESENDET[-1][1]["parse_mode"] == "html" and "<b>" in GESENDET[-1][1]["message"])

    # automatisch: am 1. ab 07:30, einmal je Monat
    db.setze_einstellung("monatsbericht_gesendet", "2026-10")
    vorher = len(GESENDET)
    pruef("Vor der Uhrzeit nichts", not monatsbericht.faellig_senden(datetime(2026, 12, 1, 7, 0)))
    pruef("Ab der Uhrzeit gesendet", monatsbericht.faellig_senden(datetime(2026, 12, 1, 7, 31)) and len(GESENDET) == vorher + 1)
    pruef("Nur einmal", not monatsbericht.faellig_senden(datetime(2026, 12, 1, 9, 0)))
    db.setze_einstellung("monatsbericht_dienst", "notify.telegram_ich")
    db.setze_einstellung("monatsbericht_gesendet", "2026-10")
    monatsbericht.faellig_senden(datetime(2026, 12, 2, 12, 0))
    pruef("Nachgeholt am 2. über notify", GESENDET[-1][0] == "services/notify/telegram_ich" and "parse_mode" not in GESENDET[-1][1])
    pruef("Nach dem 3. nicht mehr", not monatsbericht.faellig_senden(datetime(2027, 1, 4, 12, 0)))

    # Fünf Kategorien im Monatsbericht
    for i in range(12):
        k = kat(f"Kat {i:02d}")
        e("2026-06-15", 500 - i * 10, f"Anschaffung {i:02d}", k)
    d = monatsbericht.daten("2026-06", heute=date(2026, 12, 1))
    pruef("Monat: 5 Kategorien, 5 Ausgaben", (len(d["kategorien"]), len(d["top"])) == (5, 5)
          and d["kategorien"][0]["name"] == "Test Miete")

    # Jahresbericht
    heute = date(2027, 1, 1)
    j = monatsbericht.jahr_daten(heute=heute)
    summe = db.q1("SELECT SUM(betrag_eur) s FROM eintraege WHERE datum LIKE '2026%' AND betrag_eur>0")["s"]
    pruef("Jahr: Vorjahr mit richtigen Summen", (j["jahr"], j["einnahmen"], j["ausgaben"], j["monate"]) == ("2026", 33000, round(summe, 2), 11)
          and j["fix"] + j["variabel"] == j["ausgaben"])
    pruef("Jahr: je 10 größte, ohne Miete", (len(j["kategorien"]), len(j["top"])) == (10, 10) and j["top"][0]["name"] == "Fernseher"
          and "Nebenkostennachzahlung" not in [t["name"] for t in j["top"]])
    pruef("Jahr: teuerster Monat", j["teuerster"]["monat"] == "2026-06")
    pruef("Jahr: unvollständig → kein Vergleich", j["vorjahr"] is None and "ggü." not in monatsbericht.jahr_text(j)
          and "11 Monate erfasst" in monatsbericht.jahr_text(j))
    e("2026-12-10", 200, "Supermarkt", essen)
    for m in range(1, 10):
        e(f"2025-{m:02d}-10", 100, "Supermarkt", essen)
    j = monatsbericht.jahr_daten("2026", heute=heute)
    t = monatsbericht.jahr_text(j)
    pruef("Jahr: Vergleich mit vollständigem Vorjahr", j["vorjahr"]["jahr"] == "2025" and "Ausgaben ggü. 2025" in t and "% ggü. 2025)" in t)
    pruef("Jahr: Text passt in eine Nachricht", t.startswith("🎆 <b>Jahresbericht 2026</b>") and "10. " in t and len(t) < 4096)
    leer = monatsbericht.jahr_text(monatsbericht.jahr_daten("2010", heute=heute))
    pruef("Jahr ohne Einträge", "Jahresbericht 2010" in leer and "Ø" not in leer)

    # Versand: nur im Januar, zusätzlich zum Monatsbericht, einzeln schaltbar
    r = c.put("/api/monatsbericht", headers=H, json={"jahr_aktiv": True}).json()
    pruef("Einschalten schickt nichts nach", r["jahr"]["aktiv"] and db.einstellung("jahresbericht_gesendet") == monatsbericht.vorjahr())
    db.setze_einstellung("jahresbericht_gesendet", "2025")
    db.setze_einstellung("monatsbericht_gesendet", "2026-11")
    n = len(GESENDET)
    pruef("Vor der Uhrzeit nichts", not monatsbericht.faellig_senden(datetime(2027, 1, 1, 7, 0)))
    monatsbericht.faellig_senden(datetime(2027, 1, 1, 7, 31))
    texte = [g[1]["message"] for g in GESENDET[n:]]
    pruef("1. Januar: Monats- und Jahresbericht", len(texte) == 2 and "Finanzen Dezember 2026" in texte[0] and "Jahresbericht 2026" in texte[1])
    pruef("Danach nicht noch einmal", not monatsbericht.faellig_senden(datetime(2027, 1, 2, 9, 0)))
    monatsbericht.faellig_senden(datetime(2027, 2, 1, 9, 0))
    pruef("Februar: nur Monatsbericht", len(GESENDET) == n + 3 and "Finanzen Januar 2027" in GESENDET[-1][1]["message"])
    c.put("/api/monatsbericht", headers=H, json={"aktiv": False})
    monatsbericht.faellig_senden(datetime(2028, 1, 1, 9, 0))
    pruef("Nur Jahresbericht eingeschaltet", len(GESENDET) == n + 4 and "Jahresbericht 2027" in GESENDET[-1][1]["message"])
    pruef("Jahresbericht testweise", c.post("/api/monatsbericht/senden", headers=H, json={"art": "jahr"}).json()["name"] == monatsbericht.vorjahr())

print("Alle Monatsbericht-Tests bestanden")
