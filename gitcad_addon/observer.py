"""Meldet dem Panel, wenn in FreeCAD etwas gespeichert, geöffnet oder gewechselt wird."""


class DocumentObserver:
    def __init__(self, on_saved, on_switched):
        self.on_saved = on_saved
        self.on_switched = on_switched

    def slotFinishSaveDocument(self, document, path):
        self.on_saved(path)

    def slotActivateDocument(self, document):
        self.on_switched()

    def slotFinishOpenDocument(self):
        self.on_switched()

    def slotDeletedDocument(self, document):
        self.on_switched()
