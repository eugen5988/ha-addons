"""Kontoumsätze aus einer CSV-Datei lesen – für die Durchsicht „Altbestand nachholen“, wenn die Bank per FinTS
nicht weit genug zurückliefert. Erkennt Banking4-Exporte (Mac/Windows) und die üblichen Bank-Exporte (DKB,
comdirect, Sparkassen u. a.) an den Spaltennamen; Trennzeichen, Zeichensatz und Zahlenformat werden erraten."""
import csv
import io
import re
from datetime import date

# Spaltennamen (klein, ohne Leerzeichen) je Feld – in dieser Reihenfolge bevorzugt
SPALTEN = {
    "datum": ["entrydate", "buchungsdatum", "buchungstag", "buchung", "datum", "bookingdate", "date",
              "valuedate", "wertstellung", "wertstellung(valuta)", "valuta", "valutadatum"],
    "betrag": ["value", "betrag", "betrag(€)", "betrag(eur)", "betragineur", "umsatzineur", "umsatz", "amount",
               "betrag(euro)", "soll/haben"],
    "gegenpartei": ["payeepayername", "empfänger/auftraggeber", "auftraggeber/empfänger", "name",
                    "beguenstigter/zahlungspflichtiger", "begünstigter/zahlungspflichtiger",
                    "auftraggeber/begünstigter", "auftraggeber/beguenstigter", "empfänger", "auftraggeber",
                    "zahlungsbeteiligter", "nameauftraggeber/empfänger", "counterpartyname", "payee"],
    "zweck": ["purpose", "verwendungszweck", "buchungstext", "beschreibung", "description", "memo", "text"],
    "buchungstext": ["umsatztyp", "vorgang", "buchungsart", "transactiontype", "umsatzart"],
    "iban": ["iban", "kontonummer/iban", "ibanzahlungsbeteiligter", "ibanauftraggeber/empfänger",
             "gegenkonto", "counterpartyiban"],
    "waehrung": ["currency", "währung", "waehrung"],
    "kategorie": ["category", "kategorie"],
    "status": ["status"],
}
# DKB (neues Format): getrennte Spalten für Zahler und Empfänger – je nach Vorzeichen die andere Seite
DKB_ZAHLER, DKB_EMPFAENGER = "zahlungspflichtige*r", "zahlungsempfänger*in"


def _norm(s):
    return re.sub(r"\s+", "", (s or "").strip().strip('"').lower())


def _text(raw):
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ValueError("Zeichensatz der Datei nicht erkannt")


def betrag_lesen(s):
    """„-1.234,56“, „1234.56“, „12,34 €“, „-0,42“ → float; leer → None."""
    s = (s or "").replace("\xa0", "").replace(" ", "").replace("€", "").replace("EUR", "").strip()
    if not s:
        return None
    neg = s.startswith("-") or s.endswith("-") or (s.startswith("(") and s.endswith(")"))
    s = s.strip("+-()")
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    elif s.count(".") >= 1 and len(s.split(".")[-1]) == 3 and s.split(".")[0] != "0":
        s = s.replace(".", "")  # „1.234“ = Tausender
    try:
        wert = float(s)
    except ValueError:
        return None
    return -wert if neg else wert


def datum_lesen(s):
    s = (s or "").strip()
    m = re.match(r"^(\d{1,2})\.(\d{1,2})\.(\d{2,4})", s)
    if m:
        t, mo, j = (int(x) for x in m.groups())
        j += 2000 if j < 100 else 0
    else:
        m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
        if not m:
            return None
        j, mo, t = (int(x) for x in m.groups())
    try:
        return date(j, mo, t).isoformat()
    except ValueError:
        return None


def _spalte(kopf, feld, belegt=()):
    for name in SPALTEN[feld]:
        if name in kopf and kopf.index(name) not in belegt:
            return kopf.index(name)
    return None


def lesen(raw):
    """→ (umsaetze, info). umsaetze: [{datum, betrag_konto, waehrung, gegenpartei, zweck, buchungstext,
    iban_gegen, art_vorgabe}], info: {format, zeilen, von, bis, uebersprungen}."""
    text = _text(raw)
    probe = "\n".join(text.splitlines()[:40])
    try:
        trenner = csv.Sniffer().sniff(probe, delimiters=";,\t").delimiter
    except csv.Error:
        trenner = ";"
    zeilen = list(csv.reader(io.StringIO(text), delimiter=trenner))
    # Kopfzeile suchen (manche Banken schreiben Kontoinfos davor)
    for start, z in enumerate(zeilen[:40]):
        kopf = [_norm(x) for x in z]
        if _spalte(kopf, "datum") is not None and (_spalte(kopf, "betrag") is not None):
            break
    else:
        raise ValueError("Keine Spalten für Datum und Betrag gefunden – ist das ein Umsatz-Export?")
    i_datum, i_betrag = _spalte(kopf, "datum"), _spalte(kopf, "betrag")
    i_zweck = _spalte(kopf, "zweck")
    i_gegen = _spalte(kopf, "gegenpartei")
    i_text = _spalte(kopf, "buchungstext", belegt=(i_zweck,))
    i_iban, i_wae = _spalte(kopf, "iban"), _spalte(kopf, "waehrung")
    i_kat, i_status = _spalte(kopf, "kategorie"), _spalte(kopf, "status")
    i_zahler = kopf.index(DKB_ZAHLER) if DKB_ZAHLER in kopf else None
    i_empf = kopf.index(DKB_EMPFAENGER) if DKB_EMPFAENGER in kopf else None
    fmt = ("Banking4" if "payeepayername" in kopf else "DKB" if i_empf is not None
           else "comdirect" if "umsatzineur" in kopf else "CSV")

    def feld(z, i):
        return re.sub(r"\s+", " ", z[i]).strip() if i is not None and i < len(z) else ""

    umsaetze, uebersprungen = [], 0
    for z in zeilen[start + 1:]:
        if not any(x.strip() for x in z):
            continue
        tag, wert = datum_lesen(feld(z, i_datum)), betrag_lesen(feld(z, i_betrag))
        if not tag or not wert or "vorgemerkt" in feld(z, i_status).lower():
            uebersprungen += 1  # Summenzeilen, vorgemerkte Umsätze, leere Beträge
            continue
        gegen = feld(z, i_gegen)
        if i_zahler is not None or i_empf is not None:
            gegen = feld(z, i_empf if wert < 0 else i_zahler) or gegen
        kat = feld(z, i_kat).lower()
        umsaetze.append({
            "datum": tag, "betrag_konto": round(wert, 2), "waehrung": (feld(z, i_wae) or "EUR").upper()[:3],
            "gegenpartei": gegen[:120], "zweck": feld(z, i_zweck)[:300], "buchungstext": feld(z, i_text)[:80],
            "iban_gegen": feld(z, i_iban).replace(" ", "").upper(),
            # Banking4-Kategorie „Umbuchung“: Geld zwischen eigenen Konten
            "art_vorgabe": "umbuchung" if kat == "umbuchung" or kat.startswith("umbuchung") else None,
        })
    if not umsaetze:
        raise ValueError("Keine Umsätze in der Datei gefunden")
    tage = sorted(u["datum"] for u in umsaetze)
    return umsaetze, {"format": fmt, "zeilen": len(umsaetze), "von": tage[0], "bis": tage[-1],
                      "uebersprungen": uebersprungen}
