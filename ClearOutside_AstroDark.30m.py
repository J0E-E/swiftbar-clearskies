#!/usr/bin/env python3
# <xbar.title>Clear Outside: Astro Dark Good Hours (Multi-Location)</xbar.title>
# <xbar.version>v1.9</xbar.version>
# <xbar.author>Your Friendly Chat Assistant</xbar.author>
# <xbar.desc>Checks ClearOutside for Good hours during Astro Dark. Supports settings file + min consecutive hours filter.</xbar.desc>
# <xbar.dependencies>python3</xbar.dependencies>
# <xbar.abouturl>https://clearoutside.com/</xbar.abouturl>

import os, re, sys, pathlib, datetime, urllib.request, subprocess
import html as ihtml  # unescape HTML entities in <h1>
import time



# =======================
# Config (defaults)
# =======================
def env_bool(name, default_str):
    v = os.environ.get(name, default_str)
    if v is None: return False
    v = str(v).strip().lower()
    return v in ("1", "true", "yes", "on")

# Defaults (may be overridden by settings file and/or env)
DEFAULTS = {
    "CLEAR_SKY_LAT": "28.01",
    "CLEAR_SKY_LON": "-82.75",
    # If a settings file isn't provided, we look for this (relative to plugin dir):
    "CLEAR_SKY_SETTINGS_FILE": "clear_sky_settings.txt",
    # Back-compat: if CLEAR_SKY_SETTINGS_FILE not set, we also check CLEAR_SKY_COORDS_FILE:
    "CLEAR_SKY_COORDS_FILE": "clear_sky_coords.txt",  # legacy; treated as a settings file too
    "CLEAR_SKY_COORDS": "",
    "CLEAR_SKY_SHOW_NOTIFICATIONS": "1",
    # Keeping your current default behavior from your snippet:
    "CLEAR_SKY_NOTIFY_EVERY_RUN": "1",
    "CLEAR_SKY_VERBOSE_DEBUG": "0",
    "CLEAR_SKY_TEST_FILE": "",
    "CLEAR_SKY_ALLOW_DIALOG_FALLBACK": "0",
    # NEW: min consecutive “good” hours required to count a day
    "CLEAR_SKY_MIN_CONSEC_GOOD_HOURS": "1",
}

# Load env snapshot early (used after settings file for precedence)
ENV_SNAPSHOT = dict(os.environ)

# SwiftBar data/cache (for "notified today" flag)
PLUGIN_DATA_PATH = os.environ.get("SWIFTBAR_PLUGIN_DATA_PATH") or os.environ.get("SWIFTBAR_PLUGIN_CACHE_PATH") \
                   or os.path.expanduser("~/.cache/SwiftBar/ClearOutside")
pathlib.Path(PLUGIN_DATA_PATH).mkdir(parents=True, exist_ok=True)

def today_flag_path():
    today_key = datetime.date.today().isoformat()
    return os.path.join(PLUGIN_DATA_PATH, f"notified_{today_key}.flag")

# ==============
# Helper funcs
# ==============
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

def debug(msg):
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

def send_notification(title, message):
    if _osascript_notify(title, message): return "sent (osascript)"
    if _terminal_notifier_notify(title, message): return "sent (terminal-notifier)"
    if _osascript_dialog_alert(title, message): return "shown (modal dialog)"
    return "failed (osascript + tn)"

def notify_once_today(title, message):
    flag_file = today_flag_path()
    if os.path.exists(flag_file):
        return "suppressed (already sent today)"
    status = send_notification(title, message)
    if status.startswith("sent") or status.startswith("shown"):
        try: pathlib.Path(flag_file).write_text("1", encoding="utf-8")
        except Exception: pass
    return status

def parse_coords_env(s: str):
    """Parse CLEAR_SKY_COORDS into [(lat, lon)] using separators ; | newline."""
    if not s:
        return []
    pairs = []
    for token in re.split(r'[;\|\n]+', s):
        tok = token.strip()
        if not tok: continue
        m = re.match(r'^\s*([+-]?\d+(?:\.\d+)?)\s*,\s*([+-]?\d+(?:\.\d+)?)\s*$', tok)
        if m:
            pairs.append((m.group(1), m.group(2)))
    return pairs

