import os
import time
from plistlib import InvalidFileException

from ClearSkyAlerter.constants import SETTINGS_FILE, CLEAR_SKY_SETTINGS, CLEAR_SKY_COORDINATES, STATE_FILE, CS_SETTINGS_MODIFIED
from ClearSkyAlerter.src.logger import logger
from ClearSkyAlerter.src.read_write import read_json, write_json
from ClearSkyAlerter.src.utils import date_file_modified


def parse_settings_file(file_path):
    """
        Parse settings file for default overrides and location coordinates.
    """
    settings = {}; coordinates = []
    try:
        if not os.path.exists(file_path):
            raise InvalidFileException(f"Missing settings file. {file_path}")
        settings_file = read_json(file_path)
        settings = settings_file.get(CLEAR_SKY_SETTINGS, {})
        coordinates = settings_file.get(CLEAR_SKY_COORDINATES, [])
        if len(coordinates) < 1:
            raise InvalidFileException(f"Settings file requires coordinates. {file_path}")
    except Exception as error:
        logger.error(f"ParseSettingsFile: {error}")
    finally:
        return settings, coordinates

def update_settings_modified_date():
    """
        Update the 'config_modified' key in the state file, preserving other keys.
    """
    try:
        data = read_json(STATE_FILE)
        if not isinstance(data, dict):
            return
        modified_timestamp = date_file_modified(SETTINGS_FILE)
        data[CS_SETTINGS_MODIFIED] = modified_timestamp
        write_json(STATE_FILE, data)
    except Exception:
        pass