"""Logos der Konten (Bank, Trade Republic): das Symbol der Webseite der Bank, einmal geladen und klein gespeichert.

Woher die Adresse kommt: eigene Angabe am Konto (konten.webseite), sonst bei Trade Republic deren Seite, sonst der
FinTS-Server der Bank (fints.dkb.de → dkb.de). Gehostete FinTS-Server (Sparkassen, Volksbanken) zeigen nicht auf die
Bank selbst – dort nur mit eigener Angabe.

Das Bild wird mit Pillow auf 64×64 PNG umgerechnet (auch als Schutz: aus der Bankseite wird nie SVG/HTML
ausgeliefert) und als data-URL in konten.logo gespeichert. Damit kommt es mit /api/meta und geht auch offline.
"""
import base64
import io
import ipaddress
import logging
import re
import threading
from datetime import datetime, timedelta
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import httpx

from . import db

log = logging.getLogger("ausgaben.logos")

GROESSE = 64
MAX_BYTES = 512 * 1024
NEU_VERSUCHEN = timedelta(days=7)      # kein Logo gefunden → erst nach einer Woche wieder fragen
ERNEUERN = timedelta(days=90)          # vorhandenes Logo gelegentlich auffrischen
BEKANNT = {"auto_tr": "traderepublic.com"}
# FinTS-Server, die nicht der Bank selbst gehören (Rechenzentren) – deren Symbol wäre falsch
FREMDE_SERVER = re.compile(r"(s-fints|gad\.de$|fiducia\.de$|atruvia\.de$|hbci|starfinanz|f-i\.de$)")
_sperre = threading.Lock()


def schema_anlegen():
    spalten = {r["name"] for r in db.q("PRAGMA table_info(konten)")}
    for name in ("webseite", "logo", "logo_stand"):
        if name not in spalten:
            db.x(f"ALTER TABLE konten ADD COLUMN {name} TEXT")


def _host(text):
    text = (text or "").strip().lower()
    if not text:
        return None
    if "://" not in text:
        text = "https://" + text
    host = urlparse(text).hostname or ""
    if "." not in host:
        return None
    try:
        ipaddress.ip_address(host)
        return None  # keine IP-Adressen (auch nicht im Heimnetz)
    except ValueError:
        pass
    return host


def adresse(konto):
    """Domain, deren Symbol das Konto bekommt, oder None."""
    eigene = _host(konto.get("webseite"))
    if eigene:
        return eigene.removeprefix("www.")
    if konto.get("typ") in BEKANNT:
        return BEKANNT[konto["typ"]]
    bank = db.q1("SELECT url FROM banken WHERE konto_id=? ORDER BY id LIMIT 1", (konto["id"],))
    host = _host(bank["url"]) if bank else None
    if not host or FREMDE_SERVER.search(host):
        return None
    return ".".join(host.split(".")[-2:])  # fints.dkb.de → dkb.de


class _Symbole(HTMLParser):
    def __init__(self):
        super().__init__()
        self.treffer = []

    def handle_starttag(self, tag, attrs):
        if tag != "link":
            return
        a = dict(attrs)
        rel = (a.get("rel") or "").lower().split()
        if not a.get("href") or not ({"icon", "apple-touch-icon", "apple-touch-icon-precomposed"} & set(rel)):
            return
        if "svg" in (a.get("type") or "") or a["href"].lower().split("?")[0].endswith(".svg"):
            return  # SVG kann Pillow nicht lesen
        groesse = max([int(x) for x in re.findall(r"(\d+)x\d+", a.get("sizes") or "")] or [0])
        wert = (2 if "apple-touch-icon" in " ".join(rel) else 1, min(groesse, 256))
        self.treffer.append((wert, a["href"]))


def _laden(client, url):
    """GET nur über https, Weiterleitungen selbst verfolgt (nie auf http oder IP-Adressen), höchstens 512 KB."""
    for _ in range(6):
        if not url.startswith("https://") or not _host(url):
            raise ValueError("nur https mit Namen")
        with client.stream("GET", url) as r:
            if r.is_redirect:
                url = urljoin(url, r.headers.get("location", ""))
                continue
            r.raise_for_status()
            daten = b""
            for teil in r.iter_bytes():
                daten += teil
                if len(daten) > MAX_BYTES:
                    raise ValueError("zu groß")
            return daten, url
    raise ValueError("zu viele Weiterleitungen")


