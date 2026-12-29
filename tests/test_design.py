"""Design: zwei Layouts (klassisch, iOS), jedes mit eigener Farbe; ios.css wirkt nur im iOS-Layout."""
import json
import os
import re
import sys
import tempfile

T = tempfile.mkdtemp(prefix="ausgaben_test_")
json.dump({"ki_aktiv": False, "pytr_verzeichnis": T, "zugriffs_token": "test"}, open(T + "/opt.json", "w"))
os.environ.update(AUSGABEN_DB=T + "/t.db", AUSGABEN_OPTIONEN=T + "/opt.json", AUSGABEN_TLS=T + "/tls")
AUSGABEN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ausgaben")
sys.path.insert(0, AUSGABEN)
from fastapi.testclient import TestClient  # noqa: E402
from app import db  # noqa: E402
from app.main import LAYOUTS, app  # noqa: E402


def pruef(name, bed):
    print(("OK   " if bed else "FEHL ") + name)
    assert bed, name


def lesen(name):
    return open(os.path.join(AUSGABEN, "app", "static", name), encoding="utf-8").read()


H = {"X-Ausgaben-Token": "test"}
with TestClient(app) as c:
    stand = lambda: c.get("/api/meta", headers=H).json()["darstellung"]  # noqa: E731
    setze = lambda **d: c.put("/api/einstellungen", headers=H, json=d).json()["darstellung"]  # noqa: E731

    pruef("Ohne Wahl: klassisch in Salbei", stand() == {"layout": "klassisch", "design": "salbei", "modus": "auto",
                                                        "farben": {"klassisch": "salbei", "ios": "system"}, "startseite": "uebersicht"})
    d = setze(design="ozean")  # so schickt es auch eine noch offene ältere App-Version
    pruef("Farbe ohne Layout gilt dem gewählten Layout", (d["layout"], d["design"]) == ("klassisch", "ozean"))
    d = setze(layout="ios")
    pruef("iOS-Layout beginnt mit iOS-Blau", (d["layout"], d["design"]) == ("ios", "system"))
    d = setze(layout="ios", design="nordlicht", design_modus="dunkel")
    pruef("Farbe und Modus im iOS-Layout", (d["design"], d["modus"]) == ("nordlicht", "dunkel"))
    d = setze(layout="klassisch")
    pruef("Zurück: klassisch hat seine Farbe behalten", d["design"] == "ozean" and d["farben"] == {"klassisch": "ozean", "ios": "nordlicht"})
    pruef("Unbekanntes Layout wird ignoriert", setze(layout="xyz")["layout"] == "klassisch")
    pruef("Sonderzeichen in der Farbe entfernt", setze(design="<b>rot</b>")["design"] == "brotb")
    db.setze_einstellung("layout", "gibtsnicht")
    pruef("Kaputter Wert in der Datenbank: klassisch", stand()["layout"] == "klassisch")

js, html, sw, css = lesen("app.js"), lesen("index.html"), lesen("sw.js"), lesen("ios.css")
palette = js[js.index("const DESIGNS = {"):js.index("const LAYOUTS = {")]
layouts = js[js.index("const LAYOUTS = {"):js.index("};", js.index("const LAYOUTS = {"))]
for name, (_, farbe) in LAYOUTS.items():
    pruef(f"Layout {name}: gleiche Vorgabe in App und Server", re.search(rf'\b{name}: {{[^}}]*farbe: "{farbe}"', layouts) is not None)
    pruef(f"Farbe {farbe} gibt es in der App", re.search(rf'"?{farbe}"?\s*:\s*{{\s*"?name"?', palette) is not None)

versionen = set(re.findall(r"static/(?:app|ios)\.(?:css|js)\?v=(\d+)", html))
pruef("app.css, ios.css und app.js mit derselben Zahl ?v=", len(versionen) == 1 and html.count("?v=") == 3)
pruef("ios.css liegt im Offline-Speicher", "static/ios.css?v=" in sw)
pruef("Layout steht schon vor dem ersten Zeichnen fest", html.index('c.add("ios")') < html.index("static/app.css"))

# Jede Regel in ios.css muss unter html.ios stehen, sonst veränderte sie das klassische Layout
rest = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
rest = re.sub(r'url\("[^"]*"\)', "url()", rest)
fremd, tiefe, start, stapel = [], 0, 0, []
for i, z in enumerate(rest):
    if z == "{":
        kopf = rest[start:i].strip()
        if kopf.startswith(("@media", "@supports")):
            stapel.append("block")
        elif kopf.startswith("@keyframes"):
            stapel.append("bilder")
        else:
            if "bilder" not in stapel:
                # Kommas nur außerhalb von Klammern trennen Selektoren
                teile, klammer, wort = [], 0, ""
                for b in kopf:
                    klammer += (b == "(") - (b == ")")
                    if b == "," and not klammer:
                        teile.append(wort)
                        wort = ""
                    else:
                        wort += b
                fremd += [t.strip() for t in [*teile, wort] if not t.strip().startswith("html.ios")]
            stapel.append("regel")
        start = i + 1
    elif z == "}":
        stapel.pop()
        start = i + 1
    elif z == ";" and (not stapel or stapel[-1] != "regel"):
        start = i + 1
pruef("ios.css: Klammern gehen auf", stapel == [])
pruef(f"ios.css: alle Regeln nur im iOS-Layout {fremd[:3] or ''}", fremd == [])
abgang = re.findall(r"^html\.ios [^{]*\.abgang \{[^}]*animation:[^}]*\}", css, re.M)
pruef("ios.css: Schließen-Animation hat Vorrang vor der fürs Öffnen", len(abgang) == 3 and all("!important" in a for a in abgang))
symbole = set(re.findall(r"var\((--i-[a-z0-9-]+)\)", css))
fehlend = symbole - set(re.findall(r"(--i-[a-z0-9-]+):", css))
pruef(f"ios.css: alle Symbole vorhanden {fehlend or ''}", symbole and not fehlend)
js = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "../ausgaben/app/static/app.js"), encoding="utf-8").read()
ausserhalb = js.split("const rolle = {")[1].split("\n};", 1)[1].split("function versatzAusgleichen", 1)
reste = re.findall(r"window\.scroll(?:To|By)\(|pageYOffset", ausserhalb[0])
pruef(f"app.js: Scrollen nur über „rolle“ {reste or ''}", not reste)
print("Alles in Ordnung")
