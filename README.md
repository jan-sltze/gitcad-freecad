# GoodRev für FreeCAD

Neue Stände direkt aus FreeCAD zu [GoodRev](https://goodrev.de/?ref=freecad-repo) hochladen. Braucht FreeCAD 1.0 oder neuer.

![FreeCAD mit dem GoodRev-Panel am rechten Rand](bilder/panel.png)

## Installieren

Dauert etwa zwei Minuten.

1. In FreeCAD **Bearbeiten > Einstellungen > Addon-Manager** öffnen (Mac: **FreeCAD > Einstellungen**).
2. Unter **Benutzerdefiniertes Projektarchiv** (Custom repositories) auf das grüne Plus klicken und eintragen:

   | Feld | Wert |
   |---|---|
   | URL des Projektarchivs (Repository URL) | `https://github.com/jan-sltze/gitcad-freecad` |
   | Zweig (Branch) | `main` |

   ![Einstellungen des Addon-Managers mit dem grünen Plus](bilder/einstellungen.png)

3. Mit **OK** schließen, dann **Werkzeuge > Addon-Manager** öffnen, **GoodRev** anklicken und **Installieren**. In FreeCAD 1.0 heißt der Eintrag `gitcad-freecad`.

   ![GoodRev in der Liste des Addon-Managers](bilder/addon-manager.png)

4. Hast du das Plugin früher von Hand kopiert, lösche den alten Ordner `GitCAD` im Ordner `Mod`. Sonst ist es doppelt da.
5. FreeCAD neu starten und oben in der Auswahl der Arbeitsbereiche **GoodRev** wählen.

## Benutzen

1. Im Panel auf **Mit GoodRev verbinden** klicken. Im Browser öffnet sich goodrev.de: Steht dort derselbe Code wie im Panel, klick auf **Erlauben**. Der Server schläft gern, das Aufwecken dauert bis zu einer Minute. Öffnet sich kein Browser, geht es auch mit einem API-Schlüssel aus den Einstellungen auf goodrev.de.
2. Projekt wählen. Das Panel merkt es sich für den Ordner. Neue Dateien landen im Projekt unter `CAD/`, wenn es diesen Ordner hat, sonst ganz oben.
3. Datei speichern, kurz beschreiben, was neu ist, **Commit & Push** klicken.

Nur geänderte Dateien werden hochgeladen, die übrigen Dateien im Projekt bleiben erhalten.

**Baugruppen:** Fehlt im Projekt ein Teil, das deine Baugruppe braucht, nennt das Panel die Datei. Liegt sie auf deinem Rechner, reicht ein Klick auf **Fehlende Teile hochladen**.

**Ihr arbeitet zu mehreren?** Hat jemand die Datei inzwischen auch geändert, fragt das Panel nach. Sieh dir den anderen Stand im Browser an, bevor du **Trotzdem hochladen** klickst. Er bleibt in der Historie. Gesperrte Dateien sind in der Liste markiert, sie kann nur hochladen, wer sie gesperrt hat.

## Aktualisieren und entfernen

- **Aktualisieren:** Im Addon-Manager nach Updates suchen und danach FreeCAD neu starten.
- **Entfernen:** Im Addon-Manager **GoodRev** anklicken und **Deinstallieren**. Neuere Versionen fragen, ob ein Skript laufen darf: **Run Script** wählen, es löscht den API-Schlüssel von deinem Rechner. Deine Dateien und alles auf goodrev.de bleiben. Der Ordner `.gitcad` neben deinen Dateien bleibt auch, du kannst ihn löschen.

## Gut zu wissen

- **Der Schlüssel steht im Klartext** in den FreeCAD-Einstellungen (`user.cfg`) auf deinem Rechner. Er kann nur Projekte lesen und Stände hochladen. Verlierst du den Rechner, lösche den Schlüssel auf goodrev.de.
- **Was als Änderung zählt:** Maße, Skizzen, Features, Materialien und importierte Formen. Farben, Kamera und Ein- oder Ausblenden zählen nicht.
- **Neue FreeCAD-Version:** Beim ersten Speichern baut FreeCAD die Datei um. Sie gilt dann einmal als geändert.
- **`.gitcad/state.json`** neben deinen Dateien ist der Merkzettel des Plugins. Löschst du ihn, gelten alle Dateien wieder als neu. Beim Hochladen merkt der Server, was er schon hat, und fragt nach, bevor er etwas anderes ersetzt.

## Aufbau

| Datei | Aufgabe |
|---|---|
| `uninstall.py` | räumt beim Entfernen den API-Schlüssel weg |
| `InitGui.py` | meldet den Arbeitsbereich bei FreeCAD an |
| `gitcad_addon/panel.py` | Oberfläche und Ablauf |
| `gitcad_addon/api.py` | spricht mit dem Server, kennt weder FreeCAD noch Qt |
| `gitcad_addon/background.py` | Hintergrund-Thread, damit FreeCAD nie einfriert |
| `gitcad_addon/content_hash.py` | Fingerabdruck einer `.FCStd` ohne Zeitstempel und Anzeige |
| `gitcad_addon/state.py` | Merkzettel `.gitcad/state.json` |
| `gitcad_addon/observer.py` | meldet Speichern, Öffnen und Wechseln |

Im Hintergrund-Thread nie FreeCAD oder das Panel anfassen, das stürzt ab.

Für einen lokalen Server in der Python-Konsole:
```python
App.ParamGet("User parameter:BaseApp/Preferences/Mod/GitCAD").SetString("Server", "http://localhost:3000")
```
