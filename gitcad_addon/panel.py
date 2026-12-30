"""Das Panel am Rand von FreeCAD: anmelden, Projekt wählen, hochladen, Neueres holen."""
import html
import os
import threading

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtCore, QtGui, QtWidgets

from . import content_hash, fetch, locks
from .api import DEFAULT_SERVER, MAX_FILE_MB, ApiError, connect, start_connection, wait_for_permission, wait_for_preview
from .background import Task
from .observer import DocumentObserver
from .state import State
from .texts import t, translate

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
    return t("1 Datei") if number == 1 else t("{count} Dateien", count=number)


def _names(paths):
    """Die ersten drei, sonst wird das Panel zu lang"""
    names = ", ".join(path.rsplit("/", 1)[-1] for path in paths[:3])
    return t("{names} und {count} weitere", names=names, count=len(paths) - 3) if len(paths) > 3 else names


# --- Läuft im Hintergrund-Thread: hier weder FreeCAD noch das Panel anfassen ---

def _push(report, api, project, branch, message, sources, bases, overwrite, seen_revision, release_locks):
    """sources: Name im Projekt -> Datei auf diesem Rechner"""
    report("Verbinde", None)
    api.wake_up(lambda: report("Server wacht auf, das dauert bis zu einer Minute", None))

    files, hashes = [], {}
    for name, path in sources.items():
        label = os.path.basename(path)
        try:
            if os.path.getsize(path) > MAX_FILE_MB * 1024 * 1024:
                raise ApiError(t("{name} ist zu groß. Erlaubt sind {size} MB pro Datei.", name=label, size=MAX_FILE_MB))
            with open(path, "rb") as file:
                content = file.read()
        except OSError as error:
            raise ApiError(t("{name} konnte nicht gelesen werden: {reason}", name=label, reason=error.strerror)) from None
        files.append((name, content))
        hashes[name] = content_hash.hash_bytes(content)

    report(t("Lade hoch"), 0)
    result = api.push(project, branch, message, files,
                      lambda percent: report(t("Lade hoch") if percent < 100 else t("Server speichert"), percent if percent < 100 else None),
                      bases, overwrite, seen_revision, release_locks)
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


def _look(report, api, listing, folder, project, branch, names, cache, opened):
    """Vergleicht mit dem Projekt. listing ist die Liste vom letzten Mal, None fragt den Server."""
    if not listing:
        try:
            listing = api.files(project, branch)
        except ApiError as error:
            if error.status:
                raise
            api.wake_up(lambda: None)  # schläft er nur, kommt der Hinweis eben etwas später
            listing = api.files(project, branch)
    return listing, fetch.look(report, listing, folder, project, branch, names, cache, opened=opened)


def _take(report, api, folder, project, branch, name, path, cache):
    """„Ich arbeite daran“: erst sperren, dann nachsehen. Andersherum lädt vielleicht jemand genau dazwischen etwas hoch."""
    report(t("Sperre die Datei"), None)
    api.wake_up(lambda: report("Server wacht auf, das dauert bis zu einer Minute", None))
    branch_id = api.files(project, branch)["branch_id"]
    api.lock(project, branch_id, path)
    try:
        listing = api.files(project, branch)
        news = fetch.look(report, listing, folder, project, branch, [name], cache)
    except ApiError:
        _untake(report, api, project, branch_id, path)
        raise
    return listing, next((item for item in news["items"] if item["path"] == path), None)


def _untake(report, api, project, branch_id, path):
    try:
        api.unlock(project, branch_id, path)
    except ApiError as error:
        if error.status != 404:  # 404: schon gelöst oder abgelaufen
            raise


