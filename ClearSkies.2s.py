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
    "CLEAR_SKY_MOON_SEP_MIN_DEG": "30",         # min Moon separation
    "CLEAR_SKY_MAX_MAG": "9.0",                 # optional magnitude cut
    "CLEAR_SKY_LIMIT_TARGETS": "8",             # max targets per night/location
    "CLEAR_SKY_INCLUDE_PLANETS": "1",           # include bright planets
    "CLEAR_SKY_TARGETS_CACHE_DAYS": "30",       # recache frequency
    "CLEAR_SKY_CATALOGS": "messier,ngc,ic",     # catalogs to include
    "CLEAR_SKY_MIN_ALT_DEG": "25",              # adjust to taste
    "CLEAR_SKY_PREFILTER_BY_ALT": "1",          # 1=on, 0=off
    "CLEAR_SKY_TARGETS_MAX_NIGHTS": "7",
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
    # Targets auto-run during daily refresh (only when GOOD hours are updated)
    "CLEAR_SKY_TARGETS_ON_REFRESH": "1",
    # Step size for target scoring
    "CLEAR_SKY_TARGETS_STEP_MIN": "30",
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
def _local_today_date(utc_off_hours: float | None) -> datetime.date:
    from datetime import datetime, timezone, timedelta
    if utc_off_hours is None:
        return datetime.now().date()
    return (datetime.now(timezone.utc) + timedelta(hours=float(utc_off_hours))).date()


def _labels_for_site_night(date_iso: str, utc_off_hours: float) -> tuple[str, str]:
    """
    Return ('Fri 5','Sat 6') style labels for the *site's* local dates
    that this UTC night spans.
    """
    from datetime import datetime, timezone, timedelta
    y, m, d = map(int, date_iso.split("-"))
    base_utc = datetime(y, m, d, 0, 0, tzinfo=timezone.utc)
    local0 = (base_utc + timedelta(hours=float(utc_off_hours))).date()
    local1 = local0 + timedelta(days=1)
    wd = ["Mon","Tue","Wed","Thu","Fri","Sat","Sun"]
    return f"{wd[local0.weekday()]} {local0.day}", f"{wd[local1.weekday()]} {local1.day}"


def _filter_times_to_good_labels(times, utc_off_hours: float | None, label_to_good: dict, date_iso: str):
    """
    times: astropy Time array (UTC)
    utc_off_hours: local offset (float hours) parsed from the page
    label_to_good: {'Sun 7': [0,1,2,...], 'Mon 8': [...], ...} *astro-dark good only*
    date_iso: the UTC base date we’re evaluating
    Returns filtered times (possibly same as input if no overlap).
    """
    if utc_off_hours is None or not label_to_good:
        return times

    from datetime import datetime, timezone, timedelta
    t_dt = times.to_datetime(timezone=timezone.utc)

    y, m, d = map(int, date_iso.split("-"))
    base_utc = datetime(y, m, d, 0, 0, tzinfo=timezone.utc)
    local0 = (base_utc + timedelta(hours=float(utc_off_hours))).date()
    local1 = local0 + timedelta(days=1)

    lbl0 = f"{local0.strftime('%a')} {local0.day}"
    lbl1 = f"{local1.strftime('%a')} {local1.day}"

    good0 = set(label_to_good.get(lbl0, []) or [])
    good1 = set(label_to_good.get(lbl1, []) or [])

    keep_idx = []
    for i, t_utc in enumerate(t_dt):
        t_loc = t_utc + timedelta(hours=float(utc_off_hours))
        h = t_loc.hour
        ld = t_loc.date()
        if (ld == local0 and h in good0) or (ld == local1 and h in good1):
            keep_idx.append(i)

    return times[keep_idx] if keep_idx else None

def _utc_offset_from_page(html: str) -> float | None:
    """
    Try to parse timezone like: 'Timezone: UTC-4', 'UTC+5.5', or 'UTC+5:30'.
    Returns offset in hours (float) or None if not found.
    """
    m = re.search(r'UTC\s*([+-])\s*(\d+)(?:[:\.](\d+))?', html, flags=re.I)
    if not m:
        return None
    sign = -1.0 if m.group(1) == '-' else 1.0
    hh = float(m.group(2) or "0")
    mm = m.group(3)
    if mm is not None:
        # either 'UTC+5:30' or 'UTC+5.30' → treat as minutes if <=59, else decimal
        try:
            mmin = float(mm)
            if mmin <= 59:
                return sign * (hh + mmin/60.0)
            else:
                # rare edge; fallback to decimal
                return sign * (hh + float("0." + mm))
        except Exception:
            return sign * hh
    return sign * hh


def _parse_tz_offset_hours_from_html(html: str) -> float | None:
    """
    Parse 'Timezone: UTC-4' or 'Timezone: UTC+5.5' from the Clear Outside page.
    Returns offset hours (float), or None if not found.
    """
    m = re.search(r'Timezone:\s*UTC\s*([+-]\d+(?:\.\d+)?)', html, flags=re.IGNORECASE)
    if not m:
        return None
    try:
        return float(m.group(1))
    except Exception:
        return None

