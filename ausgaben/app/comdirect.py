"""comdirect über deren eigene Schnittstelle (REST API) statt FinTS: Freigabe per Mitteilung in der photoTAN-App, ohne Grafik.

Nur lesen: Kontostände und Umsätze. Der Zugang des Kunden könnte mehr (Wertpapieraufträge, PostBox), deshalb lässt `_anfrage`
nur die hier gebrauchten Adressen zu. Überweisen läuft weiter über FinTS, das bietet die Schnittstelle nicht.

Ablauf: Anmeldung (Zugangsdaten + PIN) → Sitzung → Freigabe anfordern → warten → Sitzung aktivieren → zweites Token.
Vorsicht: Fünf angeforderte Freigaben ohne eine bestätigte dazwischen sperren das Online-Banking. Darum zählt `_offen` mit und nach
MAX_OFFEN ist Schluss, ebenso nach abgelehnten Zugangsdaten (`halt`). Aufgehoben wird das nur von Hand (`freigeben`)."""
import json
import logging
import re
import threading
import time
import uuid
from datetime import date, timedelta
from types import SimpleNamespace

import httpx

from . import db

log = logging.getLogger("ausgaben.comdirect")
HOST = "https://api.comdirect.de"
SITZUNGEN = "/api/session/clients/user/v1/sessions"
ERLAUBT = [("POST", r"/oauth/token"), ("GET", SITZUNGEN), ("POST", SITZUNGEN + r"/[\w-]+/validate"), ("PATCH", SITZUNGEN + r"/[\w-]+"),
           ("GET", r"/api/session/v1/authentications/[\w-]+"), ("GET", r"/api/banking/clients/user/v[12]/accounts/balances"),
           ("GET", r"/api/banking/v1/accounts/[\w-]+/transactions")]
MAX_OFFEN = 3        # unbeantwortete Freigaben; die Bank sperrt bei fünf
FREIGABE_FRIST = 300  # Sekunden
ABFRAGE_TAKT = 3
SITZUNG_GILT = 18 * 60  # die Bank lässt eine Sitzung 20 Minuten lang verlängern
SEITE = 500

transport = None  # Tests setzen hier eine nachgebaute Gegenstelle ein
_gemerkt = {}     # bank_id -> (Zeit, Token, Sitzungskennung); nur im Speicher, nie auf der Platte
_sperre = threading.Lock()


class Fehler(Exception):
    pass


class _OhneComdirect(logging.Filter):
    """httpx protokolliert jede Adresse; darin stehen Kennungen der Konten."""

    def filter(self, satz):
        return "api.comdirect.de" not in satz.getMessage()


logging.getLogger("httpx").addFilter(_OhneComdirect())


# ---------------------------------------------------------------- Bremse gegen Sperrung

def _offen(bank_id):
    return int(db.einstellung(f"comdirect_offen_{bank_id}") or 0)


def _offen_setzen(bank_id, n):
    db.setze_einstellung(f"comdirect_offen_{bank_id}", str(n) if n else None)


def halt(bank_id):
    """Grund, warum gerade nicht abgerufen wird, sonst leer."""
    if _offen(bank_id) >= MAX_OFFEN:
        return (f"{MAX_OFFEN} Freigaben blieben unbestätigt. Nach fünf sperrt comdirect das Online-Banking, deshalb ruft die App nicht "
                "weiter ab. Gib zuerst in der comdirect-App oder auf der Webseite etwas mit photoTAN frei und tippe dann auf „Wieder erlauben“.")
    return db.einstellung(f"comdirect_halt_{bank_id}") or ""


def freigeben(bank_id):
    _offen_setzen(bank_id, 0)
    db.setze_einstellung(f"comdirect_halt_{bank_id}", None)
    with _sperre:
        _gemerkt.pop(bank_id, None)


# ---------------------------------------------------------------- Zugang

