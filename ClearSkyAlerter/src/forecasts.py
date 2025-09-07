import datetime, os
import subprocess
import sys
import time
from datetime import timedelta

from ClearSkyAlerter.constants import FORECAST_RESULTS_PATH, LOCK_PATH, LOADING, PROGRESS_PATH, RESULTS_PATH, \
    COORDINATES, LOADING_ERROR, LOADING_FORECAST, LOADED
from ClearSkyAlerter.src.clear_outside_parser import fetch_html_for, parse_location_name, _utc_offset_from_page, \
    parse_days, analyze
from ClearSkyAlerter.src.environment import _venv_python
from ClearSkyAlerter.src.logger import logger
from ClearSkyAlerter.src.notification import send_notification, notify_once_today
from ClearSkyAlerter.src.read_write import read_json, write_json
from ClearSkyAlerter.src.state import update_state
from ClearSkyAlerter.src.utils import env_bool, format_latlon, meets_min_consecutive


def lock_write(pid):
    write_json(LOCK_PATH, {"pid": pid, "started": datetime.datetime.now().isoformat()})

def lock_read():
    return read_json(LOCK_PATH)

def lock_clear():
        try: os.remove(LOCK_PATH)
        except Exception: pass

def is_proc_alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except Exception:
        return False

def load_forecasts():
    # load forecasts
    data = read_json(FORECAST_RESULTS_PATH)
    if data and data.get("date") == datetime.date.today().isoformat():
        # return render_from_results(data)
        return
    # Start background worker (only once/day heavy task)
    # Guard with lock so we don't double-start
    lock = lock_read()
    pid = lock.get("pid")
    if not (pid and is_proc_alive(pid)):
        update_state(LOADING, "Starting daily refresh…")
        spawn_forecast_worker()
    return

def have_recent_forecast(refresh_interval):
    data = read_json(FORECAST_RESULTS_PATH)
    if not data or "date" not in data:
        return False
    try:
        last_update = datetime.datetime.fromisoformat(data["date"])
    except ValueError:
        return False
    time_now = datetime.datetime.now()
    age_of_data = time_now - last_update
    return age_of_data <= timedelta(hours=refresh_interval)


