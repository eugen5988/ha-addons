"""Bondora Go & Grow: Kontowerte für die Seite „Vermögen“ (nur lesen).

Bondora hat die offizielle API am 30.09.2025 abgeschaltet. Abgefragt wird deshalb dieselbe Adresse wie auf der Webseite
(`API`), angemeldet wird über das normale Formular (Keycloak auf sso.goandgrow.eu, OpenID Connect mit `form_post`).

Regeln
- Es gibt nur GET auf `API` (Konten) und `API`/value-history (Werteverlauf je Konto) und die Anmeldung, nie Ein- oder Auszahlungen.
- Das Passwort geht ausschließlich an `SSO`; Weiterleitungen werden nur innerhalb von goandgrow.eu und nur per https verfolgt.
- Die Sitzung (Cookies) wird gespeichert und wiederverwendet, eine neue Anmeldung gibt es erst, wenn sie abgelaufen ist.
- Abgelehnte Anmeldung, verlangter Code oder Roboter-Prüfung: sofort Schluss, kein automatischer neuer Versuch (`HALT`),
  damit das Konto nicht gesperrt wird. Prüfungen werden nicht umgangen, die App gibt sich auch nicht als Browser aus.
- Adressen der Anmeldung enthalten Sitzungsschlüssel: nie protokollieren, nie in Fehlermeldungen.
"""
import json
import logging
import math
import re
import threading
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from urllib.parse import quote, urljoin, urlparse

import httpx

from . import db, kontostand

log = logging.getLogger("ausgaben.bondora")

START = "https://app.goandgrow.eu/en/login"
SSO = "sso.goandgrow.eu"
API = "https://api.prd.goandgrow.eu/investor/api/v2/gogrow"
DOMAIN = "goandgrow.eu"
HALT = ("abgelehnt", "code", "blockiert", "anmeldung")  # erst wieder, wenn der Nutzer etwas tut
FEHLER_HALT = 3  # so viele andere Fehler hintereinander, dann auch Halt
EINSTELLUNGEN = ("mail", "passwort", "sitzung", "konten", "zustand", "meldung", "abruf", "versuch", "fehler", "verlauf")

transport = None  # Tests setzen hier eine nachgebaute Gegenstelle ein
_sperre = threading.Lock()


class _OhneBondora(logging.Filter):
    """httpx protokolliert jede Adresse; die der Anmeldung enthalten Sitzungsschlüssel."""

    def filter(self, satz):
        return DOMAIN not in satz.getMessage()


logging.getLogger("httpx").addFilter(_OhneBondora())


class Fehler(Exception):
    def __init__(self, zustand, text):
        super().__init__(text)
        self.zustand = zustand


class _Formulare(HTMLParser):
    """Formulare mit Ziel und Feldern; `felder` = {name: (typ, wert)}"""

    def __init__(self, html):
        super().__init__()
        self.liste, self._offen = [], None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        if tag == "form":
            self._offen = {"id": a.get("id", ""), "ziel": a.get("action", ""), "felder": {}}
            self.liste.append(self._offen)
        elif tag in ("input", "select", "textarea") and self._offen is not None and a.get("name"):
            if a.get("type", "").lower() in ("submit", "button", "image", "reset"):
                return  # Knöpfe zählen nicht als Felder (Keycloak hat im form_post einen „continue“-Knopf für Browser ohne JavaScript)
            self._offen["felder"][a["name"]] = (a.get("type", "text").lower(), a.get("value", ""))

    def handle_endtag(self, tag):
        if tag == "form":
            self._offen = None


# ---------------------------------------------------------------- Einstellungen

def _wert(name):
    return db.einstellung(f"bondora_{name}") or ""


def _setzen(**werte):
    for name, wert in werte.items():
        db.setze_einstellung(f"bondora_{name}", wert)


def eingerichtet():
    return bool(_wert("mail"))


def status():
    """Für die Oberfläche – ohne Passwort und Sitzung."""
    werte = {r["schluessel"]: (r["id"], r["betrag"]) for r in db.q("SELECT id, schluessel, betrag FROM kontostaende WHERE bank_id=?", (kontostand.BONDORA,))}
    konten = [{**k, "id": werte[k["schluessel"]][0], "wert": werte[k["schluessel"]][1]} for k in json.loads(_wert("konten") or "[]") if k["schluessel"] in werte]
    doppelt = [{"id": r["id"], "name": r["name"]} for r in db.q("SELECT id, name FROM kontostaende WHERE bank_id=?", (kontostand.HAND,))
               if re.search(r"bondora|go\s*(&|\+|und|and|n)?\s*grow", r["name"], re.I)] if eingerichtet() else []
    return {"eingerichtet": eingerichtet(), "mail": _wert("mail"), "passwort_gespeichert": bool(_wert("passwort")),
            "zustand": _wert("zustand"), "meldung": _wert("meldung"), "letzter_abruf": _wert("abruf") or None,
            "haelt": _haelt(), "konten": konten, "doppelt": doppelt}