class Zugang:
    """Verhält sich für fints_sync wie ein FinTS-Client: get_transactions, get_balance."""
    speicher_tage = 3650

    def __init__(self, bank_id, login, pin, api_id, api_secret):
        self.bank_id, self.login, self.pin, self.api_id, self.api_secret = bank_id, login, pin, api_id, api_secret
        self.token, self.kennung = {}, uuid.uuid4().hex
        self.http = httpx.Client(base_url=HOST, timeout=30, follow_redirects=False, transport=transport,
                                 headers={"Accept": "application/json", "User-Agent": "Ausgaben (Home-Assistant-Add-on)"})
        self._konten = None

    def schliessen(self):
        self.http.close()

    # ---- Verbindung
    def _anfrage(self, methode, pfad, was, **kw):
        if not any(m == methode and re.fullmatch(p, pfad) for m, p in ERLAUBT):
            raise Fehler("Unerwartete Adresse von comdirect, abgebrochen")
        kopf = dict(kw.pop("headers", {}))
        if pfad != "/oauth/token":
            kopf["Authorization"] = f"Bearer {self.token.get('access_token', '')}"
            kopf["x-http-request-info"] = json.dumps({"clientRequestId": {"sessionId": self.kennung, "requestId": f"{int(time.time() * 1000) % 10**9:09d}"}})
        try:
            r = self.http.request(methode, pfad, headers=kopf, **kw)
        except httpx.HTTPError as e:
            raise Fehler(f"comdirect ist nicht erreichbar ({type(e).__name__})") from None
        if r.status_code >= 500:
            raise Fehler(f"comdirect meldet eine Störung ({r.status_code}), bitte später noch einmal")
        if r.status_code >= 300:
            log.warning("comdirect: %s abgelehnt, HTTP %s %s", was, r.status_code, _grund(r))
        return r

    def _json(self, methode, pfad, was, **kw):
        r = self._anfrage(methode, pfad, was, **kw)
        if r.status_code >= 300:
            raise Fehler(f"comdirect lehnt ab: {was} ({' '.join(filter(None, [str(r.status_code), _grund(r)]))})")
        try:
            return r.json()
        except ValueError:
            raise Fehler(f"comdirect antwortet unverständlich: {was}") from None

    def _token_holen(self, was, **daten):
        return self._anfrage("POST", "/oauth/token", was, data={"client_id": self.api_id, "client_secret": self.api_secret, **daten})

    # ---- Anmeldung
    def anmelden(self, warten, von_hand=False):
        """`warten(zustand)`: "frage" = Freigabe ist unterwegs, "warte" = vor jeder Nachfrage (darf abbrechen), "ok" = bestätigt."""
        grund = halt(self.bank_id)
        if grund and not (von_hand and _offen(self.bank_id) < MAX_OFFEN):  # eine neu eingetippte PIN darf es noch einmal versuchen
            raise Fehler(grund)
        if self._fortsetzen():
            return
        r = self._token_holen("Anmeldung", grant_type="password", username=self.login, password=self.pin)
        if r.status_code in (400, 401, 403):
            falsch = "Client-ID oder Client-Secret" if "client" in _grund(r) else "Zugangsnummer oder PIN"
            text = f"comdirect lehnt die Anmeldung ab: {falsch} prüfen. Bis dahin ruft die App nicht mehr ab, damit nichts gesperrt wird."
            db.setze_einstellung(f"comdirect_halt_{self.bank_id}", text)
            raise Fehler(text)
        self.token = self._token_lesen(r, "Anmeldung")
        sitzungen = self._json("GET", SITZUNGEN, "Sitzung")
        nr = str((sitzungen[0] if isinstance(sitzungen, list) and sitzungen else {}).get("identifier") or "")
        if not re.fullmatch(r"[\w-]+", nr):
            raise Fehler("comdirect nennt keine Sitzung")
        self._freigabe(nr, warten)
        r = self._token_holen("Zugriff auf die Konten", grant_type="cd_secondary", token=self.token["access_token"])
        self.token = self._token_lesen(r, "Zugriff auf die Konten")
        db.setze_einstellung(f"comdirect_halt_{self.bank_id}", None)
        self._merken()

    def _token_lesen(self, r, was):
        try:
            t = r.json() if r.status_code < 300 else {}
        except ValueError:
            t = {}
        if not isinstance(t, dict) or not t.get("access_token"):
            raise Fehler(f"comdirect lehnt ab: {was} ({r.status_code})")
        return t

    def _freigabe(self, nr, warten):
        koerper = {"identifier": nr, "sessionTanActive": True, "activated2FA": True}
        kopf = {}
        for _ in range(2):
            if _offen(self.bank_id) >= MAX_OFFEN:
                raise Fehler(halt(self.bank_id))
            _offen_setzen(self.bank_id, _offen(self.bank_id) + 1)  # vorher zählen: auch eine Antwort, die verloren geht, zählt bei der Bank
            r = self._anfrage("POST", f"{SITZUNGEN}/{nr}/validate", "Freigabe anfordern", json=koerper, headers=kopf)
            info = _kopf_json(r) if r.status_code < 300 else {}
            if not info.get("id"):
                raise Fehler(f"comdirect lehnt ab: Freigabe anfordern ({r.status_code})")
            if info.get("typ") == "P_TAN_PUSH" or "P_TAN_PUSH" not in (info.get("availableTypes") or []):
                break
            kopf = {"x-once-authentication-info": json.dumps({"typ": "P_TAN_PUSH"})}
        if info.get("typ") != "P_TAN_PUSH":
            raise Fehler("comdirect bietet keine Freigabe per Mitteilung an. Schalte in der photoTAN-App die Push-Mitteilungen ein.")
        weg = str((info.get("link") or {}).get("href") or "")
        warten("frage")
        frist = time.time() + FREIGABE_FRIST
        while True:
            warten("warte")
            stand = str(self._json("GET", weg, "Stand der Freigabe").get("status") or "").upper()
            if stand == "AUTHENTICATED":
                break
            if stand != "PENDING":
                raise Fehler("Die Freigabe wurde abgelehnt oder ist abgelaufen")
            if time.time() > frist:
                raise Fehler("Keine Freigabe innerhalb von 5 Minuten")
        self._json("PATCH", f"{SITZUNGEN}/{nr}", "Freigabe übernehmen", json=koerper,
                   headers={"x-once-authentication-info": json.dumps({"id": str(info["id"])})})
        _offen_setzen(self.bank_id, 0)
        warten("ok")

    # ---- kurz hintereinander abrufen: keine zweite Freigabe
    def _merken(self):
        with _sperre:
            _gemerkt[self.bank_id] = (time.time(), self.token, self.kennung)

    def _fortsetzen(self):
        with _sperre:
            zeit, token, kennung = _gemerkt.pop(self.bank_id, (0, {}, ""))
        if time.time() - zeit > SITZUNG_GILT or not token.get("refresh_token"):
            return False
        try:
            self.token = self._token_lesen(self._token_holen("Sitzung verlängern", grant_type="refresh_token", refresh_token=token["refresh_token"]), "Sitzung verlängern")
        except Fehler:
            return False
        self.kennung = kennung
        self._merken()
        return True

    # ---- Konten, Kontostände, Umsätze
    def konten(self):
        if self._konten is None:
            for fassung in ("v2", "v1"):
                r = self._anfrage("GET", f"/api/banking/clients/user/{fassung}/accounts/balances", "Kontostände", params={"paging-first": 0, "paging-count": SEITE})
                if r.status_code != 404:
                    break
            if r.status_code >= 300:
                raise Fehler(f"comdirect lehnt ab: Kontostände ({r.status_code})")
            self._konten = []
            for w in r.json().get("values") or []:
                a, b = w.get("account") or {}, w.get("balance") or {}
                nr = str(w.get("accountId") or a.get("accountId") or "")
                if re.fullmatch(r"[\w-]+", nr):
                    self._konten.append({"id": nr, "iban": re.sub(r"\s", "", a.get("iban") or "").upper(), "nummer": str(a.get("accountDisplayId") or ""),
                                         "art": ((a.get("accountType") or {}).get("text") or "").strip(), "betrag": b.get("value"), "waehrung": b.get("unit") or "EUR"})
        return self._konten

    def finden(self, k):
        """Konto der Schnittstelle zu einem Konto aus `banken.konten` bzw. dessen SEPA-Angaben."""
        lesen = k.get if isinstance(k, dict) else lambda n: getattr(k, n, None)
        iban, nummer = (lesen("iban") or "").upper(), str(lesen("accountnumber") or "").lstrip("0")
        if iban:
            return next((a for a in self.konten() if a["iban"] == iban), None)
        return next((a for a in self.konten() if nummer and a["nummer"].lstrip("0") == nummer), None)

    def get_balance(self, k):
        a = self.finden(k)
        if not a or a["betrag"] in (None, ""):
            return None
        return SimpleNamespace(amount=SimpleNamespace(amount=float(a["betrag"]), currency=a["waehrung"]), date=date.today())

    def get_transactions(self, k, von, bis):
        """Gebuchte Umsätze, in der Form, die fints_sync._umsatz erwartet."""
        a, erg, ab = self.finden(k), [], 0
        if not a:
            raise Fehler("Dieses Konto gibt es in der comdirect-Schnittstelle nicht")
        for _ in range(100):
            d = self._json("GET", f"/api/banking/v1/accounts/{a['id']}/transactions", "Umsätze",
                           params={"transactionState": "BOOKED", "min-bookingDate": von.isoformat(), "paging-first": ab, "paging-count": SEITE})
            werte = d.get("values") or []
            erg += werte
            ab += len(werte)
            if not werte or ab >= int((d.get("paging") or {}).get("matches") or 0):
                break
        fertig = [u for w in erg if (u := umsatz(w))]
        return [u for u in fertig if u["date"] <= (bis + timedelta(days=5)).isoformat()]  # Wertstellung kann etwas später liegen


