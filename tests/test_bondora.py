"""Bondora Go & Grow: Anmeldung (nachgebaut), Sitzung, Halt nach Ablehnung, nichts Geheimes nach außen. Alles erfunden, ohne Netz."""
import json
import logging
import os
import sys
import tempfile
from datetime import datetime, timedelta
from urllib.parse import parse_qs

T = tempfile.mkdtemp(prefix="ausgaben_test_")
json.dump({"ki_aktiv": False, "pytr_verzeichnis": T, "zugriffs_token": "test"}, open(T + "/opt.json", "w"))
os.environ.update(AUSGABEN_DB=T + "/t.db", AUSGABEN_OPTIONEN=T + "/opt.json", AUSGABEN_TLS=T + "/tls")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ausgaben"))

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from app import bondora, db, kontostand  # noqa: E402
from app.main import app  # noqa: E402


def pruef(name, bed):
    print(("OK   " if bed else "FEHL ") + name)
    assert bed, name


H = {"X-Ausgaben-Token": "test"}
MAIL, PW = "test@example.org", "ganz geheim & lang"
zeilen = []


class Mitschrift(logging.Handler):
    def emit(self, satz):
        zeilen.append(satz.getMessage())


logging.getLogger().addHandler(Mitschrift())
logging.getLogger().setLevel(logging.INFO)


class Gegenstelle:
    """app/sso/api.goandgrow.eu in klein"""

    def __init__(self):
        self.gueltig, self.nr, self.anfragen, self.modus, self.wert = set(), 0, [], "", 1234.56
        self.ziel = "https://sso.goandgrow.eu/realms/x/login-actions/authenticate?session_code=GEHEIMCODE&amp;tab_id=1"
        self.verlauf_gefragt = []
        self.sso = False  # Sitzung bei der Anmeldestelle lebt noch: gleich die Weiterleitungsseite statt des Formulars

    def __call__(self, r):
        host, pfad, cookie = r.url.host, r.url.path, r.headers.get("cookie", "")
        daten = {k: v[0] for k, v in parse_qs(r.content.decode(), keep_blank_values=True).items()}
        self.anfragen.append((r.method, host, pfad, daten))
        html = lambda t, **k: httpx.Response(200, html=t, **k)  # noqa: E731
        if self.modus == "cloudflare":
            return httpx.Response(403, headers={"cf-mitigated": "challenge"})
        if self.modus == "aus":
            raise httpx.ConnectError("https://sso.goandgrow.eu/?session_code=GEHEIMCODE")
        if host == "app.goandgrow.eu" and pfad == "/en/login":
            return httpx.Response(302, headers={"location": "https://sso.goandgrow.eu/realms/x/auth?state=GEHEIMCODE"})
        fertig = ('<FORM METHOD="POST" ACTION="https://app.goandgrow.eu/signin-oidc"><INPUT TYPE="HIDDEN" NAME="code" VALUE="c1"/>'
                  '<INPUT TYPE="HIDDEN" NAME="state" VALUE="s&amp;1"/><INPUT TYPE="HIDDEN" NAME="id_token" VALUE="t1"/>'
                  '<NOSCRIPT><P>JavaScript is disabled.</P><INPUT name="continue" TYPE="SUBMIT" VALUE="CONTINUE" /></NOSCRIPT></FORM>')
        if host == "sso.goandgrow.eu" and r.method == "GET" and "AUTH=a1" in cookie and self.sso:
            return html(fertig if self.sso is True else '<title>Session</title><form action="/x"><input name="password" type="password"></form>')
        if host == "sso.goandgrow.eu" and r.method == "GET":
            zusatz = '<div class="g-recaptcha" data-sitekey="x"></div>' if self.modus == "roboter" else ""
            return html(f'<form action="/suche"><input name="q"></form><form id="kc-form-login" action="{self.ziel}" method="post">'
                        '<input name="username" type="text"><input name="password" type="password">'
                        f'<input type="hidden" name="credentialId"><button name="login">x</button></form>{zusatz}'
                        "<script src='/cdn-cgi/challenge-platform/scripts/jsd/main.js'></script>",
                        headers={"set-cookie": "AUTH=a1; Path=/realms/x/; Secure; HttpOnly"})
        if host == "sso.goandgrow.eu":
            assert "AUTH=a1" in cookie
            if daten != {"credentialId": "", "username": MAIL, "password": PW}:
                return html('<form><input name="username"><input name="password" type="password"></form>')
            if self.modus == "hinweis":
                return html('<title>Update terms</title><body data-page-id="login-terms"><form action="/x"><input name="accept" type="checkbox" value="GEHEIMCODE"></form>')
            if self.modus == "code":
                return html('<form action="/x"><input name="otp" type="text"></form>')
            return html(fertig)
        if host == "app.goandgrow.eu" and pfad == "/signin-oidc":
            assert daten == {"code": "c1", "state": "s&1", "id_token": "t1"}
            self.nr += 1
            self.gueltig = {f"SITZUNG={self.nr}"}
            weiter = {"http": "http://app.goandgrow.eu/de/gogrow", "fremd": "https://www.example.org/start"}.get(self.modus, "/de/gogrow")
            return httpx.Response(302, headers={"location": weiter, "set-cookie": f"SITZUNG={self.nr}; Domain=.goandgrow.eu; Path=/; Secure; HttpOnly"})
        if host == "app.goandgrow.eu":
            return html("<h1>Go & Grow</h1>")
        if host == "api.prd.goandgrow.eu" and pfad == "/investor/api/v2/gogrow":
            if not any(g in cookie for g in self.gueltig):
                return httpx.Response(401)
            if self.modus == "form":
                return httpx.Response(200, json={"neu": 1})
            return httpx.Response(200, json=[
                {"Id": "a", "Name": "Reserve", "ClientValue": 0, "TotalDeposits": 0.0, "TotalEarnings": 0.0, "AnnualTargetReturnRate": 0.041},
                {"Id": "b", "Name": "Classic", "ClientValue": self.wert, "TotalDeposits": 1000.0, "TotalEarnings": 234.56, "AnnualTargetReturnRate": 0.06}])
        if host == "api.prd.goandgrow.eu" and pfad == "/investor/api/v2/gogrow/value-history":
            assert r.method == "GET" and any(g in cookie for g in self.gueltig)
            self.verlauf_gefragt.append(r.url.params["indexId"])
            if self.modus == "ohne_verlauf":
                return httpx.Response(404)
            return httpx.Response(200, json={"FirstBalanceDate": "2024-01-31T00:00:00", "Points": [
                {"Date": f"{2024 + i // 12}-{i % 12 + 1:02d}-28T00:00:00", "Value": 1000.0 + i * 7} for i in range(35)]})
        raise AssertionError(f"unerwartet: {r.method} {host}{pfad}")

    def anmeldungen(self):
        return sum(1 for m, h, _, d in self.anfragen if "password" in d)