def entfernen():
    with _sperre:
        db.x("DELETE FROM einstellungen WHERE schluessel IN (%s)" % ",".join("?" * len(EINSTELLUNGEN)),
             tuple(f"bondora_{n}" for n in EINSTELLUNGEN))
        kontostand.entfernen(kontostand.BONDORA)


# ---------------------------------------------------------------- Verbindung

def _client(sitzung=""):
    c = httpx.Client(timeout=20, follow_redirects=False, transport=transport,
                     headers={"User-Agent": "Ausgaben (Home-Assistant-Add-on)", "Accept-Language": "en"})
    for k in json.loads(sitzung or "[]"):
        c.cookies.set(k["name"], k["wert"], domain=k["domain"], path=k["pfad"])
    return c


def _sitzung(c):
    return json.dumps([{"name": k.name, "wert": k.value, "domain": k.domain, "pfad": k.path} for k in c.cookies.jar])


def _erlaubt(url):
    u = urlparse(url)
    return u.scheme == "https" and u.port in (None, 443) and (u.hostname == DOMAIN or (u.hostname or "").endswith("." + DOMAIN))


def _nur_https(url):
    """Hinter einem Proxy nennt Bondora sich selbst teils mit http://; eigene Adressen trotzdem nur verschlüsselt aufrufen."""
    u = urlparse(url)
    sicher = u._replace(scheme="https", netloc=u.hostname or "").geturl()
    return sicher if u.scheme == "http" and u.port in (None, 80) and _erlaubt(sicher) else url


def _anfrage(c, methode, url, daten=None, folgen=True, fremd_ok=False):
    """`fremd_ok`: Führt eine Weiterleitung woandershin, dort aufhören statt abbrechen (aufgerufen wird sie nie)."""
    r = None
    for _ in range(12):
        url = _nur_https(url)
        if not _erlaubt(url):
            if fremd_ok and r is not None:
                return r
            u = urlparse(url)
            raise Fehler("fehler", f"Bondora leitet auf eine unbekannte Adresse weiter ({u.scheme}://{u.hostname}), abgebrochen")
        try:
            r = c.request(methode, url, data=daten)
        except httpx.HTTPError as e:
            raise Fehler("fehler", f"Bondora ist nicht erreichbar ({type(e).__name__})") from None
        if r.headers.get("cf-mitigated") or r.status_code == 429:
            raise Fehler("blockiert", "Bondora lässt den automatischen Zugriff gerade nicht zu (Schutz gegen Roboter)")
        if r.status_code >= 500:
            raise Fehler("fehler", f"Bondora meldet eine Störung ({r.status_code})")
        if not (folgen and r.is_redirect):
            return r
        ziel = urljoin(url, r.headers["location"])
        if r.status_code in (307, 308) and daten and urlparse(ziel).hostname != urlparse(url).hostname:
            raise Fehler("fehler", "Unerwartete Weiterleitung bei der Anmeldung, abgebrochen")
        if r.status_code not in (307, 308):
            methode, daten = "GET", None
        url = ziel
    raise Fehler("fehler", "Zu viele Weiterleitungen bei der Anmeldung")


def _roboterpruefung(html):
    return re.search(r"g-recaptcha|h-captcha|cf-turnstile|data-sitekey|cf-chl-|<title>\s*just a moment", html, re.I)


def _beschreibung(r, eingaben):
    """Woran man die Seite erkennt, für die Fehlersuche: Status, Seitenkennung, Titel und Feldnamen, nie Werte."""
    kennung = re.search(r'data-page-id="([\w-]{1,40})"', r.text)
    titel = re.search(r"<title>([^<]{1,60})", r.text, re.I)
    return ", ".join([str(r.status_code), *([kennung[1]] if kennung else []), *([titel[1].strip()] if titel else []),
                      *(["Felder: " + " ".join(n[:30] for n in eingaben[:5])] if eingaben else [])])


def _weiterleitungsseite(formulare):
    """OpenID Connect form_post: Seite mit code und state, die der Browser sonst selbst abschickt."""
    return next((f for f in formulare if "code" in f["felder"] and "state" in f["felder"]
                 and all(typ == "hidden" for typ, _ in f["felder"].values())), None)


def _weiterleiten(c, r, weiter):
    r = _anfrage(c, "POST", urljoin(str(r.url), weiter["ziel"]), {n: w for n, (_, w) in weiter["felder"].items()}, fremd_ok=True)
    # Ab hier steht die Sitzung; wohin die Webseite danach springt, ist für den Abruf egal
    ort = urlparse(urljoin(str(r.url), r.headers.get("location", "")))
    return f"{r.status_code}, weiter zu {ort.hostname}" if r.is_redirect else f"{r.status_code}, {urlparse(str(r.url)).path[:40]}"


