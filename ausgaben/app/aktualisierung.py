"""Add-on-Updates aus der App heraus.

Der Supervisor erlaubt einem Add-on nicht, sich selbst zu aktualisieren ("can't update itself").
Deshalb geht alles ueber Home Assistant Core (homeassistant_api ist ohnehin an):
  - Pruefen:      homeassistant.update_entity auf die Update-Entitaet des Add-ons
                  -> Core laedt dabei die Add-on-Repositories neu (Store-Reload)
  - Installieren: update.install auf dieselbe Entitaet (Core ruft den Supervisor auf)
Es sind keine zusaetzlichen Supervisor-Rechte (hassio_role) noetig.
Nach einer Neuinstallation legt Core die Entitaet erst bei der naechsten Auffrischung seiner Add-on-Liste an. Bis dahin
stoesst die Suche diese Auffrischung ueber ein anderes Add-on an und vergleicht sonst mit der Version auf GitHub (`von_hand`).
"""
import logging
import os
import re
import threading
import time

import httpx

log = logging.getLogger("ausgaben.aktualisierung")

CORE = os.environ.get("AUSGABEN_CORE", "http://supervisor/core/api")  # fuer Tests ueberschreibbar

stand = {"geprueft": None, "installiert": None, "neueste": None, "verfuegbar": False,
         "laeuft": False, "entitaet": None, "meldung": "", "neu": [], "von_hand": False}
_lock = threading.Lock()


def _token():
    return os.environ.get("SUPERVISOR_TOKEN")


def _core(methode, pfad, json_daten=None, timeout=15):
    r = httpx.request(methode, f"{CORE}/{pfad}", json=json_daten, timeout=timeout,
                      headers={"Authorization": f"Bearer {_token()}"})
    r.raise_for_status()
    return r.json() if r.content else None


def eigener_slug():
    """Im Add-on-Container ist der Hostname der Slug mit Bindestrich, z. B. 91883541-ausgaben."""
    return (os.environ.get("HOSTNAME") or "").replace("-", "_")


def _entitaet_finden():
    if stand["entitaet"]:
        return stand["entitaet"]
    slug = eigener_slug()
    kandidaten = []
    for s in _core("GET", "states") or []:
        eid = s.get("entity_id", "")
        if not eid.startswith("update."):
            continue
        a = s.get("attributes", {})
        bild = a.get("entity_picture") or ""
        if slug and bild == f"/api/hassio/addons/{slug}/icon":
            stand["entitaet"] = eid
            return eid
        if slug and bild.endswith(f"/addons/{slug}/icon"):
            kandidaten.insert(0, eid)
        elif (a.get("title") or "").strip().lower() == "ausgaben":
            kandidaten.append(eid)
    if kandidaten:
        stand["entitaet"] = kandidaten[0]
        return kandidaten[0]
    return None


def _entitaet_anstossen():
    """Add-on-Liste in Core auffrischen (ueber die Entitaet eines beliebigen anderen Add-ons) und auf die eigene warten."""
    andere = next((s["entity_id"] for s in _core("GET", "states") or [] if s.get("entity_id", "").startswith("update.")
                   and "/api/hassio/addons/" in ((s.get("attributes") or {}).get("entity_picture") or "")), None)
    if not andere:
        return None
    try:
        _core("POST", "services/homeassistant/update_entity", {"entity_id": andere}, timeout=60)
    except httpx.TimeoutException:
        pass
    ende = time.time() + 40
    while time.time() < ende:
        eid = _entitaet_finden()
        if eid:
            return eid
        time.sleep(3)
    return None


def eigene_version():
    ordner = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        m = re.search(r'^version:\s*"?([^"\n]+)"?', open(os.path.join(ordner, "config.yaml"), encoding="utf-8").read(), re.M)
        return m.group(1).strip() if m else None
    except OSError:
        return None


def _ohne_entitaet():
    """Wenigstens mit GitHub vergleichen; installieren muss man dann in Home Assistant selbst."""
    hier, dort = eigene_version(), github_version()
    neuer = bool(hier and dort and _vtupel(dort) > _vtupel(hier))
    if neuer:
        meldung = f"Version {dort} ist da, lässt sich von hier aus aber noch nicht installieren. In Home Assistant: Einstellungen → Apps → Ausgaben → Aktualisieren."
    elif dort:
        meldung = ""
    else:
        meldung = "Home Assistant kennt das Add-on hier noch nicht. Nach einer Neuinstallation dauert das etwas, bitte später noch einmal suchen."
    stand.update(geprueft=time.time(), installiert=hier, neueste=dort, verfuegbar=False, laeuft=False, von_hand=neuer, meldung=meldung, neu=[])


def _repo_datei(name):
    """Datei aus dem GitHub-Repo des Add-ons (Adresse aus config.yaml), beste Muehe."""
    ordner = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    konfig = open(os.path.join(ordner, "config.yaml"), encoding="utf-8").read()
    m = re.search(r"github\.com/([^/\s]+)/([^/\s]+)/tree/([^/\s]+)/([^\s]+)", konfig)
    if not m:
        return None
    besitzer, repo, zweig, ordner_im_repo = m.group(1), m.group(2), m.group(3), m.group(4).strip("/")
    # Zuerst die GitHub-API (liefert sofort den neuesten Stand), sonst raw.githubusercontent.com (bis ~5 Min. Cache)
    try:
        r = httpx.get(f"https://api.github.com/repos/{besitzer}/{repo}/contents/{ordner_im_repo}/{name}?ref={zweig}",
                      timeout=10, headers={"Accept": "application/vnd.github.raw"})
        if r.status_code == 200:
            return r.text
    except httpx.HTTPError:
        pass
    url = f"https://raw.githubusercontent.com/{besitzer}/{repo}/{zweig}/{ordner_im_repo}/{name}?t={int(time.time())}"
    return httpx.get(url, timeout=10, headers={"Cache-Control": "no-cache"}).text


