"""Kategorisierung neuer Eintraege.

Reihenfolge:
  1. Regel (vom Nutzer gelernt oder angelegt)       -> sicher
  2. Verlauf (Next-Altdaten + eigene Korrekturen)  -> sicher, wenn eindeutig
  3. Claude (kleines Modell)                        -> mit Sicherheitswert
Mehrdeutige Haendler (z. B. PayPal ohne Zielhaendler, Amazon) landen immer in "Pruefen".

Vertrauliche Kategorien (Name "Privat" oder "vertraulich" in der Beschreibung) gehen nur
mit ihrem Namen an Claude: ohne Beschreibung, ohne Beispiele, ohne Korrekturen.
"""
import json
import logging
import re
import unicodedata
from collections import Counter, defaultdict

import httpx

from . import db, ki_nutzung
from .einstellungen import optionen

log = logging.getLogger("ausgaben.kategorisierung")

STANDARD_MEHRDEUTIG = ["paypal", "amazon", "amzn", "klarna", "sumup", "zettle", "tricount", "ueberweisung"]
SICHERHEIT_OHNE_PRUEFEN = 0.8
VERTRAULICH_NAMEN = {"privat"}
VERTRAULICH_MARKER = "vertraulich"

_VORSILBEN = re.compile(r"^(paypal|pp|sumup|sq|zettle|izettle|sp)\s*[\*\.]\s*", re.I)
_RAUSCHEN = re.compile(
    r"\b(gmbh|co|kg|ag|ug|se|e\.?k|inc|ltd|llc|sarl|bv|nv|filiale|store|shop|online|"
    r"www|de|com|net|eu|nl|fr|it|es|marketplace|mktp|zahlung|payment)\b"
)


def normalisiere(text):
    """'PayPal *Vinted 1234' -> 'vinted', 'McDonald’s 0815' -> 'mcdonalds'."""
    if not text:
        return ""
    t = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode().lower()
    t = t.replace("’", "").replace("'", "")
    t = _VORSILBEN.sub("", t)
    t = re.sub(r"[^a-z0-9 ]+", " ", t)
    t = re.sub(r"\b\d+\b", " ", t)
    t = _RAUSCHEN.sub(" ", t)
    return re.sub(r"\s+", " ", t).strip()


def mehrdeutige_muster():
    roh = db.einstellung("mehrdeutig")
    return json.loads(roh) if roh else STANDARD_MEHRDEUTIG


_TLDS = {"de", "com", "net", "org", "eu", "io", "co", "uk", "at", "ch", "fr", "nl", "it", "es", "be", "pl", "app", "shop"}


def _sieht_nach_person_aus(text):
    """PayPal-Zahlungen an Privatpersonen: 'erika.beispiel', 'erikamuster92', 'max_muster', E-Mail-Adressen.
    Händler stehen bei PayPal meist in Großbuchstaben ('SPOTIFY') oder mit Domain ('audible.de');
    Privatpersonen erscheinen mit ihrem PayPal-Namen in Kleinbuchstaben."""
    t = (text or "").strip()
    if "@" in t:
        return True
    if re.fullmatch(r"[a-zäöüß0-9._-]+", t) and re.search(r"[a-zäöüß]", t):
        endung = re.split(r"[._-]", t)[-1]
        return not ("." in t and endung in _TLDS)
    return False


def ist_mehrdeutig(haendler_roh, muster_liste=None):
    """Mehrdeutige Händler landen immer in „Prüfen“. Ein „!“ am Muster (z. B. „paypal!“) heißt: ohne Ausnahme."""
    roh = (haendler_roh or "").lower()
    norm = normalisiere(haendler_roh)
    for muster in (muster_liste if muster_liste is not None else mehrdeutige_muster()):
        immer = muster.endswith("!")
        m = muster.rstrip("!").strip()
        if not m:
            continue
        if m == "paypal" and not immer:
            # PayPal nur mehrdeutig, wenn kein Zielhändler dahinter steht oder eine Privatperson
            if "paypal" in roh:
                rest_roh = re.sub(r"paypal\s*(europe)?\s*[\*\.]?", " ", roh).strip()
                rest_orig = re.sub(r"(?i)paypal\s*(europe)?\s*[\*\.]?", " ", haendler_roh or "").strip()
                rest = normalisiere(rest_roh)
                rest = re.sub(r"\b(s a r l|et cie|s c a|europe)\b", " ", rest).strip()
                if not rest or _sieht_nach_person_aus(rest_orig):
                    return True
            continue
        if immer and m in roh:  # Rohtext prüfen: normalisiere() entfernt z. B. „PayPal *“
            return True
        if m in norm.split() or norm.startswith(m):
            return True
    return False


