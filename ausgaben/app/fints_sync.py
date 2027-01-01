"""Bankanbindung per FinTS (DKB, comdirect und andere deutsche Banken) ueber python-fints.

Ablauf
- Jede Bank ist ein Zugang (Tabelle banken) mit Anmeldename, optional gespeicherter PIN,
  gewaehltem TAN-Verfahren und ausgewaehlten Konten.
- Ein Auftrag (Job) laeuft in einem eigenen Thread. Verlangt die Bank eine Freigabe,
  wartet der Thread: bei App-Freigabe (decoupled) fragt er alle 3 s nach, bei TAN-Eingabe
  (z. B. photoTAN) wartet er auf die Eingabe aus der Web-App. Die Bank-Verbindung bleibt
  dabei offen.
- Laufender Abruf: Ausgaben ab "import_ab" werden direkt als Eintraege angelegt
  (wie bei Trade Republic). Umbuchungen und Gutschriften werden ausgelassen.
- Nachholen: Umsaetze eines frei gewaehlten Zeitraums landen in bank_nachholen und werden
  in der Web-App durchgesehen, bevor sie zu Eintraegen werden.
"""
import base64
import hashlib
import functools
import json
import logging
import queue
import re
import threading
import time
from collections import namedtuple
from datetime import date, datetime, timedelta

from . import comdirect, csv_import, db, fints_zahlung, kategorisierung, kontostand, ueberweisung, umbuchung, waehrung

log = logging.getLogger("ausgaben.fints")

VORLAGEN = {
    "dkb": {"name": "DKB", "blz": "12030000", "url": "https://fints.dkb.de/fints", "app": "DKB-App",
            "store": "1473806360"},
    "comdirect": {"name": "comdirect", "blz": "20041111", "url": "https://fints.comdirect.de/fints",
                  "app": "comdirect photoTAN-App", "store": "623841273"},
}
STANDARD_UMBUCHUNG = ["trade republic", "kreditkartenabrechnung",
                      "abrechnung kreditkarte", "umbuchung", "uebertrag", "übertrag", "eigenes konto", "bondora"]
