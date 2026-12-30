"""Arbeit im Hintergrund, damit FreeCAD nie einfriert."""
import threading
import traceback

from PySide import QtCore

from .api import ApiError
from .texts import t


class Task(QtCore.QObject):
    """Führt function(report, *args) in einem Thread aus.

    report(text, prozent) meldet den Stand, prozent=None heißt „dauert, Ende unbekannt“.
    Alle Rückmeldungen laufen über ein Signal zu diesem Objekt. Es gehört zum Haupt-Thread,
    und nur dort darf die Oberfläche verändert werden.
    """

    _event = QtCore.Signal(object, object)

    def __init__(self, parent, function, args, on_progress, on_done, on_failed):
        super().__init__(parent)
        self._callbacks = {"progress": on_progress, "done": on_done, "failed": on_failed}
        self._event.connect(self._deliver, QtCore.Qt.QueuedConnection)
        # daemon: Ein laufender Upload hält FreeCAD beim Beenden nicht auf
        self._thread = threading.Thread(target=self._run, args=(function, args), daemon=True)

    def start(self):
        self._thread.start()

    @QtCore.Slot(object, object)
    def _deliver(self, kind, values):
        self._callbacks[kind](*values)
        if kind != "progress":
            self.deleteLater()

    def _run(self, function, args):
        try:
            try:
                result = function(lambda text, percent: self._event.emit("progress", (text, percent)), *args)
            except ApiError as error:
                self._event.emit("failed", (error,))
            except Exception as error:  # noqa: BLE001 - sonst bliebe das Panel für immer auf „Lade hoch“ stehen
                traceback.print_exc()
                self._event.emit("failed", (ApiError(t("Unerwarteter Fehler: {reason}", reason=error)),))
            else:
                self._event.emit("done", (result,))
        except RuntimeError:
            pass  # FreeCAD wurde inzwischen beendet, das Panel gibt es nicht mehr
