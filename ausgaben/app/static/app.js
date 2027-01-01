"use strict";
/* Ausgaben – Frontend (ohne Build-Schritt, laeuft im HA-Ingress und als iPhone-Web-App) */

// Suche und Filter der Einträge überstehen ein Neuladen der Seite (2 Stunden lang, danach wieder ohne Filter)
const SUCHE_KEY = "ausgaben_suche", SUCHE_LEER = { q: "", kategorie: "", konto: "", herkunft: "", pruefen: false, offen: false, von: "", bis: "", sortierung: "" };
function sucheLaden() {
  try {
    const d = JSON.parse(localStorage.getItem(SUCHE_KEY) || "null");
    if (d && Date.now() - d.zeit < 2 * 3600 * 1000) return { ...SUCHE_LEER, ...d.suche };
  } catch (_) { /* egal */ }
  return { ...SUCHE_LEER };
}
function sucheMerken() {
  try { localStorage.setItem(SUCHE_KEY, JSON.stringify({ zeit: Date.now(), suche: S.suche })); } catch (_) { /* egal */ }
}
const S = {
  meta: null,
  tab: "uebersicht",
  zeitraum: { einheit: "monat", anker: new Date() },
  bandAuswahl: null,
  suche: sucheLaden(),
  liste: { eintraege: [], offset: 0, fertig: false, summe: 0, anzahl: 0 },
  verlauf: { einheit: "monat", kategorie: "" },
  letzteWaehrung: localStorage.getItem("ausgaben_waehrung") || "EUR",
};
const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];
const ansicht = $("#ansicht");
// Was scrollt: normalerweise das Fenster. In der iPhone-/iPad-Web-App (html.rolle, gesetzt in index.html) scrollt body in sich,
// das Fenster steht still: Nach dem Schließen der Tastatur lässt iOS 26 sonst alles Feste (Leiste unten) mitscrollen (WebKit 297779).
// Deshalb nie window.scrollY/scrollTo benutzen, immer „rolle“.
const rolle = {
  innen: document.documentElement.classList.contains("rolle"),
  get el() { return this.innen ? document.body : document.scrollingElement; },
  get y() { return this.innen ? document.body.scrollTop : window.scrollY; },
  get max() { return this.el.scrollHeight - innerHeight; },
  zu(y) { this.innen ? document.body.scrollTo(0, y) : window.scrollTo(0, y); },
  um(y) { (this.innen ? document.body : window).scrollBy(typeof y === "number" ? { top: y } : y); }, // Zahl oder ScrollToOptions
};

// ---------------------------------------------------------------- Hilfen
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const geldFmt = {};
function geld(n, w = "EUR", stellen = 2) {
  const key = w + stellen;
  geldFmt[key] ??= new Intl.NumberFormat("de-DE", { style: "currency", currency: w, minimumFractionDigits: stellen, maximumFractionDigits: stellen });
  return geldFmt[key].format(n ?? 0);
}
const kurzGeld = (n) => (Math.abs(n) >= 1000 ? geld(n, "EUR", 0) : geld(n));
const pad = (n) => String(n).padStart(2, "0");
const isoTag = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const ausIso = (s) => { const [y, m, d] = s.slice(0, 10).split("-").map(Number); return new Date(y, m - 1, d); };
const tagPlus = (d, n) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };
const MONATE = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"];
const MON_KURZ = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"];
const WT = ["So", "Mo", "Di", "Mi", "Do", "Fr", "Sa"];
const WT_LANG = ["Sonntag", "Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag"];
function kw(d) {
  const t = new Date(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()));
  const tag = t.getUTCDay() || 7; t.setUTCDate(t.getUTCDate() + 4 - tag);
  const jahr = new Date(Date.UTC(t.getUTCFullYear(), 0, 1));
  return Math.ceil(((t - jahr) / 86400000 + 1) / 7);
}
function tagLabel(iso) {
  const d = ausIso(iso), heute = new Date(), gestern = tagPlus(heute, -1);
  if (isoTag(d) === isoTag(heute)) return "Heute";
  if (isoTag(d) === isoTag(gestern)) return "Gestern";
  const jahr = d.getFullYear() !== heute.getFullYear() ? ` ${d.getFullYear()}` : "";
  return `${WT_LANG[d.getDay()]}, ${d.getDate()}. ${MONATE[d.getMonth()]}${jahr}`;
}
// Von Hand erfasst = bar: Kartenzahlungen und Abbuchungen kommen automatisch über Trade Republic und die Banken
const barKonto = () => {
  const l = (S.meta?.konten || []).filter((k) => !k.archiviert);
  return l.find((k) => k.name === "Bargeld") || l.find((k) => /\bbar(geld)?\b/i.test(k.name)) || l.find((k) => k.typ === "manuell") || l[0];
};
const kat = (id) => S.meta?.kategorien.find((k) => k.id === id);
const icFarbe = (farbe) => `background:${farbe}22;`;
// Schnelleingabe: Betrag am Ende („Glühwein 12“, „Pizza 8,50 €“) oder am Anfang („12 Glühwein“)
// Gesprochene Beträge (Mikrofon-Knopf oder Diktat der Tastatur): „12 Euro 50“, „zwölf Euro“, „80 Cent“ → „12,50 €“ …
const ZAHLWORT = { null: 0, ein: 1, einen: 1, eins: 1, zwei: 2, zwo: 2, drei: 3, vier: 4, fünf: 5, sechs: 6, sieben: 7, acht: 8, neun: 9, zehn: 10,
  elf: 11, zwölf: 12, dreizehn: 13, vierzehn: 14, fünfzehn: 15, sechzehn: 16, siebzehn: 17, achtzehn: 18, neunzehn: 19,
  zwanzig: 20, dreißig: 30, vierzig: 40, fünfzig: 50, sechzig: 60, siebzig: 70, achtzig: 80, neunzig: 90 };
function zahlwort(w) {
  w = String(w).toLowerCase();
  if (/^\d+$/.test(w)) return +w;
  if (Object.hasOwn(ZAHLWORT, w)) return ZAHLWORT[w];
  for (const [wort, wert] of [["tausend", 1000], ["hundert", 100]]) { // „zweihundertfünfzig“
    const k = w.indexOf(wort);
    if (k < 0) continue;
    const vor = k ? zahlwort(w.slice(0, k)) : 1, nach = w.slice(k + wort.length).replace(/^und/, "");
    const rest = nach ? zahlwort(nach) : 0;
    return vor && vor < wert && rest !== null && rest < wert ? vor * wert + rest : null;
  }
  const m = w.match(/^(.+)und(.+ig|dreißig)$/); // „fünfundzwanzig“
  return m && ZAHLWORT[m[1]] < 10 && ZAHLWORT[m[2]] ? ZAHLWORT[m[1]] + ZAHLWORT[m[2]] : null;
}
// „siebzehn Komma fünf“ → 17,50, „Komma null fünf“ → ,05, „Komma neun neun“ → ,99
function kommaLesen(t) {
  return t.replace(/(\d+|[a-zäöüß]+)\s+komma\s+(\d+|[a-zäöüß]+)(?:\s+(\d|[a-zäöüß]+)(?![a-zäöüß\d]))?/gi, (alles, vor, a, b) => {
    const e = zahlwort(vor), x = zahlwort(a), y = b === undefined ? null : zahlwort(b);
    if (e === null || x === null || x > 99) return alles;
    if (String(a).length === 2 && /^\d+$/.test(a)) return `${e},${a}${b ? " " + b : ""}`;
    if (x < 10 && y !== null && y < 10) return `${e},${x}${y}`;
    return `${e},${x < 10 ? x + "0" : x}${b ? " " + b : ""}`;
  });
}
// mikrofon=true: Text kommt sicher aus der Spracherkennung, dann zählt auch ein Zahlwort ohne „Euro“ („Bäcker fünf“).
// Beim Tippen nicht, sonst würde aus „Formel eins“ ein Betrag.
function gesprochenLesen(text, mikrofon = false) {
  const roh = String(text || "").trim();
  const t = kommaLesen(roh.replace(/[.!?]+$/, "").replace(/(^|\s)(ein|zwei|drei|vier|fünf|sechs|sieben|acht|neun)\s+(?=hundert|tausend)/gi, "$1$2"))
    .replace(/(?<![\d.,])(\d{1,3})\.(\d{3})(?=(?:,\d{1,2})?\s*(?:€|euro))/gi, "$1$2"); // „1.200 €“ → 1200
  const ohneFuer = (n) => n.replace(/\s+(?:für|kostet|kosten|macht)$/i, "").replace(/,$/, "");
  const cent = (c) => String(c).padStart(2, "0");
  let m = t.match(/^(.*?\S)\s+(\d+|[a-zäöüß]+)\s*(?:€|euro)(?:\s+(?:und\s+)?(\d{1,2}|[a-zäöüß]+)(?:\s*cent)?)?$/i);
  if (m) {
    const e = zahlwort(m[2]), c = m[3] === undefined ? 0 : zahlwort(m[3]);
    if (e !== null && c !== null && c < 100) return `${ohneFuer(m[1])} ${e}${c ? "," + cent(c) : ""} €`;
  }
  m = t.match(/^(\d+)\s*(?:€|euro)\s+(\d{2})(?:\s*cent)?\s+(\D.*)$/i); // „12 Euro 50 Fleischerei“
  if (m) return `${m[1]},${m[2]} € ${m[3]}`;
  m = t.match(/^([a-zäöüß]+)\s*(?:€|euro)\s+(?:([a-zäöüß]+|\d{2})\s+)?(\S.*)$/i); // „Zwölf Euro fünfzig Fleischerei“
  if (m && zahlwort(m[1]) !== null) {
    const c = m[2] === undefined ? null : zahlwort(m[2]);
    return c !== null && c < 100 ? `${zahlwort(m[1])},${cent(c)} € ${m[3]}` : `${zahlwort(m[1])} € ${m[2] ? m[2] + " " : ""}${m[3]}`;
  }
  m = t.match(/^(.*?\S)\s+(\d{1,2}|[a-zäöüß]+)\s*cent$/i);
  if (m && zahlwort(m[2]) !== null && zahlwort(m[2]) < 100) return `${ohneFuer(m[1])} 0,${cent(zahlwort(m[2]))} €`;
  m = t.match(/^(.*?\S)\s+(\d+[.,]\d{1,2})\s*(?:€|euro)$/i);
  if (m) return `${ohneFuer(m[1])} ${m[2]} €`;
  if (mikrofon) {
    m = t.match(/^(.*?\S)\s+(\d+|[a-zäöüß]+)\s+(\d{2}|[a-zäöüß]+)$/i); // „Bäcker siebzehn fünfzig“
    if (m && !/^\d+$/.test(m[2] + m[3])) {
      const e = zahlwort(m[2]), c = zahlwort(m[3]);
      if (e !== null && e < 1000 && c >= 10 && c < 100) return `${ohneFuer(m[1])} ${e},${c} €`;
    }
    m = t.match(/^(.*?\S)\s+([a-zäöüß]+)$/i);
    if (m && !/^einen?$/i.test(m[2]) && zahlwort(m[2])) return `${ohneFuer(m[1])} ${zahlwort(m[2])} €`;
    return t;
  }
  return / komma /i.test(roh) && !/ komma /i.test(t) ? t : roh;
}
function schnellLesen(text) {
  const t = gesprochenLesen(text);
  let m = t.match(/^(.*?\S)\s+(?:€\s*)?(\d{1,6}(?:[.,]\d{0,2})?)\s*(?:€|eur|euro)?$/i);
  if (m && /\D/.test(m[1])) return { name: m[1].trim(), betrag: zahlLesen(m[2]), zahl: m[2].replace(/[.,]$/, "") };
  m = t.match(/^(?:€\s*)?(\d{1,6}(?:[.,]\d{0,2})?)\s*(?:€|eur|euro)?\s+(\D.*)$/i);
  if (m) return { name: m[2].trim(), betrag: zahlLesen(m[1]), zahl: m[1].replace(/[.,]$/, "") };
  return null;
}
function zahlLesen(s) {
  if (typeof s === "number") return s;
  s = String(s || "").trim().replace(/\s/g, "");
  if (s.includes(",")) s = s.replace(/\./g, "").replace(",", ".");
  return parseFloat(s);
}
// Teilbetrag beim Aufteilen: „50 %“, „1/3“ und „0,5“ (genau eine Stelle nach „0,“) sind ein Anteil vom Ganzen, alles andere Beträge –
// „0,50“ sind also 50 Cent. Ergebnis: { betrag, anteil: wurde als Anteil eingegeben }
function teilLesen(s, gesamt) {
  const t = String(s ?? "").replace(/\s/g, "");
  const bruch = typeof s === "number" ? null : t.match(/^(\d+)\/(\d+)$/), prozent = t.endsWith("%");
  const faktor = bruch ? bruch[1] / bruch[2] : prozent ? zahlLesen(t.slice(0, -1)) / 100 : typeof s !== "number" && /^0?[.,]\d$/.test(t) ? zahlLesen(t.replace(".", ",")) : null;
  if (faktor === null) return { betrag: zahlLesen(s) || 0, anteil: false };
  return { betrag: Number.isFinite(faktor) ? Math.round(gesamt * faktor * 100) / 100 : 0, anteil: true };
}

function toast(text, aktion) {
  const t = $("#toast");
  t.innerHTML = esc(text) + (aktion ? `<button>${esc(aktion.label)}</button>` : "");
  t.hidden = false;
  if (aktion) $("button", t).onclick = () => { t.hidden = true; aktion.fn(); };
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (t.hidden = true), aktion ? 5000 : 2600);
}

// iOS bricht haengende Anfragen (z. B. POST im Flugmodus) nicht immer per AbortController ab:
// deshalb zusaetzlich selbst nach Ablauf der Frist aufgeben.
function mitFrist(promise, ms) {
  if (!ms) return promise;
  return Promise.race([promise, new Promise((_, nein) => setTimeout(() => nein(new Error("Zeitlimit")), ms + 300))]);
}
class OfflineFehler extends Error {
  constructor() { super("Offline – das geht erst wieder mit Verbindung"); this.offline = true; }
}
async function api(pfad, opt = {}) {
  const init = { method: opt.method || "GET", headers: {}, credentials: "same-origin" };
  const token = localStorage.getItem("ausgaben_token");
  if (token) init.headers["X-Ausgaben-Token"] = token;
  if (opt.body instanceof FormData || opt.body instanceof Blob) init.body = opt.body;
  else if (opt.body !== undefined) { init.body = JSON.stringify(opt.body); init.headers["Content-Type"] = "application/json"; }
  // Ohne Netz (z. B. Flugmodus mit VPN) haengen Anfragen sonst sehr lange: Zeitgrenze setzen.
  const abbruch = new AbortController();
  // Lange Vorgaenge (Import, Bankabruf, KI) ohne Grenze; Lesen 30 s; im Offline-Zustand kurz.
  const grenze = opt.zeitlimit ?? (S.offline ? 4000 : (init.method === "GET" ? 30000 : null));
  const timer = grenze ? setTimeout(() => abbruch.abort(), grenze) : null;
  init.signal = abbruch.signal;
  let r;
  try { r = await mitFrist(fetch("api/" + pfad, init), grenze); } catch (_) { offlineMelden(null); throw new OfflineFehler(); }
  finally { clearTimeout(timer); }
  const offlineStand = r.headers.get("X-Ausgaben-Offline");
  if (offlineStand !== null) { offlineMelden(+offlineStand || null); if (r.status === 503) throw new OfflineFehler(); }
  else if (r.status !== 503) onlineMelden();
  if (r.status === 401) { anmeldungZeigen(); throw new Error("Nicht angemeldet"); }
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail || msg; } catch (_) { /* leer */ }
    throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
  }
  return opt.roh ? r : r.json();
}
const qs = (o) => new URLSearchParams(Object.entries(o).filter(([, v]) => v !== "" && v != null && v !== false)).toString();

// ---------------------------------------------------------------- Offline-Betrieb
const WS_KEY = "ausgaben_warteschlange";
const wsLesen = () => { try { return JSON.parse(localStorage.getItem(WS_KEY) || "[]"); } catch (_) { return []; } };
const wsSchreiben = (l) => localStorage.setItem(WS_KEY, JSON.stringify(l));
const neueRef = () => (crypto.randomUUID ? crypto.randomUUID() : Date.now().toString(36) + Math.random().toString(36).slice(2));

function offlineMelden(stand) {
  if (!S.offline) { S.offline = { stand }; wiederverbindenPlanen(); }
  else if (stand && (!S.offline.stand || stand < S.offline.stand)) S.offline.stand = stand;
  leisteZeigen();
}
function onlineMelden() {
  if (!S.offline) return;
  S.offline = null; leisteZeigen();
  warteschlangeSenden();
}
// Verbindungstest direkt zum Server (am Service Worker vorbei). Unterscheidet „keine Antwort“
// (nicht im Netz, VPN aus) von „sofort abgelehnt“ (Port belegt, Zertifikat abgelehnt, Adresse falsch).
async function verbindungTesten(ms = 6000) {
  const t0 = performance.now();
  const ab = new AbortController();
  const tm = setTimeout(() => ab.abort(), ms);
  try {
    const r = await mitFrist(fetch("api/ping?t=" + Date.now(), { cache: "no-store", credentials: "same-origin", signal: ab.signal,
      headers: { "X-Ausgaben-Token": localStorage.getItem("ausgaben_token") || "" } }), ms);
    let d = {};
    try { d = await r.json(); } catch (_) { /* egal */ }
    return { ok: r.status === 200 && d.ok === true, status: r.status, ms: Math.round(performance.now() - t0), fremd: d.ok !== true && r.status !== 401 };
  } catch (e) {
    return { ok: false, zeitlimit: ab.signal.aborted || e?.message === "Zeitlimit", ms: Math.round(performance.now() - t0), fehler: String(e?.message || e) };
  } finally { clearTimeout(tm); }
}
const heimnetzAdresse = () => /^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)/.test(location.hostname);
function verbindungsText(t) {
  if (t.ok) return `Server erreichbar (${t.ms} ms)`;
  if (t.status === 401) return "Server erreichbar, aber nicht angemeldet (Token)";
  if (t.status) return t.fremd ? `Unter ${location.host} antwortet ein anderer Dienst (HTTP ${t.status}), nicht das Ausgaben-Add-on`
    : `Server antwortet mit Fehler ${t.status}`;
  if (heimnetzAdresse() && !t.zeitlimit) return `${location.hostname} gibt es nur im Heimnetz. Unterwegs (Mobilfunk) braucht es Tailscale mit Subnetz-Route – sonst Port 8443 oder Zertifikat prüfen`;
  if (t.zeitlimit) return `Keine Antwort von ${location.host} – nicht im Heimnetz bzw. Tailscale aus, oder das Add-on läuft nicht`;
  return `Verbindung zu ${location.host} nach ${t.ms} ms abgelehnt` + (location.protocol === "https:" ? " – Port nicht freigegeben/belegt oder Zertifikat nicht vertraut" : "");
}
let wvTimer = null;
function wiederverbindenPlanen(ms = 8000) {
  clearTimeout(wvTimer);
  wvTimer = setTimeout(wiederverbinden, ms);
}
async function wiederverbinden() {
  if (!S.offline || S.verbindetNeu) return;
  if (document.visibilityState !== "visible") { wiederverbindenPlanen(); return; }
  S.verbindetNeu = true;
  try {
    const t = await verbindungTesten();
    S.offline && (S.offline.test = t);
    if (t.ok) {
      onlineMelden();
      if (S.startOffen) { S.startOffen = false; start(); return; }
      try { await metaLaden(); if ($("#sheet").hidden) neuZeichnen(); } catch (_) { /* naechster Versuch */ }
    }
  } finally {
    S.verbindetNeu = false;
    if (S.offline) wiederverbindenPlanen(15000);
  }
}
async function leisteAntippen() {
  if (!S.offline) { warteschlangeSenden(true); return; }
  toast("Teste Verbindung …");
  const t = await verbindungTesten();
  if (S.offline) S.offline.test = t;
  if (t.ok) {
    onlineMelden(); toast("Wieder verbunden");
    try { await metaLaden(); if ($("#sheet").hidden) neuZeichnen(); } catch (_) { /* egal */ }
  } else toast(verbindungsText(t), { label: "Details", fn: () => { S.tab = "mehr"; $$(".tabs [data-tab]").forEach((x) => x.classList.toggle("aktiv", x.dataset.tab === "mehr")); offlineAnsicht(); } });
}
function leisteZeigen() {
  let el = $("#offline-leiste");
  if (!el) { el = document.createElement("button"); el.id = "offline-leiste"; document.body.appendChild(el); el.onclick = leisteAntippen; }
  const n = wsLesen().length;
  const teile = [];
  if (S.offline) {
    const d = S.offline.stand ? new Date(S.offline.stand) : null;
    const heute = d && d.toDateString() === new Date().toDateString();
    teile.push("Offline" + (d ? ` · Stand ${d.toLocaleString("de-DE", heute ? { hour: "2-digit", minute: "2-digit" } : { day: "numeric", month: "numeric", hour: "2-digit", minute: "2-digit" })}` : ""));
  }
  if (n) teile.push(`${n} ${n === 1 ? "Eintrag wartet" : "Einträge warten"}`);
  el.textContent = teile.join(" · ");
  el.hidden = !teile.length;
  document.documentElement.classList.toggle("mit-offline-leiste", !!teile.length);
}
function wartendeAktualisieren() {
  if (S.tab === "eintraege" && $("#liste")) {
    const s = S.suche;
    if (!s.q && !s.kategorie && !s.konto && !s.herkunft && !s.pruefen && !s.offen && !s.von && !s.bis) wartendeEinbauen($("#liste"));
  } else if (S.tab === "uebersicht" && $("#letzte")) wartendeEinbauen($("#letzte"));
}
function inWarteschlange(x) {
  const l = wsLesen(); l.push({ ...x, zeit: Date.now() });
  try { wsSchreiben(l); } catch (_) { throw new Error("Der Speicher auf dem Gerät ist voll, der Eintrag wurde nicht gespeichert"); }
  leisteZeigen();
}
async function warteschlangeSenden(vonHand = false) {
  if (S.sendetWs || !wsLesen().length) return;
  S.sendetWs = true;
  let gesendet = 0;
  try {
    for (;;) {
      const l = wsLesen();
      if (!l.length) break;
      const x = l[0];
      try {
        if (x.art === "eintrag") {
          await api("eintraege", { method: "POST", body: x.daten });
        } else if (x.art === "beleg") {
          const r = await api("beleg", { method: "POST", body: { bild: x.bild } });
          if (r.lesbar && r.betrag != null) {
            await api("eintraege", { method: "POST", body: {
              client_ref: x.ref, pruefen: true, datum: r.datum ? `${r.datum}T${r.uhrzeit || "12:00"}` : x.datum,
              betrag: r.betrag, waehrung: r.waehrung || "EUR", kategorie_id: r.kategorie_id, konto_id: r.konto_id || x.konto_id,
              bezeichnung: r.bezeichnung || r.haendler || "Kassenbon", notiz: "Offline fotografierter Kassenbon, bitte prüfen" } });
          } else {
            toast(`Ein offline fotografierter Kassenbon war nicht lesbar: ${r.hinweis || "bitte von Hand erfassen"}`);
          }
        }
      } catch (e) {
        if (e.offline || e.message === "Nicht angemeldet") throw e;
        toast(`Nicht übertragen: ${e.message}`); // fehlerhafter Eintrag blockiert nicht die übrigen
      }
      const rest = wsLesen(); rest.shift(); wsSchreiben(rest);
      gesendet++;
    }
  } catch (e) {
    if (vonHand) toast(e.message);
  } finally {
    S.sendetWs = false;
    leisteZeigen();
    if (gesendet) {
      toast(`${gesendet} offline ${gesendet === 1 ? "erfasster Eintrag" : "erfasste Einträge"} übertragen`);
      try { await metaLaden(); neuZeichnen(); } catch (_) { /* egal */ }
    }
  }
}
window.addEventListener("online", () => { if (S.offline) wiederverbinden(); else warteschlangeSenden(); });
window.addEventListener("unhandledrejection", (ev) => {
  if (ev.reason && ev.reason.offline) { ev.preventDefault(); toast(ev.reason.message); }
});
setInterval(() => { if (wsLesen().length && document.visibilityState === "visible") warteschlangeSenden(); }, 30000);

// Grunddaten (Kategorien, Konten …) zusaetzlich im Geraet merken: falls der Offline-Speicher des
// Service Workers sie nicht hat (z. B. von iOS geleert), startet die App trotzdem ohne Netz.
const META_KEY = "ausgaben_meta";
async function metaLaden() {
  try {
    S.meta = await api("meta");
    try { localStorage.setItem(META_KEY, JSON.stringify(S.meta)); } catch (_) { /* Speicher voll: egal */ }
  } catch (e) {
    if (!e.offline || S.meta) throw e;
    let alt = null;
    try { alt = JSON.parse(localStorage.getItem(META_KEY) || "null"); } catch (_) { /* leer */ }
    if (!alt) throw e;
    S.meta = alt;
  }
  $(".tabs [data-tab=mehr]")?.classList.toggle("punkt", !!S.meta.update?.verfuegbar);
  // einmalig: bisher nur auf diesem Gerät gespeicherte Listen der wiederkehrenden Ausgaben zum Server bringen
  for (const [k, lokal] of [["wk_fix", "ausgaben_wk_fix"], ["wk_ignoriert", "ausgaben_wk_ignoriert"]]) {
    if (S.meta.einstellungen && S.meta.einstellungen[k] == null) {
      let l = []; try { l = JSON.parse(localStorage.getItem(lokal) || "[]"); } catch (_) { /* leer */ }
      if (l.length) api("einstellungen", { method: "PUT", body: { [k]: l } }).then(() => { S.meta.einstellungen[k] = l; }).catch(() => {});
    }
  }
  const d = S.meta.darstellung;
  if (d?.farben) S.design.farben = d.farben;
  if (d && (d.design !== S.design.id || d.modus !== S.design.modus || (d.layout || "klassisch") !== S.design.layout)) designAnwenden(d.design, d.modus, d.layout);
  return S.meta;
}

// ---------------------------------------------------------------- Design
// Zwei Ebenen: das Layout („klassisch“ = app.css, „ios“ = zusätzlich ios.css, wirkt über html.ios) und die Farbe
// (DESIGNS). Jedes Layout merkt sich seine Farbe. Gespeichert am Server (meta.darstellung) und im Gerät
// (ausgaben_design), damit der Start ohne Aufblitzen klappt (Skript in index.html).
const DESIGNS = {"salbei":{"name":"Salbei","hell":{"grund":"#F3F5F4","flaeche":"#FFFFFF","flaeche-2":"#E9EEEC","tinte":"#16201C","leise":"#66736D","linie":"#DCE3E0","akzent":"#1E6B52","akzent-zart":"#DCEDE6","pruefen":"#A3461F","pruefen-zart":"#F6E4DA","gutschrift":"#2E7D5B","auf-akzent":"#FFFFFF"},"dunkel":{"grund":"#0F1513","flaeche":"#18201D","flaeche-2":"#212B27","tinte":"#E8EEEB","leise":"#93A39B","linie":"#2A3531","akzent":"#5CC29A","akzent-zart":"#1D3A2F","pruefen":"#F08A5D","pruefen-zart":"#3A2519","gutschrift":"#6FD0A4","auf-akzent":"#08130F"}},"ozean":{"name":"Ozean","hell":{"grund":"#F2F5F9","flaeche":"#FFFFFF","flaeche-2":"#E6ECF4","tinte":"#121C2B","leise":"#5F6B7C","linie":"#D9E1EC","akzent":"#1F5FAE","akzent-zart":"#DCE8F7","pruefen":"#A3461F","pruefen-zart":"#F7E3D9","gutschrift":"#2C7A57","auf-akzent":"#FFFFFF"},"dunkel":{"grund":"#0D131C","flaeche":"#161E2A","flaeche-2":"#1F2937","tinte":"#E6ECF4","leise":"#8E9BAE","linie":"#283343","akzent":"#6FA8F0","akzent-zart":"#1A2C46","pruefen":"#F08A5D","pruefen-zart":"#3A2519","gutschrift":"#6FD0A4","auf-akzent":"#0A1220"}},"nordlicht":{"name":"Nordlicht","hell":{"grund":"#F0F6F6","flaeche":"#FFFFFF","flaeche-2":"#E2EEEE","tinte":"#0F1F22","leise":"#56696C","linie":"#D3E3E4","akzent":"#0B6E77","akzent-zart":"#D3EEF0","pruefen":"#A3461F","pruefen-zart":"#F7E3D9","gutschrift":"#2E7D5B","auf-akzent":"#FFFFFF"},"dunkel":{"grund":"#0A1220","flaeche":"#111B2D","flaeche-2":"#18253A","tinte":"#E3EEF6","leise":"#8FA3B8","linie":"#22324A","akzent":"#3DD6C5","akzent-zart":"#123A44","pruefen":"#F08A5D","pruefen-zart":"#3A2519","gutschrift":"#7CE0A8","auf-akzent":"#04201F"}},"lavendel":{"name":"Lavendel","hell":{"grund":"#F5F3F9","flaeche":"#FFFFFF","flaeche-2":"#ECE8F4","tinte":"#1C1729","leise":"#6B6480","linie":"#E0DBEB","akzent":"#5B3FB0","akzent-zart":"#E6DFF7","pruefen":"#A3461F","pruefen-zart":"#F6E4DA","gutschrift":"#2E7D5B","auf-akzent":"#FFFFFF"},"dunkel":{"grund":"#120F1A","flaeche":"#1B1724","flaeche-2":"#25202F","tinte":"#ECE8F4","leise":"#9E97B2","linie":"#2F293B","akzent":"#A893F2","akzent-zart":"#2A2245","pruefen":"#F08A5D","pruefen-zart":"#3A2519","gutschrift":"#6FD0A4","auf-akzent":"#140C2A"}},"beere":{"name":"Beere","hell":{"grund":"#F7F2F4","flaeche":"#FFFFFF","flaeche-2":"#F0E6EA","tinte":"#241419","leise":"#7A626B","linie":"#E9DCE1","akzent":"#A3264F","akzent-zart":"#F6DDE6","pruefen":"#8C4C0D","pruefen-zart":"#F7E8D6","gutschrift":"#2E7D5B","auf-akzent":"#FFFFFF"},"dunkel":{"grund":"#170F12","flaeche":"#21161A","flaeche-2":"#2B1D23","tinte":"#F2E6EA","leise":"#A9939B","linie":"#362730","akzent":"#F07AA0","akzent-zart":"#3F1D2B","pruefen":"#F2A65A","pruefen-zart":"#3A2A17","gutschrift":"#6FD0A4","auf-akzent":"#1A0810"}},"koralle":{"name":"Koralle","hell":{"grund":"#FAF4F1","flaeche":"#FFFFFF","flaeche-2":"#F3E8E3","tinte":"#25150F","leise":"#7A6359","linie":"#EBDDD6","akzent":"#A83A22","akzent-zart":"#FBE0D8","pruefen":"#6E46B0","pruefen-zart":"#EDE3F7","gutschrift":"#2E7D5B","auf-akzent":"#FFFFFF"},"dunkel":{"grund":"#18110E","flaeche":"#221915","flaeche-2":"#2D211C","tinte":"#F5EAE5","leise":"#AE9990","linie":"#382A24","akzent":"#FF8A70","akzent-zart":"#46231A","pruefen":"#B69CF5","pruefen-zart":"#2C2341","gutschrift":"#6FD0A4","auf-akzent":"#2A0B04"}},"bernstein":{"name":"Bernstein","hell":{"grund":"#F8F5EF","flaeche":"#FFFFFF","flaeche-2":"#F0EADF","tinte":"#221B10","leise":"#75695A","linie":"#E6DECF","akzent":"#8F5400","akzent-zart":"#F6E7C8","pruefen":"#B23A3A","pruefen-zart":"#F6DCDC","gutschrift":"#2E7D5B","auf-akzent":"#FFFFFF"},"dunkel":{"grund":"#15120C","flaeche":"#1F1A12","flaeche-2":"#29231A","tinte":"#F3ECDF","leise":"#A89C88","linie":"#352D21","akzent":"#F2B544","akzent-zart":"#3C2E12","pruefen":"#F07A7A","pruefen-zart":"#3C1C1C","gutschrift":"#6FD0A4","auf-akzent":"#1E1404"}},"graphit":{"name":"Graphit","hell":{"grund":"#F4F4F5","flaeche":"#FFFFFF","flaeche-2":"#E9E9EB","tinte":"#18181B","leise":"#66666E","linie":"#DEDEE2","akzent":"#27272A","akzent-zart":"#E4E4E7","pruefen":"#AE3A09","pruefen-zart":"#FBE4D8","gutschrift":"#2E7D5B","auf-akzent":"#FFFFFF"},"dunkel":{"grund":"#0C0C0E","flaeche":"#17171A","flaeche-2":"#222226","tinte":"#ECECEE","leise":"#9A9AA3","linie":"#2C2C31","akzent":"#E8E8EB","akzent-zart":"#2A2A2F","pruefen":"#FB923C","pruefen-zart":"#3A2414","gutschrift":"#6FD0A4","auf-akzent":"#111113"}},"system":{"name":"iOS-Blau","hell":{"grund":"#F2F2F7","flaeche":"#FFFFFF","flaeche-2":"#E8E8ED","tinte":"#000000","leise":"#6C6C70","linie":"#DADADF","akzent":"#0088FF","akzent-zart":"#DBEEFF","pruefen":"#C55300","pruefen-zart":"#FFEAD9","gutschrift":"#008932","auf-akzent":"#FFFFFF"},"dunkel":{"grund":"#000000","flaeche":"#1C1C1E","flaeche-2":"#2C2C2E","tinte":"#FFFFFF","leise":"#98989F","linie":"#3A3A3C","akzent":"#0091FF","akzent-zart":"#0A2C4A","pruefen":"#FF9230","pruefen-zart":"#3B2512","gutschrift":"#30D158","auf-akzent":"#FFFFFF"}}};
const LAYOUTS = { klassisch: { name: "Klassisch", farbe: "salbei" }, ios: { name: "iOS", farbe: "system" } };
const MODI = [["auto", "Automatisch"], ["hell", "Hell"], ["dunkel", "Dunkel"]];
const dunkelAbfrage = matchMedia("(prefers-color-scheme: dark)");
S.design = (() => {
  let d = null;
  try { d = JSON.parse(localStorage.getItem("ausgaben_design") || "null"); } catch (_) { /* Standard */ }
  return { id: d?.id || "salbei", modus: d?.modus || "auto", layout: LAYOUTS[d?.layout] ? d.layout : "klassisch", farben: d?.farben || {} };
})();
const istIos = () => S.design.layout === "ios";
const istDunkel = (modus = S.design.modus) => modus === "dunkel" || (modus === "auto" && dunkelAbfrage.matches);
const layoutFarbe = (layout) => (DESIGNS[S.design.farben[layout]] ? S.design.farben[layout] : LAYOUTS[layout].farbe);
function designAnwenden(id = S.design.id, modus = S.design.modus, layout = S.design.layout) {
  if (!LAYOUTS[layout]) layout = "klassisch";
  if (!DESIGNS[id]) id = LAYOUTS[layout].farbe;
  if (!MODI.some(([m]) => m === modus)) modus = "auto";
  const farben = { ...S.design.farben, [layout]: id };
  S.design = { id, modus, layout, farben };
  const dunkel = istDunkel();
  const v = DESIGNS[id][dunkel ? "dunkel" : "hell"];
  const wurzel = document.documentElement, st = wurzel.style;
  wurzel.classList.toggle("ios", layout === "ios");
  wurzel.classList.toggle("dunkel", dunkel);
  for (const [k, w] of Object.entries(v)) st.setProperty("--" + k, w);
  st.colorScheme = dunkel ? "dark" : "light";
  document.querySelectorAll('meta[name="theme-color"]').forEach((m) => { m.removeAttribute("media"); m.content = v.grund; });
  try { localStorage.setItem("ausgaben_design", JSON.stringify({ id, modus, layout, farben, hell: DESIGNS[id].hell, dunkel: DESIGNS[id].dunkel })); } catch (_) { /* egal */ }
}
dunkelAbfrage.addEventListener("change", () => { if (S.design.modus === "auto") designAnwenden(); });
designAnwenden();

function designVorschau(d) {
  const halb = (v) => `<div class="halb" style="background:${v.grund}">
      <div class="mini" style="background:${v.flaeche}"><div class="strich" style="background:${v.tinte};width:70%"></div><div class="strich" style="background:${v.leise};width:45%;opacity:.7"></div>
        <div class="balken"><i style="background:${v.akzent};height:55%"></i><i style="background:${v.akzent};height:100%"></i><i style="background:${v["flaeche-2"]};height:35%"></i><i style="background:${v.akzent};height:75%"></i></div></div>
      <span class="punkt" style="background:${v["pruefen-zart"]};box-shadow:inset 0 0 0 2px ${v.pruefen}"></span>
      <span class="knopf-mini" style="background:${v.akzent}"></span></div>`;
  return `<div class="vorschau">${halb(d.hell)}${halb(d.dunkel)}</div>`;
}
function farbpunkte(id) {
  const d = DESIGNS[id] || DESIGNS.salbei;
  return `<span class="farbpunkte"><i style="background:${d.hell.akzent}"></i><i style="background:${d.dunkel.akzent}"></i><i style="background:${d.hell.pruefen}"></i></span>`;
}
async function offlineAnsicht() {
  const test = await verbindungTesten();
  if (test.ok && S.offline) onlineMelden();
  let h;
  try { h = await api("https"); } catch (_) {
    h = { namen: [], eigene: [], port: 8443, gueltig_bis: null, fingerabdruck: "–" };
  }
  const ip = (h.namen.find((n) => /^\d+\.\d+\.\d+\.\d+$/.test(n)) || location.hostname);
  const httpsAdresse = `https://${ip}:${h.port}`;
  const httpAdresse = `${location.protocol}//${location.host}`;
  const istHttps = location.protocol === "https:";
  const sw = !!navigator.serviceWorker?.controller;
  const n = wsLesen().length;
  const tipps = test.ok ? "" : `<ul class="anleitung leise" style="font-size:14px">
      <li>Im Heimnetz oder Tailscale eingeschaltet? Öffne zum Vergleich in Safari <span class="zahl">${esc(location.origin)}</span>.</li>
      ${heimnetzAdresse() ? `<li><b>${esc(location.hostname)}</b> ist eine Heimnetz-Adresse. Unterwegs erreichst du sie nur, wenn Tailscale auf dem iPhone an ist und das Tailscale-Add-on das Heimnetz als Subnetz-Route freigibt (in der Tailscale-Verwaltung bestätigen).</li>` : ""}
      ${location.protocol === "https:" ? `<li>Home Assistant → Add-on Ausgaben → Netzwerk: Port <b>8443</b> muss eingetragen sein. Nutzt ein anderes Add-on (z. B. UniFi) denselben Port, bekommt es dort einen anderen.</li>
      <li>Hat der Home-Assistant-Server eine neue IP-Adresse? Dann die App unter der neuen Adresse neu ablegen (Adresse am besten im Router fest vergeben).</li>
      <li>Zertifikat noch vertraut? Einstellungen → Allgemein → Info → Zertifikatsvertrauenseinstellungen → „Ausgaben Add-on CA“.</li>` : ""}
    </ul>`;
  unterseite("Offline & HTTPS", `
    <div class="mehr-liste">
      <div class="zeile">Adresse<span class="rechts zahl">${esc(location.host)}</span></div>
      <div class="zeile" style="display:block">Verbindungstest<br><small class="${test.ok ? "leise" : ""}" style="${test.ok ? "" : "color:var(--pruefen)"}">${esc(verbindungsText(test))}</small></div>
    </div>
    <div class="knopfreihe"><button class="knopf zweit" id="o-test">Erneut testen</button></div>
    ${tipps}
    <div class="mehr-liste">
      <div class="zeile">Diese Verbindung<span class="rechts">${istHttps ? "HTTPS ✓" : "HTTP (ohne Offline)"}</span></div>
      <div class="zeile">Offline-Speicher<span class="rechts">${sw ? "aktiv ✓" : istHttps ? "startet beim nächsten Öffnen" : "nicht möglich"}</span></div>
      <div class="zeile">Warten auf Übertragung<span class="rechts">${n}</span></div>
    </div>
    ${n ? '<div class="knopfreihe"><button class="knopf zweit" id="o-senden">Jetzt übertragen</button></div>' : ""}
    ${istHttps && sw ? `<p class="leise" style="font-size:14px;margin:12px 4px">Alles eingerichtet. Ohne Netz startet die App mit dem letzten Stand; neue Ausgaben und Kassenbon-Fotos werden gespeichert und automatisch übertragen.</p>` : `
    <div class="abschnitt">Einrichtung auf dem iPhone (einmalig)</div>
    <ol class="anleitung">
      <li><b>Zertifikat laden:</b> In <b>Safari</b> (nicht in der Homescreen-App) <span class="zahl">${esc(httpAdresse)}/zertifikat.crt</span> öffnen und „Zulassen“ tippen.
        <div class="knopfreihe"><a class="knopf zweit" href="zertifikat.crt" target="_blank" rel="noopener">Zertifikat herunterladen</a><button class="knopf zweit" id="o-kopie1">Adresse kopieren</button></div></li>
      <li><b>Profil installieren:</b> Einstellungen → Allgemein → VPN &amp; Geräteverwaltung → „Ausgaben Add-on CA“ → Installieren.</li>
      <li><b>Vertrauen einschalten:</b> Einstellungen → Allgemein → Info → ganz unten Zertifikatsvertrauenseinstellungen → „Ausgaben Add-on CA“ einschalten.</li>
      <li><b>App neu ablegen:</b> In Safari <span class="zahl">${esc(httpsAdresse)}</span> öffnen, Token eingeben, Teilen → Zum Home-Bildschirm. Die alte Homescreen-App kannst du danach löschen.
        <div class="knopfreihe"><button class="knopf zweit" id="o-kopie2">Adresse kopieren</button></div></li>
      <li>Die neue App einmal mit Verbindung öffnen, damit sie den aktuellen Stand speichert.</li>
    </ol>`}
    <div class="abschnitt">Zertifikat</div>
    <div class="mehr-liste">
      <div class="zeile">Gilt für<span class="rechts">${esc(h.namen.join(", ") || "–")}</span></div>
      <div class="zeile">Erneuert sich automatisch, aktuell bis<span class="rechts">${h.gueltig_bis ? new Date(h.gueltig_bis).toLocaleDateString("de-DE") : "–"}</span></div>
      <div class="zeile" style="display:block">Fingerabdruck<br><small class="leise zahl" style="word-break:break-all">${esc(h.fingerabdruck)}</small></div>
    </div>
    <label class="feld" style="margin-top:12px"><span>Weitere Adressen (Komma-getrennt, z. B. Tailscale-Namen)</span><input id="o-namen" value="${esc(h.eigene.join(", "))}" autocomplete="off" autocapitalize="off"></label>
    <div class="knopfreihe" style="margin-top:0"><button class="knopf zweit" id="o-sichern">Sichern</button></div>
    <p class="leise" style="font-size:13px;margin:8px 4px">Adressen, unter denen du die App aufrufst, lernt das Add-on automatisch. Ohne Netz gehen Bankabrufe, KI und Änderungen an bestehenden Einträgen nicht; neue Ausgaben und Kassenbon-Fotos schon.</p>`);
  const kopieren = async (t) => { try { await navigator.clipboard.writeText(t); toast("Adresse kopiert"); } catch (_) { toast(t); } };
  $("#o-kopie1")?.addEventListener("click", () => kopieren(`${httpAdresse}/zertifikat.crt`));
  $("#o-kopie2")?.addEventListener("click", () => kopieren(httpsAdresse));
  $("#o-senden")?.addEventListener("click", async () => { await warteschlangeSenden(true); offlineAnsicht(); });
  $("#o-test").onclick = async () => {
    await offlineAnsicht();
    if (!S.offline && S.startOffen) { S.startOffen = false; start(); }
  };
  $("#o-sichern").onclick = async () => {
    await api("https", { method: "PUT", body: { eigene: $("#o-namen").value.split(",").map((x) => x.trim()).filter(Boolean) } });
    toast("Gesichert, Zertifikat aktualisiert"); offlineAnsicht();
  };
}

const STARTSEITEN = { uebersicht: "Übersicht", eintraege: "Einträge", bilanz: "Haushaltsbilanz", verlauf: "Verlauf" };
function startseiteSheet() {
  const aktuell = S.meta.darstellung.startseite || "uebersicht";
  sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><span style="width:60px"></span><h3>Startseite</h3><button data-zu>Fertig</button></div>
    <p class="leise" style="font-size:14px;margin:4px 4px 10px">Diese Seite erscheint beim Öffnen der App, auf allen Geräten.</p>
    <div class="mehr-liste">${Object.entries(STARTSEITEN).map(([id, name]) => `<button data-start="${id}">${esc(name)}<span class="rechts wahl">${id === aktuell ? "✓" : ""}</span></button>`).join("")}</div>`, { menue: $("#m-start") });
  $$("[data-start]").forEach((b) => (b.onclick = async () => {
    try { S.meta = await api("einstellungen", { method: "PUT", body: { startseite: b.dataset.start } }); }
    catch (err) { toast(err.message); return; }
    sheetSchliessen(); toast(`Startseite: ${STARTSEITEN[b.dataset.start]}`); mehrAnsicht();
  }));
}

// Kleine Zeichnung eines Layouts in seiner eigenen Farbe: Titel, Diagramm, Liste, Leiste
function layoutVorschau(layout) {
  const v = DESIGNS[layoutFarbe(layout)][istDunkel() ? "dunkel" : "hell"];
  return `<span class="lv lv-${layout}" aria-hidden="true" style="--g:${v.grund};--f:${v.flaeche};--f2:${v["flaeche-2"]};--t:${v.tinte};--l:${v.leise};--a:${v.akzent}">
    <i class="lv-titel"></i><i class="lv-karte"><b style="height:38%"></b><b style="height:74%"></b><b style="height:52%"></b><b style="height:100%"></b><b style="height:63%"></b></i>
    <i class="lv-liste"><b></b><b></b></i><i class="lv-leiste"><b></b><b></b><b></b><b></b></i><i class="lv-plus"></i></span>`;
}
function designAnsicht() {
  const zeichnen = () => {
    const standard = LAYOUTS[S.design.layout].farbe; // Farbe, die zum Layout gehört, steht vorne
    const farben = Object.entries(DESIGNS).sort(([a], [b]) => (b === standard) - (a === standard));
    unterseite("Design", `
      <div class="abschnitt" style="margin-top:6px">Layout</div>
      <div class="layout-wahl" role="radiogroup" aria-label="Layout">${Object.entries(LAYOUTS).map(([id, l]) => `<button class="layout-karte ${S.design.layout === id ? "aktiv" : ""}" data-layout="${id}" role="radio" aria-checked="${S.design.layout === id}">
        ${layoutVorschau(id)}<span class="name">${esc(l.name)}</span><span class="lk-punkt" aria-hidden="true"></span></button>`).join("")}</div>
      <p class="leise" style="font-size:13px;margin:8px 4px 0">${istIos() ? "Wie die aktuellen Apps von Apple: schwebende Leiste, große Titel, Listen und Schalter im iOS-Stil." : "Das bisherige Aussehen der App."} Jedes Layout merkt sich seine Farbe.</p>
      <div class="abschnitt">Erscheinungsbild</div>
      <div class="segment" role="tablist">${MODI.map(([m, t]) => `<button data-modus="${m}" class="${S.design.modus === m ? "aktiv" : ""}">${t}</button>`).join("")}</div>
      <p class="leise" style="font-size:13px;margin:8px 4px 0">${S.design.modus === "auto" ? "Hell oder dunkel folgt der Einstellung deines Geräts." : S.design.modus === "hell" ? "Immer hell, unabhängig vom Gerät." : "Immer dunkel, unabhängig vom Gerät."}</p>
      <div class="abschnitt">Farbe</div>
      <div class="design-gitter" style="margin-top:0">${farben.map(([id, d]) => `<button class="design-karte ${S.design.id === id ? "aktiv" : ""}" data-design="${id}" aria-pressed="${S.design.id === id}">
        ${designVorschau(d)}<span class="name">${esc(d.name)}${S.design.id === id ? '<span class="haken">✓</span>' : ""}</span></button>`).join("")}</div>
      <p class="leise" style="font-size:13px;margin:6px 4px">Jede Vorschau zeigt links die helle, rechts die dunkle Variante. Die Wahl gilt für alle Geräte, auf denen du die App nutzt.</p>`);
    S.unterseiteAktiv = designAnsicht;
    $$("[data-layout]").forEach((b) => (b.onclick = () => waehlen({ layout: b.dataset.layout })));
    $$("[data-modus]").forEach((b) => (b.onclick = () => waehlen({ modus: b.dataset.modus })));
    $$("[data-design]").forEach((b) => (b.onclick = () => waehlen({ id: b.dataset.design })));
  };
  const waehlen = async ({ layout = S.design.layout, modus = S.design.modus, id = layoutFarbe(layout) }) => {
    const y = rolle.y;
    designAnwenden(id, modus, layout);
    zeichnen();
    rolle.zu(y);
    try { S.meta = await api("einstellungen", { method: "PUT", body: { layout, design: id, design_modus: modus } }); }
    catch (err) { toast("Nur auf diesem Gerät gespeichert: " + err.message); }
  };
  zeichnen();
}


// ---------------------------------------------------------------- Zeitraum
// Zeitraum zwischen ‹ und ›: In der Vergangenheit ein Knopf (#zu-heute), der zum laufenden Zeitraum zurückspringt
const HEUTE_NAME = { tag: "Zu heute", woche: "Zur aktuellen Woche", monat: "Zum aktuellen Monat", jahr: "Zum aktuellen Jahr" };
const zeitLabel = (text, laufend, sprung) => (laufend ? `<div class="label">${esc(text)}</div>`
  : `<button class="label" id="zu-heute" title="${sprung}" aria-label="${esc(text)}. ${sprung}">${esc(text)}</button>`);
function zeitraum(einheit = S.zeitraum.einheit, anker = S.zeitraum.anker) {
  const a = new Date(anker.getFullYear(), anker.getMonth(), anker.getDate());
  let von, bis, label, sub, vor;
  if (einheit === "tag") {
    von = bis = a; label = tagLabel(isoTag(a)); sub = null; vor = [tagPlus(a, -1), tagPlus(a, -1)];
  } else if (einheit === "woche") {
    von = tagPlus(a, -((a.getDay() + 6) % 7)); bis = tagPlus(von, 6);
    label = `KW ${kw(von)}, ${von.getDate()}.${von.getMonth() !== bis.getMonth() ? " " + MON_KURZ[von.getMonth()] : ""}–${bis.getDate()}. ${MON_KURZ[bis.getMonth()]}`;
    sub = "tag"; vor = [tagPlus(von, -7), tagPlus(bis, -7)];
  } else if (einheit === "monat") {
    von = new Date(a.getFullYear(), a.getMonth(), 1); bis = new Date(a.getFullYear(), a.getMonth() + 1, 0);
    label = `${MONATE[a.getMonth()]} ${a.getFullYear()}`; sub = "tag";
    vor = [new Date(a.getFullYear(), a.getMonth() - 1, 1), new Date(a.getFullYear(), a.getMonth(), 0)];
  } else {
    von = new Date(a.getFullYear(), 0, 1); bis = new Date(a.getFullYear(), 11, 31);
    label = String(a.getFullYear()); sub = "monat"; vor = [new Date(a.getFullYear() - 1, 0, 1), new Date(a.getFullYear() - 1, 11, 31)];
  }
  const heute = new Date();
  const laufend = von <= heute && heute <= tagPlus(bis, 1);
  return { einheit, von: isoTag(von), bis: isoTag(bis), label, sub, vorVon: isoTag(vor[0]), vorBis: isoTag(vor[1]), laufend, vonD: von, bisD: bis };
}
function verschieben(richtung) {
  const a = S.zeitraum.anker, e = S.zeitraum.einheit;
  if (e === "tag") S.zeitraum.anker = tagPlus(a, richtung);
  else if (e === "woche") S.zeitraum.anker = tagPlus(a, 7 * richtung);
  else if (e === "monat") S.zeitraum.anker = new Date(a.getFullYear(), a.getMonth() + richtung, 1);
  else S.zeitraum.anker = new Date(a.getFullYear() + richtung, 0, 1);
}

// ---------------------------------------------------------------- Diagramm (SVG, ohne Bibliothek)
// iOS-Layout: runde Skala (0, 500, 1.000 …) mit Linien und Zahlen rechts, wie in Apples Diagrammen
const SKALA_RAND = 42;
function skala(max, text = (w) => w.toLocaleString("de-DE", { maximumFractionDigits: 2 })) {
  const roh = max / 3, zehner = 10 ** Math.floor(Math.log10(roh));
  const schritt = [1, 2, 2.5, 5, 10].map((f) => f * zehner).find((x) => x >= roh * 0.999);
  const werte = [];
  for (let i = 0; i * schritt < max * 0.999 || i < 2; i++) werte.push(i * schritt);
  if (werte.at(-1) < max) werte.push(werte.length * schritt);
  const rand = werte.at(-1) >= 100000 ? SKALA_RAND + 10 : SKALA_RAND;
  return { max: werte.at(-1), rand, linien: (y, b) => werte.map((w) => `<line class="gitter" x1="0" x2="${b - rand}" y1="${y(w).toFixed(1)}" y2="${y(w).toFixed(1)}"/><text class="achse" x="${b}" y="${(y(w) + 4).toFixed(1)}" text-anchor="end">${esc(text(w))}</text>`).join("") };
}
function balken(daten, opt = {}) {
  // daten: [{label, wert, schluessel}], gestapelt mit teile: [{wert, farbe}] (Summe = wert)
  const ios = istIos();
  const ganz = Math.round(Math.max(opt.breite ? 220 : 280, Math.min(728, opt.breite || ansicht.clientWidth - 64))), h = opt.hoehe || (ios ? 176 : 150), unten = 18, oben = 8;
  let max = Math.max(opt.mindestMax ?? 1, ...daten.map((d) => d.wert));
  const achse = ios ? skala(max, opt.format && ((w) => opt.format(w))) : null, b = ios ? ganz - achse.rand : ganz;
  if (achse) max = achse.max;
  const n = daten.length, slot = b / Math.max(n, 1), breite = Math.max(2, Math.min(34, slot * 0.68));
  const werte = daten.filter((d) => d.wert > 0).map((d) => d.wert);
  const mittel = werte.length ? werte.reduce((x, y) => x + y, 0) / werte.length : 0;
  const y = (w) => oben + (h - unten - oben) * (1 - w / max);
  const jedes = Math.ceil(n / Math.min(opt.maxLabels || 12, Math.floor(b / 34)));
  let svg = `<svg class="diagramm ${opt.gestapelt ? "gestapelt" : ""}" viewBox="0 0 ${ganz} ${h}" role="img" aria-label="${esc(opt.titel || "Diagramm")}">${achse ? achse.linien(y, ganz) : ""}`;
  daten.forEach((d, i) => {
    const x = i * slot + (slot - breite) / 2;
    if (d.teile?.length) {
      let unter = 0;
      for (const t of d.teile) {
        const yo = y(unter + t.wert), hh = Math.max(1, y(unter) - yo - (unter + t.wert < d.wert - 0.005 ? 1 : 0)); // 1 px Fuge
        svg += `<rect class="bar" data-i="${i}" x="${x.toFixed(1)}" y="${(y(unter) - hh).toFixed(1)}" width="${breite.toFixed(1)}" height="${hh.toFixed(1)}" rx="${Math.min(2, breite / 4).toFixed(1)}" style="fill:${t.farbe}"/>`;
        unter += t.wert;
      }
      if (i % jedes === (opt.versatz || 0) % jedes) svg += `<text x="${(i * slot + slot / 2).toFixed(1)}" y="${h - 4}" text-anchor="middle">${esc(d.kurz ?? d.label)}</text>`;
      return;
    }
    const hoehe = Math.max(d.wert > 0 ? 2 : 1.5, h - unten - y(d.wert));
    svg += `<rect class="bar ${d.wert > 0 ? "" : "leer"} ${d.aktiv ? "aktiv" : ""}" data-i="${i}" x="${x.toFixed(1)}" y="${(h - unten - hoehe).toFixed(1)}" width="${breite.toFixed(1)}" height="${hoehe.toFixed(1)}" rx="${Math.min(4, breite / 3).toFixed(1)}"><title>${esc(d.label)}: ${(opt.format || geld)(d.wert)}</title></rect>`;
    if (i % jedes === (opt.versatz || 0) % jedes) svg += `<text x="${(i * slot + slot / 2).toFixed(1)}" y="${h - 4}" text-anchor="middle">${esc(d.kurz ?? d.label)}</text>`;
  });
  if (mittel > 0 && n > 2) svg += `<line class="mittel" x1="0" x2="${b}" y1="${y(mittel).toFixed(1)}" y2="${y(mittel).toFixed(1)}"/>`;
  svg += "</svg>";
  return { svg, mittel };
}
function balkenKlicks(container, daten, info, oeffnen, format = geld, gewaehlt = null) {
  // Noch einmal auf denselben Balken: Auswahl aufheben, alles wie vor dem ersten Antippen
  const anfang = info.innerHTML, vorher = $$("rect.bar.aktiv", container);
  let auswahl = null;
  $$("rect.bar", container).forEach((r) => {
    r.style.cursor = "pointer";
    r.addEventListener("click", () => {
      const d = daten[+r.dataset.i];
      $$("rect.bar", container).forEach((x) => x.classList.remove("aktiv"));
      if (auswahl === r.dataset.i) {
        auswahl = null;
        vorher.forEach((x) => x.classList.add("aktiv"));
        info.innerHTML = anfang;
        gewaehlt?.(null);
        return;
      }
      auswahl = r.dataset.i;
      $$(`rect.bar[data-i="${auswahl}"]`, container).forEach((x) => x.classList.add("aktiv")); // gestapelt: alle Teile
      info.innerHTML = `${esc(d.label)}: <b class="zahl">${format(d.wert)}</b>${oeffnen ? ' <button class="knopf zweit klein" style="margin-left:8px">Anzeigen</button>' : ""}`;
      if (oeffnen) $("button", info).onclick = () => oeffnen(d);
      gewaehlt?.(d);
    });
  });
}

// ---------------------------------------------------------------- Uebersicht
// Übersicht: Einnahmen im Zeitraum gegen die Ausgaben – was bleibt übrig?
// Ø pro Monat der letzten 12 vollen Monate – nur Monate mit Einnahmen, damit beides vergleichbar ist
async function durchschnitt12() {
  const h = new Date();
  const von = isoTag(new Date(h.getFullYear(), h.getMonth() - 12, 1)), bis = isoTag(new Date(h.getFullYear(), h.getMonth(), 0));
  const [ein, aus] = await Promise.all([api("einnahmen?" + qs({ von, bis })), api("auswertung/zeitreihe?" + qs({ von, bis, einheit: "monat" }))]);
  const monate = ein.reihe.filter((r) => r.summe > 0).map((r) => r.periode);
  if (!monate.length) return null;
  const ausM = new Map(aus.map((r) => [r.periode, r.summe]));
  const einSumme = ein.reihe.filter((r) => r.summe > 0).reduce((x, r) => x + r.summe, 0);
  const ausSumme = monate.reduce((x, m) => x + (ausM.get(m) || 0), 0);
  return { monate, einnahmen: einSumme / monate.length, ausgaben: ausSumme / monate.length };
}
function vergleichZeile(ein, aus, labelAus = "Ausgaben") {
  const rest = ein - aus;
  return `<div class="ein-vergleich">
      <div><span class="leise">Einnahmen</span><b class="zahl gut-text">+${geld(ein)}</b></div>
      <div><span class="leise">${labelAus}</span><b class="zahl">−${geld(aus)}</b></div>
      <div><span class="leise">${rest >= 0 ? "Bleibt übrig" : "Mehr ausgegeben"}</span><b class="zahl ${rest >= 0 ? "gut-text" : ""}" style="${rest < 0 ? "color:var(--pruefen)" : ""}">${rest >= 0 ? "" : "−"}${geld(Math.abs(rest))}</b></div>
    </div>`;
}
async function einnahmenBlock(z, ausgaben) {
  let r, d;
  try { [r, d] = await Promise.all([api("einnahmen?" + qs({ von: z.von, bis: z.bis })), durchschnitt12().catch(() => null)]); } catch (_) { return; }
  const el = $("#einnahmen-block");
  if (!el || (!r.gesamt && !d)) return;
  const rest = r.gesamt - ausgaben;
  const schnitt = d ? `<div class="kd-titel">Ø pro Monat · ${d.monate.length === 1 ? "1 Monat" : d.monate.length + " Monate"} mit Einnahmen</div>
    ${vergleichZeile(d.einnahmen, d.ausgaben)}
    <div class="leise" style="font-size:12.5px">${Math.round(d.ausgaben / d.einnahmen * 100)} % der Einnahmen gehen im Schnitt für Ausgaben drauf</div>` : "";
  if (!r.gesamt) {
    el.innerHTML = `<div class="abschnitt">Einnahmen<span class="neben">in diesem Zeitraum noch keine</span></div><div class="block">${schnitt}</div>`;
    return;
  }
  el.innerHTML = `<div class="abschnitt">Einnahmen${z.laufend ? '<span class="neben">bisher</span>' : ""}</div><div class="block">
    <div class="ein-vergleich">
      <div><span class="leise">Einnahmen</span><b class="zahl gut-text">+${geld(r.gesamt)}</b></div>
      <div><span class="leise">Ausgaben</span><b class="zahl">−${geld(ausgaben)}</b></div>
      <div><span class="leise">${rest >= 0 ? "Bleibt übrig" : "Mehr ausgegeben"}</span><b class="zahl ${rest >= 0 ? "gut-text" : ""}" style="${rest < 0 ? "color:var(--pruefen)" : ""}">${rest >= 0 ? "" : "−"}${geld(Math.abs(rest))}</b></div>
    </div>
    <div class="ein-balken fv-ein-balken" aria-hidden="true"><span class="fx" style="width:${Math.min(100, ausgaben / r.gesamt * 100).toFixed(1)}%"></span></div>
    <div class="leise" style="font-size:12.5px;margin:-2px 0 4px">${Math.round(ausgaben / r.gesamt * 100)} % der Einnahmen ausgegeben</div>
    <div class="ein-kats">${r.kategorien.map((k) => `<button class="katzeile-ein" data-k="${k.id}"><span>${esc(k.icon)} ${esc(k.name)}</span><span class="zahl">${geld(k.summe)}</span></button>`).join("")}</div>
    <button class="knopf zweit klein kd-knopf" id="ein-verlauf">Verlauf der Einnahmen</button>
    ${schnitt}
  </div>`;
  $("#ein-verlauf").onclick = () => { S.verlauf = { einheit: z.einheit === "jahr" ? "jahr" : "monat", kategorie: "", art: "einnahmen" }; tabWechseln("verlauf"); };
  $$(".katzeile-ein", el).forEach((b) => (b.onclick = () => {
    Object.assign(S.suche, { q: "", kategorie: b.dataset.k, konto: "", pruefen: false, offen: false, von: z.von, bis: z.bis });
    tabWechseln("eintraege");
  }));
}
async function uebersicht() {
  const z = zeitraum();
  const katFilter = S.bandAuswahl ? { kategorie: S.bandAuswahl } : {};
  // iOS-Layout: Zeitraum, Betrag und Diagramm in einer Karte; sie hält beim Laden ihre letzte Höhe
  const ios = istIos(), hoehen = (S._kartenHoehe ??= {});
  ansicht.innerHTML = `
    <div class="kopf"><h1>Ausgaben</h1></div>
    <div class="segment" role="tablist">${["tag", "woche", "monat", "jahr"].map((e) =>
      `<button data-e="${e}" class="${S.zeitraum.einheit === e ? "aktiv" : ""}">${{ tag: "Tag", woche: "Woche", monat: "Monat", jahr: "Jahr" }[e]}</button>`).join("")}</div>
    ${ios ? `<section class="block gesamtkarte"><div class="zeitraum">${zeitLabel(z.label, z.laufend, HEUTE_NAME[z.einheit])}
      <button class="rund" id="zurueck" aria-label="Vorheriger Zeitraum">‹</button><button class="rund" id="vor" aria-label="Nächster Zeitraum" ${z.laufend ? "disabled" : ""}>›</button></div>
      <div id="gesamtplatz" style="min-height:${hoehen[z.einheit] || (z.einheit === "tag" ? 80 : 300)}px"></div></section>` : `
    <div class="zeitraum"><button class="rund" id="zurueck" aria-label="Vorheriger Zeitraum">‹</button>
      ${zeitLabel(z.label, z.laufend, HEUTE_NAME[z.einheit])}
      <button class="rund" id="vor" aria-label="Nächster Zeitraum" ${z.laufend ? "disabled" : ""}>›</button></div>`}
    <div id="inhalt" ${S._uebersichtHalten ? `style="min-height:${S._uebersichtHalten}px"` : ""}><div class="leer">Lade …</div></div>`;
  S._uebersichtHalten = null;
  $$(".segment button").forEach((b) => (b.onclick = () => { S.zeitraum.einheit = b.dataset.e; S.bandAuswahl = null; uebersicht(); }));
  $("#zurueck").onclick = () => { verschieben(-1); uebersicht(); };
  $("#vor").onclick = () => { verschieben(1); uebersicht(); };
  $("#zu-heute")?.addEventListener("click", () => { S.zeitraum.anker = new Date(); S.bandAuswahl = null; uebersicht(); });

  const [kats, vor, reihe, liste] = await Promise.all([
    api("auswertung/kategorien?" + qs({ von: z.von, bis: z.bis })),
    api("eintraege?" + qs({ von: z.vorVon, bis: z.laufend ? isoTag(tagPlus(ausIso(z.vorVon), Math.floor((new Date() - z.vonD) / 86400000))) : z.vorBis, limit: 0, auswertung: 1, ...katFilter })),
    z.sub ? api("auswertung/zeitreihe?" + qs({ von: z.von, bis: z.bis, einheit: z.sub, ...katFilter })) : Promise.resolve([]),
    api("eintraege?" + qs({ von: z.von, bis: z.bis, limit: z.einheit === "tag" ? 200 : 30, auswertung: 1, ...katFilter })),
  ]);
  const gesamt = S.bandAuswahl ? (kats.kategorien.find((k) => String(k.id) === String(S.bandAuswahl))?.summe || 0) : kats.gesamt;
  const diff = gesamt - vor.summe;
  const vorText = { tag: "Vortag", woche: "Vorwoche", monat: "Vormonat", jahr: "Vorjahr" }[z.einheit];
  const vergleich = vor.summe > 0
    ? `<span class="${diff > 0 ? "hoch" : "runter"}">${diff > 0 ? "+" : "−"}${geld(Math.abs(diff))}</span> ggü. ${vorText}${z.laufend && z.einheit !== "tag" ? " bis heute" : ""}`
    : `${vorText}: keine Ausgaben`;
  const [ganz, cent] = geld(gesamt).split(",");
  const pruefen = S.meta.kennzahlen.pruefen;

  // Diagramm-Daten mit Luecken fuellen
  let diagramm = "";
  if (z.sub) {
    const map = Object.fromEntries(reihe.map((r) => [r.periode, r.summe]));
    const daten = [];
    if (z.sub === "tag") {
      for (let d = new Date(z.vonD); d <= z.bisD; d = tagPlus(d, 1)) {
        const k = isoTag(d);
        daten.push({ label: tagLabel(k), kurz: z.einheit === "woche" ? WT[d.getDay()] : String(d.getDate()), wert: map[k] || 0, schluessel: k });
      }
    } else {
      for (let m = 0; m < 12; m++) {
        const k = `${z.vonD.getFullYear()}-${pad(m + 1)}`;
        daten.push({ label: `${MONATE[m]} ${z.vonD.getFullYear()}`, kurz: MON_KURZ[m], wert: map[k] || 0, schluessel: k });
      }
    }
    const { svg, mittel } = balken(daten, { titel: "Ausgaben im Zeitraum", maxLabels: z.einheit === "monat" ? 8 : 12 });
    const dTitel = z.sub === "tag" ? "Pro Tag" : "Pro Monat", dRest = `${svg}<div class="diagramm-info" id="dinfo">Tippe auf einen Balken für Details</div><div id="dtop"></div></div>`;
    // iOS: Teil der Karte mit der Gesamtsumme, also Unterüberschrift; klassisch: eigener Kasten mit Überschrift darüber
    diagramm = ios ? `<div class="karten-diagramm"><div class="kd-titel">${dTitel}<span class="leise">Ø ${geld(mittel)}</span></div>${dRest}`
      : `<div><div class="abschnitt">${dTitel}<span class="neben">Ø ${geld(mittel)}</span></div><div class="block">${dRest}</div>`;
    S._diagrammDaten = daten;
  }

  // Nur die größten Kategorien zeigen, den Rest per Knopf aufklappen (bei nur einer weiteren lohnt sich das nicht)
  const KAT_KURZ = 5;
  const katKuerzen = kats.kategorien.length > KAT_KURZ + 1;
  // Im Band gewählt: nur diese Kategorie zeigen, gleich aufgeklappt
  const katGewaehlt = (id) => !!S.bandAuswahl && String(id) === String(S.bandAuswahl);
  const katListe = kats.kategorien.filter((k) => !S.bandAuswahl || katGewaehlt(k.id)).map((k, i) => `
    <button class="katzeile${katKuerzen && i >= KAT_KURZ ? " kat-mehr" : ""}" data-k="${k.id ?? ""}" ${katKuerzen && i >= KAT_KURZ && !S.katAlle ? "hidden" : ""}>
      <span class="ic" style="${icFarbe(k.farbe)}">${esc(k.icon)}</span>
      <span><span class="name">${esc(k.name)}</span><span class="balken"><i style="width:${Math.max(1, k.anteil)}%;background:${k.farbe}"></i></span></span>
      <span class="wert zahl">${geld(k.summe)}<small>${k.anteil.toLocaleString("de-DE")} %, ${k.anzahl}×</small></span>
    </button>`).join("");

  if (!$("#inhalt")) return; // inzwischen andere Ansicht (z. B. Tab gewechselt, während offline geladen wurde)
  $("#inhalt").style.minHeight = "";
  const offen = S.meta.kennzahlen.offen;
  const gesamtHtml = `<div class="gesamt">
      <div class="betrag zahl">${esc(ganz)}<small>,${esc(cent)}</small></div>
      <div class="vergleich">${S.bandAuswahl ? esc(kat(+S.bandAuswahl)?.name || "") + " – " : ""}${vergleich}</div>
    </div>`;
  const bandHtml = `<div class="band ${S.bandAuswahl ? "gewaehlt" : ""}" aria-label="Anteile nach Kategorie">${kats.kategorien.filter((k) => k.summe > 0).map((k) =>
      `<button style="flex-grow:${k.summe};background:${k.farbe}" class="${String(k.id) === String(S.bandAuswahl) ? "aktiv" : ""}" data-k="${k.id ?? ""}" title="${esc(k.name)}: ${geld(k.summe)}" aria-label="${esc(k.name)}"></button>`).join("")}</div>`;
  const katInhalt = `${katListe || `<div class="leer">Keine Ausgaben${S.bandAuswahl ? ` für „${esc(kat(+S.bandAuswahl)?.name || "")}“` : ""} in diesem Zeitraum.</div>`}
        ${S.bandAuswahl ? '<button class="kat-aufklappen" id="kat-alle">Alle Kategorien anzeigen</button>' : katKuerzen ? `<button class="kat-aufklappen" id="kat-aufklappen" aria-expanded="${!!S.katAlle}"></button>` : ""}`;
  const ks = S.meta.kontostand, ksWert = ks?.uebersicht === "gesamt" ? ks.gesamt : ks?.summe;
  const ksZeile = ks?.anzahl && ks.uebersicht && ks.uebersicht !== "aus" ? `<button id="zum-kontostand"><span class="ic">${ios ? "" : "🏦"}</span>${ks.uebersicht === "gesamt" ? "Vermögen" : "Verfügbar"}<span class="rechts zahl${ksWert < 0 ? " ks-minus" : ""}">${geld(ksWert)}</span></button>` : "";
  if (ios) {
    const platz = $("#gesamtplatz");
    platz.innerHTML = gesamtHtml + diagramm;
    platz.style.minHeight = "";
    hoehen[z.einheit] = platz.offsetHeight;
    $("#inhalt").innerHTML = `
    ${ksZeile || pruefen || offen ? `<div class="mehr-liste">${ksZeile}
      ${pruefen ? `<button id="zum-pruefen"><span class="ic"></span>Zu prüfen<span class="rechts">${pruefen}</span></button>` : ""}
      ${offen ? `<button id="zum-offen"><span class="ic"></span>Noch offen<span class="rechts">${offen}</span></button>` : ""}</div>` : ""}
    <div class="abschnitt">Kategorien</div>
    <div class="block kategorienkarte">${kats.gesamt > 0 ? bandHtml : ""}${katInhalt}</div>
    <div id="einnahmen-block"></div>
    <div id="letzte"></div>`;
    titelleisteSetzen(`${z.label} · ${geld(gesamt)}`);
  } else {
    $("#inhalt").innerHTML = `
    ${offen ? `<button class="hinweis offen" id="zum-offen"><b>${offen}</b><span>${offen === 1 ? "Eintrag ist" : "Einträge sind"} noch offen</span><span style="margin-left:auto">›</span></button>` : ""}
    ${pruefen ? `<button class="hinweis" id="zum-pruefen"><b>${pruefen}</b><span>${pruefen === 1 ? "Eintrag wartet" : "Einträge warten"} auf deine Bestätigung</span><span style="margin-left:auto">›</span></button>` : ""}
    ${gesamtHtml}
    ${bandHtml}
    ${ksZeile ? `<div class="mehr-liste">${ksZeile}</div>` : ""}
    <div class="zweispaltig">
      ${diagramm || ""}
      <div><div class="abschnitt">Kategorien${kats.kategorien.length ? `<span class="neben">${kats.kategorien.length}</span>` : ""}</div><div class="block">${katInhalt}</div></div>
    </div>
    <div id="einnahmen-block"></div>
    <div id="letzte"></div>`;
  }
  if (S.meta.einstellungen.einnahmen_uebersicht !== false && !S.bandAuswahl && z.einheit !== "tag") einnahmenBlock(z, kats.gesamt);

  const aufklappen = $("#kat-aufklappen");
  if (aufklappen) {
    const zeigen = () => {
      $$("#inhalt .katzeile.kat-mehr").forEach((x) => (x.hidden = !S.katAlle && x.dataset.k !== S.katOffen)); // die aufgeklappte bleibt sichtbar
      aufklappen.setAttribute("aria-expanded", String(!!S.katAlle));
      aufklappen.innerHTML = S.katAlle ? "Weniger anzeigen <span class=\"pfeil\">⌃</span>"
        : `Alle ${kats.kategorien.length} Kategorien anzeigen <span class="pfeil">⌄</span>`;
    };
    zeigen();
    aufklappen.onclick = () => { S.katAlle = !S.katAlle; zeigen(); };
  }
  $("#zum-pruefen")?.addEventListener("click", () => pruefenAnsicht());
  $("#zum-offen")?.addEventListener("click", offeneAnzeigen);
  $("#zum-kontostand")?.addEventListener("click", () => { S.tab = "kontostand"; kontostandAnsicht(); });
  // Kategorie im Band wählen: neu zeichnen, aber an derselben Stelle bleiben (nicht nach oben springen)
  // und die Kategorie gleich aufklappen. id null = wieder alle; "" = ohne Kategorie, dafür gibt es keinen Filter, nur das Aufklappen
  const bandWaehlen = async (id) => {
    const y = rolle.y, hoehe = $("#inhalt")?.offsetHeight;
    S.bandAuswahl = id || null;
    S.katOffen = id;
    S._uebersichtHalten = hoehe; // Platz während des Ladens halten, sonst springt die Seite nach oben
    await uebersicht();
    const inhalt = $("#inhalt");
    if (!inhalt) return;
    inhalt.style.minHeight = `${hoehe}px`;
    scrollSetzen(y);
    await S._katDetail;
    if (!inhalt.isConnected) return;
    inhalt.style.minHeight = "";
    // Steht die Kategorie zu weit unten (klassisches Layout, kleine Fenster), zu ihr rollen
    const zeile = id != null && $('#inhalt .katzeile[aria-expanded="true"]');
    if (zeile && zeile.getBoundingClientRect().top > innerHeight * 0.55) {
      const titel = zeile.closest(".block").previousElementSibling, kopf = $(".kopf");
      const oben = getComputedStyle(kopf).position === "sticky" ? kopf.offsetHeight : 60;
      rolle.um({ top: titel.getBoundingClientRect().top - oben - 12, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    }
  };
  $$(".band button").forEach((b) => (b.onclick = () => bandWaehlen((S.bandAuswahl ?? (S.katOffen === "" ? "" : null)) === b.dataset.k ? null : b.dataset.k)));
  $("#kat-alle")?.addEventListener("click", () => bandWaehlen(null));
  // Kategorie antippen: darunter aufklappen (größte Ausgaben und Verlauf), immer nur eine
  const katZu = () => { $("#kat-detail")?.remove(); $$("#inhalt .katzeile").forEach((x) => x.setAttribute("aria-expanded", "false")); };
  const katAuf = (b) => {
    katZu();
    b.setAttribute("aria-expanded", "true");
    b.insertAdjacentHTML("afterend", '<div class="kat-detail" id="kat-detail"><div class="leer">Lade …</div></div>');
    return kategorieDetail($("#kat-detail"), kats.kategorien.find((k) => String(k.id ?? "") === b.dataset.k), z);
  };
  S._katDetail = null;
  $$("#inhalt .katzeile").forEach((b) => {
    const offenJetzt = S.katOffen === b.dataset.k;
    b.setAttribute("aria-expanded", "false");
    b.onclick = () => { if (S.bandAuswahl) bandWaehlen(null); else if (b.getAttribute("aria-expanded") === "true") { S.katOffen = null; katZu(); } else { S.katOffen = b.dataset.k; katAuf(b); } };
    if (offenJetzt) S._katDetail = katAuf(b);
  });
  if (z.sub) {
    const platz = $(ios ? "#gesamtplatz" : "#inhalt .block"), daten = S._diagrammDaten;
    balkenKlicks(platz, daten, $("#dinfo"), (d) => {
      S.zeitraum = z.sub === "tag" ? { einheit: "tag", anker: ausIso(d.schluessel) } : { einheit: "monat", anker: ausIso(d.schluessel + "-01") };
      uebersicht();
    }, geld, (d) => { S.balkenOffen = d?.schluessel ?? null; balkenTop($("#dtop"), d, z.sub, katFilter); });
    // gewählter Balken bleibt es, auch nach dem Bearbeiten eines Eintrags
    const i = daten.findIndex((d) => d.schluessel === S.balkenOffen);
    if (i >= 0) $(`rect.bar[data-i="${i}"]`, platz)?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
  }
  const letzte = $("#letzte");
  letzte.innerHTML = `<div class="abschnitt"><span>${z.einheit === "tag" ? "Einträge" : "Letzte Einträge"}</span>${liste.anzahl > liste.eintraege.length ? `<button class="knopf zweit klein neben" id="alle">Alle ${liste.anzahl.toLocaleString("de-DE")} zeigen</button>` : ""}</div>` + eintragsListe(liste.eintraege, z.einheit !== "tag");
  listeKlicks(letzte, liste.eintraege);
  wartendeEinbauen(letzte);
  $("#alle")?.addEventListener("click", () => {
    Object.assign(S.suche, { q: "", kategorie: S.bandAuswahl || "", konto: "", pruefen: false, offen: false, von: z.von, bis: z.bis });
    tabWechseln("eintraege");
  });
}

// Unter dem Diagramm der Übersicht: die drei größten Ausgaben des angetippten Balkens (Tag, im Jahr der Monat)
let balkenTopNr = 0;
async function balkenTop(box, d, einheit, filter) {
  const nr = ++balkenTopNr;
  if (!(d?.wert > 0)) { box.innerHTML = box.style.opacity = ""; return; }
  box.style.opacity = ".5"; // die Liste des vorigen Balkens bleibt bis zur Antwort stehen, sonst springt die Seite
  const a = ausIso(einheit === "tag" ? d.schluessel : d.schluessel + "-01");
  const bis = einheit === "tag" ? a : new Date(a.getFullYear(), a.getMonth() + 1, 0);
  let html = "", top = [];
  try {
    const r = await api("eintraege?" + qs({ von: isoTag(a), bis: isoTag(bis), limit: 3, sortierung: "betrag", auswertung: 1, ...filter }));
    top = r.eintraege.filter((x) => eigen(x) > 0);
    const rest = r.anzahl - top.length;
    const unter = (x) => [einheit === "monat" ? ausIso(x.datum).toLocaleDateString("de-DE", { day: "numeric", month: "short" }) : "", kat(x.kategorie_id)?.name || "Ohne Kategorie"].filter(Boolean).join(" · ");
    html = top.length ? `<div class="kd-titel"><span>${top.length > 1 ? `Top ${top.length}` : "Ausgabe"}</span></div>` + top.map((x) => `<button class="fv-zeile" data-id="${x.id}"><span style="min-width:0;flex:1"><span class="fv-name">${esc(x.bezeichnung || x.haendler_roh || "Ohne Bezeichnung")}</span>
      <small class="leise">${esc(unter(x))}</small></span><span class="zahl">${geld(eigen(x))}</span></button>`).join("")
      + `<button class="knopf zweit klein kd-knopf" id="dtop-alle">${rest > 0 ? `Weitere Ausgaben (${rest.toLocaleString("de-DE")})` : "In Einträge anzeigen"}</button>` : "";
  } catch (e) { html = `<div class="leise" style="font-size:13px">${esc(e.offline ? "Größte Ausgaben ohne Verbindung nicht verfügbar" : e.message)}</div>`; }
  if (nr !== balkenTopNr || !box.isConnected) return; // inzwischen anderer Balken oder andere Seite
  box.style.opacity = "";
  box.innerHTML = html;
  $$("[data-id]", box).forEach((b) => (b.onclick = () => erfassen(top.find((x) => x.id === +b.dataset.id))));
  $("#dtop-alle")?.addEventListener("click", () => {
    Object.assign(S.suche, { q: "", kategorie: String(filter.kategorie ?? ""), konto: "", herkunft: "", pruefen: !!filter.ohne_kategorie, offen: false, von: isoTag(a), bis: isoTag(bis) });
    tabWechseln("eintraege");
  });
}

// Aufgeklappte Kategorie in der Übersicht: Top 5 im Zeitraum und die letzten fünf Zeiträume derselben Länge
async function kategorieDetail(box, k, z) {
  const TOP = 5, N = 5, e = z.einheit, d0 = z.vonD;
  const start = (i) => e === "tag" ? tagPlus(d0, -i) : e === "woche" ? tagPlus(d0, -7 * i) : e === "monat" ? new Date(d0.getFullYear(), d0.getMonth() - i, 1) : new Date(d0.getFullYear() - i, 0, 1);
  const daten = [];
  for (let i = N - 1; i >= 0; i--) {
    const d = start(i), t = isoTag(d);
    daten.push({ anker: d, wert: 0, aktiv: i === 0, ...{
      tag: { schluessel: t, label: tagLabel(t), kurz: WT[d.getDay()] },
      woche: { schluessel: t, label: `KW ${kw(d)} (ab ${d.getDate()}.${d.getMonth() + 1}.)`, kurz: `KW ${kw(d)}` },
      monat: { schluessel: t.slice(0, 7), label: `${MONATE[d.getMonth()]} ${d.getFullYear()}`, kurz: MON_KURZ[d.getMonth()] },
      jahr: { schluessel: t.slice(0, 4), label: t.slice(0, 4), kurz: t.slice(0, 4) },
    }[e] });
  }
  if (z.laufend && e !== "tag") daten.at(-1).label += " (bis heute)";
  const filter = k.id == null ? { ohne_kategorie: 1 } : { kategorie: k.id };
  let top, reihe;
  try {
    [top, reihe] = await Promise.all([
      api("eintraege?" + qs({ von: z.von, bis: z.bis, limit: TOP, sortierung: "betrag", auswertung: 1, ...filter })),
      api("auswertung/zeitreihe?" + qs({ von: isoTag(start(N - 1)), bis: z.bis, einheit: e, ...filter })),
    ]);
  } catch (err) { if (box.isConnected) box.innerHTML = `<div class="leer">${esc(err.offline ? "Ohne Verbindung nicht verfügbar" : err.message)}</div>`; return; }
  if (!box.isConnected) return; // inzwischen zugeklappt oder weitergeblättert
  const map = new Map(reihe.map((r) => [r.periode, r.summe]));
  daten.forEach((d) => (d.wert = map.get(d.schluessel) || 0));
  const wort = { tag: "Tage", woche: "Wochen", monat: "Monate", jahr: "Jahre" }[e];
  const { svg, mittel } = balken(daten, { titel: `${k.name}: letzte ${N} ${wort}`, hoehe: 132, breite: box.clientWidth });
  const rest = top.anzahl - top.eintraege.length;
  box.innerHTML = `
    <div class="kd-titel"><span>${top.eintraege.length > 1 ? `Top ${top.eintraege.length}` : "Ausgabe"}</span></div>
    ${top.eintraege.map((x) => `<button class="fv-zeile" data-id="${x.id}"><span style="min-width:0;flex:1"><span class="fv-name">${esc(x.bezeichnung || x.haendler_roh || "Ohne Bezeichnung")}</span>
      <small class="leise">${ausIso(x.datum).toLocaleDateString("de-DE", { day: "numeric", month: "short", year: "numeric" })}${x.konto ? " · " + esc(x.konto) : ""}</small></span><span class="zahl">${geld(eigen(x) ?? 0)}</span></button>`).join("")}
    <button class="knopf zweit klein kd-knopf" id="kd-eintraege">${rest > 0 ? `Weitere Ausgaben (${rest.toLocaleString("de-DE")})` : "In Einträge anzeigen"}</button>
    <div class="kd-titel"><span>Letzte ${N} ${wort}</span><span class="leise">Ø ${geld(mittel)}</span></div>
    <div id="kd-diagramm">${svg}</div><div class="diagramm-info" id="kd-info">Tippe auf einen Balken für Details</div>
    ${k.id == null ? "" : `<button class="knopf zweit klein kd-knopf" id="kd-verlauf">Weitere ${wort}</button>`}`;
  $$("[data-id]", box).forEach((b) => (b.onclick = () => erfassen(top.eintraege.find((x) => x.id === +b.dataset.id))));
  $("#kd-eintraege").onclick = () => {
    Object.assign(S.suche, { q: "", kategorie: k.id == null ? "" : String(k.id), konto: "", herkunft: "", pruefen: k.id == null, offen: false, von: z.von, bis: z.bis });
    tabWechseln("eintraege");
  };
  $("#kd-verlauf")?.addEventListener("click", () => { S.verlauf = { einheit: e, kategorie: String(k.id) }; tabWechseln("verlauf"); });
  // „Anzeigen“ blättert die Übersicht dorthin, die Kategorie bleibt aufgeklappt
  balkenKlicks($("#kd-diagramm"), daten, $("#kd-info"), (d) => { S.zeitraum = { einheit: e, anker: d.anker }; uebersicht(); });
}

// ---------------------------------------------------------------- Listen
const eigen = (e) => (e.betrag_eur == null ? null : e.betrag_eur * (e.anteil ?? 1));
const geteilt = (e) => e.anteil != null && e.anteil < 0.9999;
function anteilText(e) {
  if (!geteilt(e)) return "";
  for (let n = 2; n <= 12; n++) for (let z = 1; z < n; z++) if (Math.abs(e.anteil - z / n) < 1e-6) return `${z}/${n}`;
  return Math.abs(e.betrag * e.anteil).toFixed(2).replace(".", ",");
}

function eintragZeile(e, mitDatum = false) {
  const k = kat(e.kategorie_id);
  const fremd = e.waehrung !== "EUR";
  const gut = e.betrag < 0;
  const datumText = mitDatum ? ausIso(e.datum).toLocaleDateString("de-DE", { day: "numeric", month: "short", year: "2-digit" }) : "";
  const unter = [datumText, k ? k.name : "Ohne Kategorie", e.konto && e.konto !== "Altdaten (Next)" ? e.konto : "", e.datum.slice(11, 16) !== "00:00" ? e.datum.slice(11, 16) : ""].filter(Boolean).join(", ");
  return `<div class="wisch" data-id="${e.id}" data-offen="${e.offen ? 1 : 0}"><button class="wisch-offen" tabindex="-1"><span>${e.offen ? "Erledigt" : "Offen"}</span></button><button class="wisch-loeschen" tabindex="-1"><span>Löschen</span></button><button class="eintrag" data-id="${e.id}">
    <span class="ic" style="${icFarbe(k?.farbe || "#9AA3AE")}">${esc(k?.icon || "❔")}</span>
    <span style="min-width:0"><span class="titel"><span class="titel-text">${esc(e.bezeichnung || e.haendler_roh || "Ohne Bezeichnung")}</span>${e.pruefen ? '<span class="marke pruefen">prüfen</span>' : ""}${e.offen ? '<span class="marke offen">offen</span>' : ""}</span>
      <span class="unter">${esc(unter)}${e.notiz ? " – " + esc(e.notiz) : ""}</span></span>
    <span class="wert zahl ${gut ? "gut" : ""}">${gut ? "+" + geld(-(eigen(e) ?? 0)) : geld(eigen(e) ?? 0)}${geteilt(e) ? `<small>von ${geld(e.betrag_eur ?? e.betrag, e.betrag_eur != null ? "EUR" : e.waehrung)}</small>` : fremd ? `<small>${geld(e.betrag, e.waehrung)}</small>` : ""}${e.betrag_eur == null ? "<small>Kurs fehlt</small>" : ""}</span>
  </button></div>`;
}
function eintragsListe(eintraege, nachTag = true) {
  if (!eintraege.length) return '<div class="leer">Keine Einträge.</div>';
  if (!nachTag) return `<div class="liste">${eintraege.map((e) => eintragZeile(e, true)).join("")}</div>`;
  const gruppen = [];
  for (const e of eintraege) {
    const t = e.datum.slice(0, 10);
    if (!gruppen.length || gruppen.at(-1).tag !== t) gruppen.push({ tag: t, liste: [] });
    gruppen.at(-1).liste.push(e);
  }
  // Tagessumme = Ausgaben; Einnahmen stehen grün daneben
  const tagSumme = (l) => l.filter((e) => !kat(e.kategorie_id)?.einnahme).reduce((s, e) => s + (eigen(e) || 0), 0);
  const tagEin = (l) => l.filter((e) => kat(e.kategorie_id)?.einnahme).reduce((s, e) => s - (e.betrag_eur || 0), 0);
  return gruppen.map((g) => `<div class="tag-kopf"><span>${tagLabel(g.tag)}</span><span class="zahl">${[tagEin(g.liste) ? `<span class="gut">+${geld(tagEin(g.liste))}</span>` : "", tagSumme(g.liste) || !tagEin(g.liste) ? geld(tagSumme(g.liste)) : ""].filter(Boolean).join(" · ")}</span></div>
    <div class="liste">${g.liste.map((e) => eintragZeile(e)).join("")}</div>`).join("");
}
// Offline erfasste Einträge, die noch auf Übertragung warten (oben in den Listen)
function wartendeListe() {
  const l = wsLesen();
  if (!l.length) return "";
  const zeilen = l.map((x) => {
    const d = x.daten || {};
    const k = x.art === "eintrag" ? kat(d.kategorie_id) : null;
    const zeit = x.art === "eintrag" ? d.datum : x.datum;
    const wann = zeit ? ausIso(zeit).toLocaleDateString("de-DE", { day: "numeric", month: "short" }) + (zeit.slice(11, 16) && zeit.slice(11, 16) !== "00:00" ? ", " + zeit.slice(11, 16) : "") : "";
    const titel = x.art === "eintrag" ? (d.bezeichnung || k?.name || "Ohne Bezeichnung") : "Kassenbon-Foto";
    const wert = x.art === "eintrag" ? (d.betrag < 0 ? "+" + geld(-d.betrag, d.waehrung) : geld(d.betrag, d.waehrung)) : "–";
    return `<div class="wisch" data-ref="${esc(String(x.zeit))}"><button class="wisch-loeschen" tabindex="-1"><span>Löschen</span></button><button class="eintrag wartend" data-ref="${esc(String(x.zeit))}">
      <span class="ic" style="${icFarbe(k?.farbe || "#9AA3AE")}">${esc(x.art === "beleg" ? "🧾" : k?.icon || "❔")}</span>
      <span style="min-width:0"><span class="titel">${esc(titel)}<span class="marke wartet">wartet</span></span>
        <span class="unter">${esc([wann, k?.name, x.art === "beleg" ? "wird danach ausgelesen" : ""].filter(Boolean).join(", "))}</span></span>
      <span class="wert zahl">${esc(wert)}</span></button></div>`;
  }).join("");
  return `<div class="tag-kopf"><span>Noch nicht übertragen</span><span class="zahl">${l.length}</span></div><div class="liste">${zeilen}</div>`;
}
function wartendeEinbauen(container) {
  if (!container) return;
  container.querySelector(".wartend-block")?.remove();
  const html = wartendeListe();
  if (!html) return;
  const div = document.createElement("div");
  div.className = "wartend-block"; div.innerHTML = html;
  container.prepend(div);
  $$(".eintrag", div).forEach((b) => (b.onclick = () => {
    const w = b.closest(".wisch");
    if (w.dataset.gewischt || w.classList.contains("offen")) { wischSchliessen(w); return; }
    toast("Wird automatisch übertragen, sobald wieder Verbindung besteht. Zum Verwerfen nach links wischen.");
  }));
  wischenAktivieren(div);
}
function listeKlicks(container, eintraege) {
  $$(".eintrag", container).forEach((b) => (b.onclick = () => {
    const w0 = b.closest(".wisch");
    if (w0?.dataset.lang) { delete w0.dataset.lang; return; } // Klick nach langem Drücken (Markieren gestartet)
    if (S.auswahl && container.id === "liste") { auswahlUmschalten(+b.dataset.id); return; }
    const w = b.closest(".wisch");
    if (w && (w.dataset.gewischt || w.classList.contains("offen"))) { wischSchliessen(w); return; }
    erfassen(eintraege.find((e) => e.id === +b.dataset.id));
  }));
  wischenAktivieren(container);
}

// Wischen nach links zum Löschen (wie in iOS): kurz wischen zeigt „Löschen“, ganz durchwischen löscht sofort.
const WISCH_BREITE = 88;
let wischOffen = null;
const OFFEN_SCHWELLE = 90; // so weit nach rechts wischen, um „offen“ umzuschalten
const wischInhalt = (w) => w.querySelector(".eintrag, .pruefkarte"); // Listenzeile oder Karte unter „Prüfen“
function wischSetzen(w, x) {
  wischInhalt(w).style.transform = x ? `translateX(${x}px)` : "";
  w.querySelector(".wisch-loeschen").style.width = Math.max(0, -x) + "px";
  const o = w.querySelector(".wisch-offen");
  if (o) { o.style.width = Math.max(0, x) + "px"; w.classList.toggle("bereit", x >= OFFEN_SCHWELLE); }
}
function wischSchliessen(w) {
  if (!w) return;
  wischSetzen(w, 0);
  w.classList.remove("offen", "voll");
  if (wischOffen === w) wischOffen = null;
}
function wischenAktivieren(container) {
  $$(".wisch", container).forEach((w) => {
    const zeile = wischInhalt(w);
    const griff = zeile.querySelector(".oben") || zeile; // Karten nur oben wischbar: die Kategorien darunter scrollen selbst
    let x0 = 0, y0 = 0, dx = 0, richtung = null, basis = 0, langTimer = null;
    griff.addEventListener("touchstart", (ev) => {
      if (S.auswahl) { richtung = "aus"; return; } // beim Markieren kein Wischen
      const t = ev.touches[0];
      x0 = t.clientX; y0 = t.clientY; dx = 0;
      richtung = t.clientX <= ZURUECK_RAND && zurueckKnopf() ? "rand" : null; // Zurück-Geste vom Rand hat Vorrang
      // Lang drücken in der Einträge-Liste startet das Markieren (wie in iOS)
      clearTimeout(langTimer);
      delete w.dataset.lang;
      if (container.id === "liste" && !richtung && !w.classList.contains("offen")) langTimer = setTimeout(() => {
        if (richtung) return;
        richtung = "lang"; w.dataset.lang = "1";
        navigator.vibrate?.(10);
        auswahlStarten(+zeile.dataset.id);
      }, 500);
      basis = w.classList.contains("offen") ? -WISCH_BREITE : 0;
      if (wischOffen && wischOffen !== w) wischSchliessen(wischOffen);
      zeile.style.transition = "none";
      w.querySelector(".wisch-loeschen").style.transition = "none";
      const o = w.querySelector(".wisch-offen"); if (o) o.style.transition = "none";
    }, { passive: true });
    griff.addEventListener("touchmove", (ev) => {
      const t = ev.touches[0], mx = t.clientX - x0, my = t.clientY - y0;
      if (!richtung) {
        if (Math.abs(mx) < 8 && Math.abs(my) < 8) return;
        clearTimeout(langTimer);
        richtung = Math.abs(mx) > Math.abs(my) ? "h" : "v";
      }
      if (richtung !== "h") return;
      ev.preventDefault();
      // nach links: Löschen; nach rechts (nur bei echten Einträgen): offen umschalten, mit Widerstand
      const roh = basis + mx;
      dx = roh <= 0 || !w.querySelector(".wisch-offen") ? Math.min(0, roh) : (roh < OFFEN_SCHWELLE ? roh : OFFEN_SCHWELLE + (roh - OFFEN_SCHWELLE) * 0.3);
      wischSetzen(w, dx);
      w.classList.toggle("voll", dx < -w.offsetWidth * 0.6);
    }, { passive: false });
    const ende = () => {
      clearTimeout(langTimer);
      zeile.style.transition = "";
      w.querySelector(".wisch-loeschen").style.transition = "";
      const o = w.querySelector(".wisch-offen"); if (o) o.style.transition = "";
      if (richtung !== "h") return;
      w.dataset.gewischt = "1";
      setTimeout(() => delete w.dataset.gewischt, 80);
      if (dx >= OFFEN_SCHWELLE) { offenUmschalten(w); wischSchliessen(w); }
      else if (dx > 0) wischSchliessen(w);
      else if (dx < -w.offsetWidth * 0.6) wischLoeschen(w);
      else if (dx < -WISCH_BREITE / 2) { wischSetzen(w, -WISCH_BREITE); w.classList.add("offen"); wischOffen = w; }
      else wischSchliessen(w);
    };
    griff.addEventListener("touchend", ende);
    griff.addEventListener("touchcancel", ende);
    w.querySelector(".wisch-loeschen").onclick = (ev) => { ev.stopPropagation(); wischLoeschen(w); };
  });
}
async function offenUmschalten(w) {
  const neu = w.dataset.offen !== "1";
  try {
    await api(`eintraege/${w.dataset.id}/offen`, { method: "POST", body: { offen: neu } });
  } catch (err) { toast(err.message); return; }
  w.dataset.offen = neu ? "1" : "0";
  const titel = w.querySelector(".titel");
  titel?.querySelector(".marke.offen")?.remove();
  if (neu) titel?.insertAdjacentHTML("beforeend", '<span class="marke offen">offen</span>');
  w.querySelector(".wisch-offen span").textContent = neu ? "Erledigt" : "Offen";
  toast(neu ? "Als „noch offen“ markiert" : "Nicht mehr offen");
  try { await metaLaden(); } catch (_) { /* egal */ }
}
async function wischLoeschen(w) {
  wischSetzen(w, -w.offsetWidth);
  if (w.dataset.ref) { // noch nicht übertragen: nur aus der Warteschlange nehmen
    wsSchreiben(wsLesen().filter((x) => String(x.zeit) !== w.dataset.ref));
    w.style.height = w.offsetHeight + "px";
    requestAnimationFrame(() => w.classList.add("weg"));
    wischOffen = null; leisteZeigen();
    toast("Offline-Eintrag verworfen");
    setTimeout(() => { const b = w.closest(".wartend-block"); if (b && !wsLesen().length) b.remove(); }, 320);
    return;
  }
  try {
    await api(`eintraege/${w.dataset.id}`, { method: "DELETE" });
  } catch (err) {
    toast(err.message); wischSchliessen(w); return;
  }
  w.style.height = w.offsetHeight + "px";
  requestAnimationFrame(() => w.classList.add("weg"));
  wischOffen = null;
  toast("Eintrag gelöscht");
  if (w.classList.contains("wisch-karte")) { // Prüfen: nur die Karte entfernen, Liste und Position bleiben
    bestandBald();
    S._zweiJahre = S._zehnJahre = null;
    setTimeout(() => pruefErledigt(w), 320);
    metaLaden().catch(() => {});
    return;
  }
  setTimeout(async () => { try { await metaLaden(); neuZeichnen(); } catch (_) { /* egal */ } }, 320);
}

// ---------------------------------------------------------------- Eintraege + Suche
async function eintraegeAnsicht() {
  const s = S.suche;
  sucheMerken();
  const aktKat = s.kategorie ? S.meta.kategorien.find((k) => String(k.id) === String(s.kategorie)) : null;

  ansicht.innerHTML = `
    <div class="kopf"><h1>Einträge</h1><span style="display:flex;gap:8px"><button class="knopf zweit klein" id="waehlen">${S.auswahl ? "Fertig" : "Auswählen"}</button>${S.auswahl ? "" : '<button class="knopf zweit klein" id="export">Exportieren</button>'}</span></div>
    <div class="suche">
      <div class="suchfeld"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="color:var(--leise)"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>
        <input id="q" type="search" placeholder="Suchen: Name, 22€, März 2024, „Titel“" value="${esc(s.q)}" enterkeyhint="search">
        <button type="button" class="such-weg" id="q-weg" aria-label="Suche löschen" ${s.q ? "" : "hidden"}>✕</button></div>
      <div id="such-vorschlaege" class="such-vorschlaege" hidden></div>
      <div class="chips">
        <button class="chip ${s.sortierung ? "aktiv" : ""}" id="f-sort">↕ ${esc(SORTIERUNGEN.find((x) => x[0] === s.sortierung)[1])}</button>
        <button class="chip ${aktKat ? "aktiv" : ""}" id="f-kat">${aktKat ? `${esc(aktKat.icon)} ${esc(aktKat.name)}` : s.kategorie && String(s.kategorie) === einnahmeIds() ? "💶 Alle Einnahmen" : "Alle Kategorien"} ▾</button>
        ${filterAktiv() ? '<button class="chip" id="f-reset">✕ Filter zurücksetzen</button>' : ""}
        <button class="chip ${s.pruefen ? "aktiv" : ""}" id="f-pruefen">Zu prüfen</button>
        <button class="chip ${s.offen ? "aktiv" : ""}" id="f-offen">Noch offen</button>
        <button class="chip ${s.von || s.bis ? "aktiv" : ""}" id="f-zeit">${s.von || s.bis ? esc(zeitText(s.von, s.bis)) : "Zeitraum"}</button>
        ${(() => { const k = S.meta.konten.find((x) => String(x.id) === String(s.konto)); return `<button class="chip ${k ? "aktiv" : ""}" id="f-konto">${k ? `${kontoSymbol(k, "chip-logo")} ${esc(k.name)}` : "Alle Konten"} ▾</button>`; })()}
        <button class="chip ${s.herkunft ? "aktiv" : ""}" id="f-herkunft">${s.herkunft ? esc(HERKUNFT.find((h) => h[0] === s.herkunft)?.[1] || "Herkunft") : "Herkunft"} ▾</button>
      </div>
      <div class="summenzeile"><span id="anzahl"></span><span id="summe" class="zahl"></span></div>
      <div class="such-aktionen"><button class="massen-knopf" id="sv-knopf" hidden></button><button class="massen-knopf" id="massen" hidden></button></div>
      <div class="offline-hinweis" id="offline-hinweis" hidden></div>
    </div>
    <div id="such-verlauf" hidden></div>
    <div id="liste"></div>
    <div style="text-align:center;margin:16px 0"><button class="knopf zweit" id="mehr-laden" hidden>Weitere laden</button></div>`;
  let timer;
  $("#q").oninput = (ev) => { $("#q-weg").hidden = !ev.target.value; clearTimeout(timer); timer = setTimeout(() => { s.q = ev.target.value; svLoesen(); listeNeu(); }, 250); suchVorschlaege(); };
  $("#q").addEventListener("focus", () => suchVorschlaege());
  $("#q").addEventListener("blur", () => setTimeout(() => { const v = $("#such-vorschlaege"); if (v) v.hidden = true; }, 150));
  $("#q").addEventListener("keydown", (ev) => { if (ev.key === "Enter") { $("#such-vorschlaege").hidden = true; ev.target.blur(); } });
  // ✕ löscht den Suchtext auf einmal; pointerdown statt click, damit die Tastatur offen bleibt
  $("#q-weg").addEventListener("pointerdown", (ev) => {
    ev.preventDefault();
    clearTimeout(timer);
    $("#q").value = ""; $("#q-weg").hidden = true;
    const warAktiv = !!s.q; s.q = ""; svLoesen();
    if (warAktiv) eintraegeAnsicht().then(() => $("#q")?.focus()); else $("#q").focus();
  });
  $("#f-pruefen").onclick = () => { s.pruefen = !s.pruefen; eintraegeAnsicht(); };
  $("#f-offen").onclick = () => { s.offen = !s.offen; eintraegeAnsicht(); };
  $("#f-konto").onclick = () => kontoFilterWaehlen();
  $("#f-herkunft").onclick = () => herkunftWaehlen();
  $("#f-zeit").onclick = () => zeitraumWaehlen();
  $("#f-sort").onclick = () => sortierungWaehlen();
  $("#f-reset")?.addEventListener("click", () => { Object.assign(s, { q: "", kategorie: "", konto: "", herkunft: "", pruefen: false, offen: false, von: "", bis: "" }); eintraegeAnsicht(); });
  $("#f-kat").onclick = () => kategorieFilterWaehlen();
  $("#export")?.addEventListener("click", () => exportSheet({ ...s, wahl: "" }));
  $("#waehlen").onclick = () => (S.auswahl ? auswahlBeenden() : auswahlStarten());
  $("#mehr-laden").onclick = () => listeLaden();
  (s.offen ? $("#f-offen") : null)?.scrollIntoView({ inline: "center", block: "nearest" });
  const mindestens = S.listeMindestens || 0; S.listeMindestens = 0;
  await listeNeu(mindestens);
}
const SORTIERUNGEN = [["", "Neueste zuerst"], ["alt", "Älteste zuerst"], ["betrag", "Höchster Betrag zuerst"]];
function filterAktiv() {
  const s = S.suche;
  return !!(s.q || s.kategorie || s.konto || s.herkunft || s.pruefen || s.offen || s.von || s.bis);
}
function sortierungWaehlen() {
  const s = S.suche;
  sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Abbrechen</button><h3>Sortieren</h3><span style="width:60px"></span></div>
    <div class="mehr-liste">${SORTIERUNGEN.map(([wert, text]) => `<button data-s="${wert}" class="${wert === s.sortierung ? "gewaehlt" : ""}">${text}<span class="rechts haken">${wert === s.sortierung ? "✓" : ""}</span></button>`).join("")}</div>`, { menue: $("#f-sort") });
  $$("#sheet [data-s]").forEach((b) => (b.onclick = () => { s.sortierung = b.dataset.s; sheetSchliessen(); eintraegeAnsicht(); }));
}
// Logo des Kontos (von der Webseite der Bank, siehe logos.py), sonst das Emoji
function kontoSymbol(k, klasse = "ic") {
  return k.logo ? `<span class="${klasse} konto-logo"><img src="${k.logo}" alt=""></span>` : `<span class="${klasse}">${esc(k.icon || "💳")}</span>`;
}
// Konto-Auswahl mit Logos: Das <select> bleibt verborgen als Wertspeicher (value, onchange), denn das System zeigt darin nur
// Text. Davor steht ein Knopf, der die Liste öffnet. Wird der Wert im Code gesetzt, danach „change“ auslösen.
const kontoOptionen = (konten, gewaehlt) => konten.map((k) => `<option value="${k.id}" ${k.id === gewaehlt ? "selected" : ""}>${esc(k.name)}</option>`).join("");
function kontoFeld(sel) {
  const knopf = document.createElement("button");
  knopf.type = "button"; knopf.className = "konto-wahl"; knopf.setAttribute("aria-haspopup", "dialog");
  sel.hidden = true; sel.before(knopf);
  const konto = (id) => S.meta.konten.find((k) => String(k.id) === id);
  const zeigen = () => {
    const k = konto(sel.value);
    knopf.innerHTML = `${k ? kontoSymbol(k, "chip-logo") : ""}<span>${esc(sel.selectedOptions[0]?.text || "")}</span>`;
  };
  sel.addEventListener("change", zeigen); zeigen();
  knopf.onclick = () => {
    const tippt = document.activeElement?.matches("input, textarea");
    if (tippt) document.activeElement.blur(); // erst die Tastatur einklappen, sonst sitzt das Menü falsch
    setTimeout(() => {
      if (!knopf.isConnected || $(".blatt.wahl-blatt:not(.abgang)")) return;
      const zeilen = [...sel.options].filter((o) => o.value).map((o) => `<button type="button" data-w="${esc(o.value)}" class="${o.selected ? "gewaehlt" : ""}">${kontoSymbol(konto(o.value) || {})}<span style="flex:1;min-width:0">${esc(o.text)}</span><span class="rechts haken">${o.selected ? "✓" : ""}</span></button>`);
      const blatt = zweitesBlatt(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Abbrechen</button><h3>Konto</h3><span style="width:60px"></span></div>
        <div class="mehr-liste">${zeilen.join("")}</div>`, knopf);
      $$("[data-w]", blatt).forEach((b) => (b.onclick = () => { sel.value = b.dataset.w; zweitesBlattZu(); sel.dispatchEvent(new Event("change")); }));
    }, tippt && matchMedia("(pointer: coarse)").matches ? 320 : 0);
  };
}
// Woher Einträge stammen – gleiche Schlüssel wie auswertung.HERKUNFT
const HERKUNFT = [["", "Alle Herkünfte", "🗂️"], ["hand", "Von Hand", "✍️"], ["csv", "CSV-Import", "📄"], ["bank", "Bankabruf", "🏦"],
  ["tr", "Trade Republic", "📈"], ["next", "Altdaten (Next)", "🗄️"]];
function herkunftPasst(e, h) {
  const q = e.quelle || "manuell", datei = (e.quelle_ref || "").startsWith("datei");
  return !h || (h === "hand" ? !["next", "tr", "bank"].includes(q) : h === "csv" ? q === "bank" && datei : h === "bank" ? q === "bank" && !datei : q === h);
}
function herkunftWaehlen() {
  const s = S.suche, akt = s.herkunft || "";
  sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Abbrechen</button><h3>Herkunft</h3><span style="width:60px"></span></div>
    <div class="mehr-liste">${HERKUNFT.map(([w, name, ic]) => `<button data-h="${w}" class="${w === akt ? "gewaehlt" : ""}"><span class="ic">${ic}</span><span style="flex:1">${name}</span><span class="rechts haken">${w === akt ? "✓" : ""}</span></button>`).join("")}</div>
    <p class="leise" style="font-size:12.5px;margin:8px 4px">„CSV-Import“ sind Einträge aus „Altbestand nachholen“ per Datei (z. B. Banking4), „Bankabruf“ die direkt von der Bank geholten.</p>`, { menue: $("#f-herkunft") });
  $$("#sheet [data-h]").forEach((b) => (b.onclick = () => { s.herkunft = b.dataset.h; sheetSchliessen(); eintraegeAnsicht(); }));
}
function kontoFilterWaehlen() {
  const s = S.suche;
  const zeile = (wert, sym, name) => `<button data-k="${wert}" class="${String(wert) === String(s.konto || "") ? "gewaehlt" : ""}">${sym}<span style="flex:1;min-width:0">${name}</span><span class="rechts haken">${String(wert) === String(s.konto || "") ? "✓" : ""}</span></button>`;
  sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Abbrechen</button><h3>Konto</h3><span style="width:60px"></span></div>
    <div class="mehr-liste">${zeile("", '<span class="ic">🗂️</span>', "Alle Konten")}${S.meta.konten.map((k) => zeile(k.id, kontoSymbol(k), esc(k.name))).join("")}</div>`, { menue: $("#f-konto") });
  $$("#sheet [data-k]").forEach((b) => (b.onclick = () => { s.konto = b.dataset.k; sheetSchliessen(); eintraegeAnsicht(); }));
}
function kategorieFilterWaehlen() {
  const s = S.suche;
  kategorieAuswahl(s.kategorie, (k) => { s.kategorie = k; eintraegeAnsicht(); }, S.meta.einstellungen.einnahmen_eintraege === false);
}
// Auswahlfenster für den Kategorie-Filter (Einträge, Verlauf): eine Zeile je Kategorie mit Anzahl, Suche ab 11
function einnahmeIds() { return S.meta.kategorien.filter((k) => k.einnahme).map((k) => k.id).join(","); }
function kategorieAuswahl(aktuell, beiWahl, nurAusgaben = false, opt = {}) {
  // opt.ziel: Auswahl eines Ziels (alle aktiven Kategorien, ohne „Alle Kategorien“); opt.neu: „Neue Kategorie“ anbieten
  const sichtbar = (k) => opt.ziel ? !k.archiviert : (!k.archiviert && k.anzahl > 0) || String(k.id) === String(aktuell);
  const ausgaben = S.meta.kategorien.filter((k) => sichtbar(k) && !k.einnahme);
  const einnahmen = nurAusgaben ? [] : S.meta.kategorien.filter((k) => sichtbar(k) && k.einnahme);
  const zeile = (wert, inhalt, n, kat = true) => {
    const an = String(wert) === String(aktuell || "");
    return `<button data-kf="${wert}" ${kat ? `data-name="${esc(String(inhalt).toLowerCase())}"` : ""} class="${an ? "gewaehlt" : ""}">${inhalt}<span class="rechts">${n != null ? `<small class="leise zahl">${n.toLocaleString("de-DE")}</small> ` : ""}<span class="haken">${an ? "✓" : ""}</span></span></button>`;
  };
  const katZeile = (k) => zeile(k.id, `${esc(k.icon)} ${esc(k.name)}${k.ausblenden ? ' <small class="leise">· ausgeblendet</small>' : ""}`, k.anzahl);
  const gruppen = einnahmen.length
    ? `<div class="abschnitt kf-gruppe">Ausgaben</div><div class="mehr-liste">${ausgaben.map(katZeile).join("")}</div>
       <div class="abschnitt kf-gruppe">Einnahmen</div><div class="mehr-liste">${opt.ziel ? "" : zeile(einnahmeIds(), "💶 Alle Einnahmen", einnahmen.reduce((x, k) => x + (k.anzahl || 0), 0), false)}${einnahmen.map(katZeile).join("")}</div>`
    : `<div class="mehr-liste">${ausgaben.map(katZeile).join("")}</div>`;
  sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Abbrechen</button><h3>${esc(opt.titel || "Kategorie")}</h3><span style="width:60px"></span></div>
    ${ausgaben.length + einnahmen.length > 10 ? '<div class="suchfeld" style="margin:0 0 10px"><input id="kf-q" type="search" placeholder="Kategorie suchen" autocomplete="off"></div>' : ""}
    <div id="kf-liste">${opt.ziel ? "" : `<div class="mehr-liste">${zeile("", "Alle Kategorien", null, false)}</div>`}
      ${opt.neu ? `<div class="mehr-liste"><button id="kf-neu"><span class="ic">＋</span>Neue Kategorie anlegen</button></div>` : ""}${gruppen}</div>`);
  $$("#sheet [data-kf]").forEach((b) => (b.onclick = () => { sheetSchliessen(); beiWahl(b.dataset.kf); }));
  $("#kf-neu")?.addEventListener("click", () => { sheetSchliessen(); opt.neu(); });
  $("#kf-q")?.addEventListener("input", (ev) => {
    const q = ev.target.value.trim().toLowerCase();
    $$("#kf-liste [data-kf]").forEach((b) => { b.hidden = !!q && (b.dataset.name == null || !b.dataset.name.includes(q)); });
    $$("#kf-liste .mehr-liste").forEach((l) => { l.hidden = !!q && ![...l.children].some((b) => !b.hidden); });
    $$("#kf-liste .kf-gruppe").forEach((h) => { h.hidden = !!q && h.nextElementSibling.hidden; });
  });
}
function zeitText(von, bis) {
  const f = (x) => x ? ausIso(x).toLocaleDateString("de-DE", { day: "numeric", month: "short", year: "2-digit" }) : "…";
  return `${f(von)} – ${f(bis)}`;
}
// mindestens: so viele Einträge laden wie vorher (nach App-Wechsel), damit die Position erhalten bleibt
async function listeNeu(mindestens = 0) {
  sucheMerken();
  S.liste = { eintraege: [], offset: 0, fertig: false }; $("#liste").innerHTML = "";
  do { await listeLaden(); } while (!S.liste.fertig && S.liste.offset < mindestens);
}
// Offline-Bestand: die neuesten Einträge werden mit Verbindung regelmäßig geladen (der Service Worker
// speichert die Antwort). Ohne Netz werden Liste, Suche und Filter daraus im Gerät berechnet.
const BESTAND_URL = "eintraege?limit=2000&offset=0&bestand=1";
const BESTAND_MAX = 2000;
let bestandZeit = 0;
async function offlineBestandAuffrischen(erzwingen = false) {
  if (S.offline || !navigator.serviceWorker?.controller) return;
  if (!erzwingen && Date.now() - bestandZeit < 10 * 60 * 1000) return;
  bestandZeit = Date.now();
  try { await api(BESTAND_URL, { zeitlimit: 60000 }); } catch (_) { bestandZeit = 0; }
}
let bestandTimer = null;
function bestandBald() { clearTimeout(bestandTimer); bestandTimer = setTimeout(() => offlineBestandAuffrischen(true), 5000); }
// Vorschläge unter dem Suchfeld (wie beim Erfassen): frühere Namen → genaue Titelsuche „Name“, Kategorien → Filter.
// Datum, Betrag und Titel in Anführungszeichen bleiben stehen, ersetzt werden nur die losen Wörter.
let suchVTimer, suchVNr = 0;
function suchVorschlaege() {
  clearTimeout(suchVTimer);
  suchVTimer = setTimeout(async () => {
    const feld = $("#q"), box = $("#such-vorschlaege");
    if (!feld || !box || document.activeElement !== feld) return;
    const roh = feld.value, worte = sucheZerlegen(roh).worte.filter((w) => !/^[\d.,]+$/.test(w)); // Zahlen bleiben stehen
    const wort = worte.join(" ");
    if (wort.length < 2) { box.hidden = true; return; }
    const nr = ++suchVNr;
    let namen = [];
    try { namen = await api("vorschlaege?" + qs({ q: wort })); } catch (_) { namen = []; }
    if (nr !== suchVNr || feld.value !== roh) return; // weitergetippt
    const zusammen = new Map();
    for (const x of namen) {
      const alt = zusammen.get(x.bezeichnung);
      if (alt) alt.n += x.n; else zusammen.set(x.bezeichnung, { ...x });
    }
    // wie der Server: erst Treffer am Wortanfang („Bäckerei Simon“ bei „sim“), darin die häufigsten
    const anfang = new RegExp("(^|[^\\p{L}\\p{N}_])" + wort.replace(/[.*+?^${}()|[\]\\/]/g, "\\$&"), "iu");
    const liste = [...zusammen.values()].filter((x) => x.bezeichnung.toLowerCase() !== wort)
      .sort((a, b) => anfang.test(b.bezeichnung) - anfang.test(a.bezeichnung) || b.n - a.n).slice(0, 5);
    const kats = S.meta.kategorien.filter((k) => !k.archiviert && k.name.toLowerCase().includes(wort)).slice(0, 2);
    if (!liste.length && !kats.length) { box.hidden = true; return; }
    box.innerHTML = `<div class="vorschlagsliste">${kats.map((k) => `<button type="button" data-kat="${k.id}"><span>${esc(k.icon)}</span><span>${esc(k.name)}</span><span class="rechts">Kategorie</span></button>`).join("")}${liste.map((x, i) => {
      const k = kat(x.kategorie_id);
      return `<button type="button" data-i="${i}"><span>${esc(k?.icon || "🔎")}</span><span>${esc(x.bezeichnung)}</span><span class="rechts">${x.n.toLocaleString("de-DE")}×</span></button>`;
    }).join("")}</div>`;
    box.hidden = false;
    const ohneWorte = () => {
      let rest = roh;
      for (const w of worte) rest = rest.replace(new RegExp(w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "i"), " ");
      return rest.replace(/\s+/g, " ").trim();
    };
    const fertig = (q) => {
      box.hidden = true; feld.value = q; feld.blur();
      $("#q-weg").hidden = !q; S.suche.q = q; listeNeu();
    };
    // pointerdown, damit der Tipp vor dem Verlassen des Feldes ankommt
    $$("button[data-i]", box).forEach((b) => b.addEventListener("pointerdown", (ev) => {
      ev.preventDefault();
      fertig(`${ohneWorte()} "${liste[+b.dataset.i].bezeichnung}"`.trim());
    }));
    $$("button[data-kat]", box).forEach((b) => b.addEventListener("pointerdown", (ev) => {
      ev.preventDefault();
      box.hidden = true; S.suche.kategorie = b.dataset.kat; S.suche.q = ohneWorte(); eintraegeAnsicht();
    }));
  }, 150);
}
// Gleiche Regeln wie auswertung.suche_zerlegen: Datum/Zeitraum/Monat, „Titel“ in Anführungszeichen, Rest Wörter
function sucheZerlegen(q) {
  const DAT = String.raw`(?:\d{1,2}\.\d{1,2}\.(?:\d{4}|\d{2})|\d{1,2}[./]\d{4}|\d{4}-\d{2}(?:-\d{2})?|(?:19|20)\d{2})`; // … Jahr allein
  const ZR = new RegExp(String.raw`(?<![\w.])${DAT}(?:\s*(?:-|–|—|bis)\s*${DAT})?(?![\w.])`, "gi");
  const PH = /["„“”«»]([^"„“”«»]+)["„“”«»]/g;
  const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  const spanne = (t) => {
    t = t.replace("/", ".");
    if (/^\d{4}$/.test(t)) return [`${t}-01-01`, `${t}-12-31`];
    let j, m, tag;
    if (t.includes("-")) [j, m, tag] = t.split("-").map(Number);
    else { const x = t.split(".").map(Number); if (x.length === 3) [tag, m, j] = x; else [m, j] = x; if (j < 100) j += 2000; }
    if (tag) { const d = new Date(j, m - 1, tag); return d.getMonth() === m - 1 && d.getDate() === tag ? [iso(d), iso(d)] : null; }
    if (m < 1 || m > 12) return null;
    return [iso(new Date(j, m - 1, 1)), iso(new Date(j, m, 0))];
  };
  q = String(q || "");
  // Monatsnamen wie auswertung._monatsnamen_ersetzen: „März 2024“ → 03.2024, „März“ allein = letzter März bis heute
  const MN = [["januar", "jan"], ["februar", "feb"], ["märz|maerz|marz", "mär|mrz|mar"], ["april", "apr"], ["mai", "mai"], ["juni", "jun"],
    ["juli", "jul"], ["august", "aug"], ["september", "sept|sep"], ["oktober", "okt"], ["november", "nov"], ["dezember", "dez"]];
  const nr = (n) => MN.findIndex(([v, k]) => new RegExp(`^(?:${v}|${k})$`, "i").test(n)) + 1;
  const MJ = new RegExp(String.raw`(?<![\wäöüß.])(${MN.map(([v, k]) => `${v}|${k}`).join("|")})\.?\s+((?:19|20)?\d{2})(?![\wäöüß.])`, "gi");
  const MA = new RegExp(String.raw`(?<![\wäöüß.])(${MN.map(([v]) => v).join("|")})(?![\wäöüß.])`, "gi");
  const heute = new Date();
  q = q.split(/(["„“”«»][^"„“”«»]+["„“”«»])/).map((t, i) => (i % 2 ? t : t
    .replace(MJ, (_, n, j) => `${String(nr(n)).padStart(2, "0")}.${+j < 100 ? 2000 + +j : j}`)
    .replace(MA, (_, n) => `${String(nr(n)).padStart(2, "0")}.${nr(n) <= heute.getMonth() + 1 ? heute.getFullYear() : heute.getFullYear() - 1}`))).join("");
  // Betrag mit Euro-Zeichen = genaue Betragssuche („22€“, „22 €“, „€22“, „22,50 EUR“, auch in Anführungszeichen)
  const BT = /(?<![\w.,])(?:€\s*(\d+(?:[.,]\d{1,2})?)|(\d+(?:[.,]\d{1,2})?)\s*(?:€|eur\b|euro\b))/gi;
  const nurBetrag = (t) => new RegExp(`^${BT.source}$`, "i").test(t.trim());
  q = q.replace(PH, (ganz, innen) => (nurBetrag(innen) ? innen : ganz));
  const betraege = [...q.matchAll(BT)].map((m) => parseFloat((m[1] || m[2]).replace(",", ".")));
  q = q.replace(BT, " ");
  const titel = [...q.matchAll(PH)].map((x) => x[1].trim().toLowerCase()).filter(Boolean);
  q = q.replace(PH, " ");
  let von = null, bis = null, rest = q;
  for (const m of q.matchAll(ZR)) {
    const teile = /^\d{4}-\d{2}(-\d{2})?$/.test(m[0]) ? [m[0]] : m[0].split(/\s*(?:-|–|—|bis)\s*(?=\d)/i);
    const sp = teile.map(spanne);
    if (sp.includes(null)) continue;
    let a = sp[0][0], b = sp[sp.length - 1][1];
    if (a > b) { a = sp[sp.length - 1][0]; b = sp[0][1]; }
    von = von && von < a ? von : a; bis = bis && bis > b ? bis : b;
    rest = rest.replace(m[0], " ");
  }
  return { von, bis, titel, betraege, worte: rest.toLowerCase().split(/\s+/).filter(Boolean) };
}
// Passt ein Eintrag oder Bankumsatz zur zerlegten Suche? text = alles, worin die Wörter vorkommen dürfen
function suchePasst(such, { tag, titel, betrag, text }) {
  if (such.von && tag < such.von) return false;
  if (such.bis && tag > such.bis) return false;
  if (such.titel.some((t) => !titel.toLowerCase().includes(t))) return false;
  if (such.betraege.some((b) => Math.abs(Math.abs(betrag || 0) - b) >= 0.005)) return false;
  text = text.toLowerCase();
  return such.worte.every((w) => {
    const z = parseFloat(w.replace(",", "."));
    return text.includes(w) || (!isNaN(z) && Math.abs((betrag || 0) - z) < 0.005);
  });
}
function offlineFiltern(liste, s) {
  const such = sucheZerlegen(s.q);
  const kats = s.kategorie ? String(s.kategorie).split(",") : null;
  const von = (s.von || "").slice(0, 10), bis = (s.bis || "").slice(0, 10);
  const l = liste.filter((e) => {
    if (kats && !kats.includes(String(e.kategorie_id))) return false;
    if (s.konto && String(e.konto_id) !== String(s.konto)) return false;
    if (!herkunftPasst(e, s.herkunft)) return false;
    if (s.pruefen && !e.pruefen) return false;
    if (s.offen && !e.offen) return false;
    const tag = (e.datum || "").slice(0, 10);
    if (von && tag < von) return false;
    if (bis && tag > bis) return false;
    return suchePasst(such, { tag, titel: e.bezeichnung || "", betrag: e.betrag, text: [e.bezeichnung, e.notiz, e.haendler_roh, e.kategorie].join(" ") });
  });
  const wert = (e) => (e.betrag_eur || 0) * (e.anteil ?? 1);
  const ein = (e) => !!kat(e.kategorie_id)?.einnahme;
  if (S.meta.einstellungen.einnahmen_eintraege === false && !kats) for (let i = l.length - 1; i >= 0; i--) if (ein(l[i])) l.splice(i, 1);
  if (s.sortierung === "alt") l.reverse();
  else if (s.sortierung === "betrag") l.sort((a, b) => wert(b) - wert(a));
  return { liste: l, summe: Math.round(l.filter((e) => !ein(e)).reduce((x, e) => x + wert(e), 0) * 100) / 100,
    einnahmen: Math.round(l.filter(ein).reduce((x, e) => x - (e.betrag_eur || 0), 0) * 100) / 100 };
}
async function offlineListe(s, offset) {
  const b = await api(BESTAND_URL); // kommt offline aus dem Speicher; fehlt er, bleibt es beim Offline-Fehler
  const { liste, summe, einnahmen } = offlineFiltern(b.eintraege || [], s);
  return { eintraege: liste.slice(offset, offset + 150), anzahl: liste.length, summe, einnahmen, offline: true, voll: b.anzahl <= BESTAND_MAX };
}
async function listeLaden() {
  const s = S.suche;
  let r;
  try {
    r = await api("eintraege?" + qs({ q: s.q, kategorie: s.kategorie, konto: s.konto, herkunft: s.herkunft, pruefen: s.pruefen ? 1 : "", offen: s.offen ? 1 : "", von: s.von, bis: s.bis, sortierung: s.sortierung, limit: 150, offset: S.liste.offset, einnahmen: S.meta.einstellungen.einnahmen_eintraege === false ? 0 : "" }));
  } catch (e) {
    if (!e.offline) throw e;
    r = await offlineListe(s, S.liste.offset);
  }
  const anfang = !S.liste.offset;
  const hinweis = $("#offline-hinweis");
  if (hinweis) {
    hinweis.hidden = !r.offline;
    if (r.offline) hinweis.textContent = r.voll ? "Offline: Suche und Filter im gespeicherten Stand" : `Offline: Suche und Filter in den letzten ${BESTAND_MAX.toLocaleString("de-DE")} Einträgen`;
  }
  S.liste.eintraege.push(...r.eintraege);
  S.liste.offset += r.eintraege.length;
  S.liste.fertig = S.liste.offset >= r.anzahl;
  $("#anzahl").textContent = `${r.anzahl.toLocaleString("de-DE")} ${r.anzahl === 1 ? "Eintrag" : "Einträge"}`;
  $("#summe").innerHTML = (r.einnahmen ? `<span class="gut">+${geld(r.einnahmen)}</span> · ` : "")
    + (r.summe < 0 ? `<span class="gut">+${geld(-r.summe)}</span>` : geld(r.summe)); // nur Einnahmen/Erstattungen gefiltert
  $("#liste").innerHTML = eintragsListe(S.liste.eintraege, s.sortierung !== "betrag");
  listeKlicks($("#liste"), S.liste.eintraege);
  S.liste.anzahl = r.anzahl; S.liste.offline = !!r.offline;
  if (S.auswahl) auswahlZeigen();
  const gefiltert = !!(s.q || s.kategorie || s.konto || s.herkunft || s.pruefen || s.offen || s.von || s.bis);
  if (!gefiltert) wartendeEinbauen($("#liste"));
  $("#mehr-laden").hidden = S.liste.fertig;
  const massen = $("#massen");
  if (massen) {
    massen.hidden = !gefiltert || !r.anzahl || !!r.offline || !!S.auswahl;
    massen.textContent = `Kategorie ${r.anzahl === 1 ? "" : "für alle "}ändern …`;
    massen.onclick = () => massenKategorie(r.anzahl);
  }
  if (anfang) suchVerlauf(r.anzahl);
}
// ---- Verlauf der Treffer, aufklappbar über der Liste. Ein angetippter Balken setzt den echten Filter „Zeitraum“ (damit
// Summe, Markieren und Massenänderung dasselbe meinen); S.suche.wahl merkt sich den Balken und den Zeitraum davor.
const SV_KEY = "ausgaben_suchverlauf", SV_MONATE = 24;
let svNr = 0, svDaten = null, svEinheit = "monat";
const svOffen = () => localStorage.getItem(SV_KEY) === "1";
function svWahl() {
  const s = S.suche;
  if (s.wahl && (s.von !== s.wahl.von || s.bis !== s.wahl.bis)) s.wahl = null; // Zeitraum inzwischen anders gesetzt
  return s.wahl || null;
}
function svLoesen() {
  const w = svWahl();
  if (w) Object.assign(S.suche, { von: w.altVon, bis: w.altBis, wahl: null });
  const c = $("#f-zeit"), s = S.suche;
  if (c) { c.classList.toggle("aktiv", !!(s.von || s.bis)); c.textContent = s.von || s.bis ? zeitText(s.von, s.bis) : "Zeitraum"; }
}
async function suchVerlauf(anzahl) {
  const nr = ++svNr, knopf = $("#sv-knopf"), box = $("#such-verlauf"), s = S.suche, wahl = svWahl();
  if (!knopf || !box) return;
  knopf.hidden = !filterAktiv() || (!anzahl && !wahl) || !!S.auswahl;
  knopf.textContent = svOffen() ? "Verlauf ▴" : "Verlauf ▾";
  knopf.setAttribute("aria-expanded", String(svOffen()));
  knopf.onclick = () => {
    const auf = !svOffen();
    try { localStorage.setItem(SV_KEY, auf ? "1" : "0"); } catch (_) { /* egal */ }
    if (!auf && svWahl()) { svLoesen(); listeNeu(); } else suchVerlauf(S.liste.anzahl);
  };
  if (knopf.hidden || !svOffen()) { box.hidden = true; box.innerHTML = ""; return; }
  const filter = { ...listenFilter(), von: wahl ? wahl.altVon : s.von, bis: wahl ? wahl.altBis : s.bis };
  const such = sucheZerlegen(s.q);
  const von = [filter.von, such.von].filter(Boolean).sort().at(-1), bis = [filter.bis, such.bis].filter(Boolean).sort()[0];
  const tage = !!von && (ausIso(bis || isoTag(new Date())) - ausIso(von)) / 864e5 <= 62;
  box.hidden = false; box.style.opacity = box.innerHTML ? ".5" : "";
  let reihe, teil = false;
  try { reihe = await api("auswertung/suchverlauf?" + qs({ ...filter, einheit: tage ? "tag" : "monat" })); }
  catch (e) {
    try {
      if (!e.offline) throw e;
      const b = await api(BESTAND_URL), map = new Map();
      teil = b.anzahl > BESTAND_MAX;
      for (const x of offlineFiltern(b.eintraege || [], { ...filter, sortierung: "" }).liste) {
        const p = x.datum.slice(0, tage ? 10 : 7), ein = !!kat(x.kategorie_id)?.einnahme;
        const z = map.get(p) || { periode: p, ausgaben: 0, einnahmen: 0, anzahl: 0, anzahl_ein: 0 };
        z.anzahl++; if (ein) { z.einnahmen -= x.betrag_eur || 0; z.anzahl_ein++; } else z.ausgaben += eigen(x);
        map.set(p, z);
      }
      reihe = [...map.values()].sort((a, c) => (a.periode < c.periode ? -1 : 1));
    } catch (err) { if (nr === svNr && box.isConnected) { box.style.opacity = ""; box.innerHTML = `<div class="block leise">${esc(err.message)}</div>`; } return; }
  }
  if (nr !== svNr || !box.isConnected) return; // inzwischen weitergetippt
  box.style.opacity = "";
  // Nur Einnahmen gefunden (z. B. „Gehalt“): dann zeigen die Balken diese, sonst immer die Ausgaben
  const nurEin = reihe.length > 0 && reihe.every((r) => r.anzahl === r.anzahl_ein);
  svDaten = { tage, von, bis, teil, nurEin, auchEin: !nurEin && reihe.some((r) => r.anzahl_ein),
    map: new Map(reihe.map((r) => [r.periode, nurEin ? { wert: r.einnahmen, n: r.anzahl } : { wert: r.ausgaben, n: r.anzahl - r.anzahl_ein }])) };
  svZeichnen();
}
function svZeichnen() {
  const box = $("#such-verlauf"), d = svDaten, heute = new Date(), perioden = [...d.map.keys()];
  if (!perioden.length) { box.hidden = true; return; }
  const iso = (x) => isoTag(x).slice(0, 7), monat = (k) => ausIso(k + "-01"), plus = (x, n) => new Date(x.getFullYear(), x.getMonth() + n, 1);
  const wert = (k) => d.map.get(k) || { wert: 0, n: 0 };
  const jahreMoeglich = !d.tage && perioden[0].slice(0, 4) !== (d.bis || isoTag(heute)).slice(0, 4);
  const e = d.tage ? "tag" : jahreMoeglich && svEinheit === "jahr" ? "jahr" : "monat";
  const daten = []; let titel, gekuerzt = false;
  if (e === "tag") {
    for (let t = ausIso(d.von), ende = ausIso(d.bis || isoTag(heute)); t <= ende; t = tagPlus(t, 1)) { const k = isoTag(t); daten.push({ schluessel: k, von: k, bis: k, label: tagLabel(k), kurz: String(t.getDate()), ...wert(k) }); }
    titel = "Je Tag";
  } else if (e === "jahr") {
    const ende = Math.max(+perioden.at(-1).slice(0, 4), +(d.bis || isoTag(heute)).slice(0, 4));
    for (let j = +perioden[0].slice(0, 4); j <= ende; j++) {
      const x = perioden.filter((p) => +p.slice(0, 4) === j).map(wert);
      daten.push({ schluessel: String(j), von: `${j}-01-01`, bis: `${j}-12-31`, label: String(j), kurz: String(j), wert: x.reduce((a, b) => a + b.wert, 0), n: x.reduce((a, b) => a + b.n, 0) });
    }
    titel = "Je Jahr";
  } else {
    const letzter = [d.bis ? d.bis.slice(0, 7) : iso(heute), perioden.at(-1)].sort().at(-1), ende = monat(letzter);
    let a = monat(d.von ? d.von.slice(0, 7) : perioden[0]);
    if (a < plus(ende, 1 - SV_MONATE)) { a = plus(ende, 1 - SV_MONATE); gekuerzt = perioden[0] < iso(a); }
    if (!d.von && a > plus(ende, -5)) a = plus(ende, -5); // wenige Treffer: trotzdem ein halbes Jahr zeigen
    for (; a <= ende; a = plus(a, 1)) {
      const k = iso(a);
      daten.push({ schluessel: k, von: k + "-01", bis: isoTag(tagPlus(plus(a, 1), -1)), label: `${MONATE[a.getMonth()]} ${a.getFullYear()}`, kurz: a.getMonth() === 0 ? "'" + String(a.getFullYear()).slice(2) : MON_KURZ[a.getMonth()], ...wert(k) });
    }
    titel = gekuerzt ? `Letzte ${SV_MONATE} Monate` : "Je Monat";
  }
  const wahl = svWahl(), i = wahl ? daten.findIndex((x) => x.von === wahl.von && x.bis === wahl.bis) : -1;
  if (i >= 0) daten[i].aktiv = true;
  const { svg } = balken(daten, { hoehe: 160, titel: "Verlauf der Treffer", maxLabels: 8, versatz: e === "monat" ? Math.max(0, daten.findIndex((x) => x.schluessel.endsWith("-01"))) : 0 });
  // Kennzahlen über alle Treffer, nicht nur die gezeichneten Monate
  const alle = [...d.map.values()].filter((x) => x.n), summe = alle.reduce((a, x) => a + x.wert, 0), n = alle.reduce((a, x) => a + x.n, 0);
  const kachel = (name, w, farbe = "") => `<div><span class="leise">${name}</span><b class="zahl" ${farbe ? `style="color:var(--${farbe})"` : ""}>${w}</b></div>`;
  let dritte, fuss = "";
  const fenster = (ab) => Array.from({ length: 12 }, (_, m) => wert(iso(plus(heute, ab + m))).wert).reduce((a, b) => a + b, 0);
  const neu = d.tage ? 0 : fenster(-12), alt = d.tage ? 0 : fenster(-24);
  if (!d.tage && !d.von && !d.bis && !d.teil && perioden[0] <= iso(plus(heute, -24)) && alt > 0 && neu > 0) {
    const p = Math.round((neu / alt - 1) * 100);
    dritte = kachel("12 Monate", `${p > 0 ? "+" : p < 0 ? "−" : "±"}${Math.abs(p).toLocaleString("de-DE")} %`, p === 0 ? "" : (p > 0) === d.nurEin ? "gutschrift" : "pruefen");
    fuss = `Letzte 12 volle Monate ${geld(neu)}, die 12 davor ${geld(alt)}.`;
  } else {
    const hoch = daten.reduce((m, x) => (x.wert > m.wert ? x : m), { wert: 0 });
    dritte = kachel(e === "tag" ? "Höchster Tag" : e === "jahr" ? "Höchstes Jahr" : "Höchster Monat", hoch.wert ? geld(hoch.wert) : "–");
  }
  const ohne = d.tage ? daten.some((x) => !x.n) : alle.length < (monat(perioden.at(-1)).getFullYear() - monat(perioden[0]).getFullYear()) * 12 + monat(perioden.at(-1)).getMonth() - monat(perioden[0]).getMonth() + 1;
  if (ohne) fuss += ` ${d.tage ? "Tage" : "Monate"} ohne Treffer zählen im Ø nicht mit.`;
  if (d.auchEin) fuss += " Einnahmen sind nicht im Diagramm.";
  if (d.teil) fuss += ` Offline: nur die letzten ${BESTAND_MAX.toLocaleString("de-DE")} Einträge.`;
  const a = i >= 0 ? daten[i] : null;
  box.innerHTML = `<div class="block sv">
    <div class="kd-titel"><span>${titel}</span>${jahreMoeglich ? `<div class="segment">${[["monat", "Monate"], ["jahr", "Jahre"]].map(([w, t]) => `<button data-sv="${w}" class="${w === e ? "aktiv" : ""}">${t}</button>`).join("")}</div>` : ""}</div>
    ${svg}
    <div class="diagramm-info">${a ? `<span>${esc(a.label)}: <b class="zahl">${geld(a.wert)}</b> · ${a.n.toLocaleString("de-DE")} ${a.n === 1 ? "Eintrag" : "Einträge"}</span><button class="knopf zweit klein" id="sv-alle">Alle zeigen</button>` : "Balken antippen: Liste zeigt nur diesen Zeitraum"}</div>
    <div class="ein-vergleich">${kachel(d.tage ? "Ø je Tag" : "Ø je Monat", geld(summe / Math.max(1, alle.length)))}${kachel("Ø je Eintrag", geld(summe / Math.max(1, n)))}${dritte}</div>
    ${fuss ? `<div class="leise sv-fuss">${fuss.trim()}</div>` : ""}</div>`;
  const neuFiltern = () => { const l = $("#liste"); l.style.minHeight = `${l.offsetHeight}px`; listeNeu().finally(() => (l.style.minHeight = "")); }; // Seite bleibt an ihrem Platz
  const waehlen = (x) => {
    const schon = svWahl(), s = S.suche;
    if (!x || (schon && schon.von === x.von && schon.bis === x.bis)) svLoesen();
    else {
      const altVon = schon ? schon.altVon : s.von, altBis = schon ? schon.altBis : s.bis;
      // nie über den vorher gesetzten Zeitraum hinaus
      const v = altVon && altVon > x.von ? altVon : x.von, b = altBis && altBis < x.bis ? altBis : x.bis;
      x.von = v; x.bis = b;
      Object.assign(s, { von: v, bis: b, wahl: { von: v, bis: b, altVon, altBis } });
      const c = $("#f-zeit"); c.classList.add("aktiv"); c.textContent = zeitText(v, b);
    }
    neuFiltern();
  };
  // Die ganze Spalte zählt, nicht nur der Balken: bei 24 Monaten ist er am iPhone sonst kaum zu treffen
  const bild = $("svg", box), balkenListe = $$("rect.bar", bild);
  bild.style.cursor = "pointer";
  bild.onclick = (ev) => {
    const naechster = balkenListe.map((r) => { const k = r.getBoundingClientRect(); return Math.abs(k.left + k.width / 2 - ev.clientX); });
    const k = naechster.indexOf(Math.min(...naechster));
    if (daten[k].n) waehlen(daten[k]);
  };
  $("#sv-alle")?.addEventListener("click", () => waehlen(null));
  $$("[data-sv]", box).forEach((b) => (b.onclick = () => {
    svEinheit = b.dataset.sv;
    if (svWahl()) { svLoesen(); neuFiltern(); } else svZeichnen();
  }));
}
// ---- Markieren (wie „Auswählen“ in iOS): einzelne Einträge oder alle Treffer, dann löschen oder Kategorie ändern
// S.auswahl = { ids: Set, alle: bool, ausser: Set } – bei „alle“ zählen alle Treffer der Liste, auch nicht geladene
function listenFilter() {
  const s = S.suche;
  return { q: s.q, kategorie: s.kategorie, konto: s.konto, herkunft: s.herkunft, pruefen: s.pruefen ? 1 : "", offen: s.offen ? 1 : "", von: s.von, bis: s.bis,
    einnahmen: S.meta.einstellungen.einnahmen_eintraege === false ? 0 : "" };
}
function auswahlStarten(id) {
  S.auswahl = { ids: new Set(id ? [id] : []), alle: false, ausser: new Set() };
  document.body.classList.add("markieren");
  if (wischOffen) wischSchliessen(wischOffen);
  $("#waehlen").textContent = "Fertig"; $("#export")?.remove(); for (const x of ["#massen", "#sv-knopf", "#such-verlauf"]) { const m = $(x); if (m) m.hidden = true; }
  auswahlZeigen();
}
function auswahlBeenden(neu = true) {
  S.auswahl = null;
  document.body.classList.remove("markieren");
  $("#auswahl-leiste")?.remove();
  $$("#liste .eintrag.gewaehlt").forEach((b) => b.classList.remove("gewaehlt"));
  if (neu && S.tab === "eintraege") { S.listeMindestens = S.liste.eintraege.length; eintraegeAnsicht(); }
}
const istGewaehlt = (id) => (S.auswahl.alle ? !S.auswahl.ausser.has(id) : S.auswahl.ids.has(id));
function auswahlAnzahl() {
  const a = S.auswahl;
  return a.alle ? Math.max(0, (S.liste.anzahl || 0) - a.ausser.size) : a.ids.size;
}
function auswahlUmschalten(id) {
  const a = S.auswahl, menge = a.alle ? a.ausser : a.ids;
  menge.has(id) ? menge.delete(id) : menge.add(id);
  auswahlZeigen();
}
function auswahlZeigen() {
  const a = S.auswahl;
  if (!a) return;
  $$("#liste .eintrag[data-id]").forEach((b) => b.classList.toggle("gewaehlt", istGewaehlt(+b.dataset.id)));
  let leiste = $("#auswahl-leiste");
  if (!leiste) {
    leiste = document.createElement("div");
    leiste.id = "auswahl-leiste";
    leiste.className = "auswahl-leiste";
    document.body.appendChild(leiste);
  }
  const n = auswahlAnzahl(), gesamt = S.liste.anzahl || 0;
  // „Alle“ über die geladenen hinaus nur online und mit Filter (Schutz vor „alles löschen“)
  const alleMoeglich = !S.liste.offline && filterAktiv();
  const alleGewaehlt = n && n === (alleMoeglich ? gesamt : S.liste.eintraege.length);
  const aus = n && !S.liste.offline ? "" : "disabled";
  leiste.innerHTML = `<div class="aw-zahl">${n ? `${n.toLocaleString("de-DE")} ausgewählt` : "Einträge antippen"}</div>
    <div class="aw-reihe"><button id="aw-alle" aria-label="${alleGewaehlt ? "Keine" : alleMoeglich ? `Alle ${gesamt.toLocaleString("de-DE")} Treffer` : "Alle geladenen"} auswählen">${alleGewaehlt ? "Keine" : "Alle"}</button>
    <span style="flex:1"></span><button id="aw-name" ${aus}>Name</button><button id="aw-kat" ${aus}>Kategorie</button><button id="aw-fix" ${aus}>Fix</button>
    <button id="aw-weg" class="gefahr" ${aus}>Löschen</button></div>`;
  $("#aw-name").onclick = () => auswahlName();
  $("#aw-alle").onclick = () => {
    if (alleGewaehlt) Object.assign(a, { alle: false, ids: new Set(), ausser: new Set() });
    else if (alleMoeglich) Object.assign(a, { alle: true, ids: new Set(), ausser: new Set() });
    else a.ids = new Set(S.liste.eintraege.map((e) => e.id));
    auswahlZeigen();
  };
  $("#aw-weg").onclick = () => auswahlLoeschen();
  $("#aw-kat").onclick = () => auswahlKategorie();
  $("#aw-fix").onclick = () => auswahlFix();
}
function auswahlKoerper() {
  const a = S.auswahl;
  return a.alle ? { filter: listenFilter(), ausser: [...a.ausser] } : { ids: [...a.ids] };
}
const anzahlText = (n) => (n === 1 ? "1 Eintrag" : `${n.toLocaleString("de-DE")} Einträge`);
function nachMassenaenderung() { metaLaden().then(() => { S._zweiJahre = S._zehnJahre = null; }); bestandBald(); }
function auswahlLoeschen() {
  const n = auswahlAnzahl();
  const bank = (S.auswahl.alle ? S.liste.eintraege.filter((e) => istGewaehlt(e.id)) : S.liste.eintraege.filter((e) => S.auswahl.ids.has(e.id))).some((e) => e.quelle === "tr" || e.quelle === "bank");
  sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Abbrechen</button><h3>Löschen</h3><span style="width:60px"></span></div>
    <p style="font-size:15px;margin:4px 4px 10px">${anzahlText(n)} löschen?</p>
    ${bank ? '<p class="leise" style="font-size:13px;margin:0 4px 12px">Umsätze von Trade Republic und Banken werden gemerkt und beim nächsten Abruf nicht wieder angelegt.</p>' : ""}
    <div class="knopfreihe"><button class="knopf" id="aw-ok" style="background:#D93A2F;color:#fff">${anzahlText(n)} löschen</button></div>`);
  $("#aw-ok").onclick = async (ev) => {
    ev.currentTarget.disabled = true;
    try {
      const r = await api("eintraege/loeschen", { method: "POST", body: auswahlKoerper(), zeitlimit: 60000 });
      sheetSchliessen(); auswahlBeenden(false);
      S.listeMindestens = S.liste.eintraege.length; await eintraegeAnsicht(); nachMassenaenderung();
      toast(`${anzahlText(r.anzahl)} gelöscht`, r.anzahl ? { label: "Rückgängig", fn: async () => {
        try {
          await api("eintraege/wiederherstellen", { method: "POST", body: { eintraege: r.papierkorb }, zeitlimit: 60000 });
          S.listeMindestens = S.liste.eintraege.length; await eintraegeAnsicht(); nachMassenaenderung(); toast("Wiederhergestellt");
        } catch (err) { toast(err.message); }
      } } : null);
    } catch (err) { toast(err.message); ev.currentTarget.disabled = false; }
  };
}
// Fix oder variabel je Eintrag (eintraege.fix); leer = Automatik
const FIX_ARTEN = [["", "Automatisch"], ["1", "Fixkosten"], ["0", "Variable Ausgabe"]];
const FIX_TEXT = { "": "wieder automatisch", 1: "als Fixkosten", 0: "als variabel" };
async function fixAendern(koerper, wert, danach) {
  const r = await api("eintraege/fix", { method: "POST", body: { ...koerper, fix: wert === "" ? null : +wert }, zeitlimit: 60000 });
  S._zweiJahre = S._zehnJahre = null;
  await danach();
  toast(r.anzahl ? `${anzahlText(r.anzahl)} ${r.anzahl === 1 ? "zählt" : "zählen"} jetzt ${FIX_TEXT[wert]}` : "War schon so eingestellt", r.anzahl ? { label: "Rückgängig", fn: async () => {
    try { await api("eintraege/fix", { method: "POST", body: { vorher: r.vorher } }); S._zweiJahre = S._zehnJahre = null; await danach(); toast("Rückgängig gemacht"); }
    catch (err) { toast(err.message); }
  } } : null);
}
function auswahlFix() {
  const n = auswahlAnzahl(), koerper = auswahlKoerper();
  const zeilen = [["1", "📌", "Fixkosten"], ["0", "🛒", "Variable Ausgabe"], ["", "✨", "Automatisch"]];
  sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Abbrechen</button><h3>Zählt als</h3><span style="width:60px"></span></div>
    <p style="font-size:15px;margin:4px 4px 12px">${anzahlText(n)} in der Haushaltsbilanz zählen als …</p>
    <div class="mehr-liste">${zeilen.map(([w, i, t]) => `<button data-f="${w}"><span class="ic">${i}</span>${t}</button>`).join("")}</div>
    <p class="leise" style="font-size:13px;margin:12px 4px">Gilt nur für diese Einträge und geht der Kategorie vor. „Automatisch“ richtet sich wieder nach Kategorie und Regelmäßigkeit. Einnahmen bleiben, wie sie sind.</p>`);
  $$("#sheet [data-f]").forEach((b) => (b.onclick = async () => {
    try {
      await fixAendern(koerper, b.dataset.f, async () => {
        sheetSchliessen(); if (S.auswahl) auswahlBeenden(false);
        S.listeMindestens = S.liste.eintraege.length; await eintraegeAnsicht(); nachMassenaenderung();
      });
    } catch (err) { toast(err.message); }
  }));
}
function auswahlName() {
  const n = auswahlAnzahl(), koerper = auswahlKoerper();
  const geladen = S.liste.eintraege.filter((e) => istGewaehlt(e.id));
  const namen = [...new Set(geladen.map((e) => e.bezeichnung).filter(Boolean))];
  sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Abbrechen</button><h3>Name ändern</h3><button class="fett" id="aw-ok">Sichern</button></div>
    <label class="feld"><span>Neuer Name für ${anzahlText(n)}</span><input id="aw-neu" value="${esc(namen.length === 1 ? namen[0] : "")}" maxlength="120" enterkeyhint="done" autocomplete="off"></label>
    <div id="aw-vorschlaege" style="margin:-4px 0 12px" hidden></div>
    ${namen.length > 1 ? `<div class="chips" id="aw-namen" style="margin:-4px 0 12px;flex-wrap:wrap">${namen.slice(0, 6).map((x) => `<button class="chip" data-n="${esc(x)}">${esc(x)}</button>`).join("")}</div>` : ""}
    <label class="schalter" style="display:flex;gap:8px;align-items:flex-start;margin:6px 2px 4px;font-size:14px"><input type="checkbox" id="aw-merken" checked style="margin-top:3px">
      <span>Künftige Einträge dieser Händler auch so nennen<br><span class="leise" style="font-size:12.5px">Nicht bei PayPal, Klarna & Co. – dort ist der Händler unklar.</span></span></label>
    ${geladen.some((e) => e.pruefen) ? `<label class="schalter" style="display:flex;gap:8px;align-items:flex-start;margin:10px 2px 4px;font-size:14px"><input type="checkbox" id="aw-geprueft" checked style="margin-top:3px">
      <span>Damit sind sie geprüft<br><span class="leise" style="font-size:12.5px">Entfernt „prüfen“. Ausschalten, falls die Kategorie noch nicht stimmt.</span></span></label>` : ""}`);
  const feld = $("#aw-neu");
  // Vorschläge aus allen bisherigen Namen, wie beim Erfassen; solange welche da sind, weichen die Namen der Auswahl
  let timer, nr = 0;
  feld.oninput = () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const q = feld.value.trim(), dran = ++nr, box = $("#aw-vorschlaege");
      let v = [];
      if (q) { try { v = await api("vorschlaege?" + qs({ q })); } catch (_) { /* ohne Verbindung keine Vorschläge */ } }
      if (dran !== nr || !box?.isConnected) return; // weitergetippt oder Fenster zu
      const je = new Map(); // je Name eine Zeile, auch wenn er in mehreren Kategorien vorkommt
      for (const x of v) { const alt = je.get(x.bezeichnung); if (alt) alt.n += x.n; else je.set(x.bezeichnung, { ...x }); }
      const liste = [...je.values()].filter((x) => x.bezeichnung !== q).slice(0, 5);
      box.innerHTML = liste.length ? `<div class="vorschlagsliste">${liste.map((x, i) => `<button type="button" data-i="${i}"><span>${esc(kat(x.kategorie_id)?.icon || "")}</span><span>${esc(x.bezeichnung)}</span><span class="rechts">${x.n.toLocaleString("de-DE")}×</span></button>`).join("")}</div>` : "";
      box.hidden = !liste.length;
      const chips = $("#aw-namen");
      if (chips) chips.hidden = !!liste.length;
      $$("button", box).forEach((b) => (b.onclick = () => { nr++; feld.value = liste[+b.dataset.i].bezeichnung; box.hidden = true; }));
    }, 180);
  };
  $$("#sheet [data-n]").forEach((b) => (b.onclick = () => { feld.value = b.dataset.n; feld.focus(); }));
  setTimeout(() => { feld.focus(); feld.select(); }, 250);
  const sichern = async () => {
    const name = feld.value.trim();
    if (!name) { toast("Bitte einen Namen eingeben"); return; }
    try {
      const r = await api("eintraege/bezeichnung", { method: "POST", body: { ...koerper, bezeichnung: name, merken: $("#aw-merken").checked, geprueft: !!$("#aw-geprueft")?.checked }, zeitlimit: 60000 });
      sheetSchliessen(); auswahlBeenden(false);
      S.listeMindestens = S.liste.eintraege.length; await eintraegeAnsicht(); nachMassenaenderung();
      toast(`${anzahlText(r.anzahl)} heißen jetzt „${name}“`, r.anzahl ? { label: "Rückgängig", fn: async () => {
        try { await api("eintraege/bezeichnung", { method: "POST", body: { vorher: r.vorher } }); S.listeMindestens = S.liste.eintraege.length; await eintraegeAnsicht(); nachMassenaenderung(); toast("Rückgängig gemacht"); }
        catch (err) { toast(err.message); }
      } } : null);
    } catch (err) { toast(err.message); }
  };
  $("#aw-ok").onclick = sichern;
  feld.onkeydown = (ev) => { if (ev.key === "Enter") { ev.preventDefault(); sichern(); } };
}
function auswahlKategorie() {
  const n = auswahlAnzahl(), koerper = auswahlKoerper();
  const ausfuehren = async (kid) => {
    const k = kat(+kid);
    if (!k) return;
    try {
      const r = await api("eintraege/kategorie", { method: "POST", body: { ...koerper, kategorie_id: k.id }, zeitlimit: 60000 });
      sheetSchliessen(); auswahlBeenden(false);
      S.listeMindestens = S.liste.eintraege.length; await eintraegeAnsicht(); nachMassenaenderung();
      toast(`${anzahlText(r.anzahl)} nach „${k.name}“ verschoben`, r.anzahl ? { label: "Rückgängig", fn: async () => {
        try { await api("eintraege/kategorie", { method: "POST", body: { vorher: r.vorher, regeln: r.regeln } }); S.listeMindestens = S.liste.eintraege.length; await eintraegeAnsicht(); nachMassenaenderung(); toast("Rückgängig gemacht"); }
        catch (err) { toast(err.message); }
      } } : null);
    } catch (err) { toast(err.message); }
  };
  kategorieAuswahl(null, ausfuehren, false, { titel: `${anzahlText(n)} verschieben`, ziel: true, neu: () => kategorieBearbeiten(null, (k) => k && ausfuehren(k.id)) });
}
// Alle Treffer der aktuellen Suche bzw. Filter in eine andere Kategorie verschieben (mit Rückgängig)
function massenKategorie(anzahl) {
  const s = S.suche;
  const filter = { q: s.q, kategorie: s.kategorie, konto: s.konto, herkunft: s.herkunft, pruefen: s.pruefen ? 1 : "", offen: s.offen ? 1 : "", von: s.von, bis: s.bis,
    einnahmen: S.meta.einstellungen.einnahmen_eintraege === false ? 0 : "" };
  const text = anzahl === 1 ? "1 Eintrag" : `${anzahl.toLocaleString("de-DE")} Einträge`;
  const ausfuehren = (kid) => {
    const k = kat(+kid);
    if (!k) return;
    sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Abbrechen</button><h3>Kategorie ändern</h3><span style="width:60px"></span></div>
      <p style="font-size:15px;margin:4px 4px 12px">${text}${s.q ? ` mit „${esc(s.q)}“` : ""} nach <b>${esc(k.icon)} ${esc(k.name)}</b> verschieben?</p>
      ${s.q ? `<p class="leise" style="font-size:13px;margin:0 4px 12px">Die Suche trifft Bezeichnung, Händler, Notiz und Kategorie-Namen. Prüfe die Liste vorher – z. B. findet „miete“ auch „Mieterverein“ oder „Garagenmiete“.</p>` : ""}
      <div class="knopfreihe"><button class="knopf" id="mk-ok">Verschieben</button></div>`);
    $("#mk-ok").onclick = async (ev) => {
      ev.currentTarget.disabled = true;
      try {
        const r = await api("eintraege/kategorie", { method: "POST", body: { filter, kategorie_id: k.id } });
        sheetSchliessen(); await metaLaden(); S._zweiJahre = S._zehnJahre = null; listeNeu();
        toast(`${r.anzahl.toLocaleString("de-DE")} ${r.anzahl === 1 ? "Eintrag" : "Einträge"} nach „${k.name}“ verschoben`, r.anzahl ? { label: "Rückgängig", fn: async () => {
          try { await api("eintraege/kategorie", { method: "POST", body: { vorher: r.vorher, regeln: r.regeln } }); await metaLaden(); S._zweiJahre = S._zehnJahre = null; listeNeu(); toast("Rückgängig gemacht"); }
          catch (err) { toast(err.message); }
        } } : null);
      } catch (err) { toast(err.message); }
    };
  };
  kategorieAuswahl(null, ausfuehren, false, { titel: `${text} verschieben`, ziel: true, neu: () => kategorieBearbeiten(null, (k) => k && ausfuehren(k.id)) });
}
function zeitraumWaehlen() {
  const s = S.suche, heute = new Date();
  const vorlagen = [
    ["Dieser Monat", isoTag(new Date(heute.getFullYear(), heute.getMonth(), 1)), isoTag(heute)],
    ["Letzter Monat", isoTag(new Date(heute.getFullYear(), heute.getMonth() - 1, 1)), isoTag(new Date(heute.getFullYear(), heute.getMonth(), 0))],
    ["Letzte 30 Tage", isoTag(tagPlus(heute, -29)), isoTag(heute)],
    ["Dieses Jahr", `${heute.getFullYear()}-01-01`, isoTag(heute)],
    ["Letztes Jahr", `${heute.getFullYear() - 1}-01-01`, `${heute.getFullYear() - 1}-12-31`],
  ];
  sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Abbrechen</button><h3>Zeitraum</h3><button class="fett" id="ok">Fertig</button></div>
    <div class="chips" style="flex-wrap:wrap">${vorlagen.map((v, i) => `<button class="chip" data-v="${i}">${v[0]}</button>`).join("")}<button class="chip" data-v="alle">Alles</button></div>
    <div class="gruppe"><div class="zwei" style="margin-top:12px"><label class="feld"><span>Von</span><input type="date" id="von" value="${esc(s.von)}"></label>
    <label class="feld"><span>Bis</span><input type="date" id="bis" value="${esc(s.bis)}"></label></div></div>`);
  const markieren = () => {
    const von = $("#von").value, bis = $("#bis").value;
    $$("#sheet [data-v]").forEach((b) => {
      const v = b.dataset.v === "alle" ? ["", "", ""] : vorlagen[+b.dataset.v];
      b.classList.toggle("aktiv", v[1] === von && v[2] === bis);
    });
  };
  $$("#sheet [data-v]").forEach((b) => (b.onclick = () => {
    const v = b.dataset.v === "alle" ? ["", "", ""] : vorlagen[+b.dataset.v];
    $("#von").value = v[1]; $("#bis").value = v[2];
    markieren();
  }));
  ["input", "change"].forEach((ev) => { $("#von").addEventListener(ev, markieren); $("#bis").addEventListener(ev, markieren); });
  markieren();
  $("#ok").onclick = () => { s.von = $("#von").value; s.bis = $("#bis").value; sheetSchliessen(); eintraegeAnsicht(); };
}

// ---------------------------------------------------------------- Pruefen
// Alle „Noch offen“-Einträge: Einträge-Liste mit diesem Filter
function offeneAnzeigen() {
  Object.assign(S.suche, { q: "", kategorie: "", konto: "", pruefen: false, offen: true, von: "", bis: "" });
  tabWechseln("eintraege");
}
const PRUEF_SEITE = 300;
const pruefUrl = (sort, limit, offset = 0) => `eintraege?pruefen=1&limit=${limit}&sortierung=${sort === "neu" ? "" : sort}${offset ? `&offset=${offset}` : ""}`;
const pruefName = (e) => (e.bezeichnung || e.haendler_roh || "").toLowerCase();
async function pruefenAnsicht(vonVorn = false) {
  const y = seitenwechsel("pruefen");
  S.tab = "pruefen";
  $$(".tabs [data-tab]").forEach((b) => b.classList.toggle("aktiv", b.dataset.tab === "uebersicht"));
  let sort = "haeufig";
  try { sort = localStorage.getItem("ausgaben_pruefen_sort") || "haeufig"; } catch (_) { /* egal */ }
  // Neu gezeichnet (z. B. nach dem Bearbeiten): gleich viele Karten wie vorher, sonst springt die Liste
  const limit = vonVorn || y === 0 ? PRUEF_SEITE : Math.min(2000, Math.max(PRUEF_SEITE, S.pruef?.eintraege.length || 0));
  const r = await api(pruefUrl(sort, limit));
  S.pruef = { sort, eintraege: r.eintraege, anzahl: r.anzahl };
  const SORT = [["haeufig", "Häufigste Namen"], ["neu", "Neueste"], ["betrag", "Höchster Betrag"]];
  ansicht.innerHTML = `<div class="kopf"><button class="rund" id="zurueck" aria-label="Zurück">‹</button><h1>Prüfen</h1>
      ${r.anzahl ? '<button class="knopf zweit klein" id="alle-ok">Alle bestätigen</button>' : ""}</div>
    <p class="leise" style="margin:0 4px 8px;font-size:14px">Automatisch erkannte Ausgaben, bei denen Kategorie oder Bezeichnung unsicher ist. Tippe auf eine Kategorie zum Bestätigen oder auf den Eintrag für Details. Zum Löschen oben auf der Karte nach links wischen.</p>
    ${r.anzahl > 1 ? `<div class="chips" style="margin:0 0 10px">${SORT.map(([w, t]) => `<button class="chip ${w === sort ? "aktiv" : ""}" data-sort="${w}">${t}</button>`).join("")}</div>` : ""}
    <div id="pruef-liste"></div>
    <div id="pruef-ende" style="text-align:center;margin:16px 0" hidden><p class="leise" id="pruef-stand" style="margin:0 0 8px;font-size:14px"></p>
      <button class="knopf zweit" id="pruef-mehr">Weitere laden</button></div>`;
  $("#zurueck").onclick = () => tabWechseln("uebersicht");
  $$("[data-sort]").forEach((b) => (b.onclick = () => {
    try { localStorage.setItem("ausgaben_pruefen_sort", b.dataset.sort); } catch (_) { /* egal */ }
    pruefenAnsicht(true).then(() => scrollSetzen(0));
  }));
  $("#alle-ok")?.addEventListener("click", async () => { await api("pruefen/alle_bestaetigen", { method: "POST", body: {} }); await metaLaden(); toast("Alle bestätigt"); pruefenAnsicht(); });
  $("#pruef-mehr").onclick = pruefNachladen;
  pruefKarten(r.eintraege);
  pruefStand();
  scrollSetzen(y);
  if (y === 0 && SEITEN.stapel.length) hereinschieben();
}
function pruefKarten(eintraege) {
  const kats = S.meta.kategorien.filter((k) => !k.archiviert && !k.einnahme);
  const div = document.createElement("div");
  div.innerHTML = eintraege.map((e) => {
    const k = kat(e.kategorie_id);
    return `<div class="wisch wisch-karte" data-id="${e.id}"><button class="wisch-loeschen" tabindex="-1"><span>Löschen</span></button><div class="pruefkarte">
        <div class="oben"><div style="min-width:0"><div class="titel"><b>${esc(e.bezeichnung || e.haendler_roh)}</b></div>
          <div class="roh">${e.gleiche > 1 ? `<span class="marke gleich">${e.gleiche}×</span> ` : ""}${e.haendler_roh && e.haendler_roh !== e.bezeichnung ? esc(e.haendler_roh) + ", " : ""}${tagLabel(e.datum)} ${e.datum.slice(11, 16)}${e.ki_sicherheit != null ? `, ${Math.round(e.ki_sicherheit * 100)} % sicher` : ""}</div></div>
          <div class="wert zahl"><b>${geld(e.betrag, e.waehrung)}</b></div></div>
        <div class="chips">${k ? `<button class="chip vorschlag" data-k="${k.id}">✓ ${esc(k.icon)} ${esc(k.name)}</button>` : ""}
          ${kats.filter((x) => x.id !== k?.id).map((x) => `<button class="chip" data-k="${x.id}">${esc(x.icon)} ${esc(x.name)}</button>`).join("")}</div>
      </div></div>`;
  }).join("");
  const jeId = new Map(eintraege.map((e) => [e.id, e]));
  $$(".wisch-karte", div).forEach((w) => {
    const e = jeId.get(+w.dataset.id);
    const warGewischt = () => {
      if (!w.dataset.gewischt && !w.classList.contains("offen")) return false;
      wischSchliessen(w);
      return true;
    };
    $(".oben", w).onclick = () => { if (!warGewischt()) erfassen(e); };
    $$(".chip", w).forEach((b) => (b.onclick = async () => {
      if (warGewischt()) return;
      if (+b.dataset.k === e.kategorie_id) await api(`eintraege/${e.id}/bestaetigen`, { method: "POST" });
      else await api(`eintraege/${e.id}`, { method: "PUT", body: { kategorie_id: +b.dataset.k } });
      S.meta.kennzahlen.pruefen = Math.max(0, S.meta.kennzahlen.pruefen - 1);
      toast(`${e.bezeichnung || e.haendler_roh}: ${kat(+b.dataset.k)?.name}`);
      pruefErledigt(w);
    }));
  });
  wischenAktivieren(div);
  $("#pruef-liste").append(...div.childNodes);
}
// Karte bestätigt oder gelöscht: entfernen, Zähler („3×“, „300 von 1.800“) anpassen
function pruefErledigt(w) {
  const p = S.pruef, id = +w.dataset.id;
  const e = p?.eintraege.find((x) => x.id === id);
  if (!w.isConnected || !e) { w.remove(); return; } // Seite inzwischen neu gezeichnet oder verlassen
  w.remove();
  p.eintraege = p.eintraege.filter((x) => x !== e);
  p.anzahl = Math.max(0, p.anzahl - 1);
  if (e.gleiche > 1) p.eintraege.forEach((x) => {
    if (!x.gleiche || pruefName(x) !== pruefName(e)) return;
    x.gleiche--;
    const m = $(`#pruef-liste .wisch-karte[data-id="${x.id}"] .marke.gleich`);
    if (m) { if (x.gleiche > 1) m.textContent = `${x.gleiche}×`; else m.remove(); }
  });
  pruefStand();
  if (!p.eintraege.length && p.anzahl) pruefNachladen();
}
function pruefStand() {
  const { eintraege, anzahl } = S.pruef, z = (n) => n.toLocaleString("de-DE");
  $("#pruef-ende").hidden = eintraege.length >= anzahl;
  $("#pruef-stand").textContent = `${z(eintraege.length)} von ${z(anzahl)} angezeigt`;
  $("#pruef-mehr").textContent = `Weitere ${z(Math.min(PRUEF_SEITE, anzahl - eintraege.length))} laden`;
  if (!anzahl) $("#pruef-liste").innerHTML = '<div class="leer">Alles erledigt. Neue unsichere Umsätze erscheinen hier automatisch.</div>';
}
async function pruefNachladen() {
  const p = S.pruef, knopf = $("#pruef-mehr");
  if (!p || p.laedt) return;
  p.laedt = true;
  if (knopf) knopf.disabled = true;
  try {
    // Erledigte Karten fehlen auch auf dem Server, darum zählt der Versatz nur die noch sichtbaren. Hat sich die
    // Reihenfolge verschoben und die Seite bringt nichts Neues, einmal von vorn nach übersprungenen suchen.
    let offset = p.eintraege.length, vonVorn = offset === 0, neu = [], r;
    for (;;) {
      r = await api(pruefUrl(p.sort, PRUEF_SEITE, offset));
      const da = new Set(p.eintraege.map((e) => e.id));
      neu = r.eintraege.filter((e) => !da.has(e.id));
      if (neu.length) break;
      offset += r.eintraege.length;
      if (r.eintraege.length && offset < r.anzahl) continue;
      if (vonVorn) break;
      vonVorn = true; offset = 0;
    }
    if (S.pruef !== p || !$("#pruef-liste")) return; // inzwischen neu gezeichnet oder verlassen
    p.eintraege.push(...neu);
    p.anzahl = neu.length ? r.anzahl : p.eintraege.length;
    pruefKarten(neu);
    pruefStand();
  } catch (err) { toast(err.message); }
  finally { p.laedt = false; if (knopf) knopf.disabled = false; }
}

// ---------------------------------------------------------------- Erfassen / Bearbeiten
function erfassen(e = null) {
  if (!S.meta) { toast("Zum Erfassen braucht die App einmal eine Verbindung (Kategorien und Konten fehlen noch)"); return; }
  const neu = !e;
  const jetzt = new Date();
  const d = e ? { ...e } : {
    datum: `${isoTag(jetzt)}T${pad(jetzt.getHours())}:${pad(jetzt.getMinutes())}`, betrag: "", waehrung: S.letzteWaehrung,
    kategorie_id: null, bezeichnung: "", notiz: "", konto_id: barKonto()?.id,
  };
  const erstattung = d.betrag !== "" && d.betrag < 0;
  const istEinnahmeKat = (id) => !!kat(id)?.einnahme;
  const modusStart = istEinnahmeKat(d.kategorie_id) ? "einnahme" : erstattung ? "ein" : "aus";
  const kats = S.meta.kategorien.filter((k) => !k.archiviert || k.id === d.kategorie_id);
  // Vorhandener Eintrag: nur seine Kategorie zeigen, die übrigen erst auf Tipp. Offen bleibt die Auswahl, wenn sie noch zu prüfen ist
  const katZu = !neu && !!kat(d.kategorie_id) && !e.pruefen;
  const aufgeteilt = e && e.betrag_original != null && Math.abs(e.betrag_original - e.betrag) > 0.004
    ? `Aufgeteilt aus <b>${geld(e.betrag_original, e.waehrung)}</b> (ursprünglicher Betrag)` : "";
  const herkunft = e && e.quelle === "manuell" && aufgeteilt ? `<div class="herkunft">${aufgeteilt}</div>`
    : e && e.quelle !== "manuell" ? `<div class="herkunft">
      ${e.quelle === "tr" ? "Automatisch von Trade Republic" : e.quelle === "next" ? "Aus Next übernommen" : e.quelle === "bank" ? `${(e.quelle_ref || "").startsWith("datei") ? "Aus Datei übernommen" : "Automatisch von der Bank"}` : esc(e.quelle)}
      ${aufgeteilt ? `<br>${aufgeteilt}` : ""}
      ${e.haendler_roh ? `<br>Händler laut Bank: <b>${esc(e.haendler_roh)}</b>` : ""}
      ${e.kategorisiert_durch ? `<br>Kategorie per ${{ ki: "KI", regel: "gelernter Regel", verlauf: "Verlauf", nutzer: "Hand", next: "Next" }[e.kategorisiert_durch] || e.kategorisiert_durch}${e.ki_sicherheit != null && e.kategorisiert_durch !== "nutzer" ? ` (${Math.round(e.ki_sicherheit * 100)} % sicher)` : ""}` : ""}
    </div>${["tr", "bank"].includes(e.quelle) && e.haendler_roh && e.betrag > 0 ? '<button type="button" class="textknopf" id="ist-umbuchung" style="font-size:14px;margin:0 4px 10px;text-align:left">Ist eine Umbuchung …</button>' : ""}` : "";
  sheetOeffnen(`<div class="griff"></div>
    <div class="sheet-kopf"><button data-zu>Abbrechen</button><h3 id="erf-titel">${neu ? (modusStart === "einnahme" ? "Neue Einnahme" : "Neue Ausgabe") : "Eintrag"}</h3><button class="fett" id="speichern">Sichern</button></div>
    ${neu ? `<div class="erf-knoepfe"><button class="beleg-knopf" id="beleg"><span aria-hidden="true">📷</span>Kassenbon</button><button class="beleg-knopf" id="sprechen" type="button"><span aria-hidden="true">🎤</span><span id="sprechen-text">Sprechen</span></button></div><input type="file" id="beleg-datei" accept="image/*" hidden><div id="beleg-info"></div>` : ""}
    <div class="betragseingabe"><span class="bt-feld"><input id="betrag" inputmode="decimal" placeholder="0,00" autocomplete="off" value="${d.betrag === "" ? "" : esc(Math.abs(d.betrag).toFixed(2).replace(".", ","))}" aria-label="Betrag"></span>
      <select id="waehrung" aria-label="Währung">${S.meta.waehrungen.map((w) => `<option ${w === d.waehrung ? "selected" : ""}>${w}</option>`).join("")}</select></div>
    <div class="umrechnung" id="umrechnung"></div>
    <div class="vorzeichen"><div class="segment" style="width:330px;max-width:100%"><button data-v="aus" class="${modusStart === "aus" ? "aktiv" : ""}">Ausgabe</button><button data-v="ein" class="${modusStart === "ein" ? "aktiv" : ""}">Erstattung</button><button data-v="einnahme" class="${modusStart === "einnahme" ? "aktiv" : ""}">Einnahme</button></div></div>
    <label class="feld"><span>Bezeichnung</span><input id="bezeichnung" type="text" inputmode="text" autocomplete="off" value="${esc(d.bezeichnung)}" placeholder="${neu ? "z. B. Glühwein 12 – Betrag wird erkannt" : "z. B. Bäcker, Tanken, Geschenk"}" ${neu ? 'enterkeyhint="done"' : ""}></label>
    <div id="schnell-info" class="schnell-info" hidden></div>
    <div id="vorschlaege"></div>
    ${neu ? "" : '<div class="mehr-liste kat-wahl"><button type="button" id="kat-zeile" aria-controls="katgitter"></button></div>'}
    <div class="katgitter" id="katgitter" ${katZu ? "hidden" : ""}>${kats.map((k) => `<button data-k="${k.id}" style="--kf:${esc(k.farbe)}" ${k.einnahme ? 'data-einnahme="1"' : ""} class="${k.id === d.kategorie_id ? "aktiv" : ""}" ${!!k.einnahme !== (modusStart === "einnahme") ? "hidden" : ""}><span>${esc(k.icon)}</span>${esc(k.name)}</button>`).join("")}<button class="kat-neu" id="kat-neu" type="button"><span>＋</span>Neue Kategorie</button></div>
    <div class="kat-neu-form" id="kat-neu-form" hidden>
      <div class="zwei" style="grid-template-columns:64px 1fr"><label class="feld"><span>Symbol</span><input id="kn-icon" value="🏷️" style="text-align:center;font-size:21px" autocomplete="off"></label>
        <label class="feld"><span>Name</span><input id="kn-name" autocomplete="off" placeholder="z. B. Baumarkt"></label></div>
      <div class="knopfreihe"><button class="knopf zweit" id="kn-ab" type="button">Abbrechen</button><button class="knopf" id="kn-ok" type="button">Anlegen</button></div>
    </div>
    <div class="gruppe">
    <div class="zwei"><label class="feld"><span>Datum<i class="nur-klassisch"> und Uhrzeit</i></span><input id="datum" type="datetime-local" value="${esc(d.datum.slice(0, 16))}"></label>
      <label class="feld"><span>Konto</span><select id="konto">${kontoOptionen(S.meta.konten.filter((k) => !k.archiviert || k.id === d.konto_id), d.konto_id)}</select></label></div>
    <label class="feld" id="fix-feld" ${modusStart === "einnahme" ? "hidden" : ""}><span>Zählt als</span><select id="fix">${FIX_ARTEN.map(([w, t]) => `<option value="${w}" ${w === String(e?.fix ?? "") ? "selected" : ""}>${t}</option>`).join("")}</select></label>
    <label class="feld"><span>Notiz</span><input id="notiz" value="${esc(d.notiz || "")}" placeholder="optional"></label>
    ${checkZeile("offen", !!(e && e.offen), "<b>Noch offen</b> – Betrag kann sich noch ändern oder der Eintrag entfällt evtl.")}
    <label class="feld"><span>Mein Anteil<i class="nur-klassisch"> (leer = voller Betrag)</i></span><input id="anteil" autocomplete="off" value="${esc(e ? anteilText(e) : "")}" placeholder="z. B. 1/6, 50 % oder 2,67"></label>
    </div>
    <div class="anteil-info" id="anteil-info"></div>
    ${!neu && e.betrag > 0 && (e.haendler_roh || e.bezeichnung) ? `<div class="ha-anteil">
      ${e.anteil_info ? `<p class="leise" style="font-size:12.5px;margin:-2px 4px 6px">🏠 Aus Home Assistant: ${esc(haAnteilText(e.anteil_info))}</p>` : ""}
      <button class="textknopf" id="ha-anteil-auf" type="button" style="font-size:14px;margin:0 4px 10px">🏠 Anteil aus Home Assistant …</button>
      <div id="ha-anteil" hidden></div></div>` : ""}
    <div id="pp-block" hidden>
      <div class="knopfreihe" style="margin-top:4px"><button class="knopf zweit" id="pp-anfordern" type="button"></button></div>
      <label class="feld" id="pp-einrichten" hidden><span>Dein PayPal.me-Name (paypal.me/<b>NAME</b>)</span><input id="pp-name" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="z. B. MaxMuster" value="${esc(S.meta.einstellungen.paypal_me || "")}"></label>
      <p class="leise" style="font-size:12.5px;margin:2px 4px 8px">Schickt einen PayPal.me-Link mit dem Betrag, z. B. per WhatsApp. ${S.meta.einstellungen.paypal_me ? `Name: ${esc(S.meta.einstellungen.paypal_me)} · <a href="#" id="pp-aendern">ändern</a>` : ""}</p>
    </div>
    ${(e && (e.haendler_roh || e.bezeichnung)) || neu ? `<div id="anteil-optionen">${checkZeile("anteil-regel", false, `<span id="anteil-regel-text"></span>`)}
      <div style="margin-left:28px">${checkZeile("anteil-alle", false, "Auch frühere Einträge umstellen")}</div></div>` : ""}
    <label class="feld" id="kurs-feld" hidden><span>Kurs (EUR je 1 Einheit, leer = automatisch)</span><input id="kurs" inputmode="decimal" value="${e?.kurs && e.waehrung !== "EUR" ? String(e.kurs).replace(".", ",") : ""}"></label>
    ${herkunft}
    ${!neu && e.haendler_roh && !e.mehrdeutig ? `${checkZeile("regel", false, "<b>Künftig genauso einordnen</b> – …")}` : ""}
    ${!neu && e.mehrdeutig ? `<p class="leise" style="font-size:13px;margin:8px 4px">„${esc(e.haendler_roh)}“ gilt als mehrdeutig (z. B. PayPal) und landet immer in „Prüfen“; dafür wird keine Zuordnung gelernt.</p>` : ""}
    ${!neu ? `<div class="knopfreihe"><button class="knopf zweit" id="aufteilen">Aufteilen</button><button class="knopf gefahr" id="loeschen">Löschen</button></div>` : ""}`);

  let katId = d.kategorie_id;
  let vorzeichen = erstattung ? -1 : 1;
  kontoFeld($("#konto"));
  const betragFeld = $("#betrag");
  if (neu) setTimeout(() => betragFeld.focus(), 280);
  const katAuf = (auf) => {
    $("#katgitter").hidden = !auf;
    if (!auf) $("#kat-neu-form").hidden = true;
    katZeile();
  };
  const katZeile = () => {
    const z = $("#kat-zeile"), k = kat(katId), auf = !$("#katgitter").hidden;
    if (!z) return;
    z.innerHTML = `<span class="ic" style="${icFarbe(k?.farbe || "#9AA3AE")}">${esc(k?.icon || "？")}</span><span style="min-width:0">${esc(k?.name || "Kategorie wählen")}</span><span class="rechts">${auf ? "Fertig" : "Ändern"}</span>`;
    z.setAttribute("aria-expanded", auf);
  };
  if (!neu) { katZeile(); $("#kat-zeile").onclick = () => katAuf($("#katgitter").hidden); }
  const katWaehlen = (b) => {
    katId = +b.dataset.k;
    $$("#katgitter button").forEach((x) => x.classList.toggle("aktiv", x === b));
    if (!neu) katAuf(false);
  };
  let katManuell = !neu; // von Hand gewählte Kategorie überschreibt die Schnelleingabe nie
  let schnellInfoNeu = null; // wird unten von der Schnelleingabe gesetzt
  $$("#katgitter button[data-k]").forEach((b) => (b.onclick = () => { katManuell = true; katWaehlen(b); if (typeof schnellInfoNeu === "function") schnellInfoNeu(); }));
  sortierbar($("#katgitter"), "button[data-k]", reihenfolgeSichern);
  // Neue Kategorie direkt hier anlegen, ohne die Erfassung zu verlassen
  const knForm = $("#kat-neu-form");
  $("#kat-neu").onclick = () => {
    knForm.hidden = !knForm.hidden;
    if (!knForm.hidden) { setTimeout(() => $("#kn-name").focus(), 50); }
  };
  $("#kn-ab").onclick = () => (knForm.hidden = true);
  $("#kn-ok").onclick = async () => {
    const name = $("#kn-name").value.trim();
    if (!name) { toast("Bitte einen Namen eingeben"); return; }
    const belegt = new Set(S.meta.kategorien.map((k) => k.farbe));
    const farbe = FARBEN.find((f) => !belegt.has(f)) || FARBEN[S.meta.kategorien.length % FARBEN.length];
    $("#kn-ok").disabled = true;
    try {
      const k = await api("kategorien", { method: "POST", body: { name, icon: $("#kn-icon").value.trim() || "🏷️", farbe, einnahme: modus === "einnahme" ? 1 : 0 } });
      try { await metaLaden(); } catch (_) { S.meta.kategorien.push({ ...k, anzahl: 0 }); }
      const b = document.createElement("button");
      b.dataset.k = k.id; b.innerHTML = `<span>${esc(k.icon)}</span>${esc(k.name)}`; b.style.setProperty("--kf", k.farbe);
      if (k.einnahme) b.dataset.einnahme = "1";
      b.onclick = () => katWaehlen(b);
      $("#kat-neu").before(b); katWaehlen(b);
      knForm.hidden = true; $("#kn-icon").value = "🏷️";
      toast(`Kategorie „${k.name}“ angelegt`);
    } catch (err) {
      toast(err.offline ? "Neue Kategorien gehen nur mit Verbindung" : err.message);
    } finally { $("#kn-ok").disabled = false; }
  };
  // Ausgabe / Erstattung / Einnahme: Einnahmen haben eigene Kategorien (Gehalt, Kindergeld …)
  let modus = modusStart;
  $$(".vorzeichen button").forEach((b) => (b.onclick = () => {
    modus = b.dataset.v;
    vorzeichen = modus === "aus" ? 1 : -1;
    $$(".vorzeichen button").forEach((x) => x.classList.toggle("aktiv", x === b));
    const einnahme = modus === "einnahme";
    $$("#katgitter button[data-k]").forEach((x) => (x.hidden = !!x.dataset.einnahme !== einnahme));
    $("#fix-feld").hidden = einnahme;
    if (neu) $("#erf-titel").textContent = einnahme ? "Neue Einnahme" : modus === "ein" ? "Neue Erstattung" : "Neue Ausgabe";
    if (katId && istEinnahmeKat(katId) !== einnahme) {
      katId = null;
      $$("#katgitter button").forEach((x) => x.classList.remove("aktiv"));
    }
    if (einnahme) {
      const sichtbar = $$("#katgitter button[data-einnahme]");
      if (!katId && sichtbar.length === 1) katWaehlen(sichtbar[0]);
    }
    if (!neu) { if (katId) katZeile(); else katAuf(true); }
  }));
  const umrechnungZeigen = async () => {
    const w = $("#waehrung").value, b = zahlLesen(betragFeld.value);
    $("#kurs-feld").hidden = w === "EUR";
    if (w === "EUR" || !b) { $("#umrechnung").textContent = ""; return; }
    const manuell = zahlLesen($("#kurs").value);
    let k = manuell;
    if (!k) { try { k = (await api("kurs?" + qs({ waehrung_code: w, datum: $("#datum").value.slice(0, 10) }))).kurs; } catch (_) { k = null; } }
    $("#umrechnung").textContent = k ? `≈ ${geld(b * k)} (1 ${w} = ${k.toLocaleString("de-DE", { maximumFractionDigits: 4 })} €)` : "Kurs wird nachgeladen, sobald verfügbar";
  };
  ["input", "change"].forEach((ev) => { betragFeld.addEventListener(ev, umrechnungZeigen); $("#waehrung").addEventListener(ev, umrechnungZeigen); $("#kurs").addEventListener(ev, umrechnungZeigen); });
  umrechnungZeigen();

  const katSetzen = (id) => { katId = id; $$("#katgitter button").forEach((y) => y.classList.toggle("aktiv", +y.dataset.k === katId)); };
  const belegUebernehmen = (r, vorschau) => {
    const info = $("#beleg-info");
    if (!r.lesbar) { info.innerHTML = `<div class="hinweis"><span>${esc(r.hinweis)}</span></div>`; return; }
    if (r.betrag != null) {
      betragFeld.value = Math.abs(r.betrag).toFixed(2).replace(".", ",");
      vorzeichen = r.betrag < 0 ? -1 : 1;
      $$(".vorzeichen button").forEach((x) => x.classList.toggle("aktiv", (x.dataset.v === "ein") === (vorzeichen < 0)));
    }
    $("#waehrung").value = r.waehrung;
    if (r.datum) $("#datum").value = `${r.datum}T${r.uhrzeit || "12:00"}`;
    if (r.bezeichnung) $("#bezeichnung").value = r.bezeichnung;
    if (r.kategorie_id && kat(r.kategorie_id)) katSetzen(r.kategorie_id);
    if (r.konto_id && $(`#konto option[value="${r.konto_id}"]`)) { $("#konto").value = r.konto_id; $("#konto").dispatchEvent(new Event("change")); }
    umrechnungZeigen();
    const teile = [
      r.haendler ? `<b>${esc(r.haendler)}</b>` : "",
      r.betrag != null ? geld(r.betrag, r.waehrung) : '<span style="color:var(--pruefen)">Summe nicht erkannt</span>',
      r.datum ? ausIso(r.datum).toLocaleDateString("de-DE") + (r.uhrzeit ? `, ${r.uhrzeit}` : "") : '<span style="color:var(--pruefen)">Datum nicht erkannt</span>',
      { bar: "bar", karte: "Karte" }[r.zahlungsart] || "",
    ].filter(Boolean);
    const herkunftKat = r.kategorisiert_durch
      ? `Kategorie ${{ regel: "aus gelernter Zuordnung", verlauf: "aus deinem Verlauf", ki: "von der KI" }[r.kategorisiert_durch]}${r.sicherheit != null && r.kategorisiert_durch !== "regel" ? ` (${Math.round(r.sicherheit * 100)} % sicher)` : ""}`
      : "Kategorie bitte selbst wählen";
    let html = `<div class="beleg-ergebnis"><img src="${vorschau}" alt="Kassenbon"><div>${teile.join(" · ")}<br><span class="leise">${esc(herkunftKat)}. Bitte kurz prüfen.</span>${r.hinweis ? `<br><span style="color:var(--pruefen)">${esc(r.hinweis)}</span>` : ""}</div></div>`;
    if (r.duplikate.length) {
      html += `<div class="hinweis beleg-dup"><div style="flex:1;min-width:0"><b>Schon erfasst?</b> Gleicher Betrag in ±2 Tagen:
        ${r.duplikate.map((x) => `<div class="beleg-dup-zeile"><span>${esc(x.bezeichnung || x.haendler_roh || "")} · ${ausIso(x.datum).toLocaleDateString("de-DE")} · ${esc(QUELLEN[x.quelle] || x.quelle)}</span><button class="knopf zweit klein" data-dup="${x.id}">Öffnen</button></div>`).join("")}</div></div>`;
    } else if (r.zahlungsart === "karte" && (S.meta.tr.eingerichtet || S.meta.banken.anzahl)) {
      html += `<p class="leise beleg-tipp">Mit Karte bezahlt: Zahlungen über Trade Republic oder eine verbundene Bank kommen ohnehin automatisch. Sicherst du den Bon trotzdem, legt das Add-on den automatischen Umsatz später zur Prüfung vor, statt doppelt zu zählen.</p>`;
    }
    if (r.positionen.length) {
      html += `<details class="erweitert"><summary>${r.positionen.length} ${r.positionen.length === 1 ? "Position" : "Positionen"} erkannt</summary>
        <ul class="beleg-pos">${r.positionen.map((x) => `<li><span>${esc(x.text)}</span><span>${x.betrag != null ? geld(x.betrag, r.waehrung) : ""}</span></li>`).join("")}</ul>
        <button class="knopf zweit klein" id="pos-notiz">In die Notiz übernehmen</button></details>`;
    }
    info.innerHTML = html;
    $$("[data-dup]", info).forEach((b) => (b.onclick = () => { const x = r.duplikate.find((y) => y.id === +b.dataset.dup); sheetSchliessen(); erfassen(x); }));
    $("#pos-notiz")?.addEventListener("click", () => {
      $("#notiz").value = r.positionen.map((x) => x.text + (x.betrag != null ? " " + x.betrag.toFixed(2).replace(".", ",") : "")).join(", ").slice(0, 500);
      toast("Positionen in die Notiz übernommen");
    });
  };
  if (neu) {
    $("#beleg").onclick = () => {
      if (!S.meta.ki.aktiv && !S.offline) { toast("Zum Einlesen von Kassenbons wird die KI gebraucht (API-Key in den Add-on-Optionen)"); return; }
      betragFeld.blur();
      $("#beleg-datei").click();
    };
    $("#beleg-datei").onchange = async (ev) => {
      const datei = ev.target.files?.[0];
      ev.target.value = "";
      if (!datei) return;
      const vorschau = URL.createObjectURL(datei);
      $("#beleg-info").innerHTML = `<div class="beleg-ergebnis"><img src="${vorschau}" alt=""><div><b>Lese Kassenbon …</b><br><span class="leise">Dauert ein paar Sekunden.</span></div><span class="kreisel" aria-hidden="true"></span></div>`;
      $("#beleg").disabled = true;
      let bild = null;
      try {
        bild = await bildVerkleinern(datei);
        const r = await api("beleg", { method: "POST", body: { bild }, zeitlimit: S.offline ? 4000 : 90000 });
        if ($("#beleg-info")) belegUebernehmen(r, vorschau);
      } catch (err) {
        if (err.offline && bild) {
          try {
            inWarteschlange({ art: "beleg", ref: neueRef(), bild, datum: $("#datum").value, konto_id: +$("#konto").value });
            sheetSchliessen();
            toast("Offline: Foto gespeichert. Es wird eingelesen und unter „Prüfen“ angelegt, sobald Verbindung besteht");
            wartendeAktualisieren();
            return;
          } catch (e2) { err = e2; }
        }
        if ($("#beleg-info")) $("#beleg-info").innerHTML = `<div class="hinweis"><span>${esc(err.message)}</span></div>`;
      } finally {
        if ($("#beleg")) $("#beleg").disabled = false;
      }
    };
  }

  // Schnelleingabe (nur bei neuen Einträgen): „Glühwein 12“ → Bezeichnung „Glühwein“, Betrag 12,00 €,
  // Kategorie aus eigenen Einträgen mit diesem Namen, sonst Regel/Verlauf/KI.
  // Die zuletzt getippte Zahl gilt: Eine neue oder geänderte Zahl in der Bezeichnung setzt den Betrag, auch über
  // einen vorher getippten. Ändert man danach den Betrag von Hand, bleibt er, solange die Zahl im Namen gleich bleibt.
  let schnellZahl = null, autoBetrag = null, katSuche = null, kTimer, schnellName = null, schnellQuelle = null, schreibweise = null;
  const katCache = new Map();
  const quelleText = { verlauf: "aus deinen Einträgen", regel: "gelernte Zuordnung", ki: "per KI", begriffe: "per Begriff" };
  const nameOhneZahl = (v) => (schnellLesen(v)?.name ?? String(v || "").trim()).toLowerCase();
  // Info-Zeile zeigt immer den tatsächlichen Stand (Feld Betrag, gewählte Kategorie)
  const schnellInfo = (laedt = false) => {
    const el = $("#schnell-info");
    if (!el) return;
    el.hidden = !schnellName;
    if (!schnellName) return;
    const b = zahlLesen(betragFeld.value), k = katId ? kat(katId) : null;
    el.innerHTML = `📝 <b>${esc(schnellName)}</b>${b ? ` · <span class="zahl">${geld(b, $("#waehrung").value)}</span>` : ""}`
      + (k ? ` · ${esc(k.icon)} ${esc(k.name)} <span class="leise">(${katManuell ? "gewählt" : quelleText[schnellQuelle] || "gewählt"})</span>`
        : laedt ? ' · <span class="leise">Kategorie wird gesucht …</span>' : ' · <span class="leise">Kategorie bitte unten wählen</span>');
  };
  const katSuchen = (p) => {
    const schluessel = `${modus === "einnahme" ? 1 : 0}|${p.name.toLowerCase()}`;
    if (!katCache.has(schluessel)) {
      katCache.set(schluessel, api("schnellerfassung?" + qs({ name: p.name, betrag: p.betrag, einnahme: modus === "einnahme" ? 1 : 0 }))
        .catch(() => { katCache.delete(schluessel); return { kategorie_id: null }; }));
    }
    return katCache.get(schluessel);
  };
  const betragSetzen = (wert) => {
    autoBetrag = betragFeld.value = wert.toFixed(2).replace(".", ",");
    umrechnungZeigen(); anteilZeigen();
  };
  const schnellAnwenden = (wert) => {
    const p = neu ? schnellLesen(wert) : null;
    if (p) {
      if (p.zahl !== schnellZahl || !betragFeld.value) betragSetzen(p.betrag);
      schnellZahl = p.zahl;
    } else if (schnellZahl !== null) {
      // Zahl wieder gelöscht: selbst gesetzten Betrag zurücknehmen, einen von Hand geänderten behalten
      if (betragFeld.value === autoBetrag) { betragFeld.value = ""; umrechnungZeigen(); anteilZeigen(); }
      schnellZahl = autoBetrag = null;
    }
    clearTimeout(kTimer);
    if (!p) {
      // Zahl weg oder anderer Name: Schnelleingabe ist nicht mehr aktiv
      schnellName = null; katSuche = null;
      schnellInfo();
      return null;
    }
    schnellName = p.name;
    schnellInfo(!katManuell);
    if (!katManuell) {
      katSuche = new Promise((fertig) => {
        kTimer = setTimeout(async () => {
          const r = await katSuchen(p);
          const feld = $("#bezeichnung");
          // auch nach „Fertig“ (Zahl schon aus dem Namen genommen) übernehmen, solange der Name passt
          if (feld && !katManuell && nameOhneZahl(feld.value) === p.name.toLowerCase()) {
            const b = r.kategorie_id && $(`#katgitter button[data-k="${r.kategorie_id}"]:not([hidden])`);
            if (b) { katWaehlen(b); schnellQuelle = r.quelle; }
            // Schreibweise aus den eigenen Einträgen übernehmen („katzenfutter“ → „Katzenfutter“)
            if (r.bezeichnung && r.bezeichnung.toLowerCase() === p.name.toLowerCase()) {
              schreibweise = r.bezeichnung;
              if (document.activeElement !== feld && feld.value.trim().toLowerCase() === r.bezeichnung.toLowerCase()) feld.value = schnellName = r.bezeichnung;
            }
            schnellInfo();
          }
          fertig();
        }, 350);
      });
    }
    return p;
  };
  // Beim Verlassen des Feldes (oder „Fertig“) die Zahl aus der Bezeichnung nehmen
  const schnellAbschliessen = () => {
    const feld = $("#bezeichnung");
    const p = neu && feld ? schnellLesen(feld.value) : null;
    if (!p) return;
    if (!betragFeld.value) betragSetzen(p.betrag);
    feld.value = schnellName = schreibweise && schreibweise.toLowerCase() === p.name.toLowerCase() ? schreibweise : p.name;
    schnellZahl = autoBetrag = null; // eine später getippte Zahl gilt wieder als neu
    schnellInfo(!!katSuche && !katId && !katManuell);
  };
  schnellInfoNeu = () => schnellInfo();
  if (neu) {
    sprachePruefen();
    $("#sprechen").onclick = () => spracheingabe((text) => {
      const feld = $("#bezeichnung");
      feld.value = gesprochenLesen(text, true);
      feld.dispatchEvent(new Event("input", { bubbles: true }));
      schnellAbschliessen();
      if (!schnellName) toast(`Verstanden: „${text}“ – Betrag bitte ergänzen`);
    });
    $("#bezeichnung").setAttribute("autocapitalize", "sentences");
    $("#bezeichnung").addEventListener("blur", schnellAbschliessen);
    $("#bezeichnung").addEventListener("keydown", (ev) => { if (ev.key === "Enter") { ev.preventDefault(); ev.target.blur(); } });
    betragFeld.addEventListener("input", () => schnellInfo());
    $("#waehrung").addEventListener("change", () => schnellInfo());
  }

  let vTimer;
  $("#bezeichnung").oninput = (ev) => {
    clearTimeout(vTimer);
    const p = schnellAnwenden(ev.target.value);
    const q = p ? p.name : ev.target.value.trim();
    if (!q) { $("#vorschlaege").innerHTML = ""; return; }
    vTimer = setTimeout(() => {
      const passtNoch = () => { const jetzt = $("#bezeichnung")?.value.trim(); return jetzt === q || schnellLesen(jetzt || "")?.name === q; };
      vorschlaegeZeigen($("#vorschlaege"), q, passtNoch, (x) => {
        const p = neu ? schnellLesen($("#bezeichnung").value) : null;
        if (p && p.zahl !== schnellZahl) betragSetzen(p.betrag);
        schnellZahl = autoBetrag = null; clearTimeout(kTimer); katSuche = null; schnellName = null; schnellInfo();
        $("#bezeichnung").value = x.bezeichnung;
        katManuell = true; katSetzen(x.kategorie_id); katZeile();
        if (!betragFeld.value && x.letzter_betrag) betragFeld.value = Math.abs(x.letzter_betrag).toFixed(2).replace(".", ",");
        umrechnungZeigen();
      });
    }, 180);
  };

  let anteilStart = $("#anteil").value;
  const anteilZeigen = () => {
    const t = $("#anteil").value.trim(), b = zahlLesen(betragFeld.value);
    const regel = $("#anteil-optionen");
    const name = (e && (e.bezeichnung || e.haendler_roh)) || $("#bezeichnung").value.trim();
    if (regel) {
      regel.style.display = (!t && !anteilStart) || (e?.anteil_info && t === anteilStart) ? "none" : ""; // HA-Anteil hat eigene Regel
      $("#anteil-regel-text").textContent = t
        ? `Ab jetzt für alle Einträge von „${name || "diesem Händler"}“ übernehmen`
        : `Regel für „${name || "diesem Händler"}“ entfernen`;
      $("#anteil-alle").closest(".check-zeile").parentElement.style.display = $("#anteil-regel").checked ? "" : "none";
      $("#anteil-alle").nextElementSibling.textContent = t ? "Auch frühere Einträge umstellen" : "Auch bisherige Einträge wieder voll zählen";
    }
    let info = "", pp = null;
    const m = t.replace(/\s|€/g, "").replace(",", ".");
    if (t && b) {
      let wert = null;
      const bruch = m.match(/^(\d+)\/(\d+)$/), proz = m.match(/^(\d+(?:\.\d+)?)%$/);
      if (bruch && +bruch[2] > 0) wert = Math.abs(b) * Math.min(1, bruch[1] / bruch[2]);
      else if (proz) wert = Math.abs(b) * Math.min(100, +proz[1]) / 100;
      else if (!isNaN(+m) && +m > 0) wert = Math.min(Math.abs(b), +m);
      info = wert == null ? "Als Bruch (1/6), Prozent (50 %) oder Betrag (2,67) angeben" : `Für dich zählen ${geld(wert, $("#waehrung").value)} von ${geld(Math.abs(b), $("#waehrung").value)}.`;
      // PayPal-Anforderung: bei 1/n schuldet jede andere Person so viel wie dein Anteil, sonst der Rest
      if (wert != null && wert < Math.abs(b) - 0.004) {
        const eigen = Math.round(wert * 100) / 100;
        const jePerson = bruch && +bruch[1] === 1 && +bruch[2] >= 2;
        pp = { betrag: jePerson ? eigen : Math.round((Math.abs(b) - eigen) * 100) / 100, jePerson: jePerson && +bruch[2] > 2 };
      }
    }
    $("#anteil-info").textContent = info;
    if (e?.anteil_info && t === anteilStart) pp = null; // Anteil aus HA (z. B. Wallbox) – keine PayPal-Anforderung
    $("#pp-block").hidden = !pp;
    if (pp) {
      S.ppAnforderung = pp;
      $("#pp-anfordern").textContent = `${pp.jePerson ? "Je Person " : ""}${geld(pp.betrag, $("#waehrung").value)} per PayPal anfordern`;
    }
  };
  $("#anteil").addEventListener("input", anteilZeigen);
  $("#pp-aendern")?.addEventListener("click", (ev) => { ev.preventDefault(); $("#pp-einrichten").hidden = false; $("#pp-name").focus(); });
  $("#pp-anfordern").onclick = () => paypalAnfordern(S.ppAnforderung, $("#bezeichnung").value.trim(), $("#waehrung").value);
  $("#anteil-regel")?.addEventListener("change", () => { if (!$("#anteil-regel").checked) $("#anteil-alle").checked = false; anteilZeigen(); });
  $("#anteil-alle")?.addEventListener("change", (ev) => { // ändert Auswertungen vergangener Monate: nie aus Versehen
    const t = $("#anteil").value.trim(), name = (e && (e.bezeichnung || e.haendler_roh)) || $("#bezeichnung").value.trim();
    if (ev.target.checked && t && !confirm(`Wirklich auch alle früheren Einträge von „${name}“ auf ${t} umstellen?\n\nAuswertungen vergangener Monate ändern sich dadurch. Aus Next übernommene Einträge bleiben unverändert.`)) ev.target.checked = false;
  });
  betragFeld.addEventListener("input", anteilZeigen);
  $("#bezeichnung").addEventListener("input", anteilZeigen);
  anteilZeigen();
  $("#ha-anteil-auf")?.addEventListener("click", () => haAnteilOeffnen(e, (neu) => {
    Object.assign(e, neu);
    $("#anteil").value = anteilStart = neu.anteil == null ? "" : anteilText(neu);
    const p = $(".ha-anteil p"); if (p) p.remove();
    if (neu.anteil_info) $("#ha-anteil-auf").insertAdjacentHTML("beforebegin", `<p class="leise" style="font-size:12.5px;margin:-2px 4px 6px">🏠 Aus Home Assistant: ${esc(haAnteilText(neu.anteil_info))}</p>`);
    anteilZeigen();
  }));

  // „Künftig genauso einordnen“: an = es gibt eine Regel (steht darunter), aus = keine. Von selbst an geht er, wenn du
  // Kategorie oder Name änderst oder einen Eintrag aus „Zu prüfen“ sicherst – die Regel entsteht dann beim Sichern
  let regelStand = null, regelBeruehrt = false;
  const regelZeigen = () => {
    const box = $("#regel");
    if (!box) return;
    const r = regelStand?.regel, name = $("#bezeichnung").value.trim();
    const geaendert = katId !== e.kategorie_id || name !== (e.bezeichnung || ""), passt = r?.kategorie_id === katId;
    if (!regelBeruehrt) box.checked = !regelStand?.aus && (e.regel_von_hand ? !!r && passt : geaendert || (r ? passt : !!e.pruefen && !!regelStand));
    const h = `„${esc(e.haendler_roh)}“`, regel = (kid, bez) => `${h} → ${esc(`${kat(kid)?.icon || ""} ${kat(kid)?.name || "?"}`.trim())}${bez ? `, „${esc(bez)}“` : ""}`;
    let text;
    if (box.checked) text = passt && !geaendert ? `Regel: ${regel(r.kategorie_id, r.bezeichnung)}` : `${r ? "Regel wird beim Sichern geändert" : "Neue Regel beim Sichern"}: ${regel(katId, name)}`;
    else if (!regelStand) text = `Regel für ${h}: ${S.offline ? "ohne Verbindung nicht bekannt" : "wird geladen …"}`;
    else if (r && !passt) text = `Gilt nur für diesen Eintrag. Regel bleibt: ${regel(r.kategorie_id, r.bezeichnung)}`;
    else text = r ? `Regel wird beim Sichern gelöscht: ${regel(r.kategorie_id, r.bezeichnung)}` : `Keine Regel für ${h}${regelStand.aus ? " (von dir abgeschaltet)" : ""}`;
    box.nextElementSibling.innerHTML = checkText(`<b>Künftig genauso einordnen</b> – ${text}`);
  };
  if ($("#regel")) {
    const box0 = $("#regel");
    $("#regel").addEventListener("change", () => { regelBeruehrt = true; regelZeigen(); });
    $("#bezeichnung").addEventListener("input", regelZeigen);
    [$("#katgitter"), $("#vorschlaege")].forEach((x) => x?.addEventListener("click", () => setTimeout(regelZeigen))); // Kategorie oder Vorschlag gewählt
    regelZeigen();
    api(`eintraege/${e.id}/regel`).then((r) => { regelStand = r; if (box0.isConnected) regelZeigen(); }).catch(() => {});
  }

  $("#speichern").onclick = async () => {
    const knopf = $("#speichern");
    if (knopf.disabled) return;
    if (neu) {
      const ausSchnell = schnellLesen($("#bezeichnung").value);
      if (ausSchnell && !schnellName) schnellAnwenden($("#bezeichnung").value); // z. B. eingefügt ohne Tippen
      if (!katId && katSuche && !katManuell) {
        knopf.disabled = true;
        try { await mitFrist(katSuche, 8000); } catch (_) { /* ohne Kategorie weiter */ }
        knopf.disabled = false;
      }
      schnellAbschliessen();
    }
    const betrag = zahlLesen(betragFeld.value);
    if (!betrag && betrag !== 0 || isNaN(betrag)) { toast("Bitte einen Betrag eingeben"); betragFeld.focus(); return; }
    if (!katId) { toast("Bitte eine Kategorie wählen"); return; }
    const kurs = zahlLesen($("#kurs").value);
    const daten = {
      betrag: Math.abs(betrag) * vorzeichen, waehrung: $("#waehrung").value, kategorie_id: katId,
      bezeichnung: $("#bezeichnung").value.trim(), notiz: $("#notiz").value.trim(), datum: $("#datum").value,
      konto_id: +$("#konto").value,
      offen: $("#offen").checked, fix: modus === "einnahme" || $("#fix").value === "" ? null : +$("#fix").value,
    };
    if (!$("#regel")) daten.regel_lernen = false;
    else if (regelStand || regelBeruehrt) Object.assign(daten, { regel_lernen: $("#regel").checked, regel_ausdruecklich: regelBeruehrt });
    if (kurs && daten.waehrung !== "EUR") daten.kurs = kurs;
    // Haken auch ohne geänderten Anteil: aus einem einzelnen Anteil nachträglich eine Regel machen
    if ($("#anteil").value.trim() !== anteilStart || $("#anteil-regel")?.checked) {
      daten.anteil_text = $("#anteil").value.trim();
      daten.anteil_regel = !!$("#anteil-regel")?.checked;
      daten.anteil_rueckwirkend = daten.anteil_regel && !!$("#anteil-alle")?.checked;
    }
    knopf.disabled = true; knopf.textContent = "…";
    const freigeben = () => { if ($("#speichern")) { knopf.disabled = false; knopf.textContent = "Sichern"; } };
    try {
      if (neu) {
        daten.client_ref = neueRef();
        try {
          if (navigator.onLine === false) throw new OfflineFehler(); // Flugmodus: gar nicht erst versuchen
          await api("eintraege", { method: "POST", body: daten, zeitlimit: S.offline ? 4000 : 8000 });
        } catch (err) {
          if (!err.offline) throw err;
          inWarteschlange({ art: "eintrag", daten });
          sheetSchliessen();
          toast("Offline gespeichert – wird übertragen, sobald wieder Verbindung besteht");
          wartendeAktualisieren();
          return;
        }
        localStorage.setItem("ausgaben_waehrung", daten.waehrung);
        S.letzteWaehrung = daten.waehrung;
      } else {
        await api(`eintraege/${e.id}`, { method: "PUT", body: daten });
      }
      S._zweiJahre = S._zehnJahre = null; // Haushaltsbilanz neu rechnen
      sheetSchliessen();
      toast(neu ? `Gesichert: ${daten.bezeichnung || kat(katId).name}, ${geld(daten.betrag, daten.waehrung)}` : "Änderung gesichert");
      await metaLaden(); neuZeichnen();
    } catch (err) { toast(err.message); } finally { freigeben(); }
  };
  $("#loeschen")?.addEventListener("click", async () => {
    if (!confirm(`„${e.bezeichnung || e.haendler_roh}“ über ${geld(e.betrag, e.waehrung)} löschen?`)) return;
    await api(`eintraege/${e.id}`, { method: "DELETE" });
    sheetSchliessen(); toast("Eintrag gelöscht"); await metaLaden(); neuZeichnen();
  });
  $("#ist-umbuchung")?.addEventListener("click", () => alsUmbuchung(e));
  $("#aufteilen")?.addEventListener("click", () => aufteilen(e));
}

// Überweisung an ein eigenes Konto: Empfänger merken, vorhandene Einträge an ihn entfernen (mit Rückgängig)
async function alsUmbuchung(e) {
  try {
    const v = await api(`eintraege/${e.id}/umbuchung`);
    const was = v.anzahl === 1 ? "Dieser Eintrag wird" : `${v.anzahl} Einträge an diesen Empfänger (zusammen ${geld(v.summe)}) werden`;
    if (!confirm(`„${v.empfaenger}“ als eigenes Konto merken?\n\n${was} entfernt, künftige Überweisungen dorthin zählen nicht mehr als Ausgabe.`)) return;
    const r = await api(`eintraege/${e.id}/umbuchung`, { method: "POST", body: { alle: true }, zeitlimit: 60000 });
    sheetSchliessen(); await metaLaden(); neuZeichnen();
    toast(`${r.anzahl === 1 ? "Eintrag" : `${r.anzahl} Einträge`} entfernt`, { label: "Rückgängig", fn: async () => {
      try {
        const b = await api("banken");
        await api("banken/einstellungen", { method: "PUT", body: { umbuchung_empfaenger: b.umbuchung_empfaenger.filter((x) => x !== r.empfaenger) } });
        await api("eintraege/wiederherstellen", { method: "POST", body: { eintraege: r.papierkorb }, zeitlimit: 60000 });
        await metaLaden(); neuZeichnen(); toast("Wiederhergestellt");
      } catch (err) { toast(err.message); }
    } });
  } catch (err) { toast(err.message); }
}

async function bildVerkleinern(datei, maxKante = 1568, qualitaet = 0.85) {
  const url = URL.createObjectURL(datei);
  try {
    const img = await new Promise((ok, fehler) => {
      const i = new Image();
      i.onload = () => ok(i);
      i.onerror = () => fehler(new Error("Das Foto konnte nicht geöffnet werden"));
      i.src = url;
    });
    const f = Math.min(1, maxKante / Math.max(img.naturalWidth, img.naturalHeight));
    const c = document.createElement("canvas");
    c.width = Math.round(img.naturalWidth * f); c.height = Math.round(img.naturalHeight * f);
    const ctx = c.getContext("2d");
    ctx.fillStyle = "#fff"; ctx.fillRect(0, 0, c.width, c.height);
    ctx.drawImage(img, 0, 0, c.width, c.height);
    return c.toDataURL("image/jpeg", qualitaet);
  } finally { URL.revokeObjectURL(url); }
}

// Vorschläge aus früheren Einträgen unter einem Feld „Bezeichnung“ (Erfassen, Ändern, Aufteilen)
async function vorschlaegeZeigen(box, q, passtNoch, waehlen) {
  let v;
  try { v = await api("vorschlaege?" + qs({ q })); } catch (_) {
    if (box) box.innerHTML = '<div class="vorschlag-leer">Vorschläge gibt es nur mit Verbindung</div>';
    return;
  }
  if (!box?.isConnected || !passtNoch()) return; // Fenster zu oder weitergetippt
  box.innerHTML = v.length ? `<div class="vorschlagsliste">${v.slice(0, 5).map((x, i) => {
    const k = kat(x.kategorie_id);
    return `<button type="button" data-i="${i}"><span>${esc(k?.icon || "")}</span><span>${esc(x.bezeichnung)}</span><span class="rechts">${esc(k?.name || "")}, ${x.n}×</span></button>`;
  }).join("")}</div>` : `<div class="vorschlag-leer">Noch kein früherer Eintrag mit „${esc(q)}“</div>`;
  $$("button", box).forEach((b) => (b.onclick = () => { box.innerHTML = ""; waehlen(v[+b.dataset.i]); }));
}
function aufteilen(e) {
  const zurueck = blattMerken(); // der Eintrag samt ungesicherter Änderungen
  const kats = S.meta.kategorien.filter((k) => !k.archiviert);
  const teile = [{ betrag: e.betrag, kategorie_id: e.kategorie_id, bezeichnung: e.bezeichnung }, { betrag: 0, kategorie_id: null, bezeichnung: "" }];
  const wert = (t) => teilLesen(t.betrag, e.betrag).betrag;
  const restJetzt = () => Math.round((e.betrag - teile.reduce((s, t) => s + wert(t), 0)) * 100) / 100 + 0; // + 0: aus -0 wird 0
  const alsText = (b) => (b ? b.toFixed(2).replace(".", ",") : "");
  // Neben dem Betrag: sein Anteil am Ganzen, bei „50 %“ oder „0,5“ umgekehrt der Betrag
  const infoText = (t) => {
    const w = teilLesen(t.betrag, e.betrag);
    if (w.anteil) return "= " + geld(w.betrag, e.waehrung);
    return w.betrag && e.betrag ? `${(w.betrag / e.betrag * 100).toLocaleString("de-DE", { maximumFractionDigits: 1 })} %` : "";
  };
  const zeichnen = () => {
    const rest = restJetzt();
    sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><button data-zurueck>Zurück</button><h3>Aufteilen</h3><button class="fett" id="ok" ${Math.abs(rest) > 0.004 ? "disabled" : ""}>Sichern</button></div>
      <p class="leise" style="font-size:14px;margin:4px 2px">${esc(e.bezeichnung || e.haendler_roh)} über ${geld(e.betrag, e.waehrung)} auf mehrere Kategorien verteilen, als Betrag oder als Anteil (50 %, 1/3 oder 0,5).</p>
      ${teile.map((t, i) => `<div class="teil" data-i="${i}">
        <input placeholder="Bezeichnung" data-f="bezeichnung" value="${esc(t.bezeichnung || "")}" autocomplete="off" autocapitalize="sentences" enterkeyhint="done"><small class="teil-info leise">${infoText(t)}</small>
        <div class="teil-vor"></div>
        <select data-f="kategorie_id"><option value="">Kategorie …</option>${kats.map((k) => `<option value="${k.id}" ${k.id === t.kategorie_id ? "selected" : ""}>${esc(k.icon)} ${esc(k.name)}</option>`).join("")}</select>
        <input inputmode="decimal" data-f="betrag" value="${alsText(wert(t))}" placeholder="0,00" autocomplete="off" aria-label="Betrag oder Anteil">
        <button data-weg="${i}" aria-label="Teil entfernen" ${teile.length <= 2 ? "disabled" : ""}>×</button></div>
        <div class="teil-chips" data-i="${i}">${[["25%", "25 %"], ["1/3", "1/3"], ["50%", "50 %"], ["75%", "75 %"], ["", "%"]].map(([w, text]) => `<button type="button" class="chip" data-anteil="${w}" ${w ? "" : 'aria-label="Eingegebene Zahl als Prozent"'}>${text}</button>`).join("")}</div>`).join("")}
      <div class="summenzeile"><span>Rest</span><span class="zahl" style="color:${Math.abs(rest) > 0.004 ? "var(--pruefen)" : "var(--gutschrift)"}">${geld(rest, e.waehrung)}</span></div>
      <div class="knopfreihe"><button class="knopf zweit" id="plusteil">Teil hinzufügen</button><button class="knopf zweit" id="rest" ${Math.abs(rest) > 0.004 ? "" : "hidden"}>Rest in letzten Teil</button></div>`);
    $("#sheet [data-zurueck]").onclick = zurueck;
    const restZeigen = () => {
      const r = restJetzt();
      $$("#sheet .teil").forEach((z) => ($(".teil-info", z).textContent = infoText(teile[+z.dataset.i])));
      const el = $("#sheet .summenzeile .zahl");
      el.textContent = geld(r, e.waehrung); el.style.color = Math.abs(r) > 0.004 ? "var(--pruefen)" : "var(--gutschrift)";
      $("#ok").disabled = Math.abs(r) > 0.004;
      $("#rest")?.toggleAttribute("hidden", Math.abs(r) <= 0.004);
    };
    const feldVon = (i) => $(`#sheet .teil[data-i="${i}"] [data-f="betrag"]`);
    // Ein Teil ändert sich: der erste bekommt den Rest, bei nur zwei Teilen immer der andere
    const setzen = (i, text) => {
      teile[i].betrag = text;
      const j = i > 0 ? 0 : teile.length === 2 ? 1 : -1;
      if (j >= 0) {
        teile[j].betrag = 0; teile[j].betrag = restJetzt();
        feldVon(j).value = teile[j].betrag.toFixed(2).replace(".", ",");
      }
      restZeigen();
    };
    const ausrechnen = (i) => { // aus „50 %“ wird im Feld der Betrag
      const w = teilLesen(teile[i].betrag, e.betrag);
      if (w.anteil) { teile[i].betrag = w.betrag; feldVon(i).value = alsText(w.betrag); restZeigen(); }
    };
    $$("#sheet [data-anteil]").forEach((b) => (b.onclick = () => {
      const i = +b.parentElement.dataset.i, feld = feldVon(i), zahl = zahlLesen(feld.value.replace("%", ""));
      if (!b.dataset.anteil && !(zahl > 0 && zahl <= 100)) { feld.focus(); feld.select(); toast("Erst die Zahl eintippen, z. B. 35, dann auf % tippen"); return; }
      setzen(i, b.dataset.anteil || `${feld.value.replace("%", "")}%`);
      ausrechnen(i);
    }));
    $$("#sheet .teil").forEach((z) => $$('[data-f]:not([data-f="bezeichnung"])', z).forEach((f) => {
      f.onchange = () => {
        if (f.dataset.f === "betrag") { ausrechnen(+z.dataset.i); return; }
        teile[+z.dataset.i].kategorie_id = +f.value || null;
      };
      if (f.dataset.f !== "betrag") return;
      f.oninput = () => setzen(+z.dataset.i, f.value);
    }));
    // Bezeichnung wie beim Erfassen: Vorschläge aus früheren Einträgen; bei neuen Teilen setzt „Geschenk 20“ auch den Betrag,
    // und ohne Vorschlag wird beim Verlassen des Feldes die übliche Kategorie gesucht
    $$("#sheet .teil").forEach((z) => {
      const i = +z.dataset.i, t = teile[i], feld = $('[data-f="bezeichnung"]', z), box = $(".teil-vor", z), auswahl = $("select", z);
      const lesen = () => (i > 0 ? schnellLesen(feld.value) : null);
      const katSetzen = (id) => { if (kats.some((k) => k.id === id)) { t.kategorie_id = id; auswahl.value = id; } };
      let timer, zahl = null;
      feld.onfocus = () => $$("#sheet .teil-vor").forEach((x) => { if (x !== box) x.innerHTML = ""; });
      feld.oninput = () => {
        clearTimeout(timer);
        const p = lesen(), q = p ? p.name : feld.value.trim();
        t.bezeichnung = q;
        if (p && p.zahl !== zahl) { setzen(i, Math.sign(e.betrag) * p.betrag); feldVon(i).value = alsText(wert(t)); }
        zahl = p ? p.zahl : null;
        if (!q) { box.innerHTML = ""; return; }
        timer = setTimeout(() => vorschlaegeZeigen(box, q, () => t.bezeichnung === q, (x) => {
          clearTimeout(timer); zahl = null;
          t.bezeichnung = feld.value = x.bezeichnung; katSetzen(x.kategorie_id);
        }), 180);
      };
      feld.onkeydown = (ev) => { if (ev.key === "Enter") { ev.preventDefault(); feld.blur(); } };
      feld.onchange = async () => {
        const p = lesen(), name = t.bezeichnung = p ? p.name : feld.value.trim();
        feld.value = name; zahl = null;
        if (!name || t.kategorie_id) return;
        const r = await api("schnellerfassung?" + qs({ name, betrag: Math.abs(wert(t)), einnahme: kat(e.kategorie_id)?.einnahme ? 1 : 0 })).catch(() => null);
        if (r?.kategorie_id && !t.kategorie_id && t.bezeichnung === name && z.isConnected) katSetzen(r.kategorie_id);
      };
    });
    $$("#sheet [data-weg]").forEach((b) => (b.onclick = () => { teile.splice(+b.dataset.weg, 1); zeichnen(); }));
    $("#plusteil").onclick = () => { teile.push({ betrag: 0, kategorie_id: null, bezeichnung: "" }); zeichnen(); };
    $("#rest").addEventListener("click", () => {
      const r = restJetzt(), t = teile.at(-1);
      t.betrag = Math.round((wert(t) + r) * 100) / 100; zeichnen();
    });
    $("#ok").onclick = async () => {
      if (teile.some((t) => !t.kategorie_id)) { toast("Jeder Teil braucht eine Kategorie"); return; }
      if (teile.some((t) => wert(t) * e.betrag < 0)) { toast("Die Teile sind zusammen größer als der Betrag"); return; }
      try {
        await api(`eintraege/${e.id}/aufteilen`, { method: "POST", body: { teile: teile.map((t) => ({ ...t, betrag: wert(t) })) } });
        sheetSchliessen(); toast(`In ${teile.length} Teile aufgeteilt`); await metaLaden(); neuZeichnen();
      } catch (err) { toast(err.message); }
    };
  };
  zeichnen();
}

// ---------------------------------------------------------------- Verlauf
// Aus „Mehr“ oder über „Weitere Monate“ einer Kategorie in der Übersicht (S.tab = „verlauf“); „‹“ führt dorthin zurück
async function verlaufAnsicht() {
  const ausMehr = S.tab === "mehr", neu = !$("#vinhalt"), y = ausMehr ? seitenwechsel("Verlauf") : null;
  if (ausMehr) ansichtNr++;
  const v = S.verlauf, heute = new Date();
  const von = { tag: isoTag(tagPlus(heute, -29)), woche: isoTag(tagPlus(heute, -7 * 15 - ((heute.getDay() + 6) % 7))), monat: isoTag(new Date(heute.getFullYear() - 1, heute.getMonth() - 11, 1)), jahr: "2000-01-01" }[v.einheit];
  const vKat = v.kategorie ? kat(+v.kategorie) : null, ein = v.art === "einnahmen";
  const proJahr = ein && v.einheit === "jahr";
  ansicht.innerHTML = `<div class="kopf"><button class="rund" id="zurueck" aria-label="Zurück">‹</button><h1>Verlauf</h1></div>
    <div class="segment" id="v-art"><button data-art="" class="${ein ? "" : "aktiv"}">Ausgaben</button><button data-art="einnahmen" class="${ein ? "aktiv" : ""}">Einnahmen</button></div>
    ${ein ? `<div class="segment"><button data-e="monat" class="${proJahr ? "" : "aktiv"}">Monate</button><button data-e="jahr" class="${proJahr ? "aktiv" : ""}">Jahre</button></div>
    <div class="chips" id="v-chips"></div>` : `<div class="segment">${["tag", "woche", "monat", "jahr"].map((e) => `<button data-e="${e}" class="${v.einheit === e ? "aktiv" : ""}">${{ tag: "Tage", woche: "Wochen", monat: "Monate", jahr: "Jahre" }[e]}</button>`).join("")}</div>
    <div class="chips"><button class="chip ${vKat ? "aktiv" : ""}" id="v-kat">${vKat ? `${esc(vKat.icon)} ${esc(vKat.name)}` : "Alle Kategorien"} ▾</button>${vKat ? '<button class="chip" id="v-kat-weg">✕ Alle</button>' : ""}</div>`}
    <div id="vinhalt"><div class="leer">Lade …</div></div>`;
  $("#zurueck").onclick = ausMehr ? mehrAnsicht : () => tabWechseln("uebersicht");
  $(".kopf").ziehen = () => allesAktualisieren();
  if (ausMehr) S.unterseiteAktiv = verlaufAnsicht;
  else $$(".tabs [data-tab]").forEach((b) => b.classList.toggle("aktiv", b.dataset.tab === "uebersicht"));
  scrollSetzen(y);
  if (neu && SEITEN.stapel.length) hereinschieben();
  const nr = ansichtNr, einheit = v.einheit, kategorie = v.kategorie;
  $$(".segment [data-e]").forEach((b) => (b.onclick = () => { v.einheit = b.dataset.e; verlaufAnsicht(); }));
  $$("#v-art button").forEach((b) => (b.onclick = () => { v.art = b.dataset.art; verlaufAnsicht(); }));
  if (ein) return verlaufEinnahmen(nr, proJahr ? "jahr" : "monat");
  $("#v-kat").onclick = () => kategorieAuswahl(v.kategorie, (k) => { v.kategorie = k; verlaufAnsicht(); }, true);
  $("#v-kat-weg")?.addEventListener("click", () => { v.kategorie = ""; verlaufAnsicht(); });

  const reihe = await api("auswertung/zeitreihe?" + qs({ von, bis: isoTag(heute), einheit: v.einheit, kategorie: v.kategorie }));
  if (nr !== ansichtNr || v.art === "einnahmen" || v.einheit !== einheit || v.kategorie !== kategorie || !$("#vinhalt")) return; // inzwischen woanders hin
  const map = Object.fromEntries(reihe.map((r) => [r.periode, r]));
  const daten = [];
  if (v.einheit === "tag") for (let d = ausIso(von); d <= heute; d = tagPlus(d, 1)) { const k = isoTag(d); daten.push({ schluessel: k, label: tagLabel(k), kurz: String(d.getDate()), wert: map[k]?.summe || 0, n: map[k]?.anzahl || 0 }); }
  else if (v.einheit === "woche") for (let d = ausIso(von); d <= heute; d = tagPlus(d, 7)) { const k = isoTag(d); daten.push({ schluessel: k, label: `KW ${kw(d)} (ab ${d.getDate()}.${d.getMonth() + 1}.)`, kurz: String(kw(d)), wert: map[k]?.summe || 0, n: map[k]?.anzahl || 0 }); }
  else if (v.einheit === "monat") for (let d = ausIso(von); d <= heute; d = new Date(d.getFullYear(), d.getMonth() + 1, 1)) { const k = `${d.getFullYear()}-${pad(d.getMonth() + 1)}`; daten.push({ schluessel: k, label: `${MONATE[d.getMonth()]} ${d.getFullYear()}`, kurz: d.getMonth() === 0 ? String(d.getFullYear()) : MON_KURZ[d.getMonth()], wert: map[k]?.summe || 0, n: map[k]?.anzahl || 0 }); }
  else { const erstes = reihe.length ? +reihe[0].periode : heute.getFullYear(); for (let j = erstes; j <= heute.getFullYear(); j++) daten.push({ schluessel: String(j), label: String(j), kurz: "'" + String(j).slice(2), wert: map[j]?.summe || 0, n: map[j]?.anzahl || 0 }); }
  const { svg, mittel } = balken(daten, { hoehe: 190, maxLabels: 14, titel: "Verlauf" });
  const summe = daten.reduce((s, d) => s + d.wert, 0);
  const max = daten.reduce((m, d) => (d.wert > m.wert ? d : m), { wert: 0 });
  $("#vinhalt").innerHTML = `<div class="abschnitt">${v.kategorie ? esc(kat(+v.kategorie)?.name) : "Alle Ausgaben"}<span class="neben">Ø ${geld(mittel)}</span></div><div class="block">${svg}
      <div class="diagramm-info" id="vinfo">Tippe auf einen Balken für Details</div></div>
    <div class="mehr-liste">
      <div class="zeile">Summe im Diagramm<span class="rechts zahl">${geld(summe)}</span></div>
      <div class="zeile">Höchster Wert<span class="rechts">${max.wert ? esc(max.label) + ", " + geld(max.wert) : "–"}</span></div>
    </div>
    <div class="mehr-liste">${[...daten].reverse().filter((d) => d.wert).slice(0, 24).map((d) => `<button data-s="${d.schluessel}">${esc(d.label)}<span class="rechts zahl">${geld(d.wert)}<br><small>${d.n} Einträge</small></span></button>`).join("")}</div>`;
  const oeffnen = (d) => {
    // Einträge dieses Zeitraums, mit der gewählten Kategorie
    const a = v.einheit === "monat" ? ausIso(d.schluessel + "-01") : v.einheit === "jahr" ? new Date(+d.schluessel, 0, 1) : ausIso(d.schluessel);
    const bis = { tag: a, woche: tagPlus(a, 6), monat: new Date(a.getFullYear(), a.getMonth() + 1, 0), jahr: new Date(a.getFullYear(), 11, 31) }[v.einheit];
    Object.assign(S.suche, { q: "", kategorie: v.kategorie ? String(v.kategorie) : "", konto: "", herkunft: "", pruefen: false, offen: false, von: isoTag(a), bis: isoTag(bis) });
    tabWechseln("eintraege");
  };
  balkenKlicks($("#vinhalt"), daten, $("#vinfo"), oeffnen);
  $$("#vinhalt [data-s]").forEach((b) => (b.onclick = () => oeffnen(daten.find((d) => d.schluessel === b.dataset.s))));
}

// Verlauf der Einnahmen, gestapelt nach Quelle (Arbeitgeber, Familienkasse …). Farben hängen an der Quelle, nicht am Filter.
const QUELLEN_FARBEN = 5;
async function verlaufEinnahmen(nr, einheit) {
  const v = S.verlauf, heute = new Date(), jahr = einheit === "jahr";
  const von = jahr ? "2000-01-01" : isoTag(new Date(heute.getFullYear() - 1, heute.getMonth() - 11, 1));
  const r = await api("einnahmen/verlauf?" + qs({ von, bis: isoTag(heute), einheit }));
  if (nr !== ansichtNr || v.art !== "einnahmen" || (v.einheit === "jahr") !== jahr || !$("#vinhalt")) return; // inzwischen woanders hin
  r.quellen.forEach((q, i) => (q.farbe = `var(--q${i < QUELLEN_FARBEN ? i + 1 : "-rest"})`));
  const je = new Map(r.quellen.map((q) => [q.quelle, q]));
  if (!je.has(v.quelle)) v.quelle = "";
  const kats = S.meta.kategorien.filter((k) => r.quellen.some((q) => q.kategorie_id === k.id));
  if (!kats.some((k) => String(k.id) === v.einKat)) v.einKat = "";
  const gewaehlt = je.get(v.quelle);
  const zeichne = (werte) => { Object.assign(v, werte); verlaufAnsicht(); };
  $("#v-chips").innerHTML = gewaehlt ? `<button class="chip aktiv" data-weg>✕ ${esc(gewaehlt.name)}</button>`
    : kats.length > 1 ? `<button class="chip ${v.einKat ? "" : "aktiv"}" data-k="">Alle</button>${kats.map((k) => `<button class="chip ${String(k.id) === v.einKat ? "aktiv" : ""}" data-k="${k.id}">${esc(k.icon)} ${esc(k.name)}</button>`).join("")}` : "";
  $$("#v-chips [data-k]").forEach((b) => (b.onclick = () => zeichne({ einKat: b.dataset.k })));
  $("#v-chips [data-weg]")?.addEventListener("click", () => zeichne({ quelle: "" }));
  $("#v-chips .aktiv")?.scrollIntoView({ inline: "center", block: "nearest" });
  if (!r.quellen.length) { $("#vinhalt").innerHTML = '<div class="leer">Noch keine Einnahmen erfasst. Einrichten unter Mehr → Einnahmen.</div>'; return; }

  const quellen = gewaehlt ? [gewaehlt] : r.quellen.filter((q) => !v.einKat || String(q.kategorie_id) === v.einKat);
  const dabei = new Set(quellen.map((q) => q.quelle)), perioden = new Map();
  for (const x of r.reihe) if (dabei.has(x.quelle)) { if (!perioden.has(x.periode)) perioden.set(x.periode, new Map()); perioden.get(x.periode).set(x.quelle, x); }
  const daten = [];
  const dazu = (k, label, kurz) => {
    const m = perioden.get(k), teile = quellen.filter((q) => m?.get(q.quelle)?.summe > 0).map((q) => ({ name: q.name, farbe: q.farbe, wert: m.get(q.quelle).summe }));
    daten.push({ schluessel: k, label, kurz, teile, wert: teile.reduce((a, t) => a + t.wert, 0), n: m ? [...m.values()].reduce((a, x) => a + x.anzahl, 0) : 0 });
  };
  if (jahr) for (let j = +r.reihe.map((x) => x.periode).sort()[0]; j <= heute.getFullYear(); j++) dazu(String(j), String(j), "'" + String(j).slice(2));
  else for (let d = ausIso(von); d <= heute; d = new Date(d.getFullYear(), d.getMonth() + 1, 1)) dazu(isoTag(d).slice(0, 7), `${MONATE[d.getMonth()]} ${d.getFullYear()}`, d.getMonth() === 0 ? String(d.getFullYear()) : MON_KURZ[d.getMonth()]);
  const { svg, mittel } = balken(daten, { hoehe: 190, maxLabels: 8, titel: "Verlauf der Einnahmen", gestapelt: true, versatz: jahr ? 0 : Math.max(0, daten.findIndex((d) => d.schluessel.endsWith("-01"))) });
  const summe = daten.reduce((a, d) => a + d.wert, 0), titel = gewaehlt ? gewaehlt.name : v.einKat ? kat(+v.einKat)?.name : "Alle Einnahmen";
  const tag = (t) => ausIso(t).toLocaleDateString("de-DE", { day: "numeric", month: "short", year: "numeric" });
  $("#vinhalt").innerHTML = `<div class="abschnitt"><span style="min-width:0;overflow-wrap:anywhere">${esc(titel)}</span><span class="neben">Ø ${geld(mittel)}</span></div>
    <div class="block">${svg}<div class="diagramm-info" id="vinfo">Tippe auf einen Balken für Details</div><div id="v-teile"></div></div>
    ${gewaehlt ? `<div class="mehr-liste">
      <div class="zeile">Kategorie<span class="rechts">${esc(kat(gewaehlt.kategorie_id)?.icon || "")} ${esc(kat(gewaehlt.kategorie_id)?.name || "")}</span></div>
      <div class="zeile">Letzte Zahlung<span class="rechts zahl">${geld(gewaehlt.letzte.betrag)}<br><small>${tag(gewaehlt.letzte.datum)}</small></span></div>
      <div class="zeile">Ø je Zahlung<span class="rechts zahl">${geld(gewaehlt.summe / gewaehlt.anzahl)}<br><small>${gewaehlt.anzahl.toLocaleString("de-DE")} ${gewaehlt.anzahl === 1 ? "Zahlung" : "Zahlungen"}</small></span></div>
      <div class="zeile">Summe<span class="rechts zahl">${geld(summe)}</span></div>
    </div><div class="knopfreihe"><button class="knopf zweit" id="v-name">Name ändern</button></div>`
    : `<div class="abschnitt">Woher<span class="neben">${geld(summe)}</span></div>
    <div class="mehr-liste">${quellen.map((q, i) => `<button data-q="${i}"><i class="quell-punkt" style="background:${q.farbe}"></i><span style="flex:1;min-width:0;overflow-wrap:anywhere">${esc(q.name)}<br><small class="leise">${esc([kat(q.kategorie_id)?.name, `zuletzt ${geld(q.letzte.betrag)}`].filter(Boolean).join(" · "))}</small></span><span class="rechts zahl">${geld(q.summe)}</span></button>`).join("")}</div>
    <p class="leise" style="font-size:13px;margin:-10px 4px 18px">Antippen zeigt nur diese Quelle. Dort kannst du ihr auch einen Namen geben, z. B. „Gehalt Arbeitgeber 1“.</p>`}
    <div class="abschnitt">${jahr ? "Jahre" : "Monate"}</div>
    <div class="mehr-liste">${[...daten].reverse().filter((d) => d.n).map((d) => `<button data-s="${d.schluessel}">${esc(d.label)}<span class="rechts zahl">${geld(d.wert)}<br><small>${d.n} ${d.n === 1 ? "Eintrag" : "Einträge"}</small></span></button>`).join("")}</div>`;
  const oeffnen = (d) => {
    const a = jahr ? new Date(+d.schluessel, 0, 1) : ausIso(d.schluessel + "-01"), bis = jahr ? new Date(a.getFullYear(), 11, 31) : new Date(a.getFullYear(), a.getMonth() + 1, 0);
    Object.assign(S.suche, { q: gewaehlt?.benannt ? `„${gewaehlt.name}“` : "", kategorie: gewaehlt ? String(gewaehlt.kategorie_id) : v.einKat || einnahmeIds(), konto: "", herkunft: "", pruefen: false, offen: false, von: isoTag(a), bis: isoTag(bis) });
    tabWechseln("eintraege");
  };
  balkenKlicks($("#vinhalt"), daten, $("#vinfo"), oeffnen, geld, (d) => {
    $("#v-teile").innerHTML = !gewaehlt && d?.teile.length > 1 ? [...d.teile].reverse().map((t) => `<div class="quell-teil"><i class="quell-punkt" style="background:${t.farbe}"></i><span>${esc(t.name)}</span><span class="zahl">${geld(t.wert)}</span></div>`).join("") : "";
  });
  $$("#vinhalt [data-s]").forEach((b) => (b.onclick = () => oeffnen(daten.find((d) => d.schluessel === b.dataset.s))));
  $$("#vinhalt [data-q]").forEach((b) => (b.onclick = () => { zeichne({ quelle: quellen[+b.dataset.q].quelle }); rolle.zu(0); }));
  $("#v-name")?.addEventListener("click", () => quelleBenennen(gewaehlt));
}
function quelleBenennen(q) {
  sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Abbrechen</button><h3>Name ändern</h3><button class="fett" id="qu-ok">Sichern</button></div>
    <label class="feld"><span>Name</span><input id="qu-name" value="${esc(q.benannt ? q.name : `${kat(q.kategorie_id)?.name || ""} `)}" maxlength="120" autocomplete="off" enterkeyhint="done"></label>
    <p class="leise" style="font-size:13px;margin:4px 4px 12px">${q.absender.length ? `Absender laut Bank: <b>${q.absender.map(esc).join(", ")}</b>. ` : ""}Der Name gilt für alle bisherigen und künftigen Einnahmen dieser Quelle. Zwei Quellen mit gleichem Namen werden zusammengefasst.</p>`);
  const feld = $("#qu-name");
  setTimeout(() => { feld.focus(); feld.setSelectionRange(feld.value.length, feld.value.length); }, 250);
  const fertig = () => { S.unterseiteNeu = true; bestandBald(); verlaufAnsicht(); };
  const sichern = async () => {
    const name = feld.value.trim();
    if (!name) { toast("Bitte einen Namen eingeben"); return; }
    try {
      const r = await api("einnahmen/quelle", { method: "POST", body: { quelle: q.quelle, name } });
      S.verlauf.quelle = `${q.kategorie_id}|name:${name.toLowerCase()}`;
      sheetSchliessen(); fertig();
      toast(`Heißt jetzt „${name}“`, { label: "Rückgängig", fn: async () => {
        try { await api("einnahmen/quelle", { method: "POST", body: { vorher: r.vorher, quellen: r.quellen } }); S.verlauf.quelle = q.quelle; fertig(); } catch (err) { toast(err.message); }
      } });
    } catch (err) { toast(err.message); }
  };
  $("#qu-ok").onclick = sichern;
  feld.onkeydown = (ev) => { if (ev.key === "Enter") { ev.preventDefault(); sichern(); } };
}

// ---------------------------------------------------------------- Mehr
async function mehrAnsicht() {
  S.unterseiteAktiv = null;
  const y = seitenwechsel("tab:mehr");
  await metaLaden();
  const m = S.meta, tr = m.tr;
  const trProblem = tr.eingerichtet && ["login_noetig", "fehler"].includes(tr.zustand);
  const bankAnzahl = (tr.eingerichtet ? 1 : 0) + m.banken.anzahl;
  const bankRechts = trProblem || m.banken.fehler.length
    ? `<span class="marke pruefen">${trProblem && tr.zustand === "login_noetig" && !m.banken.fehler.length ? "Anmeldung nötig" : "Fehler"}</span>`
    : bankAnzahl ? `${bankAnzahl} verbunden` : "einrichten";
  ansicht.innerHTML = `<div class="kopf"><h1>Mehr</h1></div>
    <div class="mehr-liste"><button id="m-app"><img src="static/icon-180.png" alt="" width="60" height="60"><span><b>Ausgaben</b><small class="leise">Version ${esc(m.version || "")}${m.update?.verfuegbar ? "" : " · Änderungen"}</small></span>${m.update?.verfuegbar ? `<span class="marke auto">Update ${esc(m.update.neueste)}</span>` : ""}</button></div>
    <div class="abschnitt">Daten</div>
    <div class="mehr-liste">
      <button id="m-kat"><span class="ic">🏷️</span>Kategorien<span class="rechts">${m.kategorien.filter((k) => !k.archiviert).length}</span></button>
      <button id="m-konten"><span class="ic">💳</span>Konten &amp; Banken<span class="rechts">${bankRechts}</span></button>
      ${m.banken.offen_nachholen ? `<button id="m-nach"><span class="ic">📋</span>Bankumsätze durchsehen<span class="rechts"><span class="marke pruefen">${m.banken.offen_nachholen}</span></span></button>` : ""}
      <button id="m-dup"><span class="ic">👯</span>Doppelte Einträge finden</button>
      <button id="m-einnahmen"><span class="ic">💶</span>Einnahmen<span class="rechts">${m.einstellungen.einnahmen_erfassen ? "werden erfasst" : "aus"}</span></button>
      <button id="m-kontostand"><span class="ic">💰</span>Vermögen<span class="rechts zahl">${m.kontostand?.anzahl ? geld(m.kontostand.gesamt) : "Konten, Werte, Schulden"}</span></button>
      <button id="m-verlauf"><span class="ic">📊</span>Verlauf<span class="rechts">Ausgaben, Einnahmen</span></button>
      <button id="m-wk"><span class="ic">🔁</span>Wiederkehrende Ausgaben<span class="rechts">Abos, Lastschriften</span></button>
      <button id="m-regeln"><span class="ic">🧠</span>Gelernte Zuordnungen</button>
      <button id="m-anteile"><span class="ic">➗</span>Eigenanteile</button>
      <button id="m-bericht"><span class="ic">📨</span>Monats- & Jahresbericht</button>
      <button id="m-pruefen"><span class="ic">🔎</span>Zu prüfen<span class="rechts">${m.kennzahlen.pruefen}</span></button>
      <button id="m-offen"><span class="ic">⏳</span>Noch offen<span class="rechts">${m.kennzahlen.offen || 0}</span></button>
    </div>
    <div class="abschnitt">Automatik</div>
    <div class="mehr-liste">
      <button id="m-ki"><span class="ic">✨</span>KI-Kategorisierung<span class="rechts">${!m.ki.aktiv ? "aus" : m.ki.kosten_monat_eur ? `${kostenText(m.ki.kosten_monat_eur)} im ${MON_KURZ[new Date().getMonth()]}.` : esc(m.ki.modell)}</span></button>
    </div>
    <div class="abschnitt">Austausch</div>
    <div class="mehr-liste">
      <button id="m-export"><span class="ic">📤</span>Export nach Excel oder CSV</button>
      <button id="m-import"><span class="ic">📥</span>Next-Daten importieren</button>
    </div>
    <div class="abschnitt">Darstellung</div>
    <div class="mehr-liste">
      <button id="m-design"><span class="ic">🎨</span>Design<span class="rechts">${esc(LAYOUTS[S.design.layout].name)} · ${esc(MODI.find(([x]) => x === S.design.modus)[1])}${farbpunkte(S.design.id)}</span></button>
      <button id="m-offline"><span class="ic">📶</span>Offline &amp; HTTPS<span class="rechts">${location.protocol === "https:" && navigator.serviceWorker?.controller ? "aktiv" : "einrichten"}</span></button>
      ${sperreMoeglich() ? `<button id="m-sperre"><span class="ic">🔒</span>App-Sperre<span class="rechts">${sperre() ? (sperre().face ? "PIN und Face ID" : "PIN") : "aus"}</span></button>` : ""}
      <button id="m-start"><span class="ic">🏠</span>Startseite<span class="rechts">${esc(STARTSEITEN[S.meta.darstellung.startseite] || "Übersicht")}</span></button>
    </div>
    <div class="abschnitt">Verwaltung</div>
    <div class="mehr-liste">
      <button id="m-diagnose"><span class="ic">🩺</span>Diagnose-Datei<span class="rechts">für die Fehlersuche</span></button>
      <button id="m-reset" style="color:var(--pruefen)"><span class="ic">🗑️</span>Alle Einträge löschen</button>
    </div>
    <p class="leise" style="font-size:13px;margin:18px 4px">${m.anzahl_gesamt.toLocaleString("de-DE")} Einträge gespeichert. Die Daten liegen im Add-on und sind Teil deiner Home-Assistant-Backups.</p>`;
  $("#m-kat").onclick = kategorienVerwalten;
  $("#m-app").onclick = versionAnsicht;
  $("#m-diagnose").onclick = diagnoseAnsicht;
  $("#m-konten").onclick = kontenAnsicht;
  $("#m-regeln").onclick = regelnAnsicht;
  $("#m-anteile").onclick = anteileAnsicht;
  $("#m-bericht").onclick = monatsberichtAnsicht;
  $("#m-wk").onclick = wiederkehrendAnsicht;
  $("#m-kontostand").onclick = kontostandAnsicht;
  $("#m-verlauf").onclick = verlaufAnsicht;
  $("#m-einnahmen").onclick = einnahmenEinstellungen;
  $("#m-dup").onclick = doppelteAnsicht;
  $("#m-reset").onclick = zuruecksetzenSheet;
  $("#m-design").onclick = designAnsicht;
  $("#m-start").onclick = startseiteSheet;
  $("#m-sperre")?.addEventListener("click", sperreAnsicht);
  $("#m-offline").onclick = offlineAnsicht;
  $("#m-pruefen").onclick = pruefenAnsicht;
  $("#m-offen").onclick = offeneAnzeigen;
  $("#m-ki").onclick = kiAnsicht;
  $("#m-nach")?.addEventListener("click", () => nachholenAnsicht());
  $("#m-export").onclick = () => exportSheet({});
  $("#m-import").onclick = importSheet;
  scrollSetzen(y);
}
// ---------------------------------------------------------------- Version und Änderungen
const mdKurz = (t) => esc(t).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/`(.+?)`/g, "<code>$1</code>");
// Diagnose-Datei: Einträge, Einstellungen, Protokoll und die Einstellungen dieses Geräts in einer JSON-Datei
function diagnoseAnsicht() {
  const d = S.diagnose = S.diagnose || { jahre: "", notizen: true };
  unterseite("Diagnose-Datei", `
    <p class="leise" style="font-size:14px;margin:0 4px 14px">Eine Datei mit allem, was zur Fehlersuche nötig ist. Du kannst sie Claude im Chat geben, statt Screenshots zu schicken.</p>
    <div class="abschnitt">Enthalten</div>
    <div class="block" style="font-size:14px;line-height:1.5">
      Einträge (Datum, Betrag, Kategorie, Bezeichnung, Händler laut Bank, Quelle, Prüfen-Status${d.notizen ? ", Notizen" : ""}), Kategorien mit Begriffen, gelernte Regeln, Anteil-Regeln, Konten, Banken ohne Zugangsdaten, offene und frühere Bank-Durchsichten, Einstellungen, die letzten Protokollzeilen des Add-ons und die Einstellungen dieses Geräts (z. B. „immer als Fixkosten zählen“).
    </div>
    <div class="abschnitt">Nicht enthalten</div>
    <div class="block" style="font-size:14px;line-height:1.5">
      PINs, Zugangsnummern, Telefonnummer, Zugriffs-Token, API-Key und FinTS-Produkt-ID. Diese Werte werden zusätzlich überall in der Datei durch *** ersetzt. IBANs sind gekürzt (DE93…4800).
    </div>
    <div class="abschnitt">Einträge</div>
    <div class="segment" role="tablist">${[["", "Alle"], ["3", "Letzte 3 Jahre"], ["1", "Letztes Jahr"]].map(([w, t]) => `<button data-dj="${w}" class="${d.jahre === w ? "aktiv" : ""}">${t}</button>`).join("")}</div>
    <div class="block" style="margin-top:12px">${checkZeile("dg-notizen", d.notizen, "Notizen mitgeben")}</div>
    <div class="knopfreihe"><button class="knopf" id="dg-teilen">Erstellen und teilen</button></div>
    <div class="knopfreihe"><button class="knopf zweit" id="dg-ablage">Im Ordner /share/ausgaben ablegen</button></div>
    <p class="leise" style="font-size:13px;margin:10px 4px">Die Datei enthält deine Ausgaben im Klartext. Gib sie nur weiter, wo du das möchtest, und lösche sie danach.</p>`);
  S.unterseiteAktiv = diagnoseAnsicht;
  $$("[data-dj]").forEach((b) => (b.onclick = () => { d.jahre = b.dataset.dj; diagnoseAnsicht(); }));
  $("#dg-notizen").onchange = (ev) => { d.notizen = ev.target.checked; diagnoseAnsicht(); };
  const geraet = () => {
    const ls = {};
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i);
      if (!k.startsWith("ausgaben_") || k === "ausgaben_token" || k === META_KEY || k.startsWith("ausgaben_sperre")) continue; // Token und PIN-Wert nie mitgeben
      const v = localStorage.getItem(k);
      try { ls[k] = JSON.parse(v); } catch (_) { ls[k] = v; }
    }
    return { geraet: navigator.userAgent, bildschirm: `${screen.width}×${screen.height}`, web_app: matchMedia("(display-mode: standalone)").matches || !!navigator.standalone,
      adresse: location.protocol + "//" + location.host, service_worker: !!navigator.serviceWorker?.controller, online: navigator.onLine,
      ansicht: { innen: rolle.innen, scroll: Math.round(rolle.y), fenster: window.scrollY, innen_hoehe: innerHeight, sichtbar: Math.round(visualViewport?.height || 0),
        versatz: Math.round(visualViewport?.offsetTop || 0), ausgleich: document.documentElement.style.getPropertyValue("--versatz") },
      offline_stand: S.offline || null, version_im_browser: S.meta?.version, speicher: ls };
  };
  const koerper = (extra = {}) => ({ jahre: d.jahre || null, notizen: d.notizen, app: geraet(), ...extra });
  $("#dg-teilen").onclick = async (ev) => {
    const knopf = ev.currentTarget; knopf.disabled = true; knopf.textContent = "Erstelle …";
    try {
      const r = await api("diagnose", { method: "POST", body: koerper(), roh: true, zeitlimit: 120000 });
      const name = (r.headers.get("Content-Disposition") || "").match(/filename="(.+)"/)?.[1] || "ausgaben_diagnose.json";
      const datei = new File([await r.blob()], name, { type: "application/json" });
      if (navigator.canShare?.({ files: [datei] })) {
        try { await navigator.share({ files: [datei], title: name }); } catch (err) { if (err.name !== "AbortError") throw err; }
      } else {
        const url = URL.createObjectURL(datei);
        const a = Object.assign(document.createElement("a"), { href: url, download: name });
        document.body.appendChild(a); a.click(); a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 4000);
      }
      toast(`${name} erstellt (${(datei.size / 1048576).toLocaleString("de-DE", { maximumFractionDigits: 1 })} MB)`);
    } catch (err) { toast(err.message); }
    finally { knopf.disabled = false; knopf.textContent = "Erstellen und teilen"; }
  };
  $("#dg-ablage").onclick = async () => {
    try { const r = await api("diagnose", { method: "POST", body: koerper({ ablage: 1 }), zeitlimit: 120000 }); toast("Abgelegt: " + r.pfad); }
    catch (err) { toast(err.message); }
  };
}
async function versionAnsicht() {
  const v = await api("version");
  const u = v.update || {};
  const liste = v.aenderungen.map((a, i) => `
    <details class="version" ${i < 3 ? "open" : ""}>
      <summary><b>${esc(a.version)}</b>${a.version === v.version ? '<span class="marke auto">installiert</span>' : ""}<span class="leise">${a.punkte.length} ${a.punkte.length === 1 ? "Änderung" : "Änderungen"}</span></summary>
      <ul>${a.punkte.map((p) => `<li>${mdKurz(p)}</li>`).join("")}</ul>
    </details>`).join("");
  const geprueft = u.geprueft ? new Date(u.geprueft * 1000) : null;
  const geprueftText = geprueft ? `Zuletzt geprüft ${geprueft.toDateString() === new Date().toDateString() ? "heute" : geprueft.toLocaleDateString("de-DE")} um ${geprueft.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" })}` : "Noch nicht geprüft";
  const updateBox = u.laeuft ? `<div class="update-box"><b>Update läuft …</b><p class="leise">Das Add-on wird gerade aktualisiert und startet danach neu.</p></div>`
    : u.verfuegbar ? `<div class="update-box neu">
        <div class="leise">Update verfügbar</div><div class="version-nr">${esc(u.neueste)}</div>
        ${(u.neu || []).map((a) => `${u.neu.length > 1 ? `<div class="leise" style="font-size:13px;margin-top:8px">Neu in ${esc(a.version)}</div>` : ""}<ul>${a.punkte.map((p) => `<li>${mdKurz(p)}</li>`).join("")}</ul>`).join("")}
        ${checkZeile("up-backup", false, "Vorher ein Backup des Add-ons anlegen (dauert länger)")}
        <div class="knopfreihe"><button class="knopf" id="up-los">Jetzt aktualisieren</button></div></div>`
    : `<div class="update-box"><div style="display:flex;align-items:center;gap:10px"><span style="font-size:22px">${u.von_hand ? "⬆️" : u.meldung ? "⚠️" : geprueft ? "✅" : "🔎"}</span><div><b>${u.von_hand ? "Update verfügbar" : u.meldung ? "Prüfung nicht möglich" : geprueft ? "Du bist auf dem neuesten Stand" : "Noch nicht nach Updates gesucht"}</b><div class="leise" style="font-size:13px">${esc(u.meldung || geprueftText)}</div></div></div>
        <div class="knopfreihe"><button class="knopf zweit" id="up-pruefen">Nach Updates suchen</button></div></div>`;
  unterseite("Version & Änderungen", `
    <div class="version-kopf"><div class="leise">Installierte Version</div><div class="version-nr">${esc(v.version)}</div></div>
    ${updateBox}
    <div class="abschnitt">Änderungen</div>
    ${liste || '<div class="leer">Kein Änderungsprotokoll gefunden.</div>'}`);
  rolle.zu(0);
  $("#up-pruefen")?.addEventListener("click", async (ev) => {
    ev.target.disabled = true; ev.target.textContent = "Suche …";
    try {
      const r = await api("update/pruefen", { method: "POST", zeitlimit: 90000 });
      await metaLaden().catch(() => {});
      if (!r.verfuegbar && !r.meldung) toast("Kein Update vorhanden");
      versionAnsicht();
    } catch (err) { toast(err.message); ev.target.disabled = false; ev.target.textContent = "Nach Updates suchen"; }
  });
  $("#up-los")?.addEventListener("click", async () => {
    if (!confirm(`Auf Version ${u.neueste} aktualisieren? Die App ist dabei ein bis zwei Minuten nicht erreichbar.`)) return;
    try {
      await api("update/installieren", { method: "POST", body: { backup: $("#up-backup").checked } });
      updateWarten(v.version, u.neueste);
    } catch (err) { toast(err.message); }
  });
}
// Während des Updates: warten, bis das Add-on mit neuer Version antwortet, dann die App neu laden.
function updateWarten(alt, neu) {
  sheetOeffnen(`<div class="griff"></div><div style="text-align:center;padding:26px 8px 18px">
    <div class="kreisel" style="margin:0 auto 14px"></div>
    <p style="font-size:17px;font-weight:600;margin:0 0 6px">Aktualisiere auf ${esc(neu)} …</p>
    <p class="leise" id="up-text" style="margin:0">Home Assistant baut das Add-on neu. Die App lädt danach von selbst neu.</p></div>`);
  const start = Date.now();
  const text = (t) => { const el = $("#up-text"); if (el) el.textContent = t; else toast(t); };
  const runde = async () => {
    try {
      const r = await fetch("api/version", { cache: "no-store", headers: { "X-Ausgaben-Token": localStorage.getItem("ausgaben_token") || "" } });
      if (r.ok && !r.headers.get("X-Ausgaben-Offline")) {
        const d = await r.json();
        if (d.version && d.version !== alt) {
          text(`Version ${d.version} ist installiert. Lade neu …`);
          try { await (await navigator.serviceWorker?.getRegistration())?.update(); } catch (_) { /* egal */ }
          setTimeout(() => location.reload(), 800);
          return;
        }
        if (d.update && !d.update.laeuft && d.update.meldung && Date.now() - start > 15000) {
          text(d.update.meldung); return;
        }
      }
    } catch (_) { /* Add-on startet gerade neu */ }
    if (Date.now() - start > 15 * 60000) { text("Das dauert ungewöhnlich lange. Sieh bitte in Home Assistant unter Einstellungen → Add-ons nach."); return; }
    setTimeout(runde, 3000);
  };
  setTimeout(runde, 5000);
}

// Scrollposition wie in iOS: Wer eine Unterseite öffnet und zurückgeht, landet wieder an derselben Stelle.
// Jede Seite hat einen Schlüssel (Tab-Wurzel „tab:…“ oder den Titel der Unterseite). Beim Öffnen wird die
// verlassene Seite mit ihrer Position gemerkt; steht die Zielseite schon im Stapel, ist es ein „Zurück“.
const SEITEN = { aktuell: null, stapel: [], zurueck: false }; // zurueck: letzter Wechsel führte zu einer früheren Seite
function seiteBetreten(schluessel) {
  if (schluessel === SEITEN.aktuell) return null; // dieselbe Seite neu gezeichnet: Position nicht anfassen
  const i = SEITEN.stapel.findIndex((x) => x.schluessel === schluessel);
  SEITEN.aktuell = schluessel;
  SEITEN.zurueck = i >= 0;
  if (i >= 0) { const y = SEITEN.stapel[i].y; SEITEN.stapel.length = i; return y; }
  if (SEITEN.stapel.length > 20) SEITEN.stapel.shift();
  return 0;
}
function seiteVerlassen() {
  if (!SEITEN.aktuell) return;
  // Abbild der Seite für die Zurück-Geste (sie liegt beim Wischen darunter); nur die letzten drei behalten
  const bild = ansicht.cloneNode(true);
  // angetippte Zeile bleibt im Abbild markiert und blendet beim Zurückgehen aus (wie in iOS)
  const getippt = bild.querySelector(".gedrueckt, .losgelassen");
  bild.querySelectorAll(".gedrueckt, .losgelassen").forEach((x) => x.classList.remove("gedrueckt", "losgelassen"));
  if (getippt) getippt.classList.add("zv-markiert");
  SEITEN.stapel.push({ schluessel: SEITEN.aktuell, y: rolle.y, bild });
  SEITEN.stapel.slice(0, -3).forEach((x) => (x.bild = null));
}
function scrollSetzen(y) {
  if (y == null) return;
  if (!y) { rolle.zu(0); return; }
  const nr = ansichtNr;
  let versuche = 0;
  const schritt = () => {
    if (nr !== ansichtNr) return; // inzwischen woanders hin
    const max = rolle.max;
    rolle.zu(Math.min(y, Math.max(0, max)));
    if (max < y && ++versuche < 30) setTimeout(schritt, 50); // Inhalt lädt noch nach
  };
  requestAnimationFrame(schritt);
}
// Seitenwechsel: alte Seite merken, neue betreten, danach Position setzen (0 = oben, Zahl = zurück, null = bleiben)
function seitenwechsel(schluessel) {
  if (schluessel !== SEITEN.aktuell && !SEITEN.stapel.some((x) => x.schluessel === schluessel)) seiteVerlassen();
  return seiteBetreten(schluessel);
}

// iOS-Layout: Beim Scrollen wandert die große Überschrift weg, dafür steht der Titel klein in der oberen Leiste
// (erst wenn die große ganz weg ist, sonst liegt die Leiste über ihr). Unterseiten zeigen ihren Titel ohnehin im Kopf, dort kommt nur der Hintergrund;
// unter „Einträge“ bleibt stattdessen das Suchfeld stehen (.suche.haftet).
const titelleiste = document.createElement("div");
titelleiste.id = "titelleiste"; titelleiste.setAttribute("aria-hidden", "true"); titelleiste.innerHTML = "<div><b></b><small></small></div>";
ansicht.after(titelleiste);
function titelleisteSetzen(unter = "") {
  const unterseite = !!$(".kopf > #zurueck");
  $("b", titelleiste).textContent = unterseite ? "" : $(".kopf h1")?.textContent || "";
  $("small", titelleiste).textContent = unterseite ? "" : unter;
  titelleiste.classList.toggle("unterseite", unterseite);
  titelleisteStand(true);
}
let leistenStand = "";
const TITEL_WEG = 50; // so weit gescrollt ist die große Überschrift verschwunden
function titelleisteStand(erzwingen = false) {
  const y = rolle.y, suche = $(".suche");
  const weg = y > (titelleiste.classList.contains("unterseite") ? 6 : TITEL_WEG);
  const stand = `${weg}${!!suche && y > 40}`;
  if (stand === leistenStand && !erzwingen) return;
  leistenStand = stand;
  titelleiste.classList.toggle("an", weg && !suche);
  titelleiste.classList.toggle("klein", weg && !suche);
  suche?.classList.toggle("haftet", y > 40);
}
new MutationObserver(() => titelleisteSetzen()).observe(ansicht, { childList: true });
addEventListener("scroll", () => titelleisteStand(), { passive: true, capture: true }); // capture: „scroll“ von body steigt nicht auf

function unterseite(titel, html) {
  const y = seitenwechsel(titel);
  ansichtNr++;
  S.unterseiteAktiv = null;
  ansicht.innerHTML = `<div class="kopf"><button class="rund" id="zurueck" aria-label="Zurück">‹</button><h1>${esc(titel)}</h1></div>${html}`;
  $("#zurueck").onclick = mehrAnsicht;
  scrollSetzen(y);
  if (y === 0 && SEITEN.stapel.length) hereinschieben();
}
// Neue Seite schiebt sich von rechts herein (wie ein „Push“ in iOS) – nicht beim Zurück, das hat seine eigene Animation
// (die Position allein sagt es nicht: 0 heißt „neu“ oder „zurück zu einer Seite, die ganz oben stand“)
function hereinschieben() {
  if (SEITEN.zurueck || zurueckLaeuft) return;
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  ansicht.classList.remove("schiebt-rein");
  void ansicht.offsetWidth; // Animation neu starten
  ansicht.classList.add("schiebt-rein");
  ansicht.addEventListener("animationend", () => ansicht.classList.remove("schiebt-rein"), { once: true });
}

// ---------------------------------------------------------------- Zurück wie in iOS
// Vom linken Rand nach rechts wischen oder „‹“ antippen: Die Seite gleitet nach rechts weg, darunter liegt die
// vorherige Seite (ihr Abbild aus dem Stapel) leicht versetzt und abgedunkelt. Danach wird sie echt gezeichnet.
const ZURUECK_RAND = 24;
let zurueckLaeuft = false;
function zurueckKnopf() {
  const b = $(".kopf > #zurueck");
  return b && b.onclick && $("#sheet").hidden ? b : null;
}
function vorschauBauen() {
  const oben = SEITEN.stapel[SEITEN.stapel.length - 1];
  const huelle = document.createElement("div");
  huelle.className = "zurueck-vorschau";
  huelle.innerHTML = '<div class="zv-inhalt"></div><div class="zv-dimmer"></div>';
  if (oben?.bild) {
    const k = oben.bild;
    const istUnterseite = !!k.querySelector(".kopf > #zurueck");
    huelle.classList.toggle("unterseite", istUnterseite);
    huelle.classList.toggle("gescrollt", oben.y > (istUnterseite ? 6 : TITEL_WEG));
    k.style.transform = `translateY(${-oben.y}px)`;
    const kopf = k.querySelector(".kopf"); // mitlaufender Kopf der vorherigen Unterseite bleibt oben stehen
    if (kopf?.querySelector("#zurueck")) kopf.style.transform = `translateY(${oben.y}px)`;
    huelle.firstElementChild.appendChild(k);
  }
  document.body.appendChild(huelle); // hinter der echten Seite im DOM: $("#…") findet weiter die echten Elemente
  return huelle;
}
function zurueckSetzen(anteil, v, mitUebergang) {
  const t = mitUebergang ? ".3s cubic-bezier(.2,.8,.2,1)" : "0s";
  ansicht.style.transition = `transform ${t}`;
  ansicht.style.transform = anteil ? `translateX(${(anteil * innerWidth).toFixed(1)}px)` : "translateX(0)";
  if (!v) return;
  const inhalt = v.firstElementChild, dimmer = v.lastElementChild;
  inhalt.style.transition = `transform ${t}`;
  inhalt.style.transform = `translateX(${(-30 * (1 - anteil)).toFixed(2)}%)`;
  dimmer.style.transition = `opacity ${t}`;
  dimmer.style.opacity = String(0.22 * (1 - anteil));
  const mark = v.querySelector(".zv-markiert"); // Markierung der angetippten Zeile blendet mit aus
  if (mark) {
    mark.style.transition = `background-color ${t}, opacity ${t}`;
    if (mark.matches(".mehr-liste button, .eintrag, .vorschlagsliste button, .katzeile, .katzeile-ein")) {
      mark.style.backgroundColor = `color-mix(in srgb, var(--gedrueckt) ${((1 - anteil) * 100).toFixed(1)}%, var(--flaeche))`;
    } else mark.style.opacity = String(1 - 0.65 * (1 - anteil)); // Text-/Symbolknöpfe waren gedimmt
  }
}
const warten = (ms) => new Promise((r) => setTimeout(r, ms));
const naechsterFrame = () => new Promise((r) => requestAnimationFrame(() => r()));
async function zurueckAnimiert(knopf, start = 0) {
  if (zurueckLaeuft) return;
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return knopf.onclick();
  zurueckLaeuft = true;
  const v = $(".zurueck-vorschau") || vorschauBauen();
  try {
    ansicht.classList.add("wird-gezogen");
    zurueckSetzen(start, v, false);
    await naechsterFrame();
    zurueckSetzen(1, v, true);
    await warten(300);
    // Alte Seite ist draußen: unsichtbar die echte vorherige Seite zeichnen, Abbild bleibt solange stehen
    ansicht.style.visibility = "hidden";
    ansicht.classList.remove("wird-gezogen");
    ansicht.style.transition = ansicht.style.transform = "";
    try { await mitFrist(Promise.resolve(knopf.onclick()), 4000); } catch (_) { /* trotzdem aufräumen */ }
    await naechsterFrame(); await naechsterFrame();
  } finally {
    ansicht.style.visibility = "";
    ansicht.classList.remove("wird-gezogen");
    ansicht.style.transition = ansicht.style.transform = "";
    v.remove();
    zurueckLaeuft = false;
  }
}
function zurueckAbbrechen(v) {
  zurueckSetzen(0, v, true);
  setTimeout(() => {
    if (zurueckLaeuft) return;
    ansicht.classList.remove("wird-gezogen");
    ansicht.style.transition = ansicht.style.transform = "";
    v?.remove();
  }, 320);
}
(function zurueckGeste() {
  let start = null, aktiv = false, knopf = null, v = null, spur = [];
  document.addEventListener("touchstart", (ev) => {
    start = null;
    if (zurueckLaeuft || ev.touches.length !== 1) return;
    const t = ev.touches[0];
    if (t.clientX > ZURUECK_RAND || !(knopf = zurueckKnopf())) return;
    start = { x: t.clientX, y: t.clientY }; aktiv = false; spur = [];
  }, { passive: true, capture: true });
  document.addEventListener("touchmove", (ev) => {
    if (!start) return;
    const t = ev.touches[0], dx = t.clientX - start.x, dy = t.clientY - start.y;
    if (!aktiv) {
      if (Math.abs(dx) < 8 && Math.abs(dy) < 8) return;
      if (dx <= 0 || Math.abs(dy) > Math.abs(dx)) { start = null; return; } // senkrecht: normal scrollen
      aktiv = true;
      v = $(".zurueck-vorschau") || vorschauBauen();
      ansicht.classList.add("wird-gezogen");
    }
    ev.preventDefault();
    spur.push([performance.now(), dx]);
    if (spur.length > 5) spur.shift();
    zurueckSetzen(Math.max(0, dx) / innerWidth, v, false);
  }, { passive: false, capture: true });
  const ende = () => {
    if (!start) return;
    const war = aktiv; start = null; aktiv = false;
    if (!war) return;
    const [t0, x0] = spur[0], [t1, x1] = spur[spur.length - 1];
    const tempo = (x1 - x0) / Math.max(1, t1 - t0); // px pro ms
    const anteil = Math.max(0, x1) / innerWidth;
    if (anteil > 0.4 || (tempo > 0.4 && anteil > 0.05)) zurueckAnimiert(knopf, anteil);
    else zurueckAbbrechen(v);
  };
  document.addEventListener("touchend", ende, { capture: true });
  document.addEventListener("touchcancel", ende, { capture: true });
  // „‹“ antippen: gleiche Animation
  document.addEventListener("click", (ev) => {
    const b = ev.target.closest?.(".kopf > #zurueck");
    if (!b || !b.onclick || zurueckLaeuft) return;
    ev.preventDefault(); ev.stopImmediatePropagation();
    zurueckAnimiert(b, 0);
  }, true);
})();

// ---------------------------------------------------------------- Wiederkehrende Ausgaben
const RHYTHMEN = [
  { name: "wöchentlich", tage: 7, min: 5, max: 9, mindest: 4 },
  { name: "alle 2 Wochen", tage: 14, min: 12, max: 16, mindest: 3 },
  { name: "monatlich", tage: 30.44, min: 26, max: 35, mindest: 3 },
  { name: "alle 2 Monate", tage: 60.9, min: 55, max: 67, mindest: 3 },
  { name: "vierteljährlich", tage: 91.3, min: 83, max: 100, mindest: 2 },
  { name: "halbjährlich", tage: 182.6, min: 170, max: 195, mindest: 2 },
  { name: "jährlich", tage: 365.25, min: 350, max: 380, mindest: 2 },
];
const median = (a) => { const s = [...a].sort((x, y) => x - y), m = s.length >> 1; return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2; };
const tageZwischen = (a, b) => Math.round((ausIso(b) - ausIso(a)) / 86400000);
function wkIgnoriert() { const m = S.meta?.einstellungen?.wk_ignoriert; if (Array.isArray(m)) return m; try { return JSON.parse(localStorage.getItem("ausgaben_wk_ignoriert") || "[]"); } catch (_) { return []; } }
function wkIgnorieren(liste) {
  try { localStorage.setItem("ausgaben_wk_ignoriert", JSON.stringify(liste)); } catch (_) { /* egal */ }
  if (S.meta) S.meta.einstellungen.wk_ignoriert = liste;
  api("einstellungen", { method: "PUT", body: { wk_ignoriert: liste } }).catch(() => {});
}

function wiederkehrendErkennen(eintraege, stichtag = null) {
  const gruppen = new Map();
  for (const e of eintraege) {
    if (!(eigen(e) > 0)) continue;
    const name = (e.bezeichnung || e.haendler_roh || "").trim();
    if (!name) continue;
    const schluessel = name.toLowerCase();
    if (!gruppen.has(schluessel)) gruppen.set(schluessel, { name, liste: [] });
    gruppen.get(schluessel).liste.push(e);
  }
  const heute = stichtag || isoTag(new Date());
  const ergebnis = [];
  for (const [schluessel, g] of gruppen) {
    // Mehrere Buchungen am selben Tag zusammenfassen
    const proTag = new Map();
    for (const e of g.liste) { const t = e.datum.slice(0, 10); proTag.set(t, (proTag.get(t) || 0) + eigen(e)); }
    const tage = [...proTag.keys()].sort();
    if (tage.length < 2) continue;
    const betraege = tage.map((t) => proTag.get(t));
    const abstaende = tage.slice(1).map((t, i) => tageZwischen(tage[i], t));
    const mAbstand = median(abstaende);
    const r = RHYTHMEN.find((x) => mAbstand >= x.min && mAbstand <= x.max);
    if (!r || tage.length < r.mindest) continue;
    const passend = abstaende.filter((a) => a >= r.min && a <= r.max).length / abstaende.length;
    if (passend < 0.7) continue;
    // Betrag muss von Buchung zu Buchung weitgehend gleich bleiben (sonst ist es z. B. der Supermarkt).
    // Verglichen wird mit der jeweils vorigen Buchung, damit einzelne Preiserhöhungen (Miete, Abo) nicht stören.
    const mBetrag = median(betraege.slice(-6));
    const stabil = betraege.slice(1).filter((b, i) => Math.abs(b - betraege[i]) <= Math.max(1, betraege[i] * 0.15)).length / (betraege.length - 1);
    if (stabil < 0.7) continue;
    // Nur zwei Buchungen: nur bei nahezu gleichem Betrag, und als "vermutet" markiert
    const sicher = tage.length >= 3;
    if (!sicher && Math.abs(betraege[0] - betraege[1]) > Math.max(0.05, mBetrag * 0.03)) continue;
    const aktuell = median(betraege.slice(-3)); // zuletzt gueltiger Betrag, z. B. nach Mieterhoehung
    const letzter = tage.at(-1);
    const seit = tageZwischen(letzter, heute);
    const aktiv = seit <= r.tage * 1.5 + 5;
    if (!sicher && !aktiv) continue;
    const naechster = isoTag(tagPlus(ausIso(letzter), Math.round(r.tage)));
    const k = kat(g.liste.at(-1).kategorie_id);
    ergebnis.push({
      schluessel, name: g.name, rhythmus: r.name, tage: r.tage, betrag: aktuell,
      schwankend: betraege.slice(-3).some((x) => Math.abs(x - aktuell) > Math.max(0.01, aktuell * 0.01)),
      proMonat: aktuell * 30.44 / r.tage, letzter, naechster, aktiv, anzahl: tage.length,
      erster: tage[0], tagImMonat: r.tage >= 28 ? Math.round(median(tage.map((t) => +t.slice(8, 10)))) : null,
      kategorie: k, sicher, ueberfaellig: aktiv && naechster < heute && seit > r.tage + 5,
    });
  }
  return ergebnis.sort((a, b) => b.proMonat - a.proMonat);
}

// Einträge der letzten zwei Jahre (für die Erkennung wiederkehrender Ausgaben), kurz zwischengespeichert
async function zweiJahreLaden(bisMonat = null) {
  const basis = bisMonat || new Date();
  const von = isoTag(new Date(basis.getFullYear() - 2, basis.getMonth(), 1));
  const c = S._zweiJahre;
  if (c && c.von <= von && Date.now() - c.zeit < 120000) return c.daten.filter((e) => e.datum >= von);
  const alle = [];
  for (let offset = 0; offset < 30000;) {
    const r = await api("eintraege?" + qs({ von, limit: 2000, offset, sortierung: "alt", auswertung: 1 }));
    alle.push(...r.eintraege);
    offset += r.eintraege.length;
    if (!r.eintraege.length || offset >= r.anzahl) break;
  }
  S._zweiJahre = { von, zeit: Date.now(), daten: alle };
  return alle;
}
// „Von Hand fix“ und „ignoriert“ liegen auf dem Server (für den Monatsbericht), lokal als Zwischenspeicher
function wkFix() { const m = S.meta?.einstellungen?.wk_fix; if (Array.isArray(m)) return m; try { return JSON.parse(localStorage.getItem("ausgaben_wk_fix") || "[]"); } catch (_) { return []; } }
function wkFixSetzen(liste) {
  try { localStorage.setItem("ausgaben_wk_fix", JSON.stringify(liste)); } catch (_) { /* egal */ }
  if (S.meta) S.meta.einstellungen.wk_fix = liste;
  api("einstellungen", { method: "PUT", body: { wk_fix: liste } }).catch(() => {});
}
const wkSchluessel = (e) => (e.bezeichnung || e.haendler_roh || "").trim().toLowerCase();
// Am Eintrag gesetzt (1 fix, 0 variabel) geht allem vor; sonst entscheidet die Automatik
const fixGesetzt = (e) => e.fix === 0 || e.fix === 1;
const katFix = (e) => !!kat(e.kategorie_id)?.fix; // Kategorie „immer als Fixkosten zählen“

// ---------------------------------------------------------------- Fix & variabel
// Jahresvergleich: Fix/variabel je Kalenderjahr, bis zu 10 Jahre. Erkennung je Jahr mit Daten aus Vor- und Folgejahr,
// damit z. B. Mieterhöhungen über die Jahre die Zuordnung nicht stören.
async function zehnJahreLaden() {
  const von = `${new Date().getFullYear() - 10}-01-01`;
  const c = S._zehnJahre;
  if (c && Date.now() - c.zeit < 300000) return c.daten;
  const alle = [];
  for (let offset = 0; offset < 100000;) {
    const r = await api("eintraege?" + qs({ von, limit: 2000, offset, sortierung: "alt", auswertung: 1 }));
    alle.push(...r.eintraege);
    offset += r.eintraege.length;
    if (!r.eintraege.length || offset >= r.anzahl) break;
  }
  S._zehnJahre = { zeit: Date.now(), daten: alle };
  return alle;
}
// Zeile unter dem Diagramm nach Tippen auf einen Monat oder ein Jahr
function fvInfo(d, ein, oeffnen, zusatz = "") {
  const rest = ein - d.fx - d.va;
  return `${esc(d.label)}: Fixkosten <b class="zahl">${geld(d.fx)}</b> · Variable Ausgaben <b class="zahl">${geld(d.va)}</b>${ein ? ` · Einnahmen <b class="zahl gut-text">${geld(ein)}</b><br>${rest >= 0
    ? `Übrig: <b class="zahl gut-text">${geld(rest)}</b>` : `Mehr ausgegeben: <b class="zahl" style="color:var(--pruefen)">${geld(-rest)}</b>`}` : ""}${zusatz}${oeffnen ? ' <button class="knopf zweit klein" style="margin-left:6px">Öffnen</button>' : ""}`;
}
const FV_LEGENDE = (mitEin) => `<span class="leise fv-legende"><span><i class="fv-punkt fix"></i>Fixkosten</span> <span><i class="fv-punkt var"></i>Variable Ausgaben</span><span class="fv-legende-ein" ${mitEin ? "" : "hidden"}> <i class="fv-punkt ein"></i>Einnahmen</span></span>`;
async function fvJahresvergleich(f) {
  const nr = fvNr;
  const box = $("#fv-jahre"), jahrEnde = new Date().getFullYear();
  let alle, einJeJahr = new Map();
  // Einnahmen sind Zugabe: ohne sie (z. B. offline) erscheint der Vergleich trotzdem
  const einLaden = api("einnahmen?" + qs({ von: `${jahrEnde - 9}-01-01`, bis: `${jahrEnde}-12-31`, einheit: "jahr" }))
    .then((r) => (einJeJahr = new Map(r.reihe.map((x) => [+x.periode, x.summe])))).catch(() => {});
  try { [alle] = await Promise.all([zehnJahreLaden(), einLaden]); } catch (err) { if (box) box.innerHTML = `<div class="abschnitt">Jahresvergleich</div><div class="block"><div class="leer">${esc(err.message)}</div></div>`; return; }
  if (nr !== fvNr || !$("#fv-jahre")) return; // inzwischen weitergeblättert
  const ignoriert = wkIgnoriert(), manuell = wkFix(), heute = isoTag(new Date()), diesesJahr = new Date().getFullYear();
  const daten = [];
  for (let y = diesesJahr - 9; y <= diesesJahr; y++) {
    const yv = `${y}-01-01`, yb = `${y}-12-31`;
    const fenster = alle.filter((e) => e.datum >= `${y - 1}-01-01` && e.datum <= `${y + 1}-12-31T99`);
    const posten = new Set(wiederkehrendErkennen(fenster, yb < heute ? yb : heute)
      .filter((x) => (x.sicher || x.tage > 150) && !ignoriert.includes(x.schluessel)).map((x) => x.schluessel));
    let fx = 0, va = 0;
    for (const e of fenster) {
      const t = e.datum.slice(0, 10), w = eigen(e);
      if (t < yv || t > yb || w == null) continue;
      const s = wkSchluessel(e);
      if (fixGesetzt(e) ? e.fix : posten.has(s) || manuell.includes(s) || katFix(e)) fx += w; else va += w;
    }
    const laufend = y === diesesJahr;
    daten.push({ jahr: y, label: laufend ? `${y} (bis heute)` : String(y), kurz: String(y), fx, va, ein: Math.max(0, einJeJahr.get(y) || 0), aktiv: y === f.monat.getFullYear(),
      monate: laufend ? new Date().getMonth() + 1 : 12 });
  }
  while (daten.length > 1 && daten[0].fx + daten[0].va + daten[0].ein === 0) daten.shift(); // Jahre vor den ersten Daten weglassen
  const ziel = $("#fv-jahre");
  fvMitAnker(() => { ziel.innerHTML = `<div class="abschnitt">Jahresvergleich</div><div class="block">${FV_LEGENDE(daten.some((d) => d.ein > 0))}
    ${fvDiagramm(daten)}<div class="diagramm-info" id="fv-jinfo">Tippe auf ein Jahr für Details</div></div>`; });
  $$(".fvbar", ziel).forEach((r) => (r.onclick = () => {
    const d = daten[+r.dataset.i];
    $$(".fvbar", ziel).forEach((x) => x.classList.toggle("gewaehlt", x === r));
    $("#fv-jinfo").innerHTML = fvInfo(d, d.ein, !d.aktiv, `<br>Ø pro Monat: ${geld((d.fx + d.va) / d.monate)} ausgegeben${d.ein ? `, ${geld(d.ein / d.monate)} eingenommen` : ""}`);
    $("#fv-jinfo button")?.addEventListener("click", () => {
      const jetzt = new Date();
      f.monat = d.jahr === jetzt.getFullYear() ? new Date(d.jahr, jetzt.getMonth(), 1) : new Date(d.jahr, 11, 1);
      fixVariabelAnsicht(); rolle.zu(0);
    });
  }));
}
// Gestapelte Monatsbalken: unten Fix, oben Variabel, gestrichelt der Durchschnitt
function fvDiagramm(daten) {
  const ios = istIos();
  const ganz = Math.round(Math.max(280, Math.min(728, ansicht.clientWidth - 64))), h = ios ? 184 : 160, unten = 18, oben = 8;
  let max = Math.max(1, ...daten.map((d) => Math.max(d.fx + d.va, d.ein || 0)));
  const achse = ios ? skala(max) : null, b = ios ? ganz - achse.rand : ganz;
  if (achse) max = achse.max;
  const n = daten.length, slot = b / n, breite = Math.max(6, Math.min(30, slot * 0.62));
  const y = (w) => (h - unten - oben) * (w / max);
  const echte = daten.filter((d) => !d.zukunft && d.fx + d.va > 0);
  const mittel = echte.length ? echte.reduce((s, d) => s + d.fx + d.va, 0) / echte.length : 0;
  let svg = `<svg class="diagramm fv-diagramm" viewBox="0 0 ${ganz} ${h}" role="img" aria-label="Fix und variabel je Monat">${achse ? achse.linien((w) => h - unten - y(w), ganz) : ""}`;
  daten.forEach((d, i) => {
    const x = i * slot + (slot - breite) / 2, hf = y(d.fx), hv = y(d.va), basis = h - unten;
    svg += `<g class="fvbar ${d.aktiv ? "gewaehlt" : ""} ${d.zukunft ? "zukunft" : ""}" data-i="${i}">
      <rect class="treffer" x="${(i * slot).toFixed(1)}" y="0" width="${slot.toFixed(1)}" height="${h}" fill="transparent"/>
      ${d.zukunft || d.fx + d.va === 0 ? `<rect class="leer" x="${x.toFixed(1)}" y="${basis - 1.5}" width="${breite.toFixed(1)}" height="1.5" rx="0.75"/>` : ""}
      ${hf > 0 ? `<rect class="fix" x="${x.toFixed(1)}" y="${(basis - hf).toFixed(1)}" width="${breite.toFixed(1)}" height="${hf.toFixed(1)}" rx="${hv > 0 ? 0 : 3}"/>` : ""}
      ${hv > 0 ? `<rect class="var" x="${x.toFixed(1)}" y="${(basis - hf - hv).toFixed(1)}" width="${breite.toFixed(1)}" height="${hv.toFixed(1)}" rx="3"/>` : ""}
      ${hv > 0 && hf > 0 ? `<rect class="var" x="${x.toFixed(1)}" y="${(basis - hf - Math.min(3, hv)).toFixed(1)}" width="${breite.toFixed(1)}" height="${Math.min(3, hv).toFixed(1)}"/>` : ""}
      <title>${esc(d.label)}: Fixkosten ${geld(d.fx)}, variable Ausgaben ${geld(d.va)}</title></g>
      <text x="${(i * slot + slot / 2).toFixed(1)}" y="${h - 4}" text-anchor="middle">${esc(d.kurz)}</text>`;
  });
  if (mittel > 0) svg += `<line class="mittel" x1="0" x2="${b}" y1="${(h - unten - y(mittel)).toFixed(1)}" y2="${(h - unten - y(mittel)).toFixed(1)}"/>`;
  // Einnahmen je Monat als Linie: liegt sie über dem Balken, blieb etwas übrig. Monate ohne Einnahmen unterbrechen sie.
  const punkte = daten.map((d, i) => (d.ein > 0 && !d.zukunft ? [i * slot + slot / 2, h - unten - y(d.ein)] : null));
  let pfad = "";
  punkte.forEach((p, i) => { if (p) pfad += `${punkte[i - 1] ? "L" : "M"}${p[0].toFixed(1)} ${p[1].toFixed(1)} `; });
  if (pfad) svg += `<path class="ein-linie" d="${pfad.trim()}"/>` + punkte.filter(Boolean).map(([x, yy]) => `<circle class="ein-punkt" cx="${x.toFixed(1)}" cy="${yy.toFixed(1)}" r="3"/>`).join("");
  return svg + "</svg>";
}
// Beim Blättern in der Haushaltsbilanz an derselben Stelle bleiben: gemerkt wird, wo die aufgeklappte Kategorie bzw. der
// Abschnitt unter der stehenden Zeitraumzeile lag; nach dem Umbau (auch bei jedem nachgeladenen Teil) liegt er wieder dort.
let fvNr = 0;
function fvMitAnker(umbauen, merker = fvAnker()) {
  umbauen();
  if (!merker) return;
  for (const { anker, oben } of merker) {
    const el = $(`[data-anker="${anker}"]`);
    if (el) { rolle.um(el.getBoundingClientRect().top - oben); return; }
  }
}
function fvAnker() {
  const leiste = $(".fv-fest");
  if (!leiste || rolle.y < 40) return null;
  const rand = leiste.getBoundingClientRect().bottom;
  const alle = $$("[data-anker]").map((el) => ({ el, anker: el.dataset.anker, oben: el.getBoundingClientRect().top, unten: el.getBoundingClientRect().bottom }));
  const offen = alle.filter((x) => x.el.open && x.unten > rand + 40 && x.oben < innerHeight - 160);
  const abschnitte = alle.filter((x) => x.el.tagName !== "DETAILS");
  const i = abschnitte.findLastIndex((x) => x.oben <= rand + 80);
  return [...offen, ...abschnitte.slice(Math.max(0, i)), ...abschnitte.slice(0, Math.max(0, i)).reverse()];
}
function gutschriftBleibt() { try { return JSON.parse(localStorage.getItem("ausgaben_gutschrift_bleibt") || "[]"); } catch (_) { return []; } }
// Hinweis in der Haushaltsbilanz: Kategorie voller Gutschriften zur Einnahme-Kategorie machen
async function alsEinnahme(k, knopf) {
  const setzen = async (werte) => {
    await api(`kategorien/${k.id}`, { method: "PUT", body: werte });
    await metaLaden(); S._zweiJahre = S._zehnJahre = null;
    if (SEITEN.aktuell === FV_SEITE) await fixVariabelAnsicht();
  };
  knopf.disabled = true;
  try {
    await setzen({ einnahme: 1 });
    toast(`„${k.name}“ zählt jetzt als Einnahme`, { label: "Rückgängig", fn: () => setzen({ einnahme: 0, fix: k.fix || 0 }).catch((err) => toast(err.message)) });
  } catch (err) { knopf.disabled = false; toast(err.offline ? "Das geht nur mit Verbindung" : err.message); }
}
const FV_SEITE = "tab:bilanz";
// Oben: Einnahmen und Ausgaben als zwei Säulen. Ein Betrag steht in seinem Teil; ist der zu flach, steht er rechts daneben mit einer Linie
// d = { ein, fix, va, laufend, jahr, monate }; ein: undefined = lädt noch, null = keine Einnahmen erfasst (dann nur die Ausgaben)
function fvKopf(d) {
  const aus = d.fix + d.va, laedt = d.ein === undefined, ohne = d.ein === null, ein = d.ein || 0, rest = ein - aus;
  const fx = Math.max(0, d.fix), va = Math.max(0, d.va), max = Math.max(ein, fx + va, 0.01), heute = d.laufend ? " bis heute" : "";
  const bezug = ein > 0 ? ein : ohne && aus > 0 ? aus : 0; // Anteile an den Einnahmen, ohne Einnahmen an den Ausgaben
  const pz = (n) => (bezug && n >= 0 && n / bezug <= 9.99 ? `${Math.round(n / bezug * 100)} %` : "");
  const minus = !laedt && !ohne && rest < 0;
  const posten = (name, farbe, n) => `<div class="bk-posten"><i class="bk-${farbe}"></i><span>${name}</span><span class="leise">${pz(n)}</span><b class="zahl">${geld(n)}</b></div>`;
  const liste = `<div class="bk-liste">${posten("Fixkosten", "fix", d.fix)}${posten("Variable Ausgaben", "var", d.va)}</div>`;
  const einText = laedt ? "…" : geld(ein);
  const fuss = `${!laedt && !ohne && !ein ? `<p class="leise bk-fuss">${d.laufend ? "Noch keine" : "Keine"} Einnahmen in diesem ${d.jahr ? "Jahr" : "Monat"}</p>` : ""}${d.jahr
    ? `<p class="leise bk-fuss">Ø pro Monat: ${ein ? `Einnahmen ${geld(ein / d.monate)}, ` : ""}Fixkosten ${geld(d.fix / d.monate)}, variabel ${geld(d.va / d.monate)}</p>` : ""}`;
  if (ohne) {
    const breit = (n) => `${(n / max * 100).toFixed(2)}%`;
    return `<div class="leise">Ausgaben${heute}</div><div class="bk-gross zahl">${geld(aus)}</div>
      <div class="bk-balken" aria-hidden="true"><i class="bk-fix" style="width:${breit(fx)}"></i><i class="bk-var" style="width:${breit(va)}"></i></div>${liste}${fuss}`;
  }
  const kopf = `<div class="bk-zwei"><div><div class="leise">Einnahmen</div><div class="bk-summe zahl gut-text">${einText}</div></div>
    <div><div class="leise">Ausgaben</div><div class="bk-summe zahl">${geld(aus)}</div></div></div>`;
  if (max <= 0.01) return kopf + liste + fuss;
  const H = 264, PLATZ = 44, ZEILE = 40; // Höhe der Säulen, Mindesthöhe für Text darin, Höhe einer Beschriftung daneben
  const text = (t) => `<span>${t.name}${pz(t.n) ? `, ${pz(t.n)}` : ""}</span><b class="zahl">${geld(t.n)}</b>`;
  const stueck = (t) => (t.h < 0.5 ? "" : `<div class="${t.klasse}${t.h < 20 ? " flach" : ""}" style="height:${t.h.toFixed(1)}px">${t.h < PLATZ || (t === fehlt && fehltAussen) ? "" : text(t)}</div>`);
  const teil = (klasse, name, n, h = n) => ({ klasse, name, n, h: Math.max(0, h) / max * H });
  const teile = [...(!laedt && rest > 0.004 ? [teil("bk-offen", "Übrig", rest)] : []), teil("bk-var", "Variabel", d.va), teil("bk-fix", "Fixkosten", d.fix)];
  const fehlt = minus ? teil("bk-offen fehlt", "Fehlt", -rest) : null;
  // Beschriftungen daneben: möglichst auf Höhe ihres Teils, ohne sich zu überdecken. Fehlt etwas (linke Säule), stehen
  // sie zwischen den Säulen: „Fehlt“ mit Linie nach links, kleine Ausgaben-Teile mit Linie nach rechts
  let oben = H - teile.reduce((sum, t) => sum + t.h, 0);
  teile.forEach((t) => { t.mitte = oben + t.h / 2; oben += t.h; });
  const kleine = teile.filter((t) => t.h < PLATZ);
  const fehltAussen = !!fehlt && (fehlt.h < PLATZ || kleine.length > 0);
  if (fehlt) fehlt.mitte = fehlt.h / 2;
  const aussen = fehltAussen ? [fehlt, ...kleine] : kleine;
  aussen.forEach((t, i) => { t.y = Math.max(t.mitte - ZEILE / 2, i ? aussen[i - 1].y + ZEILE + 4 : 0); });
  for (let i = aussen.length - 1; i >= 0; i--) aussen[i].y = Math.min(aussen[i].y, i === aussen.length - 1 ? H - ZEILE : aussen[i + 1].y - ZEILE - 4);
  const linien = (liste, spiegeln) => `<svg class="${spiegeln ? "gespiegelt" : ""}" width="18" height="${H}" viewBox="0 0 18 ${H}" aria-hidden="true">${liste.map((t) => {
    const a = Math.min(H - 1.5, Math.max(1.5, t.mitte)).toFixed(1), b = (t.y + ZEILE / 2).toFixed(1);
    return `<path class="${t.klasse}" d="M1 ${a}C10 ${a} 8 ${b} 17 ${b}"/>`;
  }).join("")}</svg>`;
  const daneben = aussen.length ? `<div class="bk-daneben">${fehltAussen ? linien([fehlt]) + linien(kleine, true) : linien(kleine)}${aussen.map((t) =>
    `<div class="${t.klasse}${fehltAussen && t !== fehlt ? " nach-rechts" : ""}" style="top:${t.y.toFixed(1)}px">${text(t)}</div>`).join("")}</div>` : "";
  const rechts = `<div class="bk-saeule">${teile.map(stueck).join("")}</div>`;
  return `<div class="${daneben ? `bk-schmal${fehltAussen ? " bk-mitte" : ""}` : ""}">${kopf}
    <div class="bk-zwei bk-saeulen"><div class="bk-saeule">${fehlt ? stueck(fehlt) : ""}${ein > 0 ? `<div class="bk-ein" style="height:${(ein / max * H).toFixed(1)}px"></div>` : ""}</div>
      ${fehltAussen ? daneben + rechts : rechts + daneben}</div></div>${fuss}`;
}
async function fixVariabelAnsicht() {
  const nr = ++fvNr;
  S.fv = S.fv || { monat: new Date(new Date().getFullYear(), new Date().getMonth(), 1), umlegen: true, einheit: "monat" };
  const f = S.fv;
  const jahr = f.einheit === "jahr";
  const vonD = jahr ? new Date(f.monat.getFullYear(), 0, 1) : f.monat;
  const bisD = jahr ? new Date(f.monat.getFullYear(), 11, 31) : new Date(f.monat.getFullYear(), f.monat.getMonth() + 1, 0);
  const von = isoTag(vonD), bis = isoTag(bisD);
  const laufend = bis >= isoTag(new Date());
  const umlegen = !jahr && f.umlegen; // im Jahr zählen die echten Buchungen
  const monateImZeitraum = jahr ? (laufend ? new Date().getMonth() + 1 : 12) : 1;
  f.offen = f.offen || new Set(); // aufgeklappte Kategorien, bleiben beim Blättern offen
  // Dieselbe Seite, anderer Zeitraum: der alte Inhalt bleibt blass stehen, bis der neue da ist
  const alt = SEITEN.aktuell === FV_SEITE && f.gezeigt === f.einheit ? $("#fv-inhalt") : null;
  const wechsel = SEITEN.aktuell === FV_SEITE && !!f.gezeigt && f.gezeigt !== f.einheit;
  ansicht.innerHTML = `<div class="kopf"><h1>Haushaltsbilanz</h1></div><div class="segment" role="tablist">${["monat", "jahr"].map((e) =>
      `<button data-fe="${e}" class="${f.einheit === e ? "aktiv" : ""}">${e === "monat" ? "Monat" : "Jahr"}</button>`).join("")}</div>
    <div class="zeitraum fv-fest"><button class="rund" id="fv-zurueck" aria-label="Zurück">‹</button>
      ${zeitLabel(jahr ? f.monat.getFullYear() : `${MONATE[f.monat.getMonth()]} ${f.monat.getFullYear()}`, laufend, HEUTE_NAME[f.einheit])}
      <button class="rund" id="fv-vor" aria-label="Weiter" ${laufend ? "disabled" : ""}>›</button></div>
    <div id="fv-inhalt"><div class="leer">Analysiere die Buchungen …</div></div>`;
  if (alt) { $("#fv-inhalt").replaceWith(alt); alt.classList.add("fv-laedt"); }
  if (wechsel) rolle.zu(0);
  f.gezeigt = f.einheit;
  const navi = (n) => {
    const jetzt = new Date(new Date().getFullYear(), new Date().getMonth(), 1);
    const neu = jahr ? new Date(f.monat.getFullYear() + n, f.monat.getMonth(), 1) : new Date(f.monat.getFullYear(), f.monat.getMonth() + n, 1);
    f.monat = neu > jetzt ? jetzt : neu;
    fixVariabelAnsicht();
  };
  $("#zu-heute")?.addEventListener("click", () => { f.monat = new Date(new Date().getFullYear(), new Date().getMonth(), 1); fixVariabelAnsicht(); });
  $("#fv-zurueck").onclick = () => navi(-1);
  $("#fv-vor").onclick = () => navi(1);
  $$("[data-fe]").forEach((b) => (b.onclick = () => { f.einheit = b.dataset.fe; fixVariabelAnsicht(); }));

  const alle = await zweiJahreLaden(new Date(Math.min(+bisD, Date.now())));
  if (nr !== fvNr || !$("#fv-inhalt")) return; // inzwischen weitergeblättert oder andere Seite
  const ignoriert = wkIgnoriert(), manuell = wkFix();
  // Jährliche/halbjährliche Posten kommen in zwei Jahren nur zwei- bis dreimal vor: dann reicht „vermutet“
  const fensterBis = isoTag(new Date(bisD.getFullYear() + 1, bisD.getMonth(), bisD.getDate()));
  const stichtag = bis < isoTag(new Date()) ? bis : isoTag(new Date());
  const posten = wiederkehrendErkennen(alle.filter((e) => e.datum.slice(0, 10) <= fensterBis), stichtag)
    .filter((x) => (x.sicher || x.tage > 150) && !ignoriert.includes(x.schluessel));
  const MONATE_JE = { "alle 2 Monate": 2, vierteljährlich: 3, halbjährlich: 6, jährlich: 12 };
  const monatsanteil = (x) => (MONATE_JE[x.rhythmus] ? x.betrag / MONATE_JE[x.rhythmus] : x.proMonat);
  const postenNach = new Map(posten.map((x) => [x.schluessel, x]));
  const istFix = (e) => fixGesetzt(e) ? !!e.fix : postenNach.has(wkSchluessel(e)) || manuell.includes(wkSchluessel(e)) || katFix(e);
  // Monatsanteil seltener Posten: entfällt, wenn die letzte Buchung bis dahin von Hand variabel ist (sonst zählte sie doppelt)
  const anteilGilt = (x, ende) => alle.findLast((e) => wkSchluessel(e) === x.schluessel && e.datum.slice(0, 10) <= ende)?.fix !== 0;
  const imMonat = alle.filter((e) => e.datum.slice(0, 10) >= von && e.datum.slice(0, 10) <= bis && eigen(e) != null);
  const selten = (x) => x && x.tage > 40; // alle 2 Monate, vierteljährlich, halbjährlich, jährlich

  // Fixe Zeilen: echte Buchungen; seltene Posten wahlweise als Monatsanteil
  const fix = [], variabel = [];
  for (const e of imMonat) {
    if (!istFix(e)) { variabel.push(e); continue; }
    const x = postenNach.get(wkSchluessel(e));
    if (umlegen && selten(x)) continue; // wird unten als Monatsanteil gezählt
    fix.push({ art: "buchung", e, name: e.bezeichnung || e.haendler_roh || "Ohne Bezeichnung", betrag: eigen(e),
      kategorie_id: e.kategorie_id, rhythmus: fixGesetzt(e) && !x ? "am Eintrag gesetzt" : x ? x.rhythmus : katFix(e) && !manuell.includes(wkSchluessel(e)) ? "Kategorie immer fix" : "als fix markiert",
      schluessel: wkSchluessel(e), vonHand: fixGesetzt(e), katFix: !x && !manuell.includes(wkSchluessel(e)) && katFix(e) });
  }
  if (umlegen) {
    for (const x of posten.filter(selten)) {
      const lief = x.erster <= bis && tageZwischen(x.letzter, von) <= x.tage + 10 && anteilGilt(x, bis); // im Monat noch aktiv
      if (!lief) continue;
      const katId = alle.findLast((e) => wkSchluessel(e) === x.schluessel)?.kategorie_id ?? null;
      fix.push({ art: "anteil", name: x.name, betrag: monatsanteil(x), kategorie_id: katId, rhythmus: x.rhythmus, schluessel: x.schluessel, posten: x });
    }
  }
  // Fix/variabel je Monat für das Diagramm (gleiche Regeln wie unten)
  const monatsSummen = (mVon, mBis, mitUmlegen) => {
    let fx = 0, va = 0;
    for (const e of alle) {
      const t = e.datum.slice(0, 10), w = eigen(e);
      if (t < mVon || t > mBis || w == null) continue;
      if (!istFix(e)) { va += w; continue; }
      if (mitUmlegen && selten(postenNach.get(wkSchluessel(e)))) continue;
      fx += w;
    }
    if (mitUmlegen) for (const x of posten.filter(selten)) if (x.erster <= mBis && tageZwischen(x.letzter, mVon) <= x.tage + 10 && anteilGilt(x, mBis)) fx += monatsanteil(x);
    return { fx, va };
  };
  const heuteIso = isoTag(new Date());
  const diagrammMonate = [];
  for (let i = 0; i < 12; i++) {
    const m = jahr ? new Date(vonD.getFullYear(), i, 1) : new Date(f.monat.getFullYear(), f.monat.getMonth() - 11 + i, 1);
    const mVon = isoTag(m), mBis = isoTag(new Date(m.getFullYear(), m.getMonth() + 1, 0));
    const zukunft = mVon > heuteIso;
    diagrammMonate.push({ m, label: `${MONATE[m.getMonth()]} ${m.getFullYear()}`, kurz: MON_KURZ[m.getMonth()], zukunft,
      aktiv: !jahr && i === 11, ...(zukunft ? { fx: 0, va: 0 } : monatsSummen(mVon, mBis, umlegen)) });
  }
  const summe = (l, fn) => l.reduce((s, x) => s + fn(x), 0);
  const fixSumme = summe(fix, (x) => x.betrag), varSumme = summe(variabel, eigen);
  // Im Jahr: je Posten bzw. Bezeichnung eine Zeile statt jeder einzelnen Buchung
  const zusammenfassen = (liste, betragVon, katVon) => {
    const m = new Map();
    for (const x of liste) {
      const e = x.e || x, s = wkSchluessel(e) || `#${e.id}`, k = katVon(x);
      const key = `${k}|${s}`;
      if (!m.has(key)) m.set(key, { art: "summe", name: e.bezeichnung || e.haendler_roh || "Ohne Bezeichnung", schluessel: s, kategorie_id: k, betrag: 0, anzahl: 0, rhythmus: x.rhythmus });
      const z = m.get(key); z.betrag += betragVon(x); z.anzahl += 1;
    }
    return [...m.values()];
  };
  const fixZeilen = jahr ? zusammenfassen(fix, (x) => x.betrag, (x) => x.kategorie_id) : fix;
  const varSummen = jahr ? zusammenfassen(variabel, eigen, (e) => e.kategorie_id) : null;
  const gruppieren = (liste, betragVon) => {
    const m = new Map();
    for (const x of liste) {
      const id = x.kategorie_id ?? x.e?.kategorie_id ?? null;
      if (!m.has(id)) m.set(id, { id, k: kat(id), summe: 0, liste: [] });
      const g = m.get(id); g.summe += betragVon(x); g.liste.push(x);
    }
    return [...m.values()].sort((a, b) => b.summe - a.summe);
  };
  const datum = (t) => ausIso(t).toLocaleDateString("de-DE", { day: "numeric", month: "short" });
  // Anteile an der Summe der Ausgaben ohne Kategorien, die im Zeitraum nur Geld zurückbrachten – sonst kämen Werte wie 999 % heraus
  const nurAusgaben = (gruppen) => summe(gruppen, (g) => Math.max(0, g.summe));
  const gruppeHtml = (g, gesamt, zeilen, typ) => `
    <details class="fv-gruppe" data-anker="${typ}:${g.id}" ${f.offen.has(`${typ}:${g.id}`) ? "open" : ""}>
      <summary class="katzeile">
        <span class="ic" style="${icFarbe(g.k?.farbe || "#9AA3AE")}">${esc(g.k?.icon || "❔")}</span>
        <span><span class="name">${esc(g.k?.name || "Ohne Kategorie")}</span><span class="balken"><i style="width:${gesamt > 0 ? Math.max(1, Math.round(g.summe / gesamt * 100)) : 0}%;background:${g.k?.farbe || "#9AA3AE"}"></i></span></span>
        <span class="wert zahl">${geld(g.summe)}<small>${g.summe < 0 ? "" : `${gesamt > 0 ? Math.round(g.summe / gesamt * 100) : 0} %, `}${g.liste.reduce((n, x) => n + (x.anzahl || 1), 0)}×</small></span>
      </summary>
      <div class="fv-zeilen">${zeilen}</div>
    </details>`;
  const fixGruppen = gruppieren(fixZeilen, (x) => x.betrag), varGruppen = jahr ? gruppieren(varSummen, (x) => x.betrag) : gruppieren(variabel, eigen);
  const fixHtml = fixGruppen.map((g) => gruppeHtml(g, nurAusgaben(fixGruppen), g.liste.sort((a, b) => b.betrag - a.betrag).map((x, i) => `
      <button class="fv-zeile" data-fix="${esc(x.schluessel)}" ${x.e ? `data-id="${x.e.id}"` : ""}>
        <span style="min-width:0;flex:1"><span class="fv-name">${esc(x.name)}</span>
          <small class="leise">${esc(x.rhythmus)}${x.art === "summe" ? ` · ${x.anzahl}× gebucht` : x.art === "anteil" ? ` · ${geld(x.posten.betrag)} ${x.posten.tage > 300 ? "im Jahr" : "je Zahlung"}, Monatsanteil` : ` · ${datum(x.e.datum)}`}</small></span>
        <span class="zahl">${geld(x.betrag)}</span></button>`).join(""), "fix")).join("");
  const varHtml = jahr ? varGruppen.map((g) => gruppeHtml(g, nurAusgaben(varGruppen), g.liste.sort((a, b) => b.betrag - a.betrag).map((x) => `
      <button class="fv-zeile" data-varsumme="${esc(x.schluessel)}" data-k="${x.kategorie_id ?? ""}">
        <span style="min-width:0;flex:1"><span class="fv-name">${esc(x.name)}</span>
          <small class="leise">${x.anzahl}× · Ø ${geld(x.betrag / x.anzahl)}</small></span>
        <span class="zahl">${geld(x.betrag)}</span></button>`).join(""), "var")).join("")
    : varGruppen.map((g) => gruppeHtml(g, nurAusgaben(varGruppen), g.liste.sort((a, b) => b.datum.localeCompare(a.datum)).map((e) => `
      <button class="fv-zeile" data-var="${e.id}">
        <span style="min-width:0;flex:1"><span class="fv-name">${esc(e.bezeichnung || e.haendler_roh || "Ohne Bezeichnung")}</span>
          <small class="leise">${datum(e.datum)}${e.konto ? " · " + esc(e.konto) : ""}</small></span>
        <span class="zahl">${geld(eigen(e))}</span></button>`).join(""), "var")).join("");
  // Ausgaben-Kategorien, in denen fast nur Gutschriften stecken (z. B. „Mieteinnahmen“ ohne den Haken „Einnahme-Kategorie“):
  // Sie werden mit den Ausgaben verrechnet. Einzelne Erstattungen in normalen Kategorien sind davon nicht betroffen.
  const gutschriftKats = [...new Set([...fixGruppen, ...varGruppen].filter((g) => g.k && g.summe < 0).map((g) => g.k))].filter((k) => {
    const l = alle.filter((e) => e.kategorie_id === k.id && e.betrag_eur);
    return l.length >= 3 && l.filter((e) => e.betrag_eur < 0).length >= l.length * 0.9 && !gutschriftBleibt().includes(k.id);
  }).map((k) => ({ k, betrag: -summe([...fixGruppen, ...varGruppen].filter((g) => g.id === k.id), (g) => g.summe) }));
  const gesamt = fixSumme + varSumme;
  const kopfDaten = { ein: einnahmeIds() ? undefined : null, fix: fixSumme, va: varSumme, laufend, jahr, monate: monateImZeitraum };
  const kopfZeichnen = () => { const k = $("#fv-kopf"); if (k) k.innerHTML = fvKopf(kopfDaten); };
  // nachgeladene Teile zeigen bis dahin blass den alten Stand, sonst springt die Seite
  const bisher = (id) => { const el = alt && $(id, alt); return el?.innerHTML ? `<div class="fv-laedt">${el.innerHTML}</div>` : ""; };
  const altEin = bisher("#fv-ein"), altListe = bisher("#fv-ein-liste"), altKarte = bisher("#fv-kopf"), altJahre = bisher("#fv-jahre");
  const inhalt = $("#fv-inhalt");
  fvMitAnker(() => { inhalt.classList.remove("fv-laedt"); inhalt.innerHTML = `
    ${gutschriftKats.map(({ k, betrag }) => `<div class="hinweis" style="display:block"><b>Sind das Einnahmen?</b> In „${esc(k.name)}“ stecken fast nur Gutschriften. Sie zählt bisher als Ausgaben-Kategorie und zieht deine Ausgaben hier um ${geld(betrag)} herunter.
      <div class="knopfreihe" style="margin-top:10px"><button class="knopf klein" data-gk-ein="${k.id}">Ja, Einnahmen</button><button class="knopf zweit klein" data-gk-lassen="${k.id}">So lassen</button></div></div>`).join("")}
    <div class="fv-kopf" id="fv-kopf" data-anker="kacheln">${(einnahmeIds() && altKarte) || fvKopf(kopfDaten)}</div>
    <div id="fv-ein">${altEin}</div>
    <div id="fv-monate" data-anker="monate"><div class="abschnitt">${jahr ? "Pro Monat" : "Letzte 12 Monate"}</div><div class="block">${FV_LEGENDE(false)}
      <div id="fv-diagramm">${fvDiagramm(diagrammMonate)}</div><div class="diagramm-info" id="fv-info">Tippe auf einen Monat für Details</div></div></div>
    ${jahr ? `<div id="fv-jahre" data-anker="jahre">${altJahre || `<div class="abschnitt">Jahresvergleich</div><div class="block">${FV_LEGENDE(false)}<div class="leer">Lade die letzten Jahre …</div></div>`}</div>` : ""}
    <p class="leise" style="font-size:13px;margin:6px 4px">Zusammen ${geld(gesamt)}${laufend ? " bis heute" : ""}${jahr ? `, Ø ${geld(gesamt / monateImZeitraum)} pro Monat${laufend ? ` (${monateImZeitraum} ${monateImZeitraum === 1 ? "Monat" : "Monate"})` : ""}` : umlegen ? ", seltene Fixkosten als Monatsanteil" : ""}.</p>
    ${jahr ? "" : `<div class="mehr-liste">${checkZeile("fv-umlegen", f.umlegen, "Vierteljährliche und jährliche Kosten auf die Monate verteilen")}</div>`}
    <div id="fv-ein-liste">${altListe}</div>
    <div class="abschnitt" data-anker="s-fix">Fixkosten<span class="neben">${geld(fixSumme)}</span></div>
    <div class="block fv-block">${fixHtml || `<div class="leer">Keine Fixkosten in diesem ${jahr ? "Jahr" : "Monat"} erkannt.</div>`}</div>
    <div class="abschnitt" data-anker="s-var">Variable Ausgaben<span class="neben">${geld(varSumme)}</span></div>
    <div class="block fv-block">${varHtml || `<div class="leer">Keine variablen Ausgaben in diesem ${jahr ? "Jahr" : "Monat"}.</div>`}</div>
    <p class="leise" style="font-size:13px;margin:16px 4px">Einnahmen sind alle Einträge aus Einnahme-Kategorien (Mehr → Kategorien). Fixkosten sind Ausgaben, die regelmäßig mit gleicher Bezeichnung und weitgehend gleichem Betrag kommen (wie unter „Wiederkehrende Ausgaben“), dazu alle Einträge aus Kategorien mit „Immer als Fixkosten zählen“ (Mehr → Kategorien). Tippe auf eine Ausgabe, um sie zu öffnen oder anders zuzuordnen.</p>`; });
  if (!inhalt.dataset.klappt) {
    inhalt.dataset.klappt = "1";
    inhalt.addEventListener("toggle", (ev) => { const a = ev.target.dataset?.anker; if (a && ev.target.isConnected) f.offen[ev.target.open ? "add" : "delete"](a); }, true);
  }
  $$("[data-gk-ein]", inhalt).forEach((b) => (b.onclick = () => alsEinnahme(kat(+b.dataset.gkEin), b)));
  $$("[data-gk-lassen]", inhalt).forEach((b) => (b.onclick = () => {
    try { localStorage.setItem("ausgaben_gutschrift_bleibt", JSON.stringify([...gutschriftBleibt(), +b.dataset.gkLassen])); } catch (_) { /* egal */ }
    b.closest(".hinweis").remove();
  }));
  if (jahr) fvJahresvergleich(f);
  // Einnahmen als eigener Abschnitt (gruppiert nach Kategorie, wie Fix und Variabel)
  (async () => {
    const ids = einnahmeIds();
    if (!ids) return;
    let liste = [];
    try {
      for (let offset = 0; offset < 10000;) {
        const r = await api("eintraege?" + qs({ kategorie: ids, von, bis, limit: 2000, offset }));
        liste.push(...r.eintraege); offset += r.eintraege.length;
        if (!r.eintraege.length || offset >= r.anzahl) break;
      }
    } catch (_) { liste = null; }
    const el = $("#fv-ein-liste");
    if (!el || nr !== fvNr) return;
    if (!liste) { fvMitAnker(() => { el.innerHTML = ""; }); return; }
    const wert = (e) => -(e.betrag_eur ?? e.betrag);
    liste = liste.filter((e) => wert(e) > 0);
    const gesamtEin = summe(liste, wert);
    if (!liste.length) { fvMitAnker(() => { el.innerHTML = ""; }); return; }
    const zeilen = jahr ? zusammenfassen(liste, wert, (e) => e.kategorie_id) : liste.map((e) => ({ e, kategorie_id: e.kategorie_id, betrag: wert(e) }));
    const gruppen = gruppieren(zeilen, (x) => x.betrag);
    fvMitAnker(() => { el.innerHTML = `<div class="abschnitt" data-anker="s-ein">Einnahmen<span class="neben gut-text">+${geld(gesamtEin)}</span></div>
      <div class="block fv-block fv-einnahmen">${gruppen.map((g) => gruppeHtml(g, gesamtEin, g.liste.sort((a, b) => (jahr ? b.betrag - a.betrag : b.e.datum.localeCompare(a.e.datum))).map((x) => jahr ? `
        <button class="fv-zeile" data-einsumme="${esc(x.schluessel)}">
          <span style="min-width:0;flex:1"><span class="fv-name">${esc(x.name)}</span><small class="leise">${x.anzahl}× · Ø ${geld(x.betrag / x.anzahl)}</small></span>
          <span class="zahl gut-text">+${geld(x.betrag)}</span></button>` : `
        <button class="fv-zeile" data-ein="${x.e.id}">
          <span style="min-width:0;flex:1"><span class="fv-name">${esc(x.e.bezeichnung || x.e.haendler_roh || "Ohne Bezeichnung")}</span>
            <small class="leise">${datum(x.e.datum)}${x.e.konto ? " · " + esc(x.e.konto) : ""}</small></span>
          <span class="zahl gut-text">+${geld(x.betrag)}</span></button>`).join(""), "ein")).join("")}</div>`; });
    $$("[data-ein]", el).forEach((b) => (b.onclick = () => { const e = liste.find((x) => x.id === +b.dataset.ein); if (e) erfassen(e); }));
    $$("[data-einsumme]", el).forEach((b) => (b.onclick = () => {
      const z = zeilen.find((x) => x.schluessel === b.dataset.einsumme);
      Object.assign(S.suche, { q: `"${z.name}"`, kategorie: "", konto: "", pruefen: false, offen: false, von, bis, sortierung: "" }); tabWechseln("eintraege");
    }));
  })();
  // Einnahmen im Vergleich: was bleibt nach Fixkosten und variablen Ausgaben?
  const einJeMonat = new Map();
  (async () => {
    let ein;
    const dVon = isoTag(diagrammMonate[0].m), dBis = isoTag(new Date(diagrammMonate[11].m.getFullYear(), diagrammMonate[11].m.getMonth() + 1, 0));
    try { [ein] = await Promise.all([api("einnahmen?" + qs({ von: dVon < von ? dVon : von, bis: dBis > bis ? dBis : bis }))]); } catch (_) { if (nr === fvNr) fvMitAnker(() => { kopfDaten.ein = null; kopfZeichnen(); if ($("#fv-ein")) $("#fv-ein").innerHTML = ""; }); return; }
    if (nr !== fvNr) return;
    for (const r of ein.reihe) einJeMonat.set(r.periode, r.summe);
    // Einnahmen-Linie ins Diagramm (nur wenn es in den 12 Monaten Einnahmen gab)
    for (const d of diagrammMonate) d.ein = einJeMonat.get(isoTag(d.m).slice(0, 7)) || 0;
    if (diagrammMonate.some((d) => d.ein > 0) && $("#fv-diagramm")) {
      fvMitAnker(() => {
        $("#fv-diagramm").innerHTML = fvDiagramm(diagrammMonate);
        $("#fv-monate .fv-legende-ein").hidden = false;
      });
      diagrammKlicks();
    }
    const imZeitraum = ein.reihe.filter((r) => r.periode >= von.slice(0, 7) && r.periode <= bis.slice(0, 7)).reduce((x, r) => x + r.summe, 0);
    // Ø der letzten 12 Monate: nur volle Monate mit Einnahmen, Fix/Variabel aus denselben Monaten
    const jetztM = isoTag(new Date()).slice(0, 7);
    const mitEin = diagrammMonate.filter((d) => { const k = isoTag(d.m).slice(0, 7); return k < jetztM && einJeMonat.get(k) > 0; });
    const prozent = (n, ein) => (n / ein > 9.99 ? "" : ` (${Math.round(n / ein * 100)} %)`); // bei fast keinen Einnahmen sagt der Anteil nichts
    const restText = (rest, ein, zusatz = "") => rest >= 0
      ? `Bleibt übrig: <b class="zahl gut-text">${geld(rest)}</b> (${Math.round(rest / ein * 100)} %)${zusatz}`
      : `Mehr ausgegeben als eingenommen: <b class="zahl" style="color:var(--pruefen)">${geld(-rest)}</b>${zusatz}`;
    // Ganz oben: Einnahmen gegen Ausgaben; ohne jede Einnahme im letzten Jahr nur die Ausgaben
    if (!$("#fv-kopf")) return;
    fvMitAnker(() => {
    if (!mitEin.length) $("#fv-ein").innerHTML = "";
    kopfDaten.ein = !imZeitraum && !mitEin.length ? null : Math.max(0, imZeitraum);
    kopfZeichnen();
    if (mitEin.length) {
      const n = mitEin.length;
      const dEin = mitEin.reduce((x, d) => x + einJeMonat.get(isoTag(d.m).slice(0, 7)), 0) / n;
      const dFx = mitEin.reduce((x, d) => x + d.fx, 0) / n, dVa = mitEin.reduce((x, d) => x + d.va, 0) / n;
      $("#fv-ein").innerHTML = `<div class="abschnitt">Ø pro Monat<span class="neben">${n === 1 ? "1 Monat" : n + " Monate"} mit Einnahmen</span></div><div class="block">${(() => {
        const m = Math.max(dEin, dFx + dVa), w = (x) => `${(Math.max(0, x) / m * 100).toFixed(1)}%`;
        return `<div class="bk-schnitt"><span>Einnahmen</span><div class="bk-balken duenn"><i class="bk-ein" style="width:${w(dEin)}"></i></div><b class="zahl gut-text">${geld(dEin)}</b>
          <span>Ausgaben</span><div class="bk-balken duenn"><i class="bk-fix" style="width:${w(dFx)}"></i><i class="bk-var" style="width:${w(dVa)}"></i></div><b class="zahl">${geld(dFx + dVa)}</b></div>`;
      })()}
        <p style="margin:10px 0 0;font-size:15px">${restText(dEin - dFx - dVa, dEin, " im Schnitt")}</p>
        <p class="leise" style="margin:4px 0 0;font-size:14px">Fixkosten ${geld(dFx)}${prozent(dFx, dEin)}, variabel ${geld(dVa)}${prozent(dVa, dEin)}</p></div>`;
    }
    });
  })();
  // nur die Monatsbalken: Der Jahresvergleich darunter hat eigene Klicks
  const diagrammKlicks = () => $$("#fv-diagramm .fvbar").forEach((r) => (r.onclick = () => {
    const d = diagrammMonate[+r.dataset.i];
    $$("#fv-diagramm .fvbar").forEach((x) => x.classList.toggle("gewaehlt", x === r));
    $("#fv-info").innerHTML = fvInfo(d, einJeMonat.get(isoTag(d.m).slice(0, 7)) || 0, !d.zukunft && (jahr || !d.aktiv));
    $("#fv-info button")?.addEventListener("click", () => { f.einheit = "monat"; f.monat = d.m; fixVariabelAnsicht(); });
  }));
  diagrammKlicks();
  $("#fv-umlegen")?.addEventListener("change", (ev) => { f.umlegen = ev.target.checked; fixVariabelAnsicht(); });
  const alleBuchungen = (name) => { sheetSchliessen(); Object.assign(S.suche, { q: name, kategorie: "", konto: "", pruefen: false, offen: false, von: jahr ? von : "", bis: jahr ? bis : "", sortierung: "" }); tabWechseln("eintraege"); };
  const einzelnFix = (id, wert) => fixAendern({ ids: [id] }, wert, async () => { sheetSchliessen(); if (SEITEN.aktuell === FV_SEITE) await fixVariabelAnsicht(); }).catch((err) => toast(err.message));
  const eintragOeffnen = (id) => { const e = alle.find((x) => x.id === id); if (e) { sheetSchliessen(); erfassen(e); } };
  $$("[data-fix]").forEach((b) => (b.onclick = () => {
    const s = b.dataset.fix, x = fixZeilen.find((y) => y.schluessel === s && (!b.dataset.id || String(y.e?.id) === b.dataset.id));
    const manuellFix = manuell.includes(s) && !postenNach.has(s);
    const katGrund = !postenNach.has(s) && !manuell.includes(s) && x.kategorie_id != null && kat(x.kategorie_id)?.fix ? kat(x.kategorie_id) : null;
    sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Schließen</button><h3>${esc(x.name)}</h3><span style="width:60px"></span></div>
      <div class="mehr-liste">
        ${x.e ? `<button id="fv-oeffnen"><span class="ic">✏️</span>Buchung öffnen<span class="rechts zahl">${geld(x.betrag)}</span></button>` : ""}
        <button id="fv-alle"><span class="ic">🔎</span>Alle Buchungen von „${esc(x.name)}“${jahr ? ` in ${f.monat.getFullYear()}` : ""}</button>
        ${x.e ? `<button id="fv-nur"><span class="ic">🛒</span>Nur diese Buchung als variabel zählen</button>` : ""}
        ${x.vonHand ? `<button id="fv-auto"><span class="ic">✨</span>Diese Buchung wieder automatisch</button>` : ""}
        ${x.vonHand && !postenNach.has(s) && !manuell.includes(s) ? "" : katGrund ? `<button id="fv-kat"><span class="ic">${esc(katGrund.icon)}</span>Kategorie „${esc(katGrund.name)}“ bearbeiten</button>`
          : `<button id="fv-variabel" style="color:var(--pruefen)"><span class="ic">↔️</span>„${esc(x.name)}“ nie als Fixkosten zählen</button>`}
      </div>
      ${x.vonHand ? '<p class="leise" style="font-size:13px">Fixkosten: direkt an dieser Buchung gesetzt.</p>' : katGrund ? `<p class="leise" style="font-size:13px">Zählt als fix, weil die Kategorie „${esc(katGrund.name)}“ auf „Immer als Fixkosten zählen“ steht.</p>` : ""}
      ${x.posten || postenNach.get(s) ? `<p class="leise" style="font-size:13px">${esc((x.posten || postenNach.get(s)).rhythmus)}, zuletzt ${geld((x.posten || postenNach.get(s)).betrag)}.</p>` : ""}`);
    $("#fv-oeffnen")?.addEventListener("click", () => eintragOeffnen(x.e.id));
    $("#fv-nur")?.addEventListener("click", () => einzelnFix(x.e.id, "0"));
    $("#fv-auto")?.addEventListener("click", () => einzelnFix(x.e.id, ""));
    $("#fv-alle").onclick = () => alleBuchungen(x.name);
    $("#fv-kat")?.addEventListener("click", () => { sheetSchliessen(); kategorieBearbeiten(katGrund, fixVariabelAnsicht); });
    $("#fv-variabel")?.addEventListener("click", () => {
      if (manuellFix) wkFixSetzen(wkFix().filter((y) => y !== s));
      else wkIgnorieren([...wkIgnoriert(), s]);
      sheetSchliessen(); toast(`„${x.name}“ zählt jetzt als variabel`); fixVariabelAnsicht();
    });
  }));
  $$("[data-varsumme]").forEach((b) => (b.onclick = () => {
    const x = varSummen.find((y) => y.schluessel === b.dataset.varsumme && String(y.kategorie_id ?? "") === b.dataset.k);
    sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Schließen</button><h3>${esc(x.name)}</h3><span style="width:60px"></span></div>
      <div class="mehr-liste">
        <button id="fv-alle"><span class="ic">🔎</span>Alle ${x.anzahl} Buchungen in ${f.monat.getFullYear()}<span class="rechts zahl">${geld(x.betrag)}</span></button>
        ${x.schluessel.startsWith("#") ? "" : `<button id="fv-fix"><span class="ic">📌</span>„${esc(x.name)}“ immer als Fixkosten zählen</button>`}
      </div>`);
    $("#fv-alle").onclick = () => alleBuchungen(x.name);
    $("#fv-fix")?.addEventListener("click", () => {
      wkFixSetzen([...new Set([...wkFix(), x.schluessel])]);
      wkIgnorieren(wkIgnoriert().filter((y) => y !== x.schluessel));
      sheetSchliessen(); toast(`„${x.name}“ zählt jetzt als Fixkosten`); fixVariabelAnsicht();
    });
  }));
  $$("[data-var]").forEach((b) => (b.onclick = () => {
    const e = variabel.find((y) => String(y.id) === b.dataset.var);
    const name = e.bezeichnung || e.haendler_roh || "";
    sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Schließen</button><h3>${esc(name || "Ausgabe")}</h3><span style="width:60px"></span></div>
      <div class="mehr-liste">
        <button id="fv-oeffnen"><span class="ic">✏️</span>Buchung öffnen<span class="rechts zahl">${geld(eigen(e))}</span></button>
        <button id="fv-nur"><span class="ic">📌</span>Nur diese Buchung als Fixkosten zählen</button>
        ${fixGesetzt(e) ? `<button id="fv-auto"><span class="ic">✨</span>Diese Buchung wieder automatisch</button>` : ""}
        ${name ? `<button id="fv-fix"><span class="ic">🔁</span>„${esc(name)}“ immer als Fixkosten zählen</button>` : ""}
      </div>${fixGesetzt(e) ? '<p class="leise" style="font-size:13px">Variabel: direkt an dieser Buchung gesetzt.</p>' : ""}`);
    $("#fv-nur").onclick = () => einzelnFix(e.id, "1");
    $("#fv-auto")?.addEventListener("click", () => einzelnFix(e.id, ""));
    $("#fv-oeffnen").onclick = () => eintragOeffnen(e.id);
    $("#fv-fix")?.addEventListener("click", () => {
      const s = wkSchluessel(e);
      wkFixSetzen([...new Set([...wkFix(), s])]);
      wkIgnorieren(wkIgnoriert().filter((y) => y !== s));
      sheetSchliessen(); toast(`„${name}“ zählt jetzt als Fixkosten`); fixVariabelAnsicht();
    });
  }));
}

async function wiederkehrendAnsicht() {
  S.unterseiteNeu = { titel: "Wiederkehrend", fn: wiederkehrendAnsicht }; // nach Änderungen an einem Eintrag, nicht beim App-Wechsel
  unterseite("Wiederkehrend", '<div class="leer">Analysiere die letzten zwei Jahre …</div>');
  const alle = await zweiJahreLaden();
  const ignoriert = wkIgnoriert();
  const gefunden = wiederkehrendErkennen(alle);
  const sichtbar = gefunden.filter((x) => !ignoriert.includes(x.schluessel));
  const aktiv = sichtbar.filter((x) => x.aktiv && x.sicher), beendet = sichtbar.filter((x) => !x.aktiv);
  const vermutet = sichtbar.filter((x) => x.aktiv && !x.sicher);
  const summeMonat = aktiv.reduce((s, x) => s + x.proMonat, 0);
  const datum = (t) => ausIso(t).toLocaleDateString("de-DE", { day: "numeric", month: "short", year: "2-digit" });
  const zeile = (x) => `<button data-s="${esc(x.schluessel)}">
      <span class="ic" style="${icFarbe(x.kategorie?.farbe || "#9AA3AE")}">${esc(x.kategorie?.icon || "🔁")}</span>
      <span style="min-width:0;flex:1"><span style="display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(x.name)}${x.ueberfaellig ? '<span class="marke pruefen">überfällig</span>' : ""}</span>
        <small class="leise">${esc(x.rhythmus)}${x.tagImMonat ? `, um den ${x.tagImMonat}.` : ""} · ${x.aktiv ? "nächste ca. " + datum(x.naechster) : "zuletzt " + datum(x.letzter)}</small></span>
      <span class="rechts zahl" style="color:var(--tinte)">${x.schwankend ? "ca. " : ""}${geld(x.betrag)}${x.tage !== 30.44 ? `<br><small class="leise">${geld(x.proMonat)}/Monat</small>` : ""}</span>
    </button>`;
  const rhythmusSumme = (name) => aktiv.filter((x) => x.rhythmus === name).reduce((s, x) => s + x.betrag, 0);
  ansicht.innerHTML = `<div class="kopf"><button class="rund" id="zurueck" aria-label="Zurück">‹</button><h1>Wiederkehrend</h1></div>
    <div class="gesamt"><div class="betrag zahl">${esc(geld(summeMonat).split(",")[0])}<small>,${esc(geld(summeMonat).split(",")[1])}</small></div>
      <div class="vergleich">pro Monat für ${aktiv.length} laufende ${aktiv.length === 1 ? "Posten" : "Posten"}, ${geld(summeMonat * 12)} im Jahr</div></div>
    ${rhythmusSumme("jährlich") ? `<p class="leise" style="font-size:13.5px;margin:6px 4px">Davon jährlich fällig: ${geld(rhythmusSumme("jährlich"))}, auf den Monat umgerechnet.</p>` : ""}
    <div class="abschnitt">Laufend</div>
    <div class="mehr-liste">${aktiv.map(zeile).join("") || '<div class="leer">Nichts gefunden.</div>'}</div>
    ${vermutet.length ? `<div class="abschnitt">Vermutlich wiederkehrend (erst zweimal gebucht)</div><div class="mehr-liste">${vermutet.map(zeile).join("")}</div>
      <p class="leise" style="font-size:13px;margin:6px 4px">Zusammen ${geld(vermutet.reduce((s, x) => s + x.proMonat, 0))} pro Monat, nicht in der Summe oben. Einmalige Zufälle wie Geschenke kannst du ausblenden.</p>` : ""}
    ${beendet.length ? `<div class="abschnitt">Nicht mehr gebucht (vermutlich beendet)</div><div class="mehr-liste" style="opacity:.75">${beendet.map(zeile).join("")}</div>` : ""}
    ${ignoriert.length ? `<div style="text-align:center;margin:14px 0"><button class="knopf zweit klein" id="wk-reset">${ignoriert.length} ausgeblendete wieder anzeigen</button></div>` : ""}
    <p class="leise" style="font-size:13px;margin:16px 4px">Erkannt werden Ausgaben mit gleicher Bezeichnung, regelmäßigem Abstand und weitgehend gleichem Betrag, aus den Einträgen der letzten zwei Jahre. Tippe auf einen Posten für alle Buchungen oder zum Ausblenden.</p>`;
  $("#zurueck").onclick = mehrAnsicht;
  $("#wk-reset")?.addEventListener("click", () => { wkIgnorieren([]); wiederkehrendAnsicht(); });
  $$("[data-s]").forEach((b) => (b.onclick = () => {
    const x = gefunden.find((y) => y.schluessel === b.dataset.s);
    sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Schließen</button><h3>${esc(x.name)}</h3><span style="width:60px"></span></div>
      <div class="mehr-liste">
        <div class="zeile">Rhythmus<span class="rechts">${esc(x.rhythmus)}</span></div>
        <div class="zeile">Betrag<span class="rechts zahl">${x.schwankend ? "ca. " : ""}${geld(x.betrag)}</span></div>
        <div class="zeile">Pro Jahr<span class="rechts zahl">${geld(x.proMonat * 12)}</span></div>
        <div class="zeile">Gebucht<span class="rechts">${x.anzahl}× seit ${datum(x.erster)}</span></div>
        <div class="zeile">${x.aktiv ? "Nächste Buchung ca." : "Zuletzt"}<span class="rechts">${datum(x.aktiv ? x.naechster : x.letzter)}</span></div>
      </div>
      <div class="knopfreihe"><button class="knopf" id="wk-alle">Alle Buchungen zeigen</button><button class="knopf zweit" id="wk-weg">Ausblenden</button></div>`);
    $("#wk-alle").onclick = () => {
      sheetSchliessen();
      Object.assign(S.suche, { q: x.name, kategorie: "", konto: "", pruefen: false, offen: false, von: "", bis: "", sortierung: "" });
      tabWechseln("eintraege");
    };
    $("#wk-weg").onclick = () => { wkIgnorieren([...wkIgnoriert(), x.schluessel]); sheetSchliessen(); toast(`${x.name} ausgeblendet`); wiederkehrendAnsicht(); };
  }));
}

const FARBEN = ["#3C8D5A", "#5E9E2F", "#2E9AA6", "#3E8FC2", "#4C6EAD", "#3B5998", "#7A5BC4", "#8E44AD", "#B5527D", "#E07A9B", "#C8463D", "#D9534F", "#D08A2E", "#E0A21B", "#9C6B3E", "#5B6770", "#8A8F98", "#2C7873"];
// Einnahmen: was erfasst und wo angezeigt wird, Einnahme-Kategorien mit ihren Erkennungsbegriffen
// ---------------------------------------------------------------- Vermögen (intern weiterhin „kontostand“)
const KLASSEN = {
  konto: { name: "Verfügbar", icon: "👛", farbe: "#2E9AA6", hilfe: "Geld, an das du sofort kommst: Girokonto, Tagesgeld, Bargeld" },
  anlage: { name: "Angelegt", icon: "📈", farbe: "#7A5BC4", hilfe: "Depot, Festgeld, Bausparer, Altersvorsorge" },
  sachwert: { name: "Sachwerte", icon: "🏠", farbe: "#D08A2E", hilfe: "Haus, Auto, Schmuck: geschätzter heutiger Wert" },
  schuld: { name: "Schulden", icon: "🏦", farbe: "#C8463D", hilfe: "Kredit, Ratenkauf, geliehenes Geld: mindert das Vermögen" },
};
const VM_KEY = "ausgaben_betraege_verdeckt";
// Beträge verschwimmen lassen (nur auf diesem Gerät), z. B. wenn jemand mitschaut
function verdecktSetzen(an) {
  try { if (an === undefined) an = localStorage.getItem(VM_KEY) === "1"; else localStorage.setItem(VM_KEY, an ? "1" : "0"); } catch (_) { an = !!an; }
  document.body.classList.toggle("verdeckt", an);
}
verdecktSetzen();
const monatsname = (jjjjmm) => `${MONATE[+jjjjmm.slice(5, 7) - 1]} ${jjjjmm.slice(0, 4)}`;
const mitPlus = (x) => (x > 0 ? "+" : "") + geld(x);

// Von der Übersicht (S.tab = „kontostand“) oder aus „Mehr“ geöffnet; „‹“ führt dorthin zurück.
async function kontostandAnsicht() {
  const vonUebersicht = S.tab === "kontostand";
  const d = await api("kontostand");
  if (S.tab !== (vonUebersicht ? "kontostand" : "mehr")) return; // inzwischen woanders hin
  const heute = isoTag(new Date());
  const wann = (iso) => iso.slice(0, 10) === heute ? `heute ${iso.slice(11, 16)}` : kurzZeit(iso);
  const fehlen = d.konten.some((k) => k.betrag == null);
  const da = Object.keys(KLASSEN).filter((c) => d.konten.some((k) => k.klasse === c));
  const wert = (c) => d.klassen[c] || 0;
  const besitz = da.filter((c) => c !== "schuld" && wert(c) > 0), summeBesitz = besitz.reduce((s, c) => s + wert(c), 0);
  const zeile = (k) => {
    const symbol = k.hand ? `<span class="ic" style="${icFarbe(KLASSEN[k.klasse].farbe)}">${esc(k.icon || KLASSEN[k.klasse].icon)}</span>`
      : kontoSymbol(S.meta.konten.find((x) => x.id === k.konto_id) || { icon: k.bondora ? "🌱" : "🏦" });
    const schuld = k.klasse === "schuld" && k.hand;
    const unten = (k.betrag == null ? [k.bank, k.grund || "noch nicht abgerufen"]
      : schuld ? [k.betrag === 0 ? "abbezahlt" : "", k.rate && k.betrag ? `${geld(k.rate)} im Monat` : "", k.schuldenfrei ? `abbezahlt etwa ${monatsname(k.schuldenfrei)}` : "", k.rate ? "" : `Stand ${wann(k.abgerufen)}`]
      : [k.bank, k.eigener_name && k.name !== k.eigener_name ? k.name : "", k.hand && k.zins ? `${k.zins.toLocaleString("de-DE")} % Zinsen, eingetragen am ${ausIso(k.basis_tag).toLocaleDateString("de-DE", { day: "numeric", month: "short", year: "numeric" })}` : k.hand ? `Stand ${wann(k.abgerufen)}` : wann(k.abgerufen)]).concat(k.zaehlt ? "" : "zählt nicht mit").filter(Boolean).join(" · ");
    const getilgt = schuld && k.anfang > 0 ? Math.min(100, Math.max(0, (1 + k.betrag / k.anfang) * 100)) : null;
    const gewinn = k.gewinn ? `<br><small class="${k.gewinn > 0 ? "gut-text" : "ks-minus"}" style="font-weight:400">${mitPlus(k.gewinn)}</small>` : "";
    const inhalt = `${symbol}<span style="flex:1;min-width:0;overflow-wrap:anywhere">${esc(k.eigener_name || k.name)}<br><small class="leise">${esc(unten)}</small>
      ${getilgt == null ? "" : `<span class="vm-tilgung"><i><b style="width:${getilgt}%"></b></i><small class="leise">${Math.floor(getilgt)} % getilgt</small></span>`}</span>
      <span class="rechts zahl ks-betrag${k.betrag < 0 && !schuld ? " ks-minus" : ""}" style="text-align:right">${k.betrag == null ? "–" : geld(k.betrag, k.waehrung)}${gewinn}</span>`;
    return k.id ? `<button data-ks="${k.id}" ${k.zaehlt ? "" : 'class="ks-aus"'}>${inhalt}</button>` : `<div class="zeile">${inhalt}</div>`;
  };
  const monate = d.ausgaben_monat && d.summe > 0 ? d.summe / d.ausgaben_monat : 0;
  const reicht = monate >= 24 ? `${Math.floor(monate / 12)} Jahre` : monate >= 1 ? `${Math.floor(monate)} ${monate < 2 ? "Monat" : "Monate"}` : "unter 1 Monat";
  const kachel = (c) => `<div class="fv-kachel"><div class="leise"><i class="vm-punkt" style="background:${KLASSEN[c].farbe}"></i>${KLASSEN[c].name}</div>
      <div class="fv-wert zahl">${geld(wert(c), "EUR", 0)}</div>
      <div class="leise">${c === "schuld" ? (summeBesitz > 0 && wert(c) ? `${Math.round(-wert(c) / summeBesitz * 100)} % des Besitzes` : "&nbsp;")
        : summeBesitz > 0 && wert(c) > 0 ? `${Math.round(wert(c) / summeBesitz * 100)} %` : "&nbsp;"}</div></div>`;
  const knoepfe = `<div class="knopfreihe"><button class="knopf zweit" id="vm-neu">Neuer Posten</button><button class="knopf zweit" id="vm-schuld">Neue Schuld</button></div>`;
  unterseite("Vermögen", !d.konten.length ? `<div class="leer">Hier siehst du alles auf einen Blick: Konten, Depot, Sachwerte und Schulden. Konten kommen von selbst, sobald unter Mehr → Konten & Banken eine Bank eingerichtet ist.</div>${knoepfe}` : `
    <div class="block ks-gesamt vm-kopf"><div class="vm-oben"><span class="leise">Gesamtvermögen</span><button id="vm-auge" aria-label="Beträge verdecken"></button></div>
      <div class="fv-wert zahl${d.gesamt < 0 ? " ks-minus" : ""}" id="vm-wert">${d.anzahl ? geld(d.gesamt) : "–"}</div>
      <div id="vm-delta" class="leise"></div><div id="vm-kurve"></div>
      ${d.anzahl && fehlen ? '<div class="leise">noch nicht alle Konten abgerufen</div>' : ""}</div>
    ${d.konten.some((k) => k.fints) ? '<div class="knopfreihe uw-knoepfe"><button class="knopf" id="vm-umbuchen">Umbuchen</button><button class="knopf zweit" id="vm-ueberweisen">Überweisen</button></div>' : ""}
    ${besitz.length > 1 ? `<div class="band" role="img" aria-label="Aufteilung: ${besitz.map((c) => `${KLASSEN[c].name} ${Math.round(wert(c) / summeBesitz * 100)} %`).join(", ")}">${besitz.map((c) => `<i style="flex-grow:${wert(c)};background:${KLASSEN[c].farbe}"></i>`).join("")}</div>` : ""}
    ${da.length > 1 ? `<div class="fv-kacheln">${da.map(kachel).join("")}</div>` : ""}
    ${monate ? `<div class="block vm-reicht"><span aria-hidden="true">🛟</span><span><b>Reicht für ${monate >= 1 ? "etwa " : ""}${reicht}</b><br><small class="leise">Verfügbares Geld bei <span class="zahl">${geld(d.ausgaben_monat, "EUR", 0)}</span> Ausgaben im Monat (Schnitt der letzten vollen Monate, höchstens 12)</small></span></div>` : ""}
    ${d.konten.some((k) => !k.hand && !k.bondora && !k.depot) ? alleUmsaetzeZeile : ""}
    ${da.map((c) => `<div class="abschnitt vm-abschnitt"><span>${KLASSEN[c].name}</span><span class="zahl">${geld(wert(c))}</span></div><div class="mehr-liste">${d.konten.filter((k) => k.klasse === c).map(zeile).join("")}</div>`).join("")}
    ${knoepfe}
    <div class="knopfreihe"><button class="knopf zweit" id="ks-abrufen">Konten jetzt abrufen</button></div>
    ${d.konten.some((k) => k.bondora) ? "" : '<div class="knopfreihe"><button class="knopf zweit" id="vm-bondora">Bondora verbinden</button></div>'}
    <div class="abschnitt">In der Übersicht zeigen</div>
    <div class="segment" id="vm-uebersicht">${[["verfuegbar", "Verfügbar"], ["gesamt", "Vermögen"], ["aus", "Aus"]].map(([w, t]) => `<button data-w="${w}" class="${d.uebersicht === w ? "aktiv" : ""}">${t}</button>`).join("")}</div>
    <p class="leise" style="font-size:13px;margin:12px 4px">Konten und Depot kommen bei jedem Abruf mit, eigene Posten pflegst du selbst. Schulden mit Monatsrate und Guthaben mit Zinssatz rechnet die App weiter. Beträge in anderen Währungen zählen nicht in die Summen.</p>`);
  if (vonUebersicht) {
    $("#zurueck").onclick = () => tabWechseln("uebersicht");
    $$(".tabs [data-tab]").forEach((b) => b.classList.toggle("aktiv", b.dataset.tab === "uebersicht"));
  }
  S.unterseiteAktiv = kontostandAnsicht;
  if (d.konten.some((k) => !k.hand)) $(".kopf").ziehen = () => allesAktualisieren(kontostandAnsicht);
  $("#vm-neu").onclick = () => postenBearbeiten(null, "sachwert");
  $("#vm-schuld").onclick = () => postenBearbeiten(null, "schuld");
  $("#vm-bondora")?.addEventListener("click", () => { bondoraVon = kontostandAnsicht; bondoraAnmelden(); });
  $("#vm-umbuchen")?.addEventListener("click", () => ueberweisen("umbuchung"));
  $("#vm-ueberweisen")?.addEventListener("click", () => ueberweisen("ueberweisung"));
  $("#ku-alle")?.addEventListener("click", () => alleUmsaetze(kontostandAnsicht));
  if (!d.konten.length) return;
  const auge = $("#vm-auge");
  const augeZeigen = () => {
    const zu = document.body.classList.contains("verdeckt");
    auge.setAttribute("aria-pressed", zu);
    auge.innerHTML = `<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12Z"/><circle cx="12" cy="12" r="3"/>${zu ? '<path d="M4 4l16 16"/>' : ""}</svg>`;
  };
  auge.onclick = () => { verdecktSetzen(!document.body.classList.contains("verdeckt")); augeZeigen(); };
  augeZeigen();
  vermoegenKurve(d);
  $("#ks-abrufen").onclick = async (ev) => {
    const b = ev.currentTarget;
    b.disabled = true; b.textContent = "Wird abgerufen …";
    try { await allesAktualisieren(); } finally { b.disabled = false; b.textContent = "Konten jetzt abrufen"; }
  };
  $$("#vm-uebersicht button").forEach((b) => (b.onclick = async () => {
    try {
      await api("einstellungen", { method: "PUT", body: { kontostand_uebersicht: b.dataset.w } });
      $$("#vm-uebersicht button").forEach((x) => x.classList.toggle("aktiv", x === b));
      await metaLaden();
    } catch (e) { toast(e.message); }
  }));
  $$("[data-ks]").forEach((b) => (b.onclick = () => {
    const k = d.konten.find((x) => x.id === +b.dataset.ks);
    if (k.hand) { postenBearbeiten(k); return; }
    if (k.bondora) { bondoraAnsicht(kontostandAnsicht); return; }
    S.ku = null; kontoUmsaetze(k.id);
  }));
}
// ---------------------------------------------------------------- Umbuchen und Überweisen
// Zahlungsdaten aus Text lesen (Test: tests/test_zahlung.js). Prüfsumme und Länge der IBAN wie in umbuchung.py – beide gleich halten.
const IBAN_LAENGE = { DE: 22, AT: 20, CH: 21, LI: 21, LU: 20, NL: 18, BE: 16, FR: 27, IT: 27, ES: 24, PT: 25, IE: 22, GB: 22, DK: 18, SE: 24, NO: 15,
  FI: 18, EE: 20, LV: 21, LT: 20, PL: 28, CZ: 24, SK: 24, HU: 28, SI: 19, HR: 21, RO: 24, BG: 22, GR: 27, CY: 28, MT: 31, MC: 27, SM: 27 };
const ibanRein = (t) => String(t || "").replace(/[^A-Za-z0-9]/g, "").toUpperCase();
const ibanSchoen = (t) => ibanRein(t).replace(/(.{4})(?=.)/g, "$1 ");
function ibanGueltig(t) {
  const i = ibanRein(t);
  if (IBAN_LAENGE[i.slice(0, 2)] !== i.length || !/^[A-Z]{2}\d{2}/.test(i)) return false;
  let rest = 0;
  for (const z of i.slice(4) + i.slice(0, 4)) for (const c of String(parseInt(z, 36))) rest = (rest * 10 + +c) % 97;
  return rest === 1;
}
// Erste gültige IBAN in einem beliebigen Text, auch mit Leerzeichen
function ibanFinden(text) {
  for (const m of String(text || "").toUpperCase().matchAll(/\b([A-Z]{2})\d{2}/g)) {
    const rest = ibanRein(String(text).slice(m.index, m.index + 60).split(/[\r\n]/)[0]).slice(0, IBAN_LAENGE[m[1]] || 0);
    if (rest && ibanGueltig(rest)) return rest;
  }
  return "";
}
// GiroCode (EPC069-12), BezahlCode (bank://…) oder Text mit einer IBAN → { iban, name, betrag, zweck }; sonst null
function zahlungLesen(text) {
  text = String(text || "").trim();
  const zeilen = text.split(/\r?\n/).map((z) => z.trim());
  if (zeilen[0] === "BCD" && zeilen[3] === "SCT") {
    const b = /^EUR(\d+(?:\.\d{1,2})?)$/.exec(zeilen[7] || "");
    return ibanGueltig(zeilen[6]) ? { iban: ibanRein(zeilen[6]), name: zeilen[5] || "", betrag: b ? +b[1] : null, zweck: zeilen[9] || zeilen[10] || "" } : null;
  }
  if (/^bank:\/\/(singlepayment|instantpayment)/i.test(text)) {
    const p = new URLSearchParams(text.split("?")[1] || ""), iban = p.get("iban") || "";
    const b = parseFloat((p.get("amount") || "").replace(",", "."));
    return ibanGueltig(iban) ? { iban: ibanRein(iban), name: p.get("name") || "", betrag: Number.isFinite(b) ? b : null, zweck: p.get("reason") || p.get("reason1") || "" } : null;
  }
  const iban = ibanFinden(text);
  return iban ? { iban, name: "", betrag: null, zweck: "" } : null;
}
// „2.500“ meint bei Beträgen 2500, nicht 2,50
function euroLesen(text) {
  const t = String(text || "").replace(/[\s€]/g, "");
  return !t ? 0 : /^-?\d{1,3}(\.\d{3})+$/.test(t) ? +t.replace(/\./g, "") : zahlLesen(t);
}
// ---- Ende Zahlungsdaten

// QR-Code mit der Kamera oder aus einem Bild lesen; Ergebnis ist der Text oder null
let qrBibliothek = null;
const qrLaden = () => (qrBibliothek ??= new Promise((ok, nein) => {
  const s = document.createElement("script");
  s.src = `static/jsqr.js?v=${$('script[src*="app.js"]').src.split("v=")[1] || ""}`;
  s.onload = ok; s.onerror = () => { qrBibliothek = null; nein(new Error("Der QR-Leser konnte nicht geladen werden")); };
  document.head.append(s);
}));
function qrAusBild(quelle, b, h, kante) {
  const f = Math.min(1, kante / Math.max(b, h)), c = document.createElement("canvas");
  c.width = Math.round(b * f); c.height = Math.round(h * f);
  const x = c.getContext("2d", { willReadFrequently: true });
  x.drawImage(quelle, 0, 0, c.width, c.height);
  const r = jsQR(x.getImageData(0, 0, c.width, c.height).data, c.width, c.height);
  if (!r) return null;
  const roh = new Uint8Array(r.binaryData); // GiroCodes sind mal UTF-8, mal Latin-1
  try { return new TextDecoder("utf-8", { fatal: true }).decode(roh); } catch (_) { return new TextDecoder("iso-8859-1").decode(roh); }
}
function qrScannen() {
  return new Promise((fertig) => {
    const box = document.createElement("div");
    box.className = "qr-scan";
    box.innerHTML = `<video playsinline muted autoplay></video><div class="qr-rahmen" hidden></div>
      <p class="qr-text">Kamera wird geöffnet …</p>
      <div class="qr-knoepfe"><label class="knopf zweit">Bild auswählen<input type="file" accept="image/*" hidden></label><button type="button" class="knopf zweit" data-weg>Abbrechen</button></div>`;
    document.body.append(box);
    const video = $("video", box), text = $(".qr-text", box);
    let strom = null, zu = false;
    const ende = (wert) => { if (zu) return; zu = true; strom?.getTracks().forEach((t) => t.stop()); box.remove(); fertig(wert); };
    $("[data-weg]", box).onclick = () => ende(null);
    $("input", box).onchange = async (ev) => {
      const datei = ev.target.files[0];
      if (!datei) return;
      const url = URL.createObjectURL(datei);
      try {
        await qrLaden();
        const bild = new Image();
        await new Promise((ok, nein) => { bild.onload = ok; bild.onerror = nein; bild.src = url; });
        for (const kante of [1000, 1800, 600]) {
          const t = qrAusBild(bild, bild.naturalWidth, bild.naturalHeight, kante);
          if (t) { ende(t); return; }
        }
        text.textContent = "In diesem Bild ist kein QR-Code zu erkennen.";
      } catch (_) { text.textContent = "Das Bild konnte nicht gelesen werden."; } finally { URL.revokeObjectURL(url); ev.target.value = ""; }
    };
    (async () => {
      const ohne = () => { video.hidden = true; text.textContent = "Kein Zugriff auf die Kamera. Du kannst ein Foto oder einen Screenshot des QR-Codes auswählen."; };
      if (!navigator.mediaDevices?.getUserMedia) { ohne(); return; }
      try { strom = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment", width: { ideal: 1280 } } }); } catch (_) { ohne(); return; }
      if (zu) { strom.getTracks().forEach((t) => t.stop()); return; }
      try { await qrLaden(); } catch (e) { text.textContent = e.message; return; }
      video.srcObject = strom; video.play().catch(() => {});
      $(".qr-rahmen", box).hidden = false;
      text.textContent = "Halte den QR-Code auf der Rechnung in den Rahmen";
      while (!zu && box.isConnected) {
        if (video.videoWidth) { const t = qrAusBild(video, video.videoWidth, video.videoHeight, 800); if (t) { ende(t); return; } }
        await new Promise((r) => setTimeout(r, 160));
      }
      ende(null);
    })();
  });
}

const UW_TITEL = { umbuchung: "Umbuchen", ueberweisung: "Überweisen" };
const UW_STATUS = { ok: ["Angenommen", "gut-text"], abgelehnt: ["Abgelehnt", "ks-minus"], unklar: ["Unklar", "ks-minus"], abgebrochen: ["Abgebrochen", "leise"], laeuft: ["Läuft", "leise"] };
const uwKopf = (titel, zurueck = false) => `<div class="griff"></div><div class="sheet-kopf"><button ${zurueck ? 'id="uw-zurueck"' : "data-zu"}>${zurueck ? "Zurück" : "Abbrechen"}</button><h3>${titel}</h3><span style="width:60px"></span></div>`;
const uwSymbol = (k, klasse) => kontoSymbol(S.meta.konten.find((x) => x.id === k?.konto_id) || { icon: "🏦" }, klasse);
const uwKonto = (k) => k.bank && k.name !== k.bank ? `${k.bank} · ${ibanKurz(k.iban)}` : ibanKurz(k.iban);
const ibanKurz = (i) => `${i.slice(0, 4)}\u00a0…\u00a0${i.slice(-4)}`;
const UW_ECHTZEIT = "<b>Sofortüberweisung</b> – In Sekunden da, lässt sich nicht zurückholen";
const UW_GESPERRT = "Die Bank erlaubt von diesem Konto keine Überweisungen über diese Schnittstelle", UW_NUR_INTERN = "Von diesem Konto erlaubt die Bank nur Umbuchungen auf eigene Konten";

// art: umbuchung | ueberweisung; ksId: Konto auf der Seite „Vermögen“, von dem das Geld kommen soll
async function ueberweisen(art, ksId = null) {
  if (S.offline) { toast("Dafür brauchst du eine Verbindung"); return; }
  let d;
  try { d = await api("ueberweisen"); } catch (e) { toast(e.message); return; }
  if (!d.quellen.length) { toast("Keine deiner Banken erlaubt Überweisungen über diese App"); return; }
  if (!d.aktiv) { ueberweisenErlauben(() => ueberweisen(art, ksId)); return; }
  if (ksId && art === "ueberweisung" && d.quellen.find((k) => k.ks_id === ksId)?.sepa === false) { toast(UW_NUR_INTERN); return; }
  if (ksId && d.gesperrt.some((k) => k.ks_id === ksId)) { toast(UW_GESPERRT); return; }
  const zuletzt = d.letzte.find((l) => l.art === "umbuchung" && l.status === "ok");
  const quelle = d.quellen.find((k) => k.ks_id === ksId) || d.quellen.find((k) => k.name === zuletzt?.von && k.sepa) || d.quellen.find((k) => k.sepa) || d.quellen[0];
  const ziel = d.ziele.find((k) => k.iban === zuletzt?.iban && k.iban !== quelle.iban) || d.ziele.find((k) => k.iban !== quelle.iban);
  ueberweisenForm(d, { art, von: quelle.iban, nach: ziel?.iban || "", betrag: "", zweck: "", name: "", iban: "", inhaber: null, echtzeit: false });
}
function ueberweisenErlauben(danach) {
  sheetOeffnen(`${uwKopf("Überweisen einschalten")}
    <div class="uw-erklaerung"><p>Damit kann diese App Geld von deinen verbundenen Konten umbuchen und überweisen. Bisher konnte sie nur lesen.</p>
    <ul><li>Freigegeben wird jeder Auftrag bei deiner Bank, wie im Online-Banking: in der Banking-App oder mit einer TAN.</li>
    <li>Manche Banken führen Umbuchungen zwischen eigenen Konten <b>ohne Freigabe</b> aus. Schalte das deshalb nur ein, wenn niemand Fremdes diese App öffnen kann.</li>
    <li>Ausschalten geht jederzeit unter Mehr → Konten & Banken.</li></ul></div>
    <div class="knopfreihe"><button class="knopf" id="uw-an">Einschalten</button></div>`);
  $("#uw-an").onclick = async (ev) => {
    ev.currentTarget.disabled = true;
    try { await api("ueberweisen", { method: "PUT", body: { aktiv: true } }); sheetSchliessen(); danach(); } catch (e) { toast(e.message); sheetSchliessen(); }
  };
}
// Kontenliste als Menü am Knopf; extra: [{ text, fn }] darunter; Konten mit `grund` stehen blass am Ende und sind nicht wählbar
function uwKontoWahl(knopf, titel, liste, gewaehlt, waehlen, extra = []) {
  const tippt = document.activeElement?.matches("input, textarea");
  if (tippt) document.activeElement.blur(); // erst die Tastatur einklappen, sonst sitzt das Menü falsch
  setTimeout(() => {
    if (!knopf.isConnected || $(".blatt.wahl-blatt:not(.abgang)")) return;
    const blatt = zweitesBlatt(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Abbrechen</button><h3>${titel}</h3><span style="width:60px"></span></div>
      <div class="mehr-liste breit">${liste.map((k) => `<button type="button" ${k.grund ? "disabled" : `data-w="${k.iban}"`} class="${k.iban === gewaehlt ? "gewaehlt" : ""}">${uwSymbol(k)}<span style="flex:1;min-width:0">${esc(k.name)}<br><small class="leise">${esc(uwKonto(k))}${k.grund ? `<br>${esc(k.grund)}` : ""}</small></span>
        ${k.betrag != null && !k.grund ? `<span class="rechts zahl">${geld(k.betrag, k.waehrung)}</span>` : ""}</button>`).join("")}${extra.map((x, i) => `<button type="button" data-x="${i}"><span class="ic">＋</span><span style="flex:1;min-width:0">${esc(x.text)}</span></button>`).join("")}</div>`, knopf);
    $$("[data-w]", blatt).forEach((b) => (b.onclick = () => { zweitesBlattZu(); waehlen(b.dataset.w); }));
    $$("[data-x]", blatt).forEach((b) => (b.onclick = () => { zweitesBlattZu(); extra[+b.dataset.x].fn(); }));
  }, tippt && matchMedia("(pointer: coarse)").matches ? 320 : 0);
}
// a: Stand des Formulars, bleibt beim Umschalten und bei „Zurück“ erhalten
function ueberweisenForm(d, a) {
  const um = a.art === "umbuchung";
  const von = () => d.quellen.find((k) => k.iban === a.von), nach = () => d.ziele.find((k) => k.iban === a.nach);
  sheetOeffnen(`${uwKopf(UW_TITEL[a.art])}
    <div class="segment" id="uw-art">${Object.entries(UW_TITEL).map(([w, t]) => `<button data-a="${w}" class="${a.art === w ? "aktiv" : ""}">${t}</button>`).join("")}</div>
    <div class="betragseingabe"><span class="bt-feld"><input id="uw-betrag" inputmode="decimal" placeholder="0,00" autocomplete="off" value="${esc(a.betrag)}" aria-label="Betrag in Euro"></span><span class="uw-euro" aria-hidden="true">€</span></div>
    <div class="uw-konten"><button type="button" class="uw-konto" id="uw-von"></button>${um ? `<button type="button" class="uw-konto" id="uw-nach"></button>
      <button type="button" class="uw-tausch" id="uw-tausch" aria-label="Konten tauschen"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M8 4v15m0 0-4-4m4 4 4-4M16 20V5m0 0-4 4m4-4 4 4"/></svg></button>` : ""}</div>
    ${um ? "" : `<div class="knopfreihe uw-lesen"><button type="button" class="knopf zweit" id="uw-qr">QR-Code</button>${navigator.clipboard?.readText ? '<button type="button" class="knopf zweit" id="uw-einf">Einfügen</button>' : ""}</div>`}
    <div class="gruppe">
      ${um ? `<label class="feld"><span>Kontoinhaber</span><input id="uw-name" autocomplete="off" maxlength="70" placeholder="Name wie bei der Bank"></label>`
    : `<label class="feld"><span>Empfänger</span><input id="uw-name" autocomplete="off" autocorrect="off" spellcheck="false" maxlength="70" value="${esc(a.name)}" placeholder="Name"></label>
      <label class="feld"><span>IBAN</span><input id="uw-iban" autocomplete="off" autocorrect="off" autocapitalize="characters" spellcheck="false" maxlength="42" value="${esc(ibanSchoen(a.iban))}" placeholder="DE…"></label>`}
      <label class="feld"><span>Zweck<i class="nur-klassisch"> (Verwendungszweck)</i></span><input id="uw-zweck" autocomplete="off" maxlength="140" value="${esc(a.zweck)}" placeholder="${um ? "Umbuchung" : "freiwillig"}"></label>
      <div id="uw-echt-box">${checkZeile("uw-echt", a.echtzeit, UW_ECHTZEIT)}</div>
    </div>
    ${um ? "" : '<div id="uw-vor"></div>'}
    <div class="knopfreihe"><button class="knopf" id="uw-weiter">Weiter</button></div>
    ${d.letzte.length ? '<button type="button" class="textknopf" id="uw-letzte" style="font-size:14px;margin:0 4px 10px">Letzte Aufträge …</button>' : ""}`);
  const feld = { betrag: $("#uw-betrag"), name: $("#uw-name"), iban: $("#uw-iban"), zweck: $("#uw-zweck"), echt: $("#uw-echt") };
  const merken = () => {
    a.betrag = feld.betrag.value.trim(); a.zweck = feld.zweck.value.trim(); a.echtzeit = feld.echt.checked;
    if (um) a.inhaber = feld.name.value.trim(); else { a.name = feld.name.value.trim(); a.iban = ibanRein(feld.iban.value); }
  };
  const neu = () => { merken(); ueberweisenForm(d, a); };
  const knopfText = (titel, k) => `${k ? uwSymbol(k) : '<span class="ic">＋</span>'}<span class="uw-mitte"><small class="leise">${titel}</small><b>${esc(k ? k.name : "Konto wählen")}</b>${k ? `<small class="leise">${esc(uwKonto(k))}</small>` : ""}</span>${k?.betrag != null ? `<span class="zahl leise">${geld(k.betrag, k.waehrung)}</span>` : ""}`;
  const zeigen = () => {
    $("#uw-von").innerHTML = knopfText("Von", von());
    const nie = von().echtzeit === false; // null/undefined: noch unbekannt, die Bank sagt es bei der Anmeldung
    feld.echt.disabled = nie;
    if (nie) feld.echt.checked = false;
    $("#uw-echt-box span").innerHTML = checkText(nie ? "<b>Sofortüberweisung</b> – Bietet die Bank für dieses Konto hier nicht an" : UW_ECHTZEIT);
    if (!um) return;
    $("#uw-nach").innerHTML = knopfText("Auf", nach());
    $("#uw-tausch").hidden = !d.quellen.some((k) => k.iban === a.nach); // z. B. Trade Republic kann nur Ziel sein
  };
  zeigen();
  if (um) feld.name.value = a.inhaber ?? nach()?.inhaber ?? d.inhaber;
  if (!a.betrag) setTimeout(() => feld.betrag.isConnected && feld.betrag.focus(), 280);
  $$("#uw-art button").forEach((b) => (b.onclick = () => { 
    if (b.dataset.a === a.art) return;
    if (b.dataset.a === "ueberweisung" && !von().sepa) { // Konto darf nur intern umbuchen (z. B. Tagesgeld)
      const k = d.quellen.find((x) => x.sepa);
      if (!k) { toast("Von deinen Konten erlaubt die Bank nur Umbuchungen auf eigene Konten"); return; }
      merken(); a.von = k.iban;
    } else merken();
    a.art = b.dataset.a; ueberweisenForm(d, a);
  }));
  $("#uw-von").onclick = (ev) => uwKontoWahl(ev.currentTarget, "Von", [...d.quellen.filter((k) => um || k.sepa),
    ...(um ? [] : d.quellen.filter((k) => !k.sepa).map((k) => ({ ...k, grund: "Nur Umbuchungen auf eigene Konten" }))),
    ...d.gesperrt.map((k) => ({ ...k, grund: "Von der Bank nicht freigegeben" }))], a.von, (i) => {
    if (i === a.nach) a.nach = d.quellen.some((k) => k.iban === a.von) ? a.von : ""; // dasselbe Konto gewählt: tauschen
    a.von = i; zeigen();
  });
  if (um) {
    const zielWaehlen = (i) => { a.nach = i; feld.name.value = nach()?.inhaber || feld.name.value; zeigen(); };
    $("#uw-nach").onclick = (ev) => {
      const hinzu = (vor) => { merken(); eigenesKonto(d, vor, (neueDaten, iban) => { a.inhaber = null; if (iban) a.nach = iban; ueberweisenForm(neueDaten, a); }); };
      uwKontoWahl(ev.currentTarget, "Auf", d.ziele.filter((k) => k.iban !== a.von), a.nach, zielWaehlen, [
        ...(d.tr_fehlt ? [{ text: "Trade Republic (IBAN eintragen)", fn: () => hinzu("Trade Republic") }] : []),
        { text: "Weiteres eigenes Konto", fn: () => hinzu("") }]);
    };
    $("#uw-tausch").onclick = () => { [a.von, a.nach] = [a.nach, a.von]; feld.name.value = nach()?.inhaber || feld.name.value; zeigen(); };
  } else {
    const uebernehmen = (z) => {
      if (!z) { toast("Darin steckt keine gültige IBAN"); return; }
      feld.iban.value = ibanSchoen(z.iban);
      const bekannt = d.empfaenger.find((e) => e.iban === z.iban);
      if (z.name || bekannt) feld.name.value = (z.name || bekannt.name).slice(0, 70);
      if (z.betrag) feld.betrag.value = z.betrag.toFixed(2).replace(".", ",");
      if (z.zweck) feld.zweck.value = z.zweck.slice(0, 140);
      vorschlaege();
    };
    $("#uw-qr").onclick = async () => { document.activeElement?.blur(); const t = await qrScannen(); if (t != null) { const z = zahlungLesen(t); if (z) uebernehmen(z); else toast("Das ist kein QR-Code für eine Überweisung"); } };
    $("#uw-einf")?.addEventListener("click", async () => { try { uebernehmen(zahlungLesen(await navigator.clipboard.readText())); } catch (_) { toast("Die Zwischenablage konnte nicht gelesen werden – halte das IBAN-Feld gedrückt und wähle „Einsetzen“"); } });
    feld.iban.onpaste = (ev) => { const z = zahlungLesen(ev.clipboardData?.getData("text")); if (z) { ev.preventDefault(); uebernehmen(z); } };
    feld.iban.oninput = () => { // in Viererblöcken, aber nur beim Tippen am Ende (sonst springt die Schreibmarke)
      if (feld.iban.selectionStart === feld.iban.value.length) feld.iban.value = ibanSchoen(feld.iban.value);
      vorschlaege();
    };
    const vorschlaege = () => {
      const q = feld.name.value.trim().toLowerCase(), i = ibanRein(feld.iban.value);
      const l = i ? [] : d.empfaenger.filter((e) => !q || e.name.toLowerCase().includes(q)).slice(0, 3);
      $("#uw-vor").innerHTML = l.length ? `<div class="vorschlagsliste">${l.map((e) => `<button type="button" data-i="${e.iban}"><span style="min-width:0;overflow-wrap:anywhere">${esc(e.name)}</span><span class="rechts" style="white-space:nowrap">${ibanKurz(e.iban)}</span></button>`).join("")}</div>`
        : i.length >= 15 && !ibanGueltig(i) ? '<p class="vorschlag-leer" style="color:var(--pruefen)">Diese IBAN stimmt noch nicht.</p>' : "";
      $$("#uw-vor [data-i]").forEach((b) => (b.onclick = () => uebernehmen({ iban: b.dataset.i, name: d.empfaenger.find((e) => e.iban === b.dataset.i).name })));
    };
    feld.name.oninput = vorschlaege;
    vorschlaege();
  }
  $("#uw-letzte")?.addEventListener("click", () => { merken(); letzteAuftraege(d, () => ueberweisenForm(d, a)); });
  $("#uw-weiter").onclick = async (ev) => {
    const knopf = ev.currentTarget;
    merken();
    const betrag = euroLesen(a.betrag);
    if (!Number.isFinite(betrag) || betrag <= 0) { toast("Bitte einen Betrag eingeben"); feld.betrag.focus(); return; }
    if (um && !nach()) { toast("Bitte wählen, auf welches Konto das Geld soll"); return; }
    knopf.disabled = true;
    try {
      const k = von(), body = { kennung: neueRef(), art: a.art, bank_id: k.bank_id, von: k.schluessel, iban: um ? a.nach : a.iban,
        name: um ? a.inhaber : a.name, betrag: betrag.toFixed(2), zweck: a.zweck, echtzeit: a.echtzeit };
      const p = await api("ueberweisen/pruefen", { method: "POST", body, zeitlimit: 15000 });
      ueberweisenBestaetigen(d, a, k, body, p);
    } catch (e) { toast(e.message); knopf.disabled = false; }
  };
}
function ueberweisenBestaetigen(d, a, von, body, p) {
  const um = a.art === "umbuchung", ziel = d.ziele.find((k) => k.iban === p.iban), betrag = +p.betrag;
  const zeile = (t, w, klasse = "") => `<div class="zeile"><span class="leise">${t}</span><span class="rechts uw-wert ${klasse}">${w}</span></div>`;
  const warnungen = [
    von.betrag != null && von.waehrung === "EUR" && betrag > von.betrag ? `Auf dem Konto waren beim letzten Abruf nur ${geld(von.betrag)}.` : "",
    p.doppelt ? `Denselben Betrag hast du am ${kurzZeit(p.doppelt.erstellt)} schon an diese IBAN ${p.doppelt.status === "ok" ? "überwiesen" : "geschickt, der Ausgang ist unklar"}.` : ""].filter(Boolean);
  sheetOeffnen(`${uwKopf("Prüfen", true)}
    <div class="uw-summe zahl">${geld(betrag)}</div>
    ${warnungen.map((w) => `<div class="hinweis"><span><b>Achtung</b><br>${esc(w)}</span></div>`).join("")}
    <div class="mehr-liste uw-pruefen">
      ${zeile("Von", `${esc(von.name)}<br><small class="leise">${esc(ibanKurz(von.iban))}</small>`)}
      ${zeile(um ? "Auf" : "An", `${um && ziel ? `${esc(ziel.name)}<br>` : ""}${um && ziel ? `<small class="leise">${esc(p.name)}</small>` : esc(p.name)}`)}
      ${zeile("IBAN", ibanSchoen(p.iban), "zahl uw-iban")}
      ${zeile("Zweck", esc(p.zweck))}
      ${zeile("Ausführung", p.echtzeit ? "Sofortüberweisung (Echtzeit)" : "Normal, meist am nächsten Bankarbeitstag")}
    </div>
    ${von.pin_gespeichert ? "" : '<label class="feld"><span>PIN fürs Online-Banking (wird nicht gespeichert)</span><input type="password" id="uw-pin" autocomplete="current-password"></label>'}
    <div class="knopfreihe"><button class="knopf" id="uw-los">${um ? "Jetzt umbuchen" : "Jetzt überweisen"}</button></div>
    <p class="leise" style="font-size:13px;margin:12px 4px">Danach gibst du den Auftrag bei ${esc(von.bank)} frei. Manche Banken fragen zweimal: einmal für die Anmeldung, einmal für den Auftrag.</p>`);
  $("#uw-zurueck").onclick = () => ueberweisenForm(d, a);
  $("#uw-los").onclick = async (ev) => {
    const knopf = ev.currentTarget, pin = $("#uw-pin")?.value;
    if ($("#uw-pin") && !pin) { $("#uw-pin").focus(); return; }
    knopf.disabled = true;
    try {
      // body.kennung bleibt gleich: Ein zweiter Tipp nach einer Unterbrechung startet nie einen zweiten Auftrag
      const status = await api("ueberweisen", { method: "POST", body: { ...body, ...(pin ? { pin } : {}) }, zeitlimit: 30000 });
      abrufBlatt({ banken: [{ id: von.bank_id, name: von.bank }], einzeln: true, titel: um ? "Umbuchung" : "Überweisung", starten: () => Promise.resolve(status), danach: neuZeichnen });
    } catch (e) { toast(e.offline ? "Keine Antwort. Tippe noch einmal, der Auftrag wird nicht doppelt gesendet." : e.message); knopf.disabled = false; }
  };
}
// Eigenes Konto, das nicht mit der App verbunden ist (z. B. Trade Republic, Tagesgeld): nur Ziel
function eigenesKonto(d, name, danach) {
  const gemerkt = d.ziele.filter((k) => k.gemerkt);
  sheetOeffnen(`${uwKopf("Eigenes Konto", true)}
    <div class="gruppe"><label class="feld"><span>Name</span><input id="ek-name" autocomplete="off" maxlength="60" value="${esc(name)}" placeholder="z. B. Tagesgeld"></label>
      <label class="feld"><span>IBAN</span><input id="ek-iban" autocomplete="off" autocorrect="off" autocapitalize="characters" spellcheck="false" maxlength="42" placeholder="DE…"></label>
      <label class="feld"><span>Kontoinhaber</span><input id="ek-inhaber" autocomplete="off" maxlength="70" value="${esc(d.inhaber)}" placeholder="Name wie bei der Bank"></label></div>
    <p class="leise" style="font-size:13px;margin:8px 4px 12px">${name === "Trade Republic" ? "Die IBAN steht in der Trade-Republic-App bei deinen Kontodaten. " : ""}Überweisungen auf dieses Konto zählen als Umbuchung, nicht als Ausgabe.</p>
    <div class="knopfreihe"><button class="knopf" id="ek-ok">Sichern</button></div>
    ${gemerkt.length ? `<div class="abschnitt">Gemerkte Konten</div><div class="mehr-liste">${gemerkt.map((k) => `<div class="zeile"><span style="flex:1;min-width:0">${esc(k.name)}<br><small class="leise">${esc(ibanKurz(k.iban))}</small></span><button type="button" class="textknopf ek-weg" data-weg="${k.iban}">Entfernen</button></div>`).join("")}</div>` : ""}`);
  $("#uw-zurueck").onclick = () => danach(d, null);
  $("#ek-iban").oninput = (ev) => { const f = ev.target; if (f.selectionStart === f.value.length) f.value = ibanSchoen(f.value); };
  setTimeout(() => $(name ? "#ek-iban" : "#ek-name")?.focus(), 280);
  $("#ek-ok").onclick = async (ev) => {
    const knopf = ev.currentTarget, iban = ibanRein($("#ek-iban").value);
    if (!ibanGueltig(iban)) { toast("Die IBAN stimmt nicht – bitte noch einmal vergleichen"); return; }
    knopf.disabled = true;
    try { danach(await api("ueberweisen/konten", { method: "POST", body: { iban, name: $("#ek-name").value, inhaber: $("#ek-inhaber").value } }), iban); } catch (e) { toast(e.message); knopf.disabled = false; }
  };
  $$("[data-weg]").forEach((b) => (b.onclick = async () => {
    try { eigenesKonto(await api(`ueberweisen/konten/${b.dataset.weg}`, { method: "DELETE" }), name, danach); } catch (e) { toast(e.message); }
  }));
}
function letzteAuftraege(d, zurueck) {
  sheetOeffnen(`${uwKopf("Letzte Aufträge", true)}
    <div class="mehr-liste">${d.letzte.map((l) => `<div class="zeile"><span style="flex:1;min-width:0;overflow-wrap:anywhere">${esc(l.ziel || l.name)}<br><small class="leise">${esc([kurzZeit(l.erstellt), l.von && `von ${l.von}`, l.zweck].filter(Boolean).join(" · "))}</small>
      ${["ok", "laeuft"].includes(l.status) ? "" : `<br><small class="leise">${esc(l.meldung)}</small>`}</span>
      <span class="rechts zahl" style="white-space:nowrap">${geld(l.betrag)}<br><small class="${UW_STATUS[l.status][1]}">${UW_STATUS[l.status][0]}</small></span></div>`).join("")}</div>
    <p class="leise" style="font-size:13px;margin:12px 4px">„Angenommen“ heißt: Die Bank hat den Auftrag bestätigt. Gebucht ist er, sobald er im Umsatz des Kontos steht.</p>`);
  $("#uw-zurueck").onclick = zurueck;
}

// Verlauf des Gesamtvermögens
function vermoegenKurve(d) {
  const delta = $("#vm-delta"), kopf = $("#vm-wert");
  const punkte = d.verlauf.map((p) => ({ ...p, wert: p.konto + p.anlage + p.sachwert + p.schuld, zeit: +ausIso(p.tag) }));
  if (punkte.length < 2) { delta.textContent = "Die Verlaufskurve wächst ab jetzt mit jedem Tag."; return; }
  werteKurve($("#vm-kurve"), punkte, {
    titel: "Verlauf des Vermögens", merker: "vmBereich",
    zeigen: (p, tag) => { kopf.textContent = geld(p.wert); delta.textContent = tag; },
    ruhe: (erste, letzte, seit) => {
      const teile = Object.keys(KLASSEN).map((c) => [c, letzte[c] - erste[c]]).filter(([, v]) => Math.abs(v) >= 0.5);
      kopf.textContent = geld(d.gesamt);
      delta.innerHTML = veraenderung(letzte.wert - erste.wert, seit)
        + (teile.length > 1 ? `<br><small>${teile.map(([c, v]) => `${KLASSEN[c].name} <span class="zahl">${v > 0 ? "+" : ""}${geld(v, "EUR", 0)}</span>`).join(" · ")}</small>` : "");
    },
  });
}
const veraenderung = (diff, seit) => `<span class="zahl ${diff > 0 ? "gut-text" : diff < 0 ? "ks-minus" : ""}">${mitPlus(diff)}</span> seit ${seit}`;
// Kurve mit wählbarem Zeitraum; Finger oder Maus darauf zeigt den Wert an diesem Tag. punkte: [{ zeit, wert }]
let kurvenNr = 0;
function werteKurve(box, punkte, { titel, merker, zeigen, ruhe }) {
  const nr = ++kurvenNr;
  const bereiche = [["30", "1 M"], ["91", "3 M"], ["365", "1 J"], ["1826", "5 J"], ["", "Alles"]].filter(([t]) => !t || punkte[0].zeit < +tagPlus(new Date(), -t));
  if (!bereiche.some(([t]) => t === S[merker])) S[merker] = "";
  const B = 340, H = 96, R = 6;
  const zeichnen = () => {
    const ab = S[merker] ? +tagPlus(new Date(), -S[merker]) : 0;
    let l = punkte.filter((p) => p.zeit >= ab);
    if (l.length < 2) l = punkte.slice(-2);
    const erste = l[0], letzte = l.at(-1);
    const min = Math.min(...l.map((p) => p.wert)), max = Math.max(...l.map((p) => p.wert)), spanne = max - min || 1;
    const x = (p) => (p.zeit - erste.zeit) / (letzte.zeit - erste.zeit) * B, y = (p) => max === min ? H / 2 : H - R - (p.wert - min) / spanne * (H - 2 * R);
    const linie = l.map((p, i) => `${i ? "L" : "M"}${x(p).toFixed(1)} ${y(p).toFixed(1)}`).join("");
    const tag = (p) => new Date(p.zeit).toLocaleDateString("de-DE", { day: "numeric", month: "short", year: "numeric" });
    box.innerHTML = `<div class="vm-flaeche"><svg viewBox="0 0 ${B} ${H}" preserveAspectRatio="none" role="img" aria-label="${esc(titel)} seit ${tag(erste)}">
        <defs><linearGradient id="vm-verlauf-${nr}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="var(--akzent)" stop-opacity=".28"/><stop offset="1" stop-color="var(--akzent)" stop-opacity="0"/></linearGradient></defs>
        <path d="${linie}L${B} ${H}L0 ${H}Z" fill="url(#vm-verlauf-${nr})"/><path d="${linie}" class="vm-linie"/></svg><i class="vm-marke" hidden></i></div>
      ${bereiche.length > 1 ? `<div class="segment">${bereiche.map(([t, n]) => `<button data-t="${t}" class="${S[merker] === t ? "aktiv" : ""}">${n}</button>`).join("")}</div>` : ""}`;
    $$("[data-t]", box).forEach((b) => (b.onclick = () => { S[merker] = b.dataset.t; zeichnen(); }));
    const flaeche = $(".vm-flaeche", box), marke = $(".vm-marke", box);
    const beruehrt = (ev) => {
      const r = flaeche.getBoundingClientRect(), px = (ev.clientX - r.left) / r.width * B;
      const p = l.reduce((a, b) => Math.abs(x(b) - px) < Math.abs(x(a) - px) ? b : a);
      marke.hidden = false; marke.style.left = `${x(p) / B * 100}%`; marke.style.top = `${y(p) / H * 100}%`;
      zeigen(p, tag(p));
    };
    const weg = () => { marke.hidden = true; ruhe(erste, letzte, tag(erste)); };
    flaeche.onpointerdown = flaeche.onpointermove = beruehrt;
    flaeche.onpointerleave = flaeche.onpointercancel = weg;
    flaeche.onpointerup = (ev) => { if (ev.pointerType !== "mouse") weg(); };
    weg();
  };
  zeichnen();
}
// Verlauf eines einzelnen Anlage-Kontos in `box`; `neu` zeichnet die Seite nach dem Nachladen (nur Depot) neu
async function kontoVerlauf(box, k, neu) {
  let v;
  try { v = await api(`kontostand/${k.id}/verlauf`); } catch (e) { if (box.isConnected) box.innerHTML = `<div class="leise">${esc(e.message)}</div>`; return; }
  if (!box.isConnected) return;
  const punkte = v.punkte.map(([t, wert]) => ({ zeit: +ausIso(t), wert }));
  const lang = (iso) => ausIso(iso.slice(0, 10)).toLocaleDateString("de-DE", { day: "numeric", month: "long", year: "numeric" });
  const hinweis = !v.depot ? "" : v.geschaetzt
    ? `Vor dem ${lang(v.echt_ab)} ungefähr nachgerechnet aus deinen Käufen und Verkäufen und den damaligen Kursen.${v.ohne_kurse ? ` ${v.ohne_kurse === 1 ? "Für ein Wertpapier" : `Für ${v.ohne_kurse} Wertpapiere`} gab es keinen Kursverlauf.` : ""}${v.unklar ? ` Bei ${v.unklar === 1 ? "einem Wertpapier war der Kauf" : `${v.unklar} Wertpapieren war der Kauf`} nicht zu finden, dieser Teil fehlt in der Kurve.` : ""} Zwischen Verkauf und nächstem Kauf liegt das Geld auf dem Guthaben, dann sinkt die Kurve.`
    : "Die App kennt den Depotwert erst seit dem ersten Abruf. Die Zeit davor kann sie aus deinen Käufen und den damaligen Kursen ungefähr nachrechnen.";
  box.innerHTML = `${punkte.length > 1 ? '<div class="kv-delta"></div><div class="kv-kurve"></div>' : '<div class="leise">Die Kurve erscheint, sobald Werte von zwei Tagen da sind.</div>'}
    ${hinweis ? `<p class="leise kv-hinweis">${hinweis}</p><button class="knopf zweit klein kv-laden">${v.geschaetzt ? "Neu berechnen" : "Früheren Verlauf laden"}</button>` : ""}`;
  $(".kv-laden", box)?.addEventListener("click", (ev) => trUmsaetzeLaden(ev.currentTarget, neu, "depot"));
  if (punkte.length < 2) return;
  const delta = $(".kv-delta", box);
  werteKurve($(".kv-kurve", box), punkte, {
    titel: `Verlauf ${k.eigener_name || k.name}`, merker: "kvBereich",
    zeigen: (p, tag) => { delta.innerHTML = `<b class="zahl">${geld(p.wert, k.waehrung)}</b> am ${tag}<br><small>&nbsp;</small>`; },
    ruhe: (erste, letzte, seit) => { delta.innerHTML = `${veraenderung(letzte.wert - erste.wert, seit)}<br><small>mit ${v.depot ? "Käufen und Verkäufen" : "Ein- und Auszahlungen"}</small>`; },
  });
}
// Bondora Go & Grow: Anmeldung wie auf der Webseite, nur lesen (Server: bondora.py)
let bondoraVon = null; // Seite, zu der „‹“ führt
async function bondoraAnsicht(von) {
  if (typeof von === "function") bondoraVon = von;
  const zurueck = bondoraVon || kontostandAnsicht;
  const nr = ansichtNr, b = await api("bondora");
  if (nr !== ansichtNr) return; // inzwischen woanders hin
  if (!b.eingerichtet) { zurueck(); return; }
  const liste = (await api("kontostand")).konten.filter((k) => k.bondora);
  if (nr !== ansichtNr) return;
  const wert = b.konten.reduce((s, k) => s + k.wert, 0), ertrag = b.konten.reduce((s, k) => s + k.ertrag, 0);
  const zeile = (k) => {
    const x = b.konten.find((y) => y.id === k.id) || {};
    return `<button data-bo="${k.id}" ${k.zaehlt ? "" : 'class="ks-aus"'}><span style="flex:1;min-width:0;overflow-wrap:anywhere">${esc(k.eigener_name || k.name)}<br><small class="leise">${x.zins ? `bis ${x.zins.toLocaleString("de-DE")} % im Jahr` : ""}${k.zaehlt ? "" : " · zählt nicht mit"}</small></span>
      <span class="rechts zahl ks-betrag" style="text-align:right">${geld(k.betrag)}<br><small class="leise" style="font-weight:400">${geld(x.einzahlungen || 0)} eingezahlt</small></span></button>`;
  };
  unterseite("Bondora", `
    ${b.meldung ? `<div class="hinweis" style="display:block"><b>${b.haelt ? "Abruf angehalten." : "Abruf hat nicht geklappt."}</b> ${esc(b.meldung)}</div>` : ""}
    ${b.doppelt.map((x) => `<div class="hinweis" style="display:block"><b>Zählt doppelt?</b> Dein eigener Posten „${esc(x.name)}“ steht noch zusätzlich im Vermögen.
      <div class="knopfreihe" style="margin:8px 0 0"><button class="knopf warnung" data-doppelt="${x.id}">Eigenen Posten löschen</button></div></div>`).join("")}
    <div class="block ks-gesamt"><div class="leise">Go &amp; Grow${b.letzter_abruf ? `, Stand ${esc(kurzZeit(b.letzter_abruf))}` : ""}</div>
      <div class="fv-wert zahl">${geld(wert)}</div>
      <div class="zahl ${ertrag > 0 ? "gut-text" : ertrag < 0 ? "ks-minus" : ""}">${mitPlus(ertrag)} <span class="leise">Ertrag insgesamt</span></div></div>
    ${liste.length === 1 ? '<div class="abschnitt">Verlauf</div><div class="block kv" id="kv"></div>' : ""}
    <div class="abschnitt">Konten</div><div class="mehr-liste" id="bo-konten">${liste.map(zeile).join("")}</div>
    <div class="knopfreihe">${["abgelehnt", "anmeldung"].includes(b.zustand) ? "" : '<button class="knopf zweit" id="bo-abruf">Jetzt abrufen</button>'}<button class="knopf ${b.haelt ? "" : "zweit"}" id="bo-neu">Neu anmelden</button></div>
    <div class="abschnitt">Zugang</div>
    <div class="mehr-liste"><div class="zeile">E-Mail<span class="rechts" style="overflow-wrap:anywhere">${esc(b.mail)}</span></div>
      <div class="zeile">Passwort<span class="rechts">${b.passwort_gespeichert ? "gespeichert" : "nicht gespeichert"}</span></div></div>
    <div class="knopfreihe"><button class="knopf gefahr" id="bo-weg">Bondora entfernen</button></div>
    <p class="leise" style="font-size:13px;margin:12px 4px">Der Abruf läuft einmal am Tag und liest nur. Bondora bietet dafür keine offizielle Schnittstelle, er kann also jederzeit ausfallen. Lehnt Bondora die Anmeldung ab, versucht es die App nicht von selbst noch einmal, damit dein Konto nicht gesperrt wird.</p>`);
  $("#zurueck").onclick = () => zurueck();
  S.unterseiteAktiv = bondoraAnsicht;
  // Ein Konto: Verlauf steht oben. Mehrere: antippen klappt den Verlauf des Kontos auf
  if ($("#kv")) kontoVerlauf($("#kv"), liste[0]);
  const aufklappen = (x) => {
    const k = liste.find((y) => y.id === +x.dataset.bo), offen = x.nextElementSibling?.classList.contains("kv");
    $$("#bo-konten .kv").forEach((y) => y.remove());
    $$("[data-bo]").forEach((y) => y.setAttribute("aria-expanded", "false"));
    S.boOffen = offen ? null : k.id;
    if (offen) return;
    x.setAttribute("aria-expanded", "true");
    x.insertAdjacentHTML("afterend", '<div class="kv"><div></div><button class="knopf zweit klein">Bearbeiten</button></div>');
    const feld = x.nextElementSibling;
    feld.lastElementChild.onclick = () => kontostandBearbeiten(k, bondoraAnsicht);
    kontoVerlauf(feld.firstElementChild, k);
  };
  $$("[data-bo]").forEach((x) => {
    x.onclick = liste.length > 1 ? () => aufklappen(x) : () => kontostandBearbeiten(liste[0], bondoraAnsicht);
    if (liste.length > 1) { x.setAttribute("aria-expanded", "false"); if (S.boOffen === +x.dataset.bo) aufklappen(x); }
  });
  $$("[data-doppelt]").forEach((x) => (x.onclick = async () => {
    if (!confirm("Eigenen Posten löschen? Auch sein Verlauf geht verloren.")) return;
    try { await api(`kontostand/${x.dataset.doppelt}`, { method: "DELETE" }); await metaLaden(); toast("Gelöscht"); bondoraAnsicht(); } catch (e) { toast(e.message); }
  }));
  $("#bo-neu").onclick = () => bondoraAnmelden(b);
  $("#bo-abruf")?.addEventListener("click", () => abrufBlatt({ bondora: true, danach: bondoraAnsicht, starten: bondoraAbrufen }));
  $("#bo-weg").onclick = async () => {
    if (!confirm("Bondora entfernen? Zugangsdaten, Konten und ihr Verlauf werden gelöscht.")) return;
    try { await api("bondora", { method: "DELETE" }); await metaLaden(); S.bondora = null; toast("Bondora entfernt"); zurueck(); } catch (e) { toast(e.message); }
  };
}
function bondoraAnmelden(b) {
  sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Abbrechen</button><h3>Bondora</h3><button class="fett" id="ok">Verbinden</button></div>
    <label class="feld"><span>E-Mail bei Bondora</span><input id="bo-mail" type="email" inputmode="email" autocomplete="username" autocapitalize="off" autocorrect="off" spellcheck="false" value="${esc(b?.mail || "")}"></label>
    <label class="feld"><span>Passwort</span><input id="bo-pw" type="password" autocomplete="current-password"></label>
    ${checkZeile("bo-merken", b ? b.passwort_gespeichert : true, "<b>Passwort speichern</b> – sonst musst du dich neu anmelden, sobald Bondora die Sitzung beendet")}
    <p class="leise" style="font-size:13px;margin:12px 4px">Passwort und Sitzung liegen unverschlüsselt in der Add-on-Datenbank und damit in deinen Home-Assistant-Backups. Nimm ein Passwort, das du sonst nirgends verwendest. Die App liest nur den Kontowert.</p>
    <p class="leise" id="bo-fehler" role="alert" style="font-size:14px;margin:12px 4px;color:var(--pruefen)"></p>`);
  $("#ok").onclick = async (ev) => {
    const knopf = ev.currentTarget, mail = $("#bo-mail").value.trim(), passwort = $("#bo-pw").value;
    if (!mail || !passwort) { toast("E-Mail und Passwort eingeben"); return; }
    knopf.disabled = true; $("#bo-fehler").textContent = ""; toast("Melde bei Bondora an …");
    try {
      await api("bondora", { method: "POST", body: { mail, passwort, speichern: $("#bo-merken").checked }, zeitlimit: 90000 });
      await metaLaden(); sheetSchliessen(); S.bondora = null; toast("Bondora verbunden"); bondoraAnsicht();
    } catch (e) { if (knopf.isConnected) { knopf.disabled = false; $("#bo-fehler").textContent = e.message; } else toast(e.message); }
  };
}
// Eigener Posten: Sachwert, Schuld, Bargeld, Anlage ohne Bankanbindung
function postenBearbeiten(k, klasse) {
  const p = k ? { ...k } : { klasse, name: "", betrag: null, icon: "", zaehlt: true, rate_tag: 1 };
  const zahl = (x) => x ? String(Math.abs(x)).replace(".", ",").replace(/,(\d)$/, ",$10") : "";
  sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Abbrechen</button><h3>${k ? "Posten" : "Neuer Posten"}</h3><button class="fett" id="ok">Sichern</button></div>
    <div class="segment" id="vp-klasse">${Object.entries(KLASSEN).map(([c, x]) => `<button data-c="${c}">${x.name}</button>`).join("")}</div>
    <p class="leise" id="vp-hilfe" style="font-size:13px;margin:8px 4px"></p>
    <label class="feld"><span>Name</span><input id="vp-name" value="${esc(p.name)}" maxlength="60" autocomplete="off"></label>
    <label class="feld"><span id="vp-betrag-titel"></span><input id="vp-betrag" inputmode="decimal" autocomplete="off" value="${p.betrag === 0 ? "0" : (p.betrag < 0 && p.klasse !== "schuld" ? "-" : "") + zahl(p.betrag)}" placeholder="0,00"></label>
    <div id="vp-guthaben"><label class="feld"><span>Zinsen im Jahr (%)</span><input id="vp-gzins" inputmode="decimal" autocomplete="off" value="${p.klasse === "schuld" ? "" : zahl(p.zins)}" placeholder="freiwillig"></label>
      <p class="leise" style="font-size:13px;margin:8px 4px">Mit Zinssatz wächst der Betrag jeden Tag ein kleines Stück, z. B. bei einem Tagesgeld ohne Bankanbindung. Nach Ein- und Auszahlungen den neuen Betrag eintragen.</p></div>
    <div id="vp-schuld">
      <div class="zwei"><label class="feld"><span>Monatsrate (€)</span><input id="vp-rate" inputmode="decimal" autocomplete="off" value="${zahl(p.rate)}" placeholder="freiwillig"></label>
        <label class="feld"><span>Rate am (Tag)</span><input id="vp-tag" inputmode="numeric" autocomplete="off" value="${p.rate_tag || 1}"></label></div>
      <div class="zwei"><label class="feld"><span>Zinssatz (%)</span><input id="vp-zins" inputmode="decimal" autocomplete="off" value="${p.klasse === "schuld" ? zahl(p.zins) : ""}" placeholder="0"></label>
        <label class="feld"><span>Ursprünglich (€)</span><input id="vp-anfang" inputmode="decimal" autocomplete="off" value="${p.klasse === "schuld" ? zahl(p.anfang) : ""}" placeholder="freiwillig"></label></div>
      <p class="leise" style="font-size:13px;margin:8px 4px">Mit Monatsrate sinkt die Restschuld an jedem Ratentag von selbst. Deine Ausgaben ändern sich dadurch nicht. Ab und zu mit dem Kontoauszug abgleichen, z. B. nach Sondertilgungen.</p></div>
    <label class="feld"><span>Symbol (Emoji)</span><input id="vp-icon" value="${esc(p.icon)}" maxlength="8" autocomplete="off"></label>
    ${checkZeile("vp-zaehlt", p.zaehlt, "<b>Ins Vermögen einrechnen</b>")}
    ${k?.klasse === "anlage" ? '<div class="abschnitt">Verlauf</div><div class="block kv" id="vp-kv"></div>' : ""}
    ${k ? '<div class="knopfreihe"><button class="knopf gefahr" id="vp-weg">Löschen</button></div>' : ""}`);
  if ($("#vp-kv")) kontoVerlauf($("#vp-kv"), k);
  const art = () => {
    $$("#vp-klasse button").forEach((b) => b.classList.toggle("aktiv", b.dataset.c === p.klasse));
    $("#vp-hilfe").textContent = KLASSEN[p.klasse].hilfe;
    $("#vp-betrag-titel").textContent = p.klasse === "schuld" ? "Restschuld heute (€)" : p.klasse === "sachwert" ? "Heutiger Wert (€)" : "Betrag (€)";
    $("#vp-name").placeholder = { konto: "z. B. Bargeld zu Hause", anlage: "z. B. Go & Grow, Bausparvertrag", sachwert: "z. B. Auto", schuld: "z. B. Autokredit" }[p.klasse];
    $("#vp-icon").placeholder = KLASSEN[p.klasse].icon;
    $("#vp-schuld").hidden = p.klasse !== "schuld";
    $("#vp-guthaben").hidden = p.klasse !== "konto" && p.klasse !== "anlage";
  };
  $$("#vp-klasse button").forEach((b) => (b.onclick = () => { p.klasse = b.dataset.c; art(); }));
  art();
  const fertig = async (text) => { await metaLaden(); sheetSchliessen(); await kontostandAnsicht(); toast(text); };
  $("#ok").onclick = async (ev) => {
    const lesen = (id) => { const t = $(id).value.trim(); return t ? zahlLesen(t) : 0; };
    const euro = (id) => euroLesen($(id).value);
    const body = { name: $("#vp-name").value.trim(), betrag: $("#vp-betrag").value.trim() ? euro("#vp-betrag") : null, klasse: p.klasse, icon: $("#vp-icon").value.trim() };
    if (p.klasse === "schuld") Object.assign(body, { rate: euro("#vp-rate"), rate_tag: lesen("#vp-tag"), zins: lesen("#vp-zins"), anfang: euro("#vp-anfang") });
    else if (p.klasse !== "sachwert") body.zins = lesen("#vp-gzins");
    if (Object.values(body).some((x) => typeof x === "number" && !Number.isFinite(x))) { toast("Bitte die Zahlen prüfen"); return; }
    const knopf = ev.currentTarget;
    knopf.disabled = true;
    try {
      body.zaehlt = $("#vp-zaehlt").checked;
      await api(k ? `kontostand/${k.id}` : "kontostand", { method: k ? "PUT" : "POST", body });
      await fertig("Gesichert");
    } catch (e) { toast(e.message); knopf.disabled = false; }
  };
  $("#vp-weg")?.addEventListener("click", async () => {
    if (!confirm(`„${k.name}“ löschen? Auch der Verlauf dieses Postens geht verloren.`)) return;
    try { await api(`kontostand/${k.id}`, { method: "DELETE" }); await fertig("Gelöscht"); } catch (e) { toast(e.message); }
  });
}
// Alle Buchungen eines Kontos (kid) oder aller Konten (kid = "alle") – nur zum Nachsehen, sie zählen in keiner Auswertung.
const KU_SEITE = 200;
let alleUmsaetzeVon = null; // wohin „‹“ aus „Alle Umsätze“ führt
const alleUmsaetze = (von) => { alleUmsaetzeVon = von; S.ku = null; kontoUmsaetze("alle"); };
const alleUmsaetzeZeile = '<div class="mehr-liste"><button id="ku-alle"><span class="ic">🧾</span><span style="flex:1;min-width:0">Alle Umsätze<br><small class="leise">aller Konten in einer Liste</small></span></button></div>';
async function kontoUmsaetze(kid) {
  const jedes = kid === "alle";
  const nr = ansichtNr;
  const [liste, d] = await Promise.all([api("kontostand"), api(`kontostand/${kid}/umsaetze`)]);
  if (nr !== ansichtNr) return; // inzwischen woanders hin
  const k = jedes ? null : liste.konten.find((x) => x.id === kid);
  if (!k && !jedes) { kontostandAnsicht(); return; }
  if (d.depot) { depotAnsicht(k, d.depot); return; }
  const U = (S.ku ??= { q: "", zeigen: KU_SEITE, richtung: "" });
  const alle = d.umsaetze, titel = jedes ? "Alle Umsätze" : k.eigener_name || k.name;
  const kontoVon = new Map(liste.konten.map((x) => [x.id, x]));
  // Kurz, damit in der Zeile noch Platz bleibt: eigener Name, sonst Bank; bei mehreren Konten dazu „Tagesgeld“ bzw. die letzten Ziffern
  const kontoKurz = (x) => {
    if (x.eigener_name) return x.eigener_name;
    const mit = liste.konten.filter((y) => !y.hand && !y.depot && y.bank === x.bank);
    if (mit.length < 2) return x.bank || x.name;
    const art = (y) => y.name.match(/\(([^)]+)\)\s*$/)?.[1] || "", ende = x.name.replace(/\([^)]*\)\s*$/, "").match(/(\d{2,4})\s*$/)?.[1];
    const eindeutig = art(x) && mit.filter((y) => art(y) === art(x)).length === 1;
    return [x.bank, art(x), eindeutig ? "" : ende].filter(Boolean).join(" ") + (art(x) || ende ? "" : ` ${x.name}`);
  };
  const kontoName = (u) => { const x = jedes && kontoVon.get(u.konto); return x ? kontoKurz(x) : ""; };
  const name = (u) => u.name || u.zweck.slice(0, 60) || u.art || "Umsatz";
  const betrag = (u) => `<span class="wert zahl ${u.betrag > 0 ? "gut" : ""}">${u.betrag > 0 ? "+" : ""}${geld(u.betrag, u.waehrung)}</span>`;
  const seit = alle.length ? ausIso(alle.at(-1).datum).toLocaleDateString("de-DE", { day: "numeric", month: "long", year: "numeric" }) : "";
  unterseite(titel, jedes ? `
    ${alle.length ? `<div class="segment" id="ku-richtung">${[["", "Alle"], ["aus", "Ausgänge"], ["ein", "Eingänge"]].map(([w, t]) => `<button data-w="${w}" class="${U.richtung === w ? "aktiv" : ""}">${t}</button>`).join("")}</div>
    <p class="leise" style="font-size:13px;margin:8px 4px 0">${alle.length.toLocaleString("de-DE")} ${alle.length === 1 ? "Umsatz" : "Umsätze"} seit ${seit}, auch Umbuchungen zwischen deinen Konten. Ältere holst du auf der Seite des Kontos mit „Alle abrufen“.</p>`
    : '<div class="leer">Noch keine Umsätze geladen. Sie kommen beim nächsten Abruf deiner Konten.</div>'}
    <div id="ku-liste"></div>` : `
    <div class="block ks-gesamt"><div class="leise">${esc(k.bank)}${k.eigener_name ? ` · ${esc(k.name)}` : ""}</div>
      <div class="fv-wert zahl${k.betrag < 0 ? " ks-minus" : ""}">${geld(k.betrag, k.waehrung)}</div>
      <div class="leise">${alle.length ? `${alle.length.toLocaleString("de-DE")} ${alle.length === 1 ? "Umsatz" : "Umsätze"} seit ${seit}` : "Noch keine Umsätze geladen"}</div></div>
    ${k.fints ? '<div class="knopfreihe uw-knoepfe"><button class="knopf zweit" id="ku-umbuchen">Umbuchen</button><button class="knopf zweit" id="ku-ueberweisen">Überweisen</button></div>' : ""}
    <div class="knopfreihe"><button class="knopf ${alle.length ? "zweit" : ""}" id="ku-laden">Alle abrufen</button><button class="knopf zweit" id="ku-bearbeiten">Bearbeiten</button></div>
    ${alle.length ? "" : `<p class="leise" style="font-size:13px;margin:12px 4px">${d.bank_id ? "Holt für alle Konten dieser Bank, was sie noch bereithält. Dafür kann je Konto eine Freigabe in der Banking-App nötig sein." : "Holt die ganze Zeitleiste von Trade Republic, auch Käufe und Zinsen."} Die Umsätze sind nur zum Nachsehen, deine Ausgaben ändern sich dadurch nicht.</p>`}
    ${k.klasse === "anlage" ? '<div class="abschnitt">Verlauf</div><div class="block kv" id="kv"></div>' : ""}
    <div id="ku-liste"></div>`);
  $("#zurueck").onclick = () => ((jedes && alleUmsaetzeVon) || kontostandAnsicht)();
  S.unterseiteAktiv = () => kontoUmsaetze(kid);
  if (jedes) $(".kopf").ziehen = () => allesAktualisieren(() => kontoUmsaetze(kid));
  else if (d.bank_id !== 0) $(".kopf").ziehen = () => kontoAktualisieren(d.bank_id, () => kontoUmsaetze(kid));
  if ($("#kv")) kontoVerlauf($("#kv"), k);
  $("#ku-umbuchen")?.addEventListener("click", () => ueberweisen("umbuchung", kid));
  $("#ku-ueberweisen")?.addEventListener("click", () => ueberweisen("ueberweisung", kid));
  if (k) $("#ku-bearbeiten").onclick = () => kontostandBearbeiten(k, () => kontoUmsaetze(kid));
  if (k) $("#ku-laden").onclick = async (ev) => {
    const neu = () => kontoUmsaetze(kid);
    if (!d.bank_id) { trUmsaetzeLaden(ev.currentTarget, neu); return; }
    const b = (S.banken = await api("banken")).banken.find((x) => x.id === d.bank_id);
    auftragStarten(d.bank_id, { art: "umsaetze" }, neu, b?.pin_gespeichert);
  };
  if (!alle.length) return;
  $(".kopf").insertAdjacentHTML("beforeend", `<div class="suchfeld"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="color:var(--leise)"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>
    <input id="ku-q" type="search" placeholder="${jedes ? "Suchen: Name, Konto, 22€, März 2024" : "Suchen: Name, Zweck, 22€, März 2024"}" value="${esc(U.q)}" enterkeyhint="search" autocomplete="off" autocorrect="off" spellcheck="false" aria-label="Umsätze durchsuchen">
    <button type="button" class="such-weg" id="ku-weg" aria-label="Suche löschen" ${U.q ? "" : "hidden"}>✕</button></div>`);
  const box = $("#ku-liste");
  const zeile = (u) => {
    const e = u.eintrag ? kat(u.kategorie_id) : null, zeit = u.datum.slice(11, 16);
    const unter = [kontoName(u), e?.name, zeit, u.name ? u.zweck : "", u.name || u.zweck ? u.art : ""].filter(Boolean).join(" · ");
    return `<button class="eintrag" data-u="${esc(u.ref)}"><span class="ic" style="${icFarbe(e?.farbe || "#9AA3AE")}">${esc(e?.icon || (u.betrag > 0 ? "↓" : "↑"))}</span>
      <span style="min-width:0"><span class="titel"><span class="titel-text">${esc(name(u))}</span></span><span class="unter">${esc(unter)}</span></span>${betrag(u)}</button>`;
  };
  const zeichnen = () => {
    const such = U.q.trim() ? sucheZerlegen(U.q) : null;
    const auswahl = U.richtung ? alle.filter((u) => (U.richtung === "ein") === u.betrag > 0) : alle;
    const treffer = such ? auswahl.filter((u) => suchePasst(such, { tag: u.datum.slice(0, 10), titel: name(u), betrag: Math.abs(u.betrag),
      text: [name(u), u.zweck, u.art, u.iban, u.bezeichnung, kat(u.kategorie_id)?.name, kontoName(u)].join(" ") })) : auswahl;
    const tage = [];
    for (const u of treffer.slice(0, U.zeigen)) {
      const t = u.datum.slice(0, 10);
      if (tage.at(-1)?.t !== t) tage.push({ t, l: [] });
      tage.at(-1).l.push(u);
    }
    const summe = (f) => treffer.filter((u) => u.waehrung === "EUR" && f(u.betrag)).reduce((s, u) => s + u.betrag, 0);
    const ein = summe((b) => b > 0), aus = summe((b) => b < 0);
    box.innerHTML = (such || U.richtung ? `<div class="summenzeile"><span>${treffer.length.toLocaleString("de-DE")} von ${alle.length.toLocaleString("de-DE")} Umsätzen</span><span class="zahl">${[ein ? `<span class="gut-text">+${geld(ein)}</span>` : "", aus ? geld(aus) : ""].filter(Boolean).join(" · ")}</span></div>` : "")
      + (treffer.length ? tage.map((g) => `<div class="tag-kopf"><span>${tagLabel(g.t)}</span></div><div class="liste">${g.l.map(zeile).join("")}</div>`).join("") : '<div class="leer">Kein Umsatz passt dazu.</div>')
      + (treffer.length > U.zeigen ? `<div class="knopfreihe"><button class="knopf zweit" id="ku-mehr">Weitere anzeigen (${(treffer.length - U.zeigen).toLocaleString("de-DE")})</button></div>` : "");
  };
  zeichnen();
  box.onclick = (ev) => {
    const b = ev.target.closest("button");
    if (b?.id === "ku-mehr") { U.zeigen += KU_SEITE; zeichnen(); }
    else if (b?.dataset.u) kontoUmsatzZeigen(alle.find((u) => u.ref === b.dataset.u), name, betrag, kontoName);
  };
  $$("#ku-richtung button").forEach((b) => (b.onclick = () => {
    U.richtung = b.dataset.w; U.zeigen = KU_SEITE;
    $$("#ku-richtung button").forEach((x) => x.classList.toggle("aktiv", x === b));
    zeichnen();
  }));
  const feld = $("#ku-q"), weg = $("#ku-weg");
  let timer;
  const suchen = () => { clearTimeout(timer); if (feld.value === U.q) return; U.q = feld.value; U.zeigen = KU_SEITE; zeichnen(); rolle.zu(0); };
  feld.oninput = () => { weg.hidden = !feld.value; clearTimeout(timer); timer = setTimeout(suchen, 200); };
  feld.addEventListener("keydown", (ev) => { if (ev.key === "Enter") { suchen(); feld.blur(); } });
  weg.addEventListener("pointerdown", (ev) => { ev.preventDefault(); feld.value = ""; weg.hidden = true; suchen(); feld.focus(); });
}
// Wertpapiere bei Trade Republic: Wert je Position und Gewinn/Verlust gegenüber dem Kaufkurs
function depotAnsicht(k, d) {
  const mitVorzeichen = (x) => (x > 0 ? "+" : "") + geld(x);
  const prozent = (gewinn, einstand) => einstand ? ` (${gewinn > 0 ? "+" : ""}${(gewinn / einstand * 100).toLocaleString("de-DE", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} %)` : "";
  const farbe = (x) => x > 0 ? "gut-text" : x < 0 ? "ks-minus" : "";
  const stueck = (n) => n.toLocaleString("de-DE", { maximumFractionDigits: 4 });
  const zeile = (p) => `<div class="zeile"><span style="flex:1;min-width:0;overflow-wrap:anywhere">${esc(p.name)}<br><small class="leise">${stueck(p.anteile)} ${p.kurs == null ? "Stück" : `× ${geld(p.kurs)}`}</small></span>
    <span class="rechts zahl ks-betrag" style="text-align:right">${p.wert == null ? "kein Kurs" : geld(p.wert)}${p.gewinn == null ? "" : `<br><small class="${farbe(p.gewinn)}" style="font-weight:400">${mitVorzeichen(p.gewinn)}${prozent(p.gewinn, p.einstand)}</small>`}</span></div>`;
  unterseite(k.eigener_name || k.name, `
    <div class="block ks-gesamt"><div class="leise">${esc(k.bank)}, Stand ${esc(kurzZeit(k.abgerufen))}</div>
      <div class="fv-wert zahl">${geld(k.betrag, k.waehrung)}</div>
      ${d.gewinn == null ? "" : `<div class="zahl ${farbe(d.gewinn)}">${mitVorzeichen(d.gewinn)}${prozent(d.gewinn, d.einstand)} <span class="leise">seit Kauf</span></div>`}</div>
    <div class="abschnitt">Verlauf</div><div class="block kv" id="kv"></div>
    <div class="abschnitt">Wertpapiere</div>
    <div class="mehr-liste">${d.positionen.map(zeile).join("") || '<div class="leer">Das Depot ist leer.</div>'}</div>
    <div class="knopfreihe"><button class="knopf zweit" id="dp-bearbeiten">Bearbeiten</button></div>
    <p class="leise" style="font-size:13px;margin:12px 4px">Kurse vom letzten Abruf bei Trade Republic. Gewinn und Verlust beziehen sich auf den durchschnittlichen Kaufkurs, ohne Dividenden, Gebühren und Steuern.</p>`);
  $("#zurueck").onclick = () => kontostandAnsicht();
  S.unterseiteAktiv = () => kontoUmsaetze(k.id);
  $(".kopf").ziehen = () => kontoAktualisieren(null, () => kontoUmsaetze(k.id));
  $("#dp-bearbeiten").onclick = () => kontostandBearbeiten(k, () => kontoUmsaetze(k.id));
  kontoVerlauf($("#kv"), k, () => kontoUmsaetze(k.id));
}
function kontoUmsatzZeigen(u, name, betrag, kontoName) {
  const e = u.eintrag ? kat(u.kategorie_id) : null, zeit = u.datum.slice(11, 16);
  const feld = (t, w) => w ? `<div class="ku-feld"><small class="leise">${t}</small><div>${esc(w)}</div></div>` : "";
  sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Schließen</button><h3>Umsatz</h3><span style="width:60px"></span></div>
    <div class="ku-kopf"><b>${esc(name(u))}</b>${betrag(u)}</div>
    <div class="block ku-felder">${feld("Datum", tagLabel(u.datum) + (zeit ? `, ${zeit} Uhr` : ""))}${feld("Konto", kontoName(u))}${feld("Verwendungszweck", u.zweck)}${feld("Art", u.art)}${feld("IBAN", u.iban.replace(/(.{4})(?=.)/g, "$1 "))}${feld("Als Eintrag erfasst", u.eintrag ? [e?.name, u.bezeichnung].filter(Boolean).join(" · ") : "")}</div>
    ${u.eintrag ? '<div class="knopfreihe"><button class="knopf zweit" id="ku-eintrag">Eintrag öffnen</button></div>' : ""}`);
  $("#ku-eintrag")?.addEventListener("click", async () => {
    try { const x = await api(`eintraege/${u.eintrag}`); sheetSchliessen(); erfassen(x); } catch (err) { toast(err.message); }
  });
}
// Trade Republic: ganze Zeitleiste im Hintergrund holen und den Stand am Knopf zeigen
// art: "" = nur Umsatzliste, "depot" = danach Depotverlauf, "einnahmen" = danach frühere Einnahmen suchen
function trUmsaetzeLaden(knopf, fertig, art = "") {
  abrufBlatt({ tr: {}, danach: fertig, titel: { depot: "Verlauf laden", einnahmen: "Einnahmen suchen" }[art] || null, weiter: art === "einnahmen" ? "Weiter" : null, starten: async (melden) => {
    let r = await api(`tr/umsaetze${art ? `?${art}=true` : ""}`, { method: "POST" });
    while (r.zustand === "laeuft") {
      melden(r.phase === "kurse" ? "Kurse werden geladen …" : r.gelesen ? `${r.gelesen.toLocaleString("de-DE")} Ereignisse gelesen …` : "Wird geladen …");
      await new Promise((ok) => setTimeout(ok, 1500));
      try { r = await api("tr/umsaetze"); } catch (_) { /* weiter versuchen */ }
    }
    return { tr: { liste: true, zustand: r.zustand, meldung: r.meldung } };
  } });
}
function kontostandBearbeiten(k, danach) {
  sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Abbrechen</button><h3>Konto</h3><button class="fett" id="ok">Sichern</button></div>
    <label class="feld"><span>Name</span><input id="ks-name" value="${esc(k.eigener_name)}" placeholder="${esc(k.name)}" maxlength="60"></label>
    ${k.depot ? "" : `<div class="segment" id="ks-klasse">${["konto", "anlage"].map((c) => `<button data-c="${c}" class="${k.klasse === c ? "aktiv" : ""}">${KLASSEN[c].name}</button>`).join("")}</div>
      <p class="leise" style="font-size:13px;margin:8px 4px 12px">„Angelegt“ passt z. B. für Festgeld. Es zählt dann nicht zum verfügbaren Geld.</p>`}
    ${checkZeile("ks-zaehlt", k.zaehlt, "<b>Ins Vermögen einrechnen</b>")}`);
  let klasse = k.klasse;
  $$("#ks-klasse button").forEach((b) => (b.onclick = () => { klasse = b.dataset.c; $$("#ks-klasse button").forEach((x) => x.classList.toggle("aktiv", x === b)); }));
  $("#ok").onclick = async () => {
    try {
      await api(`kontostand/${k.id}`, { method: "PUT", body: { eigener_name: $("#ks-name").value, zaehlt: $("#ks-zaehlt").checked, klasse } });
      await metaLaden(); sheetSchliessen(); danach();
    } catch (e) { toast(e.message); }
  };
}

async function einnahmenEinstellungen() {
  await metaLaden();
  const e = S.meta.einstellungen;
  const kats = S.meta.kategorien.filter((k) => k.einnahme);
  const jahr = new Date().getFullYear();
  let summe = null;
  try { summe = await api("einnahmen?" + qs({ von: `${jahr}-01-01`, bis: `${jahr}-12-31`, einheit: "jahr" })); } catch (_) { /* offline */ }
  let banken = [], tr = null;
  try { const [b, t] = await Promise.all([api("banken"), api("tr")]); banken = b.banken.filter((x) => x.konten?.length); tr = t.eingerichtet ? t : null; } catch (_) { /* offline */ }
  // Name und Logo wie unter „Konten & Banken“
  const quelle = (attr, k, name) => `<button ${attr}>${kontoSymbol(k || { icon: "🏦" })}<span style="flex:1;min-width:0;overflow-wrap:anywhere">${esc(k?.name || name)}</span><span class="rechts">Nachholen<i class="nur-klassisch"> ›</i></span></button>`;
  const quellen = [tr ? quelle('id="ei-tr"', S.meta.konten.find((k) => k.typ === "auto_tr"), "Trade Republic") : "",
    ...banken.map((b) => quelle(`data-nb="${b.id}"`, S.meta.konten.find((k) => k.id === b.konto_id), b.name))].join("");
  unterseite("Einnahmen", `
    <p class="leise" style="font-size:14px;margin:0 4px 10px">Einnahmen zählen nie als Ausgabe. Sie stehen getrennt daneben, z. B. um zu sehen, was nach Fixkosten und variablen Ausgaben übrig bleibt.</p>
    ${checkZeile("ei-erfassen", e.einnahmen_erfassen, "<b>Einnahmen von Banken und Trade Republic übernehmen</b> – nur Gutschriften, die eine Einnahme-Kategorie an ihren Begriffen erkennt (z. B. „Familienkasse“ → Kindergeld, „Zinsen“ → Zinsen). Rückzahlungen von Freunden u. Ä. werden nicht übernommen.")}
    ${checkZeile("ei-uebersicht", e.einnahmen_uebersicht, "<b>In der Übersicht zeigen</b> – Einnahmen und was übrig bleibt")}
    ${checkZeile("ei-eintraege", e.einnahmen_eintraege, "<b>Unter „Einträge“ zeigen</b>")}
    <div class="abschnitt">Einnahme-Kategorien${summe ? ` · ${jahr}: ${geld(summe.gesamt)}` : ""}</div>
    <div class="mehr-liste">${kats.map((k) => {
      const s = summe?.kategorien.find((x) => x.id === k.id);
      return `<button data-k="${k.id}"><span class="ic" style="${icFarbe(k.farbe)}">${esc(k.icon)}</span><span style="min-width:0">${esc(k.name)}<br><small class="leise">${k.begriffe ? "erkennt: " + esc(k.begriffe) : "nur von Hand"}</small></span><span class="rechts zahl">${s ? geld(s.summe) : ""}</span></button>`;
    }).join("") || '<div class="leer">Noch keine Einnahme-Kategorie.</div>'}</div>
    <div class="knopfreihe"><button class="knopf zweit" id="ei-neu">Einnahme-Kategorie anlegen</button></div>
    ${quellen ? `<div class="abschnitt">Frühere Einnahmen holen</div><div class="mehr-liste">${quellen}</div>` : ""}
    <p class="leise" style="font-size:13px;margin:10px 4px">Von Hand erfassen: „+“ → oben „Einnahme“ wählen. Antippen einer Kategorie ändert Name und Begriffe – z. B. den Absender deines Gehalts ergänzen.</p>`);
  $("#zurueck").onclick = mehrAnsicht;
  for (const [id, schluessel] of [["ei-erfassen", "einnahmen_erfassen"], ["ei-uebersicht", "einnahmen_uebersicht"], ["ei-eintraege", "einnahmen_eintraege"]]) {
    $("#" + id).onchange = async (ev) => {
      await api("einstellungen", { method: "PUT", body: { [schluessel]: ev.target.checked } });
      await metaLaden(); toast("Gesichert");
    };
  }
  $$("[data-k]").forEach((b) => (b.onclick = () => kategorieBearbeiten(kat(+b.dataset.k), einnahmenEinstellungen)));
  $("#ei-neu").onclick = () => kategorieBearbeiten(null, einnahmenEinstellungen, { einnahme: 1, icon: "💶" });
  $$("[data-nb]").forEach((x) => (x.onclick = () => nachholenStarten(banken.find((b) => b.id === +x.dataset.nb), true)));
  $("#ei-tr")?.addEventListener("click", (ev) => {
    if (!e.einnahmen_erfassen) { toast("Bitte oben erst „Einnahmen übernehmen“ einschalten"); return; }
    trUmsaetzeLaden(ev.currentTarget, trEinnahmenZeigen, "einnahmen");
  });
}
// Gefundene frühere Einnahmen von Trade Republic: nach Kategorie zusammengefasst, erst nach „Übernehmen“ werden es Einträge
async function trEinnahmenZeigen() {
  let funde;
  try { funde = (await api("tr/einnahmen")).funde; } catch (err) { toast(err.message); return; }
  if (!funde?.length) { einnahmenEinstellungen(); return; } // nichts gefunden oder Abruf fehlgeschlagen (stand schon im Fenster)
  sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Abbrechen</button><h3>Frühere Einnahmen</h3><span style="width:60px"></span></div>
    <p class="leise" style="font-size:14px;margin:4px 4px 12px">Bei Trade Republic gefunden und noch nicht erfasst. Was du schon gelöscht hast, bleibt weg.</p>
    <div class="gruppe"><label class="feld"><span>Übernehmen ab</span><input type="date" id="te-ab" value="${funde[0].datum}" min="${funde[0].datum}" max="${funde.at(-1).datum}"></label></div>
    <div class="mehr-liste" id="te-liste"></div>
    <div class="knopfreihe"><button class="knopf" id="te-ok"></button></div>`);
  const gewaehlt = () => funde.filter((f) => f.datum >= ($("#te-ab").value || ""));
  const zeigen = () => {
    const l = gewaehlt(), map = new Map();
    for (const f of l) { const x = map.get(f.kategorie) || { n: 0, summe: 0 }; x.n++; x.summe += f.betrag; map.set(f.kategorie, x); }
    $("#te-liste").innerHTML = [...map].map(([name, x]) => `<div class="zeile"><span class="ic">${esc(S.meta.kategorien.find((k) => k.name === name)?.icon || "💶")}</span><span>${esc(name)}<br><small class="leise">${x.n === 1 ? "1 Buchung" : `${x.n.toLocaleString("de-DE")} Buchungen`}</small></span><span class="rechts zahl">+${geld(x.summe)}</span></div>`).join("") || '<div class="leer">Nichts in diesem Zeitraum.</div>';
    $("#te-ok").textContent = l.length === 1 ? "1 Einnahme übernehmen" : `${l.length.toLocaleString("de-DE")} Einnahmen übernehmen`;
    $("#te-ok").disabled = !l.length;
  };
  $("#te-ab").oninput = zeigen; zeigen();
  $("#te-ok").onclick = async () => {
    $("#te-ok").disabled = true;
    try {
      const r = await api("tr/einnahmen", { method: "POST", body: { ab: $("#te-ab").value } });
      S._zweiJahre = S._zehnJahre = null; S.unterseiteNeu = true;
      sheetSchliessen(); toast(r.neu === 1 ? "1 Einnahme übernommen" : `${r.neu} Einnahmen übernommen`);
      einnahmenEinstellungen();
    } catch (err) { toast(err.message); $("#te-ok").disabled = false; }
  };
}

// Gedrückt halten und ziehen: Reihenfolge ändern (Kategorien-Liste und Kategorie-Raster beim Erfassen).
// Kurzes Tippen und Scrollen bleiben unverändert; erst nach ~0,45 s ruhigem Halten hebt sich das Element an.
function sortierbar(behaelter, auswahl, beiEnde) {
  if (!behaelter) return;
  let el = null, timer = 0, start = null, zieht = false, versatz = [0, 0], punkt = [0, 0], scrollRahmen = 0, klickWeg = false;
  const scrollEltern = (x) => { for (let p = x.parentElement; p; p = p.parentElement) { const o = getComputedStyle(p).overflowY; if ((o === "auto" || o === "scroll") && p.scrollHeight > p.clientHeight) return p; } return document.scrollingElement; };
  const verschieben = () => {
    const r = el.getBoundingClientRect(), [tx, ty] = el._t || [0, 0];
    const natX = r.left - tx, natY = r.top - ty;
    el._t = [punkt[0] - versatz[0] - natX, punkt[1] - versatz[1] - natY];
    el.style.transform = `translate(${el._t[0]}px, ${el._t[1]}px) scale(1.04)`;
  };
  const ziel = () => {
    el.style.pointerEvents = "none";
    const unter = document.elementFromPoint(punkt[0], punkt[1])?.closest(auswahl);
    el.style.pointerEvents = "";
    if (!unter || unter === el || !behaelter.contains(unter) || unter.parentElement !== el.parentElement) return;
    const alle = [...el.parentElement.children];
    el.parentElement.insertBefore(el, alle.indexOf(el) < alle.indexOf(unter) ? unter.nextSibling : unter);
    verschieben();
  };
  const autoScroll = () => {
    if (!zieht) return;
    const sc = scrollEltern(el), r = sc === document.scrollingElement ? { top: 0, bottom: innerHeight } : sc.getBoundingClientRect();
    const d = punkt[1] < r.top + 60 ? -8 : punkt[1] > r.bottom - 60 ? 8 : 0;
    if (d) { sc.scrollTop += d; verschieben(); ziel(); }
    scrollRahmen = requestAnimationFrame(autoScroll);
  };
  const beenden = (abbruch) => {
    clearTimeout(timer);
    if (zieht) {
      cancelAnimationFrame(scrollRahmen);
      el.classList.remove("zieht"); el.style.transform = ""; el._t = null;
      behaelter.classList.remove("sortiert");
      klickWeg = true; setTimeout(() => (klickWeg = false), 350);
      if (!abbruch) beiEnde([...behaelter.querySelectorAll(auswahl)].map((x) => x.dataset.k));
    }
    zieht = false; el = null; start = null;
  };
  behaelter.addEventListener("pointerdown", (ev) => {
    const x = ev.target.closest(auswahl);
    if (!x || !behaelter.contains(x) || ev.button > 0) return;
    el = x; start = [ev.clientX, ev.clientY]; punkt = [...start];
    timer = setTimeout(() => {
      zieht = true;
      const r = el.getBoundingClientRect();
      versatz = [start[0] - r.left, start[1] - r.top];
      el.classList.add("zieht"); behaelter.classList.add("sortiert");
      navigator.vibrate?.(12);
      verschieben(); autoScroll();
    }, 450);
  });
  behaelter.addEventListener("pointermove", (ev) => {
    if (!el) return;
    punkt = [ev.clientX, ev.clientY];
    if (!zieht) { if (Math.hypot(punkt[0] - start[0], punkt[1] - start[1]) > 8) beenden(true); return; }
    verschieben(); ziel();
  });
  // Während des Ziehens nicht scrollen (iOS braucht dafür einen nicht-passiven touchmove)
  behaelter.addEventListener("touchmove", (ev) => { if (zieht) ev.preventDefault(); }, { passive: false });
  behaelter.addEventListener("pointerup", () => beenden(false));
  behaelter.addEventListener("pointercancel", () => beenden(!zieht));
  behaelter.addEventListener("contextmenu", (ev) => { if (el) ev.preventDefault(); });
  behaelter.addEventListener("click", (ev) => { if (klickWeg) { ev.preventDefault(); ev.stopImmediatePropagation(); } }, true);
}
async function reihenfolgeSichern(ids) {
  try {
    await api("kategorien/reihenfolge", { method: "POST", body: { ids: ids.map(Number) } });
    const pos = new Map(ids.map((id, i) => [+id, i]));
    S.meta.kategorien.forEach((k) => { if (pos.has(k.id)) k.sortierung = (pos.get(k.id) + 1) * 10; });
    S.meta.kategorien.sort((a, b) => (a.archiviert - b.archiviert) || (a.sortierung - b.sortierung) || a.name.localeCompare(b.name, "de"));
    const auto = S.meta.kat_auto;
    S.meta.kat_auto = "aus";
    try { localStorage.setItem(META_KEY, JSON.stringify(S.meta)); } catch (_) { /* egal */ }
    if (auto && auto !== "aus") toast("Eigene Reihenfolge – automatisches Sortieren ist aus", { label: "Rückgängig", fn: async () => {
      try {
        await api("kategorien/nach_haeufigkeit", { method: "POST", body: { zeitraum: auto } }); await metaLaden();
        const reihe = new Map(S.meta.kategorien.map((k, i) => [k.id, i])); // sichtbare Kacheln bzw. Zeilen zurücksetzen
        for (const eltern of new Set($$("#katgitter [data-k], #kat-listen [data-k]").map((b) => b.parentElement))) {
          const ende = $("#kat-neu", eltern) || null;
          [...eltern.querySelectorAll(":scope > [data-k]")].sort((a, b) => reihe.get(+a.dataset.k) - reihe.get(+b.dataset.k)).forEach((b) => eltern.insertBefore(b, ende));
        }
      } catch (err) { toast(err.message); }
    } });
  } catch (err) { toast(err.offline ? "Reihenfolge ändern geht nur mit Verbindung" : err.message); }
}
function kategorienVerwalten() {
  const m = S.meta;
  unterseite("Kategorien", `<div class="knopfreihe" style="margin:0 0 6px"><button class="knopf zweit" id="haeufigkeit">Sortierung</button><button class="knopf" id="neu">Neue Kategorie</button></div>
    <div id="kat-listen">${[["Ausgaben", m.kategorien.filter((k) => !k.einnahme)], ["Einnahmen", m.kategorien.filter((k) => k.einnahme)]].map(([titel, liste]) => liste.length ? `
    <div class="abschnitt">${titel}</div>
    <div class="mehr-liste">${liste.map((k) => `<button data-k="${k.id}" style="${k.archiviert ? "opacity:.5" : ""}"><span class="ic" style="${icFarbe(k.farbe)}">${esc(k.icon)}</span>${esc(k.name)}<span class="rechts">${k.anzahl.toLocaleString("de-DE")}${k.ausblenden ? ", ausgeblendet" : ""}${k.archiviert ? ", archiviert" : ""}</span></button>`).join("")}</div>` : "").join("")}</div>
    <p class="leise" style="font-size:13px;margin:10px 4px">${m.kat_auto === "aus" ? "Eigene Reihenfolge." : `Die häufigsten stehen automatisch vorne (${m.kat_auto === "alle" ? "alle Einträge" : "letzte 12 Monate"}; die Zahl rechts zählt alle Einträge).`} Gedrückt halten und ziehen legt eine eigene Reihenfolge fest – auch beim Erfassen. Die Beschreibung hilft der KI beim Einordnen. Archivierte Kategorien bleiben in alten Einträgen erhalten, tauchen aber nicht mehr bei der Erfassung auf.</p>`);
  $("#neu").onclick = () => kategorieBearbeiten(null);
  $("#haeufigkeit").onclick = () => nachHaeufigkeitSortieren();
  $$("[data-k]").forEach((b) => (b.onclick = () => kategorieBearbeiten(kat(+b.dataset.k))));
  sortierbar($("#kat-listen"), ".mehr-liste > button[data-k]", reihenfolgeSichern);
}
// Reihenfolge der Kategorien: laufend nach Häufigkeit (der Server sortiert /api/meta) oder eigene per Ziehen
function nachHaeufigkeitSortieren() {
  const jetzt = S.meta.kat_auto;
  const zeile = (z, ic, titel, text) => `<button data-z="${z}"><span class="ic">${ic}</span><span style="flex:1">${titel}<br><small class="leise">${text}</small></span><span class="rechts wahl">${jetzt === z ? "✓" : ""}</span></button>`;
  sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Abbrechen</button><h3>Sortierung</h3><span style="width:60px"></span></div>
    <p style="font-size:14px;margin:4px 4px 12px">Gilt überall, wo du eine Kategorie auswählst: beim Erfassen, beim Ändern und in der Liste. Ausgaben und Einnahmen werden je für sich sortiert.</p>
    <div class="mehr-liste">
      ${zeile("12m", "📅", "Häufigste zuerst – letzte 12 Monate", "passt sich laufend deinen Gewohnheiten an")}
      ${zeile("alle", "🗂️", "Häufigste zuerst – alle Einträge", "seit Beginn, inkl. Altdaten")}
      ${zeile("aus", "✋", "Eigene Reihenfolge", "per Gedrückthalten und Ziehen")}
    </div>`, { menue: $("#haeufigkeit") });
  $$("#sheet [data-z]").forEach((b) => (b.onclick = async () => {
    try {
      const r = await api("kategorien/nach_haeufigkeit", { method: "POST", body: { zeitraum: b.dataset.z } });
      sheetSchliessen();
      await metaLaden(); kategorienVerwalten();
      toast(b.dataset.z === "aus" ? "Eigene Reihenfolge" : `Sortiert – vorne: ${r.reihenfolge.slice(0, 3).map((k) => k.name).join(", ")}`, { label: "Rückgängig", fn: async () => {
        try { await api("kategorien/nach_haeufigkeit", { method: "POST", body: { zeitraum: r.vorher } }); await metaLaden(); kategorienVerwalten(); } catch (err) { toast(err.message); }
      } });
    } catch (err) { toast(err.offline ? "Sortieren geht nur mit Verbindung" : err.message); }
  }));
}
function kategorieBearbeiten(k, zurueck = kategorienVerwalten, vorgabe = {}) {
  const neu = !k;
  const d = k ? { ...k } : { name: "", icon: "🏷️", farbe: FARBEN[0], beschreibung: "", sortierung: 500, archiviert: 0, ...vorgabe };
  sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Abbrechen</button><h3>${neu ? "Neue Kategorie" : "Kategorie"}</h3><button class="fett" id="ok">Sichern</button></div>
    <div class="zwei symbolname" style="grid-template-columns:80px 1fr"><label class="feld"><span>Symbol</span><input id="icon" value="${esc(d.icon)}" style="text-align:center;font-size:22px"></label>
      <label class="feld"><span>Name</span><input id="name" value="${esc(d.name)}"></label></div>
    <div class="feld"><span>Farbe</span><div class="farbwahl">${FARBEN.map((f) => `<button data-f="${f}" class="${f === d.farbe ? "aktiv" : ""}" style="background:${f}" aria-label="Farbe ${f}"></button>`).join("")}</div></div>
    <label class="feld"><span>Beschreibung für die KI</span><input id="beschreibung" value="${esc(d.beschreibung || "")}" placeholder="z. B. Baumarkt, Möbel, Deko"></label>
    <label class="feld" ${S.meta.kat_auto === "aus" ? "" : "hidden"}><span>Reihenfolge (kleiner = weiter vorne)</span><input id="sortierung" inputmode="numeric" value="${d.sortierung}"></label>
    <div class="gruppe">
    ${checkZeile("einnahme", !!d.einnahme, "<b>Einnahme-Kategorie</b> – z. B. Gehalt, Elterngeld, Kindergeld. Zählt nie als Ausgabe, sondern getrennt als Einnahme.")}
    <label class="feld breit" id="begriffe-feld" ${d.einnahme ? "" : "hidden"}><span>Bank-Gutschriften erkennen an (Komma-getrennt, z. B. Absender oder Verwendungszweck)</span><input id="begriffe" value="${esc(d.begriffe || "")}" placeholder="z. B. gehalt, lohn, familienkasse" autocapitalize="off"></label>
    <p class="leise" id="begriffe-info" style="font-size:12.5px;margin:-4px 4px 10px" ${d.einnahme ? "" : "hidden"}>Gutschriften ohne passenden Begriff (z. B. Rückzahlungen von Freunden) werden nicht übernommen.</p>
    <div id="fix-zeile" ${d.einnahme ? "hidden" : ""}>${checkZeile("kfix", !!d.fix, "<b>Immer als Fixkosten zählen</b> – in der Haushaltsbilanz zählt jeder Eintrag dieser Kategorie als fix, z. B. Miete oder Kredit.")}</div>
    ${checkZeile("ausblenden", !!d.ausblenden, "<b>In Auswertungen ausblenden</b> – zählt nicht in Übersicht, Verlauf, Haushaltsbilanz und den Home-Assistant-Sensoren. Unter „Einträge“ bleibt alles sichtbar.")}
    ${!neu ? `<label class="schalter" style="display:flex;gap:8px;align-items:center;margin:10px 2px"><input type="checkbox" id="archiviert" ${d.archiviert ? "checked" : ""}> Archiviert</label>` : ""}
    </div>
    ${!neu ? `<label class="feld"><span>Zusammenführen: alle ${k.anzahl} Einträge verschieben nach …</span><select id="ziel"><option value="">–</option>${S.meta.kategorien.filter((x) => x.id !== k.id).map((x) => `<option value="${x.id}">${esc(x.icon)} ${esc(x.name)}</option>`).join("")}</select></label>` : ""}`);
  let farbe = d.farbe;
  const farbeZeigen = () => $("#sheet").style.setProperty("--kf", farbe); // iOS-Layout: Symbol auf der gewählten Farbe
  farbeZeigen();
  $$(".farbwahl button").forEach((b) => (b.onclick = () => { farbe = b.dataset.f; farbeZeigen(); $$(".farbwahl button").forEach((x) => x.classList.toggle("aktiv", x === b)); }));
  $("#einnahme").onchange = (ev) => { $("#begriffe-feld").hidden = $("#begriffe-info").hidden = !ev.target.checked; $("#fix-zeile").hidden = ev.target.checked; };
  $("#ok").onclick = async () => {
    try {
      const ziel = $("#ziel")?.value;
      if (ziel) {
        if (!confirm(`„${k.name}“ in „${kat(+ziel).name}“ aufgehen lassen? Die Kategorie wird danach gelöscht.`)) return;
        await api(`kategorien/${k.id}/zusammenfuehren`, { method: "POST", body: { ziel: +ziel } });
      } else {
        const body = { name: $("#name").value, icon: $("#icon").value || "🏷️", farbe, beschreibung: $("#beschreibung").value, sortierung: +$("#sortierung").value || 500, archiviert: $("#archiviert")?.checked ? 1 : 0, ausblenden: $("#ausblenden").checked ? 1 : 0, einnahme: $("#einnahme").checked ? 1 : 0, begriffe: $("#begriffe").value, fix: $("#kfix").checked && !$("#einnahme").checked ? 1 : 0 };
        const gesichert = await api(neu ? "kategorien" : `kategorien/${k.id}`, { method: neu ? "POST" : "PUT", body });
        if (neu) { sheetSchliessen(); await metaLaden(); zurueck(gesichert); toast("Angelegt"); return; }
      }
      sheetSchliessen(); await metaLaden(); S._zweiJahre = S._zehnJahre = null; zurueck(); toast("Gesichert");
    } catch (err) { toast(err.message); }
  };
}
// `danach`: Seite nach dem Sichern; bei Konten verbundener Banken die Seite der Bank
function kontoBearbeiten(k, danach = kontenAnsicht, verbunden = false) {
  sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Abbrechen</button><h3>Konto</h3><button class="fett" id="ok">Sichern</button></div>
    <div class="zwei symbolname" style="grid-template-columns:80px 1fr"><label class="feld"><span>Symbol</span><input id="kb-icon" value="${esc(k.icon || "")}" style="text-align:center;font-size:22px"></label>
      <label class="feld"><span>Name</span><input id="kb-name" value="${esc(k.name)}"></label></div>
    <label class="feld"><span>Webseite der Bank (für das Logo)</span><input id="kb-web" value="${esc(k.webseite || "")}" placeholder="${(k.typ || "").startsWith("auto") ? "automatisch" : "z. B. sparkasse-musterstadt.de"}" autocapitalize="off" autocorrect="off" inputmode="url"></label>
    <div class="zeile-logo" style="display:flex;align-items:center;gap:12px;margin:0 4px 12px"><span class="kb-logo">${kontoSymbol(k)}</span><span class="leise" style="font-size:13px;flex:1">${k.logo ? "Logo geladen" : "Noch kein Logo – dann steht das Symbol da."}</span><button class="knopf zweit klein" id="kb-neu" style="width:auto">Logo neu laden</button></div>
    <label class="schalter" style="display:flex;gap:8px;align-items:center;margin:10px 2px"><input type="checkbox" id="kb-archiv" ${k.archiviert ? "checked" : ""}> Archiviert</label>
    ${verbunden ? "" : '<div id="kb-loeschen"><div class="knopfreihe"><button class="knopf gefahr" id="kb-weg">Konto löschen</button></div></div>'}`);
  const loeschen = async (ziel) => {
    try {
      const r = await api(`konten/${k.id}` + (ziel ? `?ziel=${ziel}` : ""), { method: "DELETE" });
      if (String(S.suche.konto) === String(k.id)) S.suche.konto = "";
      await metaLaden(); sheetSchliessen(); kontenAnsicht();
      toast(r.verschoben ? `Konto gelöscht, ${r.verschoben.toLocaleString("de-DE")} Einträge verschoben` : "Konto gelöscht");
    } catch (e) { toast(e.message); }
  };
  if (!verbunden) $("#kb-weg").onclick = async () => {
    let p;
    try { p = await api(`konten/${k.id}/loeschen`); } catch (e) { toast(e.message); return; }
    if (p.sperre) { $("#kb-loeschen").innerHTML = `<div class="hinweis"><span>${esc(p.sperre)}</span></div>`; return; }
    if (!p.eintraege) { if (confirm(`„${k.name}“ löschen?`)) loeschen(); return; }
    $("#kb-loeschen").innerHTML = `<label class="feld"><span>${p.eintraege === 1 ? "1 Eintrag verschieben" : `${p.eintraege.toLocaleString("de-DE")} Einträge verschieben`} nach …</span><select id="kb-ziel"><option value="">Konto wählen</option>${kontoOptionen(p.ziele)}</select></label>
      <div class="knopfreihe"><button class="knopf gefahr" id="kb-weg2" disabled>Verschieben und löschen</button></div>`;
    kontoFeld($("#kb-ziel"));
    $("#kb-ziel").onchange = (ev) => { $("#kb-weg2").disabled = !ev.target.value; };
    $("#kb-weg2").onclick = () => {
      const z = p.ziele.find((x) => x.id === +$("#kb-ziel").value);
      if (z && confirm(`Einträge von „${k.name}“ nach „${z.name}“ verschieben und das Konto löschen? Das lässt sich nicht rückgängig machen.`)) loeschen(z.id);
    };
  };
  const sichern = async (logoNeu) => {
    try {
      await api(`konten/${k.id}`, { method: "PUT", body: { name: $("#kb-name").value.trim() || k.name, icon: $("#kb-icon").value.trim() || k.icon, webseite: $("#kb-web").value.trim(), archiviert: $("#kb-archiv").checked, logo_neu: logoNeu }, zeitlimit: 60000 });
      await metaLaden();
      const neu = S.meta.konten.find((x) => x.id === k.id);
      await danach();
      if (logoNeu) { toast(neu.logo ? "Logo geladen" : "Kein Logo gefunden"); kontoBearbeiten(neu, danach, verbunden); } else sheetSchliessen();
    } catch (e) { toast(e.message); }
  };
  $("#ok").onclick = () => sichern(false);
  $("#kb-neu").onclick = (ev) => { ev.currentTarget.disabled = true; ev.currentTarget.textContent = "Lädt …"; sichern(true); };
}
// ---- Eigenanteil aus Home Assistant (z. B. Ladekosten der eigenen Autos für die Tibber-Abbuchung)
const MONATSNAMEN = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"];
const monatName = (m) => `${MONATSNAMEN[+m.slice(5, 7) - 1]} ${m.slice(0, 4)}`;
function haAnteilText(info) {
  const m = /^HA (\d{4}-\d{2}): ([\d.]+)/.exec(info || "");
  return m ? `${geld(+m[2])} für ${monatName(m[1])}` : info;
}
async function haAnteilOeffnen(e, fertig) {
  const block = $("#ha-anteil");
  if (!block.hidden) { block.hidden = true; return; }
  block.hidden = false;
  block.innerHTML = '<p class="leise" style="font-size:13px;margin:4px">Lade Werte aus Home Assistant …</p>';
  let d;
  try { d = await api(`anteile/ha?eintrag=${e.id}`); }
  catch (err) { block.innerHTML = `<p class="leise" style="font-size:13px;margin:4px">${esc(err.message)}</p>`; return; }
  const gewaehlt = new Set(d.gewaehlt);
  const passt = d.monat === d.vormonat_jetzt;
  block.innerHTML = `<div class="ha-box">
    <p style="font-size:13.5px;margin:0 0 8px">Dein Anteil an „${esc(e.bezeichnung || e.haendler_roh)}“ ist die <b>Summe der gewählten Werte</b> – mit dem Stand für den <b>Vormonat der Buchung</b>. Diese Buchung: ${monatName(d.monat)}.</p>
    <p class="leise" style="font-size:12.5px;margin:0 0 8px">Einmal einrichten genügt: Das gilt ab dieser Buchung für <b>alle künftigen</b> von „${esc(e.bezeichnung || e.haendler_roh)}“ und steht unter Mehr → Eigenanteile.</p>
    ${passt ? "" : `<p class="leise" style="font-size:12.5px;margin:0 0 8px">Home Assistant zeigt gerade den ${monatName(d.vormonat_jetzt)}. Für diese ältere Buchung gibt es keinen gespeicherten Wert – sie bleibt beim vollen Betrag, künftige werden umgerechnet.</p>`}
    <input id="ha-suche" type="search" placeholder="Suchen, z. B. vormonat" autocomplete="off" style="width:100%;margin-bottom:6px">
    <div class="ha-liste" id="ha-liste"></div>
    <p id="ha-summe" style="font-size:14px;margin:8px 2px"></p>
    <div class="knopfreihe">${d.gewaehlt.length ? '<button class="knopf zweit" id="ha-weg" type="button">Entfernen</button>' : ""}<button class="knopf" id="ha-ok" type="button">Übernehmen</button></div>
  </div>`;
  const zeichnen = () => {
    const q = $("#ha-suche").value.trim().toLowerCase();
    const liste = d.entitaeten.filter((x) => gewaehlt.has(x.entity_id) || !q || (x.name + " " + x.entity_id).toLowerCase().includes(q))
      .sort((a, b) => gewaehlt.has(b.entity_id) - gewaehlt.has(a.entity_id)).slice(0, 60);
    $("#ha-liste").innerHTML = liste.map((x) => `<label class="ha-zeile"><input type="checkbox" value="${esc(x.entity_id)}" ${gewaehlt.has(x.entity_id) ? "checked" : ""}>
      <span style="flex:1;min-width:0"><b>${esc(x.name)}</b><br><small class="leise">${esc(x.entity_id)}</small></span><span class="zahl">${x.euro ? geld(x.wert) : `${x.wert.toLocaleString("de-DE")} ${esc(x.einheit)}`}</span></label>`).join("")
      || '<p class="leise" style="font-size:13px;margin:6px">Nichts gefunden.</p>';
    $$("#ha-liste input").forEach((c) => (c.onchange = () => { c.checked ? gewaehlt.add(c.value) : gewaehlt.delete(c.value); summe(); }));
    summe();
  };
  const summe = () => {
    const w = d.entitaeten.filter((x) => gewaehlt.has(x.entity_id)).reduce((a, x) => a + x.wert, 0);
    $("#ha-summe").innerHTML = gewaehlt.size ? `Summe jetzt: <b>${geld(w)}</b> (Stand ${monatName(d.vormonat_jetzt)}) von ${geld(e.betrag)}` : "Bitte Werte auswählen.";
  };
  $("#ha-suche").oninput = zeichnen;
  zeichnen();
  const senden = async (liste) => {
    try {
      const r = await api(`eintraege/${e.id}/anteil_ha`, { method: "POST", body: { entitaeten: liste }, zeitlimit: 30000 });
      block.hidden = true;
      toast(liste.length ? (r.eintrag.anteil_info ? `Dein Anteil: ${haAnteilText(r.eintrag.anteil_info)} – gilt ab jetzt für alle künftigen Buchungen` : "Gespeichert für alle künftigen Buchungen – der Anteil folgt, sobald der Monatswert da ist") : "Anteil aus Home Assistant entfernt");
      fertig(r.eintrag);
      bestandBald();
    } catch (err) { toast(err.message); }
  };
  $("#ha-ok").onclick = () => (gewaehlt.size ? senden([...gewaehlt]) : toast("Bitte Werte auswählen"));
  $("#ha-weg")?.addEventListener("click", () => senden([]));
}
// ---- Monats- und Jahresbericht per Home Assistant (z. B. Telegram) – Einstellungen, Vorschau, Test
async function monatsberichtAnsicht() {
  const r = await api("monatsbericht");
  const html = (t) => esc(t).replace(/&lt;b&gt;/g, "<b>").replace(/&lt;\/b&gt;/g, "</b>")
    .replace(/&amp;(amp|lt|gt);/g, "&$1;").replace(/\n/g, "<br>"); // Namen sind im Telegram-Text schon maskiert
  const berichte = { monat: { name: r.daten.name, text: r.text }, jahr: r.jahr };
  unterseite("Berichte", `<p class="leise" style="font-size:14px;margin:0 4px 10px">Die App schickt dir über Home Assistant eine Zusammenfassung, zum Beispiel per Telegram.</p>
    ${checkZeile("mb-aktiv", r.aktiv, "<b>Monatsbericht</b> – am 1. jedes Monats über den Vormonat, mit den 5 größten Ausgaben und Kategorien")}
    ${checkZeile("jb-aktiv", r.jahr.aktiv, "<b>Jahresbericht</b> – am 1. Januar über das ganze Vorjahr, mit den 10 größten Ausgaben und Kategorien")}
    <div class="abschnitt">Versand</div>
    <div class="gruppe">
      <label class="feld"><span>Dienst</span><select id="mb-dienst"><option value="">Lade …</option></select></label>
      <label class="feld"><span>Uhrzeit</span><input type="time" id="mb-zeit" value="${esc(r.zeit)}"></label>
    </div>
    <div class="abschnitt">Vorschau</div>
    <div class="segment" role="tablist"><button data-art="monat">Monat</button><button data-art="jahr">Jahr</button></div>
    <div class="block" id="mb-text" style="margin-top:12px;padding:14px;font-size:14px;line-height:1.5;overflow-wrap:anywhere"></div>
    <button class="knopf zweit" id="mb-test"></button>`);
  let art = "monat";
  const zeigen = () => {
    const b = berichte[art];
    $$("[data-art]").forEach((k) => k.classList.toggle("aktiv", k.dataset.art === art));
    $("#mb-text").innerHTML = html(b.text);
    $("#mb-test").textContent = `${b.name} testweise senden`;
  };
  $$("[data-art]").forEach((k) => (k.onclick = () => { art = k.dataset.art; zeigen(); }));
  zeigen();
  const sel = $("#mb-dienst");
  api("monatsbericht/dienste").then((l) => {
    if (r.dienst && !l.includes(r.dienst)) l.unshift(r.dienst);
    sel.innerHTML = '<option value="">– bitte wählen –</option>' + l.map((d) => `<option ${d === r.dienst ? "selected" : ""}>${esc(d)}</option>`).join("");
  }).catch((e) => { sel.innerHTML = r.dienst ? `<option selected>${esc(r.dienst)}</option>` : '<option value="">Home Assistant nicht erreichbar</option>'; toast(e.message); });
  const speichern = async (body) => {
    try { await api("monatsbericht", { method: "PUT", body }); return true; }
    catch (e) { toast(e.message); return false; }
  };
  sel.onchange = () => speichern({ dienst: sel.value });
  $("#mb-zeit").onchange = (ev) => speichern({ zeit: ev.target.value });
  const schalter = (id, feld, name, wann) => ($(id).onchange = async (ev) => {
    const an = ev.target.checked;
    if (await speichern({ [feld]: an })) toast(an ? `Kommt ab dem nächsten ${wann} automatisch` : `${name} aus`);
    else ev.target.checked = !an;
  });
  schalter("#mb-aktiv", "aktiv", "Monatsbericht", "1.");
  schalter("#jb-aktiv", "jahr_aktiv", "Jahresbericht", "1. Januar");
  $("#mb-test").onclick = async (ev) => {
    if (!sel.value) { toast("Bitte zuerst einen Dienst wählen"); return; }
    const knopf = ev.currentTarget; knopf.disabled = true;
    try { await api("monatsbericht/senden", { method: "POST", body: { dienst: sel.value, art }, zeitlimit: 30000 }); toast("Gesendet"); }
    catch (e) { toast(e.message); }
    knopf.disabled = false;
  };
}
async function anteileAnsicht() {
  const r = await api("anteile");
  unterseite("Eigenanteile", `<p class="leise" style="font-size:14px;margin:0 4px 8px">Für diese Händler zählt nur dein Anteil, etwa bei einem geteilten Abo. Festlegen kannst du das in einem Eintrag unter „Mein Anteil“ mit dem Haken „Ab jetzt für alle Einträge …“. Ohne Haken gilt ein Anteil nur für den einen Eintrag und steht nicht hier.</p>
    <div class="mehr-liste">${r.map((x) => `<div class="zeile"><span style="min-width:0"><b>${esc(x.name || x.muster)}</b><br><small class="leise">${x.art === "bruch" ? `Anteil ${esc(x.text)}` : x.art === "ha" ? `🏠 ${esc(x.text)}: ${esc((x.ha_entitaeten || "").split(",").join(" + "))}` : `fest ${esc(x.text)}`}</small></span><button class="knopf gefahr klein rechts" data-a="${x.id}" style="width:auto">Entfernen</button></div>`).join("") || '<div class="leer">Noch keine Eigenanteile festgelegt.</div>'}</div>
    ${r.filter((x) => x.next_geteilt).map((x) => `<div class="hinweis" style="display:block"><p style="margin:0 0 10px"><b>${esc(x.name || x.muster)}:</b> ${x.next_geteilt === 1 ? "1 Eintrag aus Next zählt" : `${x.next_geteilt} Einträge aus Next zählen`} nur anteilig, obwohl dort meist schon dein eigener Betrag steht.</p><button class="knopf zweit" data-next="${x.id}" style="width:100%">Wieder voll zählen</button></div>`).join("")}`);
  $$("[data-next]").forEach((b) => (b.onclick = async () => {
    const { anzahl } = await api(`anteile/${b.dataset.next}/next_voll`, { method: "POST" });
    S._zweiJahre = S._zehnJahre = null; toast(`${anzahl} ${anzahl === 1 ? "Eintrag zählt" : "Einträge zählen"} wieder voll`); await metaLaden(); anteileAnsicht();
  }));
  $$("[data-a]").forEach((b) => (b.onclick = async () => {
    const zurueck = confirm("Sollen auch die bisherigen Einträge dieses Händlers wieder mit dem vollen Betrag zählen?\n\nOK = ja, Abbrechen = nur künftige Einträge");
    await api(`anteile/${b.dataset.a}?rueckwirkend=${zurueck}`, { method: "DELETE" }); toast("Eigenanteil entfernt"); anteileAnsicht();
  }));
}

async function regelnAnsicht() {
  const r = await api("regeln");
  unterseite("Gelernte Zuordnungen", `<p class="leise" style="font-size:14px;margin:0 4px 8px">Entstehen, wenn du die Kategorie eines automatisch erfassten Umsatzes änderst oder bestätigst. Sie haben Vorrang vor Verlauf und KI. Im Eintrag lässt sich das mit „Künftig genauso einordnen“ abschalten.</p>
    <div class="mehr-liste">${r.map((x) => `<div class="zeile"><span style="min-width:0"><b>${esc(x.muster)}</b><br><small class="leise">${esc(x.kategorie_icon || "")} ${esc(x.kategorie || "?")}, „${esc(x.bezeichnung || "")}“, ${x.treffer}× genutzt</small></span><button class="knopf gefahr klein rechts" data-r="${x.id}" style="width:auto">Entfernen</button></div>`).join("") || '<div class="leer">Noch keine Zuordnungen gelernt.</div>'}</div>`);
  $$("[data-r]").forEach((b) => (b.onclick = async () => { await api(`regeln/${b.dataset.r}`, { method: "DELETE" }); regelnAnsicht(); }));
}

const TR_TEXT = { ok: "verbunden", login_noetig: "Anmeldung nötig", fehler: "Fehler", unbekannt: "startet", nicht_eingerichtet: "nicht eingerichtet" };
const kurzZeit = (iso) => new Date(iso).toLocaleString("de-DE", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
function trStatusText(t) {
  if (["ok", "unbekannt"].includes(t.zustand)) {
    const z = t.letzter_abruf ? "zuletzt " + kurzZeit(t.letzter_abruf) : TR_TEXT[t.zustand];
    return t.aktiv ? z : z + " · automatisch aus";
  }
  return TR_TEXT[t.zustand] || t.zustand;
}
// „<b>Titel</b> – Erklärung“ und „Titel (lange Erklärung)“: Im iOS-Layout steht die Erklärung klein unter dem Titel
const checkText = (text) => text.includes("</b> – ") ? text.replace("</b> – ", '</b><i class="cz-strich"> – </i><span class="cz-text">') + "</span>"
  : text.replace(/^([^<(]+)( \()([^<]{20,})(\))$/, '$1<i class="cz-strich">$2</i><span class="cz-text">$3</span><i class="cz-strich">$4</i>');
const checkZeile = (id, an, text) => `<label class="check-zeile"><input type="checkbox" id="${id}" ${an ? "checked" : ""}><span>${checkText(text)}</span></label>`;

// Abruf-Einstellungen, gleich für Trade Republic und Banken; nur der Takt unterscheidet sich (Minuten bzw. Uhrzeit)
const abrufBlock = ({ ab, an, takt, text }) => `<div class="abschnitt">Einstellungen</div>
    ${checkZeile("ae-an", an, `<b>Automatisch abrufen</b> – ${text}`)}
    <div class="zwei"><label class="feld"><span>Laufend übernehmen ab</span><input type="date" id="ae-ab" value="${esc(ab)}"></label>
      <div id="ae-takt" ${an ? "" : "hidden"}>${takt}</div></div>`;
const abrufBlockKlicks = () => $("#ae-an").addEventListener("change", (ev) => { $("#ae-takt").hidden = !ev.target.checked; });

async function trAnsicht() {
  const t = (S.tr = await api("tr"));
  if (!t.eingerichtet) { await kontenAnsicht(); return bankHinzufuegen("tr"); }
  const problem = ["login_noetig", "fehler"].includes(t.zustand);
  const ab = (t.import_ab || "").slice(0, 10), konto = S.meta.konten.find((k) => k.typ === "auto_tr");
  const knopfAbruf = `<button class="knopf ${problem ? "zweit" : ""}" id="tr-abruf">Jetzt abrufen</button>`;
  const knopfLogin = `<button class="knopf ${problem ? "" : "zweit"}" id="tr-login">Anmelden</button>`;
  unterseite("Trade Republic", `
    ${problem ? `<div class="hinweis" style="display:block"><b>${t.zustand === "login_noetig" ? "Anmeldung nötig." : "Fehler."}</b> ${esc(t.letzte_meldung)}</div>` : ""}
    <div class="knopfreihe" style="margin-top:0">${problem ? knopfLogin + knopfAbruf : knopfAbruf + knopfLogin}</div>
    <div class="abschnitt">Zugang</div>
    <div class="mehr-liste">
      <div class="zeile">Status<span class="rechts">${esc(trStatusText(t))}</span></div>
      <div class="zeile">Telefonnummer<span class="rechts">${esc(t.telefon_anzeige)}</span></div>
      <div class="zeile">PIN<span class="rechts">${t.pin_gespeichert ? "gespeichert" : "wird bei der Anmeldung abgefragt"}</span></div>
      ${t.letzte_meldung && !problem ? `<div class="zeile" style="display:block"><small class="leise">${esc(t.letzte_meldung)}</small></div>` : ""}
    </div>
    ${t.vor_stichtag ? `<div class="hinweis" style="display:block"><b>${t.vor_stichtag === 1 ? "1 Trade-Republic-Eintrag liegt" : `${t.vor_stichtag} Trade-Republic-Einträge liegen`} vor dem ${new Date(t.import_ab).toLocaleDateString("de-DE")}.</b> Diese Zeit ist schon über Next abgedeckt, ${t.vor_stichtag === 1 ? "er ist" : "sie sind"} also doppelt.
      <div class="knopfreihe" style="margin:8px 0 0"><button class="knopf warnung" id="tr-vorher">${t.vor_stichtag === 1 ? "1 Eintrag" : `${t.vor_stichtag} Einträge`} entfernen</button></div></div>` : ""}
    ${kontoZeile(konto)}
    ${abrufBlock({ ab, an: t.aktiv, text: "mehrmals am Tag, ohne Freigabe",
      takt: `<label class="feld"><span>Abrufen alle (Minuten)</span><input type="number" id="tr-int" min="5" max="1440" inputmode="numeric" value="${t.intervall}"></label>` })}
    <label class="feld"><span>Telefonnummer</span><input id="tr-tel" inputmode="tel" autocomplete="tel" value="${esc(t.telefon)}"></label>
    <label class="feld"><span>PIN ändern bzw. speichern (leer lassen = unverändert)</span><input type="password" id="tr-pin" inputmode="numeric" maxlength="4" autocomplete="new-password"></label>
    <details class="erweitert"><summary>Erweitert: Ereignistypen</summary>
      <label class="feld"><span>Übernommene Ereignistypen (Komma, * als Platzhalter)</span><input id="tr-typen" value="${esc(t.typen.join(", "))}"></label>
      <label class="feld"><span>Ignorieren</span><input id="tr-ign" value="${esc(t.ignorieren.join(", "))}"></label>
      ${Object.keys(t.typen_letzter_abruf || {}).length ? `<small class="leise">Beim letzten Abruf gesehen:</small><pre class="klein">${esc(Object.entries(t.typen_letzter_abruf).map(([k, v]) => `${k}: ${v}`).join("\n"))}</pre>` : ""}
    </details>
    <div class="knopfreihe"><button class="knopf zweit" id="tr-sichern">Einstellungen sichern</button></div>
    <div class="knopfreihe"><button class="knopf zweit" id="tr-voll">Ab Startdatum neu laden</button>${t.pin_gespeichert ? '<button class="knopf zweit" id="tr-pinweg">Gespeicherte PIN löschen</button>' : ""}</div>
    <div class="knopfreihe"><button class="knopf gefahr" id="tr-weg">Trade Republic entfernen</button></div>
    <p class="leise" style="font-size:13px;margin:12px 4px">Trade Republic verlangt bei jeder neuen Anmeldung eine Bestätigung in der TR-App. Danach läuft der Abruf ohne Rückfrage, bis Trade Republic die Sitzung beendet. Dann steht hier „Anmeldung nötig“.</p>`);
  $("#zurueck").onclick = kontenAnsicht;
  abrufBlockKlicks();
  $("#bk-konto")?.addEventListener("click", () => kontoBearbeiten(konto, trAnsicht, true));
  const abruf = (voll) => abrufBlatt({ tr: t, danach: trAnsicht, starten: () => trAbrufen(voll) });
  $("#tr-abruf").onclick = () => abruf(false);
  $("#tr-voll").onclick = () => abruf(true);
  $("#tr-login").onclick = () => trAnmelden("", () => trAnsicht());
  $("#tr-vorher")?.addEventListener("click", async () => {
    if (!confirm(`${t.vor_stichtag} Trade-Republic-Einträge vor dem ${new Date(t.import_ab).toLocaleDateString("de-DE")} löschen?`)) return;
    try { const r = await api("tr/vor_stichtag_entfernen", { method: "POST" }); toast(`${r.entfernt} Einträge entfernt`); await metaLaden(); trAnsicht(); }
    catch (err) { toast(err.message); }
  });
  $("#tr-sichern").onclick = async () => {
    const liste = (id) => $(id).value.split(",").map((x) => x.trim()).filter(Boolean);
    const body = { intervall: +$("#tr-int").value || 15, aktiv: $("#ae-an").checked, typen: liste("#tr-typen"), ignorieren: liste("#tr-ign") };
    if ($("#ae-ab").value !== ab) body.import_ab = $("#ae-ab").value ? $("#ae-ab").value + "T00:00:00" : "";
    if ($("#tr-tel").value.trim() && $("#tr-tel").value.trim() !== t.telefon) body.telefon = $("#tr-tel").value;
    if ($("#tr-pin").value) body.pin = $("#tr-pin").value;
    try {
      const n = await api("tr", { method: "PUT", body });
      toast("Gesichert");
      if (body.telefon && n.telefon !== t.telefon) trAnmelden(body.pin || "", () => trAnsicht()); else trAnsicht();
    } catch (err) { toast(err.message); }
  };
  $("#tr-pinweg")?.addEventListener("click", async () => { await api("tr", { method: "PUT", body: { pin: "" } }); toast("PIN gelöscht"); trAnsicht(); });
  $("#tr-weg").onclick = async () => {
    if (!confirm("Trade Republic entfernen? Telefonnummer, PIN und Sitzung werden gelöscht. Bereits übernommene Einträge bleiben erhalten.")) return;
    await api("tr", { method: "DELETE" }); S.tr = null; toast("Trade Republic entfernt"); kontenAnsicht();
  };
}

function trAnmelden(pin = "", danach = null, speichern = false) {
  sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><span style="width:60px"></span><h3>Trade Republic</h3><span style="width:60px"></span></div><div id="trlog"><div class="leer">Verbinde mit Trade Republic …</div></div>`);
  let laeuft = true, angezeigt = "";
  const zeigen = (s) => {
    const box = $("#trlog");
    if (!box) { laeuft = false; return; }
    if (s.zustand === angezeigt && s.zustand === "warte") return;
    angezeigt = s.zustand;
    if (s.zustand === "pin_noetig") {
      laeuft = false;
      box.innerHTML = `<label class="feld"><span>PIN der Trade-Republic-App</span><input id="tl-pin" type="password" inputmode="numeric" maxlength="4" autocomplete="current-password"></label>
        ${checkZeile("tl-merken", false, "PIN im Add-on speichern")}
        <div class="knopfreihe"><button class="knopf" id="tl-ok">Weiter</button><button class="knopf zweit" id="tl-zu">Abbrechen</button></div>`;
      setTimeout(() => $("#tl-pin")?.focus(), 250);
      $("#tl-zu").onclick = sheetSchliessen;
      $("#tl-ok").onclick = () => {
        const p = $("#tl-pin").value.trim();
        if (!/^\d{4}$/.test(p)) { toast("Die PIN hat 4 Ziffern"); return; }
        trAnmelden(p, danach, $("#tl-merken").checked);
      };
    } else if (s.zustand === "code_noetig") {
      laeuft = false;
      box.innerHTML = `<label class="feld"><span>Code aus der Authenticator-App</span><input id="tl-code" inputmode="numeric" autocomplete="one-time-code"></label>
        <div class="knopfreihe"><button class="knopf" id="tl-ok">Bestätigen</button><button class="knopf zweit" id="tl-zu">Abbrechen</button></div>`;
      $("#tl-zu").onclick = sheetSchliessen;
      $("#tl-ok").onclick = async () => {
        box.innerHTML = '<div class="leer">Prüfe Code …</div>'; angezeigt = "";
        try { zeigen(await api("tr/login", { method: "POST", body: { code: $("#tl-code")?.value || "" } })); } catch (err) { zeigen({ zustand: "fehler", meldung: err.message }); }
      };
    } else if (s.zustand === "warte") {
      box.innerHTML = `<div style="text-align:center;padding:18px 0"><div style="font-size:44px">📲</div><p style="font-size:17px;font-weight:600;margin:8px 0">In der Trade-Republic-App bestätigen</p><p class="leise">Die Anfrage ist gerade auf deinem Handy angekommen. Danach hierher zurückkehren.</p></div>
        <div class="knopfreihe"><a class="knopf" id="tl-app" href="${TR_APP}">Trade Republic öffnen</a><button class="knopf zweit" id="tl-zu">Schließen</button></div>`;
      $("#tl-zu").onclick = sheetSchliessen;
    } else {
      laeuft = false;
      const ok = s.zustand === "ok";
      const text = s.meldung === "Angemeldet" ? "Angemeldet. Die Umsätze werden jetzt im Hintergrund abgerufen." : s.meldung;
      box.innerHTML = `<div class="hinweis ${ok ? "ok" : ""}"><span>${esc(text)}</span></div>
        <div class="knopfreihe"><button class="knopf" id="tl-fertig">${ok ? "Fertig" : "Schließen"}</button></div>`;
      $("#tl-fertig").onclick = async () => { sheetSchliessen(); await metaLaden(); danach?.(); };
    }
  };
  (async () => {
    try { zeigen(await api("tr/login", { method: "POST", body: pin ? { pin, pin_speichern: speichern } : {} })); }
    catch (err) { zeigen({ zustand: "fehler", meldung: err.message }); return; }
    while (laeuft) {
      await new Promise((r) => setTimeout(r, 2000));
      if (!laeuft || $("#sheet").hidden) break;
      try { zeigen(await api("tr/login")); } catch (_) { /* weiter versuchen */ }
    }
  })();
}
const kostenText = (eur, usd = null) => {
  const v = eur ?? usd;
  if (v == null) return "–";
  const zeichen = eur != null ? "€" : "$";
  if (v >= 1) return v.toLocaleString("de-DE", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " " + zeichen;
  const cent = v * 100;
  return cent.toLocaleString("de-DE", { maximumFractionDigits: cent && cent < 0.1 ? 3 : 2 }) + (eur != null ? " ct" : " ¢");
};
const tokenText = (n) => n >= 1e6 ? (n / 1e6).toLocaleString("de-DE", { maximumFractionDigits: 1 }) + " Mio." : n.toLocaleString("de-DE");

function kiVerbrauch(n) {
  const box = $("#ki-verbrauch");
  if (!box) return;
  const [heute, monat, gesamt] = n.zeitraeume;
  const kachel = (titel, z) => `<div class="ki-kachel"><small>${titel}</small><b>${kostenText(z.eur, z.usd)}</b><small>${z.anfragen.toLocaleString("de-DE")} ${z.anfragen === 1 ? "Anfrage" : "Anfragen"}</small></div>`;
  const tage = n.tage.map((t) => ({ label: ausIso(t.tag).toLocaleDateString("de-DE", { day: "numeric", month: "short" }) + ` · ${t.anfragen} Anfr.`, kurz: ausIso(t.tag).getDate() + ".", wert: t.eur ?? t.usd }));
  const fmt = (w) => kostenText(n.usd_eur ? w : null, n.usd_eur ? null : w);
  const diagramm = n.tage.some((t) => t.anfragen) ? balken(tage, { hoehe: 110, titel: "KI-Kosten je Tag", maxLabels: 6, format: fmt, mindestMax: 1e-9 }).svg : "";
  const zweckZeile = (z) => {
    const einheit = z.zweck === "beleg" ? (z.anzahl === 1 ? "Bon" : "Bons") : z.zweck === "kategorisierung" ? "Umsätze" : "Tests";
    const schnitt = z.anzahl ? ` · Ø ${kostenText(z.eur != null ? z.eur / z.anzahl : null, z.eur == null ? z.usd / z.anzahl : null)} je ${z.zweck === "beleg" ? "Bon" : "Umsatz"}` : "";
    return `<div class="zeile" style="display:block">${esc(z.name)}<span class="rechts" style="float:right">${kostenText(z.eur, z.usd)}</span><br><small class="leise">${z.anfragen} ${z.anfragen === 1 ? "Anfrage" : "Anfragen"}${z.zweck !== "test" ? ` für ${z.anzahl} ${einheit}` : ""}${z.zweck !== "test" ? schnitt : ""}${z.fehler ? ` · ${z.fehler} fehlgeschlagen` : ""}</small></div>`;
  };
  const p = n.preis;
  box.innerHTML = `
    <div class="ki-kacheln">${kachel("Heute", heute)}${kachel(MONATE[new Date().getMonth()], monat)}${kachel("Gesamt", gesamt)}</div>
    ${diagramm ? `<div class="block" style="padding:10px 12px 6px" id="ki-diagramm"><small class="leise">Letzte 30 Tage, Balken antippen für Details</small>${diagramm}<div class="diagramm-info" id="ki-diagramm-info"></div></div>` : ""}
    ${n.zwecke_monat.length ? `<div class="mehr-liste">${n.zwecke_monat.map(zweckZeile).join("")}
      <div class="zeile">Tokens im ${MONATE[new Date().getMonth()]}<span class="rechts">${tokenText(monat.eingabe)} ein · ${tokenText(monat.ausgabe)} aus</span></div></div>` : '<div class="leer" style="padding:14px">Noch keine KI-Anfragen gezählt.</div>'}
    ${monat.ohne_preis ? `<div class="hinweis" style="display:block">Für ${monat.ohne_preis} Anfragen ist kein Preis bekannt. Trag unten den Preis für das Modell ein.</div>` : ""}
    <div class="zwei" style="margin-top:12px"><label class="feld"><span>Eingabe, $ je 1 Mio. Tokens</span><input id="preis-ein" inputmode="decimal" value="${p ? String(p.eingabe).replace(".", ",") : ""}"></label>
      <label class="feld"><span>Ausgabe, $ je 1 Mio. Tokens</span><input id="preis-aus" inputmode="decimal" value="${p ? String(p.ausgabe).replace(".", ",") : ""}"></label></div>
    <div class="knopfreihe" style="margin-top:0"><button class="knopf zweit" id="preis-sichern">Preis sichern</button>${p && p.quelle === "eigen" && n.standard_preis ? '<button class="knopf zweit" id="preis-standard">Listenpreis verwenden</button>' : ""}</div>
    <p class="leise" style="font-size:13px;margin:8px 4px">Gezählt ${n.seit ? "seit " + new Date(n.seit).toLocaleDateString("de-DE") : "ab jetzt"}: nur Anfragen dieses Add-ons, mit den Tokenzahlen aus den Antworten der API. Die Kosten sind Tokens mal Preis für ${esc(n.modell)} (${p ? (p.quelle === "eigen" ? "eigener Preis" : "Listenpreis von Anthropic, Stand " + esc(n.stand_preise)) : "kein Preis bekannt"})${n.usd_eur ? `, umgerechnet mit dem EZB-Kurs (1 $ = ${n.usd_eur.toLocaleString("de-DE", { maximumFractionDigits: 4 })} €)` : ""}. Verbindlich ist die Abrechnung in der Anthropic Console unter „Usage“ und „Cost“.</p>`;
  if (diagramm) balkenKlicks($("#ki-diagramm"), tage, $("#ki-diagramm-info"), null, fmt);
  const preisSenden = async (body) => {
    try { kiVerbrauch(await api("ki/preise", { method: "PUT", body: { modell: n.modell, ...body } })); toast("Preis gesichert"); }
    catch (err) { toast(err.message); }
  };
  $("#preis-sichern").onclick = () => preisSenden({ eingabe: $("#preis-ein").value, ausgabe: $("#preis-aus").value });
  $("#preis-standard")?.addEventListener("click", () => preisSenden({ standard: true }));
}

async function kiAnsicht() {
  const [, nutzung] = await Promise.all([metaLaden(), api("ki/nutzung")]);
  const ki = S.meta.ki;
  unterseite("KI-Kategorisierung", `<div class="mehr-liste">
      <div class="zeile">Status<span class="rechts">${ki.aktiv ? "aktiv" : "aus (kein API-Key oder deaktiviert)"}</span></div>
      <div class="zeile">Modell<span class="rechts">${esc(ki.modell)}</span></div>
      ${ki.letzter_fehler ? `<div class="zeile" id="ki-fehler" style="display:block"><small style="color:var(--pruefen)">${esc(ki.letzter_fehler)}</small></div>` : ""}
    </div>
    <div class="abschnitt">Verbrauch</div>
    <div id="ki-verbrauch"></div>
    <div class="abschnitt">Einordnung</div>
    <p class="leise" style="font-size:14px;margin:0 4px 8px">Reihenfolge: gelernte Zuordnung, dann eigener Verlauf (seit 2013), erst danach Claude. An Claude gehen Händlername, Betrag und Datum der unbekannten Umsätze, deine Kategorien mit typischen Bezeichnungen als Beispiele und, falls eingetragen, dein Wohnort. Beim Kassenbon-Scan geht zusätzlich das Foto des Bons an Claude; gespeichert wird es nicht. API-Key und Modell stellst du in den Add-on-Optionen ein.</p>
    <label class="feld"><span>Wohnort (optional, hilft bei lokalen Händlern)</span><input id="ki-wohnort" placeholder="z. B. Musterstadt" value="${esc(S.meta.einstellungen.wohnort || "")}"></label>
    <label class="feld"><span>Mehrdeutige Händler (landen immer in „Prüfen“, Komma-getrennt; „paypal!“ = jede PayPal-Zahlung, sonst nur ohne erkennbaren Händler)</span><input id="ki-mehrdeutig" value="${esc(S.meta.einstellungen.mehrdeutig.join(", "))}"></label>
    <div class="knopfreihe" style="margin-top:0"><button class="knopf zweit" id="ki-sichern">Sichern</button></div>
    <label class="feld"><span>Test mit Händlername</span><input id="testname" value="BACKSTUBE SIMON GMBH 0815"></label>
    <div class="knopfreihe"><button class="knopf" id="test" ${ki.aktiv ? "" : "disabled"}>Testen</button><button class="knopf zweit" id="neu">Offene Einträge neu einordnen</button></div>
    <div id="ergebnis"></div>`);
  kiVerbrauch(nutzung);
  const neuLaden = async () => { try { kiVerbrauch(await api("ki/nutzung")); } catch (_) { /* egal */ } };
  $("#test").onclick = async () => {
    try { const r = await api("ki/test", { method: "POST", body: { haendler: $("#testname").value } }); $("#ki-fehler")?.remove(); metaLaden(); $("#ergebnis").innerHTML = `<div class="hinweis ok">${esc(r.haendler)} → <b style="color:inherit">${esc(r.kategorie)}</b>, „${esc(r.bezeichnung)}“, ${Math.round(r.sicherheit * 100)} % sicher</div>`; }
    catch (err) { $("#ergebnis").innerHTML = `<div class="hinweis">${esc(err.message)}</div>`; }
    neuLaden();
  };
  $("#ki-sichern").onclick = async () => {
    await api("einstellungen", { method: "PUT", body: { wohnort: $("#ki-wohnort").value, mehrdeutig: $("#ki-mehrdeutig").value.split(",").map((x) => x.trim()).filter(Boolean) } });
    toast("Gesichert"); await metaLaden();
  };
  $("#neu").onclick = async () => { const r = await api("pruefen/neu_kategorisieren", { method: "POST" }); toast(`${r.bearbeitet} Einträge neu eingeordnet`); await metaLaden(); neuLaden(); };
}

function exportSheet(filter) {
  const heute = new Date();
  sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Schließen</button><h3>Export</h3><span style="width:60px"></span></div>
    <div class="gruppe"><div class="zwei"><label class="feld"><span>Von</span><input type="date" id="evon" value="${esc(filter.von || `${heute.getFullYear()}-01-01`)}"></label>
    <label class="feld"><span>Bis</span><input type="date" id="ebis" value="${esc(filter.bis || isoTag(heute))}"></label></div></div>
    ${filter.q || filter.kategorie || filter.konto || filter.herkunft ? `<p class="leise" style="font-size:13px">Aktive Filter aus der Suche werden übernommen.</p>` : ""}
    <div class="knopfreihe"><button class="knopf" id="xlsx">Excel (.xlsx)</button><button class="knopf zweit" id="csv">CSV</button></div>
    <div class="knopfreihe"><button class="knopf zweit" id="ablage">Excel im Ordner /share/ausgaben ablegen</button></div>
    <p class="leise" style="font-size:13px">Falls der Download in der Home-Assistant-App nicht startet: Datei im Share-Ordner ablegen und per Samba oder Cyberduck abholen.</p>`);
  const laden = async (format) => {
    const p = qs({ ...filter, pruefen: filter.pruefen ? 1 : "", offen: filter.offen ? 1 : "", von: $("#evon").value, bis: $("#ebis").value, format });
    try {
      const r = await api("export?" + p, { roh: true });
      const blob = await r.blob();
      const name = (r.headers.get("Content-Disposition") || "").match(/filename="(.+)"/)?.[1] || `ausgaben.${format}`;
      const url = URL.createObjectURL(blob);
      const a = Object.assign(document.createElement("a"), { href: url, download: name });
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 4000);
    } catch (err) { toast(err.message); }
  };
  $("#xlsx").onclick = () => laden("xlsx");
  $("#ablage").onclick = async () => {
    try { const r = await api("export?" + qs({ ...filter, pruefen: filter.pruefen ? 1 : "", offen: filter.offen ? 1 : "", von: $("#evon").value, bis: $("#ebis").value, ablage: 1 })); toast("Abgelegt: " + r.pfad); }
    catch (err) { toast(err.message); }
  };
  $("#csv").onclick = () => laden("csv");
}
function importSheet() {
  sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Schließen</button><h3>Next importieren</h3><span style="width:60px"></span></div>
    <p style="font-size:14.5px">Wähle den Excel-Export aus Next („Alle Daten“). Bereits importierte Zeilen werden erkannt und übersprungen.</p>
    <label class="feld"><span>Datei (.xls)</span><input type="file" id="datei" accept=".xls,.xlsx,application/vnd.ms-excel"></label>
    <label class="feld"><span>Nur Einträge bis einschließlich (leer = alle)</span><input type="date" id="ibis"></label>
    <label class="schalter" style="display:flex;gap:8px;align-items:center;font-size:14.5px;margin:4px 2px"><input type="checkbox" id="itr" checked> Trade Republic ab dem Folgetag übernehmen</label>
    <div class="knopfreihe"><button class="knopf" id="los">Importieren</button></div><div id="iergebnis"></div>`);
  $("#los").onclick = async () => {
    const f = $("#datei").files[0];
    if (!f) { toast("Bitte eine Datei wählen"); return; }
    const fd = new FormData(); fd.append("datei", f);
    if ($("#ibis").value) { fd.append("bis", $("#ibis").value); if ($("#itr").checked) fd.append("tr_folgetag", "1"); }
    $("#los").disabled = true; $("#los").textContent = "Importiere …";
    try {
      const r = await api("import/next", { method: "POST", body: fd });
      const ab = r.tr_import_ab ? new Date(r.tr_import_ab).toLocaleDateString("de-DE") : "–";
      $("#iergebnis").innerHTML = `<div class="hinweis ok"><span>${r.neu.toLocaleString("de-DE")} neu, ${r.schon_vorhanden.toLocaleString("de-DE")} schon vorhanden${r.nach_stichtag ? `, ${r.nach_stichtag.toLocaleString("de-DE")} nach dem Stichtag ausgelassen` : ""}${r.tr_entfernt ? `, ${r.tr_entfernt.toLocaleString("de-DE")} doppelte Trade-Republic-Einträge davor entfernt` : ""}. Trade Republic wird ab ${esc(ab)} übernommen.</span></div>
        <div class="knopfreihe"><button class="knopf zweit" id="itr-laden">Trade Republic jetzt ab ${esc(ab)} laden</button></div>`;
      $("#itr-laden").onclick = () => abrufBlatt({ tr: {}, starten: async () => {
        const t = await api("tr/abrufen?voll=true", { method: "POST" });
        return { tr: { neu: t.neu, zustand: t.status.zustand, meldung: t.status.letzte_meldung } };
      } });
      await metaLaden();
    } catch (err) { $("#iergebnis").innerHTML = `<div class="hinweis">${esc(err.message)}</div>`; }
    $("#los").disabled = false; $("#los").textContent = "Importieren";
  };
}

function zuruecksetzenSheet() {
  const ab = (S.meta.tr.import_ab || "").slice(0, 10);
  sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Abbrechen</button><h3>Alle Einträge löschen</h3><span style="width:60px"></span></div>
    <p style="font-size:14.5px">Löscht alle ${S.meta.anzahl_gesamt.toLocaleString("de-DE")} Einträge. Kategorien, Konten, die Trade-Republic-Anmeldung und die Einstellungen bleiben erhalten. Danach kannst du Next und Trade Republic neu importieren.</p>
    <label class="feld"><span>Trade Republic übernehmen ab</span><input type="date" id="zab" value="${esc(ab)}"></label>
    <label class="schalter" style="display:flex;gap:8px;align-items:center;font-size:14.5px;margin:4px 2px"><input type="checkbox" id="zregeln"> Gelernte Zuordnungen auch löschen</label>
    <label class="feld"><span>Zur Bestätigung LÖSCHEN eintippen</span><input id="zok" autocomplete="off" autocapitalize="characters"></label>
    <div class="knopfreihe"><button class="knopf warnung" id="zlos" disabled>Endgültig löschen</button></div>
    <p class="leise" style="font-size:13px">Lässt sich nicht rückgängig machen, außer über ein Home-Assistant-Backup.</p>`);
  $("#zok").oninput = () => { $("#zlos").disabled = $("#zok").value.trim().toUpperCase() !== "LÖSCHEN"; };
  $("#zlos").onclick = async () => {
    try {
      const r = await api("admin/zuruecksetzen", { method: "POST", body: {
        bestaetigung: $("#zok").value, regeln_loeschen: $("#zregeln").checked,
        tr_import_ab: $("#zab").value ? $("#zab").value + "T00:00:00" : "" } });
      sheetSchliessen(); toast(`${r.geloescht.toLocaleString("de-DE")} Einträge gelöscht`);
      await metaLaden(); mehrAnsicht();
    } catch (err) { toast(err.message); }
  };
}

// ---------------------------------------------------------------- Doppelte Eintraege
const QUELLEN = { tr: "Trade Republic", next: "Next", manuell: "von Hand", bank: "Bank" };
function dupIgnoriert() { try { return JSON.parse(localStorage.getItem("ausgaben_dup_ignoriert") || "[]"); } catch (_) { return []; } }
function dupIgnorieren(liste) { try { localStorage.setItem("ausgaben_dup_ignoriert", JSON.stringify(liste.slice(-3000))); } catch (_) { /* egal */ } }

function doppelteFinden(eintraege, maxTage) {
  const toepfe = new Map();
  for (const e of eintraege) {
    if (!e.betrag) continue;
    const k = `${e.waehrung}|${Math.round(e.betrag * 100)}`;
    if (!toepfe.has(k)) toepfe.set(k, []);
    toepfe.get(k).push(e);
  }
  const paare = [];
  for (const liste of toepfe.values()) {
    if (liste.length < 2) continue;
    liste.sort((a, b) => a.datum.localeCompare(b.datum));
    for (let i = 0; i < liste.length; i++) {
      for (let j = i + 1; j < liste.length; j++) {
        const a = liste[i], b = liste[j];
        const tage = tageZwischen(a.datum, b.datum);
        if (tage > maxTage) break;
        // Zwei echte Bankumsaetze sind kein Duplikat, ebenso Teile einer Aufteilung
        if (a.quelle === "tr" && b.quelle === "tr") continue;
        if (a.quelle === "bank" && b.quelle === "bank" && a.konto_id === b.konto_id) continue;
        const ra = a.quelle_ref || "", rb = b.quelle_ref || "";
        if (ra && rb && (ra.split("#")[0] === rb.split("#")[0])) continue;
        const verschieden = a.quelle !== b.quelle;
        const gleicherName = (a.bezeichnung || "").trim().toLowerCase() === (b.bezeichnung || "").trim().toLowerCase();
        paare.push({ a, b, tage, verschieden, gleicherName, schluessel: [a.id, b.id].sort((x, y) => x - y).join("-"),
          rang: (verschieden ? 0 : 2) + (gleicherName || verschieden ? 0 : 1) + tage / 10 });
      }
    }
  }
  return paare.sort((x, y) => x.rang - y.rang || y.a.datum.localeCompare(x.a.datum));
}

async function doppelteAnsicht() {
  S.dup ??= { monate: 6, nurQuellen: false, tage: 2 };
  const o = S.dup;
  S.unterseiteNeu = { titel: "Doppelte Einträge", fn: doppelteAnsicht };
  unterseite("Doppelte Einträge", '<div class="leer">Suche …</div>');
  const von = o.monate ? isoTag(new Date(new Date().getFullYear(), new Date().getMonth() - o.monate, 1)) : "";
  const alle = [];
  for (let offset = 0; offset < 50000;) {
    const r = await api("eintraege?" + qs({ von, limit: 2000, offset, sortierung: "alt" }));
    alle.push(...r.eintraege); offset += r.eintraege.length;
    if (!r.eintraege.length || offset >= r.anzahl) break;
  }
  const ignoriert = new Set(dupIgnoriert());
  let paare = doppelteFinden(alle, o.tage).filter((p) => !ignoriert.has(p.schluessel));
  if (o.nurQuellen) paare = paare.filter((p) => p.verschieden);
  const gesamt = paare.length;
  paare = paare.slice(0, 150);
  const datum = (t) => `${WT[ausIso(t).getDay()]}, ${ausIso(t).toLocaleDateString("de-DE", { day: "numeric", month: "short", year: "2-digit" })}${t.slice(11, 16) !== "00:00" ? " " + t.slice(11, 16) : ""}`;
  const zeile = (e) => {
    const k = kat(e.kategorie_id);
    return `<div class="dup-zeile" data-id="${e.id}">
      <span class="ic" style="${icFarbe(k?.farbe || "#9AA3AE")}">${esc(k?.icon || "❔")}</span>
      <span style="min-width:0"><span class="titel">${esc(e.bezeichnung || e.haendler_roh || "Ohne Bezeichnung")}</span>
        <small class="leise">${esc(datum(e.datum))} · ${esc(e.quelle === "bank" ? e.konto || "Bank" : QUELLEN[e.quelle] || e.quelle)}${k ? " · " + esc(k.name) : ""}</small></span>
      <button class="knopf gefahr klein" data-del="${e.id}">Löschen</button></div>`;
  };
  ansicht.innerHTML = `<div class="kopf"><button class="rund" id="zurueck" aria-label="Zurück">‹</button><h1>Doppelte Einträge</h1></div>
    <div class="chips">${[[3, "3 Monate"], [6, "6 Monate"], [12, "12 Monate"], [0, "Alles"]].map(([m, t]) => `<button class="chip ${o.monate === m ? "aktiv" : ""}" data-m="${m}">${t}</button>`).join("")}
      <button class="chip ${o.nurQuellen ? "aktiv" : ""}" id="d-quellen">Nur verschiedene Quellen</button>
      <button class="chip ${o.tage === 0 ? "aktiv" : ""}" id="d-tag">Nur gleicher Tag</button></div>
    <p class="leise" style="font-size:13.5px;margin:8px 4px">${gesamt ? `${gesamt} mögliche ${gesamt === 1 ? "Doppelung" : "Doppelungen"}: gleicher Betrag, höchstens ${o.tage === 0 ? "am selben Tag" : o.tage + " Tage Abstand"}. Wahrscheinlichste zuerst.` : "Keine möglichen Doppelungen gefunden."}${gesamt > 150 ? " Angezeigt werden die ersten 150." : ""}</p>
    ${paare.map((p) => `<div class="pruefkarte" data-p="${p.schluessel}">
      <div class="oben"><b class="zahl">${geld(p.a.betrag, p.a.waehrung)}</b>
        <span class="leise" style="font-size:13px">${p.tage === 0 ? "selber Tag" : p.tage === 1 ? "1 Tag Abstand" : p.tage + " Tage Abstand"}${p.verschieden ? ' · <span class="marke pruefen">verschiedene Quellen</span>' : ""}</span></div>
      ${zeile(p.a)}${zeile(p.b)}
      <div class="knopfreihe"><button class="knopf zweit klein" data-ok="${p.schluessel}">Kein Duplikat</button></div></div>`).join("")}
    ${ignoriert.size ? `<div style="text-align:center;margin:14px 0"><button class="knopf zweit klein" id="d-reset">${ignoriert.size} als „kein Duplikat“ markierte wieder anzeigen</button></div>` : ""}`;
  $("#zurueck").onclick = mehrAnsicht;
  $$("[data-m]").forEach((b) => (b.onclick = () => { o.monate = +b.dataset.m; doppelteAnsicht(); }));
  $("#d-quellen").onclick = () => { o.nurQuellen = !o.nurQuellen; doppelteAnsicht(); };
  $("#d-tag").onclick = () => { o.tage = o.tage === 0 ? 2 : 0; doppelteAnsicht(); };
  $("#d-reset")?.addEventListener("click", () => { dupIgnorieren([]); doppelteAnsicht(); });
  $$("[data-ok]").forEach((b) => (b.onclick = () => {
    dupIgnorieren([...dupIgnoriert(), b.dataset.ok]);
    b.closest(".pruefkarte").remove();
  }));
  $$(".dup-zeile").forEach((z) => {
    const e = alle.find((x) => x.id === +z.dataset.id);
    z.children[1].onclick = () => erfassen(e);
  });
  $$("[data-del]").forEach((b) => (b.onclick = async () => {
    const id = +b.dataset.del, e = alle.find((x) => x.id === id);
    if (!confirm(`„${e.bezeichnung || e.haendler_roh}“ vom ${ausIso(e.datum).toLocaleDateString("de-DE")} über ${geld(e.betrag, e.waehrung)} löschen?`)) return;
    try {
      await api(`eintraege/${id}`, { method: "DELETE" });
      // Alle Karten mit diesem Eintrag entfernen
      $$(`.dup-zeile[data-id="${id}"]`).forEach((x) => x.closest(".pruefkarte")?.remove());
      toast("Eintrag gelöscht");
    } catch (err) { toast(err.message); }
  }));
}

// ---------------------------------------------------------------- Banken (FinTS)
const BANK_LOGIN = { dkb: "Anmeldename", comdirect: "Zugangsnummer" };
// Eine Seite für alles: verbundene Banken (Tippen öffnet Zugang und Abruf) und selbst geführte Konten
async function kontenAnsicht() {
  let d = { banken: [], umbuchung_begriffe: [] }, t = { eingerichtet: false }, bo = { eingerichtet: false }, offline = false;
  try { [d, t, bo] = await Promise.all([api("banken"), api("tr"), api("bondora")]); S.banken = d; S.tr = t; S.bondora = bo; }
  catch (e) { if (!e.offline) throw e; offline = true; } // ohne Netz wenigstens die Konten zeigen
  const zustand = (b) => !b.aktiv ? "deaktiviert" : b.job && ["laeuft", "tan_noetig"].includes(b.job.zustand) ? "läuft …"
    : b.meldung ? "Fehler" : b.letzter_abruf ? "zuletzt " + kurzZeit(b.letzter_abruf)
    : b.konten.length ? "verbunden" : "noch nicht verbunden";
  const konten = S.meta.konten, fints = d.banken, achtung = '<span class="marke pruefen">!</span>';
  const trKonto = t.eingerichtet && konten.find((k) => k.typ === "auto_tr");
  const verbunden = new Set([trKonto?.id, ...fints.map((b) => b.konto_id)]);
  const eigene = konten.filter((k) => !verbunden.has(k.id));
  const zeile = (attr, k, name, unten, rechts = "", blass = false) => `<button ${attr} ${blass ? 'style="opacity:.55"' : ""}>${kontoSymbol(k)}<span style="flex:1;min-width:0;overflow-wrap:anywhere">${esc(name)}${unten ? `<br><small class="leise">${esc(unten)}</small>` : ""}</span>${rechts}</button>`;
  const bankZeile = (b) => {
    const k = konten.find((x) => x.id === b.konto_id) || { icon: "🏦", name: b.name };
    return zeile(`data-b="${b.id}"`, k, k.name, [k.name === b.name ? "" : b.name, `${b.konten.filter((x) => x.aktiv).length} von ${b.konten.length} Konten`, zustand(b), k.archiviert ? "archiviert" : ""].filter(Boolean).join(" · "),
      (b.offen_nachholen ? `<span class="marke pruefen">${b.offen_nachholen} offen</span>` : "") + (b.meldung && b.aktiv ? achtung : ""), !b.aktiv || k.archiviert);
  };
  const banken = [
    t.eingerichtet ? zeile('id="b-tr"', trKonto || { icon: "🟦" }, trKonto?.name || "Trade Republic", trStatusText(t), ["login_noetig", "fehler"].includes(t.zustand) ? achtung : "") : "",
    ...fints.map(bankZeile),
    bo.eingerichtet ? zeile('id="b-bondora"', { icon: "🌱" }, "Bondora", ["Go & Grow", bo.meldung ? "Fehler" : bo.letzter_abruf ? "zuletzt " + kurzZeit(bo.letzter_abruf) : ""].filter(Boolean).join(" · "), bo.meldung ? achtung : "") : ""].join("");
  const pidFehlt = fints.length && !d.produkt_id;
  const abrufbar = t.eingerichtet || bo.eingerichtet || fints.some((b) => b.abrufbar && b.aktiv && b.pin_gespeichert); // wie in allesAktualisieren
  unterseite("Konten & Banken", `
    ${pidFehlt ? `<div class="hinweis" style="display:block"><b>Produkt-ID fehlt.</b> DKB, comdirect und andere Banken lassen den Abruf nur mit einer registrierten FinTS-Produkt-ID zu. Beantragen kannst du sie kostenlos auf fints.org unter Hersteller → Produktregistrierung. Trag sie unten ein, sobald die E-Mail da ist.</div>` : ""}
    ${offline ? '<div class="hinweis" style="display:block">Offline: Der Stand der Bankverbindungen ist gerade nicht abrufbar.</div>' : `<div class="abschnitt">Mit Bank verbunden</div>
    <div class="mehr-liste">${banken || '<div class="leer">Noch keine Bank verbunden.</div>'}</div>
    <div class="knopfreihe">${abrufbar ? '<button class="knopf" id="b-alle">Alle abrufen</button>' : ""}<button class="knopf zweit" id="b-neu">Bank hinzufügen</button></div>
    ${banken ? alleUmsaetzeZeile : ""}`}
    <div class="abschnitt">${offline ? "Konten" : "Selbst geführt"}</div>
    <div class="mehr-liste">${eigene.map((k) => zeile(`data-k="${k.id}"`, k, k.name, k.archiviert ? "archiviert" : "", "", k.archiviert)).join("") || '<div class="leer">Keine weiteren Konten.</div>'}</div>
    <div class="knopfreihe"><button class="knopf zweit" id="k-neu">Konto anlegen</button></div>
    ${offline ? "" : `<div class="abschnitt">Einstellungen</div>
    ${checkZeile("b-bargeld", S.meta.einstellungen.bargeld_ignorieren !== false, "<b>Bargeldabhebungen ignorieren</b> – Abhebungen am Automaten werden nicht als Ausgabe übernommen (Trade Republic und Banken); das Bargeld erfasst du beim Ausgeben.")}
    ${fints.length ? checkZeile("b-ueber", d.ueberweisen_aktiv, "<b>Umbuchen und Überweisen erlauben</b> – Knöpfe dafür stehen unter Mehr → Vermögen. Jeden Auftrag gibst du bei deiner Bank frei; Umbuchungen zwischen eigenen Konten führen manche Banken ohne Freigabe aus.") : ""}
    ${fints.length || d.produkt_id ? `<details class="erweitert" ${pidFehlt ? "open" : ""}><summary>Umbuchungen und FinTS-Zugang</summary>
      <label class="feld"><span>Umbuchungen erkennen an (Wörter im Text der Buchung, mit Komma getrennt)</span><textarea id="b-umb">${esc(d.umbuchung_begriffe.join(", "))}</textarea></label>
      <label class="feld"><span>Eigene Konten (Namen der Empfänger, mit Komma getrennt)</span><textarea id="b-empf">${esc(d.umbuchung_empfaenger.join(", "))}</textarea></label>
      ${checkZeile("b-eigen", d.umbuchung_eigener_name, `<b>Überweisungen an den Kontoinhaber auslassen</b> – auch wenn das Zielkonto nicht verbunden ist${d.konto_inhaber.length ? `. Erkannt: ${d.konto_inhaber.join(", ")}` : ". Den Namen meldet die Bank beim nächsten Abruf"}.`)}
      <p class="leise" style="font-size:13px;margin:8px 4px 12px">Überweisungen an verbundene Konten (gleiche IBAN), an diese Empfänger und Buchungen mit diesen Begriffen gelten als Umbuchung und zählen nicht als Ausgabe.</p>
      <label class="feld"><span>FinTS-Produkt-ID (aus der Registrierungs-E-Mail)</span><input id="b-pid" value="${esc(d.produkt_id)}" autocomplete="off" autocapitalize="characters"></label>
      ${checkZeile("b-protokoll", d.protokoll, "Fehlersuche: Bank-Kommunikation ins Add-on-Protokoll schreiben (PIN wird ausgeblendet)")}
      <div class="knopfreihe"><button class="knopf zweit" id="b-speichern">Einstellungen sichern</button></div></details>` : ""}
    <p class="leise" style="font-size:13px;margin:12px 4px">Gespeicherte PINs und Passwörter liegen unverschlüsselt in der Add-on-Datenbank und damit in deinen Home-Assistant-Backups.</p>`}`);
  S.unterseiteAktiv = kontenAnsicht;
  $("#k-neu").onclick = kontoAnlegen;
  $("#ku-alle")?.addEventListener("click", () => alleUmsaetze(kontenAnsicht));
  $$("[data-k]").forEach((x) => (x.onclick = () => kontoBearbeiten(konten.find((k) => k.id === +x.dataset.k))));
  if (offline) return;
  $("#b-neu").onclick = () => bankHinzufuegen();
  $("#b-alle")?.addEventListener("click", async (ev) => {
    const b = ev.currentTarget;
    b.disabled = true; // bis das Fenster offen ist
    try { await allesAktualisieren(kontenAnsicht); } finally { b.disabled = false; }
  });
  $("#b-bargeld").onchange = async (ev) => {
    await api("einstellungen", { method: "PUT", body: { bargeld_ignorieren: ev.target.checked } });
    await metaLaden();
    toast(ev.target.checked ? "Abhebungen werden ab jetzt ignoriert; bereits übernommene verschwinden beim nächsten Abruf" : "Abhebungen werden wieder übernommen");
  };
  $("#b-ueber")?.addEventListener("change", async (ev) => {
    const b = ev.target;
    try { await api("ueberweisen", { method: "PUT", body: { aktiv: b.checked } }); toast(b.checked ? "Umbuchen und Überweisen ist erlaubt" : "Die App kann jetzt nur noch lesen"); }
    catch (e) { b.checked = !b.checked; toast(e.message); }
  });
  $("#b-tr")?.addEventListener("click", trAnsicht);
  $("#b-bondora")?.addEventListener("click", () => bondoraAnsicht(kontenAnsicht));
  $("#b-speichern")?.addEventListener("click", async () => {
    await api("banken/einstellungen", { method: "PUT", body: { produkt_id: $("#b-pid").value, umbuchung_begriffe: $("#b-umb").value.split(","),
      umbuchung_empfaenger: $("#b-empf").value.split(","), umbuchung_eigener_name: $("#b-eigen").checked, protokoll: $("#b-protokoll").checked } });
    toast("Gesichert"); kontenAnsicht();
  });
  $$("[data-b]").forEach((x) => (x.onclick = () => bankDetail(+x.dataset.b)));
}
function kontoAnlegen() {
  sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Abbrechen</button><h3>Neues Konto</h3><button class="fett" id="ok">Anlegen</button></div>
    <div class="zwei symbolname" style="grid-template-columns:80px 1fr"><label class="feld"><span>Symbol</span><input id="kicon" value="💳" style="text-align:center;font-size:22px"></label>
      <label class="feld"><span>Name</span><input id="kname" placeholder="z. B. Sparkasse, Amex"></label></div>
    <p class="leise" style="font-size:13px;margin:12px 4px">Für Konten ohne Abruf: Die Ausgaben trägst du selbst ein.</p>`);
  $("#ok").onclick = async () => {
    try { await api("konten", { method: "POST", body: { name: $("#kname").value, icon: $("#kicon").value } }); await metaLaden(); sheetSchliessen(); kontenAnsicht(); toast("Konto angelegt"); }
    catch (e) { toast(e.message); }
  };
}
// Zeile auf der Seite einer Bank: Name, Logo und Archiv des zugehörigen Kontos
const kontoZeile = (k) => k ? `<div class="abschnitt">Anzeige in der App</div><div class="mehr-liste"><button id="bk-konto">${kontoSymbol(k)}<span style="flex:1;min-width:0;overflow-wrap:anywhere">${esc(k.name)}<br><small class="leise">Name, Logo, Archivieren</small></span></button></div>` : "";

async function bankHinzufuegen(start) {
  if (!S.banken) S.banken = await api("banken");
  if (!S.tr) S.tr = await api("tr");
  const trFrei = !S.tr.eingerichtet;
  const auswahl = [...(trFrei ? [["tr", "Trade Republic"]] : []), ["dkb", "DKB"], ["comdirect", "comdirect"], ["andere", "Andere"]];
  let vorlage = start && auswahl.some(([v]) => v === start) ? start : auswahl[0][0];
  const trAb = (S.tr.import_ab || "").slice(0, 10);
  const standardAb = trAb || isoTag(new Date());
  const zeichnen = () => {
    const istTr = vorlage === "tr", pidFehlt = !istTr && !S.banken.produkt_id;
    sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Abbrechen</button><h3>Bank hinzufügen</h3><button class="fett" id="bn-ok">Verbinden</button></div>
      <div class="segment" style="margin:8px 0">${auswahl.map(([v, t]) => `<button data-v="${v}" class="${vorlage === v ? "aktiv" : ""}">${t}</button>`).join("")}</div>
      ${istTr ? `
      <label class="feld"><span>Telefonnummer mit Ländervorwahl</span><input id="bn-tel" inputmode="tel" autocomplete="tel" placeholder="+49 170 1234567"></label>
      <label class="feld"><span>PIN der Trade-Republic-App (4 Ziffern)</span><input id="bn-pin" type="password" inputmode="numeric" maxlength="4" autocomplete="current-password"></label>
      ${checkZeile("bn-merken", true, "PIN im Add-on speichern (dann reicht bei einer neuen Anmeldung die Bestätigung in der TR-App; liegt unverschlüsselt in der Add-on-Datenbank und damit in HA-Backups)")}
      <div class="zwei" style="margin-top:12px"><label class="feld"><span>Laufend übernehmen ab</span><input type="date" id="bn-ab" value="${esc(standardAb)}"></label>
        <label class="feld"><span>Abrufen alle (Minuten)</span><input type="number" id="bn-int" value="15" min="5" max="1440" inputmode="numeric"></label></div>
      <p class="leise" style="font-size:13px">Nach „Verbinden“ kommt eine Anfrage in die Trade-Republic-App, die du dort bestätigst.</p>` : `
      ${pidFehlt ? `<div class="hinweis" style="display:block;margin-bottom:10px"><b>FinTS-Produkt-ID nötig.</b> DKB, comdirect und andere Banken lassen den Abruf nur mit einer registrierten Produkt-ID zu. Du bekommst sie kostenlos auf fints.org unter Hersteller → Produktregistrierung.</div>
      <label class="feld"><span>FinTS-Produkt-ID</span><input id="bn-pid" autocomplete="off" autocapitalize="characters"></label>` : ""}
      ${vorlage === "andere" ? `<label class="feld"><span>Name</span><input id="bn-name"></label>
        <div class="zwei"><label class="feld"><span>BLZ</span><input id="bn-blz" inputmode="numeric"></label><label class="feld"><span>FinTS-Adresse</span><input id="bn-url" placeholder="https://…"></label></div>` : ""}
      <label class="feld"><span>${BANK_LOGIN[vorlage] || "Anmeldename"} fürs Online-Banking</span><input id="bn-login" autocomplete="username" autocapitalize="off"></label>
      <label class="feld"><span>PIN fürs Online-Banking</span><input id="bn-pin" type="password" autocomplete="current-password"></label>
      ${checkZeile("bn-merken", true, "PIN im Add-on speichern (nötig für den täglichen Abruf; liegt unverschlüsselt in der Add-on-Datenbank und damit in HA-Backups)")}
      <div class="zwei" style="margin-top:12px"><label class="feld"><span>Laufend übernehmen ab</span><input type="date" id="bn-ab" value="${esc(standardAb)}"></label>
        <label class="feld"><span>Täglich abrufen um (optional)</span><input type="time" id="bn-uhr"></label></div>
      <p class="leise" style="font-size:13px">Ältere Umsätze holst du danach gezielt über „Altbestand nachholen“ zur Durchsicht.</p>`}
      ${S.bondora && !S.bondora.eingerichtet ? '<div class="knopfreihe"><button class="knopf zweit" id="bn-bondora">Stattdessen Bondora Go &amp; Grow verbinden</button></div>' : ""}`);
    $("#bn-bondora")?.addEventListener("click", () => { bondoraVon = kontenAnsicht; bondoraAnmelden(); });
    $$("#sheet [data-v]").forEach((b) => (b.onclick = () => { vorlage = b.dataset.v; zeichnen(); }));
    $("#bn-ok").onclick = async () => {
      const pin = $("#bn-pin").value.trim();
      if (istTr) {
        const tel = $("#bn-tel").value.trim();
        if (!tel || !pin) { toast("Telefonnummer und PIN eingeben"); return; }
        if (!/^\d{4}$/.test(pin)) { toast("Die PIN von Trade Republic hat 4 Ziffern"); return; }
        const body = { telefon: tel, pin: $("#bn-merken").checked ? pin : "", intervall: +$("#bn-int").value || 15, aktiv: true };
        if ($("#bn-ab").value !== trAb) body.import_ab = $("#bn-ab").value ? $("#bn-ab").value + "T00:00:00" : "";
        try { await api("tr", { method: "PUT", body }); S.tr = null; trAnmelden(pin, () => trAnsicht()); }
        catch (err) { toast(err.message); }
        return;
      }
      if (!$("#bn-login").value || !pin) { toast("Anmeldename und PIN eingeben"); return; }
      if (pidFehlt && !$("#bn-pid").value.trim()) { toast("Produkt-ID eintragen, ohne sie lehnt die Bank ab"); return; }
      try {
        if (pidFehlt) S.banken = await api("banken/einstellungen", { method: "PUT", body: { produkt_id: $("#bn-pid").value } });
        const b = await api("banken", { method: "POST", body: {
          vorlage: vorlage === "andere" ? "" : vorlage, name: $("#bn-name")?.value, blz: $("#bn-blz")?.value, url: $("#bn-url")?.value,
          login: $("#bn-login").value, pin, pin_speichern: $("#bn-merken").checked, import_ab: $("#bn-ab").value, abruf_uhrzeit: $("#bn-uhr").value } });
        S.banken = await api("banken");
        auftragStarten(b.id, { art: "einrichten", pin }, () => bankDetail(b.id));
      } catch (err) { toast(err.message); }
    };
  };
  zeichnen();
}

// Zugang zur eigenen Schnittstelle von comdirect: Freigabe per Mitteilung, ohne photoTAN-Grafik
const comdirectBlock = (b) => `<div class="abschnitt">Freigabe ohne Grafik</div>
    ${b.api ? `<div class="mehr-liste"><div class="zeile">comdirect-Schnittstelle<span class="rechts">eingerichtet</span></div></div>
    <p class="leise" style="font-size:13px;margin:8px 4px 12px">Umsätze und Kontostände gibst du mit einem Wisch in der photoTAN-App frei. Umbuchen und Überweisen läuft weiter mit der Grafik.</p>
    <div class="knopfreihe"><button class="knopf zweit" id="cd-weg">Zugang entfernen</button></div>`
    : `<p class="leise" style="font-size:13px;margin:-4px 4px 12px">Mit der eigenen Schnittstelle von comdirect kommt die Freigabe als Mitteilung in die photoTAN-App, alles auf einem Handy.
      Dafür einmal auf der comdirect-Webseite im Persönlichen Bereich für die <b>REST API</b> registrieren und die beiden Angaben hier einfügen.</p>
    <div class="gruppe"><label class="feld"><span>Client-ID</span><input id="cd-id" autocomplete="off" autocapitalize="off" autocorrect="off" spellcheck="false"></label>
    <label class="feld"><span>Client-Secret</span><input id="cd-secret" type="password" autocomplete="new-password"></label></div>
    <div class="knopfreihe"><button class="knopf zweit" id="cd-sichern">Sichern und verbinden</button></div>
    <p class="leise" style="font-size:13px;margin:8px 4px 12px">Mit diesem Zugang und deiner PIN ließen sich auch Wertpapieraufträge vorbereiten. Die App liest nur, die Angaben liegen aber wie die PIN unverschlüsselt in der Datenbank und in Backups.</p>`}`;

async function bankDetail(id) {
  const d = await api("banken");
  S.banken = d;
  const b = d.banken.find((x) => x.id === id);
  if (!b) return kontenAnsicht();
  const konto = S.meta.konten.find((k) => k.id === b.konto_id);
  unterseite(b.name, `
    ${checkZeile("bd-aktiv", !!b.aktiv, "<b>Bank aktiv</b>")}
    <p class="leise" style="font-size:13px;margin:-4px 4px 12px">${b.aktiv ? `Wird ${b.abruf_uhrzeit && b.pin_gespeichert ? `täglich um ${esc(b.abruf_uhrzeit)} Uhr und ` : ""}beim Herunterziehen abgerufen.${b.pin_gespeichert ? "" : " Dafür muss die PIN gespeichert sein."}`
      : "Deaktiviert: kein täglicher Abruf und kein Abruf beim Herunterziehen. Zugang und Einstellungen bleiben gespeichert; „Jetzt abrufen“ geht weiterhin zum Testen."}</p>
    ${b.meldung && b.meldung !== b.api_halt ? `<div class="hinweis">${esc(b.meldung)}</div>` : ""}
    ${b.api_halt ? `<div class="hinweis" style="display:block"><p style="margin:0 0 10px">${esc(b.api_halt)}</p><button class="knopf zweit" id="cd-frei" style="width:100%">Wieder erlauben</button></div>` : ""}
    ${b.offen_nachholen ? `<button class="hinweis" id="bd-nach"><b>${b.offen_nachholen}</b><span>nachgeholte Umsätze warten auf Durchsicht</span><span style="margin-left:auto">›</span></button>` : ""}
    <div class="knopfreihe" style="margin-top:0"><button class="knopf" id="bd-abruf">Jetzt abrufen</button><button class="knopf zweit" id="bd-nachholen">Altbestand nachholen</button></div>
    <div class="abschnitt">Zugang</div>
    <div class="mehr-liste">
      <div class="zeile">Status<span class="rechts">${b.meldung ? "Fehler" : b.letzter_abruf ? "zuletzt " + esc(kurzZeit(b.letzter_abruf)) + (b.abruf_uhrzeit ? "" : " · automatisch aus") : b.konten.length ? "verbunden" : "noch nicht verbunden"}</span></div>
      <div class="zeile">${esc(BANK_LOGIN[b.vorlage] || "Anmeldename")}<span class="rechts">${esc(b.login)}</span></div>
      <div class="zeile">PIN<span class="rechts">${b.pin_gespeichert ? "gespeichert" : "wird bei jedem Abruf abgefragt"}</span></div>
    </div>
    <div class="abschnitt">Konten</div>
    <div class="mehr-liste">${b.konten.map((k) => `<label class="zeile"><input type="checkbox" data-k="${esc(k.schluessel)}" ${k.aktiv ? "checked" : ""}><span>${esc(k.name)}</span><span class="rechts">${esc(k.iban ? "Konto" : "Karte/Unterkonto")}</span></label>`).join("") || '<div class="leer">Noch keine Konten geladen.</div>'}</div>
    ${kontoZeile(konto)}
    ${abrufBlock({ ab: (b.import_ab || "").slice(0, 10), an: !!b.abruf_uhrzeit, text: "einmal am Tag, mit Freigabe in der Banking-App",
      takt: `<label class="feld"><span>Täglich abrufen um</span><input type="time" id="bd-uhr" value="${esc(b.abruf_uhrzeit || "08:00")}"></label>` })}
    ${b.tan_verfahren_liste.length ? `<label class="feld"><span>TAN-Verfahren</span><select id="bd-tan">${b.tan_verfahren_liste.map((v) => `<option value="${esc(v.code)}" ${v.code === b.tan_verfahren ? "selected" : ""}>${esc(v.name)}</option>`).join("")}</select></label>` : ""}
    <label class="feld"><span>${esc(BANK_LOGIN[b.vorlage] || "Anmeldename")}</span><input id="bd-login" value="${esc(b.login)}" autocomplete="username" autocapitalize="off"></label>
    <label class="feld"><span>Bankleitzahl (Stellen 5–12 deiner IBAN – oder IBAN einfügen)</span><input id="bd-blz" value="${esc(b.blz)}" autocomplete="off" autocapitalize="characters"></label>
    <label class="feld"><span>PIN ändern bzw. speichern (leer lassen = unverändert)</span><input type="password" id="bd-pin" autocomplete="new-password"></label>
    <div class="knopfreihe"><button class="knopf zweit" id="bd-sichern">Einstellungen sichern</button></div>
    ${b.vorlage === "comdirect" ? comdirectBlock(b) : ""}
    <div class="knopfreihe"><button class="knopf zweit" id="bd-einrichten">Konten neu laden</button>
      ${b.pin_gespeichert ? '<button class="knopf zweit" id="bd-pinweg">Gespeicherte PIN löschen</button>' : ""}</div>
    <div class="knopfreihe"><button class="knopf gefahr" id="bd-weg">Bank entfernen</button></div>
    <p class="leise" style="font-size:13px;margin:12px 4px">Die Bank verlangt bei jedem Abruf eine Freigabe in ihrer App. Beim täglichen Abruf kommt also zur eingestellten Uhrzeit eine Anfrage aufs Handy, die du innerhalb von 5 Minuten bestätigen musst.</p>`);
  $("#zurueck").onclick = kontenAnsicht;
  abrufBlockKlicks();
  $("#bd-aktiv").onchange = async (ev) => {
    const an = ev.target.checked;
    await api(`banken/${id}`, { method: "PUT", body: { aktiv: an ? 1 : 0 } });
    toast(an ? `${b.name} ist wieder aktiv` : `${b.name} deaktiviert`);
    await metaLaden(); bankDetail(id);
  };
  $("#bk-konto")?.addEventListener("click", () => kontoBearbeiten(konto, () => bankDetail(id), true));
  $("#bd-nach")?.addEventListener("click", () => nachholenAnsicht(id));
  $("#bd-abruf").onclick = () => auftragStarten(id, { art: "abruf" }, () => bankDetail(id), b.pin_gespeichert);
  $("#bd-einrichten").onclick = () => auftragStarten(id, { art: "einrichten" }, () => bankDetail(id), b.pin_gespeichert);
  $("#bd-nachholen").onclick = () => nachholenStarten(b);
  $$("[data-k]").forEach((c) => (c.onchange = async () => {
    await api(`banken/${id}`, { method: "PUT", body: { konten: [{ schluessel: c.dataset.k, aktiv: c.checked }] } });
    toast(c.checked ? "Konto wird abgerufen" : "Konto wird nicht mehr abgerufen");
  }));
  $("#bd-sichern").onclick = async () => {
    const auto = $("#ae-an").checked;
    if (auto && !$("#bd-uhr").value) { toast("Uhrzeit für den Abruf eintragen"); return; }
    if (auto && !b.pin_gespeichert && !$("#bd-pin").value) { toast("Für den automatischen Abruf muss die PIN gespeichert sein"); return; }
    const body = { import_ab: $("#ae-ab").value, abruf_uhrzeit: auto ? $("#bd-uhr").value : "" };
    if ($("#bd-tan")) body.tan_verfahren = $("#bd-tan").value;
    if ($("#bd-pin").value) body.pin = $("#bd-pin").value;
    if ($("#bd-login").value.trim() && $("#bd-login").value.trim() !== b.login) body.login = $("#bd-login").value.trim();
    // BLZ direkt oder aus einer eingefügten IBAN (DEkk BBBB BBBB …)
    const roh = $("#bd-blz").value.replace(/\s/g, "").toUpperCase();
    const blz = /^DE\d{10,}/.test(roh) ? roh.slice(4, 12) : roh;
    if (blz && blz !== b.blz) {
      if (!/^\d{8}$/.test(blz)) { toast("Die Bankleitzahl hat 8 Ziffern"); return; }
      body.blz = blz;
    }
    await api(`banken/${id}`, { method: "PUT", body }); toast(body.blz ? `Gesichert – BLZ ${body.blz}` : "Gesichert"); bankDetail(id);
  };
  const apiSichern = async (body, text) => {
    try { await api(`banken/${id}`, { method: "PUT", body }); toast(text); bankDetail(id); return true; }
    catch (err) { toast(err.message); return false; }
  };
  $("#cd-frei")?.addEventListener("click", () => apiSichern({ api_freigeben: true }, "Abruf wieder erlaubt"));
  $("#cd-sichern")?.addEventListener("click", async () => {
    const api_id = $("#cd-id").value.trim(), api_secret = $("#cd-secret").value.trim();
    if (!api_id || !api_secret) { toast("Client-ID und Client-Secret eintragen"); return; }
    if (await apiSichern({ api_id, api_secret }, "Gesichert")) auftragStarten(id, { art: "einrichten" }, () => bankDetail(id), b.pin_gespeichert);
  });
  $("#cd-weg")?.addEventListener("click", () => {
    if (confirm("Zugang entfernen? Der Abruf läuft dann wieder über FinTS mit photoTAN-Grafik.")) apiSichern({ api_id: "", api_secret: "" }, "Zugang entfernt");
  });
  $("#bd-pinweg")?.addEventListener("click", async () => { await api(`banken/${id}`, { method: "PUT", body: { pin: "" } }); toast("PIN gelöscht"); bankDetail(id); });
  $("#bd-weg").onclick = async () => {
    if (!confirm(`${b.name} entfernen? Bereits übernommene Einträge bleiben erhalten.`)) return;
    await api(`banken/${id}`, { method: "DELETE" }); toast("Bank entfernt"); kontenAnsicht();
  };
}

// PayPal.me-Link mit Betrag teilen (Teilen-Menü von iOS, sonst in die Zwischenablage).
// Ohne PayPal-API: Geldanforderungen per API gibt PayPal nur freigegebenen Partnern.
function paypalName(text) {
  let t = String(text || "").trim().replace(/\/+$/, "");
  t = t.replace(/^(https?:\/\/)?(www\.)?paypal\.(me|com\/paypalme)\//i, "").split("/")[0];
  return t.replace(/[^A-Za-z0-9]/g, "").slice(0, 20);
}
async function paypalAnfordern(pp, bezeichnung, waehrung) {
  if (!pp) return;
  const feld = $("#pp-name");
  const name = paypalName(feld.value || S.meta.einstellungen.paypal_me);
  if (!name) {
    $("#pp-einrichten").hidden = false; feld.focus();
    toast("Einmal deinen PayPal.me-Namen eintragen, dann erneut tippen");
    return;
  }
  if (name !== S.meta.einstellungen.paypal_me) {
    S.meta.einstellungen.paypal_me = name; feld.value = name;
    api("einstellungen", { method: "PUT", body: { paypal_me: name } }).catch(() => toast("PayPal.me-Name nicht gespeichert (offline)"));
  }
  const url = `https://paypal.me/${name}/${pp.betrag.toFixed(2)}${waehrung || "EUR"}`;
  const text = `${bezeichnung ? bezeichnung + ": " : ""}dein Anteil ${geld(pp.betrag, waehrung)}`;
  if (navigator.share) {
    try { await navigator.share({ text, url }); return; }
    catch (err) { if (err?.name === "AbortError") return; }
  }
  try { await navigator.clipboard.writeText(`${text}\n${url}`); toast("Link kopiert – z. B. in WhatsApp einfügen"); }
  catch (_) { prompt("Link kopieren:", url); }
}

function nachholenStarten(b, nurEinnahmen = false) {
  const bis = (b.import_ab || "").slice(0, 10) ? isoTag(tagPlus(ausIso(b.import_ab), -1)) : isoTag(new Date());
  const von = isoTag(new Date(new Date().getFullYear() - 1, 0, 1));
  const text = (nur) => nur
    ? "Holt nur Gutschriften im Zeitraum: erkannte Einnahmen (Gehalt, Kindergeld …) sind vorgewählt, weitere Gutschriften kannst du einzeln dazunehmen. Ausgaben bleiben unberührt."
    : "Holt alle Umsätze im Zeitraum. Nichts wird direkt übernommen: Du siehst sie danach durch. Was es schon genau so gibt (gleicher Tag und Betrag, z. B. aus Next), fällt ganz weg, Ähnliches ist abgewählt.";
  sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Abbrechen</button><h3>${nurEinnahmen ? "Einnahmen nachholen" : "Altbestand nachholen"}</h3><button class="fett" id="nh-ok">Abrufen</button></div>
    <div class="segment" id="nh-art" style="margin:0 0 10px"><button data-n="0" class="${nurEinnahmen ? "" : "aktiv"}">Alles</button><button data-n="1" class="${nurEinnahmen ? "aktiv" : ""}">Nur Einnahmen</button></div>
    <p style="font-size:14.5px" id="nh-text">${text(nurEinnahmen)}</p>
    <div class="gruppe"><div class="zwei"><label class="feld"><span>Von</span><input type="date" id="nh-von" value="${esc(von)}"></label><label class="feld"><span>Bis</span><input type="date" id="nh-bis" value="${esc(bis)}"></label></div></div>
    <p class="leise" style="font-size:13px">Wie weit die Bank zurückliefert, entscheidet sie selbst. Für Umsätze älter als 90 Tage ist meist eine zusätzliche Freigabe nötig.</p>
    <div class="mehr-liste" style="margin-top:6px"><button id="nh-datei"><span class="ic">📄</span>Ältere Umsätze aus Datei<span class="rechts">Banking4, CSV ›</span></button></div>`);
  let nur = nurEinnahmen;
  $("#nh-datei").onclick = () => csvNachholen(b, nur);
  $$("#nh-art button").forEach((x) => (x.onclick = () => {
    nur = x.dataset.n === "1";
    $$("#nh-art button").forEach((y) => y.classList.toggle("aktiv", y === x));
    $("#nh-text").textContent = text(nur);
    $(".sheet-kopf h3").textContent = nur ? "Einnahmen nachholen" : "Altbestand nachholen";
  }));
  $("#nh-ok").onclick = () => {
    if (!$("#nh-von").value) { toast("Startdatum fehlt"); return; }
    auftragStarten(b.id, { art: "nachholen", von: $("#nh-von").value, bis: $("#nh-bis").value, nur_einnahmen: nur }, () => nachholenAnsicht(b.id), b.pin_gespeichert);
  };
}

// Altbestand aus einer CSV-Datei (Banking4 oder Bank-Export) – für Zeiträume, die die Bank per FinTS nicht mehr liefert
function csvNachholen(b, nurEinnahmen = false) {
  const konten = (b.konten || []).filter((k) => k.aktiv !== false);
  const text = (nur) => nur
    ? "Aus der Datei kommen nur Gutschriften in die Durchsicht: erkannte Einnahmen sind vorgewählt, weitere kannst du dazunehmen."
    : "Alle Umsätze der Datei kommen in die Durchsicht, nichts wird direkt übernommen. Was es schon gibt (gleicher Tag und Betrag, z. B. aus Next, und inhaltlich passend – geprüft über Namen, deine Kategorien und bei Bedarf die KI), lässt der Import ganz weg. Ähnliche (gleicher Betrag ±2 Tage, bei PayPal, Klarna, Amazon und Apple ±14 Tage) stehen abgewählt unter „Vermutlich schon erfasst“.";
  sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Abbrechen</button><h3>Aus Datei nachholen</h3><button class="fett" id="cn-ok">Einlesen</button></div>
    <div id="cn-form">
    <div class="segment" id="cn-art" style="margin:0 0 10px"><button data-n="0" class="${nurEinnahmen ? "" : "aktiv"}">Alles</button><button data-n="1" class="${nurEinnahmen ? "aktiv" : ""}">Nur Einnahmen</button></div>
    <p style="font-size:14.5px" id="cn-text">${text(nurEinnahmen)}</p>
    <label class="feld"><span>CSV-Datei (Banking4-Export oder Umsatz-Export der Bank)</span><input type="file" id="cn-datei" accept=".csv,text/csv,text/comma-separated-values,text/plain"></label>
    ${konten.length > 1 ? `<label class="feld"><span>Konto der Datei bei ${esc(b.name)}</span><select id="cn-konto">${konten.map((k) => `<option value="${esc(k.schluessel)}">${esc(k.name || k.iban || k.schluessel)}</option>`).join("")}</select></label>` : ""}
    <div class="gruppe"><div class="zwei"><label class="feld"><span>Von (leer = alles)</span><input type="date" id="cn-von"></label><label class="feld"><span>Bis (leer = alles)</span><input type="date" id="cn-bis"></label></div></div>
    <p class="leise" style="font-size:13px">Banking4: Kontoumsätze markieren → Ablage → Exportieren → CSV. Die Datei wird nur auf deinem Home-Assistant-Server gelesen; für unbekannte Händler fragt die KI-Kategorisierung wie beim Bankabruf nach Händlername und Betrag.</p>
    </div><div id="cn-ergebnis"></div>`);
  let nur = nurEinnahmen;
  $$("#cn-art button").forEach((x) => (x.onclick = () => {
    nur = x.dataset.n === "1";
    $$("#cn-art button").forEach((y) => y.classList.toggle("aktiv", y === x));
    $("#cn-text").textContent = text(nur);
  }));
  $("#cn-ok").onclick = async () => {
    const datei = $("#cn-datei").files[0];
    if (!datei) { toast("Bitte eine CSV-Datei wählen"); return; }
    const fd = new FormData();
    fd.append("datei", datei);
    fd.append("konto", $("#cn-konto")?.value || konten[0]?.schluessel || "");
    fd.append("nur_einnahmen", nur ? "1" : "");
    fd.append("von", $("#cn-von").value); fd.append("bis", $("#cn-bis").value);
    const knopf = $("#cn-ok"); knopf.disabled = true; knopf.textContent = "Lese …";
    $("#cn-ergebnis").innerHTML = '<div class="leer">Lese die Datei und ordne unbekannte Händler ein – bei vielen Umsätzen kann das ein paar Minuten dauern.</div>';
    try {
      const r = await api(`banken/${b.id}/csv`, { method: "POST", body: fd, zeitlimit: 600000 });
      $("#cn-form").hidden = true; knopf.hidden = true;
      $("#cn-ergebnis").innerHTML = `<div class="hinweis ok"><span>${esc(r.text)}</span></div>
        <div class="knopfreihe"><button class="knopf" id="cn-weiter">${r.neu ? "Jetzt durchsehen" : "Fertig"}</button></div>`;
      $("#cn-weiter").onclick = async () => { sheetSchliessen(); await metaLaden(); if (r.neu) nachholenAnsicht(b.id); };
    } catch (err) {
      knopf.disabled = false; knopf.textContent = "Einlesen";
      $("#cn-ergebnis").innerHTML = `<div class="hinweis"><span>${esc(err.message)}</span></div>`;
    }
  };
}

function auftragStarten(id, body, danach, pinGespeichert = true) {
  if (!pinGespeichert && !body.pin) {
    sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Abbrechen</button><h3>PIN</h3><button class="fett" id="ap-ok">Weiter</button></div>
      <label class="feld"><span>PIN fürs Online-Banking (wird nicht gespeichert)</span><input type="password" id="ap-pin" autocomplete="current-password"></label>`);
    setTimeout(() => $("#ap-pin")?.focus(), 250);
    $("#ap-ok").onclick = () => { if ($("#ap-pin").value) auftragStarten(id, { ...body, pin: $("#ap-pin").value }, danach, true); };
    return;
  }
  const name = S.banken?.banken.find((b) => b.id === id)?.name || "Bank";
  abrufBlatt({ banken: [{ id, name }], einzeln: true, danach, starten: () => api(`banken/${id}/auftrag`, { method: "POST", body }),
    titel: { einrichten: "Bank verbinden", nachholen: "Altbestand nachholen" }[body.art], weiter: body.art === "nachholen" ? "Jetzt durchsehen" : null });
}

// ---------------------------------------------------------------- Nachholen: Durchsicht
// Mit Suchtext gilt alles nur für die Treffer: „Alle an/aus“ und der Knopf unten; alles andere bleibt offen.
// Auswahl und Änderungen (S.nach) bleiben erhalten, bis entschieden ist – auch beim Verlassen der Seite.
let nachLauf = 0;
async function nachholenAnsicht(bankId = 0, neuGezeichnet = false) {
  const lauf = ++nachLauf, nr = ansichtNr;
  const zeilen = await api("nachholen?" + qs({ bank_id: bankId || "" }));
  if (lauf !== nachLauf || nr !== ansichtNr) return; // neuerer Abruf unterwegs oder inzwischen woanders hin
  const N = (S.nach ??= { q: "", auswahl: new Set(), aend: {}, offen: {}, bekannt: new Map() });
  if (!neuGezeichnet) N.q = "";
  // „anders“: gleicher Tag und Betrag wie ein vorhandener Eintrag, laut Prüfung aber ein anderer Kauf → wie neu
  const wieNeu = (z) => !z.duplikat_id || z.abgleich === "anders";
  for (const z of zeilen) {
    if (N.bekannt.get(z.id) === z.ref) continue;
    N.bekannt.set(z.id, z.ref);
    delete N.aend[z.id];
    if ((z.art === "ausgabe" || z.art === "einnahme") && wieNeu(z)) N.auswahl.add(z.id); else N.auswahl.delete(z.id);
  }
  const GRUPPEN = [
    ["neu", "Neue Ausgaben", (z) => z.art === "ausgabe" && wieNeu(z), "Ausgewählt: werden übernommen. Mit „≠“ markiert: gleicher Tag und Betrag wie ein vorhandener Eintrag, inhaltlich aber ein anderer Kauf."],
    ["dup", "Vermutlich schon erfasst", (z) => z.art === "ausgabe" && !wieNeu(z), "Gleicher Betrag wie ein vorhandener Eintrag, aber nicht am selben Tag (±2 Tage, bei PayPal, Klarna & Co. ±14), auf einem anderen Konto oder ohne Prüfung des Inhalts – kurz prüfen. Nicht ausgewählt."],
    ["einnahmen", "Einnahmen", (z) => z.art === "einnahme", "Von einer Einnahme-Kategorie erkannt (z. B. Gehalt, Kindergeld). Ausgewählt: werden als Einnahme übernommen; schon von Hand erfasste sind abgewählt."],
    ["weitere", "Weitere Gutschriften", (z) => z.art === "gutschrift", "Nicht erkannt – z. B. Rückzahlungen von Freunden oder Erstattungen. Nur auswählen, was wirklich eine Einnahme ist (kommt als „Sonstige Einnahmen“; antippen zum Ändern). Tipp: den Absender als Begriff bei der Einnahme-Kategorie eintragen, dann klappt es künftig automatisch."],
    ["andere", "Umbuchungen", (z) => z.art === "umbuchung", "Überweisungen zwischen eigenen Konten – zählen normalerweise nicht als Ausgabe."],
  ];
  let such = null, treffer = zeilen; // such: zerlegte Suche, treffer: worüber der Knopf unten entscheidet
  const kategorie = (z) => kat(N.aend[z.id]?.kategorie_id ?? z.kategorie_id);
  const name = (z) => N.aend[z.id]?.bezeichnung || z.bezeichnung || z.gegenpartei || "Bankumsatz";
  const passt = (z) => suchePasst(such, { tag: z.datum.slice(0, 10), titel: name(z), betrag: Math.abs(z.betrag),
    text: [name(z), z.bezeichnung, z.gegenpartei, z.zweck, z.buchungstext, kategorie(z)?.name, z.konto, z.bank].join(" ") });
  // Steht ein gesuchtes Wort nur im Verwendungszweck, zeigt die Zeile die Stelle – sonst wäre unklar, warum sie passt
  const fundstelle = (z) => {
    const zweck = z.zweck || "", sichtbar = `${name(z)} ${kategorie(z)?.name || ""}`.toLowerCase();
    const wort = such?.worte.find((w) => !sichtbar.includes(w) && zweck.toLowerCase().includes(w));
    if (!wort) return "";
    const ab = Math.max(0, zweck.toLowerCase().indexOf(wort) - 16);
    return `<small class="leise">${ab ? "…" : ""}${esc(zweck.slice(ab, ab + 90))}</small>`;
  };
  const zeile = (z) => {
    const k = kategorie(z);
    return `<div class="nh-zeile" data-id="${z.id}">
      <input type="checkbox" data-cb="${z.id}" ${N.auswahl.has(z.id) ? "checked" : ""} aria-label="Auswählen">
      <button class="nh-text" data-ed="${z.id}"><span class="titel">${esc(name(z))}</span>
        <small class="leise">${ausIso(z.datum).toLocaleDateString("de-DE", { day: "numeric", month: "short", year: "2-digit" })} · ${k ? esc(k.icon + " " + k.name) : '<span style="color:var(--pruefen)">Kategorie wählen</span>'}${z.duplikat_id ? ` · ${z.abgleich === "anders" ? "≠" : "wie"} „${esc(z.dup_bezeichnung || "")}“ (${ausIso(z.dup_datum).toLocaleDateString("de-DE")})` : ""}</small>${fundstelle(z)}</button>
      <span class="zahl nh-betrag ${z.betrag < 0 ? "gut" : ""}">${z.betrag < 0 ? "+" + geld(-z.betrag, z.waehrung) : geld(z.betrag, z.waehrung)}</span></div>`;
  };
  unterseite("Durchsicht", `<div id="nh-gruppen"></div>${zeilen.length ? '<div class="nh-leiste"><p class="nh-hinweis" id="nh-hinweis" aria-live="polite"></p><button class="knopf" id="nh-ueb"></button></div>' : ""}`);
  S.unterseiteAktiv = () => nachholenAnsicht(bankId, true);
  $("#zurueck").onclick = () => (bankId ? bankDetail(bankId) : mehrAnsicht());
  const box = $("#nh-gruppen"), knopf = $("#nh-ueb");
  if (!zeilen.length) { box.innerHTML = '<div class="leer">Nichts offen. Altbestand holst du unter Mehr → Konten & Banken → Bank → „Altbestand nachholen“.</div>'; return; }
  $(".kopf").insertAdjacentHTML("beforeend", `<div class="suchfeld"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" style="color:var(--leise)"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>
    <input id="nh-q" type="search" placeholder="Suchen: Name, Zweck, 22€, März 2024" value="${esc(N.q)}" enterkeyhint="search" autocomplete="off" autocorrect="off" spellcheck="false" aria-label="Umsätze durchsuchen">
    <button type="button" class="such-weg" id="nh-q-weg" aria-label="Suche löschen" ${N.q ? "" : "hidden"}>✕</button></div>`);

  const ausgewaehlt = () => treffer.filter((z) => N.auswahl.has(z.id));
  const stand = () => {
    const an = ausgewaehlt().length, rest = zeilen.length - treffer.length;
    knopf.hidden = !treffer.length;
    knopf.textContent = `${an} übernehmen, ${treffer.length - an} verwerfen`;
    $("#nh-hinweis").textContent = rest && treffer.length ? `Gilt nur für ${treffer.length} Treffer, ${rest === 1 ? "1 anderer bleibt" : `${rest} andere bleiben`} offen` : "";
  };
  // Summe der Treffer wie unter „Einträge“: Gutschriften grün, daneben die Ausgaben (nur bei einheitlicher Währung)
  const summen = () => {
    const waehrung = treffer[0]?.waehrung || "EUR";
    if (treffer.some((z) => (z.waehrung || "EUR") !== waehrung)) return "";
    const ein = treffer.reduce((a, z) => a - Math.min(0, z.betrag), 0), aus = treffer.reduce((a, z) => a + Math.max(0, z.betrag), 0);
    return [ein ? `<span class="gut-text">+${geld(ein, waehrung)}</span>` : "", aus ? geld(aus, waehrung) : ""].filter(Boolean).join(" · ");
  };
  const zeichnen = () => {
    such = N.q.trim() ? sucheZerlegen(N.q) : null;
    treffer = such ? zeilen.filter(passt) : zeilen;
    box.innerHTML = (such
      ? `<div class="summenzeile"><span>${treffer.length} von ${zeilen.length} Umsätzen</span><span class="zahl">${summen()}</span></div>
        ${treffer.length ? "" : '<div class="leer">Kein Umsatz passt zu dieser Suche.</div>'}`
      : `<p class="leise" style="font-size:13.5px;margin:0 4px 6px">${zeilen.length} nachgeholte Bankumsätze. Was es schon genau so gibt (gleicher Tag, Betrag und passender Inhalt), ist gar nicht erst aufgeführt. Tippe auf einen Umsatz, um Bezeichnung oder Kategorie zu ändern.</p>`)
      + GRUPPEN.map(([key, titel, gehoert, info]) => {
        const liste = treffer.filter(gehoert), alle = N.offen[key];
        return !liste.length ? "" : `<div class="block" style="padding:12px 14px">
      <h2><span>${titel} <span class="leise">(${liste.length})</span></span><button class="knopf zweit klein" data-alle="${key}">Alle an/aus</button></h2>
      ${such ? "" : `<p class="leise" style="font-size:12.5px;margin:-4px 0 6px">${info}</p>`}
      ${key === "andere" && !alle && !such ? `<button class="knopf zweit klein" data-aufklappen="andere">Anzeigen</button>` : `<div class="nh-liste">${liste.slice(0, alle ? 5000 : 300).map(zeile).join("")}</div>
      ${liste.length > 300 && !alle ? `<button class="knopf zweit klein" data-aufklappen="${key}">Alle ${liste.length} anzeigen</button>` : ""}`}</div>`;
      }).join("");
    stand();
  };
  zeichnen();

  const feld = $("#nh-q");
  let timer;
  const suchen = () => { clearTimeout(timer); if (feld.value === N.q) return; N.q = feld.value; zeichnen(); rolle.zu(0); };
  feld.oninput = () => { $("#nh-q-weg").hidden = !feld.value; clearTimeout(timer); timer = setTimeout(suchen, 200); };
  feld.addEventListener("keydown", (ev) => { if (ev.key === "Enter") { suchen(); feld.blur(); } });
  // pointerdown statt click, damit die Tastatur offen bleibt (wie unter „Einträge“)
  $("#nh-q-weg").addEventListener("pointerdown", (ev) => { ev.preventDefault(); feld.value = ""; $("#nh-q-weg").hidden = true; suchen(); feld.focus(); });

  box.addEventListener("change", (ev) => {
    const id = +ev.target.dataset.cb;
    if (!id) return;
    if (ev.target.checked) N.auswahl.add(id); else N.auswahl.delete(id);
    stand();
  });
  box.addEventListener("click", (ev) => {
    const b = ev.target.closest("button");
    if (!b) return;
    if (b.dataset.alle) {
      const liste = treffer.filter(GRUPPEN.find((g) => g[0] === b.dataset.alle)[2]);
      const alleAn = liste.every((z) => N.auswahl.has(z.id));
      liste.forEach((z) => (alleAn ? N.auswahl.delete(z.id) : N.auswahl.add(z.id)));
      $$("[data-cb]", box).forEach((c) => (c.checked = N.auswahl.has(+c.dataset.cb)));
      stand();
    } else if (b.dataset.aufklappen) { N.offen[b.dataset.aufklappen] = true; zeichnen(); }
    else if (b.dataset.ed) {
      const z = zeilen.find((x) => x.id === +b.dataset.ed);
      nachholenBearbeiten(z, (neu) => {
        N.aend[z.id] = neu; N.auswahl.add(z.id);
        const alt = $(`.nh-zeile[data-id="${z.id}"]`, box);
        if (alt) alt.outerHTML = zeile(z);
        stand();
      });
    }
  });
  knopf.onclick = async () => {
    if (feld.value !== N.q) { suchen(); return; } // gerade erst getippt: erst zeigen, worüber entschieden wird
    const an = ausgewaehlt(), rest = zeilen.length - treffer.length;
    const ohneKat = an.filter((z) => !(N.aend[z.id]?.kategorie_id ?? z.kategorie_id)).length;
    if (ohneKat && !confirm(`${ohneKat} ausgewählte Umsätze haben noch keine Kategorie. Sie werden übernommen und landen in „Prüfen“. Fortfahren?`)) return;
    knopf.disabled = true;
    try {
      const r = await api("nachholen/uebernehmen", { method: "POST", body: { eintraege: an.map((z) => ({ id: z.id, ...(N.aend[z.id] || {}) })),
        verwerfen: treffer.filter((z) => !N.auswahl.has(z.id)).map((z) => z.id) } });
      for (const z of treffer) { N.bekannt.delete(z.id); N.auswahl.delete(z.id); delete N.aend[z.id]; }
      toast(`${r.uebernommen} übernommen, ${r.verworfen} verworfen${rest ? `, ${rest} noch offen` : ""}`);
      await metaLaden(); await nachholenAnsicht(bankId); rolle.zu(0);
    } catch (err) { knopf.disabled = false; toast(err.message); }
  };
}

function nachholenBearbeiten(z, fertig) {
  const N = S.nach;
  let katId = N.aend[z.id]?.kategorie_id ?? z.kategorie_id;
  sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><button data-zu>Abbrechen</button><h3 class="zahl">${geld(Math.abs(z.betrag), z.waehrung)}</h3><button class="fett" id="ne-ok">Fertig</button></div>
    <div class="herkunft">${esc(z.gegenpartei || "–")}<br>${esc(z.zweck || "")}${z.buchungstext ? `<br>${esc(z.buchungstext)}` : ""}<br>${ausIso(z.datum).toLocaleDateString("de-DE")} · ${esc(z.bank || "")}</div>
    <label class="feld"><span>Bezeichnung</span><input id="ne-bez" value="${esc(N.aend[z.id]?.bezeichnung ?? z.bezeichnung ?? "")}"></label>
    <div class="katgitter">${S.meta.kategorien.filter((k) => !k.archiviert).map((k) => `<button data-k="${k.id}" style="--kf:${esc(k.farbe)}" class="${k.id === katId ? "aktiv" : ""}"><span>${esc(k.icon)}</span>${esc(k.name)}</button>`).join("")}</div>`);
  $$("#sheet [data-k]").forEach((b) => (b.onclick = () => { katId = +b.dataset.k; $$("#sheet [data-k]").forEach((x) => x.classList.toggle("aktiv", x === b)); }));
  $("#ne-ok").onclick = () => { const bezeichnung = $("#ne-bez").value.trim(); sheetSchliessen(); fertig({ id: z.id, kategorie_id: katId, bezeichnung }); };
}

// ---------------------------------------------------------------- Sheet, Tabs, Start
// opt.menue: Knopf, an dem im iOS-Layout ein kleines Auswahlmenü aufklappt (statt eines Blatts von unten)
function sheetOeffnen(html, opt = {}) {
  const s = $("#sheet"), hg = $("#sheet-hintergrund");
  s.style.cssText = hg.style.cssText = ""; s.className = hg.className = "";
  s.innerHTML = html; s.hidden = false; hg.hidden = false;
  document.body.style.overflow = "hidden";
  $$("[data-zu]", s).forEach((b) => (b.onclick = sheetSchliessen));
  if (istIos()) iosBlatt(s, hg, opt.menue);
}
function sheetSchliessen() {
  zweitesBlattZu();
  const s = $("#sheet"), hg = $("#sheet-hintergrund");
  if (istIos() && !s.hidden) iosBlattAbgang(s, hg);
  s.hidden = true; hg.hidden = true; s.innerHTML = "";
  document.body.style.overflow = "";
}
// Das offene Blatt beiseitelegen, bevor ein anderes an seine Stelle tritt → Funktion, die es unverändert zurückholt
// (dieselben Elemente, also mit Eingaben, Klicks und Scrollstand). Knopf dafür: data-zurueck
function blattMerken() {
  const s = $("#sheet"), y = s.scrollTop, klasse = s.className, stil = s.style.cssText, inhalt = [...s.childNodes];
  s.replaceChildren();
  return () => {
    s.replaceChildren(...inhalt);
    s.className = klasse; s.style.cssText = stil; s.scrollTop = y;
  };
}
// Auswahlliste über einem offenen Blatt (#sheet bleibt darunter stehen), im iOS-Layout als Menü am Knopf
function zweitesBlatt(html, anker) {
  zweitesBlattZu();
  const hg = document.createElement("div"), s = document.createElement("div");
  hg.className = "blatt-hintergrund wahl-hintergrund"; s.className = "blatt wahl-blatt"; s.innerHTML = html;
  document.body.append(hg, s);
  hg.onclick = zweitesBlattZu;
  $$("[data-zu]", s).forEach((b) => (b.onclick = zweitesBlattZu));
  if (istIos()) iosBlatt(s, hg, anker);
  return s;
}
function zweitesBlattZu() {
  const s = $(".blatt.wahl-blatt:not(.abgang)");
  if (!s) return;
  const hg = s.previousElementSibling;
  if (istIos()) iosBlattAbgang(s, hg);
  s.remove(); hg.remove();
}
// iOS-Layout: ✕ und ✓ statt „Abbrechen“ und „Sichern“ (der Text bleibt für Bedienungshilfen), niedrige Blätter schweben
// mit Abstand zum Rand, Auswahllisten klappen als Menü am angetippten Knopf auf
function iosBlatt(s, hg, anker) {
  $$(".sheet-kopf > button", s).forEach((b) => {
    if (b.hasAttribute("data-zu")) b.classList.add("symbol", "zu");
    else if (b.hasAttribute("data-zurueck")) b.classList.add("symbol", "zu", "zurueck");
    else if (["Sichern", "Fertig"].includes(b.textContent.trim())) b.classList.add("symbol", "ok");
  });
  const r = anker?.getBoundingClientRect();
  if (r?.width && r.bottom > 0 && r.top < innerHeight) {
    s.classList.add("menue"); hg.classList.add("menue");
    const breite = Math.min($(".mehr-liste.breit", s) ? 340 : 290, innerWidth - 24), hoehe = s.offsetHeight;
    const links = Math.max(12, Math.min(innerWidth - breite - 12, r.left + r.width / 2 > innerWidth * 0.6 ? r.right - breite : r.left));
    const unten = r.bottom + 8 + hoehe < innerHeight - 24 || r.top < innerHeight / 2;
    Object.assign(s.style, { width: `${breite}px`, left: `${links}px`, transformOrigin: `${r.left + r.width / 2 - links}px ${unten ? "0" : "100%"}` },
      unten ? { top: `${r.bottom + 8}px`, maxHeight: `${innerHeight - r.bottom - 32}px` } : { bottom: `${innerHeight - r.top + 8}px`, maxHeight: `${r.top - 80}px` });
    return;
  }
  s.classList.toggle("halb", s.scrollHeight < innerHeight * 0.62);
}
// Schließen: Das Blatt gleitet weg. Sein Inhalt zieht dafür in ein Abbild um, #sheet ist sofort wieder frei.
function iosBlattAbgang(s, hg) {
  $$(".abgang").forEach((x) => x.remove());
  if (/100(%|vh)/.test(s.style.transform) || matchMedia("(prefers-reduced-motion: reduce)").matches) return; // schon weggezogen
  const y = s.scrollTop, bild = document.createElement("div"), grau = document.createElement("div");
  bild.className = `blatt abgang ${s.className}`; grau.className = `blatt-hintergrund abgang ${hg.className}`;
  bild.style.cssText = s.style.cssText;
  for (const x of [bild, grau]) { x.setAttribute("aria-hidden", "true"); x.inert = true; }
  $$("[id]", s).forEach((x) => x.removeAttribute("id")); // $("#…") soll nichts aus dem Abbild finden
  bild.append(...s.childNodes);
  document.body.append(grau, bild);
  bild.scrollTop = y;
  setTimeout(() => { bild.remove(); grau.remove(); }, 420);
}
$("#sheet-hintergrund").onclick = sheetSchliessen;

// Wie in iOS: Sheet nach unten wegziehen, wenn es ganz oben steht.
(function sheetWegziehen() {
  const s = $("#sheet"), hg = $("#sheet-hintergrund");
  let y0 = 0, x0 = 0, t0 = 0, dy = 0, aktiv = false, richtung = null;
  s.addEventListener("touchstart", (ev) => {
    aktiv = s.scrollTop <= 0 && ev.touches.length === 1 && !s.classList.contains("menue");
    y0 = ev.touches[0].clientY; x0 = ev.touches[0].clientX; t0 = Date.now(); dy = 0; richtung = null;
  }, { passive: true });
  s.addEventListener("touchmove", (ev) => {
    if (!aktiv) return;
    const my = ev.touches[0].clientY - y0, mx = ev.touches[0].clientX - x0;
    if (!richtung) {
      if (Math.abs(my) < 6 && Math.abs(mx) < 6) return;
      richtung = my > 0 && Math.abs(my) > Math.abs(mx) && s.scrollTop <= 0 ? "runter" : "anders";
      if (richtung !== "runter") { aktiv = false; return; }
      document.activeElement?.blur?.(); // Tastatur einklappen
    }
    ev.preventDefault();
    dy = Math.max(0, my);
    s.style.transition = hg.style.transition = "none";
    s.style.transform = `translateY(${dy}px)`;
    hg.style.opacity = String(Math.max(0.15, 1 - dy / (s.offsetHeight || 600)));
  }, { passive: false });
  const ende = () => {
    if (!aktiv || richtung !== "runter") { aktiv = false; return; }
    aktiv = false;
    const tempo = dy / Math.max(1, Date.now() - t0); // Punkte je ms
    s.style.transition = "transform .24s cubic-bezier(.2,.8,.2,1)"; hg.style.transition = "opacity .24s";
    if (dy > Math.min(140, s.offsetHeight * 0.3) || (tempo > 0.6 && dy > 40)) {
      s.style.transform = `translateY(${istIos() && innerWidth >= 700 ? "100vh" : "100%"})`; hg.style.opacity = "0";
      setTimeout(sheetSchliessen, 230);
    } else {
      s.style.transform = ""; hg.style.opacity = "";
    }
  };
  s.addEventListener("touchend", ende);
  s.addEventListener("touchcancel", ende);
})();
document.addEventListener("keydown", (e) => { if (e.key !== "Escape") return; if ($(".blatt.wahl-blatt:not(.abgang)")) zweitesBlattZu(); else if (!$("#sheet").hidden) sheetSchliessen(); });

// ---------------------------------------------------------------- Ziehen zum Aktualisieren
// Wie in iOS-Apps: oben ganz nach unten ziehen, loslassen ruft Trade Republic und die Banken ab.
const ZIEH_SCHWELLE = 115;
// Fühlbares Feedback. iOS-Safari kennt navigator.vibrate nicht; ab iOS 18 löst das Umschalten
// eines Schalters (<input type=checkbox switch>) aber das System-Haptik-Feedback aus.
function ziehenAnzeige() {
  let el = $("#ziehen");
  if (!el) {
    el = document.createElement("div"); el.id = "ziehen";
    el.innerHTML = '<svg viewBox="0 0 32 32" width="30" height="30"><circle cx="16" cy="16" r="11" fill="none" stroke-width="3" stroke-linecap="round" pathLength="100"/></svg>';
    document.body.appendChild(el);
  }
  return el;
}
let ziehtGerade = false, aktualisiertGerade = false;
function ziehenAktivieren() {
  let y0 = 0, x0 = 0, zug = 0, richtung = null, aktiv = false, gefuehlt = false;
  // Unterseiten hängen ihren Abruf an die Kopfzeile (`$(".kopf").ziehen`), dann gilt er nur, solange die Seite steht
  const eigener = () => $(".kopf", ansicht)?.ziehen;
  const erlaubt = () => (["uebersicht", "eintraege", "bilanz", "pruefen"].includes(S.tab) || eigener()) && $("#sheet").hidden && !aktualisiertGerade;
  const setzen = (px, mitUebergang) => {
    const el = ziehenAnzeige();
    const anteil = Math.min(1, px / ZIEH_SCHWELLE);
    el.style.transition = ansicht.style.transition = mitUebergang ? "transform .25s ease, opacity .25s ease" : "none";
    ansicht.style.transform = px ? `translateY(${px}px)` : "";
    el.style.opacity = px ? Math.min(1, anteil * 1.4) : 0;
    el.style.transform = `translate(-50%, ${Math.min(px, ZIEH_SCHWELLE) * 0.55}px) rotate(${anteil * 270}deg)`;
    el.querySelector("circle").style.strokeDasharray = `${Math.max(4, anteil * 80)} 100`;
    el.classList.toggle("bereit", anteil >= 1);
  };
  document.addEventListener("touchstart", (ev) => {
    aktiv = erlaubt() && rolle.y <= 0 && !ev.target.closest(".chips, .wisch.offen");
    if (!aktiv) return;
    y0 = ev.touches[0].clientY; x0 = ev.touches[0].clientX; zug = 0; richtung = null; gefuehlt = false;
  }, { passive: true });
  document.addEventListener("touchmove", (ev) => {
    if (!aktiv) return;
    const dy = ev.touches[0].clientY - y0, dx = ev.touches[0].clientX - x0;
    if (!richtung) {
      if (Math.abs(dy) < 6 && Math.abs(dx) < 6) return;
      richtung = dy > 0 && Math.abs(dy) > Math.abs(dx) && rolle.y <= 0 ? "runter" : "anders";
      if (richtung !== "runter") { aktiv = false; return; }
    }
    ev.preventDefault();
    ziehtGerade = true;
    zug = dy < ZIEH_SCHWELLE ? dy : ZIEH_SCHWELLE + (dy - ZIEH_SCHWELLE) * 0.35; // weicher Widerstand
    zug = Math.max(0, zug * 0.75);
    setzen(zug, false);
    if (!gefuehlt && zug >= ZIEH_SCHWELLE) gefuehlt = true;
    if (gefuehlt && zug < ZIEH_SCHWELLE * 0.8) gefuehlt = false;
  }, { passive: false });
  const ende = () => {
    if (!aktiv || richtung !== "runter") { aktiv = false; return; }
    aktiv = false;
    setTimeout(() => (ziehtGerade = false), 50);
    if (zug >= ZIEH_SCHWELLE) {
      setzen(60, true);
      const el = ziehenAnzeige(); el.classList.add("laedt");
      (eigener() || allesAktualisieren)().finally(() => { el.classList.remove("laedt"); setzen(0, true); });
    } else setzen(0, true);
  };
  document.addEventListener("touchend", ende);
  document.addEventListener("touchcancel", ende);
}
const OFFLINE_ABRUF = "Offline – Bankabruf geht nur mit Verbindung";
const trAbrufen = async (voll = false) => {
  const r = await api("tr/abrufen" + (voll ? "?voll=true" : ""), { method: "POST" });
  return { tr: { neu: r.neu, zustand: r.status.zustand, meldung: r.status.letzte_meldung } };
};
const bondoraAbrufen = async () => ({ bondora: await api("bondora/abrufen", { method: "POST", zeitlimit: 90000 }) });
// Ohne Netz nicht minutenlang warten: erst kurz prüfen, ob der Server erreichbar ist
async function abrufMoeglich() {
  const t = navigator.onLine === false ? { ok: false } : await verbindungTesten(S.offline ? 2500 : 4000);
  if (!t.ok && t.status !== 401) { offlineMelden(null); toast(OFFLINE_ABRUF); return false; }
  onlineMelden();
  return true;
}
// Nur die Quelle eines Kontos abrufen (Seite des Kontos): bankId wie in `kontostaende` – null = Trade Republic, -1 = Bondora
async function kontoAktualisieren(bankId, danach) {
  aktualisiertGerade = true;
  try {
    if (!await abrufMoeglich()) return;
    if (bankId === -1) abrufBlatt({ bondora: true, danach, starten: bondoraAbrufen });
    else if (bankId == null) {
      const tr = await api("tr");
      if (tr.eingerichtet) abrufBlatt({ tr, danach, starten: () => trAbrufen() }); else toast("Trade Republic ist nicht verbunden");
    } else {
      const b = (S.banken = await api("banken")).banken.find((x) => x.id === bankId);
      auftragStarten(bankId, { art: "abruf" }, danach, b?.pin_gespeichert);
    }
  } catch (err) {
    toast(err.offline ? OFFLINE_ABRUF : err.message);
  } finally {
    aktualisiertGerade = false;
  }
}
async function allesAktualisieren(danach = null) {
  aktualisiertGerade = true;
  try {
    if (!await abrufMoeglich()) return;
    const [d, tr, bo] = await Promise.all([api("banken"), api("tr"), api("bondora")]);
    const banken = d.banken.filter((b) => b.abrufbar && b.aktiv && b.pin_gespeichert);
    const starten = () => api("aktualisieren", { method: "POST", zeitlimit: 60000 });
    if (!banken.length && !tr.eingerichtet && !bo.eingerichtet) { toast("Keine Bank mit gespeicherter PIN eingerichtet"); await metaLaden(); neuZeichnen(); return; }
    abrufBlatt({ banken, tr: tr.eingerichtet ? tr : null, bondora: bo.eingerichtet, starten, danach });
  } catch (err) {
    toast(err.offline ? OFFLINE_ABRUF : err.message);
  } finally {
    aktualisiertGerade = false;
  }
}
// Ein Fenster für jeden Umsatzabruf (Herunterziehen, „Jetzt abrufen“ bei Bank und Trade Republic): je Quelle ein Kasten mit Stand,
// TAN-Feld oder Freigabe-Hinweis. Zu heißt nicht abgebrochen: Es läuft weiter und meldet sich mit einer kurzen Meldung.
// `starten` stößt den Abruf an; das Ergebnis der Banken kommt aus /api/banken, das von Trade Republic und Bondora aus der Antwort.
// `einzeln`: ein Auftrag für eine Bank, `starten` liefert dann dessen Stand. `weiter`: Beschriftung statt „Fertig“ bei Erfolg.
function abrufBlatt({ banken = [], tr = null, bondora = false, starten, danach = null, einzeln = false, titel = null, weiter = null }) {
  const nrBlatt = ++abrufBlatt.nr;
  const aktiv = (j) => j && ["laeuft", "tan_noetig"].includes(j.zustand);
  const quellen = [
    ...(tr ? [{ key: "tr", name: "Trade Republic", art: "laeuft", text: "Wird abgerufen …" }] : []),
    // alt: ein früherer, fertiger Auftrag zählt nicht als Ergebnis
    ...banken.map((b) => ({ key: b.id, name: b.name, art: "laeuft", text: "Verbinde mit der Bank …", alt: aktiv(b.job) ? null : b.job?.gestartet || null })),
    ...(bondora ? [{ key: "bondora", name: "Bondora", art: "laeuft", text: "Wird abgerufen …" }] : []),
  ];
  const qBo = quellen.find((q) => q.key === "bondora");
  const qTr = quellen.find((q) => q.key === "tr");
  const fertig = (q) => q.art === "ok" || q.art === "fehler";
  const offen = () => $("#abruf-blatt")?.dataset.nr === String(nrBlatt) && !$("#sheet").hidden;
  const kurz = (q) => (q.art === "fehler" ? "Fehler" : q.kurz ? q.kurz : q.neu ? `${q.neu} neu` : "Nichts Neues");

  const zeichnen = (q) => {
    if (!offen()) return;
    const el = $(`#abruf-blatt [data-q="${q.key}"]`);
    const bild = JSON.stringify([q.name, q.art, q.text, q.neu, q.tan?.nr, q.frage, q.knopf?.text, q.app?.text]);
    if (el.dataset.bild === bild) return; // sonst ginge beim Tippen der TAN der Text verloren
    el.dataset.bild = bild;
    el.className = `hinweis abruf ${q.art === "ok" ? "ok" : q.art === "fehler" ? "" : "wartet"}`;
    el.innerHTML = `<div class="abruf-kopf"><b>${esc(q.name)}</b><span class="abruf-stand">${fertig(q) ? kurz(q) : q.art === "laeuft" ? '<i class="abruf-kreis" aria-label="läuft"></i>' : q.art === "app" ? "📲" : q.frage ? "?" : "TAN"}</span></div>
      ${q.tan ? `${q.tan.nr > 1 ? '<p style="font-weight:600">Die Bank verlangt eine weitere, neue TAN.</p>' : ""}<p>${esc(q.tan.text)}</p>${q.tan.bild ? `<img src="${q.tan.bild}" alt="TAN-Grafik" class="abruf-tanbild">` : ""}
        <label class="feld"><span>TAN</span><input data-tan inputmode="numeric" autocomplete="one-time-code"></label>
        <div class="knopfreihe"><button class="knopf" data-senden>Senden</button><button class="knopf zweit" data-stop>Abbrechen</button></div>`
      : q.text ? `<p>${esc(q.text)}</p>` : ""}
      ${q.frage ? '<div class="knopfreihe"><button class="knopf" data-antwort="0">Abbrechen</button><button class="knopf zweit" data-antwort="1">Trotzdem</button></div>' : ""}
      ${q.app ? `<div class="knopfreihe"><a class="knopf ${q.tan ? "zweit" : ""}" data-app href="${q.app.href}">${esc(q.app.text)}</a></div>${q.app.hinweis ? `<p class="leise">${esc(q.app.hinweis)}</p>` : ""}` : ""}
      ${q.knopf ? `<div class="knopfreihe"><button class="knopf ${q.knopf.zweit ? "zweit" : ""}" data-knopf>${esc(q.knopf.text)}</button></div>` : ""}`;
    $("[data-knopf]", el)?.addEventListener("click", () => q.knopf.fn());
    $$("[data-antwort]", el).forEach((b) => (b.onclick = async () => { // Empfängerprüfung: Name passt nicht zur IBAN
      const ja = b.dataset.antwort === "1";
      q.beantwortet = true;
      setzen(q, { art: "laeuft", text: ja ? "Auftrag wird an die Bank übergeben …" : "Wird abgebrochen …" });
      try { await api(`banken/${q.key}/tan`, { method: "POST", body: { empfaenger: ja } }); } catch (err) { q.beantwortet = false; toast(err.message); }
    }));
    if (q.tan) {
      const nr = q.tan.nr;
      $("[data-senden]", el).onclick = async () => {
        const tan = $("[data-tan]", el).value.trim();
        if (!tan) { $("[data-tan]", el).focus(); return; }
        q.gesendet = nr;
        setzen(q, { art: "laeuft", text: "TAN gesendet, warte auf die Bank …" });
        try { await api(`banken/${q.key}/tan`, { method: "POST", body: { tan } }); }
        catch (err) { q.gesendet = null; toast(err.message); } // nicht angekommen: Feld kommt mit der nächsten Abfrage wieder
      };
      $("[data-stop]", el).onclick = () => api(`banken/${q.key}/tan`, { method: "POST", body: { abbrechen: true } }).catch((err) => toast(err.message));
    }
  };
  const knopfZeigen = () => {
    if (!offen()) return;
    const alle = quellen.every(fertig), k = $("#abruf-zu");
    k.textContent = !alle ? "Im Hintergrund weiter" : weiter && quellen.every((q) => q.art === "ok") ? weiter : "Fertig";
    k.classList.toggle("zweit", !alle);
  };
  function setzen(q, werte) {
    const vorher = q.art;
    delete q.tan; delete q.knopf; delete q.neu; delete q.kurz; delete q.frage; delete q.app;
    Object.assign(q, werte);
    if (quellen.every(fertig) && abrufBlatt.laeuft === nrBlatt) abrufBlatt.laeuft = 0;
    zeichnen(q); knopfZeigen();
    if (offen() || nrBlatt !== abrufBlatt.nr) return;
    // Fenster zu: nur melden, was wichtig ist
    if (q.art !== vorher && (q.art === "tan" || q.art === "app")) {
      toast(q.art === "app" ? `${q.name}: bitte in der App freigeben` : q.frage ? `${q.name}: Der Name des Empfängers passt nicht` : `${q.name} braucht eine TAN`, { label: "Öffnen", fn: oeffnen });
    } else if (fertig(q) && quellen.every(fertig)) {
      const text = quellen.map((x) => `${x.name}: ${x.art === "fehler" ? x.text : x.kurz ? x.text || x.kurz.toLowerCase() : x.neu ? `${x.neu} neu` : "nichts Neues"}`).join(" · ");
      toast(text, weiter || quellen.some((x) => x.art === "fehler") ? { label: "Öffnen", fn: oeffnen } : null);
    }
  }
  function oeffnen() {
    sheetOeffnen(`<div class="griff"></div><div class="sheet-kopf"><span style="width:60px"></span><h3>${esc(titel || "Umsätze abrufen")}</h3><span style="width:60px"></span></div>
      <div id="abruf-blatt" data-nr="${nrBlatt}">${quellen.map((q) => `<div data-q="${q.key}"></div>`).join("")}</div>
      <div class="knopfreihe"><button class="knopf" id="abruf-zu"></button></div>`);
    quellen.forEach(zeichnen); knopfZeigen();
    $("#abruf-zu").onclick = () => { sheetSchliessen(); if (quellen.every(fertig)) danach?.(); };
  }
  // Neues sofort in der Ansicht dahinter zeigen
  const uebernehmen = async (q) => {
    const vorher = JSON.stringify(S.meta.kontostand);
    try { await metaLaden(); if (q.neu || JSON.stringify(S.meta.kontostand) !== vorher) neuZeichnen(); } catch (_) { /* egal */ }
  };
  const pause = (ms) => new Promise((r) => setTimeout(r, ms));
  const bis = Date.now() + 12 * 60000;

  const trErgebnis = (neu) => { setzen(qTr, { art: "ok", neu, text: "" }); return uebernehmen(qTr); };
  const trFehler = (text, knopf) => setzen(qTr, { art: "fehler", text, ...(knopf ? { knopf } : {}) });
  // Sitzung abgelaufen: gleich neu anmelden (gespeicherte PIN, Bestätigung in der TR-App); danach ruft der Server selbst ab
  async function trNeuAnmelden() {
    setzen(qTr, { art: "laeuft", text: "Anmeldung abgelaufen, melde neu an …" });
    const vorher = (await api("tr").catch(() => tr)).letzter_abruf;
    let s = await api("tr/login", { method: "POST", body: {} });
    if (s.zustand === "ok") { // Sitzung galt doch noch
      const r = await api("tr/abrufen", { method: "POST" });
      return trAntwort({ neu: r.neu, zustand: r.status.zustand, meldung: r.status.letzte_meldung }, true);
    }
    while (Date.now() < bis) {
      if (["pin_noetig", "code_noetig"].includes(s.zustand)) return trFehler("Trade Republic braucht eine neue Anmeldung.", { text: "Anmelden", fn: () => trAnmelden("", danach || neuZeichnen) });
      if (s.zustand === "warte") {
        setzen(qTr, { art: "app", text: "Bitte in der Trade-Republic-App bestätigen, danach hierher zurückkehren.", app: { text: "Trade Republic öffnen", href: TR_APP } });
      } else if (s.zustand === "ok") break;
      else return trFehler(s.meldung || "Anmeldung fehlgeschlagen");
      await pause(2000);
      s = await api("tr/login").catch(() => s);
    }
    setzen(qTr, { art: "laeuft", text: "Angemeldet, Umsätze werden abgerufen …" });
    while (Date.now() < bis) {
      const k = await api("tr").catch(() => null);
      if (k?.letzter_abruf && k.letzter_abruf !== vorher) return trErgebnis(k.neu_letzter_abruf);
      await pause(3000);
    }
    trFehler("Keine Antwort von Trade Republic");
  }
  function trAntwort(r, schonAngemeldet = false) {
    if (r.liste) { // Umsatzliste bzw. Depotverlauf: Text statt Anzahl neuer Einträge
      if (r.zustand === "fertig") { setzen(qTr, { art: "ok", kurz: "Fertig", text: r.meldung }); return uebernehmen(qTr); }
      return trFehler(r.meldung, r.zustand === "login_noetig" ? { text: "Anmelden", fn: () => trAnmelden("", danach) } : null);
    }
    if (r.zustand === "login_noetig" && !schonAngemeldet) return trNeuAnmelden();
    if (["login_noetig", "fehler"].includes(r.zustand)) return trFehler(r.meldung || "Anmeldung nötig");
    if (r.zustand === "laeuft") return setzen(qTr, { art: "ok", text: r.meldung });
    return trErgebnis(r.neu);
  }
  const bankLesen = (q, j) => {
    if (!j || (einzeln ? j.gestartet !== q.start : !aktiv(j) && j.gestartet === q.alt)) return; // neuer Auftrag noch nicht da
    q.gesehen = true;
    if (j.zustand === "tan_noetig" && j.tan_art === "code") {
      if (q.gesendet !== j.tan_nr) setzen(q, { art: "tan", text: "", tan: { nr: j.tan_nr, text: j.tan_text, bild: j.tan_bild } });
    } else if (j.zustand === "tan_noetig" && j.tan_art === "empfaenger") {
      if (!q.beantwortet) setzen(q, { art: "tan", text: j.tan_text, frage: true });
    } else if (j.zustand === "tan_noetig") setzen(q, { art: "app", text: j.tan_text, ...bankApp(j.app), ...(j.art === "ueberweisung" ? { knopf: { text: "Abbrechen", zweit: true, fn: () => api(`banken/${q.key}/tan`, { method: "POST", body: { abbrechen: true } }).catch((err) => toast(err.message)) } } : {}) });
    else if (j.zustand === "laeuft") setzen(q, { art: "laeuft", text: j.meldung });
    else if (j.zustand === "fehler") setzen(q, { art: "fehler", text: j.meldung });
    else if (j.art !== "abruf") { setzen(q, { art: "ok", kurz: "Fertig", text: j.meldung }); uebernehmen(q); }
    else {
      const e = j.ergebnis || {}, aus = [e.umbuchungen && `${e.umbuchungen} ${e.umbuchungen === 1 ? "Umbuchung" : "Umbuchungen"}`, e.gutschriften && `${e.gutschriften} sonstige ${e.gutschriften === 1 ? "Gutschrift" : "Gutschriften"}`].filter(Boolean);
      setzen(q, { art: "ok", neu: e.neu || 0, text: [e.einnahmen ? `Davon ${e.einnahmen} ${e.einnahmen === 1 ? "Einnahme" : "Einnahmen"}.` : "", aus.length ? `${aus.join(" und ")} ausgelassen.` : "", e.ohne?.length ? `Nicht abrufbar über die comdirect-Schnittstelle: ${e.ohne.join(", ")}.` : ""].filter(Boolean).join(" ") });
      uebernehmen(q);
    }
  };

  abrufBlatt.laeuft = nrBlatt;
  oeffnen();
  starten((text) => setzen(qTr, { art: "laeuft", text })).then((r) => {
    if (einzeln) { quellen[0].start = r.gestartet; bankLesen(quellen[0], r); }
    if (qBo) {
      const b = r.bondora || {};
      setzen(qBo, b.meldung ? { art: "fehler", text: b.meldung } : { art: "ok", kurz: "Aktuell", text: b.letzter_abruf ? `Stand ${kurzZeit(b.letzter_abruf)}` : "" });
      if (!b.meldung) uebernehmen(qBo);
    }
    return qTr && r?.tr ? trAntwort(r.tr) : null;
  }).catch((err) => {
    if (qTr && !fertig(qTr)) trFehler(err.message);
    if (qBo && !fertig(qBo)) setzen(qBo, { art: "fehler", text: err.message });
    for (const q of quellen) if (q !== qTr && q !== qBo && !q.gesehen) setzen(q, { art: "fehler", text: err.message });
  });
  (async () => {
    const bankQuellen = quellen.filter((q) => q !== qTr && q !== qBo);
    while (bankQuellen.some((q) => !fertig(q)) && Date.now() < bis) {
      await pause(offen() ? 1500 : 3000);
      let liste;
      try { liste = (await api("banken")).banken; } catch (_) { continue; }
      for (const q of bankQuellen) {
        const b = liste.find((x) => x.id === q.key);
        if (b && b.name !== q.name) { q.name = b.name; zeichnen(q); } // beim Öffnen war die Liste der Banken noch nicht geladen
        if (!fertig(q)) bankLesen(q, b?.job);
      }
    }
    for (const q of bankQuellen) if (!fertig(q)) setzen(q, { art: "fehler", text: "Keine Antwort von der Bank" });
  })();
}
abrufBlatt.nr = 0;
// Knöpfe zum Wechseln in die App der Bank. Nie von selbst wechseln, immer nur auf Tippen.
const TR_APP = "traderepublic://"; // eigenes URL-Schema der App
// Andere Banken veröffentlichen kein URL-Schema: dort über die App-Store-Seite der App (nur iPhone/iPad)
function bankApp(app) {
  return app?.store && IST_IOS ? { app: { text: `${app.name} öffnen`, href: `itms-apps://apps.apple.com/de/app/id${app.store}`, hinweis: "Der App Store geht auf, dort auf „Öffnen“ tippen." } } : {};
}
ziehenAktivieren();

// Kein Zoomen wie in einer echten App: iOS-Safari ignoriert user-scalable=no, daher die Gesten selbst abfangen.
["gesturestart", "gesturechange", "gestureend"].forEach((t) => document.addEventListener(t, (ev) => ev.preventDefault(), { passive: false }));
document.addEventListener("touchmove", (ev) => { if (ev.touches.length > 1) ev.preventDefault(); }, { passive: false });

const ANSICHTEN = { uebersicht, eintraege: eintraegeAnsicht, bilanz: fixVariabelAnsicht, verlauf: verlaufAnsicht, mehr: mehrAnsicht, pruefen: pruefenAnsicht, kontostand: () => (S.unterseiteAktiv || kontostandAnsicht)() };
const OHNE_DATEN = "Offline und noch keine gespeicherten Daten auf diesem Gerät. Öffne die App einmal mit Verbindung.";
let ansichtNr = 0; // jede neue Ansicht zaehlt hoch; Fehler veralteter Ansichten werden nicht mehr angezeigt
function tabWechseln(tab, neuBeginnen = false) {
  if (S.auswahl) auswahlBeenden(false);
  if (neuBeginnen) { SEITEN.stapel.length = 0; SEITEN.aktuell = null; } // Tippen auf die Tab-Leiste: neu anfangen
  const y = tab === "mehr" ? null : seitenwechsel("tab:" + tab); // „Mehr“ regelt das selbst (mehrAnsicht)
  if (tab === "mehr" && neuBeginnen) SEITEN.aktuell = null;
  S.tab = tab;
  const nr = ++ansichtNr;
  $$(".tabs [data-tab]").forEach((b) => b.classList.toggle("aktiv", b.dataset.tab === tab));
  rolle.zu(0);
  (S.meta ? Promise.resolve() : metaLaden()).then(() => ANSICHTEN[tab]()).then(() => { if (nr === ansichtNr && y) scrollSetzen(y); }).catch((e) => {
    if (nr !== ansichtNr || S.tab !== tab || e.message === "Nicht angemeldet") return;
    ansicht.innerHTML = `<div class="leer">${esc(!S.meta && e.offline ? OHNE_DATEN : e.message)}</div>`;
  });
}
// Getipptes, das ein Neuzeichnen löschen würde (Suchfelder merken sich ihren Text selbst)
const eingabeOffen = () => $$("input, textarea", ansicht).some((x) => !["checkbox", "radio", "search", "file"].includes(x.type) && x.value !== x.defaultValue);
const unterseiteOffen = () => S.tab === "mehr" && !!$(".kopf > #zurueck");
function neuZeichnen() {
  if (unterseiteOffen()) { // nie zurück auf „Mehr“ springen: Unterseiten ohne eigenes Neuzeichnen bleiben einfach stehen
    if (eingabeOffen()) return;
    if (!S.unterseiteAktiv) { if (S.unterseiteNeu?.titel === SEITEN.aktuell) S.unterseiteNeu.fn(); return; }
  }
  const y = rolle.y;
  // Einträge: gleich viele Einträge wieder laden und am obersten sichtbaren Eintrag festhalten,
  // damit man nach einem App-Wechsel exakt an derselben Stelle steht (auch wenn oben Neues dazukam)
  let anker = null;
  if (S.tab === "eintraege" && S.liste) {
    S.listeMindestens = S.liste.offset;
    const el = [...$$("#liste .eintrag[data-id]")].find((x) => x.getBoundingClientRect().bottom > 80);
    if (el) anker = { id: el.dataset.id, top: el.getBoundingClientRect().top };
  }
  bestandBald();
  S._zweiJahre = S._zehnJahre = null; // Daten haben sich geändert
  const p = Promise.resolve((S.tab === "mehr" && S.unterseiteAktiv ? S.unterseiteAktiv : ANSICHTEN[S.tab])());
  p.then(() => {
    const el = anker && $(`#liste .eintrag[data-id="${anker.id}"]`);
    if (el) rolle.um(el.getBoundingClientRect().top - anker.top);
    else rolle.zu(y);
  }).catch(() => {});
}
$$(".tabs [data-tab]").forEach((b) => (b.onclick = () => {
  if (b.dataset.tab === "eintraege" && S.tab !== "eintraege") Object.assign(S.suche, { q: "", kategorie: "", konto: "", pruefen: false, offen: false, von: "", bis: "" });
  if (b.dataset.tab === "uebersicht" && S.tab === "uebersicht") { S.zeitraum.anker = new Date(); S.bandAuswahl = null; }
  if (b.dataset.tab === "bilanz" && S.fv) { S.fv.offen?.clear(); if (S.tab === "bilanz") S.fv.monat = new Date(new Date().getFullYear(), new Date().getMonth(), 1); }
  tabWechseln(b.dataset.tab, true);
}));
$("#plus").onclick = () => erfassen();

function anmeldungZeigen() {
  $(".tabs").hidden = true;
  ansicht.innerHTML = `<div class="anmeldung"><h1>Ausgaben</h1><p class="leise">Für den Zugriff außerhalb von Home Assistant brauchst du den Zugriffs-Token aus den Add-on-Optionen.</p>
    <label class="feld"><span>Zugriffs-Token</span><input id="token" type="password" autocomplete="current-password"></label>
    <button class="knopf" id="anmelden" style="width:100%">Anmelden</button></div>`;
  $("#anmelden").onclick = async () => {
    const token = $("#token").value.trim();
    const r = await fetch("api/auth", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ token }) });
    if (!r.ok) { toast("Token stimmt nicht"); return; }
    localStorage.setItem("ausgaben_token", token);
    $(".tabs").hidden = false; start();
  };
}

// Zielseite beim Öffnen: „#pruefen“ in der eigenen Adresse oder „?ansicht=pruefen“. Im HA-Panel steht das in der Adresse von
// Home Assistant (navigation_path: /<slug>?ansicht=pruefen) – HA reicht es nicht weiter, die Seite hat aber denselben Ursprung.
function zielseite() {
  const lesen = (ort) => new URLSearchParams(ort.search).get("ansicht") || "";
  let ziel = location.hash.replace("#", "") || lesen(location);
  if (!ziel && window.parent !== window) { try { ziel = lesen(window.parent.location); } catch (_) { /* fremde Seite */ } }
  return ziel === "vermoegen" ? "kontostand" : ziel;
}
async function start() {
  const imRahmen = document.documentElement.classList.contains("eingebettet") || location.pathname.includes("hassio_ingress");
  if ("serviceWorker" in navigator && window.isSecureContext && !imRahmen) {
    navigator.serviceWorker.register("sw.js").catch((e) => console.warn("Service Worker", e));
  }
  leisteZeigen();
  try { await metaLaden(); } catch (e) {
    if (e.message !== "Nicht angemeldet") ansicht.innerHTML = `<div class="leer">${esc(e.offline ? OHNE_DATEN : e.message)}</div>`;
    if (e.offline) { S.startOffen = true; }
    return;
  }
  warteschlangeSenden();
  setTimeout(() => offlineBestandAuffrischen(), 3000);
  let hash = zielseite();
  try { // nach dem Selbst-Neuladen auf demselben Tab weitermachen
    const m = JSON.parse(sessionStorage.getItem(FASSUNG_TAB) || "{}");
    if (m.tab) { hash = m.tab; sessionStorage.setItem(FASSUNG_TAB, JSON.stringify({ fassung: m.fassung })); }
  } catch (_) { /* egal */ }
  if (hash === "neu") { tabWechseln("uebersicht"); erfassen(); }
  else if (hash === "pruefen") pruefenAnsicht();
  else if (hash === "design") { S.tab = "mehr"; $$(".tabs [data-tab]").forEach((x) => x.classList.toggle("aktiv", x.dataset.tab === "mehr")); designAnsicht(); }
  else if (hash === "banken" || hash === "tr") { S.tab = "mehr"; $$(".tabs [data-tab]").forEach((x) => x.classList.toggle("aktiv", x.dataset.tab === "mehr")); (hash === "tr" ? trAnsicht : kontenAnsicht)(); }
  else if (hash === "wiederkehrend") {
    S.tab = "mehr";
    $$(".tabs [data-tab]").forEach((x) => x.classList.toggle("aktiv", x.dataset.tab === "mehr"));
    wiederkehrendAnsicht();
  }
  else tabWechseln(Object.hasOwn(ANSICHTEN, hash) ? hash : (S.meta.darstellung.startseite || "uebersicht"));
}
// Spracheingabe beim Erfassen: „Fleischerei 12 Euro“. Reihenfolge:
// 1. Home Assistant (stt.*, z. B. Whisper): App nimmt selbst auf, siehe sprache.py – klappt beliebig oft
// 2. Spracherkennung des Browsers (iPhone: Apple, Chrome: Google)
// 3. Mikrofon der Tastatur
// iOS-Fehler (WebKit 321436): In Home-Bildschirm-Apps bleibt die Browser-Erkennung nach der ersten Aufnahme taub, bis die
// App neu startet. Deshalb dort nur einmal je App-Start benutzen, danach direkt zur Tastatur.
const SPRACHE = { klasse: window.SpeechRecognition || window.webkitSpeechRecognition, gesperrt: false, laeuft: null, ha: null };
const IST_IOS = /iPhone|iPad|iPod/.test(navigator.userAgent) || (/Macintosh/.test(navigator.userAgent) && navigator.maxTouchPoints > 1);
function sprachePruefen() { api("sprache", { zeitlimit: 15000 }).then((r) => { SPRACHE.ha = r.erkennung; }).catch(() => {}); }
function spracheingabe(fertig) {
  const knopf = $("#sprechen"), beschriftung = $("#sprechen-text"), feld = $("#bezeichnung");
  if (SPRACHE.laeuft) { SPRACHE.laeuft(); return; } // zweiter Tipp: fertig gesprochen
  const zurTastatur = () => { feld.focus(); toast("Tippe auf das Mikrofon der Tastatur und sag z. B. „Bäcker 5 Euro“"); };
  const anzeige = (text, hoert) => { if (knopf.isConnected) { knopf.classList.toggle("hoert", hoert); beschriftung.textContent = text; } };
  const mikroFehler = () => toast("Kein Zugriff aufs Mikrofon – bitte erlauben oder das Mikrofon der Tastatur nutzen");
  if (SPRACHE.ha && !S.offline && navigator.mediaDevices?.getUserMedia && (window.AudioContext || window.webkitAudioContext)) {
    spracheUeberHa({ knopf, anzeige, mikroFehler, fertig });
  } else if (SPRACHE.klasse && !SPRACHE.gesperrt) spracheUeberBrowser({ knopf, anzeige, mikroFehler, zurTastatur, fertig });
  else zurTastatur();
}
// Eigene Aufnahme als 16-kHz-PCM; endet nach einer Sprechpause, auf Tipp oder nach 12 s
async function spracheUeberHa({ knopf, anzeige, mikroFehler, fertig }) {
  const Ctx = window.AudioContext || window.webkitAudioContext;
  const ctx = new Ctx(); // im Tipp anlegen, sonst bleibt er auf iOS stumm
  ctx.resume?.().catch(() => {});
  let strom = null, knoten = null, quelle = null, zu = false;
  const teile = [];
  const aufraeumen = () => {
    zu = true; clearInterval(wacht); SPRACHE.laeuft = null;
    try { knoten?.disconnect(); quelle?.disconnect(); } catch (_) { /* egal */ }
    strom?.getTracks().forEach((t) => t.stop());
    ctx.close?.().catch(() => {});
  };
  const abschicken = async (gesprochen) => {
    if (zu) return;
    aufraeumen();
    if (!knopf.isConnected) return;
    if (!gesprochen) { anzeige("Sprechen", false); toast("Nichts gehört – bitte noch mal"); return; }
    anzeige("Verstehe …", false); knopf.disabled = true;
    try {
      const r = await api("sprache", { method: "POST", body: new Blob([pcm16k(teile, ctx.sampleRate)]), zeitlimit: 50000 });
      if (!knopf.isConnected) return;
      if (r.text) fertig(r.text); else toast("Nichts verstanden – bitte noch mal");
    } catch (e) { if (knopf.isConnected) toast(e.message); }
    knopf.disabled = false; anzeige("Sprechen", false);
  };
  const wacht = setInterval(() => { if (!knopf.isConnected && !zu) aufraeumen(); }, 300);
  let gesprochen = false;
  SPRACHE.laeuft = () => abschicken(teile.length > 0);
  anzeige("Moment …", true);
  try {
    strom = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
  } catch (_) { if (!zu) { aufraeumen(); anzeige("Sprechen", false); mikroFehler(); } return; }
  if (zu) { strom.getTracks().forEach((t) => t.stop()); return; }
  if (ctx.state === "suspended") await ctx.resume().catch(() => {});
  quelle = ctx.createMediaStreamSource(strom);
  knoten = ctx.createScriptProcessor(4096, 1, 1);
  let dauer = 0, pause = 0, laut = 0, grund = 0.004;
  knoten.onaudioprocess = (ev) => {
    if (zu) return;
    const d = ev.inputBuffer.getChannelData(0), sek = d.length / ctx.sampleRate;
    teile.push(new Float32Array(d));
    let q = 0; for (let i = 0; i < d.length; i++) q += d[i] * d[i];
    const pegel = Math.sqrt(q / d.length);
    dauer += sek;
    if (pegel > Math.max(0.012, grund * 3)) { laut += sek; pause = 0; if (laut > 0.25) gesprochen = true; }
    else { pause += sek; if (!gesprochen) grund = grund * 0.9 + pegel * 0.1; }
    if ((gesprochen && pause > 1.4) || dauer > 12 || (!gesprochen && dauer > 7)) abschicken(gesprochen);
  };
  quelle.connect(knoten); knoten.connect(ctx.destination); // ohne Ziel läuft der Knoten nicht; er gibt Stille aus
  anzeige("Ich höre …", true);
  setTimeout(() => { if (!zu && !teile.length) { aufraeumen(); anzeige("Sprechen", false); toast("Das Mikrofon liefert keinen Ton – bitte noch mal"); } }, 4000);
}
function pcm16k(teile, rate) {
  const n = teile.reduce((a, t) => a + t.length, 0), alle = new Float32Array(n);
  let o = 0; for (const t of teile) { alle.set(t, o); o += t.length; }
  const f = rate / 16000, aus = new Int16Array(Math.floor(n / f));
  for (let i = 0; i < aus.length; i++) { // Mittelwert je Zielwert = einfacher Tiefpass
    const a = Math.floor(i * f), b = Math.max(a + 1, Math.min(n, Math.floor((i + 1) * f)));
    let s = 0; for (let k = a; k < b; k++) s += alle[k];
    aus[i] = Math.max(-1, Math.min(1, s / (b - a))) * 32767;
  }
  return aus.buffer;
}
function spracheUeberBrowser({ knopf, anzeige, mikroFehler, zurTastatur, fertig }) {
  const r = new SPRACHE.klasse();
  r.lang = "de-DE"; r.interimResults = true; r.continuous = false; r.maxAlternatives = 1;
  let text = "", fehler = null, beendet = false, ruhe = null;
  const ende = () => { // wartet nie auf „onend“ – iOS meldet das Ende nicht immer
    if (beendet) return;
    beendet = true;
    clearInterval(wacht); clearTimeout(frist); clearTimeout(ruhe);
    SPRACHE.laeuft = null;
    r.onresult = r.onerror = r.onend = null;
    try { r.abort(); } catch (_) { /* schon zu Ende */ }
    if (!knopf.isConnected) return;
    anzeige("Sprechen", false);
    if (text.trim()) { fertig(text.trim()); return; }
    if (["service-not-allowed", "network", "language-not-supported"].includes(fehler)) { SPRACHE.gesperrt = true; zurTastatur(); }
    else if (fehler === "not-allowed" || fehler === "audio-capture") mikroFehler();
    else if (fehler !== "aborted") toast("Nichts verstanden – bitte noch mal");
  };
  const wacht = setInterval(() => { if (!knopf.isConnected) ende(); }, 300); // Eingabe geschlossen: Mikrofon aus
  const frist = setTimeout(ende, 8000);
  r.onresult = (ev) => {
    text = [...ev.results].map((x) => x[0].transcript).join(" ");
    anzeige(text || "Ich höre …", true);
    clearTimeout(ruhe); clearTimeout(frist);
    ruhe = setTimeout(ende, ev.results[ev.results.length - 1].isFinal ? 150 : 1800);
  };
  r.onerror = (ev) => { fehler = ev.error; setTimeout(ende, 200); };
  r.onend = ende;
  try { r.start(); } catch (_) { fehler = "service-not-allowed"; ende(); return; }
  if (IST_IOS) SPRACHE.gesperrt = true;
  SPRACHE.laeuft = ende;
  anzeige("Ich höre …", true);
}

// Tesla-Browser: Die Bildschirmtastatur hat dort keine erkennbare Leertaste. Beim Tippen in ein Textfeld erscheint
// deshalb rechts im Feld ein Knopf „Leerzeichen“. Erkennung über die Browserkennung, sonst Linux mit Touchscreen.
const IST_TESLA = /Tesla|QtCarBrowser/i.test(navigator.userAgent)
  || (/X11;.*Linux/i.test(navigator.userAgent) && !/Android|CrOS/i.test(navigator.userAgent) && navigator.maxTouchPoints > 0);
function leertasteFuerTesla() {
  if (!IST_TESLA) return;
  const knopf = document.createElement("button");
  knopf.type = "button"; knopf.id = "leertaste"; knopf.textContent = "␣ Leerzeichen"; knopf.hidden = true;
  document.body.appendChild(knopf);
  let feld = null;
  const istText = (el) => (el?.tagName === "TEXTAREA" || (el?.tagName === "INPUT" && ["text", "search"].includes(el.type)))
    && !["decimal", "numeric", "url", "email", "tel"].includes(el.inputMode) && !el.readOnly;
  const zeigen = () => {
    if (!feld?.isConnected || document.activeElement !== feld) { knopf.hidden = true; feld = null; return; }
    const r = feld.getBoundingClientRect();
    knopf.hidden = r.height === 0;
    const rechts = feld.type === "search" ? 44 : 6; // Platz für das ✕ im Suchfeld
    knopf.style.left = `${r.right - knopf.offsetWidth - rechts}px`;
    knopf.style.top = `${r.top + (Math.min(r.height, 52) - knopf.offsetHeight) / 2}px`;
  };
  document.addEventListener("focusin", (ev) => { feld = istText(ev.target) ? ev.target : null; zeigen(); });
  document.addEventListener("focusout", () => setTimeout(zeigen, 0));
  document.addEventListener("scroll", zeigen, true);
  window.addEventListener("resize", zeigen);
  if (window.ResizeObserver && $("#sheet")) new ResizeObserver(zeigen).observe($("#sheet")); // wächst z. B. mit den Vorschlägen
  // Das Sheet fährt animiert ein: Position kurz danach noch einmal nachziehen
  document.addEventListener("focusin", () => [120, 400].forEach((ms) => setTimeout(zeigen, ms)));
  // Das Feld darf den Fokus nicht verlieren, sonst klappt die Tastatur zu
  for (const art of ["pointerdown", "mousedown"]) knopf.addEventListener(art, (ev) => ev.preventDefault());
  knopf.addEventListener("click", () => {
    if (!feld?.isConnected) return;
    feld.focus();
    feld.setRangeText(" ", feld.selectionStart, feld.selectionEnd, "end");
    feld.dispatchEvent(new Event("input", { bubbles: true }));
  });
}
leertasteFuerTesla();

// Drück-Feedback wie in iOS-Apps (Aussehen in app.css unter „Drück-Feedback“): Beim Berühren wird der Knopf nach
// kurzer Verzögerung hervorgehoben, damit beim Scrollen nichts aufblitzt; Bewegung oder Scrollen bricht ab.
// Kurzes Antippen zeigt die Hervorhebung trotzdem kurz; beim Loslassen blendet sie weich aus.
function druckFeedback() {
  const ZIEL = "button, a[href], summary, [role='button']";
  let el = null, start = null, timer = 0, seit = 0;
  const an = (x) => { x.classList.remove("losgelassen"); x.classList.add("gedrueckt"); seit = performance.now(); };
  const abbrechen = () => { clearTimeout(timer); if (el) el.classList.remove("gedrueckt"); el = null; };
  document.addEventListener("pointerdown", (ev) => {
    if (!ev.isPrimary || (ev.pointerType === "mouse" && ev.button !== 0)) return;
    abbrechen();
    const x = ev.target.closest?.(ZIEL);
    if (!x || x.matches(":disabled") || x.closest("[data-ohne-druck]")) return;
    el = x; start = [ev.clientX, ev.clientY];
    timer = setTimeout(() => { if (el === x) an(x); }, ev.pointerType === "touch" ? 60 : 0);
  }, { passive: true, capture: true });
  document.addEventListener("pointermove", (ev) => {
    if (el && Math.hypot(ev.clientX - start[0], ev.clientY - start[1]) > 10) abbrechen();
  }, { passive: true, capture: true });
  document.addEventListener("pointerup", () => {
    if (!el) return;
    const x = el; el = null; clearTimeout(timer);
    if (!x.classList.contains("gedrueckt")) an(x);
    setTimeout(() => {
      x.classList.add("losgelassen"); x.classList.remove("gedrueckt");
      setTimeout(() => x.classList.remove("losgelassen"), 400);
    }, Math.max(0, 90 - (performance.now() - seit)));
  }, { passive: true, capture: true });
  document.addEventListener("pointercancel", abbrechen, { passive: true, capture: true });
  addEventListener("scroll", abbrechen, { passive: true, capture: true });
  addEventListener("blur", abbrechen);
}
druckFeedback();

// iOS 26 setzt den sichtbaren Ausschnitt nach dem Schließen der Tastatur nicht immer zurück (WebKit 297779): Alles Feste (Leiste
// unten, Titel oben) wandert dann beim Scrollen bis zu einer Tastaturhöhe nach oben. Den Versatz messen und per --versatz ausgleichen.
(function versatzAusgleichen() {
  const vv = window.visualViewport, w = document.documentElement;
  if (!vv) return;
  const FELD = "textarea, select, [contenteditable], input:not([type=checkbox], [type=radio], [type=button], [type=file], [type=range], [type=color])";
  // Der Fehler überlebt ein Neuladen der Seite (etwa nach einem Update), deshalb merken, dass getippt wurde
  let getippt = false, stand = 0;
  try { getippt = !!sessionStorage.getItem("ausgaben_getippt"); } catch (_) { /* egal */ }
  const pruefen = () => {
    if (!getippt) return; // ohne Tastatur kein Fehler
    const tippt = document.activeElement?.matches(FELD);
    // iOS schiebt das Fenster beim Tippen hoch; scrollt body in sich, holt es danach nichts von selbst zurück
    if (rolle.innen && !tippt && window.scrollY) window.scrollTo(0, 0);
    if (!rolle.innen && !tippt && vv.pageTop + vv.height > w.scrollHeight + 1 && stand) return; // Nachfedern am Seitenende: Stand halten
    const v = tippt || Math.abs(vv.scale - 1) > 0.01 || vv.offsetTop < 3 ? 0 : Math.round(vv.offsetTop);
    if (v === stand) return;
    stand = v;
    w.style.setProperty("--versatz", `${v}px`);
    w.classList.toggle("versetzt", v > 0);
  };
  document.addEventListener("focusin", (ev) => {
    if (ev.target.matches?.(FELD)) { getippt = true; try { sessionStorage.setItem("ausgaben_getippt", "1"); } catch (_) { /* egal */ } }
    pruefen();
  });
  document.addEventListener("focusout", () => [0, 150, 400, 800].forEach((ms) => setTimeout(pruefen, ms)));
  vv.addEventListener("resize", pruefen);
  vv.addEventListener("scroll", pruefen);
  addEventListener("scroll", pruefen, { passive: true });
})();

// Nach einem Update läuft in schon offenen Fenstern (Mac, HA-Panel) sonst die alte Fassung weiter. Der Server nennt die Zahl aus „?v=“;
// weicht sie von der geladenen ab, lädt die Seite neu – aber nie mitten in einer Eingabe, einem Fenster oder einer Auswahl.
const FASSUNG = document.querySelector('script[src*="app.js?v="]')?.src.match(/\?v=(\d+)/)?.[1];
const FASSUNG_TAB = "ausgaben_neu_geladen";
let letzteBeruehrung = 0, veraltet = null;
["pointerdown", "keydown", "scroll", "wheel"].forEach((t) => addEventListener(t, () => { letzteBeruehrung = Date.now(); }, { passive: true, capture: true }));
async function fassungPruefen() {
  if (!FASSUNG || document.visibilityState !== "visible" || S.offline) return;
  try {
    const r = await fetch("api/ping?t=" + Date.now(), { cache: "no-store", headers: { "X-Ausgaben-Token": localStorage.getItem("ausgaben_token") || "" } });
    const d = r.ok ? await r.json() : {};
    veraltet = d.fassung && d.fassung !== FASSUNG ? d.fassung : null;
  } catch (_) { return; }
  neuLadenWennRuhig(20000);
}
function neuLadenWennRuhig(ruhe) {
  if (!veraltet || document.visibilityState !== "visible" || !$("#sheet").hidden || S.auswahl || S.nach || gesperrt || $("#sperre") || abrufBlatt.laeuft || unterseiteOffen() || Date.now() - letzteBeruehrung < ruhe) return;
  if (document.activeElement?.matches("input, textarea, select")) return;
  try {
    if (JSON.parse(sessionStorage.getItem(FASSUNG_TAB) || "{}").fassung === veraltet) return; // schon versucht: keine Schleife
    sessionStorage.setItem(FASSUNG_TAB, JSON.stringify({ fassung: veraltet, tab: S.tab }));
  } catch (_) { return; }
  location.reload();
}
setInterval(fassungPruefen, 5 * 60000);
setInterval(() => neuLadenWennRuhig(20000), 5000);

document.addEventListener("visibilitychange", async () => {
  if (document.visibilityState !== "visible") return;
  fassungPruefen();
  if (S.offline) { wiederverbinden(); return; }
  if ($("#sheet").hidden && S.meta) { await metaLaden(); if (!unterseiteOffen() || S.unterseiteAktiv) neuZeichnen(); }
  else offlineBestandAuffrischen();
});
// ---------------------------------------------------------------- App-Sperre (PIN, Face ID)
// Nur iPhone/iPad, je Gerät (localStorage „ausgaben_sperre“). Schützt vor fremden Blicken auf ein entsperrtes Gerät; sie ersetzt nicht den
// Zugriffs-Token und verschlüsselt den Offline-Speicher nicht. PIN nur als PBKDF2-Wert. Face ID = Passkey ohne Server (WebAuthn);
// das erlaubt der Browser nur bei Adressen mit Namen, nie bei IP-Adressen.
const SPERRE_KEY = "ausgaben_sperre", SPERRE_ZEIT = "ausgaben_sperre_zeit";
const SPERRE_NACH = [[0, "Sofort"], [60, "Nach 1 Minute"], [300, "Nach 5 Minuten"], [900, "Nach 15 Minuten"]];
const PIN_LAENGE = 4;
const sperreMoeglich = () => IST_IOS && window === window.top && !location.pathname.includes("hassio_ingress");
function sperre() { try { return sperreMoeglich() ? JSON.parse(localStorage.getItem(SPERRE_KEY) || "null") : null; } catch (_) { return null; } }
const sperreSichern = (d) => localStorage.setItem(SPERRE_KEY, JSON.stringify(d));
const b64 = (puffer) => btoa(String.fromCharCode(...new Uint8Array(puffer)));
const vonB64 = (t) => Uint8Array.from(atob(t), (c) => c.charCodeAt(0));
async function pinWert(pin, salz) {
  const k = await crypto.subtle.importKey("raw", new TextEncoder().encode(pin), "PBKDF2", false, ["deriveBits"]);
  return b64(await crypto.subtle.deriveBits({ name: "PBKDF2", hash: "SHA-256", salt: vonB64(salz), iterations: 250000 }, k, 256));
}
const istIpAdresse = () => /^[\d.]+$/.test(location.hostname) || location.hostname.includes(":");
async function faceIdGeht() {
  if (!window.isSecureContext || !window.PublicKeyCredential || istIpAdresse()) return false;
  try { return await PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable(); } catch (_) { return false; }
}
const zufall = (n) => crypto.getRandomValues(new Uint8Array(n));
async function faceIdEinrichten() {
  const c = await navigator.credentials.create({ publicKey: {
    challenge: zufall(32), rp: { name: "Ausgaben" }, user: { id: zufall(16), name: "App-Sperre", displayName: "Ausgaben App-Sperre" },
    pubKeyCredParams: [{ type: "public-key", alg: -7 }, { type: "public-key", alg: -257 }], timeout: 60000, attestation: "none",
    authenticatorSelection: { authenticatorAttachment: "platform", userVerification: "required", residentKey: "discouraged" } } });
  return b64(c.rawId);
}
async function faceIdPruefen(id) {
  const c = await navigator.credentials.get({ publicKey: { challenge: zufall(32), timeout: 60000, userVerification: "required",
    allowCredentials: [{ type: "public-key", id: vonB64(id), transports: ["internal"] }] } });
  return b64(c.rawId) === id && !!(new Uint8Array(c.response.authenticatorData)[32] & 4); // Bit „Person geprüft“
}

// Ziffernblock im Vollbild. `pruefen(pin)` liefert "" (richtig) oder den Text für die nächste Eingabe.
function pinFeld({ titel, text = "", pruefen, face = null, unten = null, abbrechen = null }) {
  let el = $("#sperre");
  if (!el) { el = document.createElement("div"); el.id = "sperre"; el.setAttribute("role", "dialog"); el.setAttribute("aria-modal", "true"); document.body.appendChild(el); }
  [...document.body.children].forEach((x) => { if (x !== el) x.inert = true; }); // dahinter ist nichts bedienbar
  el.className = "";
  el.innerHTML = `<div class="sp-mitte"><div class="sp-schloss" aria-hidden="true"><svg viewBox="0 0 24 24" width="34" height="34" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><rect x="5" y="10.5" width="14" height="10" rx="2.6"/><path d="M8 10.5V7.6a4 4 0 0 1 8 0v2.9"/></svg></div>
      <h2>${esc(titel)}</h2><p class="leise" id="sp-text" role="status">${esc(text)}</p>
      <div class="sp-punkte" aria-hidden="true">${"<i></i>".repeat(PIN_LAENGE)}</div>
      <div class="sp-tasten">${[1, 2, 3, 4, 5, 6, 7, 8, 9].map((n) => `<button data-z="${n}">${n}</button>`).join("")}
        ${face ? '<button class="sp-leer" id="sp-face" aria-label="Face ID bzw. Touch ID"><svg viewBox="0 0 24 24" width="30" height="30" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"><path d="M4 8V6a2 2 0 0 1 2-2h2M16 4h2a2 2 0 0 1 2 2v2M20 16v2a2 2 0 0 1-2 2h-2M8 20H6a2 2 0 0 1-2-2v-2M9 9.5v1M15 9.5v1M12 9.5v3.2h-.8M9.2 15.3c1.6 1.3 4 1.3 5.6 0"/></svg></button>' : "<span></span>"}
        <button data-z="0">0</button><button class="sp-leer" id="sp-weg" aria-label="Letzte Ziffer löschen">⌫</button></div>
      ${abbrechen ? '<button class="sp-link" id="sp-ab">Abbrechen</button>' : unten ? `<button class="sp-link" id="sp-unten">${esc(unten.text)}</button>` : ""}</div>`;
  let pin = "", beschaeftigt = false;
  const punkte = () => $$(".sp-punkte i", el).forEach((x, i) => x.classList.toggle("voll", i < pin.length));
  const meldung = (t, falsch = false) => {
    $("#sp-text").textContent = t;
    if (falsch) { const p = $(".sp-punkte", el); p.classList.remove("falsch"); void p.offsetWidth; p.classList.add("falsch"); }
  };
  $$("[data-z]", el).forEach((b) => (b.onclick = async () => {
    if (beschaeftigt || pin.length >= PIN_LAENGE) return;
    pin += b.dataset.z; punkte();
    if (pin.length < PIN_LAENGE) return;
    beschaeftigt = true;
    const antwort = await pruefen(pin);
    pin = ""; beschaeftigt = false;
    if (!el.isConnected || !$(".sp-punkte", el)) return;
    punkte();
    if (antwort) meldung(antwort, true);
  }));
  $("#sp-weg").onclick = () => { pin = pin.slice(0, -1); punkte(); };
  if (face) $("#sp-face").onclick = face;
  if (abbrechen) $("#sp-ab").onclick = abbrechen; else if (unten) $("#sp-unten").onclick = unten.fn;
}
function pinFeldZu() {
  $("#sperre")?.remove();
  [...document.body.children].forEach((x) => { x.inert = false; });
}

let gesperrt = false;
function sperreZeigen() {
  const d = sperre();
  if (!d || gesperrt) return;
  gesperrt = true;
  document.activeElement?.blur?.();
  const auf = () => { gesperrt = false; sperreSichern({ ...sperre(), falsch: 0, bis: 0 }); pinFeldZu(); };
  let laeuft = false;
  const face = async () => {
    if (laeuft) return;
    laeuft = true;
    try { if (await faceIdPruefen(d.face) && gesperrt) auf(); } catch (_) { /* abgebrochen: PIN geht immer */ } finally { laeuft = false; }
  };
  const mitFace = d.face && !istIpAdresse();
  pinFeld({ titel: "Ausgaben ist gesperrt", text: "PIN eingeben", face: mitFace ? face : null,
    unten: { text: "PIN vergessen?", fn: () => { if (confirm("Ohne PIN hilft nur neu anmelden: Die App vergisst auf diesem Gerät den Zugriffs-Token und die gespeicherten Daten. Du brauchst dann den Token aus den Add-on-Optionen. Auf dem Server bleibt alles erhalten.")) geraetAbmelden(); } },
    pruefen: async (pin) => {
      const a = sperre(), jetzt = Date.now();
      if (!a) { gesperrt = false; pinFeldZu(); return ""; }
      const minuten = (ms) => { const m = Math.ceil(ms / 60000); return `${m} ${m === 1 ? "Minute" : "Minuten"}`; };
      if (a.bis > jetzt) return `Zu viele Versuche, bitte ${minuten(a.bis - jetzt)} warten`;
      if (await pinWert(pin, a.salz) === a.wert) { auf(); return ""; }
      const falsch = (a.falsch || 0) + 1;
      if (falsch >= 10) { await geraetAbmelden(); return ""; }
      const warte = falsch >= 8 ? 15 * 60000 : falsch >= 5 ? 60000 : 0;
      sperreSichern({ ...a, falsch, bis: warte ? Date.now() + warte : 0 });
      return warte ? `Falsche PIN. Bitte ${minuten(warte)} warten` : falsch >= 3 ? `Falsche PIN, noch ${10 - falsch} Versuche` : "Falsche PIN";
    } });
  if (mitFace && document.visibilityState === "visible") setTimeout(face, 250);
}
// Token, zwischengespeicherte Daten und Sperre von diesem Gerät entfernen. Noch nicht gesendete Offline-Einträge bleiben.
async function geraetAbmelden() {
  for (const k of ["ausgaben_token", META_KEY, SPERRE_KEY, SPERRE_ZEIT]) localStorage.removeItem(k);
  try { for (const k of await caches.keys()) if (!k.startsWith("shell-")) await caches.delete(k); } catch (_) { /* egal */ }
  location.reload();
}
// Beim Wechsel in eine andere App sofort abdecken, damit auch die Vorschau im App-Umschalter nichts zeigt
function sperreAbdecken(an) {
  let el = $("#sperre-decke");
  if (an && !el) { el = document.createElement("div"); el.id = "sperre-decke"; document.body.appendChild(el); }
  else if (!an) el?.remove();
}
const sperreFaellig = (d) => { const t = +localStorage.getItem(SPERRE_ZEIT) || 0; return !t || Date.now() < t || Date.now() - t >= d.nach * 1000; };
document.addEventListener("visibilitychange", () => {
  const d = sperre();
  if (document.visibilityState === "hidden") {
    if (!d) return;
    if (!gesperrt) { try { localStorage.setItem(SPERRE_ZEIT, String(Date.now())); } catch (_) { /* egal */ } }
    sperreAbdecken(true);
  } else {
    if (d && !gesperrt && sperreFaellig(d)) sperreZeigen();
    sperreAbdecken(false);
  }
});

const pinNeu = () => new Promise((fertig) => {
  let erste = null;
  const ende = (w) => { pinFeldZu(); fertig(w); };
  const eins = (text) => pinFeld({ titel: "Neue PIN", text, abbrechen: () => ende(null), pruefen: async (pin) => { erste = pin; setTimeout(zwei, 0); return ""; } });
  const zwei = () => pinFeld({ titel: "PIN wiederholen", text: "Zur Sicherheit noch einmal", abbrechen: () => ende(null), pruefen: async (pin) => {
    if (pin !== erste) { setTimeout(() => eins("Die beiden PINs waren verschieden. Bitte neu wählen."), 0); return ""; }
    const salz = b64(zufall(16));
    ende({ salz, wert: await pinWert(pin, salz) });
    return "";
  } });
  eins(`${PIN_LAENGE} Ziffern, nicht die PIN deiner Bank`);
});
async function sperreAnsicht() {
  const d = sperre(), face = await faceIdGeht(), sicher = window.isSecureContext;
  unterseite("App-Sperre", `
    <div style="margin-top:6px">${checkZeile("sp-an", !!d, "<b>App sperren</b> – beim Öffnen PIN verlangen, nur auf diesem Gerät")}</div>
    ${!sicher ? '<div class="hinweis"><span>Die Sperre braucht die sichere Adresse mit https (Mehr → Offline &amp; HTTPS).</span></div>' : ""}
    ${d ? `<div class="abschnitt">Sperren</div><div class="mehr-liste">${SPERRE_NACH.map(([s, t]) => `<button data-nach="${s}">${t}<span class="rechts wahl">${s === d.nach ? "✓" : ""}</span></button>`).join("")}</div>
      <p class="leise" style="font-size:13px;margin:8px 4px 0">Gilt, wenn du die App verlässt und wiederkommst.</p>
      ${face || d.face ? `<div style="margin-top:14px">${checkZeile("sp-faceid", !!d.face, "<b>Face ID bzw. Touch ID</b> – die PIN bleibt als Ersatz")}</div>` : ""}
      <div class="knopfreihe"><button class="knopf zweit" id="sp-aendern">PIN ändern</button></div>` : ""}
    ${sicher && !face ? `<div class="abschnitt">Face ID</div><p class="leise" style="font-size:14px;margin:4px">${istIpAdresse()
      ? "Face ID ist hier nicht möglich: Apple erlaubt sie Web-Apps nur, wenn die Adresse ein Name ist. Diese App ist über eine IP-Adresse geöffnet. Die PIN funktioniert trotzdem."
      : "Dieses Gerät bietet der App keine Face ID oder Touch ID an."}</p>` : ""}
    <p class="leise" style="font-size:13px;margin:16px 4px">Die Sperre schützt vor Blicken, wenn jemand dein entsperrtes Gerät in der Hand hat. PIN vergessen oder zehnmal falsch: Die App meldet sich auf diesem Gerät ab und braucht wieder den Zugriffs-Token.</p>`);
  S.unterseiteAktiv = sperreAnsicht;
  $("#sp-an").disabled = !sicher;
  $("#sp-an").onchange = async (ev) => {
    if (!ev.target.checked) { localStorage.removeItem(SPERRE_KEY); localStorage.removeItem(SPERRE_ZEIT); toast("App-Sperre aus"); sperreAnsicht(); return; }
    const neu = await pinNeu();
    if (neu) { sperreSichern({ ...neu, nach: 60, face: null, falsch: 0, bis: 0 }); toast("App-Sperre an"); }
    sperreAnsicht();
  };
  $$("[data-nach]").forEach((b) => (b.onclick = () => { sperreSichern({ ...sperre(), nach: +b.dataset.nach }); sperreAnsicht(); }));
  $("#sp-aendern")?.addEventListener("click", async () => { const neu = await pinNeu(); if (neu) { sperreSichern({ ...sperre(), ...neu }); toast("PIN geändert"); } });
  $("#sp-faceid")?.addEventListener("change", async (ev) => {
    if (!ev.target.checked) { sperreSichern({ ...sperre(), face: null }); return; }
    try { const id = await faceIdEinrichten(); sperreSichern({ ...sperre(), face: id }); toast("Face ID ist eingerichtet"); }
    catch (err) { ev.target.checked = false; toast(err.name === "NotAllowedError" ? "Face ID wurde nicht eingerichtet" : `Face ID geht hier nicht: ${err.message}`); }
  });
}

if (sperre() && sperreFaellig(sperre())) sperreZeigen(); // vor dem ersten Laden
start();