def parse_settings_file(path: str):
    """
    Settings file parser:
      - KEY=VALUE lines set config (same keys as env vars).
      - Bare 'lat,lon' lines are added to coords.
      - # starts a comment; blank lines ignored.
    Returns (dict_config, list_coord_pairs).
    """
    cfg = {}
    coords = []
    if not os.path.exists(path):
        return cfg, coords
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                # Remove trailing inline comment
                if "#" in line:
                    line = line.split("#", 1)[0].strip()
                # KEY=VALUE ?
                m_kv = re.match(r'^([A-Za-z0-9_]+)\s*=\s*(.*)$', line)
                if m_kv:
                    key, val = m_kv.group(1).strip(), m_kv.group(2).strip()
                    # Strip surrounding quotes if present
                    if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
                        val = val[1:-1]
                    cfg[key] = val
                    continue
                # lat,lon?
                m_pair = re.match(r'^([+-]?\d+(?:\.\d+)?)\s*,\s*([+-]?\d+(?:\.\d+)?)$', line)
                if m_pair:
                    coords.append((m_pair.group(1), m_pair.group(2)))
    except Exception as e:
        # Safe fail: just ignore file on error
        pass
    return cfg, coords

def dedupe_pairs(pairs):
    seen = set()
    out = []
    for lat, lon in pairs:
        key = (lat.strip(), lon.strip())
        if key not in seen:
            seen.add(key)
            out.append(key)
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
        headers={
            "User-Agent": "Mozilla/5.0 (SwiftBar-ClearOutside-Checker)",
            "Accept": "text/html",
            "Accept-Language": "en-US,en;q=0.9",
        },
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
        label = f"{m_label.group(1)} {m_label.group(2)}" if m_label else day_id
        m_astro = re.search(r'Astro Dark:\s*([0-2]\d:[0-5]\d)\s*-\s*([0-2]\d:[0-5]\d)', block)
        astro_start, astro_end = (m_astro.group(1), m_astro.group(2)) if m_astro else (None, None)
        hours = []
        for cls, hour in re.findall(r'<li class="fc_(good|ok|bad)".*?>\s*(?:<span[^>]*>.*?</span>\s*)?([0-2]\d)\s*<', block, flags=re.DOTALL):
            hours.append({"h": int(hour), "class": cls})
        days.append({"id": day_id, "label": label, "astro_start": astro_start, "astro_end": astro_end, "hours": hours})
    return days

def hoursequence_from_range(start, end):
    """Inclusive hour sequence (ordered) for an HH:MM - HH:MM range; wraps midnight."""
    sH, _ = map(int, start.split(":"))
    eH, _ = map(int, end.split(":"))
    seq = []
    h = sH
    for _ in range(25):  # safety
        seq.append(h)
        if h == eH:
            break
        h = (h + 1) % 24
    return seq

def analyze(days):
    """Return [(day_dict, sorted_good_hours_in_astro)]."""
    out = []
    for d in days:
        if not d["astro_start"] or not d["astro_end"] or not d["hours"]:
            out.append((d, [])); continue
        astro_seq = hoursequence_from_range(d["astro_start"], d["astro_end"])
        good_set = {x["h"] for x in d["hours"] if x["class"] == "good"}
        good_in_astro = [h for h in astro_seq if h in good_set]
        # Present hours sorted 00..23 for stability in UI:
        out.append((d, sorted(set(good_in_astro))))
    return out

def meets_min_consecutive(good_hours_sorted, astro_start, astro_end, min_consec):
    """Check if there exists a run of >= min_consec consecutive good hours *within* the astro window."""
    if min_consec <= 1:
        return len(good_hours_sorted) > 0
    if not astro_start or not astro_end or not good_hours_sorted:
        return False
    astro_seq = hoursequence_from_range(astro_start, astro_end)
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
# Config load (settings file -> env override)
# =========
def load_config():
    # Start with defaults
    cfg = dict(DEFAULTS)

    # Resolve settings file path
    settings_path = ENV_SNAPSHOT.get("CLEAR_SKY_SETTINGS_FILE", "").strip()
    if not settings_path:
        # Fall back to legacy env or default
        settings_path = ENV_SNAPSHOT.get("CLEAR_SKY_COORDS_FILE", "").strip()
    resolved_settings = resolve_path_relative_to_plugin(settings_path, DEFAULTS["CLEAR_SKY_SETTINGS_FILE"])

    # Parse settings file (also accepts legacy coords file)
    file_cfg, file_coords = parse_settings_file(resolved_settings)
    cfg.update(file_cfg)  # settings file overrides defaults

    # Finally, environment variables override everything
    for k in DEFAULTS.keys():
        if k in ENV_SNAPSHOT and len(ENV_SNAPSHOT[k].strip()) > 0:
            cfg[k] = ENV_SNAPSHOT[k].strip()

    # Attach some helpers to config
    cfg["_settings_file_resolved"] = resolved_settings
    cfg["_file_coords"] = file_coords
    return cfg

