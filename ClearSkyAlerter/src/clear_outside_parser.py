import re
import urllib.request
import html as ihtml

from ClearSkyAlerter.constants import CLEAR_SKY_ALLOW_OK_HOURS, GOOD, OK
from ClearSkyAlerter.src.utils import env_bool, hour_sequence_from_range


def fetch_html_for(lat, lon):
    url = f"https://clearoutside.com/forecast/{lat}/{lon}"
    req = urllib.request.Request(
        url,
        headers={"User-Agent":"Mozilla/5.0 (SwiftBar-ClearOutside-Checker)","Accept":"text/html","Accept-Language":"en-US,en;q=0.9"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        html = resp.read().decode("utf-8", errors="ignore")
    return html

def parse_location_name(html):
    m = re.search(r'<h1[^>]*>(.*?)</h1>', html, flags=re.DOTALL | re.IGNORECASE)
    if not m: return None
    raw = m.group(1)
    text = re.sub(r'<[^>]+>', '', raw)
    text = ihtml.unescape(text)
    text = re.sub(r'\s+', ' ', text).strip()
    return text or None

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

def analyze(days, config):
    """Return [(day_dict, good_hours_in_astro_order)]."""
    allowed = [GOOD]
    allow_ok = env_bool(CLEAR_SKY_ALLOW_OK_HOURS, config.get(CLEAR_SKY_ALLOW_OK_HOURS, "1"))
    if allow_ok:
        allowed.append(OK)
    out = []
    for d in days:
        if not d["astro_start"] or not d["astro_end"] or not d["hours"]:
            out.append((d, [])); continue
        astro_seq = hour_sequence_from_range(d["astro_start"], d["astro_end"])
        good_set = {x["h"] for x in d["hours"] if x["class"] in allowed}
        # Keep order relative to astro window (e.g., 21,22,23,00,01,...)
        good_in_astro = [h for h in astro_seq if h in good_set]
        out.append((d, good_in_astro))
    return out

