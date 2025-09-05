#!/usr/bin/env python3
# <xbar.title>Clear Outside: Astro Dark Good Hours (Multi-Location)</xbar.title>
# <xbar.version>v2.0</xbar.version>
# <xbar.author>Your Friendly Chat Assistant</xbar.author>
# <xbar.desc>Daily background refresh with progress, 5s inter-fetch delay, settings file, and min consecutive hours filter.</xbar.desc>
# <xbar.dependencies>python3</xbar.dependencies>
# <xbar.abouturl>https://clearoutside.com/</xbar.abouturl>

import os, re, sys, pathlib, datetime, urllib.request, subprocess, json, signal
import html as ihtml
import shlex
import math
import time

# =======================
# Config (defaults)
# =======================
def env_bool(name, default_str):
    v = os.environ.get(name, default_str)
    if v is None: return False
    v = str(v).strip().lower()
    return v in ("1", "true", "yes", "on")

DEFAULTS = {
    "CLEAR_SKY_LAT": "28.01",
    "CLEAR_SKY_LON": "-82.75",
    "CLEAR_SKY_SETTINGS_FILE": "clear_sky_settings.txt",
    "CLEAR_SKY_COORDS_FILE": "clear_sky_coords.txt",  # legacy name; treated as settings file too
    "CLEAR_SKY_COORDS": "",
    "CLEAR_SKY_SHOW_NOTIFICATIONS": "1",
    "CLEAR_SKY_NOTIFY_EVERY_RUN": "1",
    "CLEAR_SKY_VERBOSE_DEBUG": "0",
    "CLEAR_SKY_TEST_FILE": "",
    "CLEAR_SKY_ALLOW_DIALOG_FALLBACK": "0",
    "CLEAR_SKY_MIN_CONSEC_GOOD_HOURS": "1",
    # === Astro targets ===
    "CLEAR_SKY_USE_ASTROPLAN": "0",             # master flag
    "CLEAR_SKY_TARGETS_AUTOFETCH": "0",         # auto-build catalog (Phase 2)
    "CLEAR_SKY_ALT_MIN_DEG": "30",              # min altitude
    "CLEAR_SKY_MOON_SEP_MIN_DEG": "30",         # min Moon separation
    "CLEAR_SKY_MAX_MAG": "9.0",                 # optional magnitude cut
    "CLEAR_SKY_LIMIT_TARGETS": "8",             # max targets per night/location
    "CLEAR_SKY_INCLUDE_PLANETS": "1",           # include bright planets
    "CLEAR_SKY_TARGETS_CACHE_DAYS": "30",       # recache frequency
    "CLEAR_SKY_CATALOGS": "messier,ngc,ic",     # catalogs to include
    "CLEAR_SKY_MIN_ALT_DEG": "25",              # adjust to taste
    "CLEAR_SKY_PREFILTER_BY_ALT": "1",          # 1=on, 0=off
    # Require objects to be reachable during astronomical night sometime in the next 12 months
    "CLEAR_SKY_12MO_PREFILTER": "1",
    # How many night samples across the year (per site). 24–48 is a good range.
    "CLEAR_SKY_12MO_SAMPLES": "36",
    # Safety: don’t explode if someone lists dozens of sites
    "CLEAR_SKY_12MO_MAX_SITES": "5",
    # Manage a private venv for non-tech installs (recommended)
    "CLEAR_SKY_MANAGED_VENV": "1",
    # (Advanced) override venv location; default lives next to plugin cache/data
    "CLEAR_SKY_VENV_DIR": "",
}

ENV_SNAPSHOT = dict(os.environ)

def plugin_dir() -> str:
    try:
        return os.path.dirname(os.path.realpath(__file__))
    except Exception:
        return os.getcwd()

def resolve_path_relative_to_plugin(path_hint: str, default_name: str) -> str:
    name = (path_hint or "").strip() or default_name
    if os.path.isabs(name):
        return name
    return os.path.join(plugin_dir(), name)


def parse_settings_file(path: str):
    configurations = {}; standalone_coordinates = []
    if not os.path.exists(path): return configurations, standalone_coordinates
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#"): continue
                if "#" in line: line = line.split("#", 1)[0].strip()
                m_kv = re.match(r'^([A-Za-z0-9_]+)\s*=\s*(.*)$', line)
                if m_kv:
                    key, val = m_kv.group(1).strip(), m_kv.group(2).strip()
                    if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
                        val = val[1:-1]
                    configurations[key] = val
                    continue
                m_trip = re.match(
                    r'^([+-]?\d+(?:\.\d+)?)\s*,\s*([+-]?\d+(?:\.\d+)?)'
                    r'(?:\s*,\s*(.+?))?$', line
                )
                if m_trip:
                    lat, lon, label = m_trip.group(1), m_trip.group(2), m_trip.group(3)
                    if label:
                        label = label.strip().strip('"').strip("'")
                    standalone_coordinates.append((lat, lon, label or None))
    except Exception:
        pass
    return configurations, standalone_coordinates

# =========
# Config load
# =========
def load_config():
    cfg = dict(DEFAULTS)
    settings_path = ENV_SNAPSHOT.get("CLEAR_SKY_SETTINGS_FILE", "").strip()
    if not settings_path:
        settings_path = ENV_SNAPSHOT.get("CLEAR_SKY_COORDS_FILE", "").strip()
    resolved_settings = resolve_path_relative_to_plugin(settings_path, DEFAULTS["CLEAR_SKY_SETTINGS_FILE"])
    file_cfg, file_coords = parse_settings_file(resolved_settings)
    cfg.update(file_cfg)
    for k in DEFAULTS.keys():
        if k in ENV_SNAPSHOT and len(ENV_SNAPSHOT[k].strip()) > 0:
            cfg[k] = ENV_SNAPSHOT[k].strip()
    cfg["_settings_file_resolved"] = resolved_settings
    cfg["_file_coords"] = file_coords
    return cfg

CONFIG = load_config()



# SwiftBar data/cache
PLUGIN_DATA_PATH = os.environ.get("SWIFTBAR_PLUGIN_DATA_PATH") or os.environ.get("SWIFTBAR_PLUGIN_CACHE_PATH") \
                   or os.path.expanduser("~/.cache/SwiftBar/ClearOutside")
pathlib.Path(PLUGIN_DATA_PATH).mkdir(parents=True, exist_ok=True)

RESULTS_PATH    = os.path.join(PLUGIN_DATA_PATH, "last_results.json")
PROGRESS_PATH   = os.path.join(PLUGIN_DATA_PATH, "progress.json")
LOCK_PATH       = os.path.join(PLUGIN_DATA_PATH, "refresh.lock")
CATALOG_PATH    = os.path.join(PLUGIN_DATA_PATH, "targets_catalog.json")
# Managed venv + installer state/logs
VENV_DIR = os.path.expanduser(
    CONFIG.get("CLEAR_SKY_VENV_DIR", "").strip()
    or os.path.join(PLUGIN_DATA_PATH, "venv")
)
INSTALL_LOG_PATH = os.path.join(PLUGIN_DATA_PATH, "install.log")
INSTALL_STATE_PATH = os.path.join(PLUGIN_DATA_PATH, "install_state.json")
CATALOG_LOG_PATH   = os.path.join(PLUGIN_DATA_PATH, "catalog_build.log")
CATALOG_STATE_PATH = os.path.join(PLUGIN_DATA_PATH, "catalog_state.json")

FLAG_TODAY = lambda: os.path.join(PLUGIN_DATA_PATH, f"notified_{datetime.date.today().isoformat()}.flag")

# ==============
# Helper funcs
# ==============
import math

def _ha_max_hours(lat_deg: float, dec_deg: float, alt_min_deg: float) -> float:
    """
    Maximum |hour angle| (in hours) where altitude >= alt_min is achievable
    at latitude 'lat' for declination 'dec'. Uses:
      sin(h) = sin(phi) * sin(dec) + cos(phi) * cos(dec) * cos(HA)
    Solve at h = alt_min for the HA boundary. Handles "always" and "never".
    """
    phi = math.radians(lat_deg)
    dec = math.radians(dec_deg)
    h = math.radians(alt_min_deg)

    num = math.sin(h) - math.sin(phi) * math.sin(dec)
    den = math.cos(phi) * math.cos(dec)

    # If the denominator ~0, treat carefully (near poles)
    if abs(den) < 1e-12:
        # Altitude does not depend on HA in the usual way; check transit altitude
        alt_at_transit = math.degrees(
            math.asin(math.sin(phi) * math.sin(dec) + math.cos(phi) * math.cos(dec))
        )
        return 12.0 if alt_at_transit >= alt_min_deg else 0.0

    x = num / den
    if x <= -1.0:
        return 12.0   # visible for all hour angles (circumpolar above threshold)
    if x >=  1.0:
        return 0.0    # never reaches the altitude

    ha_rad = math.acos(x)
    return math.degrees(ha_rad) / 15.0  # convert degrees to hours


def _compute_night_lst_ranges_for_site(lat_deg: float, lon_deg: float, samples: int = 36):
    """
    For the next ~12 months, sample ~`samples` nights evenly spaced.
    Return list of (lst_start_hours, lst_end_hours) for each astronomical night.
    Handles wrap (we'll keep start<=end in "unwrapped hours" by adding 24 if needed).
    """
    from datetime import datetime, timezone
    from astropy.time import Time
    import astropy.units as u
    from astropy.coordinates import EarthLocation
    from astroplan import Observer

    # Start today at 00:00 UTC
    t0 = Time(
        datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0),
        scale="utc",
    )
    # ~365 days span
    step = (365.0 / max(1, samples)) * u.day

    loc = EarthLocation(lat=lat_deg*u.deg, lon=lon_deg*u.deg)
    obs = Observer(location=loc)

    lst_ranges = []
    for i in range(samples):
        mid = t0 + (i * step)  # evenly spaced across the year

        # Try to get the night that straddles "mid" (move ±18h to find evening/morning twilights)
        try:
            t_even = obs.twilight_evening_astronomical(mid - 12*u.hour, which="next")    # next evening
            t_morn = obs.twilight_morning_astronomical(mid + 12*u.hour, which="previous")# previous morning
            # If morning is before evening, we were between; flip order
            if t_morn > t_even:
                # Take previous evening and next morning
                t_even = obs.twilight_evening_astronomical(mid - 36*u.hour, which="next")
                t_morn = obs.twilight_morning_astronomical(mid + 36*u.hour, which="previous")
        except Exception:
            # Some sites/dates have no astronomical night; skip
            continue

        try:
            lst1 = (t_even.sidereal_time('apparent', longitude=loc.lon)).hour
            lst2 = (t_morn.sidereal_time('apparent', longitude=loc.lon)).hour
        except Exception:
            continue

        # Unwrap so the interval is forward-going
        if lst2 <= lst1:
            lst2 += 24.0
        lst_ranges.append((lst1, lst2))
    return lst_ranges  # each as (start,end) possibly >24 at end

def _visible_in_next_12mo_any_site(item, sites_lst_ranges, min_alt_deg: float) -> bool:
    """
    item: dict with 'ra_hour', 'dec_deg'
    sites_lst_ranges: list of dicts [{ 'lat':.., 'lst_ranges':[(a,b),...]}]
    Returns True if there exists a site AND sampled night where the object
    can reach >= min_alt during that night.
    """
    ra = item.get("ra_hour")
    dec = item.get("dec_deg")
    if ra is None or dec is None:
        return True  # be conservative if data missing

    ra_list = (ra, ra+24.0, ra-24.0)  # for wrap comparisons

    for site in sites_lst_ranges:
        lat = site["lat"]
        ha_max = _ha_max_hours(lat, dec, min_alt_deg)  # half-window around LST where object is above min_alt
        if ha_max <= 0.0:
            continue  # this site can never reach min_alt for this dec

        pad = ha_max
        for (lst_a, lst_b) in site["lst_ranges"]:
            # Expand LST interval by ±ha_max
            a = lst_a - pad
            b = lst_b + pad
            for r in ra_list:
                if a <= r <= b:
                    return True
    return False



