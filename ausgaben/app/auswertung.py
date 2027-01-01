"""Summen, Zeitreihen, Kategorien-Auswertung und die Sensoren fuer Home Assistant."""
import logging
import os
import re
from datetime import date, timedelta

import httpx

from . import db, kategorisierung
from .einstellungen import optionen

log = logging.getLogger("ausgaben.ha")
BETRAG = "COALESCE(e.betrag_eur, 0) * COALESCE(e.anteil, 1)"


# Kategorien mit „In Auswertungen ausblenden“ zählen in Übersicht, Verlauf und Sensoren nicht mit
# und Einnahme-Kategorien (Gehalt …) sind nie Ausgaben
OHNE_AUSGEBLENDETE = ("(e.kategorie_id IS NULL OR e.kategorie_id NOT IN "
                      "(SELECT id FROM kategorien WHERE ausblenden=1 OR einnahme=1))")
OHNE_EINNAHMEN = "(e.kategorie_id IS NULL OR e.kategorie_id NOT IN (SELECT id FROM kategorien WHERE einnahme=1))"
NUR_EINNAHMEN = "e.kategorie_id IN (SELECT id FROM kategorien WHERE einnahme=1)"


_DATUM = r"(?:\d{1,2}\.\d{1,2}\.(?:\d{4}|\d{2})|\d{1,2}[./]\d{4}|\d{4}-\d{2}(?:-\d{2})?|(?:19|20)\d{2})"  # … Jahr allein
_ZEITRAUM = re.compile(rf"(?<![\w.]){_DATUM}(?:\s*(?:-|–|—|bis)\s*{_DATUM})?(?![\w.])", re.I)
_PHRASE = re.compile(r'["„“”«»]([^"„“”«»]+)["„“”«»]')


