import os
import pathlib
import subprocess

from ClearSkyAlerter.constants import FLAG_TODAY
from ClearSkyAlerter.src.utils import env_bool, apple_script_escape, terminal_notifier_path

def _osascript_dialog_alert(title, message, config):
    if not env_bool("CLEAR_SKY_ALLOW_DIALOG_FALLBACK", config.get("CLEAR_SKY_ALLOW_DIALOG_FALLBACK","0")):
        return False
    osa = "/usr/bin/osascript"
    title = apple_script_escape(title); message = apple_script_escape(message)
    try:
        subprocess.run([osa, "-e", f'display alert "{title}" message "{message}" as informational'], check=False)
        return True
    except Exception:
        return False

def _terminal_notifier_notify(title, message):
    tn = terminal_notifier_path()
    if not tn: return False
    try:
        subprocess.run([tn, "-title", title, "-message", message], check=False)
        return True
    except Exception:
        return False

def _osascript_notify(title, message):
    osa = "/usr/bin/osascript"
    title = apple_script_escape(title); message = apple_script_escape(message)
    try:
        subprocess.run([osa, "-e", f'display notification "{message}" with title "{title}"'], check=False)
        return True
    except Exception:
        return False

def send_notification(title, message, config):
    if _osascript_notify(title, message): return "sent (osascript)"
    if _terminal_notifier_notify(title, message): return "sent (terminal-notifier)"
    if _osascript_dialog_alert(title, message, config): return "shown (modal dialog)"
    return "failed (osascript + tn)"

def notify_once_today(title, message):
    flag_file = FLAG_TODAY()
    if os.path.exists(flag_file):
        return "suppressed (already sent today)"
    status = send_notification(title, message)
    if status.startswith("sent") or status.startswith("shown"):
        try: pathlib.Path(flag_file).write_text("1", encoding="utf-8")
        except Exception: pass
    return status