def _dec_window_for_site(lat_deg: float, min_alt_deg: float) -> tuple[float, float]:
    """
    For an object to EVER reach altitude >= min_alt at latitude 'lat',
    declination must satisfy |lat - dec| <= 90 - min_alt.
    Returns a [dec_min, dec_max] window clipped to [-90, +90].
    """
    span = 90.0 - float(min_alt_deg)
    dec_min = max(-90.0, float(lat_deg) - span)
    dec_max = min( 90.0, float(lat_deg) + span)
    return (dec_min, dec_max)

def _union_intervals(intervals: list[tuple[float,float]]) -> list[tuple[float,float]]:
    """Merge overlapping [a,b] intervals; return disjoint union."""
    if not intervals: return []
    ints = sorted((min(a,b), max(a,b)) for a,b in intervals)
    out = [ints[0]]
    for a,b in ints[1:]:
        la, lb = out[-1]
        if a <= lb:
            out[-1] = (la, max(lb, b))
        else:
            out.append((a,b))
    return out

def _prefilter_by_declination(items: list[dict], dec_windows: list[tuple[float,float]]) -> list[dict]:
    """
    Keep item if its dec lies inside ANY of the provided windows.
    If an item has unknown dec, we keep it (conservative).
    Assumes items have 'dec_deg'.
    """
    if not dec_windows: return items
    kept = []
    for it in items:
        dec = it.get("dec_deg")
        if dec is None:
            kept.append(it); continue
        d = float(dec)
        for lo, hi in dec_windows:
            if lo <= d <= hi:
                kept.append(it)
                break
    return kept

def _status_color(s):
    return {"ok":"green","running":"#3a7bd5","error":"red"}.get(s, "#aaaaaa")

def _catalog_state():
    return read_json(CATALOG_STATE_PATH, {})  # stage/status/msg/pid, etc.

def _cat_state_update(**kw):
    """Write catalog build state (stage/status/msg/…); also records pid for cancel."""
    st = {"ts": datetime.datetime.now().isoformat(), "pid": os.getpid(), **kw}
    write_json(CATALOG_STATE_PATH, st)

def _cat_state_clear():
    try: os.remove(CATALOG_STATE_PATH)
    except Exception: pass

def _cat_log_open():
    os.makedirs(os.path.dirname(CATALOG_LOG_PATH) or ".", exist_ok=True)
    return open(CATALOG_LOG_PATH, "a", encoding="utf-8")

def _cat_print(line: str, logfh=None):
    print(line, flush=True)
    if logfh:
        logfh.write(line + "\n"); logfh.flush()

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

def _write_install_state(**kw):
    try:
        write_json(INSTALL_STATE_PATH, {"ts": datetime.datetime.now().isoformat(), **kw})
    except Exception:
        pass

def _read_install_state():
    return read_json(INSTALL_STATE_PATH, {})

def _python_candidates():
    # Try current interpreter first, then common Homebrew/system paths.
    cands = [sys.executable]
    for p in ["/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3"]:
        if p not in cands and os.path.exists(p):
            cands.append(p)
    return cands

def _make_venv(py):
    os.makedirs(os.path.dirname(VENV_DIR) or ".", exist_ok=True)
    _write_install_state(stage="venv", msg=f"Creating venv with {py}", status="running")
    cmd = [py, "-m", "venv", VENV_DIR]
    with open(INSTALL_LOG_PATH, "a") as log:
        log.write(f"$ {' '.join(cmd)}\n")
        proc = subprocess.run(cmd, stdout=log, stderr=log)
    if proc.returncode != 0:
        raise RuntimeError("venv creation failed")
    # Return venv python path
    vpy = os.path.join(VENV_DIR, "bin", "python3")
    if not os.path.exists(vpy):
        # fallback for some layouts
        vpy = os.path.join(VENV_DIR, "bin", "python")
    return vpy

def _pip_install(vpy, pkgs):
    _write_install_state(stage="pip", msg="Upgrading pip/setuptools/wheel…", status="running")
    with open(INSTALL_LOG_PATH, "a") as log:
        for cmd in (
            [vpy, "-m", "pip", "install", "--upgrade", "pip", "setuptools", "wheel"],
            [vpy, "-m", "pip", "install", "--upgrade"] + pkgs,
        ):
            log.write(f"$ {' '.join(cmd)}\n")
            proc = subprocess.run(cmd, stdout=log, stderr=log)
            if proc.returncode != 0:
                raise RuntimeError(f"pip failed: {' '.join(cmd)}")

def _venv_python():
    # Return venv python if exists
    for n in ("python3", "python"):
        p = os.path.join(VENV_DIR, "bin", n)
        if os.path.exists(p):
            return p
    return None

def _astro_imports_ok(py=None):
    # Check if packages import in the given python
    code = (
        "ok=True\n"
        "try:\n"
        " import numpy, astropy, astroplan, astroquery\n"
        "except Exception:\n"
        " ok=False\n"
        "print('OK' if ok else 'NO')\n"
    )
    py = py or sys.executable
    try:
        r = subprocess.run([py, "-c", code], text=True, capture_output=True)
        return r.returncode == 0 and "OK" in (r.stdout or "")
    except Exception:
        return False

def _spawn_installer():
    # Run installer in background, write progress to log/state
    plugin_path = os.path.realpath(__file__)
    subprocess.Popen(
        ["/usr/bin/env", "python3", plugin_path, "--install-deps"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
    )

def _reexec_in(py, args):
    # Re-exec current plugin in a different interpreter (venv) with same args
    os.execv(py, [py, os.path.realpath(__file__)] + args)


def _parse_catalogs(s: str) -> set[str]:
    if not s:
        return {"messier"}
    toks = [t.strip().lower() for t in re.split(r"[,\s]+", s) if t.strip()]
    allowed = {"messier", "ngc", "ic"}
    return {t for t in toks if t in allowed}

def clear_all_data(kill_worker=True, clear_flags=True):
    """
    Remove results/progress/lock and (optionally) notification flags.
    If a worker refresh is running, terminate it first.
    """
    # Stop running worker so it doesn't recreate files right away
    if kill_worker:
        lock = lock_read()
        pid = lock.get("pid")
        if pid and is_proc_alive(pid):
            try:
                os.kill(pid, signal.SIGTERM)
            except Exception:
                pass
    # Remove cache/lock/progress
    for p in (RESULTS_PATH, PROGRESS_PATH, LOCK_PATH):
        try:
            os.remove(p)
        except Exception:
            pass
    # Remove all "notified_*.flag" so notifications can fire again today
    if clear_flags:
        try:
            for fp in pathlib.Path(PLUGIN_DATA_PATH).glob("notified_*.flag"):
                try:
                    fp.unlink()
                except Exception:
                    pass
        except Exception:
            pass

def venv_dir() -> str:
    return os.path.join(plugin_dir(), ".venv")

def venv_python() -> str | None:
    candidates = [
        os.path.join(venv_dir(), "bin", "python3"),
        os.path.join(venv_dir(), "bin", "python"),
    ]
    for p in candidates:
        if os.path.exists(p):
            return p
    return None

def astro_engine_detected() -> bool:
    """Heuristic: do we have a venv with a Python interpreter?"""
    return venv_python() is not None

def astro_engine_check(python_path: str | None = None) -> tuple[bool, str]:
    """
    Run a friendly, self-contained check in the given Python.
    Returns (ok, combined_output). ok is True only if all packages are present.
    """
    py = python_path or sys.executable
    code = (
        "import sys, importlib\n"
        "lines=[]\n"
        "def add(s): lines.append(s)\n"
        "py=sys.executable\n"
        "is_venv = hasattr(sys, 'base_prefix') and sys.prefix != sys.base_prefix\n"
        "add('🔭 Astronomy engine check')\n"
        "add(f'• Python: {py}')\n"
        "add(f'• Version: {sys.version.split()[0]}  (venv: {\"yes\" if is_venv else \"no\"})')\n"
        "missing=[]\n"
        "def mod_version(name, mod):\n"
        "    try:\n"
        "        import importlib.metadata as im\n"
        "        return im.version(name)\n"
        "    except Exception:\n"
        "        return getattr(mod, '__version__', 'unknown')\n"
        "pkgs=[('numpy','NumPy'),('astropy','Astropy'),('astroplan','astroplan'),('astroquery','astroquery')]\n"
        "add('\\nPackages:')\n"
        "for name, label in pkgs:\n"
        "    try:\n"
        "        mod = importlib.import_module(name)\n"
        "        ver = mod_version(name, mod)\n"
        "        add(f'  ✅ {label} {ver}')\n"
        "    except Exception:\n"
        "        missing.append(name)\n"
        "        add(f'  ❌ {label} — not installed')\n"
        "if missing:\n"
        "    add('\\nResult: ❌ Missing ' + str(len(missing)) + ' package(s).')\n"
        "    add('Next step: choose “Install/Repair astronomy engine” in the ClearSkies menu.')\n"
        "    exit_code = 1\n"
        "else:\n"
        "    add('\\nResult: ✅ All required packages are installed and ready!')\n"
        "    exit_code = 0\n"
        "print('\\n'.join(lines))\n"
        "sys.exit(exit_code)\n"
    )
    proc = subprocess.run([py, "-c", code], text=True, capture_output=True)
    ok = (proc.returncode == 0)
    msg = (proc.stdout or "") + (proc.stderr or "")
    return ok, msg

def debug(msg):
    # Read from CONFIG after it is loaded
    if env_bool("CLEAR_SKY_VERBOSE_DEBUG", CONFIG.get("CLEAR_SKY_VERBOSE_DEBUG", "0")):
        print(f"🔧 {msg}")

def apple_script_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')

def _osascript_notify(title, message):
    osa = "/usr/bin/osascript"
    title = apple_script_escape(title); message = apple_script_escape(message)
    try:
        subprocess.run([osa, "-e", f'display notification "{message}" with title "{title}"'], check=False)
        return True
    except Exception:
        return False

def terminal_notifier_path():
    for tn in ("/opt/homebrew/bin/terminal-notifier", "/usr/local/bin/terminal-notifier"):
        if os.path.exists(tn):
            return tn
    return None

def _terminal_notifier_notify(title, message):
    tn = terminal_notifier_path()
    if not tn: return False
    try:
        subprocess.run([tn, "-title", title, "-message", message], check=False)
        return True
    except Exception:
        return False

def _osascript_dialog_alert(title, message):
    if not env_bool("CLEAR_SKY_ALLOW_DIALOG_FALLBACK", CONFIG.get("CLEAR_SKY_ALLOW_DIALOG_FALLBACK","0")):
        return False
    osa = "/usr/bin/osascript"
    title = apple_script_escape(title); message = apple_script_escape(message)
    try:
        subprocess.run([osa, "-e", f'display alert "{title}" message "{message}" as informational'], check=False)
        return True
    except Exception:
        return False

def send_notification(title, message):
    if _osascript_notify(title, message): return "sent (osascript)"
    if _terminal_notifier_notify(title, message): return "sent (terminal-notifier)"
    if _osascript_dialog_alert(title, message): return "shown (modal dialog)"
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

def read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default

def write_json(path, obj):
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f)
        os.replace(tmp, path)
    except Exception:
        pass

def catalog_load():
    return read_json(CATALOG_PATH, {})

def catalog_save(payload: dict):
    write_json(CATALOG_PATH, payload)

def catalog_info():
    data = catalog_load()
    if not data:
        return {"exists": False}
    items = data.get("items", [])
    generated = data.get("generated")
    source = data.get("source", "unknown")
    return {
        "exists": True,
        "count": len(items),
        "generated": generated,
        "source": source,
    }

