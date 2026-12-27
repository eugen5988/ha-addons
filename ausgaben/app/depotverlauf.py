"""Früheren Wert des Depots nachrechnen.

Trade Republic liefert keinen Verlauf des Depotwerts. Bekannt sind der heutige Bestand, alle Käufe und Verkäufe (Betrag und
Zeitpunkt aus der Zeitleiste, Stückzahl aus der Abrechnung) und der Kursverlauf je Wertpapier. Daraus folgt rückwärts der
Bestand an jedem Tag. Fehlt die Stückzahl oder passt sie nicht zum Kurs (Aktiensplit: Kurse sind bereinigt, alte Stückzahlen
nicht), wird sie aus Betrag ÷ Tageskurs geschätzt. Das Ergebnis bleibt eine Näherung (Tagesschlusskurse).
Bestand ohne bekannten Kauf wird nie zurückgeschrieben: lieber fehlt etwas, als dass ein Vermögen erscheint, das es nie gab.
"""
import re
from bisect import bisect_right
from datetime import datetime, timedelta

ISIN = re.compile(r"\b[A-Z]{2}[A-Z0-9]{9}\d\b")
HANDEL = {"ACQUISITION_TRADE_PERK", "BENEFITS_SAVEBACK_EXECUTION", "SAVEBACK_AGGREGATE", "BENEFITS_SPARE_CHANGE_EXECUTION",
          "IPO_TRADE_EXECUTED", "ORDER_EXECUTED", "SAVINGS_PLAN_EXECUTED", "SAVINGS_PLAN_INVOICE_CREATED",
          "SPARE_CHANGE_AGGREGATE", "TRADE_CORRECTED", "TRADE_INVOICE", "TRADING_SAVINGSPLAN_EXECUTED", "TRADING_TRADE_EXECUTED"}
BONUS = {"ACQUISITION_TRADE_PERK", "BENEFITS_SAVEBACK_EXECUTION", "SAVEBACK_AGGREGATE"}  # immer ein Kauf, egal welches Vorzeichen
HANDEL_TEXT = re.compile(r"kauforder|verkaufsorder|buy-order|sell-order|verkauf-order|sparplan ausgeführt|round up|saveback", re.I)
ZUGANG_TEXT = re.compile(r"aktien erhalten", re.I)
ABGANG_TEXT = re.compile(r"aktien übertragen", re.I)
TILGUNG_TEXT = re.compile(r"^(tilgung|rückzahlung|fälligkeit)", re.I)  # Anleihe läuft aus: wie ein Verkauf
REST = 0.03  # so viel eines Kaufs darf beim Zurückrechnen als Rundungsrest verschwinden