_PP_KAUF = r"\s*".join("IhrEinkaufbei")  # Banken brechen den Zweck mitten im Wort um: „Ihr Ein kauf bei“
_PP_ZIEL = re.compile(rf"PP\.\d+\.PP\W*(?P<vorn>.*?)[\s,;]*(?:{_PP_KAUF}\s*(?P<hinten>.*))?$", re.I | re.S)
_PP_ENDE = re.compile(r"\s{2,}|\b(?:EREF|MREF|CRED|KREF|SVWZ|ABWA|End-to-End|Mandat|Referenz)\b", re.I)
_PP_KEIN_HAENDLER = re.compile(r"guthaben|abbuchung|einzahlung|auszahlung|transfer|lastschrift", re.I)


def paypal_ziel(haendler_roh, zweck):
    """Lastschrift „PayPal Europe“: Der Händler steht nur im Zweck („…/PP.1234.PP/. Musterladen, Ihr Einkauf bei Musterladen“).
    → „PayPal *Musterladen“, dieselbe Schreibweise wie bei Kartenzahlungen; so greifen Regeln, Verlauf und Eigenanteil je Händler.
    Ohne erkennbaren Händler unverändert."""
    roh = haendler_roh or ""
    if "paypal" not in roh.lower() or "*" in roh:
        return haendler_roh
    m = _PP_ZIEL.search((zweck or "").strip()) or re.search(rf"(?P<vorn>){_PP_KAUF}\s*(?P<hinten>.+)$", zweck or "", re.I | re.S)
    for name in (m["vorn"], m["hinten"]) if m else ():
        name = _PP_ENDE.split((name or "").strip())[0].strip(" .,;/")[:60]
        if normalisiere(name) and not _PP_KEIN_HAENDLER.search(name):
            return f"PayPal *{name}"
    return haendler_roh


def paypal_bestand():
    """Einmalig (1.88.0): vorhandene PayPal-Lastschriften nach ihrem Händler benennen, damit der Verlauf sie kennt."""
    if db.einstellung("paypal_ziele"):
        return
    zeilen = db.q("SELECT id, haendler_roh, notiz FROM eintraege WHERE quelle='bank' AND haendler_roh LIKE '%paypal%'")
    neu = [(n, z["id"]) for z in zeilen if (n := paypal_ziel(z["haendler_roh"], z["notiz"])) != z["haendler_roh"]]
    db.transaktion(lambda c: c.executemany("UPDATE eintraege SET haendler_roh=? WHERE id=?", neu))
    db.setze_einstellung("paypal_ziele", "1")
    if neu:
        log.info("%d PayPal-Einträge einem Händler zugeordnet", len(neu))


def von_hand_merkbar(haendler_roh):
    """„paypal!“ lässt jede PayPal-Zahlung prüfen. Steht der Händler fest, darf eine von Hand eingeschaltete Regel trotzdem gelten."""
    return "paypal" in (haendler_roh or "").lower() and ist_mehrdeutig(haendler_roh) and \
        not ist_mehrdeutig(haendler_roh, [m for m in mehrdeutige_muster() if not m.startswith("paypal")] + ["paypal"])


def neutraler_name(haendler_roh):
    """Bezeichnung für mehrdeutige Händler: nur der Zahlungsdienst („PayPal“), kein geratener Zweck –
    der wahre Zweck steht erst nach dem Prüfen fest."""
    roh = (haendler_roh or "").strip()
    return "PayPal" if "paypal" in roh.lower() else roh


def ist_vertraulich(kategorie):
    name = (kategorie.get("name") or "").strip().lower()
    beschreibung = (kategorie.get("beschreibung") or "").lower()
    return name in VERTRAULICH_NAMEN or VERTRAULICH_MARKER in beschreibung


# ---------------------------------------------------------------- Verlauf

