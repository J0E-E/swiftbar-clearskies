#!/usr/bin/env python3
# <xbar.title>Clear Outside: Astro Dark Good Hours (Multi-Location)</xbar.title>
# <xbar.version>v2.0</xbar.version>
# <xbar.author>Your Friendly Chat Assistant</xbar.author>
# <xbar.desc>Daily background refresh with progress, 5s inter-fetch delay, settings file, and min consecutive hours filter.</xbar.desc>
# <xbar.dependencies>python3</xbar.dependencies>
# <xbar.abouturl>https://clearoutside.com/</xbar.abouturl>

import os, re, sys, pathlib, datetime, urllib.request, subprocess, json, signal
import html as ihtml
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
    "CLEAR_SKY_USE_ASTROPLAN": "0",          # master flag
    "CLEAR_SKY_TARGETS_AUTOFETCH": "0",      # auto-build catalog (Phase 2)
    "CLEAR_SKY_ALT_MIN_DEG": "30",           # min altitude
    "CLEAR_SKY_MOON_SEP_MIN_DEG": "30",      # min Moon separation
    "CLEAR_SKY_MAX_MAG": "9.0",              # optional magnitude cut
    "CLEAR_SKY_LIMIT_TARGETS": "8",          # max targets per night/location
    "CLEAR_SKY_INCLUDE_PLANETS": "1",        # include bright planets
    "CLEAR_SKY_TARGETS_CACHE_DAYS": "30",    # recache frequency
}

ENV_SNAPSHOT = dict(os.environ)

# SwiftBar data/cache
PLUGIN_DATA_PATH = os.environ.get("SWIFTBAR_PLUGIN_DATA_PATH") or os.environ.get("SWIFTBAR_PLUGIN_CACHE_PATH") \
                   or os.path.expanduser("~/.cache/SwiftBar/ClearOutside")
pathlib.Path(PLUGIN_DATA_PATH).mkdir(parents=True, exist_ok=True)

RESULTS_PATH  = os.path.join(PLUGIN_DATA_PATH, "last_results.json")
PROGRESS_PATH = os.path.join(PLUGIN_DATA_PATH, "progress.json")
LOCK_PATH     = os.path.join(PLUGIN_DATA_PATH, "refresh.lock")
FLAG_TODAY    = lambda: os.path.join(PLUGIN_DATA_PATH, f"notified_{datetime.date.today().isoformat()}.flag")

# ==============
# Helper funcs
# ==============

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


def plugin_dir() -> str:
    try:
        return os.path.dirname(os.path.realpath(__file__))
    except Exception:
        return os.getcwd()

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


def resolve_path_relative_to_plugin(path_hint: str, default_name: str) -> str:
    name = (path_hint or "").strip() or default_name
    if os.path.isabs(name):
        return name
    return os.path.join(plugin_dir(), name)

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

def handle_cli_actions():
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
def render_from_results(data):
    results = data.get("results", [])
    sites_with_good = 0
    for r in results:
        if r.get("days_with_good"):
            sites_with_good += 1
    if sites_with_good > 0:
        print(f"🔭 CLEAR SKIES ({sites_with_good} site{'s' if sites_with_good > 1 else ''}) | color=teal")
    else:
        print("☁️ NO GOOD SKIES | color=red")
    print("---")

    for idx, r in enumerate(results):
        print(f"{r['name']}")
        if r.get("err"):
            print(f"Error: {r['err']} | color=red")
        if r.get("days_with_good"):
            for d in r["days_with_good"]:
                astro = f"{d['astro_start']} - {d['astro_end']}" if d['astro_start'] else "n/a"
                hours = "none" if not d["good"] else ", ".join(f"{h:02d}" for h in d["good"])
                print(f"--{d['label']} → {hours} | color=green")
        else:
            print("No days with good conditions found.")
        if idx < len(results) - 1:
            print("———")
    print("---")
    print(f"DATA UPDATED ON: {get_last_update()}")
    print("---")
    plugin_path = os.path.realpath(__file__)
    print(f"OPEN SETTINGS FILE | bash=/usr/bin/env param1=python3 param2={plugin_path} param3=--open-settings terminal=false refresh=true")
    print(f"CLEAR CACHED DATA | bash=/usr/bin/env param1=python3 param2={plugin_path} param3=--clear-data terminal=false refresh=true")

    # NEW: astro engine status & actions
    use_astro = env_bool("CLEAR_SKY_USE_ASTROPLAN", CONFIG.get("CLEAR_SKY_USE_ASTROPLAN", "0"))
    engine_detected = astro_engine_detected()
    status_txt = "ON" if use_astro else "OFF"
    status_color = "green" if use_astro else "#AAAAAA"
    engine_txt = "detected" if engine_detected else "not installed"
    engine_color = "green" if engine_detected else "red"

    print(f"Astro targets (feature): {status_txt} | color={status_color}")
    print(f"Astronomy engine: {engine_txt} | color={engine_color}")
    print(
        f"Check astronomy engine | bash=/usr/bin/env param1=python3 param2={plugin_path} param3=--check-astro terminal=true refresh=false")
    print(
        f"Install/Repair astronomy engine | bash=/usr/bin/env param1=python3 param2={plugin_path} param3=--bootstrap-astro terminal=true refresh=true")

def render_progress():
    p = read_json(PROGRESS_PATH, {})
    current = p.get("current", 0); total = p.get("total", 1)
    note = p.get("note", "Working…")
    # Menubar progress
    print(f"⏳ Refreshing {current}/{total}… | color=#3a7bd5")
    print("---")
    print(note)
    # If we have yesterday’s (or older) results, show them beneath while we refresh
    data = read_json(RESULTS_PATH, {})
    if data:
        print("———")
        print("Last results:")
        render_from_results_inline(data)

    print("———")
    # Offer cancel if we can
    lock = lock_read()
    pid = lock.get("pid")
    if pid and is_proc_alive(pid):
        # Kill via menu item
        print(f"Cancel refresh | bash=/bin/kill param1=-TERM param2={pid} terminal=false refresh=true")
    plugin_path = os.path.realpath(__file__)
    print(f"Open Settings File | bash=/usr/bin/env param1=python3 param2={plugin_path} param3=--open-settings terminal=false refresh=true")
    # NEW: astro engine status & actions
    use_astro = env_bool("CLEAR_SKY_USE_ASTROPLAN", CONFIG.get("CLEAR_SKY_USE_ASTROPLAN", "0"))
    engine_detected = astro_engine_detected()
    status_txt = "ON" if use_astro else "OFF"
    status_color = "green" if use_astro else "#AAAAAA"
    engine_txt = "detected" if engine_detected else "not installed"
    engine_color = "green" if engine_detected else "red"

    print(f"Astro targets (feature): {status_txt} | color={status_color}")
    print(f"Astronomy engine: {engine_txt} | color={engine_color}")
    print(f"Check astronomy engine | bash=/usr/bin/env param1=python3 param2={plugin_path} param3=--check-astro terminal=true refresh=false")
    print(f"Install/Repair astronomy engine | bash=/usr/bin/env param1=python3 param2={plugin_path} param3=--bootstrap-astro terminal=true refresh=true")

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
