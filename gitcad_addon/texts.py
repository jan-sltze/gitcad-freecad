"""Deutsch oder Englisch, je nachdem, wie FreeCAD eingestellt ist. Kennt weder FreeCAD noch Qt.

Eigene Texte gehen durch t(): Der deutsche ist der Schlüssel, was in {} gehört, kommt als Wert dazu.
Was aus api.py oder vom Server kommt, ist schon fertig zusammengesetzt und geht durch translate(). Die Texte des Servers
liegen in server_en.json, das macht desktop/tests/test_freecad_texts.py aus der Übersetzung der Website.
Fehlt hier ein Text, schlägt derselbe Test fehl.
"""
import functools
import json
import os
import re

EN = {
    # Arbeitsbereich
    "Neue Stände zu GoodRev hochladen": "Upload new revisions to GoodRev",
    "GoodRev-Panel anzeigen": "Show GoodRev panel",
    # Verbinden
    "Mit GoodRev verbinden": "Connect to GoodRev",
    "Abbrechen": "Cancel",
    "Lieber einen API-Schlüssel einfügen": "Paste an API key instead",
    "API-Schlüssel": "API key",
    "Verbinden": "Connect",
    "Schlüssel auf goodrev.de erstellen": "Create a key on goodrev.de",
    "Prüfe im Browser, ob dort derselbe Code steht, und klicke auf Erlauben.": "Check that your browser shows the same code, then click Allow.",
    "Seite noch einmal öffnen": "Open page again",
    "Füge zuerst deinen API-Schlüssel ein.": "Paste your API key first.",
    "Verbunden als {name}": "Connected as {name}",
    "Abmelden": "Log out",
    # Projekt
    "Projekt": "Project",
    "Projekt wählen": "Choose project",
    "Du hast noch kein Projekt. Lege zuerst eins auf goodrev.de an.": "You have no project yet. Create one on goodrev.de first.",
    # Dateien und Hochladen
    "1 Datei": "1 file",
    "{count} Dateien": "{count} files",
    "{names} und {count} weitere": "{names} and {count} more",
    "{files} geändert": "{files} changed",
    "Öffne oder speichere eine FreeCAD-Datei.": "Open or save a FreeCAD file.",
    "Keine Änderungen seit dem letzten Hochladen.": "No changes since the last upload.",
    "neu": "new",
    "gesperrt von {name}": "locked by {name}",
    "Was hast du geändert?": "What did you change?",
    "Fertig, Sperre lösen": "Done, unlock",
    "Ohne Haken bleibt die Datei weitere 24 Stunden für dich gesperrt": "Without the tick, the file stays locked for you for another 24 hours",
    "Trotzdem hochladen": "Upload anyway",
    "Speichere zuerst: {names}": "Save first: {names}",
    "Lade hoch": "Uploading",
    "Server speichert": "The server is saving",
    "{name} ist zu groß. Erlaubt sind {size} MB pro Datei.": "{name} is too large. The limit is {size} MB per file.",
    "{name} konnte nicht gelesen werden: {reason}": "{name} could not be read: {reason}",
    "Dieser Stand war schon hochgeladen.": "This revision was already uploaded.",
    "Im Browser ansehen": "View in browser",
    "Fertig.": "Done.",
    "Hochgeladen. Die Vorschau folgt.": "Uploaded. The preview follows.",
    "Hochgeladen, aber ohne Vorschau: {reason}": "Uploaded, but without a preview: {reason}",
    "Im Projekt fehlt noch: {names}": "Still missing in the project: {names}",
    "Fehlende Teile hochladen": "Upload missing parts",
    "Fehlende Teile ergänzt": "Added missing parts",
    "In den Ordner kann nicht geschrieben werden: {reason}": "Cannot write to the folder: {reason}",
    "Unerwarteter Fehler: {reason}": "Unexpected error: {reason}",
    # Holen
    "Nachsehen": "Check for updates",
    "Gibt es im Projekt etwas Neueres?": "Is there anything newer in the project?",
    "Holen": "Get",
    "Alle holen": "Get all",
    "Was ist anders?": "What is different?",
    "{path} fehlt hier": "{path} is missing here",
    "{name}: Du hast {revision} hochgeladen: „{message}“": "{name}: You uploaded {revision}: “{message}”",
    "{name}: {user} hat {revision} hochgeladen: „{message}“": "{name}: {user} uploaded {revision}: “{message}”",
    "{text} Liegt daneben als {beside}.": "{text} Saved next to yours as {beside}.",
    "{text} Deine Datei ist auch anders.": "{text} Your file is different too.",
    "Im Projekt neuer: {files}": "Newer in the project: {files}",
    "Im Projekt gelöscht, hier noch da: {names}": "Deleted in the project, still here: {names}",
    "Lässt sich hier nicht speichern: {names}": "Cannot be saved here: {names}",
    "„{one}“ und „{other}“ wären hier dieselbe Datei. Benenne im Projekt eine davon um.": "“{one}” and “{other}” would be the same file here. Rename one of them in the project.",
    "„{one}“ und „{other}“ wären auf Mac und Windows dieselbe Datei. Benenne im Projekt eine davon um.":
        "“{one}” and “{other}” would be the same file on Mac and Windows. Rename one of them in the project.",
    "{name} ist hier und im Projekt verschieden.": "{name} is different here and in the project.",
    "Beim Ersetzen bleibt deine Fassung als Kopie im Ordner {folder}.": "If you replace it, a copy of your version stays in the folder {folder}.",
    "Daneben ablegen": "Save next to mine",
    "Meine ersetzen": "Replace mine",
    "Nichts geholt. {name} ist nicht mehr für dich gesperrt.": "Nothing changed here. {name} is no longer locked for you.",
    "{name} hast du inzwischen geändert, die Datei bleibt deshalb, wie sie ist. Speichere und hol sie dann noch einmal.":
        "You have changed {name} in the meantime, so the file stays as it is. Save it, then get it again.",
    "{files} geholt.": "Got {files}.",
    "Liegt jetzt daneben als {name}.": "Saved next to yours as {name}.",
    "{name} ist geholt, FreeCAD konnte es aber nicht neu laden. Schließe die Datei ohne Speichern und öffne sie noch einmal. ({reason})":
        "{name} was updated, but FreeCAD could not reload it. Close the file without saving and open it again. ({reason})",
    "Hole aus dem Projekt": "Getting files from the project",
    "Sehe im Projekt nach": "Checking the project",
    "Ganzes Projekt holen": "Get whole project",
    "Holt das Projekt mit allen Ordnern auf diesen Rechner": "Gets the project with all its folders onto this computer",
    "Wohin soll das Projekt?": "Where should the project go?",
    "{files} ({size}) nach „{folder}“ holen?": "Get {files} ({size}) into “{folder}”?",
    "Anders als im Projekt: {files}. Dort bleibt alles, wie es ist.": "Different from the project: {files}. Nothing changes there.",
    "Das Projekt liegt jetzt in „{folder}“.": "The project is now in “{folder}”.",
    "Ordner öffnen": "Open folder",
    "„{path}“ aus dem Projekt würde außerhalb des Ordners landen und wurde nicht geholt.": "“{path}” from the project would end up outside the folder and was skipped.",
    "Die Verbindung ist abgebrochen. An deinen Dateien hat sich nichts geändert.": "The connection was lost. Your files have not changed.",
    "Die Datei kam nicht vollständig an. An deinen Dateien hat sich nichts geändert.": "The file did not arrive completely. Your files have not changed.",
    "In „{folder}“ konnte nicht geschrieben werden: {reason}": "Could not write to “{folder}”: {reason}",
    "Das sind {size}, herunterladen kannst du gerade noch {left}. Hol einzelne Dateien oder versuche es morgen wieder.":
        "That is {size}, and right now you can only download {left} more. Get single files or try again tomorrow.",
    "{name} hat sich gerade geändert und wurde nicht ersetzt. Sieh noch einmal nach.": "{name} has just changed and was not replaced. Check again.",
    "{name} konnte nicht ersetzt werden: {reason}": "{name} could not be replaced: {reason}",
    "Der Ordner konnte nicht gelesen werden: {reason}": "The folder could not be read: {reason}",
    "Der Server ist noch zu alt dafür. Versuche es später noch einmal.": "The server is still too old for this. Try again later.",
    "In diesem Ordner liegt schon ein anderes geholtes Projekt. Wähle einen anderen.": "This folder already holds another project. Choose a different one.",
    # Sperren
    "Ich arbeite daran": "I'm working on it",
    "Sperrt die offene Datei 24 Stunden für andere und holt den neuesten Stand": "Locks the open file for others for 24 hours and gets the latest revision",
    "Doch nicht": "Never mind",
    "Löst deine Sperre, ohne etwas hochzuladen": "Removes your lock without uploading anything",
    "Sperre die Datei": "Locking the file",
    "{name} ist jetzt 24 Stunden für dich gesperrt.": "{name} is now locked for you for 24 hours.",
    "Deine Sperre ist gelöst.": "Your lock is removed.",
    "Zum Sperren braucht das Plugin einmal eine neue Erlaubnis von dir. Jetzt im Browser verbinden?": "To lock files, the plugin needs a new permission from you once. Connect in the browser now?",
    "<b>{user} arbeitet gerade an {name}</b>, gesperrt bis {until}. Hochladen kannst du sie erst danach.": "<b>{user} is working on {name}</b>, locked until {until}. You can upload it after that.",
    "{user} arbeitet gerade an {name}, gesperrt bis {until}.": "{user} is working on {name}, locked until {until}.",
    "Gesperrt: {names}": "Locked: {names}",
    "Auch gesperrt: {names}": "Also locked: {names}",
    "Von dir gesperrt bis {until}": "Locked by you until {until}",
    "heute {time} Uhr": "today at {time}",
    "morgen {time} Uhr": "tomorrow at {time}",
    "am {day}.{month}. {time} Uhr": "{day}/{month} at {time}",
}

