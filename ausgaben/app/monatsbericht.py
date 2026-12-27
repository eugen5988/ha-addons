"""Monats- und Jahresbericht: am 1. eines Monats eine Zusammenfassung des Vormonats, am 1. Januar zusätzlich eine
des Vorjahres per Home Assistant verschicken (z. B. Telegram über einen notify-Dienst).

Inhalt: Einnahmen, Ausgaben (fix/variabel), Differenz und Sparquote, Ø Differenz der letzten 12 Monate,
Vergleich mit dem Vormonat, die größten Kategorien mit Abweichung zum Durchschnitt, die Top-5-Einzelausgaben
aus den variablen Kosten (ohne Miete) und offene Prüfungen. Der Jahresbericht (`jahr_daten`, `jahr_text`) nennt
jeweils die zehn größten und vergleicht mit dem Vorjahr, wenn es vollständig erfasst ist.

Fix/variabel wie in der Haushaltsbilanz (app.js `wiederkehrendErkennen`): wiederkehrend mit stabilem Betrag,
von Hand als fix markiert (wk_fix) oder Kategorie „immer fix“. Am Eintrag gesetzt (`eintraege.fix`) geht allem vor. Beide Stellen gleich halten.
"""
import json
import logging
import os
import re
from datetime import date, datetime, timedelta
from statistics import median

import httpx

from . import auswertung, db

log = logging.getLogger("ausgaben.monatsbericht")
CORE = os.environ.get("AUSGABEN_CORE", "http://supervisor/core/api")
MONATE = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
          "November", "Dezember"]
DIENST = re.compile(r"^(notify\.[a-z0-9_]+|telegram_bot\.send_message)$")

RHYTHMEN = [  # wie RHYTHMEN in app.js
    ("wöchentlich", 7, 5, 9, 4), ("alle 2 Wochen", 14, 12, 16, 3), ("monatlich", 30.44, 26, 35, 3),
    ("alle 2 Monate", 60.9, 55, 67, 3), ("vierteljährlich", 91.3, 83, 100, 2), ("halbjährlich", 182.6, 170, 195, 2),
    ("jährlich", 365.25, 350, 380, 2),
]


# ---------------------------------------------------------------- Hilfen

