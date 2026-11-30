# WhatsApp-Archiv

Zeigt ein vorhandenes WhatsApp-Archiv (Ordner `WhatsApp-Archiv` mit Unterordner `viewer`) in
Home Assistant an. Das Add-on liest nur – es verändert nichts am Archiv.

## Erste Schritte

1. **NAS einbinden:** Einstellungen → System → Speicher → **Netzwerkspeicher hinzufügen**.
   - Name z. B. `nas`, Verwendung **Medien**, Protokoll Samba/CIFS
   - Server (IP des NAS), Freigabe (z. B. die Freigabe, in der das Archiv liegt), Benutzer und Passwort
   - Die Freigabe erscheint danach im Add-on unter `/media/nas/…`.
2. Add-on installieren und starten, in der Info-Ansicht **„In Seitenleiste anzeigen“** einschalten.
3. Das Add-on sucht das Archiv beim Start selbst unter `/media` und `/share`. Wird es nicht gefunden
   oder liegen mehrere Archive dort, in der **Konfiguration** den Pfad eintragen, z. B.
   `/media/nas/Unterordner/WhatsApp-Archiv`.

## Optionen

| Option | Bedeutung |
|---|---|
| Pfad zum Archiv | Ordner `WhatsApp-Archiv` (oder der Ordner darüber). Leer = automatische Suche. |
| Zugriffs-Token | Nur für den direkten Aufruf über den Port. Leer = direkter Zugriff gesperrt. |
| IP-Adresse des NAS | Schnelle Prüfung, ob das NAS an ist. Empfohlen, wenn das NAS oft aus ist. |
| MAC-Adresse des NAS | Für den Knopf „NAS einschalten“ (Wake-on-LAN). |
| Entität zum Einschalten | Alternative zur MAC: Taste, Skript oder Schalter, der das NAS einschaltet. |
| Große Vorschauen lokal speichern | Übernimmt auch die großen Vorschauen (mehrere GB) für ein scharfes Vollbild ohne NAS. |

## NAS ist meistens aus? – Vorschau-Modus

Das Add-on speichert die Viewer-Daten und alle Vorschaubilder lokal (ca. 1,5–2 GB bei 90.000 Medien)
und gleicht sie ab, sobald das NAS erreichbar ist – geprüft wird jede Minute, abgeglichen höchstens alle
10 Minuten, z. B. während des nächtlichen Backups. Nur Neues wird übertragen.

- **NAS aus:** Chat-Liste, Suche, Jahresfilter und Fotoraster funktionieren. Im Vollbild erscheint die
  Vorschau mit dem Hinweis „Original nur bei eingeschaltetem NAS“. Videos, Sprachnachrichten und
  Dokumente gibt es nur bei eingeschaltetem NAS.
- **NAS an:** alles wie gewohnt mit Originalen.
- Die lokale Kopie wird **nicht** in Home-Assistant-Backups aufgenommen.
- Beim allerersten Start muss das NAS einmal an sein, damit die Kopie entstehen kann.

### Knopf „NAS einschalten“

1. Am NAS Wake-on-LAN aktivieren (bei Synology: Systemsteuerung → Hardware & Energie → „WOL aktivieren“).
2. In Home Assistant die Integration **Wake on LAN** hinzufügen (Einstellungen → Geräte & Dienste →
   Integration hinzufügen → „Wake on LAN“), MAC-Adresse des NAS eintragen.
3. In der Konfiguration dieses Add-ons **IP-Adresse** und **MAC-Adresse** des NAS eintragen.

Im Viewer erscheint dann bei ausgeschaltetem NAS unten der Knopf **„NAS einschalten“**. Nach dem Start
(1–3 Minuten) verbindet das Add-on den Netzwerkspeicher automatisch neu und zeigt wieder Originale.
Statt der MAC-Adresse kann auch eine vorhandene Entität eingetragen werden (z. B. ein Skript, das eine
schaltbare Steckdose einschaltet).

### Große Vorschauen

Die normalen Vorschaubilder (360 px) sind fürs Raster gedacht und im Vollbild etwas unscharf. Für ein
scharfes Vollbild ohne NAS in der Mac-App unter **Optionen → „Große Vorschauen erzeugen“** anhaken und
„Nur Viewer erstellen“ ausführen (einmalig, liest alle Fotos erneut), dann hier
**„Große Vorschauen lokal speichern“** einschalten. Bedarf: grob 10–15 GB auf dem Home-Assistant-Server.

## Auf dem iPhone

- **Empfohlen:** über die Home-Assistant-App, Eintrag „WhatsApp-Archiv“ in der Seitenleiste. Funktioniert
  überall, wo die HA-App funktioniert, und ist durch den HA-Login geschützt.
- **Als eigene Web-App (optional):** Zugriffs-Token setzen und im Reiter **Netzwerk** einen Port
  eintragen (z. B. 8188). Dann in Safari einmal `http://<HA-IP>:8188/viewer/index.html?t=<TOKEN>`
  öffnen → Teilen → **Zum Home-Bildschirm**. Unterwegs nur über VPN (z. B. Tailscale), den Port
  **nicht** ins Internet freigeben.

## Bedienung

- Chat antippen → Reiter **Fotos / Videos / Audio / Dokumente**, darunter Filter nach Jahr.
- Bild antippen → Vollbild, wischen zum Blättern, nach unten wischen schließt.
- 💬 oben rechts zeigt den kompletten Chatverlauf.
- Sprachnachrichten (`.opus`) spielt nicht jeder Browser ab; dann über „Öffnen“ herunterladen.

## Archiv aktualisieren

Neue Chats und Medien kommen über die Mac-App „WhatsApp-Archiv“ ins Archiv (neues iPhone-Backup →
„Archiv erstellen“ in denselben Zielordner). Das Add-on zeigt den neuen Stand sofort, ein Neustart ist
nicht nötig.

## Fehlersuche

- **Knopf „NAS einschalten“ fehlt:** MAC-Adresse oder Entität in der Konfiguration eintragen.
- **„Einschalten fehlgeschlagen“:** Integration „Wake on LAN“ fehlt oder WOL ist am NAS aus.
- **Lokale Kopie wird nicht angelegt:** NAS einmal einschalten und ein paar Minuten warten; im Protokoll steht „Abgleich fertig“.
- **„Archiv-Daten nicht erreichbar“:** NAS offline oder Netzwerkspeicher in HA getrennt
  (Einstellungen → System → Speicher → neu verbinden).
- **„Kein Archiv gefunden“:** Pfad in der Konfiguration prüfen; im Protokoll steht, wo gesucht wurde.
