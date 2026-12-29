"""Das Panel am Rand von FreeCAD: anmelden, Projekt wählen, hochladen."""
import html
import os
import threading

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtCore, QtGui, QtWidgets

from . import content_hash
from .api import DEFAULT_SERVER, MAX_FILE_MB, Api, ApiError, connect, start_connection, wait_for_permission, wait_for_preview
from .background import Task
from .observer import DocumentObserver
from .state import State

SETTINGS_URL = "https://goodrev.de/settings"

_panel = None


def show():
    """Öffnet das Panel. Es gibt immer nur eins."""
    global _panel
    if _panel is None:
        _panel = Panel()
        Gui.getMainWindow().addDockWidget(QtCore.Qt.RightDockWidgetArea, _panel)
    _panel.show()
    _panel.raise_()
    return _panel


def _preferences():
    return App.ParamGet("User parameter:BaseApp/Preferences/Mod/GitCAD")


def _count(number):
    return "1 Datei" if number == 1 else f"{number} Dateien"


# --- Läuft im Hintergrund-Thread: hier weder FreeCAD noch das Panel anfassen ---

def _push(report, api, project, branch, message, sources, bases, overwrite, seen_revision):
    """sources: Name im Projekt -> Datei auf diesem Rechner"""
    report("Verbinde", None)
    api.wake_up(lambda: report("Server wacht auf, das dauert bis zu einer Minute", None))

    files, hashes = [], {}
    for name, path in sources.items():
        try:
            if os.path.getsize(path) > MAX_FILE_MB * 1024 * 1024:
                raise ApiError(f"{name} ist zu groß. Erlaubt sind {MAX_FILE_MB} MB pro Datei.")
            with open(path, "rb") as file:
                content = file.read()
        except OSError as error:
            raise ApiError(f"{name} konnte nicht gelesen werden: {error.strerror}") from None
        files.append((name, content))
        hashes[name] = content_hash.hash_bytes(content)

    report("Lade hoch", 0)
    result = api.push(project, branch, message, files,
                      lambda percent: report("Lade hoch" if percent < 100 else "Server speichert", percent if percent < 100 else None),
                      bases, overwrite, seen_revision)
    result["hashes"] = hashes
    result["missing"], result["found"] = _missing_parts(result.get("missing_references") or [], sources)
    return result


def _missing_parts(references, sources):
    """Teile, die den hochgeladenen Baugruppen im Projekt fehlen: (alle Namen, davon hier gefunden als sources)"""
    local = {os.path.basename(path): path for path in sources.values()}
    missing, found = [], {}
    for part in references:
        if part["name"] not in missing:
            missing.append(part["name"])
        assembly = local.get(part["file"].rsplit("/", 1)[-1])
        if assembly and not part["reference"].startswith("/"):
            path = os.path.normpath(os.path.join(os.path.dirname(assembly), part["reference"]))
            if os.path.isfile(path):
                found[part["expected"] or part["name"]] = path
    return missing, found


def _locks(report, api, project, branch):
    """Dateiname -> wer ihn gesperrt hat. Die Ordner im Projekt kennt FreeCAD nicht."""
    return {
        file["path"].rsplit("/", 1)[-1]: file["lock"]["user_name"]
        for file in api.files(project, branch)["files"] if file["lock"] and not file["lock"]["is_mine"]
    }


def _changed_files(report, folder, names, pushed, cache):
    """Liste aus (Name, neu?) für alles, was sich seit dem letzten Hochladen geändert hat."""
    changed = []
    for name in names:
        path = os.path.join(folder, name)
        try:
            info = os.stat(path)
            key = (path, info.st_mtime_ns, info.st_size)
            if key not in cache:
                cache[key] = content_hash.hash_file(path)
        except OSError:
            continue  # gelöscht oder umbenannt
        if cache[key] != pushed.get(name):
            changed.append((name, name not in pushed))
    return changed