def catalog_is_stale(max_age_days: int) -> bool:
    info = catalog_info()
    if not info.get("exists"):
        return True
    try:
        ts = datetime.datetime.fromisoformat(info["generated"])
    except Exception:
        return True
    age = datetime.datetime.now() - ts
    return age.days >= max_age_days

def _hms_to_hours(s: str) -> float:
    # Accept "hh mm ss.s" or "hh:mm:ss.s"
    parts = re.split(r'[:\s]+', s.strip())
    h = float(parts[0]); m = float(parts[1]) if len(parts) > 1 else 0.0; sec = float(parts[2]) if len(parts) > 2 else 0.0
    return h + m/60.0 + sec/3600.0

def _dms_to_deg(s: str) -> float:
    # Accept "+dd mm ss" or "-dd:mm:ss"
    s = s.strip().replace("−", "-")  # normalize minus
    sign = -1.0 if s.startswith("-") else 1.0
    s = s.lstrip("+-")
    parts = re.split(r'[:\s]+', s)
    d = float(parts[0]); m = float(parts[1]) if len(parts) > 1 else 0.0; sec = float(parts[2]) if len(parts) > 2 else 0.0
    return sign * (abs(d) + m/60.0 + sec/3600.0)

# --- NGC/IC helpers -------------------------------------------------

def _row_get(row, key):
    try:
        return row[key]
    except Exception:
        return None

def _parse_ngcic_name(name: str):
    """
    Normalize a VizieR 'Name' field into ('ngc'|'ic', 'NGC ####'|'IC ####').
    Fallback: bare number -> NGC.
    """
    import re
    s = (name or "").strip()
    if not s:
        return ("ngc", "NGC ?")

    up = s.upper()
    # IC may appear as "IC ####" or "I####"
    if up.startswith("IC"):
        n = re.sub(r"[^0-9]", "", s)
        return ("ic", f"IC {n}" if n else "IC")
    if up.startswith("I") and not up.startswith("IV"):
        n = re.sub(r"[^0-9]", "", s)
        return ("ic", f"IC {n}" if n else "IC")

    # Default: treat as NGC (many rows are just numbers like '7801')
    n = re.sub(r"[^0-9]", "", s)
    return ("ngc", f"NGC {n}" if n else s)

def _coo_to_icrs_deg_row(row):
    """
    Return (ra_deg, dec_deg) in ICRS.
    Tries RAdeg/DEdeg, then RAJ2000/DEJ2000 (sexagesimal or deg),
    then RAB2000/DEB2000 (B1950 → ICRS), then RA/DEC.
    """
    from astropy.coordinates import SkyCoord
    import astropy.units as u

    # 1) numeric degrees
    rd, dd = _row_get(row, "RAdeg"), _row_get(row, "DEdeg")
    try:
        if rd is not None and dd is not None:
            return float(rd), float(dd)
    except Exception:
        pass

    # 2) J2000 sexagesimal/decimal
    raj, dej = _row_get(row, "RAJ2000"), _row_get(row, "DEJ2000")
    if raj is not None and dej is not None:
        try:
            try:
                c = SkyCoord(raj, dej, unit=(u.hourangle, u.deg), frame="icrs")
            except Exception:
                c = SkyCoord(float(raj), float(dej), unit=(u.deg, u.deg), frame="icrs")
            return float(c.ra.deg), float(c.dec.deg)
        except Exception:
            pass

    # 3) B1950 sexagesimal (RAB2000/DEB2000) → convert FK4(B1950) → ICRS
    rab, deb = _row_get(row, "RAB2000"), _row_get(row, "DEB2000")
    if rab is not None and deb is not None:
        try:
            c = SkyCoord(rab, deb, unit=(u.hourangle, u.deg), frame="fk4", equinox="B1950")
            c = c.icrs
            return float(c.ra.deg), float(c.dec.deg)
        except Exception:
            pass

    # 4) last resort: RA/DEC
    ra, de = _row_get(row, "RA"), _row_get(row, "DEC")
    if ra is not None and de is not None:
        try:
            try:
                c = SkyCoord(ra, de, unit=(u.hourangle, u.deg), frame="icrs")
            except Exception:
                c = SkyCoord(float(ra), float(de), unit=(u.deg, u.deg), frame="icrs")
            return float(c.ra.deg), float(c.dec.deg)
        except Exception:
            pass

    return (None, None)

def _extract_mag(row):
    """
    Try various magnitude columns; return float or None.
    Common candidates: Vmag, V, mag, Mag (strings like '--' are ignored).
    """
    for key in ("Vmag", "V", "mag", "Mag"):
        v = _row_get(row, key)
        if v is None:
            continue
        s = str(v).strip()
        if not s or s == "--":
            continue
        try:
            return float(s)
        except Exception:
            continue
    return None


def _fetch_messier_catalog_via_astroquery(max_mag: float | None = None) -> dict:
    """
    Build a Messier catalog via SIMBAD (case-insensitive col handling).
    Returns payload: {'generated','source','count','items':[...]}.
    """
    try:
        from astroquery.simbad import Simbad
        from astropy.coordinates import SkyCoord
        import astropy.units as u
        from astropy.table import Table
        import numpy as np
    except Exception as e:
        raise RuntimeError(f"astroquery/astropy not available in this Python: {e}")

    names = [f"M{n}" for n in range(1, 111)]

    sim = Simbad()
    # Ask for type + V-band mag (new 'V' name), fallback to legacy 'flux(V)'
    try:
        sim.add_votable_fields("otype", "V")
    except Exception:
        try:
            sim.add_votable_fields("otype", "flux(V)")
        except Exception:
            sim.add_votable_fields("otype")

    # Query (one shot; fallback to batches)
    result = None
    try:
        result = sim.query_objects(names)
    except Exception:
        parts = []
        for i in range(0, len(names), 20):
            try:
                t = sim.query_objects(names[i:i+20])
                if t is not None and len(t) > 0:
                    parts.append(t)
            except Exception:
                continue
        if parts:
            result = Table.vstack(parts)

    if result is None or len(result) == 0:
        raise RuntimeError("SIMBAD returned no Messier results")

    # ---------- case-insensitive column resolver ----------
    colset = {c.lower(): c for c in result.colnames}

    def find_col(*candidates):
        for cand in candidates:
            key = cand.lower()
            if key in colset:
                return colset[key]
        return None

    main_col   = find_col("MAIN_ID", "main_id")
    ra_sx_col  = find_col("RA", "ra")           # sexagesimal (usual default)
    dec_sx_col = find_col("DEC", "dec")
    ra_deg_col = find_col("RA_d", "ra_d")       # decimal deg (rare unless requested)
    dec_deg_col= find_col("DEC_d", "dec_d")
    mag_col    = find_col("V", "FLUX_V", "flux_V", "v")
    otype_col  = find_col("OTYPE", "otype")

    # Utility: is a value effectively missing?
    def _is_missing(x) -> bool:
        try:
            if x is None: return True
            # masked?
            if getattr(x, "mask", False) is True: return True
            s = str(x).strip()
            return (s == "" or s == "--" or s.lower() == "nan")
        except Exception:
            return True

    items = []
    failures = 0
    verbose = env_bool("CLEAR_SKY_VERBOSE_DEBUG", CONFIG.get("CLEAR_SKY_VERBOSE_DEBUG", "0"))

    for row in result:
        try:
            main_id = str(row[main_col]) if main_col else None

            ra_hour = None
            dec_deg = None

            # Prefer decimal if both present (not typical unless explicitly requested)
            if ra_deg_col and dec_deg_col and not _is_missing(row[ra_deg_col]) and not _is_missing(row[dec_deg_col]):
                try:
                    ra_deg = float(str(row[ra_deg_col]).strip())
                    dec_deg = float(str(row[dec_deg_col]).strip())
                    ra_hour = ra_deg / 15.0
                except Exception:
                    ra_hour = None
                    dec_deg = None

            # Fallback to sexagesimal strings (most common SIMBAD default)
            if (ra_hour is None or dec_deg is None) and ra_sx_col and dec_sx_col:
                raw_ra  = row[ra_sx_col]
                raw_dec = row[dec_sx_col]
                if not _is_missing(raw_ra) and not _is_missing(raw_dec):
                    ra_s  = str(raw_ra).replace("  ", " ").strip()
                    dec_s = str(raw_dec).replace("  ", " ").strip()
                    c = SkyCoord(ra_s, dec_s, unit=(u.hourangle, u.deg), frame="icrs")
                    ra_hour = float(c.ra.hour)
                    dec_deg = float(c.dec.deg)

            if ra_hour is None or dec_deg is None:
                failures += 1
                if verbose:
                    print(f"[catalog debug] missing/failed coords for {main_id}")
                continue

            # Magnitude (optional)
            mag_v = None
            if mag_col and not _is_missing(row[mag_col]):
                try:
                    mag_v = float(str(row[mag_col]).strip())
                except Exception:
                    mag_v = None

            # Optional magnitude filter
            if max_mag is not None and mag_v is not None and mag_v > max_mag:
                continue

            # Object type (optional)
            otype = str(row[otype_col]) if otype_col else None

            # Normalize Messier name (MAIN_ID often "M  31")
            name_norm = (main_id or "").replace(" ", "") or (main_id or "")
            if not name_norm.upper().startswith("M"):
                name_norm = main_id or "Unknown"

            items.append({
                "name": name_norm,
                "main_id": main_id,
                "ra_hour": ra_hour,
                "dec_deg": dec_deg,
                "mag_v": mag_v,
                "otype": otype,
            })
        except Exception as e:
            failures += 1
            if verbose:
                print(f"[catalog debug] row failed: {e}")
            continue

    payload = {
        "generated": datetime.datetime.now().isoformat(timespec="seconds"),
        "source": "SIMBAD Messier",
        "count": len(items),
        "items": items,
    }

    if payload["count"] == 0:
        # Always print a concise diagnostic so we can adjust quickly.
        try:
            print(f"[catalog debug] total_rows={len(result)}  failures={failures}")
            print(f"[catalog debug] columns={result.colnames}")
            sample = []
            for i in range(min(5, len(result))):
                r = result[i]
                sample.append({
                    "main_id": (str(r[main_col]) if main_col else None),
                    "ra": (str(r[ra_sx_col]) if ra_sx_col else None),
                    "dec": (str(r[dec_sx_col]) if dec_sx_col else None),
                    "ra_d": (str(r[ra_deg_col]) if ra_deg_col else None),
                    "dec_d": (str(r[dec_deg_col]) if dec_deg_col else None),
                    "V": (str(r[mag_col]) if mag_col else None),
                    "otype": (str(r[otype_col]) if otype_col else None),
                })
            print(f"[catalog debug] sample_rows={sample}")
        except Exception:
            pass

    return payload