def _day_label_for_date(date_iso: str) -> str:
    """
    Build the Clear Outside day label like 'Fri 5' for a given YYYY-MM-DD.
    Uses English 3-letter weekday abbreviations.
    """
    dt = datetime.datetime.fromisoformat(date_iso)
    wd = ["Mon","Tue","Wed","Thu","Fri","Sat","Sun"][dt.weekday()]
    return f"{wd} {dt.day}"

def _good_hours_from_page_for_date(html: str, date_iso: str) -> tuple[set[int], set[int]]:
    """
    From a Clear Outside HTML page, return two sets of GOOD hours:
      today_set for 'date_iso' and next_set for date_iso + 1 day.
    Matching is done by the 'Fri 5' style label the page shows.
    """
    days = parse_days(html)  # you already have this
    # Build quick map: label -> set_of_good_hours
    label_to_hours = {}
    for d in days:
        hrs = set(h["h"] for h in d.get("hours", []) if h.get("class") == "good")
        label_to_hours[d["label"]] = hrs

    # Today label and next-day label
    lbl_today = _day_label_for_date(date_iso)
    lbl_next  = _day_label_for_date((datetime.date.fromisoformat(date_iso) + datetime.timedelta(days=1)).isoformat())

    return label_to_hours.get(lbl_today, set()), label_to_hours.get(lbl_next, set())

def _filter_times_to_good_hours(times, utc_to_local_offset_hours: float,
                                good_hours_today: set[int], good_hours_next: set[int],
                                date_iso: str):
    from datetime import datetime, timezone, timedelta

    if times is None:
        return None

    # Compute the two *local* calendar dates that tonight spans
    y, m, d = map(int, date_iso.split("-"))
    base_utc = datetime(y, m, d, 0, 0, tzinfo=timezone.utc)
    local0 = (base_utc + timedelta(hours=float(utc_to_local_offset_hours))).date()
    local1 = local0 + timedelta(days=1)

    kept = []
    for t in times:
        dt_utc = t.to_datetime(timezone.utc)
        dt_loc = dt_utc + timedelta(hours=float(utc_to_local_offset_hours))
        hour = dt_loc.hour
        if dt_loc.date() == local0:
            if hour in good_hours_today: kept.append(t)
        elif dt_loc.date() == local1:
            if hour in good_hours_next: kept.append(t)

    return type(times)(kept) if kept else None


def _venv_home_from_python(py_path: str) -> str:
    # ".../venv/bin/python" -> ".../venv"
    return os.path.realpath(os.path.dirname(os.path.dirname(py_path)))

def _need_reexec_into_managed(vpy: str) -> bool:
    """
    Return True if we should switch to the managed venv interpreter.
    Uses sys.prefix/base_prefix (not VIRTUAL_ENV) to avoid loops.
    """
    if not vpy or not os.path.exists(vpy):
        return False

    tgt_home = _venv_home_from_python(vpy)

    # If we're in a venv, sys.prefix points at the venv home; otherwise it
    # equals base_prefix.
    cur_home   = os.path.realpath(getattr(sys, "prefix", ""))
    base_home  = os.path.realpath(getattr(sys, "base_prefix", cur_home))
    in_venv_now = (cur_home != base_home) and os.path.isdir(cur_home)

    # If we are already in *this* managed venv, no need to re-exec.
    if in_venv_now and cur_home == tgt_home:
        return False

    # If current executable is already the same file as vpy and we’re in a venv,
    # also consider it OK (extra safety).
    try:
        if in_venv_now and os.path.samefile(sys.executable, vpy):
            return False
    except Exception:
        pass

    # Otherwise, re-exec into managed venv.
    return True


def _same_python(a, b):
    try:
        import os
        return os.path.samefile(a, b)
    except Exception:
        return a == b
# ---------- Target picker helpers (lazy imports; no top-level heavy deps) ----------

def _astropy_quick_tweaks():
    """Avoid first-run network stalls from IERS auto-downloads."""
    try:
        from astropy.utils import iers
        iers.conf.auto_download = False
        iers.conf.use_iers_A = False
        iers.conf.auto_max_age = None  # don't trigger refresh attempts
    except Exception:
        pass

def _parse_latlon_arg(s: str) -> tuple[float, float]:
    import re
    m = re.match(r'\s*([+-]?\d+(?:\.\d+)?)\s*,\s*([+-]?\d+(?:\.\d+)?)\s*$', s or "")
    if not m:
        raise ValueError("lat,lon expected (e.g. 28.01,-82.75)")
    return float(m.group(1)), float(m.group(2))