class Verlauf:
    """Index ueber bisherige, vom Menschen vergebene Kategorien."""

    def __init__(self):
        self.voll = defaultdict(Counter)   # normalisierte Bezeichnung -> Kategorie-Zaehler
        self.wort = defaultdict(Counter)   # erstes Wort -> Kategorie-Zaehler
        self.name = {}                     # normalisiert -> schoenste Bezeichnung
        zeilen = db.q(
            "SELECT bezeichnung, haendler_roh, kategorie_id FROM eintraege "
            "WHERE kategorie_id IS NOT NULL AND pruefen=0 "
            "AND kategorisiert_durch IN ('next','nutzer','regel','verlauf')"
        )
        for z in zeilen:
            for text in {z["bezeichnung"], z["haendler_roh"]}:
                n = normalisiere(text)
                if not n:
                    continue
                self.voll[n][z["kategorie_id"]] += 1
                self.wort[n.split()[0]][z["kategorie_id"]] += 1
                if text == z["bezeichnung"]:
                    self.name.setdefault(n, z["bezeichnung"])

    def vorschlag(self, haendler_roh):
        n = normalisiere(haendler_roh)
        if not n:
            return None
        for zaehler in (self.voll.get(n), self.wort.get(n.split()[0])):
            if not zaehler:
                continue
            gesamt = sum(zaehler.values())
            kat, anz = zaehler.most_common(1)[0]
            anteil = anz / gesamt
            if anz >= 2 and anteil >= 0.75:
                bez = self.name.get(n) or self._bezeichnung_fuer_wort(n.split()[0], kat)
                return {"kategorie_id": kat, "bezeichnung": bez, "sicherheit": round(min(0.99, anteil), 2)}
        return None

    def _bezeichnung_fuer_wort(self, wort, kat):
        for n, name in self.name.items():
            if n.split()[0] == wort:
                return name.split()[0] if len(name.split()) > 1 else name
        return wort.capitalize()


# ---------------------------------------------------------------- Regeln

def _regel_suchen(n):
    """Regel genau dieses Haendlers, sonst die fuer sein erstes Wort – es sei denn, er ist abgeschaltet."""
    if not n:
        return None
    r = db.q1("SELECT * FROM regeln WHERE muster=?", (n,))
    if not r and not db.einstellung(f"regel_aus:{n}"):
        r = db.q1("SELECT * FROM regeln WHERE muster=?", (n.split()[0],))
    return r


def regel_fuer(haendler_roh):
    r = _regel_suchen(normalisiere(haendler_roh))
    if r:
        db.x("UPDATE regeln SET treffer=treffer+1 WHERE id=?", (r["id"],))
    return r


def regel_stand(haendler_roh):
    """Fuer den Schalter im Eintrag: die Regel, die fuer den Haendler gilt, und ob der Nutzer das Merken abgeschaltet hat."""
    n = normalisiere(haendler_roh)
    r = _regel_suchen(n)
    return {"regel": r and {k: r[k] for k in ("muster", "kategorie_id", "bezeichnung")}, "aus": bool(n and not r and db.einstellung(f"regel_aus:{n}"))}


def nicht_merken(eintrag):
    """Schalter im Eintrag ausgeschaltet. Ohne Regel oder bei einer Regel fuer eine andere Kategorie ist dieser Eintrag nur
    eine Ausnahme, nichts aendert sich; sonst faellt die Regel weg, und fuer den Haendler wird bis zum Wiedereinschalten nichts mehr gemerkt."""
    n = normalisiere(eintrag.get("haendler_roh"))
    if not n:
        return
    r = _regel_suchen(n)
    if not r or r["kategorie_id"] != eintrag.get("kategorie_id"):
        return
    if r["muster"] == n:  # eine Regel fuer das erste Wort gilt auch fuer andere Haendler und bleibt
        db.x("DELETE FROM regeln WHERE id=?", (r["id"],))
    db.setze_einstellung(f"regel_aus:{n}", "1")