def _fetch_ngc_ic_via_vizier(wanted={"ngc", "ic"}, server=None, timeout=60):
    """
    Query VizieR NGC2000.0 (VII/118/ngc2000), normalize names, convert coords.
    Returns a list of items: {catalog, name, ra_hour, dec_deg, mag_v}.
    """
    import time
    from astroquery.vizier import Vizier, conf

    t0 = time.time()
    # Mirror + timeout (optional)
    if server:
        if not server.startswith("http"):
            server = "https://" + server
        conf.server = server
    try:
        Vizier.TIMEOUT = int(timeout)
    except Exception:
        Vizier.TIMEOUT = 60

    # Pull the table with all relevant columns
    v = Vizier(
        columns=[
            "Name", "NAME", "NGC", "IC",
            "RAdeg", "DEdeg", "RAJ2000", "DEJ2000", "RAB2000", "DEB2000",
            "Vmag", "V", "mag"
        ],
        row_limit=-1
    )
    tabs = v.get_catalogs("VII/118/ngc2000")
    if not tabs:
        print("       got NGC=0 IC=0 (no tables)")
        return []

    # TableList can be indexed; the main table is at index 0
    tbl = tabs[0]
    out = []
    for r in tbl:
        # choose a name field
        rawname = None
        for key in ("Name", "NAME", "NGC", "IC"):
            val = _row_get(r, key)
            if val is not None and str(val).strip():
                rawname = str(val)
                break

        cat, disp = _parse_ngcic_name(rawname)
        if cat not in wanted:
            continue

        ra_deg, dec_deg = _coo_to_icrs_deg_row(r)
        if ra_deg is None or dec_deg is None:
            continue

        mag = _extract_mag(r)
        out.append({
            "catalog": cat,
            "name": disp,
            "ra_hour": float(ra_deg) / 15.0,
            "dec_deg": float(dec_deg),
            "mag_v": mag
        })

    dur = time.time() - t0
    n_ngc = sum(1 for x in out if x["catalog"] == "ngc")
    n_ic  = sum(1 for x in out if x["catalog"] == "ic")
    print(f"       got NGC={n_ngc} IC={n_ic} in {dur:.1f}s")
    return out


def _vizier_fetch(cat_id: str, id_col_candidates: list[str], extra_cols: list[str] | None = None):
    """
    Fetch a VizieR table and return a list of dicts:
      {"id": <string>, "ra_hour": <float>, "dec_deg": <float>}
    - Tries decimal RA/Dec first (RAJ2000/DEJ2000, _RA.icrs/_DE.icrs, RAdeg/DEdeg)
    - Falls back to sexagesimal RA/DEC via SkyCoord
    """
    from astroquery.vizier import Vizier
    from astropy.table import Table
    from astropy.coordinates import SkyCoord
    import astropy.units as u

    # IMPORTANT: request coordinate columns explicitly
    base_cols = ["*","+_RA.icrs","+_DE.icrs","RAJ2000","DEJ2000","RAdeg","DEdeg","RA","DEC"]
    if extra_cols:
        base_cols += extra_cols

    v = Vizier(columns=base_cols, row_limit=-1)

    try:
        tables = v.get_catalogs(cat_id)
    except Exception:
        return []

    if not tables:
        return []

    def pick_col(colnames, *candidates):
        # exact
        for c in candidates:
            if c in colnames:
                return c
        # case-insensitive
        low = {c.lower(): c for c in colnames}
        for c in candidates:
            if c.lower() in low:
                return low[c.lower()]
        return None

    out = []
    for t in tables:
        cn = t.colnames
        # Coordinate candidates (decimal first)
        ra_deg  = pick_col(cn, "RAJ2000", "_RA.icrs", "RAdeg")
        de_deg  = pick_col(cn, "DEJ2000", "_DE.icrs", "DEdeg")
        ra_sx   = pick_col(cn, "RA")     # sexagesimal
        de_sx   = pick_col(cn, "DEC")
        id_col  = pick_col(cn, *id_col_candidates) or pick_col(cn, "Name", "NAME", "ID", "main_id", "Object")

        for row in t:
            try:
                ident = str(row[id_col]) if id_col else None
                if not ident:
                    continue

                ra_hour_val, dec_deg_val = None, None
                if ra_deg and de_deg and (row[ra_deg] is not None) and (row[de_deg] is not None):
                    try:
                        ra_val = float(row[ra_deg]); de_val = float(row[de_deg])
                        ra_hour_val = ra_val / 15.0; dec_deg_val = de_val
                    except Exception:
                        ra_hour_val, dec_deg_val = None, None

                if (ra_hour_val is None or dec_deg_val is None) and ra_sx and de_sx and row[ra_sx] and row[de_sx]:
                    c = SkyCoord(str(row[ra_sx]), str(row[de_sx]), unit=(u.hourangle, u.deg))
                    ra_hour_val = float(c.ra.hour); dec_deg_val = float(c.dec.deg)

                if ra_hour_val is None or dec_deg_val is None:
                    continue

                out.append({"id": ident.strip(), "ra_hour": ra_hour_val, "dec_deg": dec_deg_val})
            except Exception:
                continue
    return out

def fetch_ngc_ic(wanted={"ngc", "ic"}):
    """
    Fetch NGC+IC from VizieR 'VII/118/ngc2000' (The NGC 2000.0).
    Returns a list of dicts: {catalog, name, ra_hour, dec_deg, mag_v}
    Robust to column name variants and missing mags.
    """
    from astroquery.vizier import Vizier
    from astropy.coordinates import Angle
    from astropy import units as u

    Vizier.TIMEOUT = 60
    v = Vizier(
        columns=[
            "*",
            # names / identifiers
            "Name", "NAME", "Object", "OBJNAME", "ID", "ObjID",
            # coordinates (deg + sexa)
            "RAdeg", "DEdeg", "RAJ2000", "DEJ2000", "RA", "DEC",
            # numeric catalog fields (often present)
            "NGC", "IC",
            # magnitude (may be sparse)
            "Vmag", "V", "Mag", "VMag",
        ],
        row_limit=-1,
    )

    try:
        tabs = v.get_catalogs("VII/118/ngc2000")
    except Exception:
        return []

    def _as_float(x):
        try:
            if x is None:
                return None
            xs = str(x).strip()
            if xs in ("", "--", "nan", "None"):
                return None
            return float(xs)
        except Exception:
            return None

    def _name_from_row(t, r):
        # Prefer explicit text name first
        for key in ("Name", "NAME", "Object", "OBJNAME", "ID", "ObjID"):
            if key in t.colnames and str(r.get(key) or "").strip():
                return str(r[key]).strip()

        # Fall back to numeric NGC/IC columns
        ngc_n = None
        ic_n = None
        if "NGC" in t.colnames:
            ngc_n = _as_float(r.get("NGC"))
        if "IC" in t.colnames:
            ic_n = _as_float(r.get("IC"))
        if ngc_n is not None:
            return f"NGC {int(ngc_n):04d}"
        if ic_n is not None:
            return f"IC {int(ic_n):04d}"
        return None

    def _catalog_from_name(name: str):
        up = name.upper()
        if up.startswith("NGC"):
            return "ngc"
        if up.startswith("IC"):
            return "ic"
        return None

    def _coords_from_row(t, r):
        # Prefer degrees if available
        ra_deg = _as_float(r.get("RAdeg"))
        de_deg = _as_float(r.get("DEdeg"))
        if ra_deg is not None and de_deg is not None:
            return ra_deg / 15.0, de_deg  # hours, degrees

        # Fall back to sexagesimal strings
        for ra_key, de_key in (("RAJ2000","DEJ2000"), ("RA","DEC")):
            if ra_key in t.colnames and de_key in t.colnames:
                ra_s = str(r.get(ra_key) or "").strip()
                de_s = str(r.get(de_key) or "").strip()
                if ra_s and de_s:
                    try:
                        ra_h = Angle(ra_s, unit=u.hourangle).hour
                        dec_d = Angle(de_s, unit=u.deg).degree
                        return ra_h, dec_d
                    except Exception:
                        pass
        return None, None

    def _mag_from_row(t, r):
        for k in ("Vmag", "V", "Mag", "VMag"):
            if k in t.colnames:
                val = _as_float(r.get(k))
                if val is not None:
                    return val
        return None

    items = []
    for t in tabs:
        # Skip meta tables with no coords + no id
        has_any_name_field = any(k in t.colnames for k in ("Name","NAME","Object","OBJNAME","ID","ObjID","NGC","IC"))
        has_any_coord_field = any(k in t.colnames for k in ("RAdeg","RAJ2000","RA")) and any(k in t.colnames for k in ("DEdeg","DEJ2000","DEC"))
        if not (has_any_name_field and has_any_coord_field):
            continue

        for r in t:
            name = _name_from_row(t, r)
            if not name:
                continue
            cat = _catalog_from_name(name)
            # If text name didn’t encode catalog, try numeric cols
            if not cat and "NGC" in t.colnames and _as_float(r.get("NGC")) is not None:
                cat = "ngc"
            if not cat and "IC" in t.colnames and _as_float(r.get("IC")) is not None:
                cat = "ic"
            if not cat or cat not in wanted:
                continue

            ra_h, dec_d = _coords_from_row(t, r)
            if ra_h is None or dec_d is None:
                continue

            items.append({
                "catalog": cat,
                "name": name,
                "ra_hour": float(ra_h),
                "dec_deg": float(dec_d),
                "mag_v": _mag_from_row(t, r),
            })

    return items

def _dedupe_by_sky(items, tol_arcmin=2.0, progress_every=2000):
    """
    De-duplicate by sky position (ra_hour, dec_deg) within ~tol_arcmin.
    Uses a simple RA/Dec grid to bucket candidates. Keeps the first item seen.
    """
    if not items: return []

    tol_deg = tol_arcmin / 60.0
    # Grid size ~ tol/√2 to be safe
    cell = max(tol_deg / 1.4142, 1e-4)
    def key_for(ra_deg, dec_deg):
        return (int(ra_deg/cell), int((dec_deg+90.0)/cell))

    buckets = {}
    out = []
    n = len(items)
    t0 = time.time()
    print(f"[4/4] Merge & de-dup (~{tol_arcmin:.1f}′): {n} items…")
    for i, it in enumerate(items, 1):
        ra_h = it.get("ra_hour"); dec = it.get("dec_deg")
        if ra_h is None or dec is None:
            out.append(it); continue
        ra_deg = (float(ra_h) % 24.0) * 15.0
        dec_deg = float(dec)
        k = key_for(ra_deg, dec_deg)
        # probe own cell and 8 neighbors
        found = False
        for dx in (-1,0,1):
            for dy in (-1,0,1):
                cell_key = (k[0]+dx, k[1]+dy)
                for j in buckets.get(cell_key, ()):
                    # precise check
                    ra2_deg = (items[j]["ra_hour"] % 24.0)*15.0
                    dec2_deg = items[j]["dec_deg"]
                    # quick spherical distance (small-angle approx fine here)
                    d_ra = min(abs(ra_deg - ra2_deg), 360.0 - abs(ra_deg - ra2_deg))
                    d_dec = abs(dec_deg - dec2_deg)
                    # tighter check using Pythagorean on small patch
                    sep = math.hypot(d_dec, d_ra*math.cos(math.radians((dec_deg+dec2_deg)/2.0)))
                    if sep <= tol_deg:
                        found = True
                        break
                if found: break
            if found: break
        if not found:
            out_idx = len(out)
            out.append(it)
            buckets.setdefault(k, []).append(i-1)

        if progress_every and (i % progress_every == 0 or i == n):
            done = int(50 * i / n)
            bar = "█"*done + "░"*(50-done)
            print(f"         {i}/{n} {bar}", flush=True)

    print(f"         result {len(out)} items in {time.time()-t0:.1f}s")
    return out

def _config_vizier_from_config():
    """
    Apply VizieR TIMEOUT and (optional) mirror from config/env.
    CLEAR_SKY_VIZIER_TIMEOUT: seconds (default 60)
    CLEAR_SKY_VIZIER_SERVER:  full base URL or hostname
      e.g. 'https://vizier.cds.unistra.fr' or 'vizier.cfa.harvard.edu'
    """
    try:
        from astroquery.vizier import Vizier, conf as vizconf
    except Exception:
        return  # astroquery not available in this interpreter

    # Timeout
    try:
        t = CONFIG.get("CLEAR_SKY_VIZIER_TIMEOUT", "").strip()
        Vizier.TIMEOUT = int(t) if t else 60
    except Exception:
        Vizier.TIMEOUT = 60

    # Mirror (optional)
    server = (CONFIG.get("CLEAR_SKY_VIZIER_SERVER", "") or "").strip()
    if server:
        try:
            if not server.startswith("http"):
                server = "https://" + server
            vizconf.server = server
        except Exception:
            pass


