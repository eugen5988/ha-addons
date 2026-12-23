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

print("Alle Monatsbericht-Tests bestanden")