def lerne_aus_korrektur(eintrag, ausdruecklich=False):
    """Nach einer Nutzerkorrektur Regel anlegen/aktualisieren (nicht fuer mehrdeutige Haendler und nicht, wenn das Merken fuer
    den Haendler abgeschaltet ist – ausser der Nutzer verlangt es ausdruecklich)."""
    roh = eintrag.get("haendler_roh")
    if not roh or eintrag.get("kategorie_id") is None:
        return
    von_hand = von_hand_merkbar(roh)
    if ist_mehrdeutig(roh) and not (von_hand and ausdruecklich):
        return
    n = normalisiere(roh)
    if not n:
        return
    if ausdruecklich:
        db.x("DELETE FROM einstellungen WHERE schluessel=?", (f"regel_aus:{n}",))
    elif regel_stand(roh)["aus"]:
        return
    db.x(
        "INSERT INTO regeln(muster, kategorie_id, bezeichnung, quelle, geaendert) VALUES (?,?,?,?,?) "
        "ON CONFLICT(muster) DO UPDATE SET kategorie_id=excluded.kategorie_id, "
        "bezeichnung=excluded.bezeichnung, quelle=excluded.quelle, geaendert=excluded.geaendert",
        (n, eintrag["kategorie_id"], eintrag.get("bezeichnung"), "von_hand" if von_hand else "nutzer", db.jetzt_iso()),
    )


# ---------------------------------------------------------------- Claude

def _kategorien_kontext():
    kats = db.q("SELECT id, name, beschreibung FROM kategorien WHERE archiviert=0 AND COALESCE(einnahme,0)=0 "
                "ORDER BY sortierung, name")  # Ausgaben nie in Einnahme-Kategorien
    vertraulich = {k["id"] for k in kats if ist_vertraulich(k)}
    beispiele = db.q(
        "SELECT kategorie_id, bezeichnung, COUNT(*) n FROM eintraege "
        "WHERE kategorie_id IS NOT NULL AND pruefen=0 AND bezeichnung<>'' "
        "GROUP BY kategorie_id, bezeichnung ORDER BY n DESC"
    )
    je_kat = defaultdict(list)
    for b in beispiele:
        if b["kategorie_id"] in vertraulich:
            continue
        if len(je_kat[b["kategorie_id"]]) < 12:
            je_kat[b["kategorie_id"]].append(b["bezeichnung"])
    zeilen = []
    for k in kats:
        txt = f'- id {k["id"]}: {k["name"]}'
        if k["id"] not in vertraulich:
            if k["beschreibung"]:
                txt += f' ({k["beschreibung"]})'
            bsp = ", ".join(je_kat.get(k["id"], []))
            if bsp:
                txt += f" | typische Eintraege: {bsp}"
        zeilen.append(txt)
    return "\n".join(zeilen), {k["id"] for k in kats}, vertraulich


def _korrekturen_kontext(vertraulich):
    rows = db.q(
        "SELECT e.kategorie_id, haendler_roh, bezeichnung, k.name kat FROM eintraege e "
        "JOIN kategorien k ON k.id=e.kategorie_id "
        "WHERE e.kategorisiert_durch='nutzer' AND e.haendler_roh IS NOT NULL "
        "ORDER BY e.geaendert DESC LIMIT 60"
    )
    rows = [r for r in rows if r["kategorie_id"] not in vertraulich][:30]
    return "\n".join(f'- "{r["haendler_roh"]}" -> {r["kat"]} / "{r["bezeichnung"]}"' for r in rows)


SYSTEM_PROMPT = """Du ordnest Ausgaben eines Familienhaushalts in Deutschland{wohnort} Kategorien zu.
Die Rohdaten kommen meist von Kartenzahlungen (Haendlername wie auf dem Kontoauszug).
Antworte ausschliesslich mit einem JSON-Array, ohne Erklaerung und ohne Markdown.
Jedes Element: {"nr": <nr>, "kategorie_id": <id aus der Liste>, "bezeichnung": "<kurzer, sauberer Name>", "sicherheit": <0..1>}
Regeln:
- bezeichnung im Stil der typischen Eintraege: kurz, ohne Ort, Filialnummer oder Rechtsform (z. B. "Wez", "Bäcker", "Netflix").
- Wenn der Haendler mehrdeutig ist (Zahlungsdienst, Kaufhaus-Marktplatz, Privatperson), waehle die wahrscheinlichste Kategorie und setze sicherheit unter 0.6.
- Nutze nur kategorie_id-Werte aus der Liste."""


