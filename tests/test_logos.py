"""Logos der Konten: Adresse bestimmen (eigene Webseite, Trade Republic, FinTS-Server), Symbol der Webseite laden,
auf 64×64 PNG umrechnen, nur https, kein SVG, keine IP-Adressen. Ohne Netz: httpx wird nachgebaut."""
import io
import json
import os
import sys
import tempfile

T = tempfile.mkdtemp(prefix="ausgaben_test_")
json.dump({"ki_aktiv": False, "pytr_verzeichnis": T, "zugriffs_token": "test"}, open(T + "/opt.json", "w"))
os.environ.update(AUSGABEN_DB=T + "/t.db", AUSGABEN_OPTIONEN=T + "/opt.json", AUSGABEN_TLS=T + "/tls")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ausgaben"))
import httpx  # noqa: E402
from PIL import Image  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from app import db, logos  # noqa: E402


def pruef(name, bed):
    print(("OK   " if bed else "FEHL ") + name)
    assert bed, name


def bild(fmt, groesse=(180, 180)):
    b = io.BytesIO()
    Image.new("RGBA" if fmt != "JPEG" else "RGB", groesse, (20, 90, 200, 255)[: 3 if fmt == "JPEG" else 4]).save(b, fmt)
    return b.getvalue()


ABRUFE = []
SEITEN = {
    "https://www.traderepublic.com/": (200, b'<html><head><link rel="icon" href="/fav.svg" type="image/svg+xml">'
                                            b'<link rel="icon" sizes="32x32" href="/f32.png">'
                                            b'<link rel="apple-touch-icon" sizes="180x180" href="/touch.png"></head></html>', "text/html"),
    "https://www.traderepublic.com/touch.png": (200, bild("PNG"), "image/png"),
    "https://www.dkb.de/": (200, b"<html><head><title>x</title></head></html>", "text/html"),
    "https://www.dkb.de/favicon.ico": (200, bild("ICO", (48, 48)), "image/x-icon"),
    "https://www.meine-bank.de/": (200, b'<link rel="shortcut icon" href="http://unsicher.example/x.png">', "text/html"),
    "https://www.meine-bank.de/favicon.ico": (200, b"<svg onload=alert(1)></svg>", "image/svg+xml"),
    "https://www.andere-bank.de/": (301, b"", "text/html", "http://www.andere-bank.de/"),
}


def antwort(request):
    url = str(request.url)
    ABRUFE.append(url)
    if url not in SEITEN:
        return httpx.Response(404)
    status, inhalt, typ, *ziel = SEITEN[url]
    kopf = {"content-type": typ}
    if ziel:
        kopf["location"] = ziel[0]
    return httpx.Response(status, content=inhalt, headers=kopf)


_Client = httpx.Client
logos.httpx.Client = lambda **kw: _Client(transport=httpx.MockTransport(antwort), **kw)

from app.main import app  # noqa: E402


def alle_laden():
    """Wartet auf einen laufenden Hintergrundabruf (Start, neue Bank) und lädt dann, was fehlt."""
    logos._sperre.acquire(timeout=30)
    logos._sperre.release()
    logos.aktualisieren()

with TestClient(app) as c:
    H = {"X-Ausgaben-Token": "test"}
    alle_laden()  # wie beim Start (dort im Hintergrund)
    konten = {k["name"]: k for k in c.get("/api/meta", headers=H).json()["konten"]}
    tr = konten["Trade Republic"]
    pruef("Trade Republic: Logo als PNG-data-URL", (tr["logo"] or "").startswith("data:image/png;base64,"))
    import base64
    png = Image.open(io.BytesIO(base64.b64decode(tr["logo"].split(",", 1)[1])))
    pruef("Auf 64×64 verkleinert", png.size == (64, 64))
    pruef("apple-touch-icon bevorzugt, SVG nie geladen",
          "https://www.traderepublic.com/touch.png" in ABRUFE and not any(u.endswith(".svg") for u in ABRUFE))
    pruef("Bargeld ohne Logo, ohne Abruf", not konten["Bargeld"]["logo"])

    # Bank per FinTS: dkb.de aus dem Server abgeleitet, Symbol nur als favicon.ico
    r = c.post("/api/banken", headers=H, json={"vorlage": "dkb", "login": "x"}).json()
    pruef("Adresse aus FinTS-Server", logos.adresse(db.q1("SELECT * FROM konten WHERE name='DKB'")) == "dkb.de")
    alle_laden()
    dkb = db.q1("SELECT * FROM konten WHERE name='DKB'")
    pruef("DKB: favicon.ico gelesen", (dkb["logo"] or "").startswith("data:image/png"))

    # Gehostete Server (Sparkasse) → keine Adresse, kein Abruf
    spk, _ = db.x("INSERT INTO konten(name, typ, icon) VALUES ('Sparkasse', 'auto_fints', '🏦')")
    db.x("INSERT INTO banken(name, blz, url, login, konto_id) VALUES ('Sparkasse','1','https://banking-sn5.s-fints-pt-sn.de/fints30','l',?)", (spk,))
    pruef("Sparkassen-Server zählt nicht", logos.adresse(db.q1("SELECT * FROM konten WHERE id=?", (spk,))) is None)

    # Eigene Webseite: http-Verweis und SVG als favicon werden verworfen → kein Logo, Emoji bleibt
    vorher = len(ABRUFE)
    k = c.put(f"/api/konten/{spk}", headers=H, json={"webseite": "https://www.meine-bank.de/start"}).json()
    pruef("Webseite gespeichert, Abruf sofort", k["webseite"] == "https://www.meine-bank.de/start" and len(ABRUFE) > vorher)
    pruef("Nur https, kein SVG → kein Logo", not k["logo"] and "http://unsicher.example/x.png" not in ABRUFE)
    k = c.put(f"/api/konten/{spk}", headers=H, json={"webseite": "andere-bank.de"}).json()
    pruef("Weiterleitung auf http → kein Logo", not k["logo"] and "http://www.andere-bank.de/" not in ABRUFE)
    pruef("IP-Adresse abgelehnt", c.put(f"/api/konten/{spk}", headers=H, json={"webseite": "192.168.0.1"}).status_code == 422)
    k = c.put(f"/api/konten/{spk}", headers=H, json={"webseite": "dkb.de"}).json()
    pruef("Andere Webseite → Logo", (k["logo"] or "").startswith("data:image/png"))

    # Nicht ständig neu laden
    alle_laden()
    vorher = len(ABRUFE)
    logos.aktualisieren()
    pruef("Zweiter Lauf lädt nichts neu", len(ABRUFE) == vorher)
    k = c.put(f"/api/konten/{spk}", headers=H, json={"logo_neu": True}).json()
    pruef("„Logo neu laden“ lädt dieses Konto erneut", len(ABRUFE) > vorher and k["logo"])

    # Webseite wieder leeren → Logo weg (Sparkassen-Server liefert keins)
    k = c.put(f"/api/konten/{spk}", headers=H, json={"webseite": ""}).json()
    pruef("Webseite leer → Logo entfernt", k["webseite"] is None and not k["logo"])

    d = c.post("/api/diagnose", headers=H, json={}).json() if c.post("/api/diagnose", headers=H, json={}).status_code == 200 else None
    if d and "konten" in d:
        pruef("Diagnose ohne Bilddaten", all(isinstance(x["logo"], bool) for x in d["konten"]))

print("Alle Logo-Tests bestanden")
