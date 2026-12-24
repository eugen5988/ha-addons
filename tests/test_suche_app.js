// Suche in der App (Offline-Liste und Durchsicht): nimmt die echten Funktionen aus app.js. Aufruf: node tests/test_suche_app.js
const fs = require("fs"), path = require("path");
const s = fs.readFileSync(path.join(__dirname, "../ausgaben/app/static/app.js"), "utf8");
const block = s.slice(s.indexOf("function sucheZerlegen(q)"), s.indexOf("function offlineFiltern("));
const { sucheZerlegen, suchePasst } = new Function(block + "return { sucheZerlegen, suchePasst };")();
const z = { tag: "2026-11-20", titel: "BEISPIELFIRMA GMBH", betrag: 330, text: "BEISPIELFIRMA GMBH Rechnung 17 Honorar Sonstige Einnahmen" };
let fehler = 0;
const pruef = (q, soll) => {
  const ok = suchePasst(sucheZerlegen(q), z) === soll;
  if (!ok) fehler++;
  console.log((ok ? "OK   " : "FEHL ") + JSON.stringify(q) + (soll ? " passt" : " passt nicht"));
};
[["beispielf", true], ["honorar beispiel", true], ["honorar miete", false], ["330", true], ["330€", true], ["33€", false], ["330,00 €", true],
  ["November 2026", true], ["11.2026", true], ["2025", false], ["1.11.2026 - 30.11.2026", true], ["„beispielfirma“", true], ["„honorar“", false],
  ["sonstige nov 2026 330€", true], ["", true]].forEach(([q, soll]) => pruef(q, soll));
if (fehler) { console.log(fehler + " Fehler"); process.exit(1); }
console.log("Alles in Ordnung");