def _tag_spanne(text):
    """'22.02.2023' → (2023-02-22, 2023-02-22); '02.2023' / '2023-02' → ganzer Monat; None wenn ungültig."""
    text = text.replace("/", ".")
    if re.fullmatch(r"\d{4}", text):  # ganzes Jahr
        return date(int(text), 1, 1), date(int(text), 12, 31)
    try:
        if "-" in text:
            teile = [int(x) for x in text.split("-")]
            if len(teile) == 3:
                d = date(*teile)
                return d, d
            j, m = teile
        else:
            teile = [int(x) for x in text.split(".")]
            if len(teile) == 3:
                t, m, j = teile
                d = date(j + 2000 if j < 100 else j, m, t)
                return d, d
            m, j = teile
        anfang = date(j, m, 1)
        ende = (anfang.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        return anfang, ende
    except (ValueError, TypeError):
        return None


# Betrag mit Euro-Zeichen = genaue Betragssuche: „22€“, „22 €“, „€22“, „22,50 EUR“ (auch in Anführungszeichen)
_BETRAG = re.compile(r"(?<![\w.,])(?:€\s*(\d+(?:[.,]\d{1,2})?)|(\d+(?:[.,]\d{1,2})?)\s*(?:€|eur\b|euro\b))", re.I)


# Monatsnamen: „März 2024“, „Mär 2024“, „maerz 24“ → 03.2024; ganzer Name allein („März“) = letzter März bis heute
_MONATSNAMEN = [("januar", "jan"), ("februar", "feb"), ("märz|maerz|marz", "mär|mrz|mar"), ("april", "apr"), ("mai", "mai"),
                ("juni", "jun"), ("juli", "jul"), ("august", "aug"), ("september", "sept|sep"), ("oktober", "okt"),
                ("november", "nov"), ("dezember", "dez")]
_MONAT_JAHR = re.compile(r"(?<![\w.])(" + "|".join(f"{v}|{k}" for v, k in _MONATSNAMEN) + r")\.?\s+((?:19|20)?\d{2})(?![\w.])", re.I)
_MONAT_ALLEIN = re.compile(r"(?<![\w.])(" + "|".join(v for v, _ in _MONATSNAMEN) + r")(?![\w.])", re.I)


def _monatsnummer(name):
    name = name.lower()
    return next(i for i, (v, k) in enumerate(_MONATSNAMEN, 1) if re.fullmatch(f"{v}|{k}", name))


def _monatsnamen_ersetzen(q, heute=None):
    def mit_jahr(m):
        j = int(m.group(2))
        return f"{_monatsnummer(m.group(1)):02d}.{j + 2000 if j < 100 else j}"

    def allein(m):
        h = heute or date.today()
        n = _monatsnummer(m.group(1))
        return f"{n:02d}.{h.year if n <= h.month else h.year - 1}"
    return _MONAT_ALLEIN.sub(allein, _MONAT_JAHR.sub(mit_jahr, q))


def suche_zerlegen(q):
    """Suchtext → (von, bis, titel, worte, betraege). Betrag mit € („22€“) sucht genau diesen Betrag (ohne Vorzeichen). Datum „22.02.2023“, Zeitraum „22.02.2023 - 25.02.2023“ (auch „bis“),
    Monat „02.2023“; Text in Anführungszeichen sucht nur in der Bezeichnung; der Rest wie bisher (Wörter, Betrag)."""
    q = str(q or "")
    teile = re.split(r'(["„“”«»][^"„“”«»]+["„“”«»])', q)  # Monatsnamen nicht in Anführungszeichen ersetzen
    q = "".join(t if i % 2 else _monatsnamen_ersetzen(t) for i, t in enumerate(teile))
    q = _PHRASE.sub(lambda m: m.group(1) if _BETRAG.fullmatch(m.group(1).strip()) else m.group(0), q)  # "22€" → 22€
    betraege = [float((m.group(1) or m.group(2)).replace(",", ".")) for m in _BETRAG.finditer(q)]
    q = _BETRAG.sub(" ", q)
    titel = [t.strip() for t in _PHRASE.findall(q) if t.strip()]
    q = _PHRASE.sub(" ", q)
    von = bis = None
    rest = q
    for m in _ZEITRAUM.finditer(q):
        teile = re.split(r"\s*(?:-|–|—|bis)\s*(?=\d)", m.group(0), flags=re.I) if not re.fullmatch(r"\d{4}-\d{2}(-\d{2})?", m.group(0)) else [m.group(0)]
        spannen = [_tag_spanne(t) for t in teile]
        if None in spannen:
            continue
        a, b = spannen[0][0], spannen[-1][1]
        if a > b:
            a, b = spannen[-1][0], spannen[0][1]
        von, bis = min(von or a, a), max(bis or b, b)
        rest = rest.replace(m.group(0), " ", 1)
    return (von.isoformat() if von else None, bis.isoformat() if bis else None, titel, rest.split(), betraege)


# Woher ein Eintrag stammt (Filter „Herkunft“); CSV-Importe sind Bank-Einträge mit Referenz „datei…“
HERKUNFT = {
    "hand": "(COALESCE(e.quelle, 'manuell') NOT IN ('next', 'tr', 'bank'))",
    "next": "e.quelle = 'next'",
    "tr": "e.quelle = 'tr'",
    "bank": "(e.quelle = 'bank' AND COALESCE(e.quelle_ref, '') NOT LIKE 'datei%')",
    "csv": "(e.quelle = 'bank' AND e.quelle_ref LIKE 'datei%')",
}


def filter_sql(p):
    """Baut WHERE-Klausel aus Filterparametern (dict). auswertung=1: ausgeblendete Kategorien weglassen,
    außer eine Kategorie ist ausdrücklich gewählt."""
    w, a = ["1=1"], []
    if p.get("auswertung") in ("1", 1, True, "true") and not p.get("kategorie"):
        w.append(OHNE_AUSGEBLENDETE)
    if p.get("einnahmen") in ("0", 0, False, "false") and not p.get("kategorie"):
        w.append(OHNE_EINNAHMEN)  # Einträge-Liste ohne Einnahmen (Einstellung)
    if p.get("von"):
        w.append("e.datum >= ?"); a.append(p["von"][:10])
    if p.get("bis"):
        w.append("e.datum < date(?, '+1 day')"); a.append(p["bis"][:10])
    if p.get("kategorie"):
        ids = [int(i) for i in str(p["kategorie"]).split(",") if i]
        w.append(f"e.kategorie_id IN ({','.join('?' * len(ids))})"); a += ids
    if p.get("konto"):
        w.append("e.konto_id = ?"); a.append(int(p["konto"]))
    if p.get("herkunft") in HERKUNFT:
        w.append(HERKUNFT[p["herkunft"]])
    if p.get("pruefen") in ("1", 1, True, "true"):
        w.append("e.pruefen = 1")
    if p.get("offen") in ("1", 1, True, "true"):
        w.append("e.offen = 1")
    if p.get("ohne_kategorie") in ("1", 1, True, "true"):
        w.append("e.kategorie_id IS NULL")
    q_von, q_bis, titel, worte, betraege = suche_zerlegen(p.get("q"))
    for b in betraege:
        w.append("ABS(ABS(e.betrag) - ?) < 0.005"); a.append(b)
    if q_von:
        w.append("e.datum >= ?"); a.append(q_von)
    if q_bis:
        w.append("e.datum < date(?, '+1 day')"); a.append(q_bis)
    for t in titel:
        w.append("e.bezeichnung LIKE ?"); a.append(f"%{t}%")
    if worte:
        for wort in worte:
            muster = f"%{wort}%"
            teil = "(e.bezeichnung LIKE ? OR e.notiz LIKE ? OR e.haendler_roh LIKE ? OR k.name LIKE ?"
            werte = [muster] * 4
            try:
                zahl = float(wort.replace(",", "."))
                teil += " OR ABS(e.betrag - ?) < 0.005"
                werte.append(zahl)
            except ValueError:
                pass
            w.append(teil + ")"); a += werte
    if p.get("min") not in (None, ""):
        w.append(f"{BETRAG} >= ?"); a.append(float(p["min"]))
    if p.get("max") not in (None, ""):
        w.append(f"{BETRAG} <= ?"); a.append(float(p["max"]))
    if p.get("waehrung"):
        w.append("e.waehrung = ?"); a.append(p["waehrung"])
    return " AND ".join(w), a


BASIS_SELECT = (
    "SELECT e.*, k.name kategorie, k.icon kategorie_icon, k.farbe kategorie_farbe, ko.name konto "
    "FROM eintraege e LEFT JOIN kategorien k ON k.id=e.kategorie_id LEFT JOIN konten ko ON ko.id=e.konto_id "
)


def summe(von, bis, extra=""):
    r = db.q1(f"SELECT COALESCE(SUM({BETRAG}),0) s, COUNT(*) n FROM eintraege e WHERE e.datum >= ? "
              f"AND e.datum < date(?, '+1 day') AND {OHNE_AUSGEBLENDETE} {extra}", (von, bis))
    return round(r["s"], 2), r["n"]


def zeitreihe(p, einheit):
    where, args = filter_sql({**p, "auswertung": 1})
    gruppe = {
        "tag": "date(e.datum)",
        "woche": "date(e.datum, 'weekday 0', '-6 days')",
        "monat": "strftime('%Y-%m', e.datum)",
        "jahr": "strftime('%Y', e.datum)",
    }[einheit]
    return db.q(
        f"SELECT {gruppe} periode, ROUND(SUM({BETRAG}),2) summe, COUNT(*) anzahl "
        f"FROM eintraege e LEFT JOIN kategorien k ON k.id=e.kategorie_id WHERE {where} "
        f"GROUP BY periode ORDER BY periode", args)


def suchverlauf(p, einheit="monat"):
    """Treffer der Einträge-Liste je Monat (oder Tag): dieselben Filter und dieselbe Rechnung wie dort, also auch mit
    ausgeblendeten Kategorien; Einnahmen getrennt (positiv)."""
    where, args = filter_sql(p)
    gruppe = {"tag": "date(e.datum)", "monat": "strftime('%Y-%m', e.datum)"}[einheit]
    return db.q(
        f"SELECT {gruppe} periode, ROUND(SUM(CASE WHEN {NUR_EINNAHMEN} THEN 0 ELSE {BETRAG} END),2) ausgaben, "
        f"ROUND(SUM(CASE WHEN {NUR_EINNAHMEN} THEN -COALESCE(e.betrag_eur,0) ELSE 0 END),2) einnahmen, "
        f"COUNT(*) anzahl, SUM(CASE WHEN {NUR_EINNAHMEN} THEN 1 ELSE 0 END) anzahl_ein "
        f"FROM eintraege e LEFT JOIN kategorien k ON k.id=e.kategorie_id WHERE {where} GROUP BY periode ORDER BY periode", args)


def einnahmen(von, bis, einheit="monat"):
    """Einnahmen im Zeitraum: Summe, je Kategorie und je Monat/Jahr (positiv gerechnet)."""
    gruppe = {"monat": "strftime('%Y-%m', e.datum)", "jahr": "strftime('%Y', e.datum)"}[einheit]
    basis = (f"FROM eintraege e JOIN kategorien k ON k.id=e.kategorie_id WHERE {NUR_EINNAHMEN} "
             "AND e.datum >= ? AND e.datum < date(?, '+1 day')")
    kats = db.q(f"SELECT k.id, k.name, k.icon, k.farbe, ROUND(-SUM(COALESCE(e.betrag_eur,0)),2) summe, COUNT(*) anzahl "
                f"{basis} GROUP BY k.id ORDER BY summe DESC", (von, bis))
    reihe = db.q(f"SELECT {gruppe} periode, ROUND(-SUM(COALESCE(e.betrag_eur,0)),2) summe {basis} "
                 "GROUP BY periode ORDER BY periode", (von, bis))
    return {"gesamt": round(sum(k["summe"] or 0 for k in kats), 2), "kategorien": kats, "reihe": reihe}


def _einnahmen_zeilen(von="0000", bis="9999-12-30"):
    """Einnahmen mit ihrer Quelle: eigener Name („Gehalt Firma A“), sonst Absender, sonst Konto."""
    zeilen = db.q("SELECT e.id, e.datum, -COALESCE(e.betrag_eur,0) betrag, e.bezeichnung, e.haendler_roh, e.konto_id, e.kategorie_id, "
                  "k.name kategorie, ko.name konto FROM eintraege e JOIN kategorien k ON k.id=e.kategorie_id "
                  f"LEFT JOIN konten ko ON ko.id=e.konto_id WHERE {NUR_EINNAHMEN} AND substr(e.datum,1,10) BETWEEN ? AND ? "
                  "ORDER BY e.datum, e.id", (von, bis))
    for z in zeilen:
        name, norm = (z["bezeichnung"] or "").strip(), kategorisierung.normalisiere
        z["absender"] = kategorisierung.einnahme_absender(z["haendler_roh"], z["kategorie"], z["konto_id"])
        if name and norm(name) != norm(z["kategorie"]):
            art, z["benannt"] = f"name:{name.lower()}", True
        else:
            art, z["benannt"] = z["absender"], False
            name = (z["haendler_roh"] or "").strip() if art.startswith("abs:") else z["konto"] or "Ohne Angabe"
        z["quelle"], z["name"] = f"{z['kategorie_id']}|{art}", name
    return zeilen


def einnahmen_verlauf(von, bis, einheit="monat"):
    """Einnahmen je Monat/Jahr und Quelle, dazu je Quelle Summe, Anzahl und letzte Zahlung."""
    reihe, quellen = {}, {}
    for z in _einnahmen_zeilen(von, bis):
        p = (z["datum"][:4 if einheit == "jahr" else 7], z["quelle"])
        r = reihe.setdefault(p, {"periode": p[0], "quelle": p[1], "summe": 0, "anzahl": 0})
        q = quellen.setdefault(z["quelle"], {"quelle": z["quelle"], "kategorie_id": z["kategorie_id"], "summe": 0, "anzahl": 0, "absender": []})
        q.update(name=z["name"], benannt=z["benannt"], letzte={"datum": z["datum"][:10], "betrag": round(z["betrag"], 2)})
        roh = (z["haendler_roh"] or "").strip()
        if roh and roh not in q["absender"]:
            q["absender"] = (q["absender"] + [roh])[-3:]
        for x in (r, q):
            x["summe"] = round(x["summe"] + z["betrag"], 2); x["anzahl"] += 1
    return {"reihe": list(reihe.values()), "quellen": sorted(quellen.values(), key=lambda q: -q["summe"])}


def einnahme_quelle_benennen(quelle, name):
    """Allen Einnahmen einer Quelle einen Namen geben und ihn für künftige merken. Gibt den Stand davor zurück."""
    zeilen = [z for z in _einnahmen_zeilen() if z["quelle"] == quelle]
    if not zeilen:
        raise KeyError("Quelle nicht gefunden")
    kid, absender = zeilen[0]["kategorie_id"], sorted({z["absender"] for z in zeilen})
    alt = {r["absender"]: r["name"] for r in db.q("SELECT absender, name FROM einnahme_quellen WHERE kategorie_id=?", (kid,))}

    def schreiben(c):
        c.executemany("UPDATE eintraege SET bezeichnung=?, geaendert=? WHERE id=?", [(name, db.jetzt_iso(), z["id"]) for z in zeilen])
        c.executemany("INSERT OR REPLACE INTO einnahme_quellen(kategorie_id, absender, name) VALUES (?,?,?)", [(kid, a, name) for a in absender])

    db.transaktion(schreiben)
    return {"anzahl": len(zeilen), "vorher": [[z["id"], z["bezeichnung"]] for z in zeilen],
            "quellen": [[kid, a, alt.get(a)] for a in absender]}


def einnahme_quelle_zurueck(vorher, quellen):
    def schreiben(c):
        c.executemany("UPDATE eintraege SET bezeichnung=? WHERE id=?", [(n, int(i)) for i, n in vorher])
        for kid, a, name in quellen:
            c.execute("DELETE FROM einnahme_quellen WHERE kategorie_id=? AND absender=?", (kid, a))
            if name:
                c.execute("INSERT INTO einnahme_quellen(kategorie_id, absender, name) VALUES (?,?,?)", (kid, a, name))
    db.transaktion(schreiben)
    return {"anzahl": len(vorher)}


def nach_kategorien(p):
    where, args = filter_sql({**p, "auswertung": 1})
    zeilen = db.q(
        f"SELECT e.kategorie_id id, COALESCE(k.name,'Ohne Kategorie') name, COALESCE(k.icon,'❔') icon, "
        f"COALESCE(k.farbe,'#9AA3AE') farbe, ROUND(SUM({BETRAG}),2) summe, COUNT(*) anzahl "
        f"FROM eintraege e LEFT JOIN kategorien k ON k.id=e.kategorie_id WHERE {where} "
        f"GROUP BY e.kategorie_id ORDER BY summe DESC", args)
    gesamt = sum(z["summe"] or 0 for z in zeilen)
    for z in zeilen:
        z["anteil"] = round((z["summe"] or 0) / gesamt * 100, 1) if gesamt else 0
    return {"gesamt": round(gesamt, 2), "kategorien": zeilen}


def kennzahlen():
    heute = date.today()
    wochenstart = heute - timedelta(days=heute.weekday())
    monatsstart = heute.replace(day=1)
    vormonat_ende = monatsstart - timedelta(days=1)
    vormonat_start = vormonat_ende.replace(day=1)
    vormonat_bis_tag = min(heute.day, vormonat_ende.day)
    jahresstart = heute.replace(month=1, day=1)
    i = date.isoformat
    return {
        "heute": summe(i(heute), i(heute))[0],
        "woche": summe(i(wochenstart), i(heute))[0],
        "monat": summe(i(monatsstart), i(heute)),
        "vormonat": summe(i(vormonat_start), i(vormonat_ende))[0],
        "vormonat_bis_heute": summe(i(vormonat_start), i(vormonat_start.replace(day=vormonat_bis_tag)))[0],
        "jahr": summe(i(jahresstart), i(heute))[0],
        "pruefen": db.q1("SELECT COUNT(*) n FROM eintraege WHERE pruefen=1")["n"],
        "offen": db.q1("SELECT COUNT(*) n FROM eintraege WHERE offen=1")["n"],
        "monatsstart": i(monatsstart),
        "heute_datum": i(heute),
    }


# ---------------------------------------------------------------- Home Assistant

def _ha(pfad, json_daten):
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        return
    try:
        httpx.post(f"http://supervisor/core/api/{pfad}", json=json_daten,
                   headers={"Authorization": f"Bearer {token}"}, timeout=10).raise_for_status()
    except Exception as e:  # noqa: BLE001
        log.info("HA-Aufruf %s fehlgeschlagen: %s", pfad, e)


def sensoren_senden():
    praefix = optionen().get("sensor_praefix") or "allgemein_finanzen_ausgaben"
    k = kennzahlen()
    monat_summe, monat_anzahl = k["monat"]
    top = nach_kategorien({"von": k["monatsstart"], "bis": k["heute_datum"]})["kategorien"][:6]
    letzte = db.q(BASIS_SELECT + f"WHERE {OHNE_AUSGEBLENDETE} ORDER BY e.datum DESC, e.id DESC LIMIT 10")
    basis = {"unit_of_measurement": "€", "device_class": "monetary", "icon": "mdi:cash-multiple"}

    def sende(suffix, wert, name, **attr):
        _ha(f"states/sensor.{praefix}_{suffix}", {"state": wert, "attributes": {**basis, "friendly_name": name, **attr}})

    sende("heute", k["heute"], "Allgemein Finanzen Ausgaben heute")
    sende("woche", k["woche"], "Allgemein Finanzen Ausgaben Woche")
    sende("monat", monat_summe, "Allgemein Finanzen Ausgaben Monat",
          anzahl=monat_anzahl, vormonat=k["vormonat"], vormonat_bis_heute=k["vormonat_bis_heute"],
          differenz_vormonat=round(monat_summe - k["vormonat_bis_heute"], 2),
          kategorien=[{"name": t["name"], "icon": t["icon"], "summe": t["summe"]} for t in top],
          letzte=[{"datum": e["datum"][:16].replace("T", " "), "bezeichnung": e["bezeichnung"],
                   "kategorie": e["kategorie"], "betrag": round((e["betrag_eur"] or 0) * (e["anteil"] if e["anteil"] is not None else 1), 2), "pruefen": bool(e["pruefen"])}
                  for e in letzte])
    sende("jahr", k["jahr"], "Allgemein Finanzen Ausgaben Jahr")
    # Letzte Einträge einzeln, z. B. für die Apple Watch (HA-App): Name = Bezeichnung, Zustand = Betrag
    for i in range(5):
        e = letzte[i] if i < len(letzte) else None
        if e:
            betrag = round((e["betrag_eur"] or 0) * (e["anteil"] if e["anteil"] is not None else 1), 2)
            sende(f"letzte_{i + 1}", betrag, e["bezeichnung"] or e["haendler_roh"] or e["kategorie"] or "Ohne Bezeichnung",
                  icon="mdi:receipt-text", datum=e["datum"][:16].replace("T", " "), kategorie=e["kategorie"],
                  konto=e["konto"], offen=bool(e.get("offen")), pruefen=bool(e["pruefen"]), position=i + 1)
        else:
            sende(f"letzte_{i + 1}", 0, "–", icon="mdi:receipt-text", position=i + 1)
    _ha(f"states/sensor.{praefix}_zu_prufen",
        {"state": k["pruefen"], "attributes": {"friendly_name": "Allgemein Finanzen Ausgaben zu prüfen",
                                              "icon": "mdi:tag-search", "unit_of_measurement": "Einträge"}})


def ereignis_neue_ausgabe(eintrag):
    _ha("events/ausgaben_neuer_eintrag", {
        "id": eintrag["id"], "bezeichnung": eintrag["bezeichnung"], "kategorie": eintrag.get("kategorie"),
        "betrag": eintrag["betrag"], "waehrung": eintrag["waehrung"], "betrag_eur": eintrag["betrag_eur"], "anteil": eintrag.get("anteil"),
        "pruefen": bool(eintrag["pruefen"]), "haendler": eintrag.get("haendler_roh"),
    })
