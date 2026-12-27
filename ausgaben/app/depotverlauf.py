"""Früheren Wert des Depots nachrechnen.

Trade Republic liefert keinen Verlauf des Depotwerts. Bekannt sind der heutige Bestand, alle Käufe und Verkäufe (Betrag und
Tag aus der Zeitleiste) und der Kursverlauf je Wertpapier. Daraus folgt rückwärts der Bestand an jedem Tag. Die Stückzahl
eines Kaufs steht nicht in der Zeitleiste und wird aus Betrag ÷ Tageskurs geschätzt – das Ergebnis ist also eine Näherung.
Kurse sind um Aktiensplits bereinigt, die geschätzten Stückzahlen passen damit zum heutigen Bestand.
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


def handel(items, abbruch=()):
    """Aus den Ereignissen der Zeitleiste: [(tag, isin, betrag)] – Kauf negativ, Verkauf positiv, None = Zugang ohne Geld."""
    aus = []
    for it in items:
        isin = ISIN.search(str(it.get("icon") or ""))
        if not isin or it.get("deleted") or it.get("hidden") or (it.get("status") or "").upper() in abbruch:
            continue
        typ, unter = str(it.get("eventType") or "").upper(), str(it.get("subtitle") or "")
        wert, tag = (it.get("amount") or {}).get("value"), str(it.get("timestamp") or "")[:10]
        if typ == "SSP_SECURITIES_TRANSFER_INCOMING" or ZUGANG_TEXT.search(unter):
            aus.append((tag, isin[0], None))
        elif (typ in HANDEL or HANDEL_TEXT.search(unter)) and isinstance(wert, (int, float)) and wert:
            aus.append((tag, isin[0], -abs(float(wert)) if typ in BONUS or "saveback" in unter.lower() else float(wert)))
    return sorted(aus, key=lambda h: h[0])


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


def _bestaende(bestand, geschaeft, erster_tag):
    """Bestand eines Wertpapiers: [(ab_tag, stück)], rückwärts vom heutigen aus. geschaeft: [(tag, stück ±)], None = Zugang."""
    kauf = sum(n for _, n in geschaeft if n and n > 0)
    verkauf = -sum(n for _, n in geschaeft if n and n < 0)
    # Kleine Abweichungen kommen aus der Schätzung: Käufe bzw. Verkäufe so strecken, dass der heutige Bestand herauskommt
    f_kauf = f_verkauf = 1
    if kauf and not verkauf and abs(kauf - bestand) <= 0.15 * bestand:
        f_kauf = bestand / kauf
    elif verkauf and kauf > bestand and abs(kauf - bestand - verkauf) <= 0.25 * verkauf:
        f_verkauf = (kauf - bestand) / verkauf
    stufen, n = [], bestand
    for tag, stueck in reversed([g for g in geschaeft if g[1]]):
        stufen.append((tag, n))
        n = max(0, n - stueck * (f_kauf if stueck > 0 else f_verkauf))
    if n > 1e-6 * max(1, bestand):  # war vor dem ersten Geschäft schon da: ab der Übertragung, sonst ab Kontoeröffnung
        stufen.append((next((t for t, s in geschaeft if s is None), erster_tag), n))
    return sorted(stufen, key=lambda s: s[0])


def nachrechnen(bestand, geschaefte, kurse, letzte_kurse, erster_tag, bis):
    """→ ({tag: wert}, Anzahl der Wertpapiere ohne Kursverlauf). bestand: {isin: stück}, kurse: {isin: [(tag, kurs)]},
    letzte_kurse: {isin: kurs} als Ersatz. `bis` = erster Tag, der schon echt erfasst ist (nicht mehr enthalten)."""
    reihen, stufen, ohne = {}, {}, 0
    for isin in set(bestand) | {h[1] for h in geschaefte}:
        reihe = kurse.get(isin)
        if not reihe:
            ohne += 1
            if not letzte_kurse.get(isin):
                continue
            reihe = [("0000", letzte_kurse[isin])]
        reihen[isin] = ([t for t, _ in reihe], [k for _, k in reihe])
        stufen[isin] = _bestaende(bestand.get(isin, 0), [(t, None if b is None else -b / _am(reihen[isin], t))
                                                         for t, i, b in geschaefte if i == isin], erster_tag)
    tage = sorted({t for isin in reihen for t in reihen[isin][0] if erster_tag <= t < bis})
    aus = {}
    for tag in tage:
        wert = 0
        for isin, s in stufen.items():
            i = bisect_right(s, tag, key=lambda x: x[0])
            wert += s[i - 1][1] * _am(reihen[isin], tag) if i else 0
        if wert > 0 or aus:
            aus[tag] = round(wert, 2)
    return aus, ohne


def _am(reihe, tag):
    """Letzter Kurs bis zu diesem Tag; vor Beginn der Reihe der erste."""
    return reihe[1][max(0, bisect_right(reihe[0], tag) - 1)]