def _monat_grenzen(monat):
    j, m = (int(x) for x in monat.split("-"))
    anfang = date(j, m, 1)
    ende = (anfang.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    return anfang, ende


def _monat_minus(monat, n):
    j, m = (int(x) for x in monat.split("-"))
    m -= n
    while m < 1:
        m += 12
        j -= 1
    return f"{j:04d}-{m:02d}"


def vormonat(heute=None):
    heute = heute or date.today()
    return (heute.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")


def monat_name(monat):
    return f"{MONATE[int(monat[5:7]) - 1]} {monat[:4]}"


def geld(x, vorzeichen=False):
    t = f"{abs(x):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") + " €"
    if vorzeichen:
        return ("+" if x >= 0 else "−") + t
    return ("−" if x < 0 else "") + t


def _liste(schluessel):
    try:
        return [str(x).lower() for x in json.loads(db.einstellung(schluessel) or "[]")]
    except (TypeError, ValueError):
        return []


def _name(e):
    return (e["bezeichnung"] or e["haendler_roh"] or "").strip()


# ---------------------------------------------------------------- Fix/variabel wie in der App

def wiederkehrend(eintraege, stichtag):
    """Port von wiederkehrendErkennen (app.js): {schlüssel: tage} der wiederkehrenden Posten."""
    gruppen = {}
    for e in eintraege:
        if not (e["eigen"] > 0) or not _name(e):
            continue
        gruppen.setdefault(_name(e).lower(), []).append(e)
    aus = {}
    for schluessel, liste in gruppen.items():
        pro_tag = {}
        for e in liste:
            t = e["datum"][:10]
            pro_tag[t] = pro_tag.get(t, 0) + e["eigen"]
        tage = sorted(pro_tag)
        if len(tage) < 2:
            continue
        betraege = [pro_tag[t] for t in tage]
        abstaende = [(date.fromisoformat(b) - date.fromisoformat(a)).days for a, b in zip(tage, tage[1:])]
        m_abstand = median(abstaende)
        r = next((x for x in RHYTHMEN if x[2] <= m_abstand <= x[3]), None)
        if not r or len(tage) < r[4]:
            continue
        if sum(1 for a in abstaende if r[2] <= a <= r[3]) / len(abstaende) < 0.7:
            continue
        m_betrag = median(betraege[-6:])
        stabil = sum(1 for i, b in enumerate(betraege[1:]) if abs(b - betraege[i]) <= max(1, betraege[i] * 0.15))
        if stabil / (len(betraege) - 1) < 0.7:
            continue
        sicher = len(tage) >= 3
        if not sicher and abs(betraege[0] - betraege[1]) > max(0.05, m_betrag * 0.03):
            continue
        seit = (date.fromisoformat(stichtag) - date.fromisoformat(tage[-1])).days
        if not sicher and seit > r[1] * 1.5 + 5:
            continue
        if sicher or r[1] > 150:  # wie in der Haushaltsbilanz
            aus[schluessel] = r[1]
    return aus


def _ausgaben(von, bis):
    """Ausgaben (ohne Einnahmen und ausgeblendete Kategorien) mit eigenem Anteil."""
    return db.q(
        f"SELECT e.id, e.datum, e.bezeichnung, e.haendler_roh, e.kategorie_id, e.fix, {auswertung.BETRAG} eigen, "
        "k.name kategorie, k.icon kategorie_icon, COALESCE(k.fix, 0) kat_fix "
        "FROM eintraege e LEFT JOIN kategorien k ON k.id=e.kategorie_id "
        f"WHERE substr(e.datum, 1, 10) BETWEEN ? AND ? AND e.betrag_eur IS NOT NULL AND {auswertung.OHNE_AUSGEBLENDETE} "
        "ORDER BY e.datum", (von, bis))


def _einnahmen(von, bis):
    r = db.q1(f"SELECT COALESCE(SUM(-{auswertung.BETRAG}), 0) s FROM eintraege e "
              f"WHERE substr(e.datum, 1, 10) BETWEEN ? AND ? AND {auswertung.NUR_EINNAHMEN}", (von, bis))
    return round(r["s"] or 0, 2)


# ---------------------------------------------------------------- Bericht

def vorjahr(heute=None):
    return str((heute or date.today()).year - 1)


def _zeitraum(anfang, ende, heute, anzahl):
    """Summen, größte variable Einzelausgaben und Kategorien eines Zeitraums (Monat oder Jahr)."""
    # zwei Jahre zurück und bis heute (höchstens ein Jahr nach dem Ende) für die Fix-Erkennung
    fenster_von = date(anfang.year - 2, anfang.month, 1).isoformat()
    fenster_bis = min(heute, date(ende.year + 1, ende.month, 28)).isoformat()
    alle = _ausgaben(fenster_von, max(fenster_bis, ende.isoformat()))
    posten = wiederkehrend([e for e in alle if e["datum"][:10] <= fenster_bis], min(ende, heute).isoformat())
    ignoriert, manuell = set(_liste("wk_ignoriert")), set(_liste("wk_fix"))
    posten = {k: v for k, v in posten.items() if k not in ignoriert}

    def ist_fix(e):
        if e["fix"] is not None:
            return bool(e["fix"])
        s = _name(e).lower()
        return s in posten or s in manuell or bool(e["kat_fix"])

    drin = [e for e in alle if anfang.isoformat() <= e["datum"][:10] <= ende.isoformat()]
    ausgaben = round(sum(e["eigen"] for e in drin), 2)
    fix = round(sum(e["eigen"] for e in drin if ist_fix(e)), 2)
    einnahmen = _einnahmen(anfang.isoformat(), ende.isoformat())
    # größte Einzelausgaben aus den variablen Kosten, ohne Miete
    top = sorted((e for e in drin if e["eigen"] > 0 and not ist_fix(e) and "miete" not in (e["kategorie"] or "").lower()),
                 key=lambda e: -e["eigen"])[:anzahl]
    kats = {}
    for e in drin:
        name = e["kategorie"] or "Ohne Kategorie"
        kats.setdefault(name, {"name": name, "icon": e["kategorie_icon"] or "❓", "summe": 0})["summe"] += e["eigen"]
    kat_liste = [k for k in sorted(kats.values(), key=lambda k: -k["summe"]) if k["summe"] > 0][:anzahl]
    for k in kat_liste:
        k["summe"] = round(k["summe"], 2)
    return {
        "einnahmen": einnahmen, "ausgaben": ausgaben, "fix": fix, "variabel": round(ausgaben - fix, 2),
        "differenz": round(einnahmen - ausgaben, 2),
        "sparquote": round((einnahmen - ausgaben) / einnahmen * 100) if einnahmen > 0 else None,
        "kategorien": kat_liste,
        "top": [{"datum": e["datum"][:10], "name": _name(e) or "Ohne Bezeichnung", "betrag": round(e["eigen"], 2),
                 "kategorie": e["kategorie"] or "Ohne Kategorie", "icon": e["kategorie_icon"] or "❓"} for e in top],
        "pruefen": db.q1("SELECT COUNT(*) n FROM eintraege WHERE pruefen=1")["n"], "anzahl": len(drin),
    }


def _je_kategorie(eintraege):
    aus = {}
    for e in eintraege:
        k = e["kategorie"] or "Ohne Kategorie"
        aus[k] = aus.get(k, 0) + e["eigen"]
    return aus


def daten(monat=None, heute=None):
    heute = heute or date.today()
    monat = monat or vormonat(heute)
    d = _zeitraum(*_monat_grenzen(monat), heute, 5)

    # 12 Monate bis einschließlich Berichtsmonat: Differenz je Monat (nur Monate mit erfassten Einnahmen)
    verlauf = []
    for i in range(11, -1, -1):
        m = _monat_minus(monat, i)
        a, b = _monat_grenzen(m)
        ein = _einnahmen(a.isoformat(), b.isoformat())
        aus = round(sum(e["eigen"] for e in _ausgaben(a.isoformat(), b.isoformat())), 2)
        verlauf.append({"monat": m, "einnahmen": ein, "ausgaben": aus, "differenz": round(ein - aus, 2)})
    mit_ein = [v for v in verlauf if v["einnahmen"] > 0]
    oe_diff = round(sum(v["differenz"] for v in mit_ein) / len(mit_ein), 2) if mit_ein else None
    oe_aus = round(sum(v["ausgaben"] for v in verlauf[:-1]) / 11, 2)
    vor = verlauf[-2]

    # Kategorien des Monats gegen ihren Durchschnitt der 11 Monate davor
    a11, _ = _monat_grenzen(_monat_minus(monat, 11))
    _, e11 = _monat_grenzen(_monat_minus(monat, 1))
    davor = _je_kategorie(_ausgaben(a11.isoformat(), e11.isoformat()))
    for k in d["kategorien"]:
        k["schnitt"] = round(davor.get(k["name"], 0) / 11, 2)
    return {**d, "monat": monat, "name": monat_name(monat), "schnitt_differenz": oe_diff,
            "schnitt_monate": len(mit_ein), "schnitt_ausgaben": oe_aus, "vormonat": vor}


def jahr_daten(jahr=None, heute=None):
    heute = heute or date.today()
    jahr = str(jahr or vorjahr(heute))
    j = int(jahr)
    d = _zeitraum(date(j, 1, 1), date(j, 12, 31), heute, 10)

    def je_monat(x):
        aus = {}
        for e in x:
            aus[e["datum"][:7]] = aus.get(e["datum"][:7], 0) + e["eigen"]
        return aus

    monate = sorted(je_monat(_ausgaben(f"{j}-01-01", f"{j}-12-31")).items(), key=lambda m: m[1])
    n = len(monate)
    # Vergleich nur mit einem Vorjahr, in dem in jedem Monat etwas erfasst ist – sonst wäre er irreführend
    vor = _ausgaben(f"{j - 1}-01-01", f"{j - 1}-12-31")
    vergleich = n == 12 and len(je_monat(vor)) == 12
    davor = _je_kategorie(vor) if vergleich else {}
    for k in d["kategorien"]:
        k["vorjahr"] = round(davor.get(k["name"], 0), 2)
    return {**d, "jahr": jahr, "name": jahr, "monate": n,
            "schnitt_ausgaben": round(d["ausgaben"] / n, 2) if n else 0,
            "schnitt_differenz": round(d["differenz"] / n, 2) if n and d["einnahmen"] > 0 else None,
            "teuerster": {"monat": monate[-1][0], "summe": round(monate[-1][1], 2)} if n > 1 else None,
            "guenstigster": {"monat": monate[0][0], "summe": round(monate[0][1], 2)} if n > 1 else None,
            "vorjahr": {"jahr": str(j - 1), "ausgaben": round(sum(e["eigen"] for e in vor), 2)} if vergleich else None}


def _esc(t):
    return str(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _kopf(d, titel):
    emoji = "🟢" if d["differenz"] >= 0 else "🔴"
    quote = f" · Sparquote {d['sparquote']} %" if d["sparquote"] is not None else ""
    return [titel, "", f"💶 Einnahmen: <b>{geld(d['einnahmen'])}</b>",
            f"🧾 Ausgaben: <b>{geld(d['ausgaben'])}</b> (fix {geld(d['fix'])} · variabel {geld(d['variabel'])})",
            f"{emoji} Differenz: <b>{geld(d['differenz'], True)}</b>{quote}"]


def _listen(d, basis, gegen):
    """Größte variable Ausgaben und Kategorien; `basis` = Feld mit dem Vergleichswert."""
    z = []
    if d["top"]:
        z += ["", "🔝 <b>Größte variable Ausgaben</b>"]
        for i, t in enumerate(d["top"], 1):
            z.append(f"{i}. {t['icon']} {_esc(t['name'])} – {geld(t['betrag'])} ({t['datum'][8:10]}.{t['datum'][5:7]}.)")
    if d["kategorien"]:
        z += ["", "🗂️ <b>Größte Kategorien</b>"]
        for i, k in enumerate(d["kategorien"], 1):
            abw = ""
            if k[basis] > 0:
                p = round((k["summe"] - k[basis]) / k[basis] * 100)
                abw = f" ({'+' if p >= 0 else '−'}{abs(p)} % ggü. {gegen})" if abs(p) >= 5 else " (wie üblich)"
            z.append(f"{i}. {k['icon']} {_esc(k['name'])}: {geld(k['summe'])}{abw}")
    if d["pruefen"]:
        z += ["", f"🔍 {d['pruefen']} {'Eintrag wartet' if d['pruefen'] == 1 else 'Einträge warten'} noch aufs Prüfen."]
    return z


def text(d):
    """Telegram-Text (HTML) des Monatsberichts."""
    z = _kopf(d, f"📊 <b>Finanzen {d['name']}</b>")
    if d["schnitt_differenz"] is not None:
        hinweis = f" ({d['schnitt_monate']} Monate mit Einnahmen)" if d["schnitt_monate"] < 12 else ""
        z.append(f"📈 Ø Differenz 12 Monate: <b>{geld(d['schnitt_differenz'], True)}</b> pro Monat{hinweis}")
    vor = d["vormonat"]
    if vor["ausgaben"] > 0:
        delta = d["ausgaben"] - vor["ausgaben"]
        z.append(f"↕️ Ausgaben ggü. {monat_name(vor['monat']).split()[0]}: {geld(delta, True)}"
                 f" · ggü. Ø 12 Monate: {geld(d['ausgaben'] - d['schnitt_ausgaben'], True)}")
    return "\n".join(z + _listen(d, "schnitt", "Ø"))


def jahr_text(d):
    """Telegram-Text (HTML) des Jahresberichts."""
    z = _kopf(d, f"🎆 <b>Jahresbericht {d['jahr']}</b>")
    if d["monate"]:
        diff = f" · Differenz {geld(d['schnitt_differenz'], True)}" if d["schnitt_differenz"] is not None else ""
        hinweis = f" ({d['monate']} Monate erfasst)" if 1 < d["monate"] < 12 else ""
        z.append(f"📅 Ø pro Monat: Ausgaben {geld(d['schnitt_ausgaben'])}{diff}{hinweis}")
    if d["vorjahr"] and d["vorjahr"]["ausgaben"] > 0:
        v = d["vorjahr"]
        delta = d["ausgaben"] - v["ausgaben"]
        z.append(f"↕️ Ausgaben ggü. {v['jahr']}: {geld(delta, True)} ({'+' if delta >= 0 else '−'}{abs(round(delta / v['ausgaben'] * 100))} %)")
    if d["teuerster"]:
        t, g = d["teuerster"], d["guenstigster"]
        z.append(f"📆 Teuerster Monat: {monat_name(t['monat']).split()[0]} ({geld(t['summe'])})"
                 f" · günstigster: {monat_name(g['monat']).split()[0]} ({geld(g['summe'])})")
    return "\n".join(z + _listen(d, "vorjahr", str(int(d["jahr"]) - 1)))


# ---------------------------------------------------------------- Versand über Home Assistant

def _core(methode, pfad, json_daten=None):
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        raise RuntimeError("Keine Verbindung zu Home Assistant (nur im Add-on verfügbar)")
    r = httpx.request(methode, f"{CORE}/{pfad}", json=json_daten, timeout=20,
                      headers={"Authorization": f"Bearer {token}"})
    r.raise_for_status()
    return r.json() if r.content else None


def dienste():
    """Mögliche Versandwege aus HA: alle notify-Dienste und telegram_bot.send_message."""
    aus = []
    for d in _core("GET", "services") or []:
        if d.get("domain") == "notify":
            aus += [f"notify.{s}" for s in d.get("services", {}) if s not in ("send_message", "persistent_notification")]
        if d.get("domain") == "telegram_bot" and "send_message" in d.get("services", {}):
            aus.append("telegram_bot.send_message")
    return sorted(aus, key=lambda s: (not ("telegram" in s), s))


def senden(monat=None, dienst=None, art="monat", jahr=None):
    dienst = dienst or db.einstellung("monatsbericht_dienst") or ""
    if not DIENST.match(dienst):
        raise ValueError("Bitte einen Dienst wählen, z. B. notify.telegram")
    if art == "jahr":
        d = jahr_daten(jahr)
        nachricht = jahr_text(d)
    else:
        d = daten(monat)
        nachricht = text(d)
    domain, name = dienst.split(".", 1)
    daten_ha = {"message": nachricht}
    if domain == "telegram_bot":
        daten_ha["parse_mode"] = "html"
    _core("POST", f"services/{domain}/{name}", daten_ha)
    log.info("Bericht %s über %s verschickt", d["name"], dienst)
    return d


def faellig_senden(jetzt=None):
    """Aus der Hintergrundschleife: am 1.–3. ab der eingestellten Uhrzeit einmal je Monat senden, im Januar
    zusätzlich den Jahresbericht. Beide unabhängig voneinander; Fehler führen zum nächsten Versuch."""
    jetzt = jetzt or datetime.now()
    zeit = db.einstellung("monatsbericht_zeit") or "08:00"
    if jetzt.day > 3 or (jetzt.day == 1 and jetzt.strftime("%H:%M") < zeit):
        return False
    faellig = [("monat", "monatsbericht", vormonat(jetzt.date()))]
    if jetzt.month == 1:
        faellig.append(("jahr", "jahresbericht", vorjahr(jetzt.date())))
    gesendet = False
    for art, name, wert in faellig:
        if db.einstellung(f"{name}_aktiv") != "1" or db.einstellung(f"{name}_gesendet") == wert:
            continue
        try:
            senden(art=art, **{art: wert})
        except Exception as e:  # noqa: BLE001 - nächster Versuch beim nächsten Durchlauf
            log.warning("%s nicht verschickt: %s", name.capitalize(), e)
            continue
        db.setze_einstellung(f"{name}_gesendet", wert)
        gesendet = True
    return gesendet
