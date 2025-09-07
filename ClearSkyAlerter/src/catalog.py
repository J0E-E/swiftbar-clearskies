from ClearSkyAlerter.constants import CATALOG_STATE_PATH
from ClearSkyAlerter.src.read_write import read_json


def _catalog_state():
    return read_json(CATALOG_STATE_PATH)  # stage/status/msg/pid, etc.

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