def _zeitpunkt(ts):
    t = datetime.fromisoformat(re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", ts.replace("Z", "+00:00")))
    return t.astimezone().replace(tzinfo=None) if t.tzinfo else t


def handel(items, abbruch=()):
    """Aus den Ereignissen der Zeitleiste, älteste zuerst: [(tag, isin, betrag, stück)]. betrag: Kauf negativ, Verkauf positiv,
    None = Übertragung ohne Geld. stück: immer positiv, None = unbekannt; bei Übertragungen mit Vorzeichen."""
    aus = {}
    for it in items:
        isin = ISIN.search(str(it.get("icon") or ""))
        if not isin or it.get("deleted") or it.get("hidden") or (it.get("status") or "").upper() in abbruch:
            continue
        typ, unter = str(it.get("eventType") or "").upper(), str(it.get("subtitle") or "")
        wert, stueck, zeit = (it.get("amount") or {}).get("value"), it.get("stueck"), _zeitpunkt(it["timestamp"])
        tag = zeit.date().isoformat()
        if typ == "SSP_SECURITIES_TRANSFER_INCOMING" or ZUGANG_TEXT.search(unter):
            g = (tag, isin[0], None, stueck)
        elif ABGANG_TEXT.search(unter):
            if not stueck:
                continue
            g = (tag, isin[0], None, -stueck)
        elif (typ in HANDEL or HANDEL_TEXT.search(unter) or TILGUNG_TEXT.search(unter)) and isinstance(wert, (int, float)) and wert:
            g = (tag, isin[0], -abs(float(wert)) if typ in BONUS or "saveback" in unter.lower() else float(wert), stueck)
        else:
            continue
        aus[it.get("id") or len(aus)] = (zeit, g)
    return [g for _, g in sorted(aus.values(), key=lambda x: x[0])]


def braucht_abrechnung(items, abbruch=()):
    """Ereignisse, deren Stückzahl in der Abrechnung steht."""
    return [it for it in items if handel([it], abbruch)]


def kursreihe(antworten):
    """Antworten auf aggregateHistoryLight → [(tag, kurs)]. Feinere Reihen gehen vor: Tageskurse, davor Wochenkurse."""
    aus = {}
    for a in sorted(antworten, key=lambda a: float(a.get("resolution") or 0)):
        # Der Zeitstempel ist der Beginn des Abschnitts, der Schlusskurs gilt an dessen Ende (Woche: Freitag)
        spaeter = timedelta(milliseconds=float(a.get("resolution") or 0) * 4 / 7) if float(a.get("resolution") or 0) > 2 * 864e5 else timedelta()
        ab, neu = min(aus, default="9999"), {}
        for x in a.get("aggregates") or []:
            kurs = float(x.get("close") or 0)
            tag = (datetime.fromtimestamp(x["time"] / 1000) + spaeter).date().isoformat()
            if kurs > 0 and tag < ab:
                neu[tag] = kurs
        aus.update(neu)
    return sorted(aus.items())


def _stueck(betrag, stueck, reihe, tag):
    """Veränderung des Bestands durch ein Geschäft; None = Zugang mit unbekannter Stückzahl."""
    if betrag is None:
        return stueck
    geschaetzt = -betrag / _am(reihe, tag)
    if stueck and 0.7 <= stueck / abs(geschaetzt) <= 1.4:
        return stueck if betrag < 0 else -stueck
    return geschaetzt


def _bestaende(bestand, geschaeft):
    """→ ([(ab_tag, stück)] mit dem Bestand am Ende des Tages, ungeklärter Rest). Rückwärts vom heutigen Bestand aus.
    geschaeft: [(tag, stück ±)] in zeitlicher Reihenfolge, None = Zugang mit unbekannter Stückzahl."""
    kauf = sum(n for _, n in geschaeft if n and n > 0)
    verkauf = -sum(n for _, n in geschaeft if n and n < 0)
    # Kleine Abweichungen kommen aus der Schätzung: Käufe bzw. Verkäufe so strecken, dass der heutige Bestand herauskommt
    f_kauf = f_verkauf = 1
    if kauf and not verkauf and abs(kauf - bestand) <= 0.15 * bestand:
        f_kauf = bestand / kauf
    elif verkauf and kauf > bestand and abs(kauf - bestand - verkauf) <= 0.15 * verkauf:
        f_verkauf = (kauf - bestand) / verkauf
    stufen, n, zugang = {}, bestand, None
    for tag, stueck in reversed(geschaeft):
        if stueck is None:
            zugang = tag
            continue
        stufen.setdefault(tag, n)  # mehrere Geschäfte an einem Tag: Es zählt der Stand nach dem letzten
        n -= stueck * (f_kauf if stueck > 0 else f_verkauf)
        if n < REST * abs(stueck):
            n = 0
    if n and zugang:
        stufen.setdefault(zugang, n)
        n = 0
    return sorted(stufen.items()), n


def nachrechnen(bestand, geschaefte, kurse, letzte_kurse, bis):
    """→ ({tag: wert}, Wertpapiere ohne Kursverlauf, Wertpapiere mit ungeklärtem Bestand). bestand: {isin: stück},
    kurse: {isin: [(tag, kurs)]}, letzte_kurse: {isin: kurs} als Ersatz. `bis` = erster echt erfasster Tag (nicht enthalten)."""
    reihen, stufen, ohne, unklar = {}, {}, 0, 0
    for isin in set(bestand) | {g[1] for g in geschaefte}:
        reihe = kurse.get(isin)
        if not reihe:
            ohne += 1
            if not letzte_kurse.get(isin):
                continue
            reihe = [("0000", letzte_kurse[isin])]
        r = reihen[isin] = ([t for t, _ in reihe], [k for _, k in reihe])
        meine = [(t, _stueck(b, n, r, t)) for t, i, b, n in geschaefte if i == isin]
        stufen[isin], rest = _bestaende(bestand.get(isin, 0), meine)
        if rest > 0.05 * max([bestand.get(isin, 0)] + [abs(n) for _, n in meine if n]):
            unklar += 1
    erster = min((s[0][0] for s in stufen.values() if s), default="9999")
    aus = {}
    for tag in sorted({t for r in reihen.values() for t in r[0] if erster <= t < bis}):
        wert = 0
        for isin, s in stufen.items():
            i = bisect_right(s, tag, key=lambda x: x[0])
            wert += s[i - 1][1] * _am(reihen[isin], tag) if i else 0
        aus[tag] = round(wert, 2)
    return aus, ohne, unklar


def _am(reihe, tag):
    """Letzter Kurs bis zu diesem Tag; vor Beginn der Reihe der erste."""
    return reihe[1][max(0, bisect_right(reihe[0], tag) - 1)]