class Panel(QtWidgets.QDockWidget):
    def __init__(self):
        super().__init__("GoodRev", Gui.getMainWindow())
        self.setObjectName("GitCADPanel")
        self.api = None
        self.user = None
        self.waiting = None  # threading.Event, solange auf „Erlauben“ im Browser gewartet wird
        self.tasks = {}
        self.hash_cache = {}
        self.folder = None
        self.changed = []
        self.locks = {}
        self.refused = None  # abgelehnter Upload, den „Trotzdem hochladen“ wiederholt
        self.offer = None  # fehlende Teile einer Baugruppe, die auf diesem Rechner liegen

        self._build()
        self.observer = DocumentObserver(self._on_saved, self._schedule_refresh)
        App.addDocumentObserver(self.observer)
        self.refresh_timer = QtCore.QTimer(self, singleShot=True, interval=200)
        self.refresh_timer.timeout.connect(self._refresh_files)

        self._show_login()
        token = _preferences().GetString("Token", "")
        if token:
            self.token_input.setText(token)
            self._login()

    # --- Aufbau ---

    def _build(self):
        # Im Browser verbinden
        self.login_page = QtWidgets.QWidget()
        page = QtWidgets.QVBoxLayout(self.login_page)
        page.setContentsMargins(0, 0, 0, 0)
        self.browser_button = QtWidgets.QPushButton("Mit GoodRev verbinden")
        self.browser_button.clicked.connect(self._connect_in_browser)
        page.addWidget(self.browser_button)
        self.code_label = QtWidgets.QLabel()
        self.code_label.setAlignment(QtCore.Qt.AlignCenter)
        font = self.code_label.font()
        font.setPointSizeF(font.pointSizeF() * 1.8)
        font.setBold(True)
        self.code_label.setFont(font)
        self.code_label.hide()
        page.addWidget(self.code_label)
        self.cancel_button = QtWidgets.QPushButton("Abbrechen")
        self.cancel_button.clicked.connect(self._cancel_browser)
        self.cancel_button.hide()
        page.addWidget(self.cancel_button)
        self.key_link = self._link('<a href="#">Lieber einen API-Schlüssel einfügen</a>')
        self.key_link.setOpenExternalLinks(False)
        self.key_link.linkActivated.connect(lambda _: self._show_key_page())
        page.addWidget(self.key_link)

        # Zweiter Weg: Schlüssel von Hand eingeben
        self.key_page = QtWidgets.QWidget()
        page.addWidget(self.key_page)
        layout = QtWidgets.QVBoxLayout(self.key_page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QtWidgets.QLabel("API-Schlüssel"))
        self.token_input = QtWidgets.QLineEdit()
        self.token_input.setEchoMode(QtWidgets.QLineEdit.Password)
        self.token_input.returnPressed.connect(self._login)
        layout.addWidget(self.token_input)
        self.login_button = QtWidgets.QPushButton("Verbinden")
        self.login_button.clicked.connect(self._login)
        layout.addWidget(self.login_button)
        layout.addWidget(self._link(f'<a href="{SETTINGS_URL}">Schlüssel auf goodrev.de erstellen</a>'))

        # Hochladen
        self.push_page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(self.push_page)
        layout.setContentsMargins(0, 0, 0, 0)
        row = QtWidgets.QHBoxLayout()
        self.user_label = QtWidgets.QLabel()
        self.user_label.setTextFormat(QtCore.Qt.PlainText)
        row.addWidget(self.user_label, 1)
        self.logout_button = QtWidgets.QPushButton("Abmelden")
        self.logout_button.clicked.connect(self._logout)
        row.addWidget(self.logout_button)
        layout.addLayout(row)
        layout.addWidget(QtWidgets.QLabel("Projekt"))
        self.project_box = QtWidgets.QComboBox()
        self.project_box.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.project_box.activated.connect(lambda _: self._on_project_chosen())
        layout.addWidget(self.project_box)
        self.branch_label = QtWidgets.QLabel("Branch")
        layout.addWidget(self.branch_label)
        self.branch_box = QtWidgets.QComboBox()
        self.branch_box.activated.connect(lambda _: self._on_branch_chosen())
        layout.addWidget(self.branch_box)
        self.files_label = QtWidgets.QLabel()
        self.files_label.setWordWrap(True)
        layout.addWidget(self.files_label)
        self.file_list = QtWidgets.QListWidget()
        self.file_list.itemChanged.connect(lambda _: self._update_button())
        policy = self.file_list.sizePolicy()
        policy.setRetainSizeWhenHidden(True)  # sonst rutscht ohne Änderungen alles auseinander
        self.file_list.setSizePolicy(policy)
        layout.addWidget(self.file_list, 1)
        self.message_input = QtWidgets.QLineEdit()
        self.message_input.setPlaceholderText("Was hast du geändert?")
        self.message_input.setMaxLength(255)
        self.message_input.textChanged.connect(lambda _: self._update_button())
        self.message_input.returnPressed.connect(self._start_push)
        layout.addWidget(self.message_input)
        self.push_button = QtWidgets.QPushButton("Commit && Push")
        self.push_button.clicked.connect(self._start_push)
        layout.addWidget(self.push_button)

        # Rückmeldung, auf beiden Seiten gleich
        self.progress_bar = QtWidgets.QProgressBar()
        self.progress_bar.setTextVisible(False)
        self.status_label = self._link("")

        self.force_button = QtWidgets.QPushButton("Trotzdem hochladen")
        self.force_button.clicked.connect(self._push_anyway)
        self.force_button.hide()

        self.parts_label = QtWidgets.QLabel()
        self.parts_label.setTextFormat(QtCore.Qt.PlainText)
        self.parts_label.setWordWrap(True)
        self.parts_label.hide()
        self.parts_button = QtWidgets.QPushButton("Fehlende Teile hochladen")
        self.parts_button.clicked.connect(self._push_parts)
        self.parts_button.hide()

        content = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(content)
        layout.addWidget(self.login_page)
        layout.addWidget(self.push_page, 1)
        layout.addWidget(self.progress_bar)
        layout.addWidget(self.status_label)
        layout.addWidget(self.force_button)
        layout.addWidget(self.parts_label)
        layout.addWidget(self.parts_button)
        self.spacer = QtWidgets.QWidget()
        self.spacer.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Expanding)
        layout.addWidget(self.spacer)
        self.setWidget(content)

    @staticmethod
    def _link(text):
        label = QtWidgets.QLabel(text)
        label.setWordWrap(True)
        label.setTextFormat(QtCore.Qt.RichText)
        label.setTextInteractionFlags(QtCore.Qt.TextBrowserInteraction)
        label.setOpenExternalLinks(True)
        return label

    # --- Rückmeldung ---

    def _set_status(self, text, link=None, link_text="Im Browser ansehen"):
        text = html.escape(text)
        if link:
            text += f' <a href="{html.escape(link, quote=True)}">{link_text}</a>'
        self.status_label.setText(text)
        self.progress_bar.hide()

    def _set_progress(self, text, percent):
        self._set_status(f"{text}…" if percent is None else f"{text}… {percent} %")
        self.progress_bar.setRange(0, 0 if percent is None else 100)
        self.progress_bar.setValue(percent or 0)
        self.progress_bar.show()

    # --- Hintergrund ---

    def _run(self, kind, function, args, on_done, on_failed=None, show_progress=False):
        """Pro Art zählt nur die neueste Aufgabe. Antworten von älteren werden ignoriert."""
        def is_current():
            return self.tasks.get(kind) is task

        def progress(text, percent):
            if show_progress and is_current():
                self._set_progress(text, percent)

        def finish(callback):
            def wrapper(*values):
                if is_current():
                    del self.tasks[kind]
                    callback(*values)
            return wrapper

        task = Task(self, function, args, progress, finish(on_done),
                    finish(on_failed or (lambda error: self._set_status(str(error)))))
        self.tasks[kind] = task
        task.start()

    # --- Anmelden ---

    def _show_login(self):
        self.push_page.hide()
        self.login_page.show()
        self.spacer.show()
        self._stop_waiting()
        self.key_page.hide()
        self._set_login_enabled(True)
        self.progress_bar.hide()

    def _set_login_enabled(self, enabled):
        for widget in (self.token_input, self.login_button, self.browser_button):
            widget.setEnabled(enabled)
        self.key_link.setVisible(enabled and self.key_page.isHidden())

    def _show_key_page(self):
        self.key_page.show()
        self.key_link.hide()
        self.token_input.setFocus()

    # Im Browser erlauben: anfragen, Seite öffnen, warten, dann mit dem neuen Schlüssel anmelden

    def _connect_in_browser(self):
        try:
            api = Api("", _preferences().GetString("Server", "") or DEFAULT_SERVER)
        except ApiError as error:
            self._set_status(str(error))
            return
        self._set_login_enabled(False)

        def failed(error):
            self._show_login()
            self._set_status(str(error))

        def asked(request):
            self.key_page.hide()
            self.browser_button.hide()
            self.code_label.setText(request["code"])
            self.code_label.show()
            self.cancel_button.show()
            QtGui.QDesktopServices.openUrl(QtCore.QUrl(request["url"]))
            self._set_status("Prüfe im Browser, ob dort derselbe Code steht, und klicke auf Erlauben.", request["url"], "Seite noch einmal öffnen")
            self.waiting = threading.Event()
            self._run("login", wait_for_permission, (api, request, self.waiting), allowed, failed)

        def allowed(token):
            self._stop_waiting()
            self.token_input.setText(token)
            self._login()

        self._run("login", start_connection, (api, "FreeCAD"), asked, failed, show_progress=True)

    def _stop_waiting(self):
        if self.waiting:
            self.waiting.set()
            self.waiting = None
        self.code_label.hide()
        self.cancel_button.hide()
        self.browser_button.show()

    def _cancel_browser(self):
        self.tasks.pop("login", None)
        self._show_login()
        self._set_status("")

    def _login(self):
        token = self.token_input.text().strip()
        if not token:
            self._set_status("Füge zuerst deinen API-Schlüssel ein.")
            return
        try:
            api = Api(token, _preferences().GetString("Server", "") or DEFAULT_SERVER)
        except ApiError as error:
            self._set_status(str(error))
            return
        self._set_login_enabled(False)

        def done(result):
            self.api = api
            self.user, projects = result
            _preferences().SetString("Token", token)
            self._show_push(projects)

        def failed(error):
            if error.status == 401:
                _preferences().RemString("Token")
            self._show_login()
            if error.status != 401:
                self._show_key_page()  # der Schlüssel stimmt vielleicht, also gleich noch einmal probieren können
            self._set_status(str(error))

        self._run("login", connect, (api,), done, failed, show_progress=True)

    def _logout(self):
        _preferences().RemString("Token")
        self.tasks.clear()
        self.api = None
        self.offer = None
        self._refuse(None)
        self.token_input.clear()
        self._show_login()
        self._set_status("")

    # --- Projekt und Branch ---

    def _show_push(self, projects):
        self.login_page.hide()
        self.spacer.hide()
        self.push_page.show()
        self.user_label.setText(f"Verbunden als {self.user['name']}")
        self._set_status("" if projects else "Du hast noch kein Projekt. Lege zuerst eins auf goodrev.de an.")
        self.project_box.clear()
        for project in projects:
            self.project_box.addItem(project["name"], project["id"])
        self.project_box.setCurrentIndex(-1)
        self.project_box.setPlaceholderText("Projekt wählen")
        self._set_branches([])
        self.folder = None  # Auswahl für den Ordner neu laden
        self._refresh_files()

    def _project(self):
        return self.project_box.currentData()

    def _branch(self):
        return self.branch_box.currentText() or "main"

    def _set_branches(self, names, selected="main"):
        self.branch_box.clear()
        self.branch_box.addItems(names)
        self.branch_box.setCurrentIndex(max(0, self.branch_box.findText(selected)) if names else -1)
        # Die meisten haben nur main, dann gibt es nichts zu wählen
        self.branch_box.setVisible(len(names) > 1)
        self.branch_label.setVisible(len(names) > 1)

    def _load_branches(self, selected):
        self._set_branches([])

        def done(names):
            self._set_branches(names, selected)
            self._save_selection()
            self._refresh_files()

        self._run("branches", lambda report, api, project: api.branches(project), (self.api, self._project()), done)

    def _on_project_chosen(self):
        self._load_branches("main")
        self._update_button()

    def _on_branch_chosen(self):
        self._save_selection()
        self._refresh_files()

    def _save_selection(self):
        if self.folder and self._project() is not None:
            self._write_state(lambda state: state.select(self._project(), self._branch()))

    def _write_state(self, change, folder=None):
        try:
            change(State(folder or self.folder))
        except OSError as error:
            self._set_status(f"In den Ordner kann nicht geschrieben werden: {error.strerror}")

    # --- Geänderte Dateien ---

    @staticmethod
    def _open_documents():
        """Gespeicherte FreeCAD-Dateien, die gerade offen sind: Pfad -> Dokument"""
        return {
            os.path.abspath(document.FileName): document
            for document in App.listDocuments().values()
            if document.FileName.lower().endswith(".fcstd")
        }

    def _on_saved(self, path):
        folder, name = os.path.split(os.path.abspath(path))
        if self.api and name.lower().endswith(".fcstd"):
            self._write_state(lambda state: state.add_seen(name), folder)
        self._schedule_refresh()

    def _schedule_refresh(self):
        # Kurz warten: Beim Öffnen einer Baugruppe meldet FreeCAD jede Datei einzeln
        self.refresh_timer.start()

    def _refresh_files(self):
        if not self.api:
            return
        active = App.ActiveDocument
        path = os.path.abspath(active.FileName) if active and active.FileName else ""
        folder = os.path.dirname(path) if path.lower().endswith(".fcstd") else None
        if folder is None:
            self.folder = None
            self._show_files([])
            return

        state = State(folder)
        if folder != self.folder:
            self.folder = folder
            index = self.project_box.findData(state.data["project"])
            if index >= 0 and "push" not in self.tasks:
                self.project_box.setCurrentIndex(index)
                self._load_branches(state.data["branch"])  # lädt danach die Dateien
                return

        names = {os.path.basename(p) for p in self._open_documents() if os.path.dirname(p) == folder}
        pushed = state.pushed(self._project(), self._branch())
        names.update(state.data["seen"], pushed)
        self._run("files", _changed_files, (folder, sorted(names), pushed, self.hash_cache), self._show_files)
        self._load_locks()

    def _load_locks(self):
        """Wer sperrt gerade was? Nur ein Hinweis, darum ohne Meldung, wenn der Server nicht antwortet."""
        if self._project() is None:
            self._show_locks({})
            return
        self._run("locks", _locks, (self.api, self._project(), self._branch()), self._show_locks, lambda error: self._show_locks({}))

    def _show_locks(self, locks):
        if locks != self.locks:
            self.locks = locks
            self._show_files(self.changed)

    def _show_files(self, changed):
        unchecked = {
            self.file_list.item(i).data(QtCore.Qt.UserRole)
            for i in range(self.file_list.count())
            if self.file_list.item(i).checkState() != QtCore.Qt.Checked
        }
        self.changed = changed
        self.file_list.blockSignals(True)
        self.file_list.clear()
        for name, is_new in changed:
            hint = f" (gesperrt von {self.locks[name]})" if name in self.locks else " (neu)" if is_new else ""
            item = QtWidgets.QListWidgetItem(name + hint)
            item.setData(QtCore.Qt.UserRole, name)
            item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
            item.setCheckState(QtCore.Qt.Unchecked if name in unchecked else QtCore.Qt.Checked)
            self.file_list.addItem(item)
        self.file_list.blockSignals(False)
        self.file_list.setVisible(bool(changed))
        if self.folder is None:
            self.files_label.setText("Öffne oder speichere eine FreeCAD-Datei.")
        elif changed:
            self.files_label.setText(f"{_count(len(changed))} geändert")
        else:
            self.files_label.setText("Keine Änderungen seit dem letzten Hochladen.")
        self._update_button()

    def _selected_files(self):
        items = (self.file_list.item(i) for i in range(self.file_list.count()))
        return [item.data(QtCore.Qt.UserRole) for item in items if item.checkState() == QtCore.Qt.Checked]

    # --- Hochladen ---

    def _can_push(self):
        return bool(
            self.api and self.folder and "push" not in self.tasks and self._project() is not None
            and self._selected_files() and self.message_input.text().strip()
        )

    def _update_button(self):
        is_pushing = "push" in self.tasks
        self.push_button.setEnabled(self._can_push())
        for widget in (self.project_box, self.branch_box, self.file_list, self.message_input, self.logout_button):
            widget.setEnabled(not is_pushing)
        self.force_button.setVisible(bool(self.refused) and self.refused["target"] == self._target())
        self.force_button.setEnabled(not is_pushing)
        offer = self.offer if self.offer and self.offer["target"] == self._target() else None
        self.parts_label.setVisible(bool(offer))
        if offer:
            self.parts_label.setText(f"Im Projekt fehlt noch: {', '.join(offer['missing'])}")
        self.parts_button.setVisible(bool(offer and offer["sources"]))
        self.parts_button.setEnabled(not is_pushing)

    def _target(self):
        return self.folder, self._project(), self._branch()

    def _refuse(self, refused):
        self.refused = refused
        self._update_button()

    def _unsaved(self, sources):
        documents = self._open_documents()
        result = []
        for name, path in sources.items():
            document = documents.get(path)
            gui_document = document and Gui.getDocument(document.Name)
            if gui_document and gui_document.Modified:
                result.append(name)
        return result

    def _start_push(self):
        if self._can_push():
            self._push({name: os.path.join(self.folder, name) for name in self._selected_files()}, self.message_input.text().strip())

    def _push_anyway(self):
        """Der Nutzer hat gelesen, wessen Änderung er ersetzt. Gilt nur für genau diese Dateien."""
        refused = self.refused
        if refused and refused["target"] == self._target() and "push" not in self.tasks:
            # Wer die Beschreibung inzwischen geändert hat, meint die neue
            self._push(refused["sources"], self.message_input.text().strip() or refused["message"], refused["paths"], refused["revision"])

    def _push_parts(self):
        offer = self.offer
        if offer and offer["target"] == self._target() and "push" not in self.tasks:
            self._push(offer["sources"], "Fehlende Teile ergänzt")

    def _push(self, sources, message, overwrite=(), seen_revision=None):
        unsaved = self._unsaved(sources)
        if unsaved:
            self._set_status(f"Speichere zuerst: {', '.join(unsaved)}")
            return
        target = folder, project, branch = self._target()
        bases = State(folder).bases(project, branch)

        def done(result):
            # Teile einer Baugruppe liegen oft in anderen Ordnern, jeder hat seinen eigenen Merkzettel
            hashes = {}
            for name, path in sources.items():
                part_folder, part = os.path.split(path)
                hashes.setdefault(part_folder, {})[part] = result["hashes"][name]
            for part_folder, values in hashes.items():
                self._write_state(lambda state: state.mark_pushed(project, branch, values, result["revisionId"]), part_folder)
            self.offer = {"target": target, "missing": result["missing"], "sources": result["found"]} if result["missing"] else None
            if self.message_input.text().strip() == message:
                self.message_input.clear()
            self._update_button()
            if result.get("unchanged"):
                self._set_status("Dieser Stand war schon hochgeladen.", result["url"])
            else:
                self._watch_preview(project, result["revisionId"], result["url"])
            self._refresh_files()

        def failed(error):
            if error.status == 401:
                _preferences().RemString("Token")
                self.api = None
                self._show_login()
            self._set_status(str(error), error.data.get("url"))
            if error.conflicts:
                self._refuse({"target": target, "sources": sources, "message": message, "revision": error.data.get("revision_id"),
                              "paths": [conflict["path"] for conflict in error.conflicts]})
            else:
                self._update_button()
                if self.api:
                    self._load_locks()  # vielleicht hat gerade jemand gesperrt

        self.tasks.pop("preview", None)  # die Vorschau vom letzten Mal interessiert nicht mehr
        self.refused = self.offer = None
        self._run("push", _push, (self.api, project, branch, message, sources, bases, overwrite, seen_revision), done, failed, show_progress=True)
        self._update_button()

    def _watch_preview(self, project, revision, url):
        """Der Stand ist schon sicher auf dem Server. Weiterarbeiten geht währenddessen."""
        def done(preview):
            if preview == "done":
                self._set_status("Fertig.", url)
            elif preview == "pending":
                self._set_status("Hochgeladen. Die Vorschau folgt.", url)
            else:
                self._set_status(f"Hochgeladen, aber ohne Vorschau: {preview}", url)

        self._run("preview", wait_for_preview, (self.api, project, revision), done, show_progress=True)