def _changed_files(report, folder, names, pushed, cache):
    """Liste aus (Name, neu?) für alles, was sich seit dem letzten Hochladen geändert hat."""
    changed = []
    for name in names:
        path = os.path.join(folder, name)
        try:
            fingerprint = fetch.cached(cache, "content", path, content_hash.hash_file)
        except OSError:
            continue  # gelöscht oder umbenannt
        if fingerprint != pushed.get(name):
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
        self.locks = {}  # siehe locks.py
        self.paths = {}  # offene und bekannte Dateien -> Pfad im Projekt
        self.announced = ""  # was schon in der Statusleiste stand
        self.listing = None  # (Projekt, Variante, Antwort des Servers), damit nicht jedes Speichern ihn weckt
        self.news = None  # was fetch.look zuletzt gefunden hat
        self.checkout = None  # gerade geholtes Projekt, solange noch keine Datei daraus offen ist
        self.refused = None  # abgelehnter Upload, den „Trotzdem hochladen“ wiederholt
        self.offer = None  # fehlende Teile einer Baugruppe, die auf diesem Rechner liegen

        self._build()
        self.observer = DocumentObserver(self._on_saved, self._schedule_refresh, self._look_again)
        App.addDocumentObserver(self.observer)
        self.refresh_timer = QtCore.QTimer(self, singleShot=True, interval=200)
        self.refresh_timer.timeout.connect(self._refresh_files)

        self.visibilityChanged.connect(lambda is_visible: is_visible and self._look_again())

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
        self.browser_button = QtWidgets.QPushButton(t("Mit GoodRev verbinden"))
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
        self.cancel_button = QtWidgets.QPushButton(t("Abbrechen"))
        self.cancel_button.clicked.connect(self._cancel_browser)
        self.cancel_button.hide()
        page.addWidget(self.cancel_button)
        self.key_link = self._link(f'<a href="#">{t("Lieber einen API-Schlüssel einfügen")}</a>')
        self.key_link.setOpenExternalLinks(False)
        self.key_link.linkActivated.connect(lambda _: self._show_key_page())
        page.addWidget(self.key_link)

        # Zweiter Weg: Schlüssel von Hand eingeben
        self.key_page = QtWidgets.QWidget()
        page.addWidget(self.key_page)
        layout = QtWidgets.QVBoxLayout(self.key_page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QtWidgets.QLabel(t("API-Schlüssel")))
        self.token_input = QtWidgets.QLineEdit()
        self.token_input.setEchoMode(QtWidgets.QLineEdit.Password)
        self.token_input.returnPressed.connect(self._login)
        layout.addWidget(self.token_input)
        self.login_button = QtWidgets.QPushButton(t("Verbinden"))
        self.login_button.clicked.connect(self._login)
        layout.addWidget(self.login_button)
        layout.addWidget(self._link(f'<a href="{SETTINGS_URL}">{t("Schlüssel auf goodrev.de erstellen")}</a>'))

        # Hochladen
        self.push_page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(self.push_page)
        layout.setContentsMargins(0, 0, 0, 0)
        row = QtWidgets.QHBoxLayout()
        self.user_label = QtWidgets.QLabel()
        self.user_label.setTextFormat(QtCore.Qt.PlainText)
        row.addWidget(self.user_label, 1)
        self.logout_button = QtWidgets.QPushButton(t("Abmelden"))
        self.logout_button.clicked.connect(self._logout)
        row.addWidget(self.logout_button)
        layout.addLayout(row)
        layout.addWidget(QtWidgets.QLabel(t("Projekt")))
        self.project_box = QtWidgets.QComboBox()
        self.project_box.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.project_box.activated.connect(lambda _: self._on_project_chosen())
        layout.addWidget(self.project_box)
        self.branch_label = QtWidgets.QLabel("Branch")
        layout.addWidget(self.branch_label)
        self.branch_box = QtWidgets.QComboBox()
        self.branch_box.activated.connect(lambda _: self._on_branch_chosen())
        layout.addWidget(self.branch_box)

        # Wer gerade woran arbeitet
        self.lock_label = QtWidgets.QLabel()
        self.lock_label.setTextFormat(QtCore.Qt.RichText)
        self.lock_label.setWordWrap(True)
        layout.addWidget(self.lock_label)
        row = QtWidgets.QHBoxLayout()
        self.own_lock_label = QtWidgets.QLabel()
        self.own_lock_label.setTextFormat(QtCore.Qt.PlainText)
        self.own_lock_label.setWordWrap(True)
        row.addWidget(self.own_lock_label, 1)
        self.take_button = QtWidgets.QPushButton(t("Ich arbeite daran"))
        self.take_button.setToolTip(t("Sperrt die offene Datei 24 Stunden für andere und holt den neuesten Stand"))
        self.take_button.clicked.connect(self._start_take)
        row.addWidget(self.take_button)
        self.untake_button = QtWidgets.QPushButton(t("Doch nicht"))
        self.untake_button.setToolTip(t("Löst deine Sperre, ohne etwas hochzuladen"))
        self.untake_button.clicked.connect(self._start_untake)
        row.addWidget(self.untake_button)
        layout.addLayout(row)

        # Was im Projekt neuer ist
        self.news_label = QtWidgets.QLabel()
        self.news_label.setTextFormat(QtCore.Qt.PlainText)
        self.news_label.setWordWrap(True)
        layout.addWidget(self.news_label)
        self.news_list = QtWidgets.QListWidget()
        self.news_list.setWordWrap(True)
        self.news_list.setMaximumHeight(150)
        self.news_list.setSizeAdjustPolicy(QtWidgets.QAbstractScrollArea.AdjustToContents)
        self.news_list.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Maximum)
        self.news_list.currentRowChanged.connect(lambda _: self._update_button())
        layout.addWidget(self.news_list)
        self.news_link = self._link("")
        layout.addWidget(self.news_link)
        row = QtWidgets.QHBoxLayout()
        self.fetch_button = QtWidgets.QPushButton(t("Holen"))
        self.fetch_button.clicked.connect(self._fetch_one)
        row.addWidget(self.fetch_button)
        self.fetch_all_button = QtWidgets.QPushButton(t("Alle holen"))
        self.fetch_all_button.clicked.connect(self._fetch_all)
        row.addWidget(self.fetch_all_button)
        layout.addLayout(row)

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
        self.message_input.setPlaceholderText(t("Was hast du geändert?"))
        self.message_input.setMaxLength(255)
        self.message_input.textChanged.connect(lambda _: self._update_button())
        self.message_input.returnPressed.connect(self._start_push)
        layout.addWidget(self.message_input)
        self.release_box = QtWidgets.QCheckBox(t("Fertig, Sperre lösen"))
        self.release_box.setToolTip(t("Ohne Haken bleibt die Datei weitere 24 Stunden für dich gesperrt"))
        self.release_box.setChecked(True)
        self.release_box.hide()
        layout.addWidget(self.release_box)
        self.push_button = QtWidgets.QPushButton("Commit && Push")
        self.push_button.clicked.connect(self._start_push)
        layout.addWidget(self.push_button)

        row = QtWidgets.QHBoxLayout()
        self.look_button = QtWidgets.QPushButton(t("Nachsehen"))
        self.look_button.setToolTip(t("Gibt es im Projekt etwas Neueres?"))
        self.look_button.clicked.connect(lambda: self._look_again(True))
        row.addWidget(self.look_button)
        self.checkout_button = QtWidgets.QPushButton(t("Ganzes Projekt holen"))
        self.checkout_button.setToolTip(t("Holt das Projekt mit allen Ordnern auf diesen Rechner"))
        self.checkout_button.clicked.connect(self._choose_checkout)
        row.addWidget(self.checkout_button)
        layout.addLayout(row)

        # Rückmeldung, auf beiden Seiten gleich
        self.progress_bar = QtWidgets.QProgressBar()
        self.progress_bar.setTextVisible(False)
        self.status_label = self._link("")

        self.force_button = QtWidgets.QPushButton(t("Trotzdem hochladen"))
        self.force_button.clicked.connect(self._push_anyway)
        self.force_button.hide()

        self.parts_label = QtWidgets.QLabel()
        self.parts_label.setTextFormat(QtCore.Qt.PlainText)
        self.parts_label.setWordWrap(True)
        self.parts_label.hide()
        self.parts_button = QtWidgets.QPushButton(t("Fehlende Teile hochladen"))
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

    def _set_status(self, text, link=None, link_text=None):
        text = html.escape(text)
        if link:
            text += f' <a href="{html.escape(link, quote=True)}">{html.escape(link_text or t("Im Browser ansehen"))}</a>'
        self.status_label.setText(text)
        self.progress_bar.hide()

    def _set_progress(self, text, percent):
        text = translate(text)  # manche Meldungen kommen aus api.py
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
                    finish(on_failed or (lambda error: self._set_status(translate(error)))))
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
            api = fetch.FetchApi("", _preferences().GetString("Server", "") or DEFAULT_SERVER)
        except ApiError as error:
            self._set_status(translate(error))
            return
        self._set_login_enabled(False)

        def failed(error):
            self._show_login()
            self._set_status(translate(error))

        def asked(request):
            self.key_page.hide()
            self.browser_button.hide()
            self.code_label.setText(request["code"])
            self.code_label.show()
            self.cancel_button.show()
            QtGui.QDesktopServices.openUrl(QtCore.QUrl(request["url"]))
            self._set_status(t("Prüfe im Browser, ob dort derselbe Code steht, und klicke auf Erlauben."), request["url"], t("Seite noch einmal öffnen"))
            self.waiting = threading.Event()
            self._run("login", wait_for_permission, (api, request, self.waiting), allowed, failed)

        def allowed(token):
            self._stop_waiting()
            self.token_input.setText(token)
            self._login()

        self._run("login", start_connection, (api, "FreeCAD", True), asked, failed, show_progress=True)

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
            self._set_status(t("Füge zuerst deinen API-Schlüssel ein."))
            return
        try:
            api = fetch.FetchApi(token, _preferences().GetString("Server", "") or DEFAULT_SERVER)
        except ApiError as error:
            self._set_status(translate(error))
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
            self._set_status(translate(error))

        self._run("login", connect, (api,), done, failed, show_progress=True)

    def _forget_key(self):
        _preferences().RemString("Token")
        self.api = None
        self._show_login()

    def _logout(self):
        _preferences().RemString("Token")
        self.tasks.clear()
        self.api = None
        self.offer = self.listing = self.news = self.checkout = None
        self._refuse(None)
        self.token_input.clear()
        self._show_login()
        self._set_status("")

    # --- Projekt und Branch ---

    def _show_push(self, projects):
        self.login_page.hide()
        self.spacer.hide()
        self.push_page.show()
        self.user_label.setText(t("Verbunden als {name}", name=self.user["name"]))
        self._set_status("" if projects else t("Du hast noch kein Projekt. Lege zuerst eins auf goodrev.de an."))
        self.project_box.clear()
        for project in projects:
            self.project_box.addItem(project["name"], project["id"])
        self.project_box.setCurrentIndex(-1)
        self.project_box.setPlaceholderText(t("Projekt wählen"))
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
            self._set_status(t("In den Ordner kann nicht geschrieben werden: {reason}", reason=error.strerror))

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
        folder = os.path.dirname(path) if path.lower().endswith(".fcstd") else self.checkout
        self._show_locks()  # ein anderes Fenster vorne, eine andere Zeile
        if folder is None:
            self.folder = None
            self.tasks.pop("look", None)
            self._show_news(None)
            self._show_files([])
            return

        state = State(folder)
        if folder != self.folder:
            self.folder = folder
            self._show_news(None)
            project, branch = fetch.selection(folder)
            index = self.project_box.findData(project)
            if index >= 0 and "push" not in self.tasks:
                self.project_box.setCurrentIndex(index)
                self._load_branches(branch)  # lädt danach die Dateien
                return

        names = {os.path.basename(p) for p in self._open_documents() if os.path.dirname(p) == folder}
        pushed = state.pushed(self._project(), self._branch())
        names.update(state.data["seen"], pushed)
        names.difference_update(state.data["aside"])
        self._run("files", _changed_files, (folder, sorted(names), pushed, self.hash_cache), self._show_files)
        self._look(sorted(names))

    def _look_again(self, is_asked=False):
        """Fragt den Server neu: beim Öffnen einer Datei, beim Wechsel ins Panel und auf Knopfdruck. Nie von selbst im Takt."""
        self.listing = None
        self.tasks.pop("look", None)  # eine ältere Antwort darf die neue nicht überholen
        if is_asked:
            self._set_status("")
        self._schedule_refresh()

    def _look(self, names):
        """Wer sperrt was, und was ist im Projekt neuer? Nur ein Hinweis, darum ohne Meldung, wenn der Server nicht antwortet."""
        project, branch, folder = self._project(), self._branch(), self.folder
        if project is None:
            self._set_locks({}, {})
            self._show_news(None)
            return
        listing = self.listing[2] if self.listing and self.listing[:2] == (project, branch) else None

        def done(result):
            listing, news = result
            self.listing = (project, branch, listing)
            if news["known"] and self._remember(news["known"], project, branch):
                self._refresh_files()  # was schon gleich ist, soll nicht als geändert dastehen
                return
            self._set_locks(news["locks"], news["paths"])
            self._show_news(news)

        def failed(error):
            self._set_locks({}, {})
            self._show_news(None)

        self._run("look", _look, (self.api, listing, folder, project, branch, names, self.hash_cache, list(self._open_documents())), done, failed)

    def _remember(self, items, project, branch):
        try:
            fetch.remember(items, project, branch)
            return True
        except OSError as error:
            self._set_status(t("In den Ordner kann nicht geschrieben werden: {reason}", reason=error.strerror))
            return False

    # --- Neueres holen ---

    @staticmethod
    def _describe(item):
        name, change = os.path.basename(item["target"]), item["file"]["changed_in"]
        if item["kind"] == fetch.MISSING:
            return t("{path} fehlt hier", path=item["path"])
        values = {"name": name, "revision": translate(change["name"]), "message": change["message"]}
        text = t("{name}: Du hast {revision} hochgeladen: „{message}“", **values) if change["is_mine"] else t("{name}: {user} hat {revision} hochgeladen: „{message}“", user=translate(change["user_name"]), **values)
        if item["kind"] == fetch.BOTH:
            return t("{text} Liegt daneben als {beside}.", text=text, beside=item["beside"]) if item["beside"] else t("{text} Deine Datei ist auch anders.", text=text)
        return text

    def _show_news(self, news):
        selected = self._selected_news()
        self.news = news
        items = news["items"] if news else []
        self.news_list.blockSignals(True)
        self.news_list.clear()
        for item in items:
            self.news_list.addItem(self._describe(item))
        paths = [item["path"] for item in items]
        self.news_list.setCurrentRow(paths.index(selected["path"]) if selected and selected["path"] in paths else 0 if items else -1)
        self.news_list.blockSignals(False)
        notes = [t("Im Projekt neuer: {files}", files=_count(len(items)))] if items else []
        if news and news["gone"]:
            notes.append(t("Im Projekt gelöscht, hier noch da: {names}", names=_names(news["gone"])))
        if news and news["unsafe"]:
            notes.append(t("Lässt sich hier nicht speichern: {names}", names=_names(news["unsafe"])))
        if news and news["twins"]:
            notes.append(t("„{one}“ und „{other}“ wären hier dieselbe Datei. Benenne im Projekt eine davon um.", one=news["twins"][0], other=news["twins"][1]))
        self.news_label.setText("\n".join(notes))
        self.news_label.setVisible(bool(notes))
        self._update_button()

    def _selected_news(self):
        items = self.news["items"] if self.news else []
        row = self.news_list.currentRow()
        return items[row] if 0 <= row < len(items) else None

    def _untouched(self):
        """Was ohne Rückfrage geht: hier unverändert oder noch gar nicht da"""
        return [item for item in self.news["items"] if item["kind"] != fetch.BOTH] if self.news else []

    def _fetch_all(self):
        self._fetch(self._untouched())

    def _fetch_one(self):
        item = self._selected_news()
        if item:
            self._ask_and_fetch(item)

    def _ask_and_fetch(self, item, on_stopped=None):
        if item["kind"] != fetch.BOTH:
            self._fetch([item], on_stopped=on_stopped)
            return
        name = os.path.basename(item["target"])
        box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Question, "GoodRev", t("{name} ist hier und im Projekt verschieden.", name=name), parent=self)
        box.setInformativeText(t("Beim Ersetzen bleibt deine Fassung als Kopie im Ordner {folder}.", folder=".gitcad/vorher"))
        beside = None if item["beside"] else box.addButton(t("Daneben ablegen"), QtWidgets.QMessageBox.AcceptRole)
        replace = box.addButton(t("Meine ersetzen"), QtWidgets.QMessageBox.DestructiveRole)
        cancel = box.addButton(t("Abbrechen"), QtWidgets.QMessageBox.RejectRole)
        box.setDefaultButton(beside or cancel)
        box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton() is replace:
            self._fetch([item], on_stopped=on_stopped)
        elif beside and box.clickedButton() is beside:
            self._fetch([item], is_beside=True, on_stopped=on_stopped)
        elif on_stopped:
            self._set_status(t("Nichts geholt. {name} ist nicht mehr für dich gesperrt.", name=name))
            on_stopped()

    def _fetch(self, items, is_beside=False, on_done=None, on_stopped=None):
        """Alles hier hat der Nutzer gerade gewählt. Offene Dateien mit ungespeicherten Änderungen gehen vor."""
        if not items or "fetch" in self.tasks or "push" in self.tasks:
            return
        targets = {os.path.basename(item["target"]): item["target"] for item in items}
        unsaved = [] if is_beside else self._unsaved(targets)
        refusal = fetch.refusal(items, self.listing[2].get("download_left") if self.listing else None)
        if unsaved or refusal:
            self._set_status(t("Speichere zuerst: {names}", names=", ".join(unsaved)) if unsaved else refusal)
            if on_stopped:
                on_stopped()
            return
        project, branch = self._project(), self._branch()

        def done(result):
            finished, error = list(result["done"]), result["error"]
            for item in result["ready"]:
                try:
                    if self._unsaved({"": item["target"]}):
                        raise ApiError(t("{name} hast du inzwischen geändert, die Datei bleibt deshalb, wie sie ist. Speichere und hol sie dann noch einmal.", name=os.path.basename(item["target"])))
                    fetch.install(item)
                    finished.append(item)
                    self._reload(item["target"])
                except ApiError as problem:
                    fetch.discard(item)
                    error = error or problem
            self._remember(finished, project, branch)
            self.listing = None  # herunterladen darf man jetzt weniger, und vielleicht kam noch etwas dazu
            if error and error.status == 401:
                self._forget_key()
            got = t("{files} geholt.", files=_count(len(finished)))
            if error:
                self._set_status(f"{got} {translate(error)}" if finished else translate(error))
            elif is_beside:
                self._set_status(t("Liegt jetzt daneben als {name}.", name=finished[0]["beside"]))
            else:
                self._set_status(got)
            if on_done and not error:
                on_done()
            if on_stopped and error:
                on_stopped()
            self._refresh_files()
            self._update_button()

        self._run("fetch", fetch.fetch, (self.api, items, set(self._open_documents()), is_beside), done, show_progress=True)
        self._update_button()

    def _reload(self, path):
        """Zeigt die geholte Fassung. restore() behält das Dokument, offene Baugruppen finden ihr Teil also weiter."""
        document = self._open_documents().get(path)
        if not document:
            return
        try:
            document.restore()
        except Exception as error:  # noqa: BLE001 - die Datei ist schon da, nur die Anzeige ist alt
            raise ApiError(t("{name} ist geholt, FreeCAD konnte es aber nicht neu laden. Schließe die Datei ohne Speichern und öffne sie noch einmal. ({reason})", name=os.path.basename(path), reason=error)) from None

    def _choose_checkout(self):
        project, branch = self._project(), self._branch()
        chosen = QtWidgets.QFileDialog.getExistingDirectory(self, t("Wohin soll das Projekt?"))
        if not chosen or project is None:
            return
        try:
            root = fetch.checkout_folder(os.path.abspath(chosen), project, self.project_box.currentText())
        except ApiError as error:
            self._set_status(translate(error))
            return

        def planned(plan):
            items = [item for item in plan["items"] if item["kind"] != fetch.BOTH]
            self._set_status("")
            refusal = fetch.refusal(items, plan["left"])
            if refusal:
                self._set_status(refusal)
                return
            text = t("{files} ({size}) nach „{folder}“ holen?", files=_count(len(items)), size=fetch.readable(fetch.size_of(items)), folder=root)
            different = len(plan["items"]) - len(items)
            if different:
                text += "\n\n" + t("Anders als im Projekt: {files}. Dort bleibt alles, wie es ist.", files=_count(different))
            if plan["unsafe"]:
                text += "\n\n" + t("Lässt sich hier nicht speichern: {names}", names=_names(plan["unsafe"]))
            if QtWidgets.QMessageBox.question(self, "GoodRev", text) == QtWidgets.QMessageBox.Yes:
                self._start_checkout(plan, items, root, project, branch)

        def failed(error):
            self._set_status(translate(error))
            self._update_button()

        self._run("fetch", fetch.plan_checkout, (self.api, root, project, branch, self.hash_cache), planned, failed, show_progress=True)
        self._update_button()

    def _start_checkout(self, plan, items, root, project, branch):
        try:
            fetch.start_checkout(root, project, branch, plan["files"])
        except OSError as error:
            self._set_status(t("In den Ordner kann nicht geschrieben werden: {reason}", reason=error.strerror))
            return
        self._remember(plan["known"], project, branch)
        self.checkout = root
        self.listing = None

        def done():
            self._set_status(t("Das Projekt liegt jetzt in „{folder}“.", folder=root), QtCore.QUrl.fromLocalFile(root).toString(), t("Ordner öffnen"))

        if items:
            self._fetch(items, on_done=done)
        else:
            done()
            self._refresh_files()

    # --- Sperren ---

    def _set_locks(self, found, paths):
        self.paths = paths
        if found != self.locks:
            self.locks = found
            self._show_files(self.changed)
        self._show_locks()

    @staticmethod
    def _active_file():
        active = App.ActiveDocument
        path = os.path.abspath(active.FileName) if active and active.FileName else ""
        return path if path.lower().endswith(".fcstd") else ""

    def _open_parts(self):
        """Offene Dateien, die in der Baugruppe im Vordergrund stecken"""
        try:
            used = {document.Name for document in App.ActiveDocument.getDependentDocuments()}
        except Exception:  # noqa: BLE001 - nur ein Hinweis, und ältere FreeCAD-Versionen melden kaputte Verweise als Fehler
            return []
        return [path for path, document in self._open_documents().items() if document.Name in used]

    def _show_locks(self):
        active = self._active_file()
        text, short = locks.warning(self.locks, active, self._open_parts()) if active else ("", "")
        self.lock_label.setText(text)
        self.lock_label.setVisible(bool(text))
        # Ist das Panel zu, sieht man nur die Statusleiste. Einmal reicht, sonst nervt es bei jedem Wechsel des Fensters.
        if short and short != self.announced:
            Gui.getMainWindow().statusBar().showMessage(f"GoodRev: {short}", 15000)
            self.announced = short
        own = locks.own_text(self.locks, active)
        self.own_lock_label.setText(own)
        self.own_lock_label.setVisible(bool(own))
        self.untake_button.setVisible(bool(own))
        self.take_button.setVisible(bool(active and locks.key_of(active) in self.paths and not locks.find(self.locks, active)))

    def _lock_failed(self, error):
        self._set_status(translate(error))
        if error.status == 401:
            self._forget_key()
        elif error.data.get("code") == "no_lock_permission":
            text = t("Zum Sperren braucht das Plugin einmal eine neue Erlaubnis von dir. Jetzt im Browser verbinden?")
            if QtWidgets.QMessageBox.question(self, "GoodRev", text) == QtWidgets.QMessageBox.Yes:
                self._logout()
                self._connect_in_browser()
                return
        self._look_again()  # vielleicht war jemand schneller, das soll dann oben stehen
        self._update_button()

    def _start_take(self):
        active = self._active_file()
        path = self.paths.get(locks.key_of(active)) if active else None
        if not path or {"push", "fetch"} & set(self.tasks):
            return
        folder, name = os.path.split(active)
        if self._unsaved({"": active}):
            self._set_status(t("Speichere zuerst: {names}", names=name))
            return
        project, branch = self._project(), self._branch()

        def done(result):
            listing, item = result
            self.tasks.pop("look", None)  # kennt die neue Sperre vielleicht noch nicht
            self.listing = (project, branch, listing)
            self._set_status(t("{name} ist jetzt 24 Stunden für dich gesperrt.", name=name))
            if item:
                self._ask_and_fetch(item, on_stopped=lambda: self._untake(project, listing["branch_id"], path))
            self._refresh_files()
            self._update_button()

        self._run("fetch", _take, (self.api, folder, project, branch, name, path, self.hash_cache), done, self._lock_failed, show_progress=True)
        self._update_button()

    def _start_untake(self):
        lock = locks.find(self.locks, self._active_file())
        if lock and self.listing and not {"push", "fetch"} & set(self.tasks):
            self._untake(self._project(), self.listing[2]["branch_id"], lock["path"], t("Deine Sperre ist gelöst."))

    def _untake(self, project, branch_id, path, message=None):
        """Ohne message bleibt stehen, warum nichts geholt wurde"""
        def done(_):
            if message:
                self._set_status(message)
            self._look_again()

        self._run("unlock", _untake, (self.api, project, branch_id, path), done, self._lock_failed)

    def _has_own_lock(self, names):
        found = [locks.find(self.locks, os.path.join(self.folder, name)) for name in names]
        return any(lock and lock["is_mine"] for lock in found)

    # --- Dateiliste ---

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
            lock = locks.find(self.locks, os.path.join(self.folder, name)) if self.folder else None
            hint = t("gesperrt von {name}", name=lock["user_name"]) if lock and not lock["is_mine"] else t("neu") if is_new else ""
            item = QtWidgets.QListWidgetItem(f"{name} ({hint})" if hint else name)
            item.setData(QtCore.Qt.UserRole, name)
            item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
            item.setCheckState(QtCore.Qt.Unchecked if name in unchecked else QtCore.Qt.Checked)
            self.file_list.addItem(item)
        self.file_list.blockSignals(False)
        self.file_list.setVisible(bool(changed))
        if self.folder is None:
            self.files_label.setText(t("Öffne oder speichere eine FreeCAD-Datei."))
        elif changed:
            self.files_label.setText(t("{files} geändert", files=_count(len(changed))))
        else:
            self.files_label.setText(t("Keine Änderungen seit dem letzten Hochladen."))
        self._update_button()

    def _selected_files(self):
        items = (self.file_list.item(i) for i in range(self.file_list.count()))
        return [item.data(QtCore.Qt.UserRole) for item in items if item.checkState() == QtCore.Qt.Checked]

    # --- Hochladen ---

    def _can_push(self):
        return bool(
            self.api and self.folder and not {"push", "fetch"} & set(self.tasks) and self._project() is not None
            and self._selected_files() and self.message_input.text().strip()
        )

    def _update_button(self):
        is_pushing = "push" in self.tasks or "fetch" in self.tasks
        news = self._selected_news()
        for widget in (self.news_list, self.news_link, self.fetch_button):
            widget.setVisible(bool(news))
        self.fetch_all_button.setVisible(len(self._untouched()) > 1)
        if news:
            link = html.escape(news["file"]["changed_in"]["url"], quote=True)
            self.news_link.setText(f'<a href="{link}">{t("Im Browser ansehen") if news["kind"] == fetch.MISSING else t("Was ist anders?")}</a>')
        can_release = bool(self.folder) and self._has_own_lock(self._selected_files())
        if can_release != self.release_box.isVisibleTo(self.push_page):
            self.release_box.setVisible(can_release)
            self.release_box.setChecked(True)
        for widget in (self.news_list, self.fetch_button, self.fetch_all_button, self.look_button, self.take_button, self.untake_button, self.release_box):
            widget.setEnabled(not is_pushing)
        self.checkout_button.setEnabled(not is_pushing and self._project() is not None)
        self.push_button.setEnabled(self._can_push())
        for widget in (self.project_box, self.branch_box, self.file_list, self.message_input, self.logout_button):
            widget.setEnabled(not is_pushing)
        self.force_button.setVisible(bool(self.refused) and self.refused["target"] == self._target())
        self.force_button.setEnabled(not is_pushing)
        offer = self.offer if self.offer and self.offer["target"] == self._target() else None
        self.parts_label.setVisible(bool(offer))
        if offer:
            self.parts_label.setText(t("Im Projekt fehlt noch: {names}", names=", ".join(offer["missing"])))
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
                result.append(os.path.basename(path))
        return result

    def _start_push(self):
        if self._can_push():
            place = fetch.Place(self.folder, self._project(), self._branch())
            self._push({place.upload_name(name): os.path.join(self.folder, name) for name in self._selected_files()}, self.message_input.text().strip(),
                       release_locks=self.release_box.isChecked() if self._has_own_lock(self._selected_files()) else None)

    def _push_anyway(self):
        """Der Nutzer hat gelesen, wessen Änderung er ersetzt. Gilt nur für genau diese Dateien."""
        refused = self.refused
        if refused and refused["target"] == self._target() and "push" not in self.tasks:
            # Wer die Beschreibung inzwischen geändert hat, meint die neue
            self._push(refused["sources"], self.message_input.text().strip() or refused["message"], refused["paths"], refused["revision"], refused["release_locks"])

    def _push_parts(self):
        offer = self.offer
        if offer and offer["target"] == self._target() and "push" not in self.tasks:
            self._push(offer["sources"], t("Fehlende Teile ergänzt"))

    def _push(self, sources, message, overwrite=(), seen_revision=None, release_locks=None):
        unsaved = self._unsaved(sources)
        if unsaved:
            self._set_status(t("Speichere zuerst: {names}", names=", ".join(unsaved)))
            return
        target = folder, project, branch = self._target()
        known = State(folder).bases(project, branch)
        bases = {name: known.get(os.path.basename(path)) for name, path in sources.items() if os.path.dirname(path) == folder}

        def done(result):
            # Teile einer Baugruppe liegen oft in anderen Ordnern, jeder hat seinen eigenen Merkzettel
            hashes = {}
            for name, path in sources.items():
                part_folder, part = os.path.split(path)
                hashes.setdefault(part_folder, {})[part] = result["hashes"][name]
            for part_folder, values in hashes.items():
                self._write_state(lambda state: state.mark_pushed(project, branch, values, result["revisionId"]), part_folder)
            self.listing = None
            self.offer = {"target": target, "missing": result["missing"], "sources": result["found"]} if result["missing"] else None
            if self.message_input.text().strip() == message:
                self.message_input.clear()
            self._update_button()
            if result.get("unchanged"):
                self._set_status(t("Dieser Stand war schon hochgeladen."), result["url"])
            else:
                self._watch_preview(project, result["revisionId"], result["url"])
            self._refresh_files()

        def failed(error):
            if error.status == 401:
                self._forget_key()
            self._set_status(translate(error), error.data.get("url"))
            if error.conflicts:
                self._refuse({"target": target, "sources": sources, "message": message, "revision": error.data.get("revision_id"), "release_locks": release_locks,
                              "paths": [conflict["path"] for conflict in error.conflicts]})
            else:
                self._update_button()
                self._look_again()  # vielleicht hat gerade jemand gesperrt

        self.tasks.pop("preview", None)  # die Vorschau vom letzten Mal interessiert nicht mehr
        self.refused = self.offer = None
        self._run("push", _push, (self.api, project, branch, message, sources, bases, overwrite, seen_revision, release_locks), done, failed, show_progress=True)
        self._update_button()

    def _watch_preview(self, project, revision, url):
        """Der Stand ist schon sicher auf dem Server. Weiterarbeiten geht währenddessen."""
        def done(preview):
            if preview == "done":
                self._set_status(t("Fertig."), url)
            elif preview == "pending":
                self._set_status(t("Hochgeladen. Die Vorschau folgt."), url)
            else:
                self._set_status(t("Hochgeladen, aber ohne Vorschau: {reason}", reason=translate(preview)), url)

        self._run("preview", wait_for_preview, (self.api, project, revision), done, show_progress=True)
