#!/usr/bin/env python3
# <xbar.title>ClearSky Alerter (Multi-Location)</xbar.title>
# <xbar.version>v1.0</xbar.version>
# <xbar.author>Joey Iglesias</xbar.author>
# <xbar.desc>A clearoutside.com parser and alerter for various locations.</xbar.desc>
# <xbar.dependencies>python3</xbar.dependencies>
# <xbar.abouturl>https://clearoutside.com/</xbar.abouturl>
import sys

from ClearSkyAlerter.constants import *
from ClearSkyAlerter.src.forecasts import have_recent_forecast, spawn_forecast_worker, clear_forecast_data
from ClearSkyAlerter.src.handlers import cli_handler
from ClearSkyAlerter.src.logger import logger
from ClearSkyAlerter.src.read_write import read_json, write_json
from ClearSkyAlerter.src.settings import parse_settings_file
from ClearSkyAlerter.src.state import update_state
from ClearSkyAlerter.src.utils import date_file_modified, read_install_state, status_color, get_last_update


# ===================== #
#   HELPER FUNCTIONS    #
# ===================== #

def load_config():
    """
        Load config from file and defaults.
    """
    config = dict(DEFAULTS)
    resolved_settings = resolve_path_relative_to_plugin(SETTINGS_FILE, DEFAULTS["CLEAR_SKY_SETTINGS_FILE"])
    config["_settings_file_resolved"] = resolved_settings
    if get_state() == SETTINGS_ERROR:
        return config
    settings, coordinates = parse_settings_file(SETTINGS_FILE)
    if not settings or not coordinates:
        update_state(SETTINGS_ERROR)
    try:
        config.update(settings)
        config[COORDINATES] = coordinates
    except Exception as error:
        logger.error(f"LoadConfig: {error}")
    return config


def get_state() -> str | None:
    try:
        data = read_json(STATE_FILE)
        if not isinstance(data, dict):
            data = {}
        return data.get(CS_STATE)
    except Exception:
        return None

def get_state_message() -> str | None:
    try:
        data = read_json(STATE_FILE)
        if not isinstance(data, dict):
            data = {}
        return data.get(CS_STATE_MESSAGE)
    except Exception:
        return None

def check_state():
    if have_settings_changed() or is_resetting():
        clear_forecast_data()
        spawn_forecast_worker(get_plugin_path())
        return
    state = get_state()
    match state:
        case state if state in CS_LOADED_STATES:
            data = read_json(RESULTS_PATH)
            if data:
                render_from_results(data)
                if not have_recent_forecast(CONFIG.get("CLEAR_SKY_REFRESH_INTERVAL_HRS")):
                    spawn_forecast_worker(get_plugin_path())
            else:
                print(f"{CS_LOADING_PREFIX}: Missing or Invalid Data. | {CS_ERROR_COLOR}")
            print("---")
            render_admin_section()
            sys.exit(0)
        case state if state in CS_ERROR_STATES:
            print(f"{CS_DEFAULT_PREFIX}: {state} | {CS_ERROR_COLOR}")
            print("---")
            render_admin_section()
            sys.exit(0)
        case state if state in CS_LOADING_STATES:
            print(f"{CS_LOADING_PREFIX}: {get_state_message()}... | {CS_LOADING_COLOR}")
            print("---")
            render_admin_section()
            sys.exit(0)
        case _:
            print(f"{CS_LOADING_PREFIX}: Invalid State. Reinstall| {CS_ERROR_COLOR}")
            print("---")
            render_admin_section()
            sys.exit(0)


def have_settings_changed():
    file_date = date_file_modified(SETTINGS_FILE)
    state_record = read_json(STATE_FILE).get(CS_SETTINGS_MODIFIED)
    return file_date != state_record


def is_resetting():
    data = read_json(STATE_FILE)
    if data.get(CS_RESET):
        data.pop(CS_RESET, None)
        write_json(STATE_FILE, data)
        return True
    return False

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