# Fertige Texte aus api.py und Stücke aus denen des Servers, die auf der Website anders entstehen
OTHERS = {
    "Verbinde": "Connecting",
    "Server wacht auf, das dauert bis zu einer Minute": "The server is waking up, this takes up to a minute",
    "Server baut Vorschau": "The server is making the preview",
    "Die Server-Adresse muss mit https beginnen.": "The server address must start with https.",
    "Der API-Schlüssel ist ungültig. Kopiere ihn noch einmal vollständig.": "The API key is invalid. Copy it again completely.",
    "Der API-Schlüssel ist ungültig oder wurde gelöscht. Verbinde dich neu.": "The API key is invalid or was deleted. Connect again.",
    "Keine Verbindung zum Server. Prüfe dein Internet. ({reason})": "No connection to the server. Check your internet. ({reason})",
    "Die Datei ist zu groß. Erlaubt sind {size} MB pro Datei.": "The file is too large. The limit is {size} MB per file.",
    "Der Server hat gerade ein Problem. Versuche es in ein paar Minuten noch einmal.": "The server has a problem right now. Try again in a few minutes.",
    "Du hast die Verbindung im Browser abgelehnt.": "You declined the connection in the browser.",
    "Die Anfrage ist abgelaufen. Klicke noch einmal auf „Mit GoodRev verbinden“.": "The request has expired. Click “Connect to GoodRev” again.",
    "{text} Eine weitere Datei ist auch betroffen.": "{text} One more file is affected too.",
    "{text} {count} weitere Dateien sind auch betroffen.": "{text} {count} more files are affected too.",
}
NUMBERS = {"{count}", "{number}", "{size}", "{day}", "{month}"}  # hier passen nur Ziffern

