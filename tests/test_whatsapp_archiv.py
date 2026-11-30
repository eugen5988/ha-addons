"""Tests für das Add-on whatsapp_archiv (Server, Zugriffsschutz, Archivsuche, Offline-Cache, Einschalten)."""

import asyncio
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="wa_test_"))
os.environ["WA_SEARCH_ROOTS"] = f"{TMP / 'media'}:{TMP / 'share'}"
os.environ["WA_DATA"] = str(TMP / "data")
(TMP / "data").mkdir()
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "whatsapp_archiv"))

from aiohttp import web  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

from app import server  # noqa: E402


def baue_archiv(basis: Path):
    a = basis / "Backup" / "iPhone" / "WhatsApp-Archiv"
    (a / "viewer" / "data").mkdir(parents=True)
    (a / "viewer" / "data" / "chats.js").write_text('WA_CHATS=[{"id":1,"n":"Test"}];')
    (a / "viewer" / "data" / "c1.js").write_text("WA_LOAD(1,[]);")
    (a / "viewer" / "thumbs").mkdir()
    (a / "viewer" / "thumbs" / "abc.jpg").write_bytes(b"\xff\xd8thumb")
    (a / "viewer" / "large").mkdir()
    (a / "viewer" / "large" / "abc.jpg").write_bytes(b"\xff\xd8large")
    (a / "Medien" / "Test" / "2025").mkdir(parents=True)
    (a / "Medien" / "Test" / "2025" / "bild.jpg").write_bytes(b"\xff\xd8" + b"x" * 5000)
    (a / "Medien" / "Test" / "2025" / "ton.opus").write_bytes(b"OggS" + b"y" * 100)
    (a / "chats").mkdir()
    (a / "chats" / "1_Test.html").write_text("<html>Chat</html>")
    (basis / "geheim.txt").write_text("nicht ausliefern")
    return a


ARCHIV = baue_archiv(TMP / "media")
ok = 0


def pruefe(bedingung, text):
    global ok
    if not bedingung:
        raise AssertionError(text)
    ok += 1


async def client(opts, resolve=True):
    app = server.make_app(opts, background=False)
    c = TestClient(TestServer(app))
    await c.start_server()
    if resolve:
        await app["archive"].check(force=True, resolve=True)
    return c, app["archive"]


def leere_cache():
    shutil.rmtree(server.CACHE, ignore_errors=True)
    server.STATE_FILE.unlink(missing_ok=True)