def _grund(r):
    """Fehlerkennung aus der Antwort, nie der ganze Text (er kann Kontodaten enthalten)."""
    try:
        d = r.json()
    except ValueError:
        return ""
    if not isinstance(d, dict):
        return ""
    wert = d.get("error") or d.get("code") or ""
    return wert if isinstance(wert, str) and re.fullmatch(r"[\w .-]{1,60}", wert) else ""


def _kopf_json(r):
    try:
        d = json.loads(r.headers.get("x-once-authentication-info") or "{}")
    except ValueError:
        return {}
    d = d[0] if isinstance(d, list) and d else d
    return d if isinstance(d, dict) else {}


# ---------------------------------------------------------------- Umsätze lesen

def verwendungszweck(roh):
    """„01Erste Zeile …02Zweite Zeile“: nummerierte Zeilen zu je 35 Zeichen, mit oder ohne Zeilenumbruch."""
    roh = str(roh or "").replace("\r", "")
    if "\n" in roh:
        zeilen = [re.sub(r"^\d\d", "", z) for z in roh.split("\n")]
    elif all(roh[i:i + 2] == f"{n:02d}" for n, i in enumerate(range(0, len(roh), 37), 1)):
        zeilen = [roh[i + 2:i + 37] for i in range(0, len(roh), 37)]
    else:  # Leerzeichen zusammengeschoben: der Reihe nach „ 02“, „ 03“ … suchen
        zeilen, rest, n = [], re.sub(r"^01", "", roh), 2
        while roh.startswith("01") and (m := re.search(rf"\s{n:02d}(?=\S)", rest)):
            zeilen.append(rest[:m.start()] + " ")
            rest, n = rest[m.end():], n + 1
        zeilen.append(rest)
    text = ""
    for i, z in enumerate(zeilen):
        # Volle Zeile: das Wort geht in der nächsten weiter – außer dort beginnt sichtbar etwas Neues (Datum, Nummer)
        voll = i and len(zeilen[i - 1]) >= 35 and not zeilen[i - 1][-1:].isspace() and not (z[:1].isdigit() and zeilen[i - 1][-1:].isalpha())
        text += ("" if voll else " ") + z.rstrip()
    text = re.sub(r"End-to-End-Ref\.?:?\s*nicht angegeben", " ", text, flags=re.I)
    return re.sub(r"\s+", " ", text).strip()