CONFIG = load_config()

def write_default_settings(path: str):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    template = """# Clear Skies settings
# You can use KEY=VALUE and/or one lat,lon per line.
# Examples:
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
    # Allow SwiftBar menu items to call the plugin to manage the settings file.
    if len(sys.argv) >= 2 and sys.argv[1] == "--open-settings":
        path = CONFIG.get("_settings_file_resolved")
        if path and not os.path.exists(path):
            write_default_settings(path)
        try:
            subprocess.run(["/usr/bin/open", path], check=False)
        except Exception:
            pass
        return True
    return False

# =========
# Main
# =========
def main():
    # Build coordinate list: settings file coords + CLEAR_SKY_COORDS + fallback LAT/LON
    file_pairs = CONFIG.get("_file_coords", [])
    env_pairs = parse_coords_env(CONFIG.get("CLEAR_SKY_COORDS",""))
    coord_list = dedupe_pairs(file_pairs + env_pairs)

    coords_source = None
    if coord_list:
        if file_pairs:
            coords_source = f"file:{CONFIG.get('_settings_file_resolved')}" + (", +env" if env_pairs else "")
        else:
            coords_source = "env:CLEAR_SKY_COORDS"
    else:
        coord_list = [(CONFIG.get("CLEAR_SKY_LAT"), CONFIG.get("CLEAR_SKY_LON"))]
        coords_source = "fallback:CLEAR_SKY_LAT/LON"

    # Read booleans/ints from CONFIG (after env override)
    SHOW_NOTIFICATIONS = env_bool("CLEAR_SKY_SHOW_NOTIFICATIONS", CONFIG.get("CLEAR_SKY_SHOW_NOTIFICATIONS","1"))
    NOTIFY_EVERY_RUN   = env_bool("CLEAR_SKY_NOTIFY_EVERY_RUN",   CONFIG.get("CLEAR_SKY_NOTIFY_EVERY_RUN","1"))
    VERBOSE_DEBUG      = env_bool("CLEAR_SKY_VERBOSE_DEBUG",      CONFIG.get("CLEAR_SKY_VERBOSE_DEBUG","0"))
    # New threshold
    try:
        MIN_CONSEC = int(CONFIG.get("CLEAR_SKY_MIN_CONSEC_GOOD_HOURS", "1"))
        if MIN_CONSEC < 1: MIN_CONSEC = 1
        if MIN_CONSEC > 24: MIN_CONSEC = 24
    except Exception:
        MIN_CONSEC = 1

    # Collect results per location
    results = []
    any_fetch_ok = False

    for lat, lon in coord_list:
        try:
            html = fetch_html_for(lat, lon)
            any_fetch_ok = True
            name = parse_location_name(html) or f"{lat},{lon}"
            tz_match = re.search(r'Timezone:\s*UTC[-+]\d+\.?\d*', html)
            tz = tz_match.group(0) if tz_match else None
            days = parse_days(html)
            analyzed = analyze(days)

            # Filter days by min consecutive requirement
            days_with_good = []
            for (d, good_sorted) in analyzed:
                if not good_sorted:
                    continue
                if meets_min_consecutive(good_sorted, d["astro_start"], d["astro_end"], MIN_CONSEC):
                    days_with_good.append((d, good_sorted))

            tonight_good = next((good for (d, good) in analyzed if d["id"] == "day_0"), [])
            # Note: menubar still shows count for tonight regardless of MIN_CONSEC, as per "keep as is".
            results.append({
                "lat": lat, "lon": lon, "name": name, "tz": tz,
                "days_with_good": days_with_good, "tonight_good": tonight_good, "err": None
            })
            time.sleep(3)
        except Exception as e:
            results.append({
                "lat": lat, "lon": lon, "name": f"{lat},{lon}", "tz": None,
                "days_with_good": [], "tonight_good": [], "err": str(e)
            })

    # Menubar text (aggregate across all locations) — unchanged per your snippet
    has_any_good = any(len(r["days_with_good"]) > 0 for r in results)
    if has_any_good:
        print(f"🔭 CLEAR SKIES THIS WEEK! | color=green")
    else:
        print("☁️ NO GOOD SKIES | color=#aaaaaa")

    # Dropdown
    print("---")
    # (You had these lines commented out in your snippet; leaving them out to "keep everything else as is")
    # print(f"Settings source: {coords_source}")
    # print(f"Parsed locations: {', '.join([f'{lat},{lon}' for (lat, lon) in coord_list])}")

    # Per-location sections
    for idx, r in enumerate(results):
        print(r['name'])
        if r["tz"]:
            print(r["tz"])
        if r["err"]:
            print(f"Error: {r['err']} | color=red")
        if r["days_with_good"]:
            for d, good in r["days_with_good"]:
                astro = f"{d['astro_start']} - {d['astro_end']}" if d['astro_start'] else "n/a"
                print(f"{d['label']}: Astro Dark {astro} → Good hrs: {fmt_hours_list(good)}")
        else:
            print("No days with ‘Good’ hours during Astro Dark found.")
        if idx < len(results) - 1:
            print("———")  # separator between locations

    print("---")
    plugin_path = os.path.realpath(__file__)
    print(
        f"Open Settings File | bash=/usr/bin/env param1=python3 param2={plugin_path} param3=--open-settings terminal=false refresh=true")

    if SHOW_NOTIFICATIONS:
        lines = []
        for r in results:
            if not r["days_with_good"]: continue
            lines.append(f"{r['name']}:")
            for d, good in r["days_with_good"]:
                lines.append(f"  • {d['label']}: {fmt_hours_list(good)}")
        if lines:
            title = "Clear Outside — Good Astro Hours (multi-location)"
            msg = "CHECK THE DROPDOWN FOR DETAILS!"
            status = send_notification(title, msg) if NOTIFY_EVERY_RUN else notify_once_today(title, msg)
    else:
        status = "disabled by env"

    # (You commented out these helper/status lines; keeping them off)
    # print(f"Notifications: {status}")
    # flag = today_flag_path()
    # if os.path.exists(flag):
    #     print(f"Reset today’s notification | bash=/bin/rm param1={flag} terminal=false refresh=true")
    # print(f"Send test (osascript) | bash=/usr/bin/osascript param1=-e param2=display\\ notification\\ \\\"SwiftBar\\ test\\ via\\ menu\\\"\\ with\\ title\\ \\\"SwiftBar\\\" terminal=false")
    # tn_path = terminal_notifier_path()
    # if tn_path:
    #     print(f"Send test (terminal-notifier) | bash={tn_path} param1=-title param2=SwiftBar param3=-message param4='Menu test' terminal=false")
    # else:
    #     print("Install terminal-notifier (Homebrew) | bash=/bin/bash param1=-lc param2='brew install terminal-notifier' terminal=true")

    # Debug (optional)
    if env_bool("CLEAR_SKY_VERBOSE_DEBUG", CONFIG.get("CLEAR_SKY_VERBOSE_DEBUG","0")):
        print("---"); print("Debug")
        print(f"Fetched at: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        print(f"Plugin dir: {plugin_dir()}")
        print(f"Settings file resolved: {CONFIG.get('_settings_file_resolved')} (exists={os.path.exists(CONFIG.get('_settings_file_resolved'))})")
        print(f"From file: {len(file_pairs)} | From env: {len(env_pairs)} | Final unique: {len(coord_list)}")
        print(f"Min consecutive good hours: {MIN_CONSEC}")
        print(f"Locations: {len(results)}  |  Any fetch ok: {any_fetch_ok}")
        for r in results:
            print(f"[{r['name']}] tonight_good={len(r['tonight_good'])}, days_with_good={len(r['days_with_good'])}, err={r['err']}")



if __name__ == "__main__":
    # Early action handler (so clicks don't render the normal menu):
    if handle_cli_actions():
        sys.exit(0)
    main()
