"""Wer arbeitet gerade woran? Entscheidet, was das Panel zu Sperren zeigt. Kennt weder FreeCAD noch Qt.

locks: Datei auf diesem Rechner (key_of) -> {"user_name", "is_mine", "expires_at", "path"}, siehe fetch.look.
Steht eine Datei nicht darin, heißt das nur: keine Sperre bekannt. „Frei“ sagt das Panel deshalb nie.
"""
import html
import os
import unicodedata
from datetime import datetime, timedelta

from .texts import t

SHOWN = 3  # mehr gesperrte Teile werden zusammengefasst


def key_of(path):
    """Der Mac schreibt Umlaute gern in zwei Zeichen (a und ¨)"""
    return unicodedata.normalize("NFC", os.path.abspath(path))


def _until(lock):
    return datetime.fromisoformat(lock["expires_at"].replace("Z", "+00:00"))


def find(locks, path, now=None):
    """Die Sperre auf einer Datei, wenn sie noch gilt. Zwischen zweimal Nachsehen kann sie ablaufen."""
    lock = locks.get(key_of(path)) if path else None
    return lock if lock and _until(lock) > (now or datetime.now().astimezone()) else None


def until_text(lock, now=None):
    """„morgen 14:00 Uhr“ in der Zeit dieses Rechners"""
    now = now or datetime.now().astimezone()
    until = _until(lock).astimezone(now.tzinfo)
    time = f"{until:%H:%M}"
    if until.date() == now.date():
        return t("heute {time} Uhr", time=time)
    if until.date() == (now + timedelta(days=1)).date():
        return t("morgen {time} Uhr", time=time)
    return t("am {day}.{month}. {time} Uhr", day=f"{until:%d}", month=f"{until:%m}", time=time)


def warning(locks, active, parts=(), now=None):
    """(HTML fürs Panel, Text für die Statusleiste), beide leer, wenn es nichts zu warnen gibt.

    active: Datei im Vordergrund. parts: offene Dateien, die sie verwendet.
    """
    lines, short = [], ""
    own = find(locks, active, now)
    if own and not own["is_mine"]:
        name, until = os.path.basename(active), until_text(own, now)
        lines.append(t("<b>{user} arbeitet gerade an {name}</b>, gesperrt bis {until}. Hochladen kannst du sie erst danach.",
                       user=html.escape(own["user_name"]), name=html.escape(name), until=until))
        short = t("{user} arbeitet gerade an {name}, gesperrt bis {until}.", user=own["user_name"], name=name, until=until)
    found = [(os.path.basename(path), lock["user_name"]) for path in sorted(parts) if key_of(path) != key_of(active)
             for lock in [find(locks, path, now)] if lock and not lock["is_mine"]]
    if found:
        text = ", ".join(f"{name} ({user})" for name, user in found[:SHOWN])
        if len(found) > SHOWN:
            text = t("{names} und {count} weitere", names=text, count=len(found) - SHOWN)
        text = t("Auch gesperrt: {names}", names=text) if lines else t("Gesperrt: {names}", names=text)
        lines.append(html.escape(text))
        short = short or text
    return "<br>".join(lines), short


def own_text(locks, active, now=None):
    lock = find(locks, active, now)
    return t("Von dir gesperrt bis {until}", until=until_text(lock, now)) if lock and lock["is_mine"] else ""
