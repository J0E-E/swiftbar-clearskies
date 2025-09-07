import logging
from logging.handlers import RotatingFileHandler

from ClearSkyAlerter.constants import LOG_FILE

logger = logging.getLogger("clear_sky_alerter")
logger.setLevel(logging.DEBUG)
handler = RotatingFileHandler(LOG_FILE, maxBytes=512_000, backupCount=3)
formatter = logging.Formatter("%(asctime)s %(levelname)s: %(message)s")
handler.setFormatter(formatter)
logger.addHandler(handler)