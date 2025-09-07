import datetime
import os
import re
import shlex
import subprocess
from typing import Tuple

from ClearSkyAlerter.constants import INSTALL_STATE_PATH, RESULTS_PATH
from ClearSkyAlerter.src.read_write import read_json


def env_bool(name, default):
    """
        Check for an ENV bool setting, otherwise return a default.
    """
    v = os.environ.get(name, default)
    if v is None: return False
    v = str(v).strip().lower()
    return v in ("1", "true", "yes", "on")

def _run_and_log(cmd: list[str], logfh, announce: str | None = None) -> int:
    """Run a command, tee a short message to stdout, and write full output to the log."""
    if announce:
        print(announce)
    pretty = " ".join(shlex.quote(c) for c in cmd)
    print(f"  $ {pretty}")
    logfh.write(f"$ {pretty}\n")
    logfh.flush()
    proc = subprocess.run(cmd, stdout=logfh, stderr=logfh)
    return proc.returncode

def date_file_modified(file: str) -> str:
    return datetime.datetime.fromtimestamp(os.path.getmtime(file)).isoformat()

def read_install_state():
    return read_json(INSTALL_STATE_PATH)

def status_color(s):
    return {"ok":"green","running":"#3a7bd5","error":"red"}.get(s, "#aaaaaa")


def _parse_coord(s: str) -> float:
    """Parse one latitude/longitude in decimal degrees."""
    if s is None:
        raise ValueError("Empty coordinate")

    u = s.strip().upper()

    # If string starts with + or -, trust that sign
    explicit_sign = None
    if u.lstrip().startswith('-'):
        explicit_sign = -1
    elif u.lstrip().startswith('+'):
        explicit_sign = 1

    # Hemisphere letters
    hemi = set(re.findall(r'[NSEW]', u))
    hemi_sign = -1 if ('S' in hemi or 'W' in hemi) else 1

    # Extract numbers
    nums = [float(x) for x in re.findall(r'[-+]?\d+(?:\.\d+)?', u)]
    if not nums:
        raise ValueError(f"Could not find numbers in '{s}'")

    # Interpret by count: DMS, DM, or D
    if len(nums) >= 3:
        deg, minutes, seconds = nums[:3]
        dd = deg + minutes/60 + seconds/3600
    elif len(nums) == 2:
        deg, minutes = nums
        dd = deg + minutes/60
    else:
        dd = nums[0]

    # Final sign: explicit sign wins, else hemisphere, else +
    sign = explicit_sign if explicit_sign is not None else hemi_sign
    return sign * abs(dd)

def format_latlon(lat_in: str, lon_in: str) -> Tuple[str, str]:
    """Return ('00.00', '00.00') strings for (lat, lon)."""
    lat_dd = _parse_coord(lat_in)
    lon_dd = _parse_coord(lon_in)
    return (f"{lat_dd:.2f}", f"{lon_dd:.2f}")

def hour_sequence_from_range(start, end):
    sH, _ = map(int, start.split(":"))
    eH, _ = map(int, end.split(":"))
    seq = []; h = sH
    for _ in range(25):
        seq.append(h)
        if h == eH: break
        h = (h + 1) % 24
    return seq

def meets_min_consecutive(good_hours_sorted, astro_start, astro_end, min_consec):
    if min_consec <= 1:
        return len(good_hours_sorted) > 0
    if not astro_start or not astro_end or not good_hours_sorted:
        return False
    astro_seq = hour_sequence_from_range(astro_start, astro_end)
    good_set = set(good_hours_sorted)
    run = 0
    for h in astro_seq:
        if h in good_set:
            run += 1
            if run >= min_consec:
                return True
        else:
            run = 0
    return False

def apple_script_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')

def terminal_notifier_path():
    for tn in ("/opt/homebrew/bin/terminal-notifier", "/usr/local/bin/terminal-notifier"):
        if os.path.exists(tn):
            return tn
    return None

def get_last_update():
    data = read_json(RESULTS_PATH)
    last_run = data.get("date")
    return last_run