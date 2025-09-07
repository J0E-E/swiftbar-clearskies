from ClearSkyAlerter.src.read_write import read_json, write_json
from ClearSkyAlerter.src.settings import update_settings_modified_date
from ClearSkyAlerter.constants import *

def update_state(state: str, state_message: str = None) -> None:
    """
    Update the cs_state and cs_state_message keys in the state file, preserving other keys.
    Creates the file if it doesn't exist.
    """
    try:
        data = read_json(STATE_FILE)
        if not isinstance(data, dict):
            # If file contents aren’t a dict, reset to dict
            data = {}
        data[CS_STATE] = state
        if state_message:
            data[CS_STATE_MESSAGE] = state_message
        else:
            data.pop(CS_STATE_MESSAGE, None)
        write_json(STATE_FILE, data)
        update_settings_modified_date()
    except Exception:
        pass

def update_error(error: str | None) -> None:
    """
    Update the cs_error in the state file, preserving other keys.
    Creates the file if it doesn't exist.
    """
    try:
        data = read_json(STATE_FILE)
        if not isinstance(data, dict):
            # If file contents aren’t a dict, reset to dict
            data = {}
        if error:
            data[CS_ERROR] = error
        else:
            data.pop(CS_ERROR, None)
        write_json(STATE_FILE, data)
        update_settings_modified_date()
    except Exception:
        pass

def reset_state():
    try:
        data = read_json(STATE_FILE)
        data[CS_RESET] = True
        write_json(STATE_FILE, data)
        update_settings_modified_date()
    except Exception:
        pass
    finally:
        return True