def _debug_vizier_ngcic():
    """
    Prints VizieR table info and a parsed sample for NGC 2000.0 (VII/118/ngc2000)
    using the same Python env the plugin is running in.
    """
    try:
        from astroquery.vizier import Vizier
        from astropy.coordinates import SkyCoord
        import astropy.units as u
    except Exception as e:
        print(f"ERROR: astroquery/astropy not available here: {e}")
        return

    cols = ["*","+_RA.icrs","+_DE.icrs","RAJ2000","DEJ2000","RAdeg","DEdeg","RA","DEC","ID_MAIN","Name","Object","ID","NGCIC"]
    v = Vizier(columns=cols, row_limit=-1)

    print("Querying VizieR: VII/118/ngc2000 …")
    try:
        tabs = v.get_catalogs("VII/118/ngc2000")
    except Exception as e:
        print(f"ERROR: VizieR get_catalogs failed: {e}")
        return

    if not tabs:
        print("No tables returned.")
        return

    print(f"Tables returned: {len(tabs)}")
    for i, t in enumerate(tabs[:3]):
        print(f"Table {i}: {len(t.colnames)} columns")
        print("  First 20 columns:", t.colnames[:20])

        # show 5 sample rows (ids + any coord columns present)
        for r in t[:5]:
            def g(name):
                return (str(r[name]) if name in t.colnames else None)
            ra = g("RAJ2000") or g("_RA.icrs") or g("RAdeg") or g("RA")
            de = g("DEJ2000") or g("_DE.icrs") or g("DEdeg") or g("DEC")
            ident = g("ID_MAIN") or g("Name") or g("Object") or g("ID") or g("NGCIC")
            print({"id":ident, "ra":ra, "dec":de})

    # Try parsing quickly via your _vizier_fetch -> fetch_ngc_ic
    try:
        rows = _vizier_fetch("VII/118/ngc2000", ["ID_MAIN","Name","Object","ID","NGCIC"])
        ngc = 0; ic = 0
        for r in rows[:2000]:  # just sample for speed
            name = (r["id"] or "").strip().upper()
            if name.startswith("NGC"):
                ngc += 1
            elif name.startswith("IC"):
                ic += 1
        print(f"Parsed sample counts (first {min(2000, len(rows))} rows): NGC={ngc} IC={ic}")
        print(f"Total parsed rows from _vizier_fetch: {len(rows)}")
    except Exception as e:
        print(f"ERROR while parsing via _vizier_fetch: {e}")

def parse_coords_env(s: str):
    """
    Parse CLEAR_SKY_COORDS into [(lat, lon, label_or_None)].
    Accept separators: ; | newline. Label is optional 3rd field.
    """
    if not s:
        return []
    out = []
    for token in re.split(r'[;\|\n]+', s):
        tok = token.strip()
        if not tok:
            continue
        m = re.match(
            r'^\s*([+-]?\d+(?:\.\d+)?)\s*,\s*([+-]?\d+(?:\.\d+)?)'
            r'(?:\s*,\s*(.+?))?\s*$',
            tok
        )
        if m:
            lat, lon, label = m.group(1), m.group(2), m.group(3)
            if label:
                label = label.strip().strip('"').strip("'")
            out.append((lat, lon, label or None))
    return out

def dedupe_pairs(items):
    """
    Accepts a mixture of (lat, lon) and (lat, lon, label).
    Dedupe by (lat,lon). Prefer the first non-empty label encountered.
    Returns [(lat, lon, label_or_None), ...]
    """
    by_key = {}  # (lat,lon) -> label_or_None
    for it in items:
        if len(it) == 2:
            lat, lon = it; label = None
        else:
            lat, lon, label = it
        key = (lat.strip(), lon.strip())
        if key not in by_key:
            by_key[key] = (label or None)
        else:
            if by_key[key] is None and label:
                by_key[key] = label
    out = []
    for (lat, lon), label in by_key.items():
        out.append((lat, lon, label))
    return out