def _anmelden(c, mail, passwort):
    r = _anfrage(c, "GET", START)
    if r.status_code == 403 or _roboterpruefung(r.text):
        raise Fehler("blockiert", "Bondora verlangt bei der Anmeldung eine Roboter-Prüfung")
    formular = lambda r: next((f for f in _Formulare(r.text).liste if {"username", "password"} <= set(f["felder"])), None)  # noqa: E731
    form = formular(r)
    if not form:
        # Die Sitzung der Anmeldestelle lebt länger als die der Daten: Dann kommt statt des Formulars gleich die Weiterleitungsseite
        weiter = _weiterleitungsseite(_Formulare(r.text).liste)
        if weiter:
            return _weiterleiten(c, r, weiter)
        if urlparse(str(r.url)).hostname != SSO:
            return
        if len(c.cookies.jar):  # andere Seite wegen der alten Sitzung (z. B. nur Passwort bestätigen): einmal ohne sie
            c.cookies.clear()
            r = _anfrage(c, "GET", START)
            if r.status_code == 403 or _roboterpruefung(r.text):
                raise Fehler("blockiert", "Bondora verlangt bei der Anmeldung eine Roboter-Prüfung")
            form = formular(r)
        if not form:
            raise Fehler("fehler", f"Die Anmeldeseite von Bondora sieht anders aus als erwartet ({_beschreibung(r, [n for f in _Formulare(r.text).liste for n in f['felder']])})")
    ziel = urljoin(str(r.url), form["ziel"])
    if not _erlaubt(ziel) or urlparse(ziel).hostname != SSO:
        raise Fehler("fehler", "Das Anmeldeformular führt zu einer unbekannten Adresse, abgebrochen")
    felder = {n: w for n, (typ, w) in form["felder"].items() if typ == "hidden"}
    r = _anfrage(c, "POST", ziel, {**felder, "username": mail, "password": passwort})
    if r.status_code == 403 or _roboterpruefung(r.text):
        raise Fehler("blockiert", "Bondora verlangt bei der Anmeldung eine Roboter-Prüfung")
    formulare = _Formulare(r.text).liste
    if any("password" in f["felder"] for f in formulare):
        raise Fehler("abgelehnt", "Bondora hat die Anmeldung abgelehnt. Bitte E-Mail und Passwort prüfen")
    weiter = _weiterleitungsseite(formulare)
    if weiter:
        return _weiterleiten(c, r, weiter)
    if urlparse(str(r.url)).hostname == SSO:
        eingaben = [n for f in formulare for n, (typ, _) in f["felder"].items() if typ != "hidden"]
        if any(re.search(r"otp|code|pin|sms", n, re.I) for n in eingaben):
            raise Fehler("code", "Bondora verlangt zusätzlich einen Code. Damit ist kein automatischer Abruf möglich")
        raise Fehler("code", f"Bondora zeigt nach der Anmeldung eine unbekannte Seite ({_beschreibung(r, eingaben)}). "
                             "Bitte einmal im Browser anmelden und nachsehen")


def _lesen(c):
    """Konten holen; None = nicht (mehr) angemeldet."""
    r = _anfrage(c, "GET", API, folgen=False)
    if r.status_code in (401, 403) or r.is_redirect:
        return None
    try:
        konten = [{"schluessel": f"bondora:{k['Id']}", "name": str(k.get("Name") or k.get("TierName") or "Konto")[:40],
                   "wert": _zahl(k["ClientValue"]), "einzahlungen": _zahl(k.get("TotalDeposits")),
                   "ertrag": _zahl(k.get("TotalEarnings")), "zins": round(_zahl(k.get("AnnualTargetReturnRate")) * 100, 2)}
                  for k in r.json()]
    except (ValueError, TypeError, KeyError, AttributeError):
        konten = []
    if r.status_code != 200 or not konten:
        raise Fehler("fehler", "Bondora liefert die Daten nicht mehr in der bekannten Form")
    return konten


def _verlauf_lesen(c, konten):
    """Einmal am Tag den Werteverlauf je Konto mitnehmen (wie das Diagramm auf der Webseite); Fehler stören den Abruf nicht."""
    if _wert("verlauf") == date.today().isoformat():
        return
    for k in konten:
        if not (k["wert"] or k["einzahlungen"]):
            continue
        try:
            r = _anfrage(c, "GET", f"{API}/value-history?indexId={quote(k['schluessel'].split(':', 1)[1], safe='')}", folgen=False)
            if r.status_code != 200:
                raise ValueError(f"Antwort {r.status_code}")
            k["verlauf"] = {date.fromisoformat(p["Date"][:10]).isoformat(): _zahl(p["Value"]) for p in r.json()["Points"]}
        except (Fehler, ValueError, TypeError, KeyError, AttributeError) as e:
            log.warning("Bondora: Werteverlauf nicht lesbar (%s)", e.__class__.__name__)
            _setzen(verlauf=date.today().isoformat())  # heute nicht noch einmal
            return