def _astronight_times(lat: float, lon: float, date_iso: str, *, step_min: int = 30, verbose: bool = False):
    """
    Return (observer, times, dt_hours). 'times' is an astropy Time array sampling
    the astronomical night that straddles 'date_iso' (UTC).
    """
    from datetime import datetime, timezone
    import astropy.units as u
    from astropy.time import Time
    from astropy.coordinates import EarthLocation
    from astroplan import Observer

    if verbose: print("  [night] initializing astropy/astroplan…", flush=True)
    loc = EarthLocation(lat=float(lat)*u.deg, lon=float(lon)*u.deg)
    obs = Observer(location=loc)

    y, m, d = map(int, date_iso.split("-"))
    t_mid = Time(datetime(y, m, d, 0, 0, tzinfo=timezone.utc))

    if verbose: print("  [night] solving for evening/morning astronomical twilight…", flush=True)
    try:
        t_even = obs.twilight_evening_astronomical(t_mid - 12*u.hour, which="next")
        t_morn = obs.twilight_morning_astronomical(t_mid + 12*u.hour, which="previous")
        if t_morn > t_even:
            t_even = obs.twilight_evening_astronomical(t_mid - 36*u.hour, which="next")
            t_morn = obs.twilight_morning_astronomical(t_mid + 36*u.hour, which="previous")
    except Exception:
        return None, None, None

    if t_morn <= t_even:
        # unwrap
        t_morn = t_morn + 1*u.day

    dt = (step_min * u.min)
    n = int(((t_morn - t_even)/dt).to_value(u.dimensionless_unscaled)) + 1
    times = t_even + (dt * list(range(max(1, n))))
    if verbose:
        print(f"  [night] window OK: {len(times)} samples at {step_min} min steps", flush=True)
    return obs, times, float(step_min)/60.0

def _safe_get_moon(times):
    """Return SkyCoord of the Moon for each Time entry, or None on failure."""
    try:
        from astropy.coordinates import get_moon
        return get_moon(times)  # SkyCoord array in GCRS
    except Exception:
        return None

def _planet_alt_series(observer, times, planet_name: str):
    """
    Returns (alt_deg_array, moon_sep_deg_array_or_None), or (None,None) on failure.
    """
    try:
        import numpy as np
        import astropy.units as u
        from astropy.coordinates import AltAz, get_body, get_moon
    except Exception:
        return None, None

    try:
        body = get_body(planet_name, times)  # SkyCoord in GCRS
        altaz_frame = AltAz(obstime=times, location=observer.location)
        altaz = body.transform_to(altaz_frame)
        alt_deg = altaz.alt.deg

        try:
            m = get_moon(times)
            sep = body.separation(m).deg
        except Exception:
            sep = None

        return alt_deg, sep
    except Exception:
        return None, None

def _score_series(alt_deg, mask_ok, sep_deg, min_alt_deg):
    """
    Compute simple metrics over the boolean pass mask.
    Returns dict or None if nothing passes.
    """
    import numpy as np
    idx = np.where(mask_ok)[0]
    if idx.size == 0:
        return None
    max_alt = float(np.max(alt_deg[idx]))
    steps_ok = int(idx.size)
    min_moon_sep = float(np.min(sep_deg[idx])) if (sep_deg is not None) else 180.0
    return {"max_alt_deg": max_alt, "steps_ok": steps_ok, "min_moon_sep_deg": min_moon_sep}