def render_admin_section():
    """
        Prints the shared admin block
    """
    plugin_path = os.path.realpath(__file__)
    # Astronomy engine status + actions
    install_state = read_install_state() or {}
    engine_state_status = install_state.get("status", "unknown")
    engine_state_message = install_state.get("msg", "not installed")

    print(f"Astronomy Engine: {engine_state_message} | color={status_color(engine_state_status)}")
    print(f"Install or Repair Astronomy Engine | bash=/usr/bin/env param1=python3 param2={plugin_path} param3=--install-deps terminal=true refresh=true")
    print(f"Reset Engine | bash=/usr/bin/env param1=python3 param2={plugin_path} param3=--reset-engine terminal=true refresh=true")
    print("---")
    # Settings helpers
    print(f"Open Settings File | bash=/usr/bin/env param1=python3 param2={plugin_path} param3=--open-settings terminal=false refresh=true")
    print(f"Clear Cached Data | bash=/usr/bin/env param1=python3 param2={plugin_path} param3=--clear-data terminal=false refresh=true")



    print(f"Show Install Log | bash=/usr/bin/open param1={INSTALL_LOG_PATH} terminal=false")

    data = read_json(STATE_FILE)
    if data.get(CS_ERROR, None):
        print("---")
        print(f"Error: {data.get(CS_ERROR)} | color=red")
        print(f"Clear Error | bash=/usr/bin/env param1=python3 param2={plugin_path} param3=--clear-error terminal=false refresh=true")

    # # Feature toggle (if present in your config/env)
    # use_astro = env_bool("CLEAR_SKY_USE_ASTROPLAN", CONFIG.get("CLEAR_SKY_USE_ASTROPLAN", "0"))
    # print(f"Astro targets (feature): {'ON' if use_astro else 'OFF'} | color={'green' if use_astro else '#AAAAAA'}")

    # # Catalog status + actions
    # cstate = _catalog_state()
    # c_status = cstate.get("status", "idle")
    # c_msg = cstate.get("msg", "idle")
    # print(f"Catalog build: {c_msg} | color={_status_color(c_status)}")
    #
    # info = catalog_info()  # your helper
    # if info.get("exists"):
    #     data = catalog_load() or {}
    #     meta = data.get("meta", {})
    #     per = meta.get("per_catalog", {})
    #     cnts = f"M:{per.get('messier', 0)}  N:{per.get('ngc', 0)}  I:{per.get('ic', 0)}"
    #     print(f"Targets catalog: {info.get('count', 0)} items ({cnts}) | color=green")
    #     print(f"Open targets file | bash=/usr/bin/open param1={CATALOG_PATH} terminal=false refresh=false")
    # else:
    #     print(f"Targets catalog: not found | color=red")
    #
    # print(f"Rebuild targets catalog | bash=/usr/bin/env param1=python3 param2={plugin_path} param3=--refresh-catalog terminal=true refresh=true")
    # print(f"Show Catalog Log | bash=/usr/bin/open param1={CATALOG_LOG_PATH} terminal=false")
    #
    # # Cancel catalog build if running
    # pid = cstate.get("pid")
    # if pid and is_proc_alive(pid) and c_status == "running":
    #     print(f"Cancel catalog build | bash=/bin/kill param1=-TERM param2={pid} terminal=false refresh=true")

    # # Debug tools
    # print(f"Debug SIMBAD sample | bash=/usr/bin/env param1=python3 param2={plugin_path} param3=--debug-catalog terminal=true refresh=false")
    # print(f"Debug VizieR NGC/IC | bash=/usr/bin/env param1=python3 param2={plugin_path} param3=--debug-vizier-ngcic terminal=true refresh=false")

def get_plugin_path():
    return os.path.realpath(__file__)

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

if __name__ == "__main__":
    CONFIG = load_config()
    if cli_handler(CONFIG):
        sys.exit(0)
    check_state()
    sys.exit(0)
