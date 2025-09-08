#===============#
#   Constants   #
#===============#
import os
import datetime

ENV_SNAPSHOT = dict(os.environ)

PLUGIN_DATA_PATH = ENV_SNAPSHOT.get("SWIFTBAR_PLUGINS_PATH", '/Volumes/EXTERNALHD/SwiftBarPlugins') + '/ClearSkyAlerter'
LOG_FILE = os.path.join(PLUGIN_DATA_PATH, "clear_sky_alerter.log")
STATE_FILE = os.path.join(PLUGIN_DATA_PATH, "clear_sky_state.json")
SETTINGS_FILE = os.path.join(PLUGIN_DATA_PATH, "clear_sky_settings.json")

FLAG_TODAY = lambda: os.path.join(PLUGIN_DATA_PATH, f"notified_{datetime.date.today().isoformat()}.flag")

FORECAST_RESULTS_PATH = os.path.join(PLUGIN_DATA_PATH, "forecast_results.json")
LOCK_PATH = os.path.join(PLUGIN_DATA_PATH, "refresh.lock")
PROGRESS_PATH   = os.path.join(PLUGIN_DATA_PATH, "progress.json")
RESULTS_PATH    = os.path.join(PLUGIN_DATA_PATH, "last_results.json")

CATALOG_STATE_PATH = os.path.join(PLUGIN_DATA_PATH, "catalog_state.json")

INSTALL_STATE_PATH = os.path.join(PLUGIN_DATA_PATH, "install_state.json")
INSTALL_LOG_PATH = os.path.join(PLUGIN_DATA_PATH, "install.log")
VENV_DIR = os.path.join(PLUGIN_DATA_PATH, "venv")

CS_STATE = "cs_state"
CS_STATE_MESSAGE = "cs_state_message"
CS_ERROR = "cs_error"
CS_SETTINGS_MODIFIED = "cs_settings_modified"
CS_RESET = "cs_reset"

CS_DEFAULT_COLOR = "color=teal"
CS_LOADING_COLOR = "color=green"
CS_ERROR_COLOR = "color=red"

CS_DEFAULT_PREFIX = "🪐 Clear Sky Alerter"
CS_LOADING_PREFIX = "🪐 CSA"

COORDINATES = "COORDINATES"

LOADING = "Loading"
LOADING_ERROR = "Loading Error"
SETTINGS_ERROR = "Settings File Error"
LOADING_FORECAST = "Loading Forecast"

LOADED = "Loaded"

CS_STATES = [LOADING, LOADED, LOADING_ERROR, SETTINGS_ERROR]
CS_LOADING_STATES = [LOADING, LOADING_FORECAST]
CS_LOADED_STATES = [LOADED]
CS_ERROR_STATES = [LOADING_ERROR, SETTINGS_ERROR]

CLEAR_SKY_SETTINGS = "CLEAR_SKY_SETTINGS"
CLEAR_SKY_COORDINATES = "CLEAR_SKY_COORDINATES"
CLEAR_SKY_REFRESH_INTERVAL_HRS = "CLEAR_SKY_REFRESH_INTERVAL_HRS"
CLEAR_SKY_ALLOW_OK_HOURS = "CLEAR_SKY_ALLOW_OK_HOURS"

GOOD = "good"
OK = "ok"

DEFAULTS = {
    # === Technical Defaults ===
    "CLEAR_SKY_MANAGED_VENV": "1",
    "CLEAR_SKY_VENV_DIR": "",
    "CLEAR_SKY_SETTINGS_FILE": "clear_sky_settings.json",
    # === Base Defaults ===
    CLEAR_SKY_ALLOW_OK_HOURS: "1",
    CLEAR_SKY_REFRESH_INTERVAL_HRS: "12",
    "CLEAR_SKY_SHOW_NOTIFICATIONS": "1",
    "CLEAR_SKY_NOTIFY_EVERY_RUN": "1",
    "CLEAR_SKY_VERBOSE_DEBUG": "1",  # TODO: Set this to 0 before shipping.
    "CLEAR_SKY_MIN_CONSECUTIVE_HOURS": "1",
    # === Astro targets ===
    "CLEAR_SKY_USE_ASTROPLAN": "0",  # master flag to use target finder
    "CLEAR_SKY_TARGETS_AUTO_FETCH": "0",  # auto-build catalog
    "CLEAR_SKY_MOON_SEP_MIN_DEG": "30",  # min Moon separation
    "CLEAR_SKY_MAX_MAG": "9.0",  # optional magnitude cut
    "CLEAR_SKY_LIMIT_TARGETS": "8",  # max targets per night/location
    "CLEAR_SKY_INCLUDE_PLANETS": "1",  # include bright planets
    "CLEAR_SKY_TARGETS_CACHE_DAYS": "30",  # recache frequency
    "CLEAR_SKY_CATALOGS": "messier,ngc,ic",  # catalogs to include
    "CLEAR_SKY_MIN_ALT_DEG": "25",  # adjust to taste
    "CLEAR_SKY_PREFILTER_BY_ALT": "1",  # 1=on, 0=off
    "CLEAR_SKY_TARGETS_MAX_NIGHTS": "7",
    "CLEAR_SKY_12MO_PREFILTER": "1",
    "CLEAR_SKY_12MO_SAMPLES": "36",
    "CLEAR_SKY_12MO_MAX_SITES": "5",
    "CLEAR_SKY_TARGETS_ON_REFRESH": "1",
    "CLEAR_SKY_TARGETS_STEP_MIN": "30",
}