WIEDERHOLEN_NACH = 4  # Sekunden bis zum zweiten Versuch nach einem Verbindungsabbruch
TAN_WARTEZEIT = 300  # Sekunden fuer Freigabe in der App bzw. TAN-Eingabe
DUPLIKAT_TAGE = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS banken (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    vorlage TEXT,
    blz TEXT NOT NULL,
    url TEXT NOT NULL,
    login TEXT NOT NULL,
    kunden_id TEXT DEFAULT '',
    pin TEXT DEFAULT '',
    tan_verfahren TEXT DEFAULT '',
    tan_verfahren_liste TEXT DEFAULT '[]',
    tan_medium TEXT,
    zustand BLOB,
    konten TEXT DEFAULT '[]',
    konto_id INTEGER REFERENCES konten(id),
    import_ab TEXT,
    abruf_uhrzeit TEXT DEFAULT '',
    letzter_abruf TEXT,
    letzter_auto_tag TEXT,
    meldung TEXT DEFAULT '',
    aktiv INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS bank_nachholen (
    id INTEGER PRIMARY KEY,
    bank_id INTEGER,
    ref TEXT UNIQUE,
    konto TEXT,
    datum TEXT,
    betrag REAL,
    waehrung TEXT DEFAULT 'EUR',
    gegenpartei TEXT,
    zweck TEXT,
    buchungstext TEXT,
    iban_gegen TEXT,
    art TEXT,
    duplikat_id INTEGER,
    kategorie_id INTEGER,
    bezeichnung TEXT,
    ki_sicherheit REAL,
    kategorisiert_durch TEXT,
    status TEXT DEFAULT 'offen',
    erstellt TEXT
);
CREATE INDEX IF NOT EXISTS ix_nachholen_status ON bank_nachholen(status);
CREATE TABLE IF NOT EXISTS bank_ref_gleich (
    ref TEXT PRIMARY KEY,
    gilt TEXT NOT NULL
);
"""

_jobs = {}            # bank_id -> Job
_jobs_lock = threading.Lock()
ClientKlasse = None   # fuer Tests austauschbar
nach_abruf = None     # Rueckruf aus main.py: nach_abruf(liste_neuer_eintrag_ids)


def schema_anlegen():
    db.verbindung().executescript(SCHEMA)
    spalten = {r["name"] for r in db.q("PRAGMA table_info(bank_nachholen)")}
    if "abgleich" not in spalten:  # 'anders' = gleicher Tag/Betrag, aber anderer Kauf; 'unklar' = ungeprüft
        db.x("ALTER TABLE bank_nachholen ADD COLUMN abgleich TEXT")
    spalten = {r["name"] for r in db.q("PRAGMA table_info(banken)")}
    for s in ("api_id", "api_secret"):  # Zugang zur eigenen Schnittstelle der Bank (comdirect.py)
        if s not in spalten:
            db.x(f"ALTER TABLE banken ADD COLUMN {s} TEXT DEFAULT ''")
    _namen_auffrischen()
    if not db.einstellung("umbuchung_bondora"):  # neuer Standardbegriff (1.82.0) auch in eine schon gesicherte Liste
        if db.einstellung("umbuchung_begriffe") and "bondora" not in umbuchung_begriffe():
            db.setze_einstellung("umbuchung_begriffe", json.dumps(umbuchung_begriffe() + ["bondora"]))
        db.setze_einstellung("umbuchung_bondora", "1")


def _client_klasse():
    if ClientKlasse is not None:
        return ClientKlasse
    from fints.client import FinTS3PinTanClient
    _verbindung_erweitern()
    return FinTS3PinTanClient


def _verbindung_erweitern():
    """python-fints verwirft bei HTTP-Fehlern die Antwort der Bank. Fuer die Fehlersuche
    haengen wir den Anfang der Antwort an die Meldung an."""
    from fints import connection
    if getattr(connection.FinTSHTTPSConnection, "_ausgaben_erweitert", False):
        return
    original = connection.FinTSHTTPSConnection.send

    def send(self, msg):
        try:
            return original(self, msg)
        except connection.FinTSConnectionError as e:
            if "Bad status code" not in str(e):
                raise
            try:
                import base64
                r = self.session.post(self.url, data=base64.b64encode(msg.render_bytes()),
                                      headers={"Content-Type": "text/plain"}, timeout=30)
                text = r.text
                try:
                    roh = base64.b64decode(text.strip(), validate=True).decode("iso-8859-1")
                    if "HNHBK" in roh or "HIRMG" in roh:
                        text = roh
                except Exception:  # noqa: BLE001
                    pass
                text = " ".join(text.split())[:300]
            except Exception as e2:  # noqa: BLE001
                text = str(e2)[:200]
            log.warning("FinTS-Server antwortet mit Fehler: %s | %s", e, text)
            raise connection.FinTSConnectionError(f"{e}: {text}") from e

    connection.FinTSHTTPSConnection.send = send
    connection.FinTSHTTPSConnection._ausgaben_erweitert = True


def _need_tan_klasse():
    if ClientKlasse is not None and hasattr(ClientKlasse, "NeedTANResponse"):
        return ClientKlasse.NeedTANResponse
    from fints.client import NeedTANResponse
    return NeedTANResponse


# ---------------------------------------------------------------- Einstellungen

def produkt_id():
    # Beim Kopieren aus der E-Mail rutschen gern Leerzeichen oder Zeilenumbrueche hinein
    return "".join((db.einstellung("fints_produkt_id") or "").split()).upper()


def umbuchung_begriffe():
    roh = db.einstellung("umbuchung_begriffe")
    return json.loads(roh) if roh else STANDARD_UMBUCHUNG


def bank_laden(bank_id):
    b = db.q1("SELECT * FROM banken WHERE id=?", (bank_id,))
    if not b:
        raise KeyError("Bank nicht gefunden")
    b["konten"] = json.loads(b["konten"] or "[]")
    b["tan_verfahren_liste"] = json.loads(b["tan_verfahren_liste"] or "[]")
    return b


def api_aktiv(b):
    """Umsätze über die eigene Schnittstelle der Bank statt FinTS (nur comdirect)."""
    return b["vorlage"] == "comdirect" and bool(b.get("api_id") and b.get("api_secret"))


def abrufbar(b):
    return api_aktiv(b) or bool(produkt_id())


def bank_oeffentlich(b):
    """Ohne PIN und Client-Zustand, fuer die Web-App."""
    d = {k: v for k, v in b.items() if k not in ("pin", "zustand", "api_id", "api_secret")}
    d["api"] = api_aktiv(b)
    d["api_halt"] = comdirect.halt(b["id"]) if d["api"] else ""
    d["abrufbar"] = abrufbar(b)
    d["pin_gespeichert"] = bool(b.get("pin"))
    job = _jobs.get(b["id"])
    d["job"] = job.status() if job else None
    d["offen_nachholen"] = db.q1("SELECT COUNT(*) n FROM bank_nachholen WHERE bank_id=? AND status='offen'",
                                 (b["id"],))["n"]
    return d


def alle_banken():
    return [bank_oeffentlich(bank_laden(r["id"])) for r in db.q("SELECT id FROM banken ORDER BY id")]


def bank_anlegen(d):
    vorlage = VORLAGEN.get(d.get("vorlage") or "", {})
    name = (d.get("name") or vorlage.get("name") or "Bank").strip()
    blz = re.sub(r"\D", "", d.get("blz") or vorlage.get("blz") or "")
    url = (d.get("url") or vorlage.get("url") or "").strip()
    login = (d.get("login") or "").strip()
    if not (blz and url and login):
        raise ValueError("BLZ, Server-Adresse und Anmeldename sind noetig")
    konto = db.q1("SELECT id FROM konten WHERE name=?", (name,))
    konto_id = konto["id"] if konto else db.x("INSERT INTO konten(name, typ, icon) VALUES (?, 'auto_fints', '🏦')",
                                              (name,))[0]
    bid, _ = db.x(
        "INSERT INTO banken(name, vorlage, blz, url, login, kunden_id, pin, konto_id, import_ab, abruf_uhrzeit) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (name, d.get("vorlage") or "", blz, url, login, (d.get("kunden_id") or "").strip(),
         (d.get("pin") or "") if d.get("pin_speichern") else "", konto_id,
         d.get("import_ab") or date.today().isoformat(), d.get("abruf_uhrzeit") or ""))
    return bank_laden(bid)


def bank_aendern(bank_id, d):
    b = bank_laden(bank_id)
    felder = {}
    for k in ("name", "blz", "url", "login", "kunden_id", "tan_verfahren", "import_ab", "abruf_uhrzeit", "aktiv"):
        if k in d:
            felder[k] = d[k]
    if "konten" in d:
        aktiv = {k["schluessel"]: bool(k.get("aktiv")) for k in d["konten"]}
        for k in b["konten"]:
            if k["schluessel"] in aktiv:
                k["aktiv"] = aktiv[k["schluessel"]]
        felder["konten"] = json.dumps(b["konten"])
    if "pin" in d:
        felder["pin"] = d["pin"] or ""
    if "api_id" in d or "api_secret" in d:
        zugang = [re.sub(r"\s", "", str(d.get(k) or "")) for k in ("api_id", "api_secret")]
        if b["vorlage"] != "comdirect":
            raise ValueError("Diese Schnittstelle gibt es nur bei comdirect")
        if any(zugang) and not all(zugang):
            raise ValueError("Client-ID und Client-Secret gehören zusammen")
        felder.update(zip(("api_id", "api_secret"), zugang), meldung="")
    if {"api_id", "api_secret", "pin", "login"} & set(d) or d.get("api_freigeben"):
        comdirect.freigeben(bank_id)
        if d.get("api_freigeben"):
            felder["meldung"] = ""
    if "tan_verfahren" in felder and felder["tan_verfahren"] != b["tan_verfahren"]:
        felder["tan_medium"] = None
    neu = str(felder.get("abruf_uhrzeit") or "")
    if neu and neu != b["abruf_uhrzeit"] and neu <= datetime.now().strftime("%H:%M"):
        felder["letzter_auto_tag"] = date.today().isoformat()  # Uhrzeit heute schon vorbei: erst ab morgen, nicht sofort
    if "blz" in felder and felder["blz"] != b["blz"]:
        felder["zustand"] = None  # gespeicherte Bankparameter gehören zur alten BLZ
    if felder:
        db.x(f"UPDATE banken SET {', '.join(k + '=?' for k in felder)} WHERE id=?", (*felder.values(), bank_id))
    if "name" in felder and b["konto_id"]:
        db.x("UPDATE konten SET name=? WHERE id=?", (felder["name"], b["konto_id"]))
    return bank_laden(bank_id)


def bank_loeschen(bank_id):
    db.x("DELETE FROM bank_nachholen WHERE bank_id=? AND status='offen'", (bank_id,))
    db.x("DELETE FROM banken WHERE id=?", (bank_id,))
    kontostand.entfernen(bank_id)
    comdirect.freigeben(bank_id)
    db.x("DELETE FROM bank_ref_gleich WHERE ref LIKE ?", (f"bank{bank_id}:%",))
    db.setze_einstellung(f"saldo_tan_{bank_id}", None)
    db.setze_einstellung(f"fints_koennen_{bank_id}", None)


# ---------------------------------------------------------------- Job

class Abbruch(Exception):
    pass


class Job(threading.Thread):
    def __init__(self, bank_id, art, pin=None, von=None, bis=None, nur_einnahmen=False, auftrag=None):
        super().__init__(daemon=True)
        self.auftrag = auftrag  # nur bei art „ueberweisung“: geprüfter Auftrag aus ueberweisung.py mit „id“
        self.gesendet = False   # Auftrag ist an die Bank gegangen: ab hier kein zweiter Versuch
        self.bank_id, self.art, self.pin_einmal, self.von, self.bis = bank_id, art, pin, von, bis
        self.nur_einnahmen = bool(nur_einnahmen)
        self.zustand = "laeuft"
        self.meldung = "Verbinde mit der Bank …"
        self.tan_art = None
        self.tan_text = ""
        self.app = None  # App der Bank für den Knopf im Abruf-Fenster: Name und Nummer im App Store
        self.tan_bild = None
        self.freigabe_gefragt = False
        self.tan_nr = 0  # zählt die TAN-Abfragen: Die App unterscheidet so eine neue von der eben beantworteten
        self.ergebnis = {}
        self.gestartet = db.jetzt_iso()
        self.beendet = None
        self._tan_queue = queue.Queue()
        self._abbrechen = threading.Event()

    def status(self):
        return {"art": self.art, "zustand": self.zustand, "meldung": self.meldung, "tan_art": self.tan_art,
                "tan_text": self.tan_text, "tan_bild": self.tan_bild, "app": self.app, "tan_nr": self.tan_nr, "ergebnis": self.ergebnis,
                "gestartet": self.gestartet, "beendet": self.beendet}

    def tan_eingeben(self, tan):
        """Zustand sofort umstellen: Bis die Bank antwortet, vergehen Sekunden, in denen die App sonst erneut fragt."""
        if self.zustand != "tan_noetig" or self.tan_art != "code":
            return  # doppelt gesendet: darf nicht als Antwort auf eine spätere Abfrage liegen bleiben
        self.zustand, self.tan_art, self.tan_text, self.tan_bild = "laeuft", None, "", None
        self.meldung = "TAN gesendet, warte auf die Bank …"
        self._tan_queue.put(tan)

    def empfaenger_antwort(self, ja):
        """Antwort auf die Empfängerprüfung („Name passt nicht“): trotzdem überweisen oder nicht."""
        if self.zustand != "tan_noetig" or self.tan_art != "empfaenger":
            return
        self.zustand, self.tan_art, self.tan_text = "laeuft", None, ""
        self.meldung = "Auftrag wird an die Bank übergeben …" if ja else "Wird abgebrochen …"
        self._tan_queue.put("ja" if ja else None)

    def abbrechen(self):
        self._abbrechen.set()
        self._tan_queue.put(None)

    # ---- Freigaben
    def _freigabe(self, f, r):
        NeedTAN = _need_tan_klasse()
        vorher = self.meldung
        bank = bank_laden(self.bank_id)
        vorlage = VORLAGEN.get(bank["vorlage"] or "", {})
        app = vorlage.get("app", "Banking-App")
        self.app = {"name": app, "store": vorlage["store"]} if vorlage.get("store") else None
        while isinstance(r, NeedTAN):
            self.freigabe_gefragt = True
            if getattr(r, "decoupled", False):
                self.zustand, self.tan_art = "tan_noetig", "app"
                self.tan_text = _text(getattr(r, "challenge", "")) or f"Bitte in der {app} bestätigen."
                self.meldung = f"Warte auf Freigabe in der {app} …"
                frist = time.time() + TAN_WARTEZEIT
                while True:
                    if self._abbrechen.wait(3):
                        raise Abbruch("Abgebrochen")
                    r = f.send_tan(r, "")
                    if not (isinstance(r, NeedTAN) and getattr(r, "decoupled", False)):
                        break
                    if time.time() > frist:
                        raise Abbruch("Keine Freigabe innerhalb von 5 Minuten")
            else:
                self.tan_nr += 1
                self.tan_text = _text(getattr(r, "challenge", "")) or "Bitte TAN eingeben."
                if bank["vorlage"] == "comdirect" and not api_aktiv(bank):
                    self.tan_text += " Tipp: Der Abruf geht auch ohne Grafik, siehe Mehr → Konten & Banken → comdirect."
                matrix = getattr(r, "challenge_matrix", None)
                self.tan_bild = (f"data:{matrix[0]};base64,{base64.b64encode(matrix[1]).decode()}"
                                 if matrix else None)
                self.meldung = "Warte auf TAN-Eingabe …"
                self.tan_art, self.zustand = "code", "tan_noetig"  # zuletzt, wenn alles andere steht
                try:
                    tan = self._tan_queue.get(timeout=TAN_WARTEZEIT)
                except queue.Empty:
                    raise Abbruch("Keine TAN innerhalb von 5 Minuten")
                if tan is None:
                    raise Abbruch("Abgebrochen")
                r = f.send_tan(r, tan.strip())
        self.zustand, self.tan_art, self.tan_text, self.tan_bild = "laeuft", None, "", None
        self.meldung = vorher
        return r

    # ---- Ablauf
    def run(self):
        sammler = _Bankmeldungen()
        logging.getLogger("fints.client").addHandler(sammler)
        try:
            bank = bank_laden(self.bank_id)
            pin = self.pin_einmal or bank["pin"]
            if not pin:
                raise Abbruch("PIN fehlt")
            if self.art != "ueberweisung" and api_aktiv(bank):
                self._sitzung_api(bank, pin)
                self.zustand = "fertig"
                if self.art == "einrichten":
                    self.meldung = f"Verbunden, {len(bank_laden(self.bank_id)['konten'])} Konten gefunden"
                return
            if not produkt_id():
                raise Abbruch("FinTS-Produkt-ID fehlt (Mehr → Konten & Banken)")
            # Fehlersuche: python-fints schreibt die Nachrichten (PIN ausgeblendet) ins Add-on-Protokoll
            logging.getLogger("fints").setLevel(logging.DEBUG if db.einstellung("fints_protokoll") == "1" else logging.INFO)
            log.info("FinTS-Abruf %s: BLZ %s, URL %s, Anmeldename %s Zeichen, Produkt-ID %s Zeichen",
                     bank["name"], bank["blz"], bank["url"], len(bank["login"] or ""), len(produkt_id()))
            try:
                f = self._sitzung(bank, pin, sammler)
            except Exception as e:  # noqa: BLE001
                if self.gesendet or not self._noch_einmal(e, sammler):
                    raise
                log.warning("FinTS-Abruf %s: Verbindung abgebrochen, zweiter Versuch (%s)", bank["name"], str(e)[:200])
                self.meldung = "Verbindung abgebrochen, versuche es noch einmal …"
                sammler.http = ""
                if self._abbrechen.wait(WIEDERHOLEN_NACH):
                    raise Abbruch("Abgebrochen") from None
                f = self._sitzung(bank_laden(self.bank_id), pin, sammler)
            db.x("UPDATE banken SET zustand=?, meldung='' WHERE id=?", (f.deconstruct(including_private=True),
                                                                          self.bank_id))
            self.zustand = "fertig"
            if self.art == "einrichten":
                self.meldung = f"Verbunden, {len(bank_laden(self.bank_id)['konten'])} Konten gefunden"
        except (Abbruch, comdirect.Fehler) as e:
            self.zustand, self.meldung = "fehler", str(e)
        except Exception as e:  # noqa: BLE001
            log.exception("FinTS-Auftrag fehlgeschlagen")
            self.zustand, self.meldung = "fehler", sammler.erklaerung() or _fehlertext(e)
        finally:
            logging.getLogger("fints.client").removeHandler(sammler)
            self.tan_art, self.tan_bild = None, None
            if self.auftrag:
                self._auftrag_abschliessen()
            self.beendet = db.jetzt_iso()
            if not self.auftrag:  # eine abgelehnte Überweisung ist kein Fehler des Zugangs
                db.x("UPDATE banken SET meldung=? WHERE id=?",
                     (self.meldung if self.zustand == "fehler" else "", self.bank_id))

    def _auftrag_abschliessen(self):
        """Das Ergebnis aus _ueberweisen gilt, auch wenn danach noch etwas schiefging (z. B. beim Abmelden)."""
        if not self.ergebnis.get("status"):
            if self.gesendet:
                self.ergebnis = {"status": "unklar", "text": ueberweisung.UNKLAR}
            else:
                self.ergebnis = {"status": "abgebrochen", "text": f"Nichts überwiesen. {self.meldung}"}
        self.zustand = "fertig" if self.ergebnis["status"] == "ok" else "fehler"
        self.meldung = self.ergebnis["text"]
        ueberweisung.abschliessen(self.auftrag["id"], self.ergebnis["status"], self.meldung)
        log.info("Auftrag %s bei Bank %s: %s", self.auftrag["id"], self.bank_id, self.ergebnis["status"])  # nie Empfänger oder Betrag

    def _sitzung(self, bank, pin, sammler):
        """Eine Anmeldung bei der Bank mit allem, was der Auftrag braucht."""
        Klasse = _client_klasse()
        f = Klasse(bank["blz"], bank["login"], pin, bank["url"], customer_id=bank["kunden_id"] or None,
                   product_id=produkt_id(), from_data=bank["zustand"])
        _antworten_mitschreiben(f, sammler)
        self._verfahren_waehlen(f, bank)
        with f:
            if getattr(f, "init_tan_response", None):
                self._freigabe(f, f.init_tan_response)
            self._inhaber_merken(f, bank)
            if self.art == "einrichten" or not bank["konten"]:
                self.meldung = "Lade Kontenliste …"
                self._konten_speichern(self._freigabe(f, f.get_sepa_accounts()))
                bank = bank_laden(self.bank_id)
            bank = {**bank, "konten": [k for k in bank["konten"] if not k.get("nur_api")]}  # nur über die Schnittstelle bekannt
            if self.art == "ueberweisung":
                self._ueberweisen(f, bank)
                if self.ergebnis["status"] == "ok":
                    self._salden(f, bank)
            if self.art in ("abruf", "nachholen"):
                self._umsaetze(f, bank)
            if self.art == "umsaetze":
                self._alle_umsaetze(f, bank)
            if self.art == "abruf":
                self._abgewaehlte_umsaetze(f, bank)
            if self.art in ("abruf", "einrichten", "umsaetze"):
                self._salden(f, bank)
        return f

    def _sitzung_api(self, bank, pin):
        """Wie _sitzung, aber über die eigene Schnittstelle von comdirect: Freigabe per Mitteilung statt Grafik."""
        z = comdirect.Zugang(self.bank_id, bank["login"], pin, bank["api_id"], bank["api_secret"])

        def warten(stand):
            if stand == "frage":
                self.freigabe_gefragt = True
                self.app = {"name": VORLAGEN["comdirect"]["app"], "store": VORLAGEN["comdirect"]["store"]}
                self.tan_text = "Bitte in der photoTAN-App freigeben (Mitteilung antippen), danach hierher zurückkehren."
                self.meldung = "Warte auf Freigabe in der photoTAN-App …"
                self.tan_art, self.zustand = "app", "tan_noetig"
            elif stand == "warte":
                if self._abbrechen.wait(comdirect.ABFRAGE_TAKT):
                    raise Abbruch("Abgebrochen")
            else:
                self.zustand, self.tan_art, self.tan_text, self.meldung = "laeuft", None, "", "Freigegeben, lade Konten …"
        try:
            z.anmelden(warten, von_hand=bool(self.pin_einmal))
            if self.art == "einrichten" or not bank["konten"]:
                self._konten_ergaenzen(z)
                bank = bank_laden(self.bank_id)
            fehlt = [k["name"] for k in bank["konten"] if k.get("aktiv") and not z.finden(k)]
            if fehlt:
                log.warning("comdirect-Schnittstelle: %d ausgewählte Konten nicht enthalten", len(fehlt))
            bank = {**bank, "konten": [k for k in bank["konten"] if z.finden(k)]}
            if self.art in ("abruf", "nachholen"):
                self._umsaetze(z, bank)
                self.ergebnis["ohne"] = fehlt
            if self.art == "umsaetze":
                self._alle_umsaetze(z, bank)
            if self.art == "abruf":
                self._abgewaehlte_umsaetze(z, bank)
            if self.art in ("abruf", "einrichten", "umsaetze"):
                self._salden(z, bank)
        finally:
            z.schliessen()

    def _konten_ergaenzen(self, z):
        """Bekannte Konten bleiben, wie sie sind (FinTS braucht ihre Angaben zum Überweisen); neue kommen dazu, abgewählt,
        außer beim ersten Einrichten."""
        konten = bank_laden(self.bank_id)["konten"]
        erstes_mal, bekannt = not konten, [z.finden(k) for k in konten]
        for a in z.konten():
            if a in bekannt:
                continue
            nummer = a["nummer"] or a["iban"][12:22]
            konten.append({"schluessel": a["iban"] or f"api:{a['id']}", "iban": a["iban"] or None, "bic": None, "accountnumber": nummer,
                           "subaccount": a["art"] or None, "blz": a["iban"][4:12], "nur_api": True, "aktiv": erstes_mal,
                           "name": _konto_name(SEPA(a["iban"], None, nummer, a["art"], ""))})
        db.x("UPDATE banken SET konten=? WHERE id=?", (json.dumps(konten), self.bank_id))

    def _ueberweisen(self, f, bank):
        """Auftrag einreichen und jeden Ausgang als self.ergebnis festhalten (status, text). Nach dem Absenden wird nichts
        weitergereicht: Ein Fehler beim Warten oder Abmelden darf nie wie „nicht ausgeführt“ aussehen, wenn das nicht sicher ist."""
        a = self.auftrag
        konto = next((k for k in bank["konten"] if k["schluessel"] == a["von"]), None)
        if not konto:
            raise Abbruch("Das Konto gibt es bei dieser Bank nicht mehr")
        kann = ueberweisung.koennen(self.bank_id).get(a["von"]) or {}
        if a["echtzeit"] and kann.get("echtzeit") is False:  # erst durch diese Anmeldung bekannt
            raise Abbruch(ueberweisung.KEINE_ECHTZEIT + ". Es wurde nichts gesendet.")
        inhaber = kann.get("inhaber") or umbuchung.inhaber() or [a["name"]]
        self.meldung = "Auftrag wird an die Bank übergeben …"
        if self._abbrechen.is_set():
            raise Abbruch("Abgebrochen")
        try:
            z = fints_zahlung.Einreichung(f, _sepa(konto), a, ueberweisung.sepa_text(ueberweisung.lesbarer_name(inhaber[0])),
                                          ueberweisung.auftragsart(a, kann))
        except fints_zahlung.NichtMoeglich as e:
            raise Abbruch(str(e)) from None
        in_der_app = False
        try:
            self.gesendet = True
            z.start()
            if z.frage:
                in_der_app = bool(getattr(z.offen, "decoupled", False))
                self._empfaenger_fragen(z.frage, a)
                z.bestaetigen()
            if z.tan:
                in_der_app = bool(getattr(z.tan, "decoupled", False))
                self._freigabe(f, z.tan)
            status, text = z.ergebnis()
        except Abbruch as e:
            status, text = "abgebrochen", f"{e}. Der Auftrag wurde nicht freigegeben."
            if in_der_app:  # die Anfrage kann in der Banking-App noch offen sein
                status, text = "unklar", (f"{e}. Falls die Anfrage in der App der Bank noch offen ist, lehne sie dort ab. "
                                          "Sieh dort nach, bevor du es noch einmal versuchst.")
        except Exception as e:  # noqa: BLE001
            # Nur die Art des Fehlers protokollieren: Der Text der Bibliothek enthält die ganze Nachricht samt Empfänger
            log.warning("Auftrag %s nach dem Absenden gescheitert: %s", a["id"], e.__class__.__name__)
            status, text = z.nach_fehler()
        if status == "unklar" and "Sieh dort nach" not in text:
            text += ueberweisung.UNKLAR
        self.zustand, self.tan_art, self.tan_text, self.tan_bild = "laeuft", None, "", None
        self.ergebnis = {"status": status, "text": text}
        self.meldung = text

    def _empfaenger_fragen(self, frage, a):
        """Empfängerprüfung (Verification of Payee): Passt der Name nicht genau, entscheidet der Nutzer."""
        aehnlich = _text(frage["name"])
        if frage["ergebnis"] == "RVMC":
            text = f"Der Name stimmt nicht ganz. Das Konto gehört laut Empfängerbank: {aehnlich or 'jemandem mit ähnlichem Namen'}. Du hast „{a['name']}“ angegeben."
        elif frage["ergebnis"] == "RVNM":
            text = f"Der Name passt nicht zur IBAN: Das Konto gehört laut Empfängerbank nicht „{a['name']}“. Das kann ein Tippfehler oder Betrug sein."
        else:
            grund = _text(frage["grund"]).rstrip(".")
            text = "Die Empfängerbank konnte den Namen nicht prüfen" + (f" ({grund})." if grund else ".")
        self.tan_text = text + " Wenn du trotzdem überweist, geht das Geld an diese IBAN, auch wenn sie jemand anderem gehört."
        self.meldung = "Warte auf deine Entscheidung …"
        self.tan_art, self.zustand = "empfaenger", "tan_noetig"
        try:
            antwort = self._tan_queue.get(timeout=TAN_WARTEZEIT)
        except queue.Empty:
            antwort = None
        if antwort != "ja":
            raise Abbruch("Abgebrochen")

    def _inhaber_merken(self, f, bank=None):
        """Namen der Kontoinhaber stehen schon in der Antwort auf die Anmeldung, es wird nichts zusätzlich abgefragt."""
        try:
            umbuchung.inhaber_merken([n for a in f.get_information()["accounts"] for n in a.get("owner_name") or []])
        except Exception as e:  # noqa: BLE001
            log.info("Kontoinhaber nicht lesbar: %s", e.__class__.__name__)
        try:
            if bank:
                ueberweisung.koennen_merken(self.bank_id, f, bank["konten"])
        except Exception as e:  # noqa: BLE001
            log.info("Angaben zu Überweisungen nicht lesbar: %s", e.__class__.__name__)

    def _noch_einmal(self, e, sammler):
        """Genau ein zweiter Versuch, nur bei Netzfehlern oder Störung der Bank (HTTP 5xx). Nie nach einer Ablehnung (9xxx, gesperrt),
        damit nichts gesperrt wird, und nie nach einer Freigabe oder TAN, sonst wäre gleich die nächste fällig."""
        if e.__class__.__name__ != "FinTSConnectionError" or self.freigabe_gefragt or self.ergebnis:
            return False
        if any(c.startswith("9") or c == "3938" for c, _ in sammler.codes):
            return False
        status = re.search(r"Bad status code (\d+)", str(e))
        return not status or status[1].startswith("5")

    def _verfahren_waehlen(self, f, bank):
        if bank["tan_verfahren"] and not f.get_current_tan_mechanism():
            f.set_tan_mechanism(bank["tan_verfahren"])
        if not f.get_current_tan_mechanism() or not bank["tan_verfahren_liste"]:
            self.meldung = "Frage TAN-Verfahren ab …"
            f.fetch_tan_mechanisms()
            liste = [{"code": code, "name": str(getattr(p, "name", code))}
                     for code, p in f.get_tan_mechanisms().items() if code != "999"]
            wahl = bank["tan_verfahren"] if any(v["code"] == bank["tan_verfahren"] for v in liste) else None
            if not wahl and liste:
                bevorzugt = [v for v in liste if re.search(r"app|push|decoupled|securego|best", v["name"], re.I)]
                wahl = (bevorzugt or liste)[0]["code"]
            if wahl:
                f.set_tan_mechanism(wahl)
            db.x("UPDATE banken SET tan_verfahren=?, tan_verfahren_liste=? WHERE id=?",
                 (wahl or "", json.dumps(liste), self.bank_id))
        if bank.get("tan_medium") is not None:
            f.selected_tan_medium = bank["tan_medium"]
        elif f.get_current_tan_mechanism() not in (None, "999") and f.is_tan_media_required():
            medien = f.get_tan_media()[1]
            if medien:
                f.set_tan_medium(medien[0])
            else:
                f.selected_tan_medium = ""
            db.x("UPDATE banken SET tan_medium=? WHERE id=?", (f.selected_tan_medium, self.bank_id))

    def _konten_speichern(self, konten):
        bank = bank_laden(self.bank_id)
        alt = {k["schluessel"]: k for k in bank["konten"]}
        neu = []
        for a in konten or []:
            schluessel = a.iban or f"{a.blz}:{a.accountnumber}:{a.subaccount or ''}"
            neu.append({
                "schluessel": schluessel, "iban": a.iban, "bic": a.bic, "accountnumber": a.accountnumber,
                "subaccount": a.subaccount, "blz": a.blz,
                "name": _konto_name(a),
                "aktiv": alt.get(schluessel, {}).get("aktiv", True),
            })
        db.x("UPDATE banken SET konten=? WHERE id=?", (json.dumps(neu), self.bank_id))

    def _salden(self, f, bank):
        """Kontostände in derselben Sitzung mitnehmen. Fehler hier dürfen den Umsatzabruf nicht scheitern lassen.
        Verlangt die Bank dafür eine Freigabe, wird nicht weiter gefragt (sonst käme sie bei jedem Abruf)."""
        merker = f"saldo_tan_{self.bank_id}"
        if self.art == "einrichten":
            db.setze_einstellung(merker, None)  # neu verbunden: noch einmal versuchen
        if (db.einstellung(merker) and not isinstance(f, comdirect.Zugang)) or not hasattr(f, "get_balance"):
            return
        fertig, self.meldung = self.meldung, "Lade Kontostände …"
        try:
            for k in bank["konten"]:
                saldo = f.get_balance(_sepa(k))
                if isinstance(saldo, _need_tan_klasse()):
                    db.setze_einstellung(merker, "1")
                    log.info("Kontostand %s: Bank verlangt eine Freigabe, wird nicht mehr abgefragt", bank["name"])
                    break
                if not kontostand.bank_merken(self.bank_id, k, saldo):
                    log.info("Kontostand %s: keine Angabe von der Bank für %s", bank["name"], k["name"])
        except Exception as e:  # noqa: BLE001
            log.warning("Kontostand %s nicht abrufbar: %s", bank["name"], str(e)[:200] or e.__class__.__name__)
        finally:
            self.meldung = fertig

    def _alle_umsaetze(self, f, bank):
        """Alles, was die Bank noch hergibt, für die Umsatzliste unter Kontostand – alle Konten in einer Anmeldung.
        Legt keine Einträge an. Ein Konto ohne Umsatzabruf (z. B. Depot) hält die anderen nicht auf."""
        von = date.today() - timedelta(days=_speicherzeitraum(f))
        gelesen = neu = 0
        fehler = []
        for i, k in enumerate(bank["konten"], 1):
            self.meldung = f"Lade alle Umsätze {k['name']} ({i}/{len(bank['konten'])}) …"
            try:
                roh = [u for t in self._freigabe(f, f.get_transactions(_sepa(k), von, date.today())) or [] if (u := _umsatz(t, k))]
            except Abbruch:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("Umsätze %s, Konto %s nicht abrufbar: %s", bank["name"], k["name"], str(e)[:200])
                fehler.append((k["name"], e))
                continue
            finally:
                self.zustand, self.tan_art = "laeuft", None
            _referenzen(bank, roh)
            gelesen += len(roh)
            neu += kontostand.bank_umsaetze(self.bank_id, roh)
        if fehler and len(fehler) == len(bank["konten"]):
            raise fehler[-1][1]
        self.ergebnis = {"gelesen": gelesen, "neue_umsaetze": neu, "ohne": [n for n, _ in fehler]}
        self.meldung = _ergebnis_text(self.art, self.ergebnis)

    def _abgewaehlte_umsaetze(self, f, bank):
        """Konten, deren Umsätze nicht übernommen werden, in der Umsatzliste aktuell halten – aber nur, wenn sie dort schon
        einmal geholt wurden, und ohne auf Freigaben zu warten."""
        fertig = self.meldung
        try:
            for k in bank["konten"]:
                if k.get("aktiv") or not kontostand.hat_umsaetze(self.bank_id, k["schluessel"]):
                    continue
                self.meldung = f"Lade Umsätze {k['name']} …"
                erg = f.get_transactions(_sepa(k), date.today() - timedelta(days=30), date.today())
                if isinstance(erg, _need_tan_klasse()):
                    break
                roh = [u for t in erg or [] if (u := _umsatz(t, k))]
                _referenzen(bank, roh)
                kontostand.bank_umsaetze(self.bank_id, roh)
        except Exception as e:  # noqa: BLE001
            log.warning("Umsätze abgewählter Konten von %s nicht abrufbar: %s", bank["name"], str(e)[:200])
        finally:
            self.meldung = fertig

    def _umsaetze(self, f, bank):
        konten = [k for k in bank["konten"] if k.get("aktiv")]
        if not konten:
            raise Abbruch("Kein Konto ausgewählt")
        heute = date.today()
        if self.art == "nachholen":
            von = date.fromisoformat(self.von[:10])
            bis = date.fromisoformat((self.bis or heute.isoformat())[:10])
        else:
            von = date.fromisoformat((bank["import_ab"] or heute.isoformat())[:10])
            letzter = db.q1("SELECT MAX(datum) d FROM eintraege WHERE quelle='bank' AND konto_id=?",
                            (bank["konto_id"],))["d"]
            if letzter:
                von = max(von, date.fromisoformat(letzter[:10]) - timedelta(days=10))
            bis = heute
        roh = []
        for i, k in enumerate(konten, 1):
            self.meldung = f"Lade Umsätze {k['name']} ({i}/{len(konten)}) …"
            erg = self._freigabe(f, f.get_transactions(_sepa(k), von, bis))
            for t in erg or []:
                u = _umsatz(t, k)
                if u:
                    roh.append(u)
        self.meldung = f"Verarbeite {len(roh)} Umsätze …"
        if self.art == "nachholen":
            self.ergebnis = _nachholen_speichern(bank, roh, self, self.nur_einnahmen)
        else:
            self.ergebnis = _laufend_speichern(bank, roh, von)
            db.x("UPDATE banken SET letzter_abruf=? WHERE id=?", (db.jetzt_iso(), self.bank_id))
        kontostand.bank_umsaetze(self.bank_id, [u for u in roh if u.get("ref")])
        if self.art == "abruf":
            if nach_abruf:
                try:
                    nach_abruf(self.ergebnis.get("ids", []))
                except Exception:  # noqa: BLE001
                    log.exception("Rueckruf nach Bankabruf")
        self.meldung = _ergebnis_text(self.art, self.ergebnis)


SEPA = namedtuple("SEPAAccount", "iban bic accountnumber subaccount blz")


def _sepa(k):
    return SEPA(k["iban"], k["bic"], k["accountnumber"], k["subaccount"], k["blz"])


def _speicherzeitraum(f):
    """Wie viele Tage die Bank Umsätze vorhält, laut ihren Parametern (HIKAZS bzw. HICAZS); sonst ein Jahr."""
    if getattr(f, "speicher_tage", None):
        return f.speicher_tage
    tage = []
    try:
        for s in f.bpd.find_segments("HIKAZS"):  # kennt python-fints nicht, daher der rohe letzte Block „Tage:J:N“
            block = (getattr(s, "_additional_data", None) or [None])[-1]
            if isinstance(block, list) and str(block[0]).isdigit():
                tage.append(int(block[0]))
        for s in [] if tage else f.bpd.find_segments("HICAZS"):
            tage.append(int(s.parameter.storage_duration))
    except Exception:  # noqa: BLE001
        log.debug("Speicherzeitraum nicht lesbar", exc_info=True)
    return min(max(tage), 3650) if tage and max(tage) > 0 else 365


def ueberweisung_starten(d):
    """Auftrag aus der App: prüfen, einmalig anlegen, bei der Bank einreichen."""
    auftrag = ueberweisung.pruefen(d)
    bank = bank_laden(auftrag["bank_id"])
    pin = d.get("pin") or bank["pin"]
    if not pin:
        raise ValueError("PIN fehlt")
    if not produkt_id():
        raise ValueError("Zuerst die FinTS-Produkt-ID eintragen")
    with _jobs_lock:
        alt = _jobs.get(bank["id"])
        if alt and alt.auftrag and alt.auftrag["kennung"] == auftrag["kennung"]:
            return alt  # doppelter Tipp oder Zeitüberschreitung in der App
        if alt and alt.is_alive():
            raise ValueError(f"Bei {bank['name']} läuft gerade ein Abruf. Bitte kurz warten und noch einmal tippen.")
        nr = ueberweisung.anlegen(auftrag)
        if nr is None:
            raise ValueError("Diesen Auftrag gibt es schon – sieh unter „Letzte Aufträge“ nach")
        job = Job(bank["id"], "ueberweisung", pin, auftrag={**auftrag, "id": nr})
        _jobs[bank["id"]] = job
        job.start()
        return job


def job_starten(bank_id, art, pin=None, von=None, bis=None, nur_einnahmen=False):
    with _jobs_lock:
        alt = _jobs.get(bank_id)
        if alt and alt.is_alive():
            return alt
        job = Job(bank_id, art, pin, von, bis, nur_einnahmen)
        _jobs[bank_id] = job
        job.start()
        return job


def job(bank_id):
    return _jobs.get(bank_id)


# ---------------------------------------------------------------- Umsaetze

def _text(s):
    return re.sub(r"<[^>]+>", " ", str(s or "")).replace("&nbsp;", " ").strip()


def _lesbar(unterkonto):
    """comdirect liefert als Unterkonto „Girokonto“, die DKB eine lange interne Kennung (Base64) – die nicht anzeigen."""
    u = (unterkonto or "").strip()
    kennung = "=" in u or len(u) > 40 or any(
        len(w) > 15 and re.search(r"\d", w) and re.search(r"[A-Za-z]", w) for w in u.split())
    return "" if kennung else u


def _konto_name(a):
    unter = _lesbar(a.subaccount)
    if a.iban:
        return f"{a.iban[:4]} … {a.iban[-4:]}" + (f" ({unter})" if unter else "")
    return f"Konto {a.accountnumber}" + (f"/{unter}" if unter else "")


def _namen_auffrischen():
    """Bis 1.60.0 standen interne Kennungen im gespeicherten Kontonamen."""
    for b in db.q("SELECT id, konten FROM banken"):
        konten = json.loads(b["konten"] or "[]")
        neu = [{**k, "name": _konto_name(_sepa(k))} if k.get("subaccount") else k for k in konten]
        if neu != konten:
            db.x("UPDATE banken SET konten=? WHERE id=?", (json.dumps(neu), b["id"]))


BANK_CODES = {
    "9078": "Die Bank kennt die Produkt-ID nicht (noch nicht freigeschaltet oder falsch eingetragen)",
    "9010": "Die Bank lehnt die Anfrage ab",
    "9931": "Anmeldename oder PIN falsch",
    "9942": "PIN falsch",
    "9910": "Anmeldung abgelehnt",
    "9930": "Anmeldename unbekannt",
    "3938": "Zugang gesperrt",
    "9800": "Die Bank hat den Dialog abgebrochen",
    "9340": "PIN falsch – oder Folge einer falschen Bankleitzahl, siehe 9210",
    "9210": "Bankleitzahl passt nicht zu deinem Zugang – trage unter Einstellungen die BLZ aus deiner IBAN ein (Stellen 5–12)",
    "9050": "Die Nachricht enthält Fehler",
    "9075": "Starke Kundenauthentifizierung nötig – Freigabe in der Banking-App",
    "9120": "Die Bank lehnt die Nachricht ab",
}


class _Bankmeldungen(logging.Handler):
    """Sammelt die Antwortcodes der Bank (python-fints loggt sie als 'Dialog response: ...').
    Beim Dialogaufbau loggt python-fints sie nicht; dafür schreibt _antworten_mitschreiben mit."""

    def __init__(self):
        super().__init__(level=logging.INFO)
        self.codes = []
        self.http = ""  # Text einer HTTP-Fehlerantwort (z. B. 400), den python-fints verwirft

    def emit(self, record):
        code = getattr(record, "fints_response_code", None)
        if code and code[0] in "39":
            self.codes.append((code, getattr(record, "fints_response_text", "") or ""))

    def erklaerung(self):
        """Nur was wirklich ein Fehler ist: 9xxx und gesperrter Zugang (3938). Andere 3xxx sind Hinweise, die auch bei einem
        geglückten Abruf kommen (z. B. 3060, 3076, 3920) – sie würden den wahren Grund verdecken."""
        fehler = [(c, t) for c, t in self.codes if c.startswith("9") or c == "3938"]
        if not fehler:
            if self.http.startswith("HTTP 5"):
                return f"Die Bank hat gerade eine Störung, bitte später noch einmal ({self.http[:120]})"
            return f"Bank lehnt die Anfrage ab: {self.http}" if self.http else ""
        teile = []
        for c, t in fehler[:4]:
            hinweis = BANK_CODES.get(c)
            teile.append(f"{c} {t}".strip() + (f" ({hinweis})" if hinweis else ""))
        return "Bank meldet: " + "; ".join(dict.fromkeys(teile))


def _antworten_mitschreiben(f, sammler):
    """Jede Antwort der Bank festhalten – auch beim Dialogaufbau, wo python-fints jeden 9xxx-Code als
    „PIN falsch?“ meldet (auch z. B. 9078 Produkt-ID unbekannt) – und den Text von HTTP-Fehlerantworten."""
    alt = getattr(f, "_process_response", None)
    if alt is not None:
        def mitschreiben(dialog, segment, response, _alt=alt):
            code = str(getattr(response, "code", "") or "")
            if code[:1] in "39" and code:
                eintrag = (code, str(getattr(response, "text", "") or ""))
                if eintrag not in sammler.codes:
                    sammler.codes.append(eintrag)
            return _alt(dialog, segment, response)
        f._process_response = mitschreiben
    sitzung = getattr(getattr(f, "connection", None), "session", None)
    if sitzung is not None and hasattr(sitzung, "hooks"):
        # python-fints wartet sonst unbegrenzt auf eine Antwort
        sitzung.request = functools.partial(sitzung.request, timeout=(15, 90))
        def http_fehler(r, *a, **kw):
            if not 200 <= r.status_code < 300:
                text = " ".join((r.text or "").split())[:300]
                sammler.http = f"HTTP {r.status_code}" + (f" – {text}" if text else " ohne Begründung")
        sitzung.hooks.setdefault("response", []).append(http_fehler)


def _fehlertext(e):
    t = str(e) or e.__class__.__name__
    name = e.__class__.__name__
    if "PIN" in name or "9910" in t or "9931" in t or "9942" in t:
        return "Anmeldung abgelehnt - Anmeldename oder PIN prüfen"
    if "Bad status code" in t:
        if re.search(r"Bad status code 5", t):
            return f"Die Bank hat gerade eine Störung, bitte später noch einmal ({t[:120]})"
        return f"Bank lehnt die Anfrage ab ({t[:350]})"
    if "Read timed out" in t or "ConnectTimeout" in t:
        return "Die Bank hat nicht rechtzeitig geantwortet, bitte später noch einmal"
    if "Connection" in name or "Max retries" in t or "Name or service" in t:
        return f"Bank nicht erreichbar ({t[:150]})"
    if "9078" in t or "Produkt" in t or "product" in t.lower():
        return f"Bank lehnt die Produkt-ID ab - ist die Registrierung schon freigeschaltet? ({t[:150]})"
    return f"Der Abruf ist abgebrochen: {t[:260]}"


def _feld(d, *namen):
    for n in namen:
        v = d.get(n)
        if v not in (None, ""):
            return v
    return None


def _umsatz(t, konto):
    d = t.data if hasattr(t, "data") else t
    menge = d.get("amount")
    wert = getattr(menge, "amount", menge)
    if wert is None:
        return None
    wert = float(wert)
    if wert == 0:
        return None
    wae = getattr(menge, "currency", None) or d.get("currency") or "EUR"
    tag = _feld(d, "date", "entry_date", "booking_date", "valuta_date")
    if hasattr(tag, "isoformat"):
        tag = tag.isoformat()
    tag = str(tag)[:10]
    zweck = " ".join(str(x) for x in [d.get("purpose"), d.get("additional_purpose")] if x).strip()
    gegen = (_feld(d, "applicant_name", "recipient_name", "creditor_name", "debtor_name") or "").strip()
    iban, name = umbuchung.iban_trennen(gegen)
    return {
        "konto": konto["schluessel"], "datum": tag, "betrag_konto": wert, "waehrung": wae,
        "gegenpartei": name, "gegen_roh": gegen, "zweck": re.sub(r"\s+", " ", zweck)[:300],
        "buchungstext": (d.get("posting_text") or "").strip(),
        "iban_gegen": (d.get("applicant_iban") or d.get("gvc_applicant_iban") or iban).replace(" ", "").upper(),
        **({"api_ref": d["api_ref"]} if d.get("api_ref") else {}),
    }


def _referenzen(bank, umsaetze, praefix="bank"):
    """praefix „datei“ für CSV-Importe: so lassen sich Datei- und Bankabruf-Einträge desselben Kontos unterscheiden."""
    zaehler = {}
    for u in umsaetze:  # gegen_roh: Text der Bank samt IBAN, damit die Kennung schon übernommener Umsätze gleich bleibt
        api = u.get("api_ref")  # Schnittstelle der Bank: deren eigene Kennung, falls sie eine nennt
        teile = (("api", u["konto"], api) if api and api != "ohne" else
                 (bank["id"], u["konto"], u["datum"], f"{u['betrag_konto']:.2f}", u.get("gegen_roh", u["gegenpartei"]), u["zweck"]))
        basis = "|".join(str(x) for x in teile)
        zaehler[basis] = zaehler.get(basis, 0) + 1
        u["ref"] = f"{praefix}{bank['id']}:{'api-' if api else ''}" + hashlib.sha1(f"{basis}|{zaehler[basis]}".encode()).hexdigest()[:20]
    if praefix == "bank" and bank.get("vorlage") == "comdirect":
        _weg_gewechselt(bank, umsaetze)


def _weg_gewechselt(bank, umsaetze):
    """FinTS und die Schnittstelle der Bank geben derselben Buchung verschiedene Kennungen. Kam sie schon auf dem anderen Weg,
    gilt deren Kennung weiter: So bleiben Eintrag, Durchsicht und „gelöscht“ erhalten und nichts kommt doppelt. Die Zuordnung wird
    gemerkt (bank_ref_gleich), damit sie bei jedem Abruf gleich ausfällt."""
    eigene, fremde = f"bank{bank['id']}:", f"bank{bank['id']}:api-"
    ist_api = lambda ref: ref.startswith(fremde)  # noqa: E731
    if not umsaetze or not (any(u.get("api_ref") for u in umsaetze) or
                            db.q1("SELECT 1 FROM kontoumsaetze WHERE ref LIKE ? LIMIT 1", (fremde + "%",))):
        return
    gemerkt = {r["ref"]: r["gilt"] for r in db.q("SELECT ref, gilt FROM bank_ref_gleich WHERE ref LIKE ?", (eigene + "%",))}
    vergeben, offen = set(gemerkt.values()), []
    for u in umsaetze:
        if u["ref"] in gemerkt:
            u["ref"] = gemerkt[u["ref"]]
        elif any(db.q1(f"SELECT 1 FROM {t} WHERE {s}=?", (u["ref"],)) for t, s in
                 (("kontoumsaetze", "ref"), ("eintraege", "quelle_ref"), ("bank_nachholen", "ref"))) or db.einstellung(f"geloescht:{u['ref']}"):
            vergeben.add(u["ref"])
        else:
            offen.append(u)
    if not offen:
        return
    von = (date.fromisoformat(min(u["datum"] for u in offen)) - timedelta(days=6)).isoformat()
    # Alles, was der andere Weg gebracht hat: Umsatzliste, dazu ältere Einträge und Durchsicht (dort Betrag aus Sicht der Ausgabe)
    da = {r["ref"]: r for r in db.q(
        "SELECT ref, substr(datum,1,10) datum, betrag, name || ' ' || zweck text, schluessel FROM kontoumsaetze WHERE ref LIKE ? AND datum>=? "
        "UNION ALL SELECT quelle_ref, substr(datum,1,10), -betrag, COALESCE(haendler_roh,'') || ' ' || COALESCE(notiz,''), NULL FROM eintraege "
        "WHERE quelle_ref LIKE ? AND datum>=? AND quelle_ref NOT IN (SELECT ref FROM kontoumsaetze) "
        "UNION ALL SELECT ref, datum, -betrag, COALESCE(gegenpartei,'') || ' ' || COALESCE(zweck,''), NULL FROM bank_nachholen "
        "WHERE ref LIKE ? AND datum>=? AND ref NOT IN (SELECT ref FROM kontoumsaetze) AND ref NOT IN (SELECT quelle_ref FROM eintraege WHERE quelle_ref IS NOT NULL)",
        (eigene + "%", von) * 3)}
    neu = []

    def suchen(u, tage, text_muss):
        worte = _woerter(f"{u['gegenpartei']} {u['zweck']}")
        treffer = []
        for r in da.values():
            if r["ref"] in vergeben or ist_api(r["ref"]) == ist_api(u["ref"]) or abs(r["betrag"] - u["betrag_konto"]) > 0.004 or \
                    (r["schluessel"] and r["schluessel"] != f"bank{bank['id']}:{u['konto']}"):
                continue
            abstand = abs((date.fromisoformat(r["datum"]) - date.fromisoformat(u["datum"])).days)
            gemeinsam = len(worte & _woerter(r["text"]))
            if abstand <= tage and (gemeinsam or not text_muss):
                treffer.append((-gemeinsam, abstand, r["ref"]))
        return min(treffer)[2] if treffer else None

    # erst sicher (gleicher Tag und ähnlicher Text), dann gleicher Tag, zuletzt wenige Tage daneben mit ähnlichem Text
    for tage, text_muss in ((0, True), (0, False), (5, True)):
        for u in list(offen):
            alt = suchen(u, tage, text_muss)
            if alt:
                neu.append((u["ref"], alt))
                vergeben.add(alt)
                u["ref"] = alt
                offen.remove(u)
    for ref, gilt in neu:
        db.x("INSERT OR REPLACE INTO bank_ref_gleich(ref, gilt) VALUES (?,?)", (ref, gilt))
    if neu:
        log.info("Bank %s: %d Umsätze schon vom anderen Weg bekannt", bank["id"], len(neu))


def _eigene_ibans():
    ibans = set()
    for b in db.q("SELECT konten FROM banken"):
        for k in json.loads(b["konten"] or "[]"):
            if k.get("iban"):
                ibans.add(k["iban"].upper())
    return ibans | ueberweisung.eigene_ibans()


# Allgemeine Buchungstexte, die nichts über eigene Konten aussagen (comdirect schreibt bei jeder
# Überweisung „Übertrag / Überweisung“) – sonst trifft der Begriff „übertrag“ jede Überweisung.
ALLGEMEINE_BUCHUNGSTEXTE = re.compile(r"(?:ue|ü)bertrag\s*/\s*(?:ue|ü)berweisung|(?:ue|ü)berweisung\s*/\s*(?:ue|ü)bertrag", re.I)


def _art(u, eigene, begriffe):
    text = ALLGEMEINE_BUCHUNGSTEXTE.sub(" ", f"{u['gegenpartei']} {u['zweck']} {u['buchungstext']}").lower()
    if u["iban_gegen"] and u["iban_gegen"] in eigene:
        return "umbuchung"
    # Erkannte Einnahmen (Gehalt, Kindergeld …) vor den Umbuchungs-Begriffen prüfen: sonst fällt z. B. ein
    # Gehalt mit dem eigenen Namen im Verwendungszweck unter „Umbuchung“
    if u["betrag_konto"] > 0 and kategorisierung.einnahmen_erfassen() and \
            kategorisierung.einnahme_kategorie(u["gegenpartei"], u["zweck"], u["buchungstext"]):
        return "einnahme"
    if any(b and b in text for b in begriffe):
        return "umbuchung"
    if u["betrag_konto"] < 0 and any(umbuchung.ist_eigenes_konto(n) for n in {u["gegenpartei"], kategorisierung.paypal_ziel(u["gegenpartei"], u["zweck"])}):
        return "umbuchung"
    if u["betrag_konto"] < 0 and kategorisierung.bargeld_ignorieren() and \
            kategorisierung.ist_bargeldabhebung("", u["buchungstext"], u["zweck"], u["gegenpartei"]):
        return "umbuchung"  # Abhebung: Geld wandert nur ins Portemonnaie
    if u["betrag_konto"] > 0:
        # Einnahmen (Gehalt, Kindergeld …) nur, wenn eine Einnahme-Kategorie sie erkennt; sonst Gutschrift = auslassen
        if kategorisierung.einnahmen_erfassen() and \
                kategorisierung.einnahme_kategorie(u["gegenpartei"], u["zweck"], u["buchungstext"]):
            return "einnahme"
        return "gutschrift"
    return "ausgabe"


# Zahlungsdienste, die erst Tage oder Wochen nach dem Kauf abbuchen: von Hand erfasster Kauf und Abbuchung liegen
# weiter auseinander – beim Datei-Import großzügiger nach Duplikaten suchen
SPAETE_ABBUCHUNG = re.compile(r"paypal|klarna|amazon|amzn|ratepay|riverty|afterpay|apple\.com", re.I)
DUPLIKAT_TAGE_SPAET = 14


def _andere_quelle(aus_datei):
    """Bank-Einträge desselben Kontos, die aus der jeweils anderen Quelle stammen (Datei ↔ Bankabruf) – dieselbe
    Buchung hat dort eine andere Referenz. Platzhalter: Konto-ID der Bank."""
    return "(quelle = 'bank' AND konto_id = ?" + ("" if aus_datei else " AND quelle_ref LIKE 'datei%'") + ")"


def _duplikat(betrag, datum, ausschliessen_ref=None, tage=DUPLIKAT_TAGE, bank_konto=None, aus_datei=False,
              ausser=()):
    """Vorhandener Eintrag mit gleichem Betrag in ±tage (für „vermutlich schon erfasst“). bank_konto: auch
    Bank-Einträge dieses Kontos aus der anderen Quelle prüfen. ausser: schon zugeordnete Einträge."""
    von = (date.fromisoformat(datum) - timedelta(days=tage)).isoformat()
    bis = (date.fromisoformat(datum) + timedelta(days=tage + 1)).isoformat()
    bedingung = f"(quelle <> 'bank' OR {_andere_quelle(aus_datei)})" if bank_konto is not None else "quelle <> 'bank'"
    args = (betrag, von, bis) + ((bank_konto,) if bank_konto is not None else ()) + (datum,)
    for r in db.q(f"SELECT id FROM eintraege WHERE ABS(betrag - ?) < 0.005 AND datum >= ? AND datum < ? AND {bedingung} "
                  "ORDER BY ABS(julianday(datum) - julianday(?)) LIMIT 40", args):
        if r["id"] not in ausser:
            return r["id"]
    return None


def _gleiche_buchung(betrag, datum, bank_konto, aus_datei=False, ausser=(), nur_bank=False):
    """Exakt gleicher Tag und Betrag = schon erfasst, wird gar nicht erst angeboten. Zählt nur, wo es sicher dieselbe
    Zahlung ist: Next-Altdaten (ohne Konto), von Hand erfasste Einträge auf dem Konto dieser Bank und Bank-Einträge
    desselben Kontos aus der anderen Quelle. Ein Eintrag „verbraucht“ höchstens eine Buchung (ausser)."""
    bank = _andere_quelle(aus_datei)
    bedingung = bank if nur_bank else f"(quelle = 'next' OR (COALESCE(quelle, 'manuell') = 'manuell' AND konto_id = ?) OR {bank})"
    args = (betrag, datum) + ((bank_konto,) if nur_bank else (bank_konto, bank_konto))
    for r in db.q("SELECT e.id, e.quelle, e.bezeichnung, e.haendler_roh, e.kategorie_id, k.name kategorie FROM eintraege e "
                  "LEFT JOIN kategorien k ON k.id=e.kategorie_id "
                  f"WHERE ABS(e.betrag - ?) < 0.005 AND substr(e.datum, 1, 10) = ? AND {bedingung.replace('quelle', 'e.quelle').replace('konto_id', 'e.konto_id')} "
                  "ORDER BY e.id", args):
        if r["id"] not in ausser:
            return r
    return None


# Wörter, die nichts über den Kauf verraten
_FUELLWOERTER = {"gmbh", "einkauf", "kauf", "zahlung", "rechnung", "kartenzahlung", "girokartenumsatz", "lastschrift",
                 "ueberweisung", "dauerauftrag", "online", "shop", "bestellung", "danke", "euro", "fuer", "vielen",
                 "germany", "deutschland", "filiale", "markt", "debitk", "visa", "mastercard", "payment", "payments",
                 "europe", "sarl", "zahlungsempfaenger", "verwendungszweck", "kundennummer", "referenz", "mandat"}


def _woerter(text):
    return {w for w in kategorisierung.normalisiere(text).split() if len(w) >= 4 and w not in _FUELLWOERTER}


def _namen_passen(u, e):
    """„Rossmann“ ↔ „ROSSMANN 1234 SAGT DANKE“, „Lidl“ ↔ „LIDL DIENSTL“."""
    a, b = _woerter(f"{u['gegenpartei']} {u['zweck']}"), _woerter(f"{e['bezeichnung'] or ''} {e['haendler_roh'] or ''}")
    if a & b:
        return True
    lang = " ".join(a)
    return any(len(w) >= 5 and w in lang for w in b)


def _inhalt_abgleichen(paare, job=None):
    """Gleicher Tag und Betrag – aber derselbe Kauf? → je Paar 'gleich', 'anders' oder 'unklar'.
    Erst ohne KI (Namen, gelernte Kategorie des Händlers), nur der Rest geht gesammelt an Claude."""
    urteile, offen = ["unklar"] * len(paare), []
    vorhersage = kategorisierung.vorhersager() if paare else None
    for i, (u, e) in enumerate(paare):
        if _namen_passen(u, e):
            urteile[i] = "gleich"
            continue
        if u["art"] in ("einnahme", "gutschrift"):
            k = kategorisierung.einnahme_kategorie(u["gegenpartei"], u["zweck"], u["buchungstext"])
            kat = k["id"] if k else None
        else:
            kat = vorhersage(_haendler(u))
        if kat and kat == e["kategorie_id"]:
            urteile[i] = "gleich"
            continue
        offen.append(i)
    for start in range(0, len(offen), 40):
        teil = offen[start:start + 40]
        if job:
            job.meldung = f"Prüfe gleiche Beträge per KI ({start + len(teil)} von {len(offen)}) …"
        antworten = kategorisierung.gleich_pruefen([
            {"nr": nr, "buchung": {"haendler": paare[i][0]["gegenpartei"][:80], "zweck": paare[i][0]["zweck"][:120]},
             "eintrag": {"bezeichnung": (paare[i][1]["bezeichnung"] or "")[:80], "kategorie": paare[i][1]["kategorie"] or ""}}
            for nr, i in enumerate(teil)])
        for nr, i in enumerate(teil):
            if nr in antworten:
                urteile[i] = "gleich" if antworten[nr] else "anders"
    return urteile


def _haendler(u):
    name = u["gegenpartei"]
    if not name:
        name = re.split(r"\s{2,}|/|//", u["zweck"])[0][:60]
    return kategorisierung.paypal_ziel(name.strip(), u["zweck"]) or u["buchungstext"] or "Bankumsatz"


def _laufend_speichern(bank, roh, von):
    _referenzen(bank, roh)
    eigene, begriffe = _eigene_ibans(), umbuchung_begriffe()
    neue, einnahmen, uebersprungen = [], [], {"umbuchung": 0, "gutschrift": 0}
    bargeld_weg = kategorisierung.bargeld_ignorieren()
    aus_datei_da, benutzt = 0, set()
    for u in roh:
        if u["datum"] < von.isoformat():
            continue
        vorhanden = db.q1("SELECT id FROM eintraege WHERE quelle_ref=?", (u["ref"],))
        if vorhanden and bargeld_weg and u["betrag_konto"] < 0 and \
                kategorisierung.ist_bargeldabhebung("", u["buchungstext"], u["zweck"], u["gegenpartei"]):
            db.x("DELETE FROM eintraege WHERE id=?", (vorhanden["id"],))  # früher importierte Abhebung
            db.setze_einstellung(f"geloescht:{u['ref']}", "bargeld")
            continue
        if vorhanden or db.einstellung(f"geloescht:{u['ref']}"):
            continue
        if db.q1("SELECT 1 FROM bank_nachholen WHERE ref=?", (u["ref"],)):
            continue
        art = _art(u, eigene, begriffe)
        if art == "einnahme":
            g = _gleiche_buchung(round(-u["betrag_konto"], 2), u["datum"], bank["konto_id"], ausser=benutzt, nur_bank=True)
            if g:
                benutzt.add(g["id"]); aus_datei_da += 1
                continue
            k = kategorisierung.einnahme_kategorie(u["gegenpartei"], u["zweck"], u["buchungstext"])
            einnahmen.append({"datum": u["datum"] + "T00:00:00", "betrag": round(-u["betrag_konto"], 2),
                              "waehrung": u["waehrung"], "haendler_roh": _haendler(u), "notiz": u["zweck"][:160],
                              "quelle_ref": u["ref"], "kategorie_id": k["id"], "bezeichnung": kategorisierung.einnahme_name(k, _haendler(u), bank["konto_id"]),
                              "kategorisiert_durch": "regel", "ki_sicherheit": 1.0, "pruefen": 0, "dup": None})
            continue
        if art != "ausgabe":
            uebersprungen[art] += 1
            continue
        betrag = round(-u["betrag_konto"], 2)
        g = _gleiche_buchung(betrag, u["datum"], bank["konto_id"], ausser=benutzt, nur_bank=True)
        if g:  # schon aus einer Datei (z. B. Banking4) eingelesen
            benutzt.add(g["id"]); aus_datei_da += 1
            continue
        neue.append({"datum": u["datum"] + "T00:00:00", "betrag": betrag, "waehrung": u["waehrung"],
                     "haendler_roh": _haendler(u), "notiz": u["zweck"][:160], "quelle_ref": u["ref"],
                     "typ": u["buchungstext"], "dup": _duplikat(betrag, u["datum"])})
    if neue:
        kategorisierung.kategorisiere(neue)
    jetzt = db.jetzt_iso()
    ids = []
    for e in neue + einnahmen:
        waehrung.umrechnen(e)
        pruefen = 1 if e["dup"] else e.get("pruefen", 1)
        notiz = (f"Mögliches Duplikat von Eintrag {e['dup']}. " if e["dup"] else "") + e["notiz"]
        eid, anz = db.x(
            "INSERT OR IGNORE INTO eintraege(datum, betrag, waehrung, kurs, betrag_eur, kategorie_id, bezeichnung, "
            "notiz, konto_id, quelle, quelle_ref, haendler_roh, pruefen, ki_sicherheit, kategorisiert_durch, "
            "erstellt, geaendert) VALUES (?,?,?,?,?,?,?,?,?,'bank',?,?,?,?,?,?,?)",
            (e["datum"], e["betrag"], e["waehrung"], e["kurs"], e["betrag_eur"], e.get("kategorie_id"),
             e.get("bezeichnung") or e["haendler_roh"], notiz, bank["konto_id"], e["quelle_ref"], e["haendler_roh"],
             pruefen, e.get("ki_sicherheit"), e.get("kategorisiert_durch"), jetzt, jetzt))
        if anz:
            ids.append(eid)
    return {"neu": len(ids), "ids": ids, "umbuchungen": uebersprungen["umbuchung"],
            "gutschriften": uebersprungen["gutschrift"], "einnahmen": len(einnahmen), "gelesen": len(roh),
            "schon_aus_datei": aus_datei_da}


def _sonstige_einnahmen():
    """Kategorie für nicht erkannte Gutschriften beim Einnahmen-Nachholen."""
    return (db.q1("SELECT id, name FROM kategorien WHERE einnahme=1 AND archiviert=0 AND name='Sonstige Einnahmen'")
            or db.q1("SELECT id, name FROM kategorien WHERE einnahme=1 AND archiviert=0 ORDER BY sortierung DESC, id DESC"))


def _nachholen_speichern(bank, roh, job=None, nur_einnahmen=False, aus_datei=False):
    """nur_einnahmen: nur Gutschriften zur Durchsicht – erkannte als Einnahme (vorgewählt), übrige als
    „weitere Gutschrift“ (nicht vorgewählt, Kategorie Sonstige Einnahmen); Ausgaben und Umbuchungen auslassen."""
    _referenzen(bank, roh, "datei" if aus_datei else "bank")
    eigene, begriffe = _eigene_ibans(), umbuchung_begriffe()
    neu, gutschriften, ausgelassen, vorhanden_n, umgestellt = [], 0, 0, 0, 0
    # Einträge, die über ihre Referenz schon zu einer Buchung gehören, stehen für keine andere mehr zur Verfügung
    benutzt = {v["id"] for v in (db.q1("SELECT id FROM eintraege WHERE quelle_ref=?", (u["ref"],)) for u in roh) if v}
    sonstige = _sonstige_einnahmen() if nur_einnahmen else None
    for u in roh:
        vorhanden = db.q1("SELECT e.id, k.einnahme FROM eintraege e LEFT JOIN kategorien k ON k.id=e.kategorie_id "
                          "WHERE e.quelle_ref=?", (u["ref"],))
        if vorhanden:
            # schon als Eintrag da (z. B. früher als Erstattung übernommen): erkannte Einnahme umstellen
            k = kategorisierung.einnahme_kategorie(u["gegenpartei"], u["zweck"], u["buchungstext"]) \
                if nur_einnahmen and u["betrag_konto"] > 0 and not vorhanden["einnahme"] else None
            if k:
                db.x("UPDATE eintraege SET kategorie_id=?, pruefen=0 WHERE id=?", (k["id"], vorhanden["id"]))
                umgestellt += 1
            elif u["betrag_konto"] > 0:
                vorhanden_n += 1
            continue
        frueher = db.q1("SELECT id, status FROM bank_nachholen WHERE ref=?", (u["ref"],))
        if frueher:
            if not (nur_einnahmen and u["betrag_konto"] > 0 and frueher["status"] != "offen"):
                if u["betrag_konto"] > 0:
                    vorhanden_n += 1
                continue
            db.x("DELETE FROM bank_nachholen WHERE id=?", (frueher["id"],))  # früher verworfen: neu anbieten
        u["art"] = u.get("art_vorgabe") or _art(u, eigene, begriffe)
        if nur_einnahmen and u["art"] in ("ausgabe", "umbuchung"):
            ausgelassen += 1
            continue
        if u["art"] == "gutschrift" and not (nur_einnahmen and sonstige):
            gutschriften += 1  # Gutschriften ohne erkannte Einnahme-Kategorie sonst gar nicht erst anbieten
            continue
        u["betrag"] = round(-u["betrag_konto"], 2)
        if u["art"] == "einnahme":
            k = kategorisierung.einnahme_kategorie(u["gegenpartei"], u["zweck"], u["buchungstext"])
            u.update(kategorie_id=k["id"], bezeichnung=kategorisierung.einnahme_name(k, _haendler(u), bank.get("konto_id")), kategorisiert_durch="regel", ki_sicherheit=1.0)
        elif u["art"] == "gutschrift":
            u.update(kategorie_id=sonstige["id"], bezeichnung=(u["gegenpartei"] or sonstige["name"])[:120],
                     kategorisiert_durch="regel", ki_sicherheit=0.3)
        # schon erfasst? (gleicher Betrag ±2 Tage) – bei Einnahmen z. B. von Hand eingetragen
        u["duplikat_id"] = None
        u["haendler_roh"] = _haendler(u)
        neu.append(u)
    # 1. exakt gleicher Tag und Betrag: gibt es schon → gar nicht erst anbieten – sofern es inhaltlich passt
    vergleichbar = ("ausgabe", "einnahme", "gutschrift")
    paare = []
    for u in [u for u in neu if u["art"] in vergleichbar]:
        g = _gleiche_buchung(u["betrag"], u["datum"], bank.get("konto_id"), aus_datei, benutzt)
        if not g:
            continue
        benutzt.add(g["id"])
        if g["quelle"] == "bank":  # dieselbe Buchung desselben Kontos aus der anderen Quelle (Datei ↔ Bankabruf)
            u["schon_erfasst"] = g["id"]
        else:
            paare.append((u, g))
    for (u, g), urteil in zip(paare, _inhalt_abgleichen(paare, job)):
        if urteil == "gleich":
            u["schon_erfasst"] = g["id"]
        else:  # anderer Kauf (ausgewählt) bzw. ungeprüft (abgewählt) – beides in der Durchsicht, mit Verweis
            u["duplikat_id"], u["abgleich"] = g["id"], urteil
            if urteil == "anders":
                benutzt.discard(g["id"])
    schon_erfasst = sum(1 for u in neu if u.get("schon_erfasst"))
    neu = [u for u in neu if not u.get("schon_erfasst")]
    # 2. gleicher Betrag in der Nähe: „vermutlich schon erfasst“ (abgewählt), jeder Eintrag nur einmal
    for u in neu:
        if u["art"] in vergleichbar and not u.get("abgleich"):
            spaet = SPAETE_ABBUCHUNG.search(f"{u['gegenpartei']} {u['zweck']}")
            u["duplikat_id"] = _duplikat(u["betrag"], u["datum"], tage=DUPLIKAT_TAGE_SPAET if spaet else DUPLIKAT_TAGE,
                                         bank_konto=bank.get("konto_id"), aus_datei=aus_datei, ausser=benutzt)
            if u["duplikat_id"]:
                benutzt.add(u["duplikat_id"])
    einordnen = [u for u in neu if u["art"] == "ausgabe" and (not u["duplikat_id"] or u.get("abgleich") == "anders")]
    if job:
        job.meldung = f"Ordne {len(einordnen)} Umsätze ein …"
    if einordnen:
        kategorisierung.kategorisiere(einordnen)
    jetzt = db.jetzt_iso()
    for u in neu:
        db.x("INSERT OR IGNORE INTO bank_nachholen(bank_id, ref, konto, datum, betrag, waehrung, gegenpartei, zweck, "
             "buchungstext, iban_gegen, art, duplikat_id, kategorie_id, bezeichnung, ki_sicherheit, "
             "kategorisiert_durch, status, erstellt, abgleich) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'offen',?,?)",
             (bank["id"], u["ref"], u["konto"], u["datum"], u["betrag"], u["waehrung"], u["gegenpartei"], u["zweck"],
              u["buchungstext"], u["iban_gegen"], u["art"], u["duplikat_id"], u.get("kategorie_id"),
              u.get("bezeichnung") or u["haendler_roh"], u.get("ki_sicherheit"), u.get("kategorisiert_durch"), jetzt,
              u.get("abgleich")))
    zaehl = {a: sum(1 for u in neu if u["art"] == a) for a in ("ausgabe", "umbuchung", "einnahme")}
    zaehl["gutschrift"] = gutschriften
    zaehl["weitere_gutschriften"] = sum(1 for u in neu if u["art"] == "gutschrift")
    zaehl["ausgelassen"] = ausgelassen
    zaehl["nur_einnahmen"] = nur_einnahmen
    zaehl["gutschriften_gelesen"] = sum(1 for u in roh if u["betrag_konto"] > 0)
    zaehl["schon_vorhanden"] = vorhanden_n
    zaehl["umgestellt"] = umgestellt
    zaehl["schon_erfasst"] = schon_erfasst
    zaehl["anders"] = sum(1 for u in neu if u.get("abgleich") == "anders")
    return {"gelesen": len(roh), "neu": len(neu),
            "duplikate": sum(1 for u in neu if u["duplikat_id"] and u.get("abgleich") != "anders"), **zaehl}


def csv_nachholen(bank_id, inhalt, konto="", nur_einnahmen=False, von=None, bis=None):
    """Umsätze aus einer CSV-Datei (z. B. Banking4) in die Durchsicht „Altbestand nachholen“ dieser Bank legen."""
    bank = bank_laden(bank_id)
    umsaetze, info = csv_import.lesen(inhalt)
    roh = [dict(u, konto=konto or "datei") for u in umsaetze
           if (not von or u["datum"] >= von) and (not bis or u["datum"] <= bis)]
    if not roh:
        raise ValueError("Im gewählten Zeitraum stehen keine Umsätze in der Datei")
    erg = _nachholen_speichern(bank, roh, nur_einnahmen=nur_einnahmen, aus_datei=True)
    erg["datei"] = info
    teile = (f"Datei ({info['format']}): {info['zeilen']:,} Umsätze vom {_tag_de(info['von'])} bis "
             f"{_tag_de(info['bis'])}".replace(",", "."))
    if len(roh) != info["zeilen"]:
        teile += f", davon {len(roh):,} im gewählten Zeitraum".replace(",", ".")
    erg["text"] = f"{teile}. " + _ergebnis_text("nachholen", erg).replace("Die Bank lieferte", "Die Datei enthielt")
    return erg


def _tag_de(iso):
    return date.fromisoformat(iso).strftime("%d.%m.%Y")


def _ergebnis_text(art, e):
    if art == "umsaetze":
        t = f"{e['gelesen']} Umsätze geladen, davon {e['neue_umsaetze']} neu"
        return t + (f". Ohne Umsatzabruf: {', '.join(e['ohne'])}" if e["ohne"] else "")
    if art == "nachholen" and e.get("nur_einnahmen"):
        t = (f"{e['neu']} Gutschriften zur Durchsicht bereit: {e['einnahme']} erkannte Einnahmen, "
             f"{e['weitere_gutschriften']} weitere. Die Bank lieferte {e['gelesen']} Umsätze, davon "
             f"{e.get('gutschriften_gelesen', 0)} Gutschriften")
        if e.get("schon_vorhanden"):
            t += f"; {e['schon_vorhanden']} Gutschriften sind schon erfasst oder waren schon in einer Durchsicht"
        if e.get("umgestellt"):
            t += f"; {e['umgestellt']} vorhandene Einträge als Einnahme eingeordnet"
        if e.get("schon_erfasst"):
            t += f"; {e['schon_erfasst']} gibt es schon genau so (gleicher Tag und Betrag) – ausgelassen"
        return t + "."
    if art == "nachholen":
        t = (f"{e['neu']} Umsätze zur Durchsicht bereit ({e['ausgabe']} Ausgaben, davon {e['duplikate']} "
             f"vermutlich schon erfasst; {e.get('einnahme', 0)} Einnahmen; {e['umbuchung']} Umbuchungen; "
             f"{e['gutschrift']} sonstige Gutschriften ausgelassen)")
        if e.get("schon_erfasst"):
            t = f"{e['schon_erfasst']} gibt es schon genau so (gleicher Tag und Betrag) – ausgelassen. " + t
        if e.get("anders"):
            t += (f". {e['anders']} mit gleichem Tag und Betrag wie ein vorhandener Eintrag sind laut Prüfung ein "
                  "anderer Kauf – ausgewählt")
        return t
    return (f"{e['neu']} neue Einträge übernommen, davon {e.get('einnahmen', 0)} Einnahmen "
            f"({e['umbuchungen']} Umbuchungen und {e['gutschriften']} sonstige Gutschriften ausgelassen)")


# ---------------------------------------------------------------- Nachholen: Durchsicht

def nachholen_liste(bank_id=None):
    w, a = "n.status='offen'", []
    if bank_id:
        w += " AND n.bank_id=?"
        a.append(int(bank_id))
    return db.q(
        "SELECT n.*, b.name bank, d.bezeichnung dup_bezeichnung, d.datum dup_datum, d.quelle dup_quelle "
        f"FROM bank_nachholen n LEFT JOIN banken b ON b.id=n.bank_id LEFT JOIN eintraege d ON d.id=n.duplikat_id "
        f"WHERE {w} ORDER BY n.datum DESC, n.id DESC", a)


def nachholen_uebernehmen(eintraege):
    """eintraege: [{id, kategorie_id, bezeichnung}] - legt Eintraege an und markiert die Zeilen."""
    jetzt = db.jetzt_iso()
    angelegt = 0
    for wunsch in eintraege:
        n = db.q1("SELECT n.*, b.konto_id FROM bank_nachholen n JOIN banken b ON b.id=n.bank_id "
                  "WHERE n.id=? AND n.status='offen'", (int(wunsch["id"]),))
        if not n:
            continue
        kat = wunsch.get("kategorie_id") or n["kategorie_id"]
        bez = (wunsch.get("bezeichnung") or n["bezeichnung"] or n["gegenpartei"] or "Bankumsatz")[:120]
        e = {"datum": n["datum"] + "T00:00:00", "betrag": n["betrag"], "waehrung": n["waehrung"]}
        waehrung.umrechnen(e)
        eid, anz = db.x(
            "INSERT OR IGNORE INTO eintraege(datum, betrag, waehrung, kurs, betrag_eur, kategorie_id, bezeichnung, "
            "notiz, konto_id, quelle, quelle_ref, haendler_roh, pruefen, kategorisiert_durch, erstellt, geaendert) "
            "VALUES (?,?,?,?,?,?,?,?,?,'bank',?,?,?,?,?,?)",
            (e["datum"], e["betrag"], e["waehrung"], e["kurs"], e["betrag_eur"], kat, bez, (n["zweck"] or "")[:160],
             n["konto_id"], n["ref"], kategorisierung.paypal_ziel(n["gegenpartei"], n["zweck"]) or bez, 0 if kat else 1,
             "nutzer" if wunsch.get("kategorie_id") else n["kategorisiert_durch"], jetzt, jetzt))
        db.x("UPDATE bank_nachholen SET status='uebernommen' WHERE id=?", (n["id"],))
        if anz:
            angelegt += 1
            if wunsch.get("kategorie_id") and wunsch.get("kategorie_id") != n["kategorie_id"]:
                kategorisierung.lerne_aus_korrektur({"haendler_roh": kategorisierung.paypal_ziel(n["gegenpartei"], n["zweck"]), "kategorie_id": kat,
                                                     "bezeichnung": bez})
    return angelegt


def nachholen_verwerfen(ids):
    if not ids:
        return 0
    _, n = db.x(f"UPDATE bank_nachholen SET status='verworfen' WHERE status='offen' AND id IN "
                f"({','.join('?' * len(ids))})", [int(i) for i in ids])
    return n


# ---------------------------------------------------------------- Zeitplan

def faellige_abrufe():
    """Gibt Banken zurueck, deren taeglicher Abruf jetzt faellig ist."""
    jetzt = datetime.now()
    faellig = []
    for b in db.q("SELECT id, abruf_uhrzeit, letzter_auto_tag, pin, aktiv FROM banken"):
        uhr = (b["abruf_uhrzeit"] or "").strip()
        if not (b["aktiv"] and b["pin"] and re.match(r"^\d{1,2}:\d{2}$", uhr)):
            continue
        h, m = map(int, uhr.split(":"))
        if (jetzt.hour, jetzt.minute) >= (h, m) and b["letzter_auto_tag"] != jetzt.date().isoformat():
            db.x("UPDATE banken SET letzter_auto_tag=? WHERE id=?", (jetzt.date().isoformat(), b["id"]))
            faellig.append(b["id"])
    return faellig
