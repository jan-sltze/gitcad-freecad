"""Fingerabdruck einer .FCStd-Datei, der sich nur bei echten Änderungen ändert.

Eine .FCStd ist ein Zip. FreeCAD schreibt bei jedem Speichern einen neuen Zeitstempel hinein
und berechnet Flächen, Vorschaubild und Kamera teils neu, obwohl niemand etwas geändert hat.
Verglichen wird deshalb der Bauplan (Document.xml) ohne diese Teile.

Nicht erkannt werden reine Farbänderungen und Ein- oder Ausblenden. Farben stehen in GuiDocument.xml, das sich ständig ändert.
"""
import hashlib
import io
import xml.etree.ElementTree as ET
import zipfile

# Eigenschaften des Dokuments, die nichts über das Modell sagen
IGNORED_DOCUMENT_PROPERTIES = {
    "LastModifiedDate", "LastModifiedBy", "FileName", "Label", "TransientDir", "Tip", "TipName",
}
# Ein- und Ausblenden ist keine Änderung am Modell. AttacherEngine setzt FreeCAD beim Öffnen selbst.
IGNORED_PROPERTIES = {"Visibility", "AttacherEngine"}
# Diese Objekte haben keinen Bauplan (zum Beispiel STEP-Importe). Bei ihnen zählt die Form selbst.
PLAIN_SHAPES = {"Part::Feature", "Part::FeatureExt"}


def hash_bytes(data):
    """Erwartet den Inhalt der Datei, gibt einen Hex-Text zurück."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return _hash_document(archive)
    except (zipfile.BadZipFile, KeyError, ET.ParseError):
        return hashlib.sha256(data).hexdigest()  # unbekannter Aufbau: lieber einmal zu viel melden


def hash_file(path):
    with open(path, "rb") as file:
        return hash_bytes(file.read())


def _hash_document(archive):
    root = ET.fromstring(archive.read("Document.xml"))
    digest = hashlib.sha256()

    def add(*parts):
        for part in parts:
            digest.update(str(part).encode("utf-8", "surrogatepass") + b"\0")

    document_properties = root.find("Properties")
    if document_properties is not None:
        for prop in _properties(document_properties):
            if prop.get("name") not in IGNORED_DOCUMENT_PROPERTIES:
                add("doc", prop.get("name"))
                _add_content(prop, add, archive)

    types = {obj.get("name"): obj.get("type") for obj in root.iterfind("Objects/Object")}
    for name in sorted(types):
        add("object", name, types[name])

    for obj in sorted(root.iterfind("ObjectData/Object"), key=lambda o: o.get("name", "")):
        name = obj.get("name")
        add("data", name)
        for container in obj.iterfind("Properties"):
            for prop in _properties(container):
                if prop.get("name") in IGNORED_PROPERTIES:
                    continue
                is_shape = "Shape" in prop.get("type", "")
                if is_shape and types.get(name) not in PLAIN_SHAPES:
                    continue  # berechnet FreeCAD aus dem Bauplan
                add("property", prop.get("name"), prop.get("type"))
                _add_content(prop, add, archive)
    return digest.hexdigest()


def _properties(container):
    return sorted(container.iterfind("Property"), key=lambda p: p.get("name", ""))


def _add_content(prop, add, archive):
    for element in prop.iter():
        if element is prop:
            continue
        # Bei Formen stehen hier interne Zähler, wichtig ist nur die Datei dahinter
        is_shape = element.tag == "Part"
        if not is_shape:
            add(element.tag, *(f"{key}={value}" for key, value in sorted(element.attrib.items()) if key != "file"))
            add((element.text or "").strip())
        file = element.get("file")
        if file:
            try:
                add(hashlib.sha256(archive.read(file)).hexdigest())
            except KeyError:
                add("fehlt")
