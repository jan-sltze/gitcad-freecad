"""Merkzettel pro Projektordner: .gitcad/state.json

{
  "version": 1,
  "project": 12,                  zuletzt gewähltes Projekt
  "branch": "main",
  "seen": ["Teil.FCStd"],         in diesem Ordner gespeicherte Dateien
  "pushed": { "12/main": { "Teil.FCStd": "<Fingerabdruck>" } },
  "bases": { "12/main": { "Teil.FCStd": 34 } }     Stand, aus dem die Datei zuletzt kam
  "paths": { "12/main": { "Teil.FCStd": "CAD/Teil.FCStd" } },   wo die Datei im Projekt liegt
  "aside": ["Teil (Stand 7).FCStd"],   zum Vergleichen danebengelegt, wird nie hochgeladen
  "checkout": {"project": 12, "files": [...]}   nur im obersten Ordner eines geholten Projekts
}
"""
import json
import os

FOLDER = ".gitcad"


class State:
    def __init__(self, folder):
        self.folder = folder
        self.path = os.path.join(folder, FOLDER, "state.json")
        self.data = {"version": 1, "project": None, "branch": "main", "seen": [], "pushed": {}, "bases": {}, "paths": {}, "aside": []}
        try:
            with open(self.path, encoding="utf-8") as file:
                loaded = json.load(file)
            if isinstance(loaded, dict):
                self.data.update(loaded)
        except (OSError, ValueError):
            pass  # noch kein Merkzettel oder kaputt: von vorne anfangen

    def save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        temporary = self.path + ".tmp"
        with open(temporary, "w", encoding="utf-8") as file:
            json.dump(self.data, file, indent=2, ensure_ascii=False)
        os.replace(temporary, self.path)  # nie eine halbe Datei hinterlassen

    def select(self, project, branch):
        if (self.data["project"], self.data["branch"]) != (project, branch):
            self.data.update(project=project, branch=branch)
            self.save()

    def add_seen(self, name):
        if name not in self.data["seen"]:
            self.data["seen"].append(name)
            self.save()

    def pushed(self, project, branch):
        return self.data["pushed"].get(f"{project}/{branch}", {})

    def bases(self, project, branch):
        return self.data["bases"].get(f"{project}/{branch}", {})

    def paths(self, project, branch):
        return self.data["paths"].get(f"{project}/{branch}", {})

    def know(self, project, branch, name, fingerprint, revision, path):
        """Diese Datei liegt hier genau so wie in diesem Stand. Gespeichert wird danach mit save()."""
        for kind, value in (("pushed", fingerprint), ("bases", revision), ("paths", path)):
            self.data[kind].setdefault(f"{project}/{branch}", {})[name] = value

    def mark_pushed(self, project, branch, hashes, revision):
        self.data["pushed"].setdefault(f"{project}/{branch}", {}).update(hashes)
        self.data["bases"].setdefault(f"{project}/{branch}", {}).update({name: revision for name in hashes})
        self.save()