def _pick_targets_for_night(observer, times, dt_hours, items, *,
                            min_alt_deg: float, moon_sep_min_deg: float,
                            limit: int, include_planets: bool,
                            verbose: bool = True, progress_every: int | None = None,
                            utc_off_hours: float | None = None):
    """
    Evaluate catalog targets + optional planets inside the provided 'times' samples.
    Returns [{name,max_alt_deg,hours_above_min,best_utc,best_local,score}, …] sorted by score desc.

    NOTE: 'best_local' is computed using 'utc_off_hours' (float hours) if provided,
          so display lines can match the local GOOD-hour list.
    """
    if times is None or len(times) == 0 or not items:
        return []

    import time as _time
    import numpy as np
    import astropy.units as u
    from datetime import timezone, timedelta
    from astropy.coordinates import SkyCoord, AltAz
    from astroplan import FixedTarget

    results = []
    n = len(items)
    if progress_every is None:
        progress_every = max(50, n // 20)  # ~5% updates, at least every 50

    if verbose:
        print(f"Evaluating {n} catalog objects "
              f"(min_alt={min_alt_deg}°, moon_sep_min={moon_sep_min_deg}°, "
              f"samples={len(times)}, step={dt_hours*60:.0f} min)…", flush=True)

    # Moon coords once (optional)
    moon_sc = _safe_get_moon(times)

    t0 = _time.time()
    for i, it in enumerate(items, start=1):
        name = it.get("name") or it.get("id") or "?"
        ra_h = it.get("ra_hour"); dec_d = it.get("dec_deg")
        if ra_h is None or dec_d is None:
            continue

        try:
            target = FixedTarget(coord=SkyCoord(ra=ra_h*15.0*u.deg, dec=dec_d*u.deg, frame="icrs"), name=name)
            altaz = observer.altaz(times, target)
            alt_deg = altaz.alt.deg
        except Exception:
            continue

        # Moon separation series (or 180 if not available)
        if moon_sc is not None:
            try:
                sep_deg = target.coord.separation(moon_sc).deg
            except Exception:
                sep_deg = np.full_like(alt_deg, 180.0)
        else:
            sep_deg = np.full_like(alt_deg, 180.0)

        mask_alt = alt_deg >= float(min_alt_deg)
        mask_ok = mask_alt
        if moon_sep_min_deg is not None:
            mask_ok = mask_ok & (sep_deg >= float(moon_sep_min_deg))

        metrics = _score_series(alt_deg, mask_ok, sep_deg, min_alt_deg)
        if metrics is not None:
            idx_ok = np.where(mask_ok)[0]
            idx_best = idx_ok[np.argmax(alt_deg[idx_ok])]
            best_dt_utc = times[idx_best].to_datetime(timezone.utc)  # tz-aware UTC
            best_utc = best_dt_utc.strftime("%H:%M")
            best_local = None
            if utc_off_hours is not None:
                best_local = (best_dt_utc + timedelta(hours=float(utc_off_hours))).strftime("%H:%M")

            hours_ok = metrics["steps_ok"] * dt_hours
            a = metrics["max_alt_deg"]/90.0
            d = min(1.0, hours_ok/6.0)
            m = min(1.0, metrics["min_moon_sep_deg"]/180.0)
            score = 0.5*a + 0.35*d + 0.15*m
            results.append({
                "name": name,
                "max_alt_deg": round(metrics["max_alt_deg"], 1),
                "best_utc": best_utc,
                "best_local": best_local,     # <-- NEW: local display time
                "hours_above_min": round(hours_ok, 2),
                "score": round(score, 3),
            })

        if verbose and (i % progress_every == 0 or i == n):
            _ascii_progress(i, n, t0, prefix="  ")

    # Optional planets
    if include_planets:
        if verbose:
            print("Evaluating bright planets…", flush=True)
        for pname in ["jupiter", "saturn", "mars", "venus"]:
            alt_deg, sep_deg = _planet_alt_series(observer, times, pname)
            if alt_deg is None:
                if verbose:
                    print(f"  {pname.title()}: skipped (no ephemeris)", flush=True)
                continue
            mask_alt = alt_deg >= float(min_alt_deg)
            mask_ok = mask_alt
            if moon_sep_min_deg is not None and sep_deg is not None:
                mask_ok = mask_ok & (sep_deg >= float(moon_sep_min_deg))

            metrics = _score_series(alt_deg, mask_ok, sep_deg, min_alt_deg)
            if metrics is None:
                if verbose:
                    print(f"  {pname.title()}: no passes", flush=True)
                continue

            idx_ok = np.where(mask_ok)[0]
            idx_best = idx_ok[np.argmax(alt_deg[idx_ok])]
            best_dt_utc = times[idx_best].to_datetime(timezone.utc)
            best_utc = best_dt_utc.strftime("%H:%M")
            best_local = None
            if utc_off_hours is not None:
                from datetime import timedelta
                best_local = (best_dt_utc + timedelta(hours=float(utc_off_hours))).strftime("%H:%M")

            hours_ok = metrics["steps_ok"] * dt_hours
            a = metrics["max_alt_deg"]/90.0
            d = min(1.0, hours_ok/6.0)
            m = min(1.0, metrics["min_moon_sep_deg"]/180.0)
            score = 0.5*a + 0.35*d + 0.15*m
            results.append({
                "name": pname.title(),
                "max_alt_deg": round(metrics["max_alt_deg"], 1),
                "best_utc": best_utc,
                "best_local": best_local,     # <-- NEW
                "hours_above_min": round(hours_ok, 2),
                "score": round(score, 3),
            })
            if verbose:
                print(f"  {pname.title()}: ok (max_alt={metrics['max_alt_deg']:.1f}°, "
                      f"hrs>alt={hours_ok:.2f}, best={best_utc} UTC)", flush=True)

    results.sort(key=lambda x: x["score"], reverse=True)
    if verbose:
        print(f"Done evaluating targets. Candidates that passed filters: {len(results)}", flush=True)
    return results[: max(1, int(limit))]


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
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    os.execve(py, [py, os.path.realpath(__file__)] + args, env)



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
    # Always use the managed venv location (VENV_DIR)
    return VENV_DIR

def venv_python() -> str | None:
    # Delegate to the managed-venv helper
    return _venv_python()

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
    Ensure astro deps for current CLI action.
    Returns True if we re-exec'd or kicked an installer (caller should exit).
    """
    managed = env_bool("CLEAR_SKY_MANAGED_VENV", CONFIG.get("CLEAR_SKY_MANAGED_VENV", "1"))
    vpy = _venv_python()
    have_here = _astro_imports_ok(sys.executable)

    if managed:
        # If venv exists but missing deps, install first.
        if vpy and not _astro_imports_ok(vpy):
            _spawn_installer()
            print("Astronomy engine is installing in the background…")
            print(f"Open Install Log | bash=/usr/bin/open param1={INSTALL_LOG_PATH} terminal=false")
            return True

        # If venv exists and we’re not actually inside *that* venv, hop in.
        if vpy and _need_reexec_into_managed(vpy):
            print(f"[env] re-executing inside managed venv: {vpy}", flush=True)
            _reexec_in(vpy, sys.argv[1:])  # does not return
            return True

        # If venv doesn't exist at all -> start installer.
        if not vpy:
            _spawn_installer()
            print("Astronomy engine is installing in the background…")
            print(f"Open Install Log | bash=/usr/bin/open param1={INSTALL_LOG_PATH} terminal=false")
            return True

        # Already inside the managed venv and deps OK.
        return False

    # Managed venv disabled -> require deps in current python.
    if not have_here:
        print("Missing packages (numpy, astropy, astroplan, astroquery).")
        print(f"Either enable CLEAR_SKY_MANAGED_VENV=1 or run:\n  {sys.executable} -m pip install numpy astropy astroplan astroquery")
        return True

    return False

def handle_cli_actions():
    # Usage: --targets-dryrun "lat,lon" YYYY-MM-DD [--step-min=30] [--limit=8] [--quiet]
    if len(sys.argv) >= 2 and sys.argv[1] == "--targets-dryrun":
        managed = env_bool("CLEAR_SKY_MANAGED_VENV", CONFIG.get("CLEAR_SKY_MANAGED_VENV", "1"))
        vpy = _venv_python()
        print(f"[env] managed_venv={managed}  sys.executable={sys.executable}", flush=True)
        print(f"[env] venv_python={vpy or '(none)'}", flush=True)

        # This will re-exec into the venv when needed (or kick off install)
        if _ensure_engine_and_maybe_reexec():
            sys.exit(0)
        try:
            if len(sys.argv) < 4:
                print("Usage: --targets-dryrun \"lat,lon\" YYYY-MM-DD [--step-min=30] [--limit=8] [--quiet]")
                sys.exit(0)

            lat, lon = _parse_latlon_arg(sys.argv[2])
            date_iso = sys.argv[3]
            # flags
            step_min = 30
            limit = int(CONFIG.get("CLEAR_SKY_LIMIT_TARGETS", "8") or "8")
            verbose = True
            for arg in sys.argv[4:]:
                m = re.match(r"--step-min=(\d+)", arg)
                if m: step_min = int(m.group(1)); continue
                m = re.match(r"--limit=(\d+)", arg)
                if m: limit = int(m.group(1)); continue
                if arg == "--quiet": verbose = False

            print("== Dry run: nightly target picker ==", flush=True)
            print(f"Site: {lat:.4f},{lon:.4f}   Date (UTC): {date_iso}", flush=True)
            print(f"Step: {step_min} min   Limit: {limit}", flush=True)

            # filters from config
            try:
                min_alt = float(CONFIG.get("CLEAR_SKY_MIN_ALT_DEG", "25"))
            except Exception:
                min_alt = 25.0
            try:
                moon_sep_min = float(CONFIG.get("CLEAR_SKY_MOON_SEP_MIN_DEG", "30"))
            except Exception:
                moon_sep_min = 30.0
            include_planets = env_bool("CLEAR_SKY_INCLUDE_PLANETS", CONFIG.get("CLEAR_SKY_INCLUDE_PLANETS", "1"))
            print(
                f"Filters: min_alt={min_alt}°, moon_sep_min={moon_sep_min}°, planets={'on' if include_planets else 'off'}",
                flush=True)

            # load catalog
            print("Loading targets catalog…", flush=True)
            cat = catalog_load() or {}
            items = cat.get("items", [])
            if not items:
                print("No targets catalog found. Run --refresh-catalog first.")
                sys.exit(0)
            print(f"Catalog entries: {len(items)}", flush=True)

            # quick declination prefilter
            dec_min, dec_max = _dec_window_for_site(lat, min_alt)
            items = [it for it in items if it.get("dec_deg") is None or (dec_min <= float(it["dec_deg"]) <= dec_max)]
            print(f"Declination window [{dec_min:.1f}°, {dec_max:.1f}°] → {len(items)} candidates", flush=True)

            print("Building astronomical night samples…", flush=True)
            observer, times, dt_hours = _astronight_times(lat, lon, date_iso, step_min=step_min, verbose=True)
            if times is None:
                print("No astronomical night at this site/date.")
                sys.exit(0)

            # NEW: restrict samples to GOOD hours from Clear Outside
            print("Fetching Clear Outside page to get GOOD hours…", flush=True)
            html = fetch_html_for(f"{lat:.4f}", f"{lon:.4f}")  # uses your existing helper
            tz_off = _parse_tz_offset_hours_from_html(html)
            if tz_off is None:
                print("  Could not determine timezone offset from page; keeping full night.", flush=True)
                good_times = times
            else:
                gh_today, gh_next = _good_hours_from_page_for_date(html, date_iso)
                # If there are zero GOOD hours for both days, there is nothing to evaluate
                if not gh_today and not gh_next:
                    print("  No GOOD hours on this date (per page). Nothing to evaluate.", flush=True)
                    sys.exit(0)

                print(f"  GOOD hours (local) for {date_iso}: {sorted(gh_today) or 'none'}", flush=True)
                print(f"  GOOD hours (local) for {date_iso} + 1: {sorted(gh_next) or 'none'}", flush=True)

                times_all = times
                times = _filter_times_to_good_hours(times_all, tz_off, gh_today, gh_next, date_iso)
                if times is None or len(times) == 0:
                    print("  No samples fall inside GOOD hours for this night.", flush=True)
                    sys.exit(0)

                kept = len(times)
                total = len(times_all)
                approx_hours = max(0.0, (kept - 1) * dt_hours)
                print(f"  Using GOOD-hour samples: kept {kept}/{total} (~{approx_hours:.2f} h)", flush=True)

            # evaluate with verbose progress
            picks = _pick_targets_for_night(
                observer, times_kept, dt_hours, items,
                min_alt_deg=min_alt,
                moon_sep_min_deg=moon_sep_min,
                limit=limit,
                include_planets=include_planets,
                verbose=True  # prints a progress bar you added
            )

            if not picks:
                print("No targets passed filters in the sampled night.")
                sys.exit(0)

            print("\nTop targets:")
            print("  Score  MaxAlt  Hrs>=Alt  Best(UTC)  Name")
            for t in picks:
                print(
                    f"  {t['score']:>5.3f}   {t['max_alt_deg']:>5.1f}    {t['hours_above_min']:>6.2f}    {t['best_utc']:>5}     {t['name']}",
                    flush=True)
        except Exception as e:
            print(f"ERROR: {e}", flush=True)
        sys.exit(0)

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
        py = _venv_python()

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
            print(f"[2/5] Creating venv at: {VENV_DIR}")
            subprocess.run([py_sys, "-m", "venv", VENV_DIR], check=False)
            py_venv = _venv_python()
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
        py = _venv_python()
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
    py = _venv_python() or sys.executable  # prefer venv for future astro work
    subprocess.Popen(
        [py, plugin_path, "--run-cycle"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
    )

def run_cycle_and_cache():
    """
    Heavy task: fetch all coords with 5s delay and write progress+results.
    For EACH site:
      - Parse Clear Outside days
      - Build GOOD-hour lists per day (astro-dark only, honoring min consecutive)
      - For EACH "good" day, compute targets strictly inside those GOOD hours
    """
    # -------------------------
    # Resolve coordinates
    # -------------------------
    file_pairs = CONFIG.get("_file_coords", [])
    env_pairs = parse_coords_env(CONFIG.get("CLEAR_SKY_COORDS", ""))
    coord_list = dedupe_pairs(file_pairs + env_pairs)
    if not coord_list:
        coord_list = [(CONFIG.get("CLEAR_SKY_LAT"), CONFIG.get("CLEAR_SKY_LON"))]

    # -------------------------
    # Optional: auto-refresh a minimal catalog (Messier) if stale
    # -------------------------
    USE_ASTRO       = env_bool("CLEAR_SKY_USE_ASTROPLAN",   CONFIG.get("CLEAR_SKY_USE_ASTROPLAN",   "0"))
    AUTO_CATALOG    = env_bool("CLEAR_SKY_TARGETS_AUTOFETCH", CONFIG.get("CLEAR_SKY_TARGETS_AUTOFETCH","0"))
    try:
        CACHE_DAYS = int(CONFIG.get("CLEAR_SKY_TARGETS_CACHE_DAYS", "30"))
    except Exception:
        CACHE_DAYS = 30

    if USE_ASTRO and AUTO_CATALOG and astro_engine_detected():
        try:
            if catalog_is_stale(CACHE_DAYS):
                # Run inline (worker already prefers venv python)
                try:
                    max_mag_val = float(CONFIG.get("CLEAR_SKY_MAX_MAG", "").strip())
                except Exception:
                    max_mag_val = None
                write_json(PROGRESS_PATH, {"state": "running", "current": 0, "total": 1, "note": "Refreshing targets catalog..."})
                payload = _fetch_messier_catalog_via_astroquery(max_mag_val)
                catalog_save(payload)
        except Exception as e:
            # Non-fatal
            debug(f"Catalog refresh skipped: {e}")

    # -------------------------
    # Inputs / knobs
    # -------------------------
    try:
        MIN_CONSEC = int(CONFIG.get("CLEAR_SKY_MIN_CONSEC_GOOD_HOURS", "1"))
        MIN_CONSEC = 1 if MIN_CONSEC < 1 else (24 if MIN_CONSEC > 24 else MIN_CONSEC)
    except Exception:
        MIN_CONSEC = 1

    SHOW_NOTIFICATIONS = env_bool("CLEAR_SKY_SHOW_NOTIFICATIONS", CONFIG.get("CLEAR_SKY_SHOW_NOTIFICATIONS", "1"))
    NOTIFY_EVERY_RUN   = env_bool("CLEAR_SKY_NOTIFY_EVERY_RUN",   CONFIG.get("CLEAR_SKY_NOTIFY_EVERY_RUN",   "1"))

    # Target-eval knobs
    try:    STEP_MIN = int(CONFIG.get("CLEAR_SKY_TARGETS_STEP_MIN", "30") or "30")
    except: STEP_MIN = 30
    try:    MIN_ALT  = float(CONFIG.get("CLEAR_SKY_MIN_ALT_DEG", "25"))
    except: MIN_ALT  = 25.0
    try:    MOON_SEP = float(CONFIG.get("CLEAR_SKY_MOON_SEP_MIN_DEG", "30"))
    except: MOON_SEP = 30.0
    try:    LIMIT    = int(CONFIG.get("CLEAR_SKY_LIMIT_TARGETS", "8") or "8")
    except: LIMIT    = 8
    INCLUDE_PLANETS = env_bool("CLEAR_SKY_INCLUDE_PLANETS", CONFIG.get("CLEAR_SKY_INCLUDE_PLANETS", "1"))
    try:    MAX_NIGHTS = int(CONFIG.get("CLEAR_SKY_TARGETS_MAX_NIGHTS", "5") or "5")
    except: MAX_NIGHTS = 5

    total = len(coord_list)
    results = []
    lock_write(os.getpid())

    # Small helper: site-local "today" given parsed UTC offset
    def _local_today_date(utc_off_hours: float | None) -> datetime.date:
        from datetime import datetime as _dt, timezone as _tz, timedelta as _td
        if utc_off_hours is None:
            return _dt.now().date()
        return (_dt.now(_tz.utc) + _td(hours=float(utc_off_hours))).date()

    for idx, (lat, lon, label) in enumerate(coord_list, start=1):
        # Progress before fetch
        write_json(PROGRESS_PATH, {
            "state": "running", "current": idx - 1, "total": total,
            "note": f"Fetching {lat},{lon}"
        })

        try:
            # -------------------------
            # Fetch & parse Clear Outside page
            # -------------------------
            html   = fetch_html_for(lat, lon)
            parsed = parse_location_name(html) or f"{lat},{lon}"
            name   = (label or parsed)

            # Parse timezone offset (float hours). Accepts 'UTC+5:30', 'UTC-4', etc.
            utc_off = _utc_offset_from_page(html)

            days      = parse_days(html)
            analyzed  = analyze(days)  # list of tuples: (day_dict, good_hours_in_astro_order)

            # Build map: label -> GOOD hours (astro window ordering)
            label_to_good = {d["label"]: good for (d, good) in analyzed}

            # Days that pass the "min consecutive good hours" rule
            days_with_good = []
            for (d, good_sorted) in analyzed:
                if not good_sorted:
                    continue
                if meets_min_consecutive(good_sorted, d["astro_start"], d["astro_end"], MIN_CONSEC):
                    days_with_good.append({
                        "label": d["label"],
                        "astro_start": d["astro_start"],
                        "astro_end": d["astro_end"],
                        "good": good_sorted
                    })

            # Tonight's quick-good list (for menu summary; unchanged)
            tonight_good = next((good for (d, good) in analyzed if d["id"] == "day_0"), [])

            # -------------------------
            # Targets-by-day: ONLY for the GOOD hours Clear Outside shows
            # -------------------------
            targets_by_day = []
            if USE_ASTRO and days_with_good:
                # Load catalog once (per site) + declination prefilter
                cat = catalog_load() or {}
                items_all = cat.get("items", []) or []

                # quick dec-window prefilter
                dec_min, dec_max = _dec_window_for_site(float(lat), MIN_ALT)
                items = [it for it in items_all
                         if it.get("dec_deg") is None or (dec_min <= float(it["dec_deg"]) <= dec_max)]

                # Map page labels to indices (day_0, day_1, …)
                label_order = []
                for i, (d, _) in enumerate(analyzed):
                    label_order.append((d["label"], i))
                label_to_index = dict(label_order)

                # Sort good days in page order (chronological)
                good_days_sorted = sorted(
                    ((d["label"], label_to_index.get(d["label"], 9999)) for d in days_with_good),
                    key=lambda x: x[1]
                )

                local_today = _local_today_date(utc_off)
                solved = 0

                for lbl, idx_in_page in good_days_sorted:
                    if idx_in_page is None or idx_in_page == 9999:
                        continue
                    if solved >= max(1, int(MAX_NIGHTS)):
                        break

                    # Local date for this label (site-local)
                    target_local_date = local_today + datetime.timedelta(days=int(idx_in_page))

                    # GOOD hour sets for the label and the next label (night can cross midnight)
                    gh0 = set(label_to_good.get(lbl, []) or [])
                    lbl_next = label_order[idx_in_page + 1][0] if (idx_in_page + 1) < len(label_order) else None
                    gh1 = set(label_to_good.get(lbl_next, []) or [])

                    # Build the UTC date token for astronomical night solver around this local night
                    # _astronight_times expects a UTC-based date: use local-midnight shifted by -offset
                    if utc_off is not None:
                        from datetime import datetime as _dt, timezone as _tz, timedelta as _td
                        utc_base_midnight = _dt(target_local_date.year, target_local_date.month, target_local_date.day,
                                                0, 0, tzinfo=_tz.utc) - _td(hours=float(utc_off))
                        date_iso_for_times = utc_base_midnight.date().isoformat()
                    else:
                        # Fallback: use system "today" UTC date (filtering will still ensure hours match)
                        date_iso_for_times = datetime.date.today().isoformat()

                    # Compute the astronomical night samples for that date
                    print(f"  [targets] {name}: preparing samples for {lbl}…", flush=True)
                    observer, times, dt_hours = _astronight_times(float(lat), float(lon),
                                                                  date_iso_for_times, step_min=STEP_MIN, verbose=False)
                    if times is None or len(times) == 0:
                        print(f"  [targets] {name}: no astronomical night for {lbl}; skipping.", flush=True)
                        continue

                    # Keep only samples inside GOOD hours for this label/night.
                    # IMPORTANT: the filter's 'date_iso' is the **local date** anchor for choosing gh0 vs gh1.
                    if utc_off is not None:
                        times_kept = _filter_times_to_good_hours(times, utc_off, gh0, gh1, target_local_date.isoformat())
                    else:
                        times_kept = times

                    if not times_kept or len(times_kept) == 0:
                        print(f"  [targets] {name}: GOOD overlap empty for {lbl}; skipping.", flush=True)
                        continue

                    print(f"  [targets] {name}: {lbl} GOOD overlap kept {len(times_kept)}/{len(times)} samples.", flush=True)

                    # Evaluate targets strictly within the kept samples
                    picks = _pick_targets_for_night(
                        observer, times_kept, dt_hours, items,
                        min_alt_deg=MIN_ALT,
                        moon_sep_min_deg=MOON_SEP,
                        limit=LIMIT,
                        include_planets=INCLUDE_PLANETS,
                        verbose=True
                    )

                    # Compact summary for renderer
                    night_entry = {
                        "label": lbl,
                        "date_utc": date_iso_for_times,
                        "step_min": STEP_MIN,
                        "samples": int(len(times_kept)),
                        "filters": {
                            "min_alt_deg": MIN_ALT,
                            "moon_sep_min_deg": MOON_SEP,
                            "include_planets": INCLUDE_PLANETS,
                        },
                        "top": [{
                            "name":             t["name"],
                            "score":            round(float(t["score"]), 3),
                            "max_alt_deg":      round(float(t["max_alt_deg"]), 1),
                            "hours_above_min":  round(float(t["hours_above_min"]), 2),
                            "best_utc":         t.get("best_utc"),
                        } for t in (picks or [])]
                    }
                    targets_by_day.append(night_entry)
                    solved += 1

            # -------------------------
            # Append site results
            # -------------------------
            results.append({
                "lat": lat, "lon": lon, "name": name, "tz": None,
                "days_with_good": days_with_good, "tonight_good": tonight_good, "err": None,
                "utc_offset": utc_off,
                "good_map": label_to_good,
                "targets": None,                 # legacy single-night slot (unused by new renderer)
                "targets_by_day": targets_by_day # NEW: per-good-day target lists
            })

        except Exception as e:
            results.append({
                "lat": lat, "lon": lon, "name": f"{lat},{lon}", "tz": None,
                "days_with_good": [], "tonight_good": [], "err": str(e)
            })

        # Progress after this fetch
        write_json(PROGRESS_PATH, {
            "state": "running", "current": idx, "total": total,
            "note": f"Fetched {lat},{lon}"
        })

        # Be gentle to Clear Outside
        if idx < total:
            time.sleep(5)

    # -------------------------
    # Cache results
    # -------------------------
    payload = {"date": datetime.date.today().isoformat(), "results": results}
    write_json(RESULTS_PATH, payload)

    # -------------------------
    # Optional notifications
    # -------------------------
    if SHOW_NOTIFICATIONS:
        lines = []
        for r in results:
            if not r["days_with_good"]:
                continue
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

    # -------------------------
    # Mark done
    # -------------------------
    write_json(PROGRESS_PATH, {"state": "done"})
    lock_clear()


# =========
# UI helpers
# =========
def _ascii_progress(i, n, start_ts, *, width=30, prefix=""):
    """Print a simple ASCII progress bar with ETA."""
    import time
    i = max(0, min(i, n))
    frac = (i / n) if n else 1.0
    fill = int(width * frac)
    bar = "#" * fill + "-" * (width - fill)
    elapsed = time.time() - start_ts
    rate = (i / elapsed) if elapsed > 0 else 0.0
    eta = ((n - i) / rate) if rate > 0 else 0.0
    print(f"{prefix}[{bar}] {i}/{n}  elapsed {elapsed:.1f}s  eta {eta:.1f}s", flush=True)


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

    for idx, r in enumerate(results):
        print(r['name'])
        if r.get("err"):
            print(f"Error: {r['err']} | color=red")

        if r.get("days_with_good"):
            for d in r["days_with_good"]:
                astro = f"{d['astro_start']} - {d['astro_end']}" if d['astro_start'] else "n/a"
                hours = "none" if not d["good"] else ", ".join(f"{h:02d}" for h in d["good"])
                print(f"--{d['label']} → {hours} | color=green")

                # Targets (prefer per-day mapping if you add one later; otherwise use 'top')
                tgt = r.get("targets") or {}
                picks = None
                if "by_label" in tgt:
                    night = tgt["by_label"].get(d["label"])
                    if night and night.get("top"):
                        picks = night["top"]
                if not picks:
                    picks = tgt.get("top")

                if picks:
                    print(f"--Targets for {d['label']}:")
                    for t in picks[:8]:
                        hhmm = (t.get("best_local") or t.get("best_utc") or "—")
                        print(f"--  {hhmm}  alt≤{t['max_alt_deg']:.1f}°  {t['hours_above_min']:.2f}h  {t['name']}")
        else:
            print("No days with good conditions found.")

        if idx < len(results) - 1:
            print("———")

    print("---")
    print(f"DATA UPDATED ON: {get_last_update()}")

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