async def main():
    # ---------------- Archivsuche
    pruefe(server.find_archive() == ARCHIV, "Archiv wird automatisch gefunden")
    p, err = server.resolve_archive({"archiv_pfad": str(ARCHIV.parent)})
    pruefe(p == ARCHIV, "Pfad zum Elternordner wird akzeptiert")
    p, err = server.resolve_archive({"archiv_pfad": str(TMP / "gibtsnicht")})
    pruefe(p is None and "kein Archiv" in err, "falscher Pfad gibt Hinweis")

    # ---------------- Ingress: alles erlaubt
    server.INGRESS_IP = "127.0.0.1"
    c, arch = await client({"archiv_pfad": ""})
    pruefe(arch.root == ARCHIV, "Archiv im Hintergrund gefunden")
    pruefe(server.load_state().get("root") == str(ARCHIV), "Archivpfad wird gemerkt")
    r = await c.get("/", allow_redirects=False)
    pruefe(r.status == 302 and r.headers["Location"] == "viewer/index.html", "Startseite leitet relativ weiter")
    r = await c.get("/viewer/", allow_redirects=False)
    pruefe(r.headers["Location"] == "index.html", "viewer/ leitet relativ weiter")
    r = await c.get("/viewer/index.html")
    pruefe(r.status == 200 and "WA_LOAD" in await r.text(), "Viewer-Seite kommt aus dem Add-on")
    r = await c.get("/viewer/data/chats.js")
    pruefe(r.status == 200 and r.headers["Cache-Control"] == "no-cache", "Daten ohne Cache")
    r = await c.get("/Medien/Test/2025/bild.jpg", headers={"Range": "bytes=0-99"})
    pruefe(r.status == 206 and len(await r.read()) == 100, "Range-Anfragen (Videos auf iOS)")
    r = await c.get("/Medien/Test/2025/ton.opus")
    pruefe(r.headers["Content-Type"].startswith("audio/ogg"), "Opus als audio/ogg")
    r = await c.get("/viewer/icon.png")
    pruefe(r.status == 200, "Symbol")
    r = await c.get("/viewer/manifest.json")
    pruefe(r.status == 200 and (await r.json())["short_name"], "Manifest")
    r = await c.get("/../geheim.txt")
    pruefe(r.status in (403, 404), "kein Ausbruch aus dem Archiv (direkt)")
    r = await c.get("/Medien/%2e%2e/%2e%2e/%2e%2e/geheim.txt")
    pruefe(r.status in (403, 404), "kein Ausbruch aus dem Archiv (kodiert)")
    r = await c.get("/gibtsnicht.jpg")
    pruefe(r.status == 404, "404 für fehlende Datei")
    r = await c.get("/api/status")
    js = await r.json()
    pruefe(js["online"] is True and js["wake"] is False, "Status: online, Einschalten nicht eingerichtet")
    r = await c.post("/api/wake")
    pruefe(r.status == 400, "Einschalten ohne Einrichtung abgelehnt")
    await c.close()

    # ---------------- Abgleich des lokalen Caches
    leere_cache()
    kopiert, gesamt = server.sync_cache(ARCHIV, server.CACHE)
    pruefe((kopiert, gesamt) == (3, 3), "Daten und Vorschauen werden kopiert (ohne große)")
    pruefe(not (server.CACHE / "viewer/large").exists(), "große Vorschauen nur auf Wunsch")
    kopiert, _ = server.sync_cache(ARCHIV, server.CACHE)
    pruefe(kopiert == 0, "zweiter Abgleich kopiert nichts")
    time.sleep(1.1)
    (ARCHIV / "viewer/data/chats.js").write_text('WA_CHATS=[{"id":1,"n":"Neu"}];')
    (ARCHIV / "viewer/data/c2.js").write_text("WA_LOAD(2,[]);")
    kopiert, _ = server.sync_cache(ARCHIV, server.CACHE)
    pruefe(kopiert == 2 and "Neu" in (server.CACHE / "viewer/data/chats.js").read_text(), "geänderte Daten neu")
    (ARCHIV / "viewer/data/c2.js").unlink()
    server.sync_cache(ARCHIV, server.CACHE)
    pruefe(not (server.CACHE / "viewer/data/c2.js").exists(), "gelöschte Chats lokal entfernt")
    kopiert, _ = server.sync_cache(ARCHIV, server.CACHE, large=True)
    pruefe(kopiert == 1 and (server.CACHE / "viewer/large/abc.jpg").exists(), "große Vorschauen auf Wunsch")
    st = server.cache_stats(server.CACHE)
    pruefe(st == {"daten": True, "vorschau": 1, "gross": 1}, "Cache-Statistik")

    # ---------------- NAS aus: Vorschau-Modus
    weg = ARCHIV.with_name("WhatsApp-Archiv-aus")
    ARCHIV.rename(weg)
    try:
        c, arch = await client({"archiv_pfad": str(ARCHIV)}, resolve=False)
        r = await c.get("/viewer/index.html")
        pruefe(r.status == 200 and "WA_LOAD" in await r.text(), "Viewer läuft ohne NAS (aus dem Cache)")
        r = await c.get("/viewer/data/chats.js")
        pruefe(r.status == 200 and "Neu" in await r.text(), "Chat-Liste kommt aus dem Cache")
        r = await c.get("/viewer/thumbs/abc.jpg")
        pruefe(r.status == 200, "Vorschaubild aus dem Cache")
        r = await c.get("/viewer/large/abc.jpg")
        pruefe(r.status == 200 and await r.read() == b"\xff\xd8large", "große Vorschau aus dem Cache")
        r = await c.get("/Medien/Test/2025/bild.jpg")
        pruefe(r.status == 503, "Original bei ausgeschaltetem NAS: 503")
        r = await c.get("/api/status")
        js = await r.json()
        pruefe(js["online"] is False and js["large"] is True, "Status: offline, große Vorschau vorhanden")
        await c.close()
    finally:
        weg.rename(ARCHIV)

    # NAS-IP gesetzt, Port zu: schnell offline, ohne Dateizugriff
    c, arch = await client({"archiv_pfad": str(ARCHIV), "nas_ip": "127.0.0.1"}, resolve=False)
    t0 = time.time()
    online = await arch.check(force=True)
    pruefe(online is False and time.time() - t0 < 3, "geschlossener SMB-Port = schnell offline")
    await c.close()

    # Hängender Dateizugriff blockiert den Server nicht
    c, arch = await client({"archiv_pfad": str(ARCHIV)}, resolve=False)
    t0 = time.time()
    try:
        await arch.nas_call(time.sleep, 3, timeout=0.5)
        haengt = False
    except asyncio.TimeoutError:
        haengt = True
    pruefe(haengt and time.time() - t0 < 2, "Timeout bei hängendem NAS-Zugriff")
    await c.close()

    # ---------------- Einschalten über Home Assistant (Supervisor nachgebaut)
    aufrufe = []

    async def fake(request):
        aufrufe.append((request.path, await request.json() if request.can_read_body else {},
                        request.headers.get("Authorization")))
        if request.path.endswith("/press") and "fehler" in str(aufrufe[-1][1]):
            return web.Response(status=500, text="kaputt")
        return web.json_response([])

    sup = web.Application()
    sup.router.add_post("/{tail:.*}", fake)
    sup_srv = TestServer(sup)
    await sup_srv.start_server()
    server.SUPERVISOR = str(sup_srv.make_url("")).rstrip("/")
    os.environ["SUPERVISOR_TOKEN"] = "sup-token"

    c, arch = await client({"archiv_pfad": str(ARCHIV), "nas_mac": "00:11:22:33:44:55"}, resolve=False)
    r = await c.post("/api/wake")
    js = await r.json()
    pruefe(r.status == 200 and js["ok"], "Einschalten per MAC ausgelöst")
    pruefe(aufrufe[-1][0] == "/core/api/services/wake_on_lan/send_magic_packet"
           and aufrufe[-1][1] == {"mac": "00:11:22:33:44:55"}
           and aufrufe[-1][2] == "Bearer sup-token", "Wake-on-LAN über Core-API mit Token")
    pruefe(arch.waking, "Status „startet“ nach dem Einschalten")
    n = len(aufrufe)
    r = await c.post("/api/wake")
    pruefe(r.status == 200 and len(aufrufe) == n, "doppeltes Drücken sendet nicht erneut")
    await c.close()

    c, arch = await client({"archiv_pfad": str(ARCHIV), "nas_einschalten_entity": "script.nas_an"}, resolve=False)
    await c.post("/api/wake")
    pruefe(aufrufe[-1][0] == "/core/api/services/script/turn_on"
           and aufrufe[-1][1] == {"entity_id": "script.nas_an"}, "Einschalten per Skript-Entität")
    await c.close()
    c, arch = await client({"archiv_pfad": str(ARCHIV), "nas_einschalten_entity": "button.fehler"}, resolve=False)
    r = await c.post("/api/wake")
    pruefe(r.status == 400 and not arch.waking, "Fehler beim Einschalten wird gemeldet")
    await c.close()

    arch = server.Archive({})
    arch.root = Path("/media/nas/Ordner/WhatsApp-Archiv")
    await arch.reload_mount()
    pruefe(aufrufe[-1][0] == "/mounts/nas/reload", "Netzwerkspeicher wird neu verbunden")
    await sup_srv.close()

    # ---------------- Direkter Zugriff (Token)
    server.INGRESS_IP = "172.30.32.2"
    c, arch = await client({"archiv_pfad": str(ARCHIV), "zugriffs_token": ""})
    r = await c.get("/viewer/index.html")
    pruefe(r.status == 200, "Viewer-Seite ist öffentlich (enthält keine Daten)")
    r = await c.get("/viewer/data/chats.js")
    pruefe(r.status == 403, "ohne Token gesperrt")
    r = await c.get("/api/status")
    pruefe(r.status == 403, "Status ohne Token gesperrt")
    r = await c.post("/api/wake")
    pruefe(r.status == 403, "Einschalten ohne Token gesperrt")
    await c.close()

    c, arch = await client({"archiv_pfad": str(ARCHIV), "zugriffs_token": "geheim123"})
    r = await c.get("/viewer/data/chats.js")
    pruefe(r.status == 401, "fehlender Token abgewiesen")
    r = await c.get("/viewer/data/chats.js?t=falsch")
    pruefe(r.status == 401, "falscher Token abgewiesen")
    r = await c.get("/viewer/data/chats.js?t=geheim123")
    pruefe(r.status == 200 and "wa_token" in r.cookies, "Token per URL setzt Cookie")
    r = await c.get("/Medien/Test/2025/bild.jpg", cookies={"wa_token": "geheim123"})
    pruefe(r.status == 200, "Cookie reicht danach")
    await c.close()

    # ---------------- Weder NAS noch Cache
    server.INGRESS_IP = "127.0.0.1"
    leere_cache()
    c, arch = await client({"archiv_pfad": str(TMP / "weg")})
    r = await c.get("/viewer/index.html")
    pruefe(r.status == 200 and "kein Archiv" in await r.text(), "Hinweisseite wenn Archiv fehlt")
    await c.close()


asyncio.run(main())
print(f"test_whatsapp_archiv: {ok} Prüfungen ok")