def _tag(wert):
    try:
        return date.fromisoformat(str(wert or "")[:10]).isoformat()
    except ValueError:
        return ""  # comdirect nennt vereinzelt unmögliche Tage wie den 30. Februar


def umsatz(w):
    menge = w.get("amount") or {}
    try:
        betrag = float(menge.get("value"))
    except (TypeError, ValueError):
        return None
    gebucht, wert = _tag(w.get("bookingDate")), _tag(w.get("valutaDate"))
    if not (gebucht or wert):
        return None
    andere = [w.get(n) or {} for n in (("creditor", "remitter", "deptor", "debtor") if betrag < 0 else ("deptor", "debtor", "remitter", "creditor"))]
    person = next((p for p in andere if isinstance(p, dict) and p.get("holderName")), {})
    # Tag = Wertstellung wie bei FinTS, sonst passen vorhandene Umsätze nicht zusammen
    return {"amount": betrag, "currency": menge.get("unit") or "EUR", "date": wert or gebucht, "purpose": verwendungszweck(w.get("remittanceInfo")),
            "applicant_name": person.get("holderName") or "", "applicant_iban": person.get("iban") or "",
            "posting_text": (w.get("transactionType") or {}).get("text") or "",
            "api_ref": "|".join([str(w.get("reference") or "").strip(), gebucht, f"{betrag:.2f}"]) if (w.get("reference") or "").strip() else "ohne"}