_language = "de"


def use(name):
    """name: wie FreeCAD seine Sprache nennt, zum Beispiel „German“. Wer kein Deutsch eingestellt hat, bekommt Englisch."""
    global _language
    _language = "de" if name.lower().startswith(("german", "deutsch", "de_", "de-")) or name.lower() == "de" else "en"


def is_english():
    return _language == "en"


def _fill(text, values):
    return re.sub(r"\{(\w+)\}", lambda hole: str(values.get(hole[1], hole[0])), text)


def t(text, /, **values):
    return _fill(EN.get(text, text) if is_english() else text, values)


@functools.lru_cache(maxsize=None)
def _table():
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "server_en.json"), encoding="utf-8") as file:
        texts = {**json.load(file), **OTHERS, **{key: EN[key] for key in EN if key.endswith("Uhr")}}
    texts.update({"Stand {number}": "Revision {number}", "Entwurf {number}": "Draft {number}"})
    patterns = []
    for german in [*OTHERS, *(key for key in texts if key not in OTHERS)]:  # die eigenen zuerst
        if "{" in german:
            parts = re.split(r"(\{\w+\})", german)
            pattern = "".join(r"(\d+)" if part in NUMBERS else "(.*?)" if part.startswith("{") else re.escape(part) for part in parts)
            patterns.append((re.compile(pattern, re.DOTALL), re.findall(r"\{(\w+)\}", german), texts[german]))
    return texts, patterns


def translate(text):
    """Für fertige Texte aus api.py und vom Server. Unbekanntes bleibt, wie es ist."""
    text = str(text)
    if not is_english():
        return text
    texts, patterns = _table()
    if text in texts:
        return texts[text]
    for pattern, names, translated in patterns:
        match = pattern.fullmatch(text)
        if match:
            return _fill(translated, {name: translate(value) for name, value in zip(names, match.groups())})
    return text
