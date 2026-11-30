# Changelog

## 1.1.0

- Vorschau-Modus ohne NAS: Viewer-Daten und Vorschaubilder werden lokal gespeichert und automatisch abgeglichen, sobald das NAS erreichbar ist (alle 10 Minuten geprüft, z. B. beim nächtlichen Backup).
- Bei ausgeschaltetem NAS funktionieren Chat-Liste, Suche und Fotoraster weiter; im Vollbild erscheint die Vorschau mit Hinweis.
- Knopf „NAS einschalten“ (Wake-on-LAN über Home Assistant oder eine eigene Entität); danach wird der Netzwerkspeicher automatisch neu verbunden.
- Optional große Vorschauen (1280 px) lokal speichern – erzeugt mit der Mac-App ab Version 2.2.
- Lokale Kopie wird nicht in Home-Assistant-Backups aufgenommen.
- Zugriffe auf ein ausgeschaltetes NAS blockieren den Viewer nicht mehr.

## 1.0.1

- Behoben: Auf breiten Bildschirmen wurden nur die ersten Bilder eines Chats geladen (z. B. nur der letzte Monat); der Viewer lädt jetzt so lange nach, bis das Fenster gefüllt ist, und beim Scrollen zuverlässig weiter.

## 1.0.0

- Erste Version: Medien-Viewer für das WhatsApp-Archiv in der Seitenleiste von Home Assistant.
- Archiv wird automatisch unter `/media` und `/share` gefunden (NAS als Netzwerkspeicher), Pfad optional einstellbar.
- Fotos, Videos, Sprachnachrichten und Dokumente je Chat, Filter nach Jahr, Vollbild mit Wischen, Chatverlauf im Overlay.
- Direkter Aufruf als iPhone-Web-App über einen Port, nur mit Zugriffs-Token.