def fetch_html_for(lat, lon):
    test_file = CONFIG.get("CLEAR_SKY_TEST_FILE", "").strip()
    if test_file:
        with open(test_file, "r", encoding="utf-8", errors="ignore") as f:
            html = f.read()
        debug(f"[{lat},{lon}] Loaded HTML from CLEAR_SKY_TEST_FILE: {test_file}")
        return html
    url = f"https://clearoutside.com/forecast/{lat}/{lon}"
    req = urllib.request.Request(
        url,
        headers={"User-Agent":"Mozilla/5.0 (SwiftBar-ClearOutside-Checker)","Accept":"text/html","Accept-Language":"en-US,en;q=0.9"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        html = resp.read().decode("utf-8", errors="ignore")
    debug(f"[{lat},{lon}] Fetched URL: {url}")
    return html

def parse_location_name(html):
    m = re.search(r'<h1[^>]*>(.*?)</h1>', html, flags=re.DOTALL | re.IGNORECASE)
    if not m: return None
    raw = m.group(1)
    text = re.sub(r'<[^>]+>', '', raw)
    text = ihtml.unescape(text)
    text = re.sub(r'\s+', ' ', text).strip()
    return text or None

def parse_days(html):
    days = []
    day_blocks = re.findall(r'(<div class="fc_day"[^>]*id="(day_\d+)"[^>]*>.*?</div>\s*</div>)', html, flags=re.DOTALL)
    if not day_blocks:
        day_blocks = re.findall(r'(<div class="fc_day"[^>]*id="(day_\d+)"[^>]*>.*?</div>\s*)', html, flags=re.DOTALL)
    for block, day_id in day_blocks:
        m_label = re.search(r'<div class="fc_day_date"[^>]*>\s*<span>([^<]+)</span>\s*([0-9]{1,2})\s*</div>', block)
        label = f"{m_label.group(1)[:3]} {m_label.group(2)}" if m_label else day_id
        m_astro = re.search(r'Astro Dark:\s*([0-2]\d:[0-5]\d)\s*-\s*([0-2]\d:[0-5]\d)', block)
        astro_start, astro_end = (m_astro.group(1), m_astro.group(2)) if m_astro else (None, None)
        hours = []
        for cls, hour in re.findall(r'<li class="fc_(good|ok|bad)".*?>\s*(?:<span[^>]*>.*?</span>\s*)?([0-2]\d)\s*<', block, flags=re.DOTALL):
            hours.append({"h": int(hour), "class": cls})
        days.append({"id": day_id, "label": label, "astro_start": astro_start, "astro_end": astro_end, "hours": hours})
    return days

def hour_sequence_from_range(start, end):
    sH, _ = map(int, start.split(":"))
    eH, _ = map(int, end.split(":"))
    seq = []; h = sH
    for _ in range(25):
        seq.append(h)
        if h == eH: break
        h = (h + 1) % 24
    return seq

def analyze(days):
    """Return [(day_dict, good_hours_in_astro_order)]."""
    out = []
    for d in days:
        if not d["astro_start"] or not d["astro_end"] or not d["hours"]:
            out.append((d, [])); continue
        astro_seq = hour_sequence_from_range(d["astro_start"], d["astro_end"])
        good_set = {x["h"] for x in d["hours"] if x["class"] == "good"}
        # Keep order relative to astro window (e.g., 21,22,23,00,01,...)
        good_in_astro = [h for h in astro_seq if h in good_set]
        out.append((d, good_in_astro))
    return out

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

def fmt_hours_list(hours):
    return "none" if not hours else ", ".join(f"{h:02d}" for h in hours)



# =========
# Settings file helpers / CLI
# =========
def write_default_settings(path: str):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    template = """# Clear Skies settings
# KEY=VALUE and/or one lat,lon per line.
# CLEAR_SKY_COORDS=28.01,-82.75;27.95,-82.46
# CLEAR_SKY_MIN_CONSEC_GOOD_HOURS=2
# 28.01,-82.75
# 27.95,-82.46
"""
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(template)
    except Exception:
        pass

def _ensure_engine_and_maybe_reexec() -> bool:
    """
    Ensures the astronomy engine is available for the current CLI action.
    - If managed venv is enabled and ready: re-exec inside it (does not return).
    - If not installed: start installer in background and print a friendly message; return True (caller should return).
    - If managed venv disabled but current Python lacks packages: print guidance; return True.
    - Otherwise: return False to let caller continue.
    """
    managed = env_bool("CLEAR_SKY_MANAGED_VENV", CONFIG.get("CLEAR_SKY_MANAGED_VENV", "1"))
    vpy = _venv_python()
    have_here = _astro_imports_ok(sys.executable)

    if managed:
        if vpy and _astro_imports_ok(vpy):
            # Re-exec this exact action inside the venv so imports definitely work
            _reexec_in(vpy, sys.argv[1:])
            return True  # (not reached)
        if not have_here:
            # Kick off installer and show a human message
            _spawn_installer()
            print("Astronomy engine is installing in the background…")
            print(f"Open Install Log | bash=/usr/bin/open param1={INSTALL_LOG_PATH} terminal=false")
            return True
        return False  # have_here == True → OK to continue in current interpreter

    # Managed venv disabled → require packages in current interpreter
    if not have_here:
        print("Missing astronomy packages (numpy, astropy, astroplan, astroquery).")
        print("Enable CLEAR_SKY_MANAGED_VENV=1 or install manually:")
        print(f"{sys.executable} -m pip install numpy astropy astroplan astroquery")
        return True

    return False


def handle_cli_actions():
    # Install/Repair astronomy engine (managed venv)
    if len(sys.argv) >= 2 and sys.argv[1] == "--install-deps":
        os.makedirs(os.path.dirname(INSTALL_LOG_PATH) or ".", exist_ok=True)
        with open(INSTALL_LOG_PATH, "w", encoding="utf-8") as log:
            print("=== ClearSkies astronomy engine install ===")
            print(f"Log: {INSTALL_LOG_PATH}")
            _write_install_state(stage="start", status="running", msg="Starting…")
            try:
                managed = env_bool("CLEAR_SKY_MANAGED_VENV", CONFIG.get("CLEAR_SKY_MANAGED_VENV", "1"))
                if not managed:
                    msg = "Managed venv disabled (CLEAR_SKY_MANAGED_VENV=0)"
                    print(f"❌ {msg}")
                    _write_install_state(stage="disabled", status="error", msg=msg)
                    return True

                # [1/5] Pick a base Python that can create venv
                print("[1/5] Locating a Python with 'venv' …")
                base_py = None
                for cand in _python_candidates():
                    try:
                        subprocess.check_call([cand, "-c", "import venv"], stdout=subprocess.DEVNULL,
                                              stderr=subprocess.DEVNULL)
                        base_py = cand
                        break
                    except Exception:
                        continue
                if not base_py:
                    msg = "No Python with 'venv' module found"
                    print(f"❌ {msg}")
                    _write_install_state(stage="probe", status="error", msg=msg)
                    return True
                print(f"   using: {base_py}")

                # [2/5] Create (or re-use) venv
                vpy = _venv_python()
                if not vpy or not os.path.exists(vpy):
                    print(f"[2/5] Creating virtual environment at: {VENV_DIR}")
                    _write_install_state(stage="venv", status="running", msg=f"Creating venv at {VENV_DIR}")
                    rc = _run_and_log([base_py, "-m", "venv", VENV_DIR], log)
                    if rc != 0:
                        msg = "venv creation failed (see log)"
                        print(f"❌ {msg}")
                        _write_install_state(stage="venv", status="error", msg=msg)
                        return True
                    vpy = _venv_python()
                else:
                    print(f"[2/5] Virtual environment already exists: {VENV_DIR}")

                # [3/5] Upgrade pip tooling
                print("[3/5] Upgrading pip/setuptools/wheel …")
                _write_install_state(stage="pip", status="running", msg="Upgrading pip/setuptools/wheel")
                rc = _run_and_log([vpy, "-m", "pip", "install", "-U", "pip", "setuptools", "wheel"], log)
                if rc != 0:
                    msg = "pip upgrade failed (see log)"
                    print(f"❌ {msg}")
                    _write_install_state(stage="pip", status="error", msg=msg)
                    return True

                # [4/5] Install packages
                print("[4/5] Installing: numpy astropy astroplan astroquery …")
                _write_install_state(stage="pkgs", status="running", msg="Installing packages")
                rc = _run_and_log([vpy, "-m", "pip", "install", "-U", "numpy", "astropy", "astroplan", "astroquery"],
                                  log)
                if rc != 0:
                    msg = "package install failed (see log)"
                    print(f"❌ {msg}")
                    _write_install_state(stage="pkgs", status="error", msg=msg)
                    return True

                # [5/5] Verify imports
                print("[5/5] Verifying imports …")
                if not _astro_imports_ok(vpy):
                    msg = "Post-install import check failed (see log)"
                    print(f"❌ {msg}")
                    _write_install_state(stage="verify", status="error", msg=msg)
                    return True

                _write_install_state(stage="done", status="ok", msg="Astronomy engine ready", python=vpy)
                print("✅ Astronomy engine ready!")
                print("Tip: you can now run '--refresh-catalog' or use the menu item.")
                return True

            except Exception as e:
                msg = str(e)
                print(f"❌ Install failed: {msg}")
                print(f"See log: {INSTALL_LOG_PATH}")
                _write_install_state(stage="error", status="error", msg=msg)
                return True

    # Reset engine (delete venv)
    if len(sys.argv) >= 2 and sys.argv[1] == "--reset-engine":
        try:
            import shutil
            vp = _venv_python()
            if vp and is_proc_alive(os.getpid()):
                pass
            if os.path.exists(VENV_DIR):
                shutil.rmtree(VENV_DIR, ignore_errors=True)
            for p in (INSTALL_LOG_PATH, INSTALL_STATE_PATH):
                try: os.remove(p)
                except Exception: pass
            print("Engine reset. Re-run Install/Repair.")
        except Exception as e:
            print(f"Reset failed: {e}")
        return True

    # Show engine status in terminal (optional)
    if len(sys.argv) >= 2 and sys.argv[1] == "--engine-status":
        st = _read_install_state()
        print(st or "No install state recorded.")
        return True

    if len(sys.argv) >= 2 and sys.argv[1] == "--debug-vizier-ngcic":
        if not astro_engine_detected():
            print("Astronomy engine not installed. Use --install-deps first.")
            return True
        py = venv_python()

        code = (
            "import os, sys, re\n"
            "from astroquery.vizier import Vizier, conf\n"
            "from astropy.coordinates import SkyCoord\n"
            "import astropy.units as u\n"
            "print('astroquery.vizier OK', flush=True)\n"
            "\n"
            "# Mirror + timeout\n"
            "srv = os.environ.get('CLEAR_SKY_VIZIER_SERVER','').strip()\n"
            "if srv:\n"
            "    if not srv.startswith('http'): srv = 'https://' + srv\n"
            "    conf.server = srv\n"
            "try:\n"
            "    Vizier.TIMEOUT = int(os.environ.get('CLEAR_SKY_VIZIER_TIMEOUT','60'))\n"
            "except Exception:\n"
            "    Vizier.TIMEOUT = 60\n"
            "print(f'Server: {getattr(conf, \"server\", \"(default)\")}', flush=True)\n"
            "print(f'Timeout: {Vizier.TIMEOUT}s', flush=True)\n"
            "\n"
            "print(\"Querying VizieR 'VII/118/ngc2000' (row_limit=10)…\", flush=True)\n"
            "v = Vizier(columns=['*','Name','NAME','NGC','IC','RAdeg','DEdeg','RAJ2000','DEJ2000','RAB2000','DEB2000','RA','DEC','Vmag','V'], row_limit=10)\n"
            "tabs = v.get_catalogs('VII/118/ngc2000')\n"
            "print('Tables returned:', len(tabs), flush=True)\n"
            "\n"
            "def get(row, key):\n"
            "    try:\n"
            "        return row[key]\n"
            "    except Exception:\n"
            "        return None\n"
            "\n"
            "def parse_ngcic_name(name: str):\n"
            "    s = (name or '').strip()\n"
            "    if not s: return ('unknown', s)\n"
            "    if s.upper().startswith('IC'):\n"
            "        n = re.sub(r'[^0-9]', '', s)\n"
            "        return ('ic', f'IC {n}' if n else 'IC')\n"
            "    if s.upper().startswith('I') and not s.upper().startswith('IV'):  # many rows like 'I5370'\n"
            "        n = re.sub(r'[^0-9]', '', s)\n"
            "        return ('ic', f'IC {n}' if n else 'IC')\n"
            "    # default: treat bare numbers as NGC\n"
            "    n = re.sub(r'[^0-9]', '', s)\n"
            "    return ('ngc', f'NGC {n}' if n else s)\n"
            "\n"
            "def coo_to_icrs_deg(row):\n"
            "    # 1) numeric degrees\n"
            "    rd, dd = get(row,'RAdeg'), get(row,'DEdeg')\n"
            "    try:\n"
            "        if rd is not None and dd is not None:\n"
            "            return float(rd), float(dd)\n"
            "    except Exception:\n"
            "        pass\n"
            "    # 2) J2000 sexagesimal/decimal\n"
            "    raj, dej = get(row,'RAJ2000'), get(row,'DEJ2000')\n"
            "    if raj is not None and dej is not None:\n"
            "        try:\n"
            "            # try hourangle first, then plain degrees\n"
            "            try:\n"
            "                c = SkyCoord(raj, dej, unit=(u.hourangle, u.deg), frame='icrs')\n"
            "            except Exception:\n"
            "                c = SkyCoord(float(raj), float(dej), unit=(u.deg, u.deg), frame='icrs')\n"
            "            return float(c.ra.deg), float(c.dec.deg)\n"
            "        except Exception:\n"
            "            pass\n"
            "    # 3) B1950 (RAB2000/DEB2000) sexagesimal → convert FK4(B1950) → ICRS\n"
            "    rab, deb = get(row,'RAB2000'), get(row,'DEB2000')\n"
            "    if rab is not None and deb is not None:\n"
            "        try:\n"
            "            c = SkyCoord(rab, deb, unit=(u.hourangle, u.deg), frame='fk4', equinox='B1950')\n"
            "            c = c.icrs\n"
            "            return float(c.ra.deg), float(c.dec.deg)\n"
            "        except Exception:\n"
            "            pass\n"
            "    # 4) very last resort: RA/DEC if present\n"
            "    ra, de = get(row,'RA'), get(row,'DEC')\n"
            "    if ra is not None and de is not None:\n"
            "        try:\n"
            "            try:\n"
            "                c = SkyCoord(ra, de, unit=(u.hourangle, u.deg), frame='icrs')\n"
            "            except Exception:\n"
            "                c = SkyCoord(float(ra), float(de), unit=(u.deg, u.deg), frame='icrs')\n"
            "            return float(c.ra.deg), float(c.dec.deg)\n"
            "        except Exception:\n"
            "            pass\n"
            "    return (None, None)\n"
            "\n"
            "shown = 0\n"
            "for i, t in enumerate(tabs):\n"
            "    print(f\"[table {i}] columns: {t.colnames[:12]}\", flush=True)\n"
            "    for j in range(min(5, len(t))):\n"
            "        r = t[j]\n"
            "        rawname = get(r,'Name') or get(r,'NAME') or get(r,'NGC') or get(r,'IC') or ''\n"
            "        cat, disp = parse_ngcic_name(str(rawname))\n"
            "        ra_deg, de_deg = coo_to_icrs_deg(r)\n"
            "        print(f\"  row {j}: name={disp!r}  ra_deg={ra_deg}  dec_deg={de_deg}\", flush=True)\n"
            "        shown += 1\n"
            "    break  # only show first table\n"
            "print('Done.', flush=True)\n"
        )

        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["CLEAR_SKY_VIZIER_SERVER"] = CONFIG.get("CLEAR_SKY_VIZIER_SERVER", "")
        env["CLEAR_SKY_VIZIER_TIMEOUT"] = CONFIG.get("CLEAR_SKY_VIZIER_TIMEOUT", "60")

        subprocess.run([py, "-u", "-c", code], env=env, check=False)
        return True

    # --debug-catalog: print SIMBAD columns + a few sample rows (runs in venv)
    if len(sys.argv) >= 2 and sys.argv[1] == "--debug-catalog":
        if _ensure_engine_and_maybe_reexec():
            return True
        try:
            # (your existing SIMBAD code body unchanged)
            from astroquery.simbad import Simbad
            from astropy.table import Table
            print('Querying SIMBAD for Messier sample...')
            sim = Simbad()
            try:
                sim.add_votable_fields('otype', 'V')
            except Exception:
                try:
                    sim.add_votable_fields('otype', 'flux(V)')
                except Exception:
                    sim.add_votable_fields('otype')
            rows = sim.query_objects(['M31', 'M42', 'M45', 'M13', 'M8'])
            if rows is None or len(rows) == 0:
                print('No rows returned from SIMBAD.');
                return True
            print('Columns:', rows.colnames)
            for i in range(min(5, len(rows))):
                r = rows[i]
                print(dict(MAIN_ID=str(r['MAIN_ID']), RA=str(r['RA']), DEC=str(r['DEC']),
                           V=str(r['V']) if 'V' in rows.colnames else None,
                           FLUX_V=str(r['FLUX_V']) if 'FLUX_V' in rows.colnames else None,
                           OTYPE=str(r['OTYPE']) if 'OTYPE' in rows.colnames else None))
        except Exception as e:
            print(f"ERROR: {e}")
        return True

    # Open/create settings file
    if len(sys.argv) >= 2 and sys.argv[1] == "--open-settings":
        path = CONFIG.get("_settings_file_resolved")
        if path and not os.path.exists(path):
            write_default_settings(path)
        try:
            subprocess.run(["/usr/bin/open", path], check=False)
        except Exception:
            pass
        return True

    # Clear cached data
    if len(sys.argv) >= 2 and sys.argv[1] == "--clear-data":
        clear_all_data(kill_worker=True, clear_flags=True)
        return True

    # NEW: check engine (prints to Terminal if terminal=true)
    if len(sys.argv) >= 2 and sys.argv[1] == "--check-astro":
        py = venv_python() or sys.executable
        ok, msg = astro_engine_check(py)
        # Print to stdout so Terminal shows it
        print(f"Python: {py}")
        print(msg.strip() or "(no output)")
        return True

    # NEW: bootstrap (create venv + install deps) with progress printed
    if len(sys.argv) >= 2 and sys.argv[1] == "--bootstrap-astro":
        py_sys = sys.executable
        print(f"[1/5] Using system Python: {py_sys}")
        # 1) Create venv if missing
        if not astro_engine_detected():
            print(f"[2/5] Creating venv at: {venv_dir()}")
            subprocess.run([py_sys, "-m", "venv", venv_dir()], check=False)
        else:
            print(f"[2/5] venv already exists: {venv_dir()}")

        py_venv = venv_python()
        if not py_venv or not os.path.exists(py_venv):
            print("ERROR: venv Python not found; creation failed.")
            return True

        # 2) Upgrade pip/wheel
        print(f"[3/5] Upgrading pip/wheel in venv …")
        subprocess.run([py_venv, "-m", "pip", "install", "-U", "pip", "wheel"], check=False)

        # 3) Install deps
        print(f"[4/5] Installing: numpy astropy astroplan astroquery jplephem")
        subprocess.run([py_venv, "-m", "pip", "install", "-U",
                        "numpy", "astropy", "astroplan", "astroquery", "jplephem"], check=False)

        # 4) Verify
        print(f"[5/5] Verifying imports …")
        ok, msg = astro_engine_check(py_venv)
        print(msg.strip() or "(no output)")
        if ok:
            print("SUCCESS: Astronomy engine is ready ✅")
        else:
            print("FAILED: See errors above ❌")
        return True

    if len(sys.argv) >= 2 and sys.argv[1] == "--refresh-catalog":
        if not astro_engine_detected():
            print("Astronomy engine not installed. Use --install-deps first.")
            return True
        py = venv_python()
        plugin_path = os.path.realpath(__file__)

        # Tell the user what’s happening, immediately
        print(f"Launching catalog builder with venv: {py}")
        print(f"Log will stream here and also to: {CATALOG_LOG_PATH}")

        # Ensure unbuffered output from the child process
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"

        # -u also forces unbuffered stdio
        subprocess.run([py, "-u", plugin_path, "--refresh-catalog-internal"],
                       check=False, env=env)
        return True

    if len(sys.argv) >= 2 and sys.argv[1] == "--refresh-catalog-internal":
        logfh = _cat_log_open()
        try:
            _config_vizier_from_config()
            _cat_state_update(stage="start", status="running", msg="Starting catalog build…")
            _cat_print("Fetching targets catalog…", logfh)

            # Reasonable network timeouts so we don't hang forever
            try:
                from astroquery.simbad import Simbad
                from astroquery.vizier import Vizier
                Simbad.TIMEOUT = 60
                Vizier.TIMEOUT = 60
            except Exception:
                pass  # not fatal; just no timeout tuning

            # Which catalogs + mag filter
            cats = _parse_catalogs(CONFIG.get("CLEAR_SKY_CATALOGS", "messier,ngc,ic"))
            try:
                max_mag = float(CONFIG.get("CLEAR_SKY_MAX_MAG", "").strip())
            except Exception:
                max_mag = None

            totals = {}
            items_all = []

            # 1) Messier
            if "messier" in cats:
                _cat_state_update(stage="messier", status="running", msg="Querying SIMBAD for Messier…")
                _cat_print("[1/4] Messier: querying SIMBAD…", logfh)
                t0 = time.time()
                payload_m = _fetch_messier_catalog_via_astroquery(max_mag=None)  # filter later for consistent summary
                messier_items = [
                    {"catalog": "messier", "name": it["name"], "ra_hour": it["ra_hour"], "dec_deg": it["dec_deg"],
                     "mag_v": it.get("mag_v")}
                    for it in payload_m.get("items", [])
                ]
                _cat_print(f"       got {len(messier_items)} Messier entries in {time.time() - t0:.1f}s", logfh)
                totals["messier"] = len(messier_items)
                items_all.extend(messier_items)
            else:
                totals["messier"] = 0

            # NGC + IC
            ngcic_wanted = {"ngc", "ic"} & cats
            if ngcic_wanted:
                print("[2/4] NGC/IC: querying VizieR (VII/118/ngc2000)…")
                ngcic_items = _fetch_ngc_ic_via_vizier(
                    wanted=ngcic_wanted,
                    server=CONFIG.get("CLEAR_SKY_VIZIER_SERVER", ""),
                    timeout=int(CONFIG.get("CLEAR_SKY_VIZIER_TIMEOUT", "60") or "60"),
                )
                items_all.extend(ngcic_items)
                totals["ngc"] = sum(1 for it in ngcic_items if it["catalog"] == "ngc")
                totals["ic"] = sum(1 for it in ngcic_items if it["catalog"] == "ic")
            else:
                totals["ngc"] = totals.get("ngc", 0)
                totals["ic"] = totals.get("ic", 0)

            # Build site list like your nightly code
            file_pairs = CONFIG.get("_file_coords", [])
            env_pairs = parse_coords_env(CONFIG.get("CLEAR_SKY_COORDS", ""))
            coord_list = dedupe_pairs(file_pairs + env_pairs)
            if not coord_list:
                coord_list = [(CONFIG.get("CLEAR_SKY_LAT"), CONFIG.get("CLEAR_SKY_LON"))]

            # Min altitude + toggle
            use_prefilter = env_bool("CLEAR_SKY_PREFILTER_BY_ALT", CONFIG.get("CLEAR_SKY_PREFILTER_BY_ALT", "1"))
            try:
                MIN_ALT_DEG = float(CONFIG.get("CLEAR_SKY_MIN_ALT_DEG", "25"))
            except Exception:
                MIN_ALT_DEG = 25.0

            # Compute declination union across sites
            dec_windows = []
            if use_prefilter:
                for lat, lon, *maybe_label in coord_list:
                    try:
                        dec_windows.append(_dec_window_for_site(float(lat), MIN_ALT_DEG))
                    except Exception:
                        pass
                dec_windows = _union_intervals(dec_windows)

            if dec_windows:
                print(f"[2.5/4] Altitude prefilter windows (declination): "
                      + ", ".join(f"{a:.1f}..{b:.1f}°" for a, b in dec_windows))
            else:
                print("[2.5/4] Altitude prefilter: (disabled)")

            # 3) Magnitude filter
            if max_mag is not None:
                _cat_state_update(stage="filter", status="running", msg=f"Filtering mag ≤ {max_mag}…")
                before = len(items_all)
                items_all = [it for it in items_all if (it.get("mag_v") is None or it["mag_v"] <= max_mag)]
                after = len(items_all)
                _cat_print(f"[3/4] Magnitude filter ≤ {max_mag}: kept {after}/{before}", logfh)

            # NEW: altitude/declination prefilter
            if dec_windows:
                before = len(items_all)
                items_all = _prefilter_by_declination(items_all, dec_windows)
                print(f"[3.5/4] Altitude prefilter (declination): kept {len(items_all)}/{before}")

            # --- Build per-site LST coverage for the next 12 months (if enabled) ---
            use_12mo = env_bool("CLEAR_SKY_12MO_PREFILTER", CONFIG.get("CLEAR_SKY_12MO_PREFILTER", "1"))
            sites_lst_ranges = []
            if use_12mo:
                try:
                    samples = int(CONFIG.get("CLEAR_SKY_12MO_SAMPLES", "36"))
                except Exception:
                    samples = 36
                try:
                    max_sites = int(CONFIG.get("CLEAR_SKY_12MO_MAX_SITES", "5"))
                except Exception:
                    max_sites = 5

                # Only consider up to max_sites sites (first N after de-dup)
                slim_sites = coord_list[:max_sites]
                print(f"[3.6/4] 12-month night coverage: building LST ranges for {len(slim_sites)} site(s)…")
                t_build0 = time.time()
                for (lat, lon, *_) in slim_sites:
                    try:
                        lst_ranges = _compute_night_lst_ranges_for_site(float(lat), float(lon), samples=samples)
                        sites_lst_ranges.append({"lat": float(lat), "lst_ranges": lst_ranges})
                        print(f"        site {lat},{lon}: nights={len(lst_ranges)}")
                    except Exception as e:
                        print(f"        site {lat},{lon}: error {e}")
                print(f"        LST coverage ready in {time.time() - t_build0:.1f}s")
            else:
                print("[3.6/4] 12-month night coverage: (disabled)")

            # NEW: 12-month “night visibility” filter (after mag + declination prefilters)
            if use_12mo and sites_lst_ranges:
                before = len(items_all)
                kept = []
                t12 = time.time()
                # progress feedback every N items
                N = max(1000, before // 20)
                print(
                    f"[3.7/4] 12-month night visibility filter (min alt {MIN_ALT_DEG:.0f}°): scanning {before} objects…")
                for i, it in enumerate(items_all, 1):
                    if _visible_in_next_12mo_any_site(it, sites_lst_ranges, MIN_ALT_DEG):
                        kept.append(it)
                    if i % N == 0 or i == before:
                        done = int(50 * i / before)
                        bar = "█" * done + "░" * (50 - done)
                        print(f"         {i}/{before} {bar}", flush=True)
                items_all = kept
                print(f"         kept {len(items_all)}/{before} in {time.time() - t12:.1f}s")
            else:
                print("[3.7/4] 12-month night visibility filter: (skipped)")

            # 4) De-dup + save
            _cat_state_update(stage="merge", status="running", msg="Merging & de-duplicating…")
            t0 = time.time()
            merged = _dedupe_by_sky(items_all, tol_arcmin=2.0)
            _cat_print(f"[4/4] Merge & de-dup: result {len(merged)} items in {time.time() - t0:.1f}s", logfh)

            payload = {
                "generated": datetime.datetime.now().isoformat(timespec="seconds"),
                "source": "SIMBAD Messier + VizieR NGC2000.0",
                "count": len(merged),
                "items": merged,
                "meta": {"per_catalog": totals},
            }
            catalog_save(payload)

            # Summary
            _cat_print("Targets summary:", logfh)
            for k in ("messier", "ngc", "ic"):
                _cat_print(f"  - {k}: {totals.get(k, 0)}", logfh)
            _cat_print(f"Merged (after de-dup): {len(merged)}", logfh)
            _cat_print(f"Saved to {CATALOG_PATH}", logfh)

            _cat_state_update(stage="done", status="ok", msg="Catalog build complete")
            _cat_print("Done ✅", logfh)
        except Exception as e:
            _cat_state_update(stage="error", status="error", msg=str(e))
            _cat_print(f"ERROR: {e}", logfh)
        finally:
            if logfh: logfh.close()
        return True

    return False

# =========
# Background daily refresh
# =========
def lock_write(pid):
    write_json(LOCK_PATH, {"pid": pid, "started": datetime.datetime.now().isoformat()})

def lock_read():
    return read_json(LOCK_PATH, {})

def lock_clear():
    for p in (LOCK_PATH, PROGRESS_PATH):
        try: os.remove(p)
        except Exception: pass

def is_proc_alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except Exception:
        return False

def should_run_today():
    data = read_json(RESULTS_PATH, {})
    last = data.get("date")
    today = datetime.date.today().isoformat()
    return last != today

def get_last_update():
    data = read_json(RESULTS_PATH, {})
    last_run = data.get("date")
    return last_run

def spawn_worker():
    plugin_path = os.path.realpath(__file__)
    py = venv_python() or sys.executable  # prefer venv for future astro work
    subprocess.Popen(
        [py, plugin_path, "--run-cycle"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
    )

def run_cycle_and_cache():
    """Heavy task: fetch all coords with 5s delay and write progress+results."""
    # Resolve coordinates (file + env + fallback)
    file_pairs = CONFIG.get("_file_coords", [])
    env_pairs = parse_coords_env(CONFIG.get("CLEAR_SKY_COORDS",""))
    coord_list = dedupe_pairs(file_pairs + env_pairs)
    if not coord_list:
        coord_list = [(CONFIG.get("CLEAR_SKY_LAT"), CONFIG.get("CLEAR_SKY_LON"))]

    # ---- Phase 2: optional auto-refresh of catalog ----
    USE_ASTRO = env_bool("CLEAR_SKY_USE_ASTROPLAN", CONFIG.get("CLEAR_SKY_USE_ASTROPLAN","0"))
    AUTO_CATALOG = env_bool("CLEAR_SKY_TARGETS_AUTOFETCH", CONFIG.get("CLEAR_SKY_TARGETS_AUTOFETCH","0"))
    try:
        CACHE_DAYS = int(CONFIG.get("CLEAR_SKY_TARGETS_CACHE_DAYS","30"))
    except Exception:
        CACHE_DAYS = 30

    if USE_ASTRO and AUTO_CATALOG and astro_engine_detected():
        try:
            if catalog_is_stale(CACHE_DAYS):
                # run inside this process; we’re in the venv because spawn_worker prefers venv python
                try:
                    max_mag_val = float(CONFIG.get("CLEAR_SKY_MAX_MAG","").strip())
                except Exception:
                    max_mag_val = None
                write_json(PROGRESS_PATH, {"state":"running","current":0,"total":1,"note":"Refreshing targets catalog..."})
                payload = _fetch_messier_catalog_via_astroquery(max_mag_val)
                catalog_save(payload)
        except Exception as e:
            # Non-fatal; we just skip catalog refresh
            debug(f"Catalog refresh skipped: {e}")

    # inputs
    try:
        MIN_CONSEC = int(CONFIG.get("CLEAR_SKY_MIN_CONSEC_GOOD_HOURS", "1"))
        MIN_CONSEC = 1 if MIN_CONSEC < 1 else (24 if MIN_CONSEC > 24 else MIN_CONSEC)
    except Exception:
        MIN_CONSEC = 1
    SHOW_NOTIFICATIONS = env_bool("CLEAR_SKY_SHOW_NOTIFICATIONS", CONFIG.get("CLEAR_SKY_SHOW_NOTIFICATIONS","1"))
    NOTIFY_EVERY_RUN   = env_bool("CLEAR_SKY_NOTIFY_EVERY_RUN",   CONFIG.get("CLEAR_SKY_NOTIFY_EVERY_RUN","1"))

    total = len(coord_list)
    results = []
    lock_write(os.getpid())

    for idx, (lat, lon, label) in enumerate(coord_list, start=1):
        # Progress before fetch
        write_json(PROGRESS_PATH, {
            "state":"running", "current": idx-1, "total": total,
            "note": f"Fetching {lat},{lon}"
        })
        try:
            html = fetch_html_for(lat, lon)
            parsed = parse_location_name(html) or f"{lat},{lon}"
            name = (label or parsed)
            tz_match = re.search(r'Timezone:\s*UTC[-+]\d+\.?\d*', html)
            tz = tz_match.group(0) if tz_match else None
            days = parse_days(html)
            analyzed = analyze(days)

            days_with_good = []
            for (d, good_sorted) in analyzed:
                if not good_sorted: continue
                if meets_min_consecutive(good_sorted, d["astro_start"], d["astro_end"], MIN_CONSEC):
                    days_with_good.append({
                        "label": d["label"],
                        "astro_start": d["astro_start"],
                        "astro_end": d["astro_end"],
                        "good": good_sorted
                    })
            tonight_good = next((good for (d, good) in analyzed if d["id"] == "day_0"), [])

            results.append({
                "lat": lat, "lon": lon, "name": name, "tz": tz,
                "days_with_good": days_with_good, "tonight_good": tonight_good, "err": None
            })
        except Exception as e:
            results.append({
                "lat": lat, "lon": lon, "name": f"{lat},{lon}", "tz": None,
                "days_with_good": [], "tonight_good": [], "err": str(e)
            })

        # Update progress after this fetch
        write_json(PROGRESS_PATH, {
            "state":"running", "current": idx, "total": total,
            "note": f"Fetched {lat},{lon}"
        })
        # Wait at least 5 seconds between HTML fetches
        if idx < total:
            time.sleep(5)

    # Cache results
    payload = {"date": datetime.date.today().isoformat(), "results": results}
    write_json(RESULTS_PATH, payload)

    # Weekly summary notification (optional)
    if SHOW_NOTIFICATIONS:
        lines = []
        for r in results:
            if not r["days_with_good"]: continue
            lines.append(f"{r['name']}:")
            for d in r["days_with_good"]:
                hours = "none" if not d["good"] else ", ".join(f"{h:02d}" for h in d["good"])
                astro = f"{d['astro_start']} - {d['astro_end']}" if d['astro_start'] else "n/a"
                lines.append(f"  • {d['label']} (Astro {astro}): {hours}")
        if lines:
            title = "Clear Skies Found!!"
            msg = "CHECK THE DROPDOWN FOR DETAILS!"
            if NOTIFY_EVERY_RUN:
                send_notification(title, msg)
            else:
                notify_once_today(title, msg)

    # Mark done
    write_json(PROGRESS_PATH, {"state":"done"})
    lock_clear()

# =========
# UI helpers
# =========

def render_admin_section(plugin_path: str, *, show_settings_buttons: bool = True, show_refresh_cancel: bool = False):
    """
    Prints the shared admin block:
      - Settings / Clear data (optional)
      - Astro targets feature toggle
      - Astronomy engine status + actions
      - Catalog status + actions (rebuild, log, cancel build)
      - Debug items
    """
    # Optional: Settings helpers
    if show_settings_buttons:
        print(f"OPEN SETTINGS FILE | bash=/usr/bin/env param1=python3 param2={plugin_path} param3=--open-settings terminal=false refresh=true")
        print(f"CLEAR CACHED DATA | bash=/usr/bin/env param1=python3 param2={plugin_path} param3=--clear-data terminal=false refresh=true")

    # Feature toggle (if present in your config/env)
    use_astro = env_bool("CLEAR_SKY_USE_ASTROPLAN", CONFIG.get("CLEAR_SKY_USE_ASTROPLAN", "0"))
    print(f"Astro targets (feature): {'ON' if use_astro else 'OFF'} | color={'green' if use_astro else '#AAAAAA'}")

    # Astronomy engine status + actions
    istate = _read_install_state() or {}
    eng_status = istate.get("status", "unknown")
    eng_msg = istate.get("msg", "not installed")
    print(f"Astronomy engine: {eng_msg} | color={_status_color(eng_status)}")
    print(f"Install/Repair Astronomy Engine | bash=/usr/bin/env param1=python3 param2={plugin_path} param3=--install-deps terminal=true refresh=true")
    print(f"Show Install Log | bash=/usr/bin/open param1={INSTALL_LOG_PATH} terminal=false")
    print(f"Reset Engine (remove venv) | bash=/usr/bin/env param1=python3 param2={plugin_path} param3=--reset-engine terminal=true refresh=true")

    # Catalog status + actions
    cstate = _catalog_state()
    c_status = cstate.get("status", "idle")
    c_msg = cstate.get("msg", "idle")
    print(f"Catalog build: {c_msg} | color={_status_color(c_status)}")

    info = catalog_info()  # your helper
    if info.get("exists"):
        data = catalog_load() or {}
        meta = data.get("meta", {})
        per = meta.get("per_catalog", {})
        cnts = f"M:{per.get('messier', 0)}  N:{per.get('ngc', 0)}  I:{per.get('ic', 0)}"
        print(f"Targets catalog: {info.get('count', 0)} items ({cnts}) | color=green")
        print(f"Open targets file | bash=/usr/bin/open param1={CATALOG_PATH} terminal=false refresh=false")
    else:
        print(f"Targets catalog: not found | color=red")

    print(f"Rebuild targets catalog | bash=/usr/bin/env param1=python3 param2={plugin_path} param3=--refresh-catalog terminal=true refresh=true")
    print(f"Show Catalog Log | bash=/usr/bin/open param1={CATALOG_LOG_PATH} terminal=false")

    # Cancel catalog build if running
    pid = cstate.get("pid")
    if pid and is_proc_alive(pid) and c_status == "running":
        print(f"Cancel catalog build | bash=/bin/kill param1=-TERM param2={pid} terminal=false refresh=true")

    # Optional: daily refresh cancel (the ClearOutside fetch worker)
    if show_refresh_cancel:
        lock = lock_read()
        rpid = lock.get("pid")
        if rpid and is_proc_alive(rpid):
            print(f"Cancel refresh | bash=/bin/kill param1=-TERM param2={rpid} terminal=false refresh=true")

    # Debug tools
    print(f"Debug SIMBAD sample | bash=/usr/bin/env param1=python3 param2={plugin_path} param3=--debug-catalog terminal=true refresh=false")
    print(f"Debug VizieR NGC/IC | bash=/usr/bin/env param1=python3 param2={plugin_path} param3=--debug-vizier-ngcic terminal=true refresh=false")


def render_from_results(data):
    results = data.get("results", [])
    sites_with_good = sum(1 for r in results if r.get("days_with_good"))

    # Menubar
    if sites_with_good > 0:
        print(f"🔭 CLEAR SKIES ({sites_with_good} site{'s' if sites_with_good > 1 else ''}) | color=teal")
    else:
        print("☁️ NO GOOD SKIES | color=red")
    print("---")

    # Per-location sections
    for idx, r in enumerate(results):
        print(r['name'])
        if r.get("err"):
            print(f"Error: {r['err']} | color=red")

        if r.get("days_with_good"):
            for d in r["days_with_good"]:
                astro = f"{d['astro_start']} - {d['astro_end']}" if d['astro_start'] else "n/a"
                hours = "none" if not d["good"] else ", ".join(f"{h:02d}" for h in d["good"])
                # Group day line + hours; day labels are already short (e.g., "Sun 7")
                print(f"--{d['label']} → {hours} | color=green")
        else:
            print("No days with good conditions found.")

        if idx < len(results) - 1:
            print("———")

    # Footer: when was this computed
    print("---")
    print(f"DATA UPDATED ON: {get_last_update()}")

    # Admin tools
    print("---")
    plugin_path = os.path.realpath(__file__)
    render_admin_section(plugin_path, show_settings_buttons=True, show_refresh_cancel=False)



def render_progress():
    p = read_json(PROGRESS_PATH, {}) or {}
    current = p.get("current", 0)
    total   = max(1, p.get("total", 1))
    note    = p.get("note", "Working…")

    # Menubar progress
    print(f"⏳ Refreshing {current}/{total}… | color=#3a7bd5")
    print("---")
    print(note)

    # Show last known results (if any) below a divider
    data = read_json(RESULTS_PATH, {})
    if data:
        print("———")
        print("Last results:")
        render_from_results_inline(data)

    # Admin tools (include Cancel refresh here)
    print("———")
    plugin_path = os.path.realpath(__file__)
    render_admin_section(plugin_path, show_settings_buttons=True, show_refresh_cancel=True)



def render_from_results_inline(data):
    # Minimal inline renderer for progress screen
    results = data.get("results", [])
    for idx, r in enumerate(results):
        line = r["name"]
        good_days = len(r.get("days_with_good", []))
        print(f"{line} — {good_days} day(s) with good hours")
        if idx < len(results) - 1:
            print("…")

# =========
# Main (front-end render) + Worker entry
# =========
def main_render():
    # If a refresh is running, show progress
    p = read_json(PROGRESS_PATH, {})
    if p and p.get("state") == "running":
        return render_progress()

    # If we have results from today, show them; else kick off worker and show starting state
    data = read_json(RESULTS_PATH, {})
    if data and data.get("date") == datetime.date.today().isoformat():
        return render_from_results(data)

    # Start background worker (only once/day heavy task)
    # Guard with lock so we don't double-start
    lock = lock_read()
    pid = lock.get("pid")
    if not (pid and is_proc_alive(pid)):
        # Create a small progress stub so UI immediately shows progress
        write_json(PROGRESS_PATH, {"state":"running", "current":0, "total":1, "note":"Starting daily refresh…"})
        spawn_worker()

    # Show initial progress
    render_progress()

def main_worker():
    # Only one worker at a time
    lock = lock_read()
    pid = lock.get("pid")
    if pid and is_proc_alive(pid):
        return  # another worker is active
    # Run the heavy cycle
    lock_write(os.getpid())
    try:
        run_cycle_and_cache()
    finally:
        lock_clear()

# ------------------
if __name__ == "__main__":
    # Quick actions (open settings)
    if handle_cli_actions():
        sys.exit(0)

    # Worker mode?
    if len(sys.argv) >= 2 and sys.argv[1] == "--run-cycle":
        main_worker()
        sys.exit(0)

    # Normal render
    # NOTE: set the plugin filename interval short (e.g., .30s) to see live progress;
    # heavy work still happens once/day due to caching/lock gating.
    CONFIG = CONFIG  # make sure CONFIG is in scope for debug()
    main_render()
