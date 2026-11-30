"""
WhatsApp-Archiv – liefert ein vorhandenes Archiv (erstellt mit der Mac-App „WhatsApp-Archiv“)
samt Medien-Viewer aus. Das Archiv liegt auf einem NAS, das in Home Assistant als
Netzwerkspeicher eingebunden ist (/media/… oder /share/…).

Offline-Betrieb: Viewer-Daten und Vorschaubilder werden lokal in /data/cache gespiegelt und
abgeglichen, sobald das NAS erreichbar ist. Ist das NAS aus, funktionieren Chat-Liste und
Fotoraster weiter; Originale gibt es nur bei eingeschaltetem NAS. Das NAS kann per
Wake-on-LAN (über Home Assistant) eingeschaltet werden.

Zugriff: über Ingress (Seitenleiste / HA-App) immer erlaubt, über den direkten Port nur mit
Zugriffs-Token (?t=… bzw. Cookie wa_token).
"""

import asyncio
import hmac
import json
import logging
import mimetypes
import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import aiohttp
from aiohttp import web

OPTIONS = Path(os.environ.get("WA_OPTIONS", "/data/options.json"))
DATA_DIR = Path(os.environ.get("WA_DATA", "/data"))
CACHE = DATA_DIR / "cache"
STATE_FILE = DATA_DIR / "state.json"
APP_DIR = Path(__file__).resolve().parent
SEARCH_ROOTS = [Path(p) for p in os.environ.get("WA_SEARCH_ROOTS", "/media:/share").split(":")]
SUPERVISOR = os.environ.get("WA_SUPERVISOR_URL", "http://supervisor")
INGRESS_IP = "172.30.32.2"
PORT = int(os.environ.get("WA_PORT", "8099"))
PUBLIC = {"/", "/viewer/", "/viewer/index.html", "/viewer/manifest.json", "/viewer/icon.png"}
SKIP_DIRS = {"@eaDir", "#recycle", "@Recycle", "@Recently-Snapshot", ".streams", "@__thumb", ".@__thumb"}
CACHED = ("viewer/data/", "viewer/thumbs/", "viewer/large/")

SYNC_INTERVAL = int(os.environ.get("WA_SYNC_INTERVAL", "600"))   # Sekunden zwischen Abgleichen
STATUS_TTL = 15                                                   # NAS-Status so lange merken
FS_TIMEOUT = float(os.environ.get("WA_FS_TIMEOUT", "6"))          # Zugriffe auf das NAS-Laufwerk
WAKE_WINDOW = 360                                                 # so lange nach dem Wecken warten
FREE_RESERVE = 2 * 1024 ** 3                                      # für große Vorschauen frei lassen

EXTRA_TYPES = {".opus": "audio/ogg", ".m4a": "audio/mp4", ".js": "text/javascript; charset=utf-8",
               ".html": "text/html; charset=utf-8", ".heic": "image/heic", ".json": "application/json"}

log = logging.getLogger("whatsapp_archiv")
# eigener Thread-Pool für NAS-Zugriffe: ein hängendes SMB-Laufwerk blockiert nicht den Server
NAS_POOL = ThreadPoolExecutor(max_workers=6, thread_name_prefix="nas")


def load_options():
    try:
        return json.loads(OPTIONS.read_text())
    except Exception:
        return {}


def load_state():
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:
        return {}


def save_state(**kw):
    s = load_state()
    s.update(kw)
    try:
        STATE_FILE.write_text(json.dumps(s, indent=1))
    except OSError:
        pass


# ------------------------------------------------------------------ Archivsuche
def is_archive(p: Path):
    return (p / "viewer" / "data" / "chats.js").is_file()


