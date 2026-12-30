"""Gespräche mit dem GitCAD-Server. Kennt weder FreeCAD noch Qt und läuft im Hintergrund-Thread.

Fusion und Rhino benutzen dieselbe Datei, fusion-addin/build.sh und rhino-addin/build.sh kopieren sie dorthin.
"""
import json
import os
import platform
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

DEFAULT_SERVER = "https://gitcad.onrender.com"
MAX_FILE_MB = 100
WAKE_UP_SECONDS = 90
PREVIEW_WAIT_SECONDS = 60
ASK_AGAIN_SECONDS = 3
MAC_CERTIFICATES = "/etc/ssl/cert.pem"


class ApiError(Exception):
    """Fehler mit einem Text für den Nutzer."""

    def __init__(self, message, status=None, data=None):
        super().__init__(message)
        self.status = status
        self.data = data or {}  # ganze Antwort des Servers

    @property
    def conflicts(self):
        """Dateien, die der Server nicht ohne Rückfrage überschreibt"""
        return self.data.get("conflicts") or []


def _ssl_context():
    try:
        import certifi  # auf Windows und Mac fehlen dem mitgelieferten Python sonst die Zertifikate

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        context = ssl.create_default_context()
        if not context.cert_store_stats()["x509_ca"] and os.path.exists(MAC_CERTIFICATES):
            context.load_verify_locations(MAC_CERTIFICATES)
        return context


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Der Schlüssel darf nie bei einem anderen Server landen."""

    def redirect_request(self, *args, **kwargs):
        return None


class _Body:
    """Datei-ähnlicher Inhalt, der beim Senden den Fortschritt meldet."""

    def __init__(self, data, on_progress):
        self.view = memoryview(data)
        self.position = 0
        self.on_progress = on_progress
        self.percent = -1

    def read(self, size=-1):
        end = len(self.view) if size is None or size < 0 else self.position + size
        chunk = bytes(self.view[self.position:end])
        self.position += len(chunk)
        percent = int(self.position * 100 / len(self.view))
        if percent != self.percent:
            self.percent = percent
            self.on_progress(percent)
        return chunk


class Api:
    def __init__(self, token, server=DEFAULT_SERVER, client="GitCAD-FreeCAD"):
        self.client = client
        self.token = token.strip()
        self.server = server.rstrip("/")
        url = urllib.parse.urlsplit(self.server)
        if url.scheme != "https" and url.hostname not in ("localhost", "127.0.0.1"):
            raise ApiError("Die Server-Adresse muss mit https beginnen.")
        self.opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=_ssl_context()), _NoRedirect())

    def _request(self, method, path, body=None, headers=None, timeout=30):
        request = urllib.request.Request(self.server + path, data=body, method=method, headers={
            "Accept": "application/json", "User-Agent": f"{self.client}/0.1", **(headers or {}),
        })
        # Latin-1 ist das Einzige, was in Kopfzeilen passt. Alles andere ist ohnehin kein Schlüssel.
        if not self.token.isascii() or any(c.isspace() for c in self.token):
            raise ApiError("Der API-Schlüssel ist ungültig. Kopiere ihn noch einmal vollständig.", 401)
        if self.token:  # beim Verbinden im Browser gibt es noch keinen
            request.add_unredirected_header("Authorization", f"Bearer {self.token}")
        try:
            with self.opener.open(request, timeout=timeout) as response:
                return json.loads(response.read() or b"null")
        except urllib.error.HTTPError as error:
            data = self._data(error)
            raise ApiError(self._message(error.code, data.get("error")), error.code, data) from None
        except (OSError, ValueError) as error:  # URLError, Zeitüberschreitung, abgebrochene Verbindung, kein JSON
            raise ApiError(f"Keine Verbindung zum Server. Prüfe dein Internet. ({getattr(error, 'reason', error)})") from None

    @staticmethod
    def _data(error):
        try:
            data = json.loads(error.read())
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    @staticmethod
    def _message(code, text):
        if code == 401:
            return "Der API-Schlüssel ist ungültig oder wurde gelöscht. Verbinde dich neu."
        if code == 413 and not text:
            return f"Die Datei ist zu groß. Erlaubt sind {MAX_FILE_MB} MB pro Datei."
        if code >= 500 or not text:
            return "Der Server hat gerade ein Problem. Versuche es in ein paar Minuten noch einmal."
        return text

    def wake_up(self, on_waiting):
        """Der Gratis-Server schläft nach einer Weile ein und braucht bis zu einer Minute."""
        deadline = time.monotonic() + WAKE_UP_SECONDS
        timeout = 3  # antwortet er so schnell, ist er wach und es gibt nichts zu melden
        while True:
            try:
                self._request("GET", "/health", timeout=timeout)
                return
            except ApiError as error:
                if error.status == 401 or time.monotonic() > deadline:
                    raise
            on_waiting()
            timeout = 15
            time.sleep(2)

    def _post(self, path, data):
        return self._request("POST", path, json.dumps(data).encode("utf-8"), {"Content-Type": "application/json"})

    def me(self):
        return self._request("GET", "/auth/me")["user"]

    def projects(self):
        """Eigene und Team-Projekte, ohne die, in denen man nur zuschauen darf"""
        return [p for p in self._request("GET", "/projects") if p.get("can_edit", True)]

    def branches(self, project_id):
        return [b["name"] for b in self._request("GET", f"/projects/{int(project_id)}/branches")]

    def files(self, project_id, branch):
        """Neuester Stand: {"revision_id", "files": [{"path", "lock": None oder {"user_name", "is_mine"}}]}"""
        return self._request("GET", f"/projects/{int(project_id)}/files?{urllib.parse.urlencode({'branch': branch})}")

    def push(self, project_id, branch, message, files, on_progress, bases, overwrite=(), seen_revision=None, release_locks=None):
        """files: Liste aus (Name, Inhalt). Nicht mitgeschickte Dateien bleiben im Projekt.

        bases: Name -> Stand, aus dem die Datei zuletzt kam. Hat sie seitdem jemand geändert, gibt es einen
        ApiError mit conflicts. overwrite nennt die Pfade daraus, die trotzdem ersetzt werden sollen,
        seen_revision den Stand, den der Nutzer dabei gesehen hat.
        release_locks: True löst danach die eigenen Sperren auf diesen Dateien, False verlängert sie, None lässt sie, wie sie sind.
        """
        boundary = uuid.uuid4().hex
        parts = []

        def add(headers, content):
            parts.extend([f"--{boundary}\r\nContent-Disposition: form-data; {headers}\r\n\r\n".encode(), content, b"\r\n"])

        for index, (name, content) in enumerate(files):
            # Der echte Name steht in paths, Umlaute in Kopfzeilen gehen gern kaputt
            add(f'name="files"; filename="{index}{os.path.splitext(name)[1]}"\r\nContent-Type: application/octet-stream', content)
        fields = {
            "paths": json.dumps([name for name, _ in files]),
            "commitMessage": message,
            "branch": branch,
            "keep_others": "true",
            "bases": json.dumps({name: bases.get(name) for name, _ in files}),
            "overwrite": json.dumps(list(overwrite)),
        }
        if seen_revision:
            fields["seen_revision"] = str(seen_revision)
        if release_locks is not None:
            fields["release_locks"] = json.dumps(release_locks)
        for name, value in fields.items():
            add(f'name="{name}"', value.encode("utf-8"))
        parts.append(f"--{boundary}--\r\n".encode())
        data = b"".join(parts)

        return self._request("POST", f"/projects/{int(project_id)}/upload", _Body(data, on_progress), {
            "Content-Type": f"multipart/form-data; boundary={boundary}", "Content-Length": str(len(data)),
        }, timeout=180)

    def preview_status(self, project_id, revision_id):
        return self._request("GET", f"/projects/{int(project_id)}/revisions/{int(revision_id)}/status")


# --- Abläufe für den Hintergrund-Thread. report(text, prozent) meldet den Stand ---

def connect(report, api):
    report("Verbinde", None)
    api.wake_up(lambda: report("Server wacht auf, das dauert bis zu einer Minute", None))
    return api.me(), api.projects()


def start_connection(report, api, program, can_lock=False):
    """Fragt an, ob dieser Rechner sich verbinden darf. Gibt {"secret", "code", "url", "expires_in"} zurück.

    can_lock: Das Programm möchte auch Dateien sperren, das steht dann im Browser dabei.
    url öffnet das Panel im Browser, code zeigt es an. Beides gibt den Schlüssel nicht her, das kann nur secret.
    """
    report("Verbinde", None)
    api.wake_up(lambda: report("Server wacht auf, das dauert bis zu einer Minute", None))
    return api._post("/auth/device", {"program": program, "computer": platform.node().split(".")[0], **({"can_lock": True} if can_lock else {})})


def wait_for_permission(report, api, request, stop):
    """Wartet auf „Erlauben“ im Browser und gibt den Schlüssel zurück. stop (threading.Event) bricht ab, dann kommt None."""
    deadline = time.monotonic() + request["expires_in"]
    while time.monotonic() < deadline and not stop.wait(ASK_AGAIN_SECONDS):
        try:
            answer = api._post("/auth/device/collect", {"secret": request["secret"]})
        except ApiError:
            continue  # kurz kein Netz, die Anfrage gilt trotzdem noch
        if answer["status"] == "allowed":
            return answer["token"]
        if answer["status"] == "denied":
            raise ApiError("Du hast die Verbindung im Browser abgelehnt.")
        if answer["status"] == "expired":
            break
    if stop.is_set():
        return None
    raise ApiError("Die Anfrage ist abgelaufen. Klicke noch einmal auf „Mit GoodRev verbinden“.")


def wait_for_preview(report, api, project, revision):
    """Gibt "done", "pending" oder den Fehlertext zurück"""
    report("Server baut Vorschau", None)
    deadline = time.monotonic() + PREVIEW_WAIT_SECONDS
    while time.monotonic() < deadline:
        try:
            status = api.preview_status(project, revision)
        except ApiError:
            break  # hochgeladen ist trotzdem alles
        if status["status"] == "failed":
            return next((f["error"] for f in status["files"] if f.get("error")), None) or "Die Vorschau konnte nicht erstellt werden."
        if status["status"] == "done":
            return "done"
        time.sleep(2)
    return "pending"
