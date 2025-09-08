import datetime, json, os

from ClearSkyAlerter.src.logger import logger


def write_json(path: str, obj: dict) -> None:
    """
        Write json to file.
    """
    try:
        obj["updated_at"] = datetime.datetime.now().isoformat()
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f)
        os.replace(tmp, path)
    except Exception:
        pass

def read_json(path: str) -> dict | None:
    """
        Read json from file.
    """
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        logger.error(f"Error reading JSON file: {path}")
        return {}