def find_archive(max_depth=6):
    """Sucht unter /media und /share nach einem Archiv mit Viewer (erster Treffer)."""
    for root in SEARCH_ROOTS:
        if not root.is_dir():
            continue
        base = len(root.parts)
        for dirpath, dirs, _files in os.walk(root):
            p = Path(dirpath)
            if is_archive(p):
                return p
            depth = len(p.parts) - base
            dirs[:] = [] if depth >= max_depth else sorted(
                d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
            # Innerhalb eines Archivs nicht weiter absteigen (Medien-Ordner sind riesig)
            if p.name in ("Medien", "daten", "thumbs", "large", "chats", "text"):
                dirs[:] = []
    return None


def resolve_archive(opts):
    path = (opts.get("archiv_pfad") or "").strip()
    if path:
        p = Path(path)
        if is_archive(p):
            return p, ""
        if is_archive(p / "WhatsApp-Archiv"):
            return p / "WhatsApp-Archiv", ""
        return None, (f"Im eingestellten Pfad wurde kein Archiv mit Viewer gefunden: {path}. "
                      "Erwartet wird der Ordner „WhatsApp-Archiv“ mit dem Unterordner „viewer“.")
    log.info("Kein Pfad eingestellt – suche Archiv unter %s …", ", ".join(map(str, SEARCH_ROOTS)))
    p = find_archive()
    if p:
        return p, ""
    return None, ("Kein Archiv gefunden. NAS in Home Assistant als Netzwerkspeicher einbinden "
                  "(Einstellungen → System → Speicher) und ggf. den Pfad in der Konfiguration eintragen.")


# ------------------------------------------------------------------ Cache-Abgleich
def sync_cache(root: Path, cache: Path, large=False, progress=None):
    """Spiegelt Viewer-Daten und Vorschaubilder lokal. Gibt (kopiert, gesamt) zurück."""
    copied = total = 0
    subs = ["viewer/data", "viewer/thumbs"] + (["viewer/large"] if large else [])
    for sub in subs:
        src, dst = root / sub, cache / sub
        if not src.is_dir():
            continue
        dst.mkdir(parents=True, exist_ok=True)
        have = {}
        for e in os.scandir(dst):
            if e.is_file():
                st = e.stat()
                have[e.name] = (st.st_size, int(st.st_mtime))
        seen = set()
        for e in os.scandir(src):
            if not e.is_file() or e.name.endswith(".tmp"):
                continue
            total += 1
            seen.add(e.name)
            st = e.stat()
            if sub == "viewer/data":
                if have.get(e.name) == (st.st_size, int(st.st_mtime)):
                    continue
            elif e.name in have:
                continue                       # Vorschaubilder ändern sich nicht (Name = Hash)
            if sub == "viewer/large" and shutil.disk_usage(cache).free < FREE_RESERVE:
                log.warning("Zu wenig freier Speicher – große Vorschauen werden nicht weiter kopiert.")
                break
            tmp = dst / (e.name + ".tmp")
            shutil.copy2(e.path, tmp)
            os.replace(tmp, dst / e.name)
            copied += 1
            if progress and copied % 2000 == 0:
                progress(copied)
        if sub == "viewer/data":               # gelöschte Chats auch lokal entfernen
            for name in set(have) - seen:
                try:
                    (dst / name).unlink()
                except OSError:
                    pass
    return copied, total


def cache_stats(cache: Path):
    def count(d):
        try:
            return sum(1 for e in os.scandir(d) if e.is_file())
        except OSError:
            return 0
    return {"daten": (cache / "viewer/data/chats.js").is_file(),
            "vorschau": count(cache / "viewer/thumbs"), "gross": count(cache / "viewer/large")}


# ------------------------------------------------------------------ Kernobjekt
class Archive:
    def __init__(self, opts):
        self.opts = opts
        self.token = (opts.get("zugriffs_token") or "").strip()
        self.nas_ip = (opts.get("nas_ip") or "").strip()
        self.nas_mac = (opts.get("nas_mac") or "").strip()
        self.wake_entity = (opts.get("nas_einschalten_entity") or "").strip()
        self.large = bool(opts.get("grosse_vorschauen_lokal"))
        st = load_state()
        self.root = Path(st["root"]) if st.get("root") and not (opts.get("archiv_pfad") or "").strip() else None
        self.error = "Archiv noch nicht gefunden."
        self.online = None
        self.checked = 0.0
        self.waking_until = 0.0
        self.last_wake = 0.0
        self.last_sync = st.get("last_sync", 0)
        self.sync_running = False
        self.sync_info = st.get("sync_info", "")
        self.mount_reloaded = 0.0
        self.kick = None            # weckt die Hintergrundprüfung sofort (z. B. nach „Einschalten“)

    @property
    def can_wake(self):
        return bool(self.nas_mac or self.wake_entity)

    @property
    def waking(self):
        return time.time() < self.waking_until

    # --- NAS-Erreichbarkeit -------------------------------------------------
    async def nas_call(self, fn, *args, timeout=FS_TIMEOUT):
        loop = asyncio.get_running_loop()
        return await asyncio.wait_for(loop.run_in_executor(NAS_POOL, fn, *args), timeout)

    async def port_open(self):
        if not self.nas_ip:
            return None
        try:
            _r, w = await asyncio.wait_for(asyncio.open_connection(self.nas_ip, 445), 1.5)
            w.close()
            return True
        except Exception:
            return False

    async def check(self, force=False, resolve=False):
        """Ist das Archiv auf dem NAS gerade lesbar? (gecacht; die langsame Archivsuche
        läuft nur im Hintergrund, Anfragen warten höchstens ein paar Sekunden)"""
        if not force and time.time() - self.checked < STATUS_TTL and self.online is not None:
            return self.online
        port = await self.port_open()
        ok = False
        if port is not False:
            try:
                if self.root is None and (resolve or (self.opts.get("archiv_pfad") or "").strip()):
                    self.root, self.error = await self.nas_call(resolve_archive, self.opts, timeout=120)
                    if self.root:
                        save_state(root=str(self.root))
                        log.info("Archiv: %s", self.root)
                    else:
                        log.warning(self.error)
                ok = bool(self.root) and await self.nas_call(is_archive, self.root)
            except Exception:
                ok = False
            if port and not ok and self.root and time.time() - self.mount_reloaded > 120:
                await self.reload_mount()
        if ok != self.online:
            log.info("NAS %s", "erreichbar" if ok else "nicht erreichbar – Vorschau-Modus")
        self.online, self.checked = ok, time.time()
        if ok:
            self.waking_until = 0
        return ok

    # --- Home Assistant / Supervisor ------------------------------------------
    async def ha_post(self, path, payload=None):
        token = os.environ.get("SUPERVISOR_TOKEN", "")
        async with aiohttp.ClientSession() as s:
            async with s.post(SUPERVISOR + path, json=payload or {},
                              headers={"Authorization": f"Bearer {token}"},
                              timeout=aiohttp.ClientTimeout(total=20)) as r:
                return r.status, await r.text()

    async def reload_mount(self):
        """Nach dem Einschalten des NAS den Netzwerkspeicher in HA neu verbinden."""
        self.mount_reloaded = time.time()
        parts = self.root.parts if self.root else ()
        if len(parts) < 3 or parts[1] not in ("media", "share"):
            return
        name = parts[2]
        try:
            status, text = await self.ha_post(f"/mounts/{name}/reload")
            log.info("Netzwerkspeicher „%s“ neu verbinden: %s", name,
                     "ok" if status < 300 else f"{status} {text[:120]}")
        except Exception as e:
            log.info("Netzwerkspeicher konnte nicht neu verbunden werden: %s", e)

    async def wake(self):
        if not self.can_wake:
            return False, "Einschalten ist nicht eingerichtet (MAC-Adresse oder Entität in der Konfiguration)."
        if time.time() - self.last_wake < 30:
            self.waking_until = max(self.waking_until, time.time() + 60)
            return True, "NAS wird bereits eingeschaltet …"
        self.last_wake = time.time()
        if self.wake_entity:
            domain = self.wake_entity.split(".", 1)[0]
            service = {"button": "press", "input_button": "press"}.get(domain, "turn_on")
            path, payload = f"/core/api/services/{domain}/{service}", {"entity_id": self.wake_entity}
        else:
            path, payload = "/core/api/services/wake_on_lan/send_magic_packet", {"mac": self.nas_mac}
        try:
            status, text = await self.ha_post(path, payload)
        except Exception as e:
            return False, f"Home Assistant nicht erreichbar: {e}"
        if status >= 300:
            hint = " – ist die Integration „Wake on LAN“ eingerichtet?" if "wake_on_lan" in path else ""
            log.warning("Einschalten fehlgeschlagen: %s %s", status, text[:200])
            return False, f"Einschalten fehlgeschlagen ({status}){hint}"
        log.info("NAS-Einschalten ausgelöst")
        self.waking_until = time.time() + WAKE_WINDOW
        self.online, self.checked = False, 0
        if self.kick:
            self.kick.set()
        return True, "NAS wird eingeschaltet …"

    # --- Abgleich ---------------------------------------------------------------
    async def sync(self):
        if self.sync_running or not self.root:
            return
        self.sync_running = True
        try:
            t0 = time.time()
            copied, total = await self.nas_call(
                sync_cache, self.root, CACHE, self.large,
                lambda n: log.info("Abgleich: %d Dateien kopiert …", n), timeout=6 * 3600)
            self.last_sync = int(time.time())
            self.sync_info = f"{copied} neu, {total} gesamt"
            save_state(last_sync=self.last_sync, sync_info=self.sync_info)
            if copied:
                log.info("Abgleich fertig: %d Dateien kopiert (%d gesamt) in %ds", copied, total, time.time() - t0)
        except Exception as e:
            log.warning("Abgleich abgebrochen: %s", e)
            self.online, self.checked = False, 0
        finally:
            self.sync_running = False

    async def loop(self):
        """Hintergrund: NAS prüfen, bei Erreichbarkeit abgleichen."""
        self.kick = asyncio.Event()
        while True:
            try:
                ok = await self.check(force=True, resolve=True)
                if ok and time.time() - self.last_sync >= SYNC_INTERVAL - 5:
                    await self.sync()
            except Exception as e:
                log.warning("Hintergrundprüfung: %s", e)
            try:
                await asyncio.wait_for(self.kick.wait(), 10 if self.waking else 60)
            except asyncio.TimeoutError:
                pass
            self.kick.clear()


# ------------------------------------------------------------------ HTTP
def safe_path(root: Path, rel: str):
    rel = rel.lstrip("/")
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        return None
    p = root.joinpath(*parts)
    try:
        p.resolve().relative_to(root.resolve())
    except ValueError:
        return None
    return p


def token_ok(request, token):
    if not token:
        return False
    given = request.query.get("t") or request.cookies.get("wa_token") or ""
    return hmac.compare_digest(given.encode(), token.encode())


@web.middleware
async def access(request, handler):
    arch = request.app["archive"]
    if request.remote == INGRESS_IP or request.path in PUBLIC:
        return await handler(request)
    if not arch.token:
        return web.Response(status=403, text="Direkter Zugriff ist gesperrt. Zugriffs-Token in der "
                                             "Add-on-Konfiguration setzen oder über Home Assistant öffnen.")
    if not token_ok(request, arch.token):
        return web.Response(status=401, text="Zugriffs-Token fehlt oder ist falsch.")
    resp = await handler(request)
    if request.query.get("t"):
        resp.set_cookie("wa_token", arch.token, max_age=31536000, path="/", samesite="Lax")
    return resp


def info_page(msg):
    return web.Response(content_type="text/html", text=f"""<!DOCTYPE html><html lang="de"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>WhatsApp-Archiv</title><style>body{{font:16px -apple-system,sans-serif;max-width:560px;margin:40px auto;
padding:0 16px;color:#333}}h1{{color:#075e54;font-size:20px}}</style></head><body>
<h1>WhatsApp-Archiv</h1><p>{msg}</p><p>Details stehen im Protokoll und in der Dokumentation des Add-ons.</p>
</body></html>""")


def file_response(p: Path, rel: str):
    ctype = EXTRA_TYPES.get(p.suffix.lower()) or mimetypes.guess_type(p.name)[0] or "application/octet-stream"
    # FileResponse unterstützt Range-Anfragen (nötig für Videos auf iOS)
    resp = web.FileResponse(p, chunk_size=256 * 1024, headers={"Content-Type": ctype})
    if rel.startswith("viewer/data/") or rel.endswith(".html"):
        resp.headers["Cache-Control"] = "no-cache"
    else:
        resp.headers["Cache-Control"] = "public, max-age=604800"
    return resp


async def root(request):
    # relative Weiterleitung, damit es unter dem Ingress-Pfad funktioniert
    raise web.HTTPFound("index.html" if request.path == "/viewer/" else "viewer/index.html")


async def viewer_page(request):
    arch = request.app["archive"]
    if not (CACHE / "viewer/data/chats.js").is_file() and not await arch.check():
        return info_page(arch.error if arch.root is None else
                         "Das NAS ist nicht erreichbar und es gibt noch keine lokale Kopie. "
                         "Bitte NAS einschalten – danach werden die Vorschaubilder einmalig übernommen.")
    resp = web.FileResponse(APP_DIR / "viewer.html")
    resp.headers["Cache-Control"] = "no-cache"
    return resp


async def manifest(request):
    return web.json_response({
        "name": "WhatsApp-Archiv", "short_name": "WA-Archiv", "start_url": "./index.html",
        "display": "standalone", "background_color": "#075e54", "theme_color": "#075e54",
        "icons": [{"src": "icon.png", "sizes": "180x180", "type": "image/png"}]})


async def api_status(request):
    arch = request.app["archive"]
    online = await arch.check()
    st = await asyncio.get_running_loop().run_in_executor(None, cache_stats, CACHE)
    return web.json_response({
        "online": online, "waking": arch.waking and not online, "wake": arch.can_wake,
        "large": st["gross"] > 0, "cache": st,
        "last_sync": arch.last_sync, "sync_running": arch.sync_running, "sync_info": arch.sync_info},
        headers={"Cache-Control": "no-store"})


async def api_wake(request):
    arch = request.app["archive"]
    ok, msg = await arch.wake()
    return web.json_response({"ok": ok, "message": msg}, status=200 if ok else 400)


async def static(request):
    arch = request.app["archive"]
    rel = request.match_info["path"]
    if rel == "viewer/icon.png":
        return web.FileResponse(APP_DIR / "icon.png")
    if rel.startswith(CACHED):
        p = safe_path(CACHE, rel)
        if p is not None and p.is_file():
            return file_response(p, rel)
    if not await arch.check():
        raise web.HTTPServiceUnavailable(text="NAS ist ausgeschaltet – Original nicht verfügbar.")
    p = safe_path(arch.root, rel)
    if p is None:
        raise web.HTTPForbidden()
    try:
        is_file = await arch.nas_call(p.is_file)
        if not is_file:
            if await arch.nas_call(p.is_dir):
                raise web.HTTPFound(request.path.rstrip("/") + "/index.html")
            raise web.HTTPNotFound()
    except (asyncio.TimeoutError, OSError):
        arch.online, arch.checked = False, 0
        raise web.HTTPServiceUnavailable(text="Archiv nicht erreichbar – ist das NAS online?")
    return file_response(p, rel)


async def on_startup(app):
    app["bg"] = asyncio.create_task(app["archive"].loop())


async def on_cleanup(app):
    app["bg"].cancel()


def make_app(opts=None, background=True):
    app = web.Application(middlewares=[access])
    app["archive"] = Archive(load_options() if opts is None else opts)
    app.router.add_get("/", root)
    app.router.add_get("/viewer", root)
    app.router.add_get("/viewer/", root)
    app.router.add_get("/viewer/index.html", viewer_page)
    app.router.add_get("/viewer/manifest.json", manifest)
    app.router.add_get("/api/status", api_status)
    app.router.add_post("/api/wake", api_wake)
    app.router.add_get("/{path:.+}", static)
    if background:
        app.on_startup.append(on_startup)
        app.on_cleanup.append(on_cleanup)
    return app


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    CACHE.mkdir(parents=True, exist_ok=True)
    web.run_app(make_app(), host="0.0.0.0", port=PORT, access_log=None)


if __name__ == "__main__":
    main()