def github_version():
    try:
        m = re.search(r'^version:\s*"?([^"\n]+)"?', _repo_datei("config.yaml") or "", re.M)
        return m.group(1).strip() if m else None
    except Exception:  # noqa: BLE001
        return None


def _vtupel(v):
    """'1.15.2' -> (1, 15, 2); Unlesbares wird ganz klein einsortiert."""
    try:
        return tuple(int(x) for x in re.findall(r"\d+", v or ""))
    except ValueError:
        return ()


def _changelog_neu(installiert, neueste):
    """Aenderungen nach der installierten bis einschliesslich der neuesten Version (beste Muehe).
    Nur wenn der Changelog die neueste Version enthaelt; sonst [] (GitHub liefert manchmal kurz einen alten Stand)."""
    try:
        text = _repo_datei("CHANGELOG.md") or ""
    except Exception:  # noqa: BLE001
        return []
    von, bis = _vtupel(installiert), _vtupel(neueste)
    eintraege, aktuell = [], None
    for zeile in text.splitlines():
        if zeile.startswith("## "):
            v = zeile[3:].strip()
            aktuell = {"version": v, "punkte": []} if von < _vtupel(v) <= bis else None
            if aktuell:
                eintraege.append(aktuell)
        elif aktuell and zeile.startswith("- "):
            aktuell["punkte"].append(zeile[2:].strip())
    if not any(x["version"] == neueste for x in eintraege):
        return []
    return eintraege


def pruefen(neu_laden=False):
    """Fragt Core nach der Update-Entitaet. neu_laden=True laesst den Supervisor die Repos neu einlesen."""
    if not _token():
        stand.update(meldung="Nur innerhalb von Home Assistant verfügbar", geprueft=time.time())
        return stand
    with _lock:
        try:
            eid = _entitaet_finden() or (_entitaet_anstossen() if neu_laden else None)
            if not eid:
                _ohne_entitaet()
                return stand
            s = _core("GET", f"states/{eid}")
            if neu_laden:
                # Core frischt die Add-on-Daten verzoegert auf (Debouncer, ca. 10 s) und laedt dabei die
                # Repositories neu. Deshalb danach eine Weile nachsehen, bis die neue Version ankommt.
                vorher = s.get("attributes", {}).get("latest_version")
                ziel = github_version()
                try:
                    _core("POST", "services/homeassistant/update_entity", {"entity_id": eid}, timeout=60)
                except httpx.TimeoutException:
                    pass
                ende = time.time() + 45
                while time.time() < ende:
                    s = _core("GET", f"states/{eid}")
                    neueste = s.get("attributes", {}).get("latest_version")
                    if neueste != vorher or (ziel and neueste == ziel):
                        break
                    if not ziel and time.time() > ende - 25:
                        break  # GitHub nicht erreichbar: nach ~20 s aufhoeren
                    time.sleep(3)
            a = s.get("attributes", {})
            installiert, neueste = a.get("installed_version"), a.get("latest_version")
            verfuegbar = s.get("state") == "on" and bool(neueste) and neueste != installiert
            alt_neueste = stand.get("neueste")
            stand.update(geprueft=time.time(), installiert=installiert, neueste=neueste, verfuegbar=verfuegbar,
                         laeuft=bool(a.get("in_progress")), meldung="", von_hand=False)
            if verfuegbar and (neueste != alt_neueste or installiert != stand.get("neu_fuer") or not stand["neu"]):
                stand["neu_fuer"] = installiert
                stand["neu"] = _changelog_neu(installiert, neueste)
            elif not verfuegbar:
                stand["neu"] = []
        except Exception as e:  # noqa: BLE001
            stand["entitaet"] = None  # vielleicht umbenannt: beim naechsten Mal neu suchen
            log.info("Update-Prüfung fehlgeschlagen: %s", e)
            stand.update(meldung=f"Prüfung fehlgeschlagen: {e}", geprueft=time.time())
    return stand


def installieren(mit_backup=False):
    """Startet das Update ueber Core. Das Add-on wird dabei gestoppt und neu gestartet,
    daher wird nicht auf das Ende gewartet (Core schirmt den Aufruf gegen Abbruch ab)."""
    eid = _entitaet_finden()
    if not eid:
        raise RuntimeError("Update-Entität des Add-ons nicht gefunden")
    stand.update(laeuft=True, meldung="")

    def los():
        try:
            _core("POST", "services/update/install", {"entity_id": eid, "backup": bool(mit_backup)}, timeout=20)
        except httpx.TimeoutException:
            pass  # normal: Core arbeitet weiter, das Add-on wird gleich neu gestartet
        except Exception as e:  # noqa: BLE001
            stand.update(laeuft=False, meldung=f"Update fehlgeschlagen: {e}")
            log.warning("Update fehlgeschlagen: %s", e)

    threading.Thread(target=los, daemon=True).start()
    return stand


def neuerungen_nachladen():
    """Update bekannt, aber Neuerungen fehlen (GitHub lieferte kurz einen alten Stand): erneut holen."""
    if stand["verfuegbar"] and not stand["neu"] and stand.get("installiert") and stand.get("neueste"):
        stand["neu"] = _changelog_neu(stand["installiert"], stand["neueste"])
    return stand


def oeffentlich():
    return {k: stand[k] for k in ("geprueft", "installiert", "neueste", "verfuegbar", "laeuft", "meldung", "neu", "von_hand")}