g = Gegenstelle()
bondora.transport = httpx.MockTransport(g)
vor = lambda **k: (datetime.now() - timedelta(**k)).replace(microsecond=0).isoformat()  # noqa: E731

with TestClient(app) as c:
    pruef("Anfangs nicht eingerichtet, nichts fällig", not c.get("/api/bondora", headers=H).json()["eingerichtet"] and not bondora.faellig())
    r = c.post("/api/bondora", headers=H, json={"mail": MAIL, "passwort": "falsch"})
    pruef("Falsches Passwort: klare Meldung, nichts gespeichert, eine Anmeldung",
          r.status_code == 422 and "abgelehnt" in r.json()["detail"] and not bondora.eingerichtet() and g.anmeldungen() == 1)

    c.post("/api/kontostand", headers=H, json={"name": "Bondora Go&Grow", "betrag": 1200, "klasse": "anlage"})
    r = c.post("/api/bondora", headers=H, json={"mail": MAIL, "passwort": PW})
    s = r.json()
    pruef("Verbunden", r.status_code == 200 and s["zustand"] == "ok" and s["passwort_gespeichert"])
    pruef("Leeres Konto ausgelassen, Werte da", [(k["name"], k["wert"], k["ertrag"], k["zins"]) for k in s["konten"]] == [("Classic", 1234.56, 234.56, 6.0)])
    pruef("Eigener Posten als doppelt gemeldet", [x["name"] for x in s["doppelt"]] == ["Bondora Go&Grow"])
    pruef("Antwort ohne Passwort und Sitzung", PW not in r.text and "SITZUNG" not in r.text)
    v = c.get("/api/kontostand", headers=H).json()
    z = next(k for k in v["konten"] if k["bondora"])
    pruef("Zeile im Vermögen: angelegt, mit Ertrag", (z["name"], z["betrag"], z["klasse"], z["gewinn"], z["hand"]) == ("Go & Grow Classic", 1234.56, "anlage", 234.56, False))
    c.delete(f"/api/kontostand/{s['doppelt'][0]['id']}", headers=H)
    pruef("Bondora-Zeile nicht einzeln löschbar", c.delete(f"/api/kontostand/{z['id']}", headers=H).status_code == 422)

    v = c.get(f"/api/kontostand/{z['id']}/verlauf", headers=H).json()
    pruef("Früherer Verlauf von Bondora, nur für das benutzte Konto", g.verlauf_gefragt == ["b"] and v["punkte"][0] == ["2024-01-28", 1000]
          and len(v["punkte"]) == 36 and v["punkte"][-1][1] == 1234.56 and not v["geschaetzt"])
    pruef("Nicht im Gesamtverlauf", len(c.get("/api/kontostand", headers=H).json()["verlauf"]) == 1)

    n = g.anmeldungen()
    g.wert, normal = 1235, g.modus
    c.put(f"/api/kontostand/{z['id']}", headers=H, json={"eigener_name": "Notgroschen"})
    s = c.post("/api/bondora/abrufen", headers=H).json()
    pruef("Zweiter Abruf mit gespeicherter Sitzung, ohne Anmeldung", s["konten"][0]["wert"] == 1235 and g.anmeldungen() == n)
    pruef("Verlauf höchstens einmal am Tag", len(g.verlauf_gefragt) == 1)
    db.setze_einstellung("bondora_verlauf", "")
    g.modus = "ohne_verlauf"
    s = c.post("/api/bondora/abrufen", headers=H).json()
    c.post("/api/bondora/abrufen", headers=H)
    pruef("Verlauf nicht lesbar: Abruf klappt trotzdem, heute kein zweiter Versuch", s["zustand"] == "ok" and len(g.verlauf_gefragt) == 2
          and len(c.get(f"/api/kontostand/{z['id']}/verlauf", headers=H).json()["punkte"]) == 36)
    g.modus = normal
    g.gueltig = set()
    s = c.post("/api/bondora/abrufen", headers=H).json()
    pruef("Sitzung abgelaufen: genau eine neue Anmeldung", s["zustand"] == "ok" and g.anmeldungen() == n + 1)
    g.gueltig, g.sso, n = set(), True, g.anmeldungen()
    s = c.post("/api/bondora/abrufen", headers=H).json()
    pruef("Anmeldestelle kennt uns noch: neue Sitzung ohne Passwort", s["zustand"] == "ok" and not s["meldung"] and g.anmeldungen() == n)
    g.gueltig, g.sso = set(), "andere Seite"
    s = c.post("/api/bondora/abrufen", headers=H).json()
    pruef("Unerwartete Seite mit alter Sitzung: einmal ganz frisch anmelden", s["zustand"] == "ok" and g.anmeldungen() == n + 1)
    g.sso = False
    pruef("Eigener Name bleibt", next(k for k in c.get("/api/kontostand", headers=H).json()["konten"] if k["bondora"])["eigener_name"] == "Notgroschen")

    pruef("Heute schon abgerufen: nicht fällig", not bondora.faellig())
    bondora._setzen(abruf=vor(days=1), versuch=vor(days=1))
    pruef("Am nächsten Tag fällig", bondora.faellig())

    for modus, zustand in (("cloudflare", "blockiert"), ("roboter", "blockiert"), ("code", "code")):
        g.modus, g.gueltig = modus, set()
        bondora._setzen(zustand="ok", fehler=0, versuch=vor(days=1), sitzung="")
        s = c.post("/api/bondora/abrufen", headers=H).json()
        bondora._setzen(versuch=vor(days=1))
        n = g.anmeldungen()
        bondora.beim_aktualisieren()
        pruef(f"{modus}: angehalten, kein neuer Versuch, letzter Wert bleibt", s["zustand"] == zustand and s["haelt"] and not bondora.faellig()
              and g.anmeldungen() == n and s["konten"][0]["wert"] == 1235)
    for modus in ("http", "fremd"):
        g.modus, n = modus, len(g.anfragen)
        r = c.post("/api/bondora", headers=H, json={"mail": MAIL, "passwort": PW})
        pruef(f"Weiterleitung nach der Anmeldung ({modus}): Abruf klappt, fremde Adresse nie aufgerufen",
              r.status_code == 200 and not any("example.org" in h for _, h, *_ in g.anfragen[n:]))
    g.modus = "hinweis"
    m = c.post("/api/bondora", headers=H, json={"mail": MAIL, "passwort": PW}).json()["detail"]
    pruef("Unbekannte Seite: Meldung nennt sie, ohne Werte", all(x in m for x in ("login-terms", "Update terms", "accept")) and "GEHEIMCODE" not in m)
    g.modus = ""
    n = g.anmeldungen()
    bondora._setzen(zustand="ok", fehler=0, passwort="geändert", sitzung="")
    s = c.post("/api/bondora/abrufen", headers=H).json()
    pruef("Passwort bei Bondora geändert: ein Versuch, dann Halt", s["zustand"] == "abgelehnt" and s["haelt"] and g.anmeldungen() == n + 1)
    c.post("/api/bondora/abrufen", headers=H)
    pruef("Auch von Hand kein zweiter Versuch mit demselben Passwort", g.anmeldungen() == n + 1)

    g.modus = "aus"
    bondora._setzen(zustand="ok", fehler=0, passwort=PW)
    s = c.post("/api/bondora/abrufen", headers=H).json()
    pruef("Kein Netz: Meldung ohne Adresse, später noch einmal", s["zustand"] == "fehler" and not s["haelt"] and "http" not in s["meldung"])
    c.post("/api/bondora/abrufen", headers=H)
    pruef("Dreimal hintereinander Fehler: Halt", c.post("/api/bondora/abrufen", headers=H).json()["haelt"])

    g.modus = ""
    r = c.post("/api/bondora", headers=H, json={"mail": MAIL, "passwort": PW, "speichern": False})
    pruef("Ohne Speichern: Passwort nicht in der Datenbank", r.json()["zustand"] == "ok" and not db.q("SELECT 1 FROM einstellungen WHERE wert=?", (PW,)))
    g.gueltig, n = set(), g.anmeldungen()
    s = c.post("/api/bondora/abrufen", headers=H).json()
    pruef("Dann nach Ablauf der Sitzung: Hinweis statt Anmeldung", s["zustand"] == "anmeldung" and s["haelt"] and g.anmeldungen() == n)

    g.modus = "form"
    pruef("Unbekannte Antwort überschreibt nichts", c.post("/api/bondora", headers=H, json={"mail": MAIL, "passwort": PW}).status_code == 422
          and bondora.status()["konten"][0]["wert"] == 1235)
    g.modus = ""

    n = len(g.anfragen)
    for boese in ("https://sso.goandgrow.eu.example.org/x", "http://sso.goandgrow.eu:8080/x", "https://app.goandgrow.eu/x", "https://example.org/x"):
        g.ziel = boese
        c.post("/api/bondora", headers=H, json={"mail": MAIL, "passwort": PW})
    pruef("Passwort geht nur an die Anmeldestelle", not any("password" in d for *_, d in g.anfragen[n:]))
    pruef("Außer der Anmeldung nur lesende Anfragen", {(h, p) for m, h, p, _ in g.anfragen if m != "GET"}
          == {("sso.goandgrow.eu", "/realms/x/login-actions/authenticate"), ("app.goandgrow.eu", "/signin-oidc")})

    bondora._setzen(mail=MAIL, passwort=PW, sitzung='[{"name":"SITZUNG"}]')
    d = c.post("/api/diagnose", headers=H, json={}).text
    pruef("Nichts Geheimes in der Diagnose-Datei", MAIL not in d and PW not in d and "SITZUNG" not in d and "GEHEIMCODE" not in d)
    pruef("Nichts Geheimes im Protokoll", not any(x in z for z in zeilen for x in (MAIL, PW, "GEHEIMCODE", "SITZUNG")))
    pruef("Ohne Token kein Zugriff", c.get("/api/bondora").status_code == 401 and c.post("/api/bondora", json={}).status_code == 401)
    s = c.delete("/api/bondora", headers=H).json()
    pruef("Entfernt: Zugang, Konten und Verlauf weg", not s["eingerichtet"] and not db.q("SELECT 1 FROM einstellungen WHERE schluessel LIKE 'bondora%'")
          and not any(k["bondora"] for k in c.get("/api/kontostand", headers=H).json()["konten"])
          and not db.q("SELECT 1 FROM kontostand_verlauf WHERE konto=?", (z["id"],)))
    pruef("Klasse fest als Konstante", kontostand.BONDORA == -1)
print("Alle Bondora-Tests bestanden")