def system_prompt():
    ort = (db.einstellung("ki_wohnort") or "").strip()
    return SYSTEM_PROMPT.replace("{wohnort}", f" (Wohnort: {ort})" if ort else "")


def frage_claude(eintraege, zweck="kategorisierung"):
    """eintraege: Liste von dicts mit nr, haendler, betrag, waehrung, datum, typ. Gibt dict nr->Vorschlag."""
    opt = optionen()
    if not (opt.get("ki_aktiv") and opt.get("anthropic_api_key")) or not eintraege:
        return {}
    kat_text, gueltige_ids, vertraulich = _kategorien_kontext()
    korrekturen = _korrekturen_kontext(vertraulich)
    nutzer = f"Kategorien:\n{kat_text}\n\n"
    if korrekturen:
        nutzer += f"Zuletzt vom Nutzer korrigiert (daran orientieren):\n{korrekturen}\n\n"
    nutzer += "Einzuordnen:\n" + json.dumps(eintraege, ensure_ascii=False)
    modell = opt.get("claude_modell") or "claude-haiku-5-5"
    usage = None
    try:
        r = httpx.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": opt["anthropic_api_key"],
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={
                "model": modell,
                "max_tokens": 2000,
                "system": system_prompt(),
                "messages": [{"role": "user", "content": nutzer}],
            },
            timeout=60,
        )
        r.raise_for_status()
        usage = r.json().get("usage")
        text = "".join(b.get("text", "") for b in r.json().get("content", []) if b.get("type") == "text")
        text = re.sub(r"```(json)?", "", text).strip()
        start, ende = text.find("["), text.rfind("]")
        daten = json.loads(text[start : ende + 1])
    except httpx.HTTPStatusError as e:
        meldung = {401: "API-Key ungültig oder abgelaufen - in der Add-on-Konfiguration prüfen",
                   403: "API-Key hat keine Berechtigung für dieses Modell",
                   404: f"Modell {modell} unbekannt - in der Add-on-Konfiguration prüfen",
                   429: "Zu viele Anfragen oder Guthaben aufgebraucht",
                   529: "Claude ist gerade überlastet, nächster Versuch beim nächsten Abruf"}.get(
            e.response.status_code, f"Anfrage abgelehnt ({e.response.status_code})")
        log.warning("Claude-Anfrage fehlgeschlagen: %s", meldung)
        db.setze_einstellung("ki_letzter_fehler", f"{db.jetzt_iso()}: {meldung}")
        ki_nutzung.erfassen(zweck, modell, usage, len(eintraege), ok=False, meldung=meldung)
        return {}
    except Exception as e:  # noqa: BLE001
        log.warning("Claude-Anfrage fehlgeschlagen: %s", e)
        db.setze_einstellung("ki_letzter_fehler", f"{db.jetzt_iso()}: {str(e)[:300]}")
        ki_nutzung.erfassen(zweck, modell, usage, len(eintraege), ok=False, meldung=str(e))
        return {}
    db.setze_einstellung("ki_letzter_fehler", "")
    ki_nutzung.erfassen(zweck, modell, usage, len(eintraege))
    ergebnis = {}
    for d in daten:
        try:
            kid = int(d["kategorie_id"])
        except (KeyError, TypeError, ValueError):
            continue
        if kid in gueltige_ids:
            ergebnis[d.get("nr")] = {
                "kategorie_id": kid,
                "bezeichnung": (d.get("bezeichnung") or "").strip()[:80],
                "sicherheit": float(d.get("sicherheit") or 0.5),
            }
    return ergebnis


def vorhersager():
    """Kategorie eines Händlers ohne KI – aus gelernter Regel oder eigenem Verlauf. None bei unbekannten oder
    mehrdeutigen Händlern (PayPal & Co.). Liefert eine Funktion, damit der Verlauf nur einmal geladen wird."""
    verlauf = Verlauf()

    def vorhersage(haendler_roh):
        if not haendler_roh or ist_mehrdeutig(haendler_roh):
            return None
        n = normalisiere(haendler_roh)
        for muster in (n, n.split()[0] if n else ""):
            r = muster and db.q1("SELECT kategorie_id FROM regeln WHERE muster=? AND COALESCE(mehrdeutig,0)=0", (muster,))
            if r:
                return r["kategorie_id"]
        v = verlauf.vorschlag(haendler_roh)
        return v["kategorie_id"] if v and v["sicherheit"] >= 0.6 else None
    return vorhersage