def _als_png(daten):
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = 4096 * 4096
    bild = Image.open(io.BytesIO(daten))
    if bild.format not in ("PNG", "ICO", "JPEG", "GIF", "WEBP", "BMP"):
        raise ValueError(f"Format {bild.format}")
    if bild.format == "ICO":  # größte enthaltene Größe nehmen
        bild.size = max(bild.info.get("sizes") or [bild.size])
    bild = bild.convert("RGBA")
    if min(bild.size) < 16:
        raise ValueError("zu klein")
    bild.thumbnail((GROESSE, GROESSE), Image.LANCZOS)
    flaeche = Image.new("RGBA", (GROESSE, GROESSE), (0, 0, 0, 0))
    flaeche.paste(bild, ((GROESSE - bild.width) // 2, (GROESSE - bild.height) // 2))
    puffer = io.BytesIO()
    flaeche.save(puffer, "PNG")
    return "data:image/png;base64," + base64.b64encode(puffer.getvalue()).decode()


def symbol_holen(domain):
    """Startseite lesen, bestes Symbol (apple-touch-icon vor icon, größer vor kleiner), sonst /favicon.ico."""
    kandidaten = []
    with httpx.Client(timeout=8, follow_redirects=False,
                      headers={"User-Agent": "Mozilla/5.0 (Haushaltsbuch; Logo)"}) as client:
        for start in (f"https://www.{domain}/", f"https://{domain}/"):
            try:
                html, url = _laden(client, start)
            except Exception:  # noqa: BLE001 - nächste Adresse probieren
                continue
            p = _Symbole()
            try:
                p.feed(html.decode("utf-8", "replace"))
            except Exception:  # noqa: BLE001
                pass
            kandidaten = [urljoin(url, href) for _, href in sorted(p.treffer, reverse=True)]
            kandidaten.append(urljoin(url, "/favicon.ico"))
            break
        else:
            kandidaten = [f"https://www.{domain}/favicon.ico"]
        for url in kandidaten:
            if not url.startswith("https://"):
                continue
            try:
                return _als_png(_laden(client, url)[0])
            except Exception as e:  # noqa: BLE001 - nächstes Symbol probieren
                log.debug("Symbol %s: %s", url, e)
    return None


def aktualisieren(erzwingen=False, nur_id=None):
    """Fehlende (oder alte) Logos laden. Läuft im Hintergrund; Fehler sind nie schlimm – dann bleibt das Emoji."""
    if not (_sperre.acquire(timeout=40) if nur_id else _sperre.acquire(blocking=False)):
        return 0
    try:
        geladen = 0
        jetzt = datetime.now()
        sql = "SELECT * FROM konten WHERE " + ("id=?" if nur_id else "archiviert=0 OR typ LIKE 'auto%'")
        for k in db.q(sql, (nur_id,) if nur_id else ()):
            domain = adresse(k)
            if not domain:
                if k.get("logo"):
                    db.x("UPDATE konten SET logo=NULL, logo_stand=NULL WHERE id=?", (k["id"],))
                continue
            stand = (k.get("logo_stand") or "").split("|")
            alt_domain, zeit = (stand + [""])[:2]
            if not erzwingen and alt_domain == domain and zeit:
                alter = jetzt - datetime.fromisoformat(zeit)
                if alter < (ERNEUERN if k.get("logo") else NEU_VERSUCHEN):
                    continue
            try:
                logo = symbol_holen(domain)
            except Exception as e:  # noqa: BLE001
                log.info("Logo für %s nicht geladen: %s", domain, e)
                logo = None
            if logo or alt_domain != domain:
                db.x("UPDATE konten SET logo=? WHERE id=?", (logo, k["id"]))
            db.x("UPDATE konten SET logo_stand=? WHERE id=?", (f"{domain}|{jetzt.isoformat(timespec='seconds')}", k["id"]))
            geladen += bool(logo)
        return geladen
    finally:
        _sperre.release()


def im_hintergrund(erzwingen=False):
    threading.Thread(target=aktualisieren, args=(erzwingen,), daemon=True).start()