def spawn_forecast_worker(plugin_path):
    lock = lock_read()
    pid = lock.get("pid")
    if not (pid and is_proc_alive(pid)):
        update_state(LOADING_FORECAST, "Loading Forecast…")
        py = _venv_python() or sys.executable
        subprocess.Popen(
            [py, plugin_path, "--forecast-run-cycle"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
        )

def main_worker(config):
    # Only one worker at a time
    lock = lock_read()
    pid = lock.get("pid")
    if pid and is_proc_alive(pid):
        return True
    # Run the heavy cycle
    lock_write(os.getpid())
    try:
        run_cycle_and_cache(config)
        return True
    except Exception as error:
        logger.error(f"ForcastMainWorker: {error}")
        return False
    finally:
        lock_clear()

def run_cycle_and_cache(config):
    """
    Heavy task: Fetch ClearOutside.com's forecasts and parse for data.
    """
    coord_list = config.get(COORDINATES)
    if not coord_list:
        logger.error("ForecastLoader: No coordinates found.")
        update_state(LOADING_ERROR)

    # -------------------------
    # Optional: auto-refresh a minimal catalog (Messier) if stale
    # -------------------------
    # USE_ASTRO       = env_bool("CLEAR_SKY_USE_ASTROPLAN",   config.get("CLEAR_SKY_USE_ASTROPLAN",   "0"))
    # AUTO_CATALOG    = env_bool("CLEAR_SKY_TARGETS_AUTOFETCH", config.get("CLEAR_SKY_TARGETS_AUTOFETCH","0"))
    # try:
    #     CACHE_DAYS = int(config.get("CLEAR_SKY_TARGETS_CACHE_DAYS", "30"))
    # except Exception:
    #     CACHE_DAYS = 30

    # if USE_ASTRO and AUTO_CATALOG and astro_engine_detected():
    #     try:
    #         if catalog_is_stale(CACHE_DAYS):
    #             # Run inline (worker already prefers venv python)
    #             try:
    #                 max_mag_val = float(CONFIG.get("CLEAR_SKY_MAX_MAG", "").strip())
    #             except Exception:
    #                 max_mag_val = None
    #             write_json(PROGRESS_PATH, {"state": "running", "current": 0, "total": 1, "note": "Refreshing targets catalog..."})
    #             payload = _fetch_messier_catalog_via_astroquery(max_mag_val)
    #             catalog_save(payload)
    #     except Exception as e:
    #         # Non-fatal
    #         debug(f"Catalog refresh skipped: {e}")

    # -------------------------
    # Inputs / knobs
    # -------------------------
    try:
        MIN_CONSEC = int(config.get("CLEAR_SKY_MIN_CONSECUTIVE_HOURS", "1"))
        MIN_CONSEC = 1 if MIN_CONSEC < 1 else (24 if MIN_CONSEC > 24 else MIN_CONSEC)
    except Exception:
        MIN_CONSEC = 1

    SHOW_NOTIFICATIONS = env_bool("CLEAR_SKY_SHOW_NOTIFICATIONS", config.get("CLEAR_SKY_SHOW_NOTIFICATIONS", "1"))
    NOTIFY_EVERY_RUN   = env_bool("CLEAR_SKY_NOTIFY_EVERY_RUN",   config.get("CLEAR_SKY_NOTIFY_EVERY_RUN",   "1"))

    # Target-eval knobs
    # try:    STEP_MIN = int(config.get("CLEAR_SKY_TARGETS_STEP_MIN", "30") or "30")
    # except: STEP_MIN = 30
    # try:    MIN_ALT  = float(config.get("CLEAR_SKY_MIN_ALT_DEG", "25"))
    # except: MIN_ALT  = 25.0
    # try:    MOON_SEP = float(config.get("CLEAR_SKY_MOON_SEP_MIN_DEG", "30"))
    # except: MOON_SEP = 30.0
    # try:    LIMIT    = int(config.get("CLEAR_SKY_LIMIT_TARGETS", "8") or "8")
    # except: LIMIT    = 8
    # INCLUDE_PLANETS = env_bool("CLEAR_SKY_INCLUDE_PLANETS", config.get("CLEAR_SKY_INCLUDE_PLANETS", "1"))
    # try:    MAX_NIGHTS = int(config.get("CLEAR_SKY_TARGETS_MAX_NIGHTS", "5") or "5")
    # except: MAX_NIGHTS = 5

    total = len(coord_list)
    results = []
    lock_write(os.getpid())

    # # Small helper: site-local "today" given parsed UTC offset
    # def _local_today_date(utc_off_hours: float | None) -> datetime.date:
    #     from datetime import datetime as _dt, timezone as _tz, timedelta as _td
    #     if utc_off_hours is None:
    #         return _dt.now().date()
    #     return (_dt.now(_tz.utc) + _td(hours=float(utc_off_hours))).date()

    for idx, coord in enumerate(coord_list, start=1):
        lat, lon = format_latlon(coord.get("lat"), coord.get("lon"))
        label = coord.get("label")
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
            analyzed  = analyze(days, config)  # list of tuples: (day_dict, good_hours_in_astro_order)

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

            # # -------------------------
            # # Targets-by-day: ONLY for the GOOD hours Clear Outside shows
            # # -------------------------
            # targets_by_day = []
            # if USE_ASTRO and days_with_good:
            #     # Load catalog once (per site) + declination prefilter
            #     cat = catalog_load() or {}
            #     items_all = cat.get("items", []) or []
            #
            #     # quick dec-window prefilter
            #     dec_min, dec_max = _dec_window_for_site(float(lat), MIN_ALT)
            #     items = [it for it in items_all
            #              if it.get("dec_deg") is None or (dec_min <= float(it["dec_deg"]) <= dec_max)]
            #
            #     # Map page labels to indices (day_0, day_1, …)
            #     label_order = []
            #     for i, (d, _) in enumerate(analyzed):
            #         label_order.append((d["label"], i))
            #     label_to_index = dict(label_order)
            #
            #     # Sort good days in page order (chronological)
            #     good_days_sorted = sorted(
            #         ((d["label"], label_to_index.get(d["label"], 9999)) for d in days_with_good),
            #         key=lambda x: x[1]
            #     )
            #
            #     local_today = _local_today_date(utc_off)
            #     solved = 0
            #
            #     for lbl, idx_in_page in good_days_sorted:
            #         if idx_in_page is None or idx_in_page == 9999:
            #             continue
            #         if solved >= max(1, int(MAX_NIGHTS)):
            #             break
            #
            #         # Local date for this label (site-local)
            #         target_local_date = local_today + datetime.timedelta(days=int(idx_in_page))
            #
            #         # GOOD hour sets for the label and the next label (night can cross midnight)
            #         gh0 = set(label_to_good.get(lbl, []) or [])
            #         lbl_next = label_order[idx_in_page + 1][0] if (idx_in_page + 1) < len(label_order) else None
            #         gh1 = set(label_to_good.get(lbl_next, []) or [])
            #
            #         # Build the UTC date token for astronomical night solver around this local night
            #         # _astronight_times expects a UTC-based date: use local-midnight shifted by -offset
            #         if utc_off is not None:
            #             from datetime import datetime as _dt, timezone as _tz, timedelta as _td
            #             utc_base_midnight = _dt(target_local_date.year, target_local_date.month, target_local_date.day,
            #                                     0, 0, tzinfo=_tz.utc) - _td(hours=float(utc_off))
            #             date_iso_for_times = utc_base_midnight.date().isoformat()
            #         else:
            #             # Fallback: use system "today" UTC date (filtering will still ensure hours match)
            #             date_iso_for_times = datetime.date.today().isoformat()
            #
            #         # Compute the astronomical night samples for that date
            #         print(f"  [targets] {name}: preparing samples for {lbl}…", flush=True)
            #         observer, times, dt_hours = _astronight_times(float(lat), float(lon),
            #                                                       date_iso_for_times, step_min=STEP_MIN, verbose=False)
            #         if times is None or len(times) == 0:
            #             print(f"  [targets] {name}: no astronomical night for {lbl}; skipping.", flush=True)
            #             continue
            #
            #         # Keep only samples inside GOOD hours for this label/night.
            #         # IMPORTANT: the filter's 'date_iso' is the **local date** anchor for choosing gh0 vs gh1.
            #         if utc_off is not None:
            #             times_kept = _filter_times_to_good_hours(times, utc_off, gh0, gh1, target_local_date.isoformat())
            #         else:
            #             times_kept = times
            #
            #         if not times_kept or len(times_kept) == 0:
            #             print(f"  [targets] {name}: GOOD overlap empty for {lbl}; skipping.", flush=True)
            #             continue
            #
            #         print(f"  [targets] {name}: {lbl} GOOD overlap kept {len(times_kept)}/{len(times)} samples.", flush=True)
            #
            #         # Evaluate targets strictly within the kept samples
            #         picks = _pick_targets_for_night(
            #             observer, times_kept, dt_hours, items,
            #             min_alt_deg=MIN_ALT,
            #             moon_sep_min_deg=MOON_SEP,
            #             limit=LIMIT,
            #             include_planets=INCLUDE_PLANETS,
            #             verbose=True
            #         )
            #
            #         # Compact summary for renderer
            #         night_entry = {
            #             "label": lbl,
            #             "date_utc": date_iso_for_times,
            #             "step_min": STEP_MIN,
            #             "samples": int(len(times_kept)),
            #             "filters": {
            #                 "min_alt_deg": MIN_ALT,
            #                 "moon_sep_min_deg": MOON_SEP,
            #                 "include_planets": INCLUDE_PLANETS,
            #             },
            #             "top": [{
            #                 "name":             t["name"],
            #                 "score":            round(float(t["score"]), 3),
            #                 "max_alt_deg":      round(float(t["max_alt_deg"]), 1),
            #                 "hours_above_min":  round(float(t["hours_above_min"]), 2),
            #                 "best_utc":         t.get("best_utc"),
            #             } for t in (picks or [])]
            #         }
            #         targets_by_day.append(night_entry)
            #         solved += 1

            # -------------------------
            # Append site results
            # -------------------------
            results.append({
                "lat": lat, "lon": lon, "name": name, "tz": None,
                "days_with_good": days_with_good, "tonight_good": tonight_good, "err": None,
                "utc_offset": utc_off,
                "good_map": label_to_good,
                # "targets": None,                 # legacy single-night slot (unused by new renderer)
                # "targets_by_day": targets_by_day # NEW: per-good-day target lists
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
    payload = {"date": datetime.datetime.now().isoformat(), "results": results}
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
                send_notification(title, msg, config)
            else:
                notify_once_today(title, msg)

    # -------------------------
    # Mark done
    # -------------------------
    write_json(PROGRESS_PATH, {"state": "done"})
    lock_clear()
    update_state(LOADED)

def clear_forecast_data():
    write_json(PROGRESS_PATH, {})
    write_json(RESULTS_PATH, {})