GLEICH_SYSTEM = (
    "Du prüfst für ein Haushaltsbuch, ob eine Bankbuchung und ein schon vorhandener Eintrag derselbe Kauf sind. "
    "Datum und Betrag sind bei jedem Paar bereits gleich. Antworte nur mit JSON: [{\"nr\": 0, \"gleich\": true}, ...]. "
    "gleich=false nur, wenn Händler oder Verwendungszweck der Buchung klar nicht zum Eintrag passen "
    "(z. B. Tankstelle und Restaurant, Apotheke und Baumarkt, Versicherung und Supermarkt). "
    "Verrät die Buchung nichts über den Zweck (z. B. PayPal, Klarna, Amazon, Kartenzahlung ohne Namen) oder bist "
    "du unsicher: gleich=true.")


def gleich_pruefen(paare):
    """paare: [{nr, buchung: {haendler, zweck}, eintrag: {bezeichnung, kategorie}}] → {nr: True/False}.
    Ohne KI oder bei Fehlern: {} (dann entscheidet der Mensch in der Durchsicht)."""
    opt = optionen()
    if not (opt.get("ki_aktiv") and opt.get("anthropic_api_key")) or not paare:
        return {}
    modell = opt.get("claude_modell") or "claude-haiku-5-5"
    usage = None
    try:
        r = httpx.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": opt["anthropic_api_key"], "anthropic-version": "2023-06-01",
                     "content-type": "application/json"},
            json={"model": modell, "max_tokens": 1500, "system": GLEICH_SYSTEM,
                  "messages": [{"role": "user", "content": json.dumps(paare, ensure_ascii=False)}]},
            timeout=60,
        )
        r.raise_for_status()
        usage = r.json().get("usage")
        text = "".join(b.get("text", "") for b in r.json().get("content", []) if b.get("type") == "text")
        text = re.sub(r"```(json)?", "", text).strip()
        daten = json.loads(text[text.find("["): text.rfind("]") + 1])
    except Exception as e:  # noqa: BLE001 - ohne Antwort entscheidet der Mensch
        log.warning("Abgleich per KI fehlgeschlagen: %s", e)
        ki_nutzung.erfassen("abgleich", modell, usage, len(paare), ok=False, meldung=str(e)[:200])
        return {}
    ki_nutzung.erfassen("abgleich", modell, usage, len(paare))
    return {d.get("nr"): bool(d.get("gleich")) for d in daten if isinstance(d, dict) and isinstance(d.get("gleich"), bool)}


def kategorisiere(neue):
    """neue: Liste von dicts (haendler_roh, betrag, waehrung, datum, typ). Ergaenzt die Felder
    kategorie_id, bezeichnung, pruefen, ki_sicherheit, kategorisiert_durch in-place."""
    verlauf = None
    offen = []
    for e in neue:
        roh = e.get("haendler_roh") or ""
        mehrdeutig = ist_mehrdeutig(roh)
        # Mehrdeutige Händler (PayPal & Co.) nie per Regel einordnen: dahinter stecken wechselnde Zwecke
        r = None if mehrdeutig else regel_fuer(roh)
        if mehrdeutig and von_hand_merkbar(roh) and (h := _regel_suchen(normalisiere(roh))) and h["quelle"] == "von_hand":
            r, mehrdeutig = regel_fuer(roh), False
        if r and not r["mehrdeutig"]:
            e.update(kategorie_id=r["kategorie_id"], bezeichnung=r["bezeichnung"] or roh,
                     kategorisiert_durch="regel", ki_sicherheit=1.0, pruefen=1 if mehrdeutig else 0)
            continue
        if verlauf is None:
            verlauf = Verlauf()
        v = None if mehrdeutig else verlauf.vorschlag(roh)
        if v:
            e.update(kategorie_id=v["kategorie_id"], bezeichnung=v["bezeichnung"],
                     kategorisiert_durch="verlauf", ki_sicherheit=v["sicherheit"],
                     pruefen=0 if v["sicherheit"] >= SICHERHEIT_OHNE_PRUEFEN else 1)
            continue
        e.update(bezeichnung=e.get("bezeichnung") or (neutraler_name(roh) if mehrdeutig else roh), pruefen=1,
                 kategorisiert_durch=None)
        e["_mehrdeutig"] = mehrdeutig
        offen.append(e)

    for start in range(0, len(offen), 25):
        teil = offen[start : start + 25]
        anfrage = [
            {"nr": i, "haendler": e.get("haendler_roh"), "betrag": e.get("betrag"),
             "waehrung": e.get("waehrung", "EUR"), "datum": (e.get("datum") or "")[:10], "typ": e.get("typ")}
            for i, e in enumerate(teil)
        ]
        antworten = frage_claude(anfrage)
        for i, e in enumerate(teil):
            a = antworten.get(i)
            if a:
                sicher = a["sicherheit"]
                # mehrdeutig (PayPal & Co.): Kategorie nur als Vorschlag, Name bleibt neutral
                bez = neutraler_name(e.get("haendler_roh")) if e["_mehrdeutig"] else (a["bezeichnung"] or e["bezeichnung"])
                e.update(kategorie_id=a["kategorie_id"], bezeichnung=bez,
                         kategorisiert_durch="ki", ki_sicherheit=sicher,
                         pruefen=1 if (e["_mehrdeutig"] or sicher < SICHERHEIT_OHNE_PRUEFEN) else 0)
    for e in neue:
        e.pop("_mehrdeutig", None)
        if e.get("kategorie_id") is None:
            e["pruefen"] = 1
    return neue


# ---------------------------------------------------------------- Bargeldabhebungen
# Abhebungen sind keine Ausgaben: das Bargeld wird beim Ausgeben erfasst (Konto „Bargeld“).
BARGELD_MUSTER = re.compile(
    r"geldautomat|bargeld\s*-?\s*(aus|ab|bezug)|abhebung|auszahlung\s+(gaa|ga|geldautomat)\b|\bgaa\b|"
    r"\bga\s*-?\s*auszahlung|\batm\b|cash\s*withdrawal", re.I)


def bargeld_ignorieren():
    return db.einstellung("bargeld_ignorieren") != "0"


def ist_bargeldabhebung(typ="", *texte):
    """Trade Republic: eventType mit ATM (CARD_SUCCESSFUL_ATM_WITHDRAWAL); Banken: Buchungstext/Zweck."""
    if "ATM" in (typ or "").upper():
        return True
    return any(BARGELD_MUSTER.search(t or "") for t in texte)


# ---------------------------------------------------------------- Einnahmen
def einnahmen_erfassen():
    return db.einstellung("einnahmen_erfassen") != "0"


def einnahme_kategorie(*texte):
    """Einnahme-Kategorie, deren Begriffe in Absender/Verwendungszweck vorkommen (z. B. Familienkasse → Kindergeld)."""
    text = " ".join(t or "" for t in texte).lower()
    for k in db.q("SELECT id, name, begriffe FROM kategorien WHERE einnahme=1 AND archiviert=0 "
                  "AND COALESCE(begriffe,'')<>'' ORDER BY sortierung, id"):
        if any(b and b in text for b in (x.strip().lower() for x in k["begriffe"].split(","))):
            return k
    return None


def einnahme_absender(haendler_roh, kategorie, konto_id):
    """Woran eine Einnahme wiedererkannt wird: am Absender, und wo der nichts sagt („Zinsen“) am Konto."""
    n = normalisiere(haendler_roh)
    return f"abs:{n}" if n and n != normalisiere(kategorie) else f"konto:{konto_id or 0}"


def einnahme_name(k, haendler_roh, konto_id):
    """Bezeichnung einer neuen Einnahme: der Name, den der Nutzer diesem Absender gegeben hat, sonst die Kategorie."""
    r = db.q1("SELECT name FROM einnahme_quellen WHERE kategorie_id=? AND absender=?",
              (k["id"], einnahme_absender(haendler_roh, k["name"], konto_id))) or \
        db.q1("SELECT bezeichnung name FROM regeln WHERE muster=? AND kategorie_id=?", (normalisiere(haendler_roh), k["id"]))
    return (r and r["name"]) or k["name"]
