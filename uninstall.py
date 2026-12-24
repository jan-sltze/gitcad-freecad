# Der Addon-Manager führt diese Datei vor dem Entfernen aus. Löscht die Einstellungen samt API-Schlüssel.
# Ohne Funktionen: Er startet sie mit exec(), Importe wären in Funktionen nicht sichtbar.
import FreeCAD

FreeCAD.ParamGet("User parameter:BaseApp/Preferences/Mod").RemGroup("GitCAD")
FreeCAD.saveParameter()
