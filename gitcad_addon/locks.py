"""Wer arbeitet gerade woran? Entscheidet, was das Panel zu Sperren zeigt. Kennt weder FreeCAD noch Qt.

locks: Datei auf diesem Rechner (key_of) -> {"user_name", "is_mine", "expires_at", "path"}, siehe fetch.look.
Steht eine Datei nicht darin, heißt das nur: keine Sperre bekannt. „Frei“ sagt das Panel deshalb nie.
"""
import html
import os
import unicodedata
from datetime import datetime, timedelta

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
    days = {now.date(): "heute", (now + timedelta(days=1)).date(): "morgen"}
    return f"{days.get(until.date(), until.strftime('am %d.%m.'))} {until:%H:%M} Uhr"


def warning(locks, active, parts=(), now=None):
    """(HTML fürs Panel, Text für die Statusleiste), beide leer, wenn es nichts zu warnen gibt.

    active: Datei im Vordergrund. parts: offene Dateien, die sie verwendet.
    """
    lines, short = [], ""
    own = find(locks, active, now)
    if own and not own["is_mine"]:
        name, until = os.path.basename(active), until_text(own, now)
        lines.append(f"<b>{html.escape(own['user_name'])} arbeitet gerade an {html.escape(name)}</b>, gesperrt bis {until}. Hochladen kannst du sie erst danach.")
        short = f"{own['user_name']} arbeitet gerade an {name}, gesperrt bis {until}."
    found = [(os.path.basename(path), lock["user_name"]) for path in sorted(parts) if key_of(path) != key_of(active)
             for lock in [find(locks, path, now)] if lock and not lock["is_mine"]]
    if found:
        text = ", ".join(f"{name} ({user})" for name, user in found[:SHOWN])
        if len(found) > SHOWN:
            text += f" und {len(found) - SHOWN} weitere"
        text = f"{'Auch gesperrt' if lines else 'Gesperrt'}: {text}"
        lines.append(html.escape(text))
        short = short or text
    return "<br>".join(lines), short


def own_text(locks, active, now=None):
    lock = find(locks, active, now)
    return f"Von dir gesperrt bis {until_text(lock, now)}" if lock and lock["is_mine"] else ""