def _zahl(x):
    x = float(x or 0)
    if not math.isfinite(x):
        raise ValueError
    return round(x, 2) if abs(x) >= 1 else x


# ---------------------------------------------------------------- Abruf

def _uebernehmen(konten):
    bekannt = {r["schluessel"] for r in db.q("SELECT schluessel FROM kontostaende WHERE bank_id=?", (kontostand.BONDORA,))}
    # Bondora legt Konten an, die viele nie benutzen; leere erst zeigen, wenn einmal etwas darauf war
    konten = [k for k in konten if k["wert"] or k["einzahlungen"] or k["schluessel"] in bekannt] or konten[:1]
    for k in konten:
        kontostand.merken(k["schluessel"], f"Go & Grow {k['name']}", k["wert"], bank_id=kontostand.BONDORA, klasse="anlage")
        if k.get("verlauf"):
            kontostand.frueher_merken(k["schluessel"], k["verlauf"])
            _setzen(verlauf=date.today().isoformat())
    for s in bekannt - {k["schluessel"] for k in konten}:
        kontostand.bondora_konto_weg(s)
    _setzen(konten=json.dumps([{f: k[f] for f in ("schluessel", "name", "einzahlungen", "ertrag", "zins")} for k in konten]))


def _holen(mail, passwort, sitzung):
    """→ (Konten, Sitzung). Erst mit der gespeicherten Sitzung, sonst höchstens eine Anmeldung."""
    with _client(sitzung) as c:
        konten = _lesen(c) if sitzung else None
        if konten is None:
            if not passwort:
                raise Fehler("anmeldung", "Die Sitzung bei Bondora ist abgelaufen. Bitte neu anmelden")
            ende = _anmelden(c, mail, passwort)
            konten = _lesen(c)
            if konten is None:
                raise Fehler("fehler", f"Anmeldung bei Bondora hat geklappt, die Konten sind aber nicht lesbar ({ende or 'ohne Passwort'})")
        _verlauf_lesen(c, konten)
        return konten, _sitzung(c)


def _fertig(konten, sitzung):
    _uebernehmen(konten)
    _setzen(sitzung=sitzung, zustand="ok", meldung="", abruf=db.jetzt_iso(), fehler=0)


def verbinden(mail, passwort, speichern=True):
    """Anmelden und abrufen. Zugangsdaten werden erst gespeichert, wenn beides geklappt hat."""
    mail = (mail or _wert("mail")).strip()
    if not mail or not passwort:
        raise Fehler("abgelehnt", "E-Mail und Passwort eingeben")
    with _sperre:
        konten, sitzung = _holen(mail, passwort, "")
        _setzen(mail=mail, passwort=passwort if speichern else "", versuch=db.jetzt_iso())
        _fertig(konten, sitzung)
    log.info("Bondora verbunden, %s Konten", len(konten))


def _haelt():
    return _wert("zustand") in HALT or int(_wert("fehler") or 0) >= FEHLER_HALT


def abrufen():
    """Mit gespeicherten Daten abrufen; Fehler stehen danach in `status()`. Läuft schon ein Abruf, passiert nichts."""
    if not eingerichtet() or _wert("zustand") in ("abgelehnt", "anmeldung"):
        return  # mit denselben Daten würde es wieder scheitern; weiter geht es über `verbinden`
    if not _sperre.acquire(blocking=False):
        return
    try:
        _setzen(versuch=db.jetzt_iso())
        _fertig(*_holen(_wert("mail"), _wert("passwort"), _wert("sitzung")))
    except Fehler as e:
        log.warning("Bondora: %s", e)
        _setzen(zustand=e.zustand, meldung=str(e), fehler=int(_wert("fehler") or 0) + 1)
        if e.zustand in ("abgelehnt", "anmeldung"):
            _setzen(sitzung="")
    finally:
        _sperre.release()


def _her(name):
    try:
        return datetime.now() - datetime.fromisoformat(_wert(name)).replace(tzinfo=None)
    except ValueError:
        return timedelta(days=999)


def faellig():
    """Einmal am Tag; nach einem vorübergehenden Fehler frühestens sechs Stunden später noch einmal."""
    return (eingerichtet() and not _haelt() and _wert("abruf")[:10] != datetime.now().date().isoformat()
            and _her("versuch") > timedelta(hours=6))


def beim_aktualisieren():
    """Zum Aktualisieren gezogen: höchstens alle 30 Minuten."""
    if eingerichtet() and not _haelt() and _her("versuch") > timedelta(minutes=30):
        abrufen()
