"""Schalter „Künftig genauso einordnen“ im Eintrag: merken, abschalten, Ausnahme. Alle Daten erfunden."""
import json
import os
import sys
import tempfile

T = tempfile.mkdtemp(prefix="ausgaben_test_")
json.dump({"ki_aktiv": False, "pytr_verzeichnis": T, "zugriffs_token": "test"}, open(T + "/opt.json", "w"))
os.environ.update(AUSGABEN_DB=T + "/t.db", AUSGABEN_OPTIONEN=T + "/opt.json", AUSGABEN_TLS=T + "/tls")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ausgaben"))
from fastapi.testclient import TestClient  # noqa: E402
from app import db  # noqa: E402
from app.main import app  # noqa: E402

H = {"X-Ausgaben-Token": "test"}


def pruef(name, bed):
    print(("OK   " if bed else "FEHL ") + name)
    assert bed, name


with TestClient(app) as c:
    k1, k2 = [r["id"] for r in db.q("SELECT id FROM kategorien WHERE archiviert=0 AND COALESCE(einnahme,0)=0 ORDER BY id LIMIT 2")]
    nr = 0

    def eintrag(roh="BACKSTUBE MUSTER 12", kat=k1):
        global nr
        nr += 1
        return db.x("INSERT INTO eintraege(datum, betrag, waehrung, kurs, betrag_eur, kategorie_id, bezeichnung, haendler_roh, konto_id, quelle, "
                    "quelle_ref, pruefen, kategorisiert_durch, erstellt, geaendert) VALUES ('2026-12-01T10:00:00',5,'EUR',1,5,?,?,?,?,'tr',?,0,'ki','x','x')",
                    (kat, "Backstube", roh, db.konto_id("Bargeld"), f"tr{nr}"))[0]

    stand = lambda i: c.get(f"/api/eintraege/{i}/regel", headers=H).json()  # noqa: E731

    def sichern(i, an, hand=False, **k):
        assert c.put(f"/api/eintraege/{i}", headers=H, json={"regel_lernen": an, "regel_ausdruecklich": hand, **k}).status_code == 200

    a = eintrag()
    pruef("Anfangs nichts gemerkt, nicht abgeschaltet", stand(a) == {"regel": None, "aus": False})
    sichern(a, True)
    pruef("Schalter an, nichts geändert: wird trotzdem gemerkt", stand(a)["regel"]["kategorie_id"] == k1)
    b = eintrag()
    sichern(b, True, kategorie_id=k2)
    pruef("Kategorie geändert: Regel zieht mit", stand(a)["regel"]["kategorie_id"] == k2)
    sichern(a, False, notiz="nur eine Notiz")
    pruef("Alter Eintrag mit anderer Kategorie ändert die Regel nicht", stand(a)["regel"]["kategorie_id"] == k2)
    sichern(b, False, True, kategorie_id=k1)
    pruef("Ausnahme: Kategorie nur hier geändert, Regel bleibt", stand(b)["regel"]["kategorie_id"] == k2)
    d = eintrag(kat=k2)
    sichern(d, False, True)
    pruef("Abgeschaltet: Regel weg und bleibt aus", stand(d) == {"regel": None, "aus": True})
    c.put(f"/api/eintraege/{d}", headers=H, json={"kategorie_id": k1})
    c.post(f"/api/eintraege/{eintrag()}/bestaetigen", headers=H)
    pruef("Danach lernt auch „Prüfen“ für diesen Händler nichts", stand(d) == {"regel": None, "aus": True})
    pruef("Andere Händler unberührt", stand(eintrag("KIOSK BEISPIEL")) == {"regel": None, "aus": False})
    sichern(d, True, True)
    pruef("Wieder eingeschaltet: gemerkt", stand(d)["regel"]["kategorie_id"] == k1 and not stand(d)["aus"])
    db.x("INSERT INTO regeln(muster, kategorie_id, bezeichnung, quelle, geaendert) VALUES ('hofladen', ?, 'Hofladen', 'nutzer', 'x')", (k1,))
    g = eintrag("HOFLADEN SONNENTAL")
    from app import kategorisierung
    pruef("Regel für das erste Wort wird als geltende Regel gezeigt", stand(g)["regel"]["muster"] == "hofladen")
    sichern(g, False, True)
    pruef("Abgeschaltet: gilt hier nicht mehr, für andere schon", stand(g) == {"regel": None, "aus": True}
          and kategorisierung.regel_fuer("HOFLADEN SONNENTAL") is None and kategorisierung.regel_fuer("HOFLADEN BERGBLICK")["kategorie_id"] == k1)
    f = eintrag("BUCHLADEN PROBE")
    sichern(f, False, True, kategorie_id=k2)
    pruef("Einmalige Ausnahme ohne Regel schaltet den Händler nicht ab", stand(f) == {"regel": None, "aus": False})
    e = eintrag("NEUER LADEN")
    c.put(f"/api/eintraege/{e}", headers=H, json={"notiz": "x"})
    pruef("Ohne Angabe zum Schalter wie bisher: nur bei Änderung", stand(e)["regel"] is None)

print("Alle Tests zum Schalter bestanden")
