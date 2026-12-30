"""Neuere Dateien aus dem Projekt holen: vergleichen, herunterladen, tauschen. Kennt weder FreeCAD noch Qt.

Drei Regeln gelten immer:
1. Was auf diesem Rechner geändert wurde, wird nie ohne Frage ersetzt, und nichts ohne Kopie in .gitcad/vorher/.
2. Erst fertig laden und prüfen, dann tauschen. Bricht das WLAN ab, ist nichts passiert.
3. Pfaden vom Server wird nicht getraut. Nichts landet außerhalb des gewählten Ordners.
"""
import hashlib
import http.client
import os
import re
import shutil
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

from . import content_hash
from .api import Api, ApiError
from .locks import key_of
from .state import FOLDER, State
from .texts import is_english, t, translate

BEFORE = "vorher"
KEPT = 5  # so viele alte Fassungen pro Datei
CHUNK = 256 * 1024
SILENCE_SECONDS = 60
MB = 1024 * 1024

# Was mit einer Datei los ist
NEWER = "neuer"  # im Projekt neuer, hier unverändert
BOTH = "beide"  # hier und im Projekt geändert, oder das Plugin kennt die Fassung hier nicht
MISSING = "fehlt"  # nur im Projekt

RESERVED = {"con", "prn", "aux", "nul", *(f"{name}{i}" for name in ("com", "lpt") for i in range(1, 10))}


def nfc(text):
    """Der Mac schreibt Umlaute gern in zwei Zeichen (a und ¨)"""
    return unicodedata.normalize("NFC", text)


def _same_on_disk(path):
    """Auf Mac und Windows sind Halter.FCStd und halter.fcstd dieselbe Datei"""
    return nfc(path).casefold()


def is_safe(path, is_windows=os.name == "nt"):
    """Darf eine Datei mit diesem Pfad aus dem Projekt in den gewählten Ordner?"""
    if not isinstance(path, str) or not path or "\\" in path or re.match(r"[A-Za-z]:", path) or any(ord(c) < 32 for c in path):
        return False
    for part in path.split("/"):
        if part in ("", ".", "..") or part.lower() in (FOLDER, ".git"):
            return False
        if is_windows and (re.search(r'[<>:"|?*]', part) or part[-1] in ". " or part.split(".")[0].strip().lower() in RESERVED):
            return False
    return True


def local_path(root, path):
    """Wo die Datei hier hingehört. Auch eine Verknüpfung darf nicht aus dem Ordner hinausführen."""
    target = os.path.join(root, *path.split("/"))
    inside = os.path.realpath(root)
    if not is_safe(path) or os.path.commonpath([inside, os.path.realpath(os.path.dirname(target))]) != inside:
        raise ApiError(t("„{path}“ aus dem Projekt würde außerhalb des Ordners landen und wurde nicht geholt.", path=path))
    return target


def twins(paths):
    """Zwei Pfade, die auf Mac und Windows dieselbe Datei wären, sonst None"""
    seen = {}
    for path in paths:
        other = seen.setdefault(_same_on_disk(path), path)
        if other != path:
            return other, path
    return None


def file_name(text):
    """Macht aus „Kleiderstange 5.1“ oder einem Projektnamen etwas, das jeder Rechner als Dateinamen nimmt"""
    clean = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "-", text).strip(". ")[:100]
    return f"{clean}-" if clean.split(".")[0].lower() in RESERVED else clean or t("Projekt")


