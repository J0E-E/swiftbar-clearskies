import os
import subprocess
import sys

from ClearSkyAlerter.src.environment import setup_environment, delete_environment
from ClearSkyAlerter.src.forecasts import main_worker
from ClearSkyAlerter.src.logger import logger
from ClearSkyAlerter.src.state import update_state, update_error, reset_state


def cli_handler(config):
    if len(sys.argv) >=2:
        match sys.argv[1]:
            case "--install-deps":
                return setup_environment(config)
            case "--reset-engine":
                return delete_environment()
            case "--forecast-run-cycle":
                return main_worker(config)
            case "--clear-data":
                return reset_state()
            case "--open-settings":
                path = config.get("_settings_file_resolved")
                if path and not os.path.exists(path):
                    update_error("No Settings File Found.")
                try:
                    subprocess.run(["/usr/bin/open", path], check=False)
                except Exception:
                    pass
                return True
            case "--clear-error":
                update_error(None)
                return True
            case _:
                logger.error(f"CLI Handler. Invalid Command: {sys.argv[1]}")
                update_error(f"Bad Command: {sys.argv[1]}")
                print(f"Invalid command '{sys.argv[1]}'. Please submit a bug ticket.")
                return True
    return False