def raw_hash(path):
    """SHA-256 der ganzen Datei, so rechnet der Server. Nie mit content_hash vergleichen."""
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for chunk in iter(lambda: file.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def cached(cache, kind, path, function):
    info = os.stat(path)
    key = (kind, path, info.st_mtime_ns, info.st_size)
    if key not in cache:
        cache[key] = function(path)
    return cache[key]


class FetchApi(Api):
    def files(self, project_id, branch):
        """Neuester Stand. Dazu pro Datei id, hash, size und changed_in, der Stand, der sie zuletzt geändert hat."""
        query = urllib.parse.urlencode({"branch": branch, "details": "true"})
        return self._request("GET", f"/projects/{int(project_id)}/files?{query}")

    def lock(self, project_id, branch_id, path):
        self._post(f"/projects/{int(project_id)}/checkout", {"branchId": branch_id, "filePaths": [path]})

    def unlock(self, project_id, branch_id, path):
        self._post(f"/projects/{int(project_id)}/unlock", {"branchId": branch_id, "file_path": path})

    def download(self, file_id, target, size, sha256, on_bytes):
        """Lädt nach target und prüft Größe und Inhalt. Klappt es nicht, bleibt dort nichts liegen."""
        request = urllib.request.Request(f"{self.server}/files/download/{int(file_id)}", headers={"User-Agent": f"{self.client}/0.1"})
        request.add_unredirected_header("Authorization", f"Bearer {self.token}")
        digest, received, is_done = hashlib.sha256(), 0, False
        try:
            with open(target, "wb") as file:
                try:
                    with self.opener.open(request, timeout=SILENCE_SECONDS) as response:
                        while received <= size:
                            chunk = response.read(CHUNK)
                            if not chunk:
                                break
                            digest.update(chunk)
                            received += len(chunk)
                            _write(file, chunk)
                            on_bytes(len(chunk))
                except urllib.error.HTTPError as error:
                    data = self._data(error)
                    raise ApiError(self._message(error.code, data.get("error")), error.code, data) from None
                except (OSError, http.client.HTTPException):
                    raise ApiError(t("Die Verbindung ist abgebrochen. An deinen Dateien hat sich nichts geändert.")) from None
            if received != size or digest.hexdigest() != sha256:
                raise ApiError(t("Die Datei kam nicht vollständig an. An deinen Dateien hat sich nichts geändert."))
            is_done = True
        except OSError as error:
            raise _disk_error(target, error) from None
        finally:
            if not is_done:
                _remove(target)


def _write(file, chunk):
    try:
        file.write(chunk)
    except OSError as error:  # Platte voll, das ist keine abgebrochene Verbindung
        raise _disk_error(file.name, error) from None


def _disk_error(path, error):
    return ApiError(t("In „{folder}“ konnte nicht geschrieben werden: {reason}", folder=os.path.basename(os.path.dirname(path)), reason=error.strerror))


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


# --- Vergleichen ---

class Place:
    """Ein Ordner auf diesem Rechner und wo er im Projekt liegt.

    Wurde das ganze Projekt geholt, steht das im Merkzettel des obersten Ordners. Dann hat jede Datei einen festen Platz.
    Sonst kennt das Plugin nur den Namen, und gemeint ist die einzige Datei im Projekt, die so heißt (wie resolvePath im Server).
    """

    def __init__(self, folder, project, branch, root=None):
        self.folder, self.project, self.branch = folder, project, branch
        self.root = root or find_root(folder, project)
        self.states = {}

    def state(self, folder=None):
        folder = folder or self.folder
        if folder not in self.states:
            self.states[folder] = State(folder)
        return self.states[folder]

    def path_of(self, name):
        """Der Pfad im Projekt, wenn er bekannt ist"""
        known = self.state().paths(self.project, self.branch).get(name)
        if known or not self.root:
            return known
        return nfc(os.path.relpath(os.path.join(self.folder, name), self.root).replace(os.sep, "/"))

    def upload_name(self, name):
        """./ heißt für den Server „genau dort“, ein bloßer Name „such eine Datei, die so heißt“"""
        path = self.path_of(name)
        return f"./{path}" if path else name


def find_root(folder, project=None):
    """Der oberste Ordner eines geholten Projekts, in dem dieser hier liegt, sonst None"""
    current = folder
    while True:
        checkout = State(current).data.get("checkout")
        if checkout:
            return current if project in (None, checkout.get("project")) else None
        parent = os.path.dirname(current)
        if parent == current:
            return None
        current = parent


def selection(folder):
    """Projekt und Variante für einen Ordner. Neue Unterordner eines geholten Projekts erben sie."""
    data = State(folder).data
    if data["project"] is None:
        root = find_root(folder)
        data = State(root).data if root else data
    return data["project"], data["branch"]


def look(report, listing, folder, project, branch, names, cache, root=None, opened=()):
    """Was ist im Projekt neuer als auf diesem Rechner?

    names: die Dateien des Ordners, die das Plugin kennt. root: hierhin soll das ganze Projekt, auch was hier einmal gelöscht wurde.
    opened: weitere offene Dateien aus anderen Ordnern, sie zählen nur für die Sperren.
    items: was es zu holen gibt. known: Dateien, die schon genau so da liegen, der Merkzettel soll es wissen.
    paths: Datei hier (locks.key_of) -> Pfad im Projekt. locks: ebenso, siehe locks.py.
    """
    place = Place(folder, project, branch, root)
    files = {nfc(file["path"]): file for file in listing["files"]}
    result = {"items": [], "known": [], "gone": [], "locks": {}, "paths": {}, "unsafe": [], "twins": None, "root": place.root, "left": listing.get("download_left")}
    by_name = {}
    for path in files:
        by_name.setdefault(path.rsplit("/", 1)[-1], []).append(path)

    def find_path(place, name):
        path = place.path_of(name)
        if path is None:
            same = by_name.get(nfc(name), [])
            path = nfc(name) if nfc(name) in files else same[0] if len(same) == 1 else None
        return path

    pairs = {}  # Pfad im Projekt -> Datei hier
    for name in names:
        path = find_path(place, name)
        if path not in files:
            if name in place.state().bases(project, branch) and not by_name.get(nfc(name)):
                result["gone"].append(name)
            continue
        pairs[path] = os.path.join(folder, name)

    if place.root:
        checkout = place.state(place.root).data.get("checkout") or {}
        result["gone"] += [path for path in checkout.get("files", []) if path not in files and os.path.isfile(os.path.join(place.root, *path.split("/")))
                           and path.rsplit("/", 1)[-1] not in result["gone"]]
        result["twins"] = twins(files)
        for path in files:
            if not is_safe(path):
                result["unsafe"].append(path)
            elif path not in pairs and not result["twins"]:
                try:
                    pairs[path] = local_path(place.root, path)
                except ApiError:
                    result["unsafe"].append(path)

    targets = {target: path for path, target in pairs.items()}
    for target in opened:
        other, name = os.path.split(target)
        # Andere lose Ordner zählen nur, wenn sie zum selben Projekt gehören. Sonst wäre jede Welle.FCStd gemeint.
        if other != folder and target not in targets and selection(other) == (project, branch):
            path = find_path(Place(other, project, branch), name)
            if path in files:
                targets[target] = path
    for target, path in targets.items():
        result["paths"][key_of(target)] = path
        if files[path]["lock"]:
            result["locks"][key_of(target)] = {**files[path]["lock"], "path": path}

    for path, target in sorted(pairs.items()):
        file = files[path]
        if "id" not in file or not file.get("changed_in"):
            continue  # der Server ist noch zu alt dafür
        item = {"path": path, "target": target, "file": file, "revision": listing["revision_id"], "local": None, "beside": None}
        part_folder, name = os.path.split(target)
        state = place.state(part_folder)
        base, pushed = state.bases(project, branch).get(name), state.pushed(project, branch).get(name)
        is_known = base is not None and pushed is not None
        is_newer = not is_known or file["changed_in"]["id"] > base
        if not os.path.isfile(target):
            if is_newer or root:
                result["items"].append({**item, "kind": MISSING})
            continue
        if not is_newer:
            continue
        try:
            item["local"] = cached(cache, "raw", target, raw_hash)
            fingerprint = cached(cache, "content", target, content_hash.hash_file)
        except OSError:
            continue  # gerade gelöscht oder nicht lesbar
        if item["local"] == file["hash"]:
            result["known"].append({**item, "fingerprint": fingerprint})
        elif is_known and fingerprint == pushed:
            result["items"].append({**item, "kind": NEWER})
        else:
            beside = _beside(target, file)
            is_beside = os.path.isfile(beside) and cached(cache, "raw", beside, raw_hash) == file["hash"]
            result["items"].append({**item, "kind": BOTH, "beside": os.path.basename(beside) if is_beside else None})
    return result


def _beside(target, file):
    stem, extension = os.path.splitext(target)
    return f"{stem} ({file_name(translate(file['changed_in']['name']))}){extension}"


# --- Holen ---

def size_of(items):
    return sum(item["file"]["size"] for item in items)


def readable(size):
    if size < MB:
        return f"{max(size, 0) / 1024:.0f} KB"
    return f"{size / MB:.0f} MB" if size >= 10 * MB else f"{size / MB:.1f} MB".replace(".", "." if is_english() else ",")


def refusal(items, left):
    """Reicht die Grenze auf dem Server? Das soll da stehen, bevor es losgeht."""
    if left is None or size_of(items) <= left:
        return None
    return t("Das sind {size}, herunterladen kannst du gerade noch {left}. Hol einzelne Dateien oder versuche es morgen wieder.", size=readable(size_of(items)), left=readable(left))


def fetch(report, api, items, in_use=(), is_beside=False):
    """Holt eine Datei nach der anderen. Bricht es ab, bleibt gültig, was schon fertig ist: {"done", "ready", "error"}.

    in_use: Dateien, die in FreeCAD offen sind. Sie werden nur geladen (ready), getauscht wird im Haupt-Thread mit install(),
    weil dort inzwischen jemand weitergezeichnet haben kann.
    """
    result = {"done": [], "ready": [], "error": None}
    total, received = max(1, size_of(items)), 0

    def on_bytes(count):
        nonlocal received
        received += count
        report(t("Hole aus dem Projekt"), min(100, received * 100 // total))

    try:
        report("Verbinde", None)
        api.wake_up(lambda: report("Server wacht auf, das dauert bis zu einer Minute", None))
        for item in items:
            file, folder = item["file"], os.path.dirname(item["target"])
            try:
                os.makedirs(os.path.join(folder, FOLDER), exist_ok=True)
            except OSError as error:
                raise _disk_error(item["target"], error) from None
            # In .gitcad auf derselben Platte, damit das Umbenennen in einem Schritt geht
            temporary = os.path.join(folder, FOLDER, f"laden-{int(file['id'])}.tmp")
            api.download(file["id"], temporary, file["size"], file["hash"], on_bytes)
            loaded = {**item, "temporary": temporary, "fingerprint": content_hash.hash_file(temporary)}
            if is_beside:
                result["done"].append(put_beside(loaded))
            elif item["target"] in in_use:
                result["ready"].append(loaded)
            else:
                result["done"].append(install(loaded))
    except ApiError as error:
        result["error"] = error
    return result


def discard(item):
    _remove(item["temporary"])


def put_beside(item):
    """Legt die Fassung aus dem Projekt neben die eigene, ohne etwas zu ersetzen"""
    wanted = _beside(item["target"], item["file"])
    target, number = wanted, 2
    try:
        while os.path.exists(target) and raw_hash(target) != item["file"]["hash"]:
            stem, extension = os.path.splitext(wanted)
            target, number = f"{stem} {number}{extension}", number + 1
        os.replace(item["temporary"], target)
    except OSError as error:
        raise _disk_error(target, error) from None
    finally:
        _remove(item["temporary"])
    return {**item, "beside": os.path.basename(target)}


def install(item):
    """Tauscht die Datei. Hat sie seit dem Vergleich jemand geändert, bleibt sie, wie sie ist."""
    target = item["target"]
    try:
        current = raw_hash(target) if os.path.exists(target) else None
        if current != item["local"]:
            raise ApiError(t("{name} hat sich gerade geändert und wurde nicht ersetzt. Sieh noch einmal nach.", name=os.path.basename(target)))
        if current:
            keep_copy(target)
        os.replace(item["temporary"], target)
    except OSError as error:  # Windows: noch in einem anderen Programm offen
        raise ApiError(t("{name} konnte nicht ersetzt werden: {reason}", name=os.path.basename(target), reason=error.strerror)) from None
    finally:
        _remove(item["temporary"])
    return item


def keep_copy(path):
    """Kopiert die Fassung von hier nach .gitcad/vorher/ und räumt dort nur eigene ältere Kopien derselben Datei weg"""
    folder = os.path.join(os.path.dirname(path), FOLDER, BEFORE)
    os.makedirs(folder, exist_ok=True)
    stem, extension = os.path.splitext(os.path.basename(path))
    now = time.time()
    stamp = time.strftime("%Y-%m-%d %H-%M-%S", time.localtime(now)) + f"-{int(now * 1000) % 1000:03}"
    copy = os.path.join(folder, f"{stem} ({stamp}){extension}")
    shutil.copy2(path, copy)
    mine = re.compile(re.escape(stem) + r" \(\d{4}-\d\d-\d\d \d\d-\d\d-\d\d-\d{3}\)" + re.escape(extension))
    for old in sorted(name for name in os.listdir(folder) if mine.fullmatch(name))[:-KEPT]:
        _remove(os.path.join(folder, old))
    return copy


# --- Merkzettel, nur im Haupt-Thread ---

def remember(items, project, branch):
    """Was jetzt genau so da liegt wie im Projekt, gilt als unverändert und von diesem Stand"""
    by_folder = {}
    for item in items:
        by_folder.setdefault(os.path.dirname(item["target"]), []).append(item)
    for folder, group in by_folder.items():
        state = State(folder)
        state.data.update(project=project, branch=branch)
        for item in group:
            name = os.path.basename(item["target"])
            if item["beside"]:
                state.data["aside"] = sorted({*state.data["aside"], item["beside"]})
            else:
                state.know(project, branch, name, item["fingerprint"], item["revision"], item["path"])
        state.save()


def start_checkout(root, project, branch, paths):
    """Merkt sich, dass in diesem Ordner das ganze Projekt liegt"""
    state = State(root)
    state.data.update(project=project, branch=branch, checkout={"project": project, "files": sorted(paths)})
    state.save()


def checkout_folder(chosen, project, project_name):
    """Ein leerer Ordner oder einer mit diesem Projekt wird direkt benutzt, sonst entsteht darin einer mit dem Projektnamen"""
    checkout = State(chosen).data.get("checkout")
    try:
        is_empty = not [name for name in os.listdir(chosen) if name not in (".DS_Store", "desktop.ini")]
    except OSError as error:
        raise ApiError(t("Der Ordner konnte nicht gelesen werden: {reason}", reason=error.strerror)) from None
    if is_empty or (checkout and checkout.get("project") == project):
        return chosen
    return os.path.join(chosen, file_name(project_name))


def plan_checkout(report, api, root, project, branch, cache):
    """Was käme alles? Hier wird noch nichts geladen."""
    report(t("Sehe im Projekt nach"), None)
    api.wake_up(lambda: report("Server wacht auf, das dauert bis zu einer Minute", None))
    listing = api.files(project, branch)
    paths = [nfc(file["path"]) for file in listing["files"]]
    if any("id" not in file for file in listing["files"]):
        raise ApiError(t("Der Server ist noch zu alt dafür. Versuche es später noch einmal."))
    other = find_root(root)
    if other and (other != root or State(other).data["checkout"]["project"] != project):
        raise ApiError(t("In diesem Ordner liegt schon ein anderes geholtes Projekt. Wähle einen anderen."))
    pair = twins(paths)
    if pair:
        raise ApiError(t("„{one}“ und „{other}“ wären auf Mac und Windows dieselbe Datei. Benenne im Projekt eine davon um.", one=pair[0], other=pair[1]))
    result = look(report, listing, root, project, branch, [], cache, root)
    return {**result, "files": [path for path in paths if path not in result["unsafe"]]}
