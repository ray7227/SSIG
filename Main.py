import io
import json
import math
import os
import re
import tempfile
import urllib.parse
import urllib.request
import zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, time as dtime
from difflib import get_close_matches
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

try:
    from astral import LocationInfo
    from astral.sun import sun
    ASTRAL_OK = True
except ImportError:
    ASTRAL_OK = False

# Free local OCR for the Photos tab (needs Tesseract installed on the machine).
try:
    import pytesseract
    from PIL import Image, ExifTags, ImageDraw, ImageFont
    from dateutil import parser as dateparser
    try:
        import pillow_heif
        pillow_heif.register_heif_opener()
    except Exception:
        pass
    OCR_LIBS = True
except Exception:
    OCR_LIBS = False

# Free offline dictionary for merging split words (optional).
try:
    from spellchecker import SpellChecker
    _SPELL = SpellChecker()
except Exception:
    _SPELL = None

# Optional GIS libs.
try:
    import geopandas as gpd
    from shapely.geometry import Point, LineString
    GEO_OK = True
except Exception:
    GEO_OK = False

# FWMIS loadform tab (needs lxml + fwmis_loadform_app.py in the folder).
try:
    from fwmis import render_fwmis
    FWMIS_OK = True
except Exception:
    FWMIS_OK = False

# Map tab (needs folium + streamlit-folium).
try:
    from maptools import render_map, footprint_length
    MAP_OK = True
except Exception:
    MAP_OK = False

# Review tab (final report checklist).
try:
    from review import render_review
    REVIEW_OK = True
except Exception:
    REVIEW_OK = False

try:
    import gpxpy
    import gpxpy.gpx
    GPX_OK = True
except Exception:
    GPX_OK = False

# =========================
# PAGE SETUP
# =========================
st.set_page_config(
    page_title="AiM Field Assistant",
    page_icon="🧭",
    layout="wide",
)
st.title("AiM Field Assistant")

SSIG_PDF = "https://open.alberta.ca/dataset/93d8a251-4a9a-428f-ad99-7484c6ebabe0/resource/f4024e81-b835-4a50-8fb1-5b31d9726b84/download/2013-sensitivespeciesinventoryguidelines-apr18.pdf"
SWEEP_PDF = "https://open.alberta.ca/dataset/d15221f2-f6d8-4671-8b49-d8fff6eab2b6/resource/6968392a-9e05-4bd8-bd76-ea107ba86c1c/download/aep-wildlife-sweep-protocols-sensitive-species-inventory-guidelines-2020.pdf"
FWMIS_CHECK = "https://www.alberta.ca/fwmis-loadform-check-tool"
FWMIS_GUIDE = "https://www.alberta.ca/system/files/custom_downloaded_images/ep-fwmis-data-submission-guide.pdf"

with st.sidebar:
    st.markdown("### Sources")
    st.markdown(f"[Sensitive Species Inventory Guidelines (2013)]({SSIG_PDF})")
    st.markdown(f"[Wildlife Sweep Protocols (2020)]({SWEEP_PDF})")

FILE = "SSIG_Breakdown.xlsx"
SWEEP_FILE = "Sweep_Breakdown.xlsx"
SETBACKS_FILE = "Setbacks.xlsx"
TZ = ZoneInfo("America/Edmonton")   # BC Peace users: MST year-round, adjust if needed

# Alberta location presets (lat, lon)
LOCATIONS = {
    "Calgary": (51.05, -114.07),
    "Edmonton": (53.55, -113.49),
    "Grande Prairie": (55.17, -118.80),
    "Medicine Hat": (50.04, -110.68),
    "Brooks": (50.58, -111.90),
    "Lethbridge": (49.69, -112.83),
    "Fort McMurray": (56.73, -111.38),
    "Fort St. John, BC": (56.25, -120.85),
    "Custom / map": None,
}

# =========================
# PHOTOS
# =========================
PHOTO_ROOT = "Images"

PHOTOS = {
    "Amphibians (Auditory Survey Guideline)": "Amph (Aud).png",
    "Amphibians (Non-Acoustic Survey Guideline)": "Amph (Non-ac).png",
    "Short-horned Lizard (ESHL)": "ESHL.png",
    "Snake Hibernacula Searches": "Snake.png",
    "Burrowing Owl (BUOW)": "BUOW.png",
    "Short-Eared Owl (SEOW) (BBS survey)": "SEOW.png",
    "Prairie Raptors (SR survey)": "SR.png",
    "Boreal & Foothills Raptors (BBS / SR survey)": "BBS & SR.png",
    "Grassland Birds (BBS survey)": "Grassland BBS.png",
    "Boreal & Foothills Breeding Songbirds & Woodpeckers (BBS survey)": "Boreal and foothills BBS.png",
    "Sharp-tailed Grouse (STGR)": "STGR.png",
    "Western Grebe (WEGR)": "WEGR.png",
    "Piping Plover (PIPL)": "PIPL.png",
    "Yellow Rail (BBS survey)": "Yellow Rail.png",
    "Common Nighthawk (CONI) (BBS survey)": "Nighthawk.png",
    "Bats": "Bats.png",
    "Swift Fox (SWFO)": "SWFO.png",
    "Ord's Kangaroo Rat (OKRA)": "OKRA.png",
    "Non-invasive Mammals Surveys-Winter Tracking & Searches for Mineral Licks": "Mineral licks.png",
    "Species at Risk Plant Surveys": "Plant.png",
}

def normalize(s):
    s = str(s).lower().strip()
    s = s.replace("\u2019", "'").replace("\u2018", "'")
    for dash in ("\u2013", "\u2014", "\u2011"):
        s = s.replace(dash, "-")
    s = re.sub(r"\s+", " ", s)
    return s

PHOTOS_NORM = {normalize(k): v for k, v in PHOTOS.items()}

def get_photo(survey):
    name = PHOTOS.get(survey) or PHOTOS_NORM.get(normalize(survey))
    if not name:
        return None
    path = Path(PHOTO_ROOT) / name
    return path if path.is_file() else None

# =========================
# LOAD SPREADSHEET
# =========================
@st.cache_data
def load_data(path):
    df = pd.read_excel(path, header=0)
    df = df.rename(columns={df.columns[0]: "Field"})
    df["Field"] = df["Field"].astype(str).str.strip()
    df = df.set_index("Field")
    df = df.dropna(axis=1, how="all").dropna(axis=0, how="all")
    return df

try:
    df = load_data(FILE)
except FileNotFoundError:
    st.error(f"Can't find {FILE}. Put it in the same folder as this app.")
    st.stop()

survey_types = list(df.columns)
fields = [f for f in df.index if f.lower() != "photo"]  # skip image row

def get_value(field, survey):
    val = df.loc[field, survey]
    if pd.isna(val):
        return ""
    return str(val).strip()

def field_value(field_query, survey):
    for idx in df.index:
        if normalize(idx) == normalize(field_query):
            return get_value(idx, survey)
    for idx in df.index:
        if normalize(field_query) in normalize(idx):
            return get_value(idx, survey)
    return ""

try:
    sweep_df = load_data(SWEEP_FILE)
except FileNotFoundError:
    sweep_df = None

try:
    _sb = pd.ExcelFile(SETBACKS_FILE)
    SB_AB = _sb.parse("AB_Regional")
    SB_FED = _sb.parse("Federal")
    SB_ZONES = _sb.parse("Zones")
except Exception:
    SB_AB = SB_FED = SB_ZONES = None

def render_browse(bdf, key, photo_fn=None):
    options = list(bdf.columns)
    flds = [f for f in bdf.index if f.lower() != "photo"]
    choice = st.selectbox("Select", options, key=key)
    st.header(choice)
    if photo_fn:
        p = photo_fn(choice)
        if p:
            left, right = st.columns([2, 3])
            with left:
                st.image(str(p), use_container_width=True)
            st.divider()
    for f in flds:
        val = bdf.loc[f, choice]
        if pd.isna(val) or not str(val).strip():
            continue
        st.markdown(f"**{f}**")
        st.write(str(val).strip())
        st.divider()

# =========================
# TIMING ENGINE
# =========================
def sun_times(lat, lon, d):
    loc = LocationInfo(latitude=lat, longitude=lon)
    s = sun(loc.observer, date=d, tzinfo=TZ)
    return s["sunrise"], s["sunset"]

def _clock(text):
    m = re.search(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)", text)
    if not m:
        return None
    h = int(m.group(1)) % 12
    if m.group(3) == "pm":
        h += 12
    return dtime(h, int(m.group(2) or 0))

def _offset(text, anchor):
    if anchor not in text:
        return None
    m = re.search(r"(\d+(?:\.\d+)?)\s*(hours?|hrs?|minutes?|mins?)\s+" + anchor, text)
    if not m:
        return timedelta(0)
    n = float(m.group(1))
    unit = m.group(2)
    return timedelta(hours=n) if unit.startswith(("hour", "hr")) else timedelta(minutes=n)

def compute_window(rule, sunrise, sunset, d):
    t = normalize(rule)
    start = end = None
    off = _offset(t, "before sunrise")
    if off is not None:
        start = sunrise - off
    elif (off := _offset(t, "after sunrise")) is not None:
        start = sunrise + off
    elif (off := _offset(t, "after sunset")) is not None:
        start = sunset + off
    off = _offset(t, "before sunset")
    if off is not None:
        end = sunset - off
    if ("no later than" in t) or ("until" in t):
        tail = t.split("no later than")[-1] if "no later than" in t else t.split("until")[-1]
        c = _clock(tail)
        if c:
            end = datetime.combine(d, c).replace(tzinfo=TZ)
            if start and end <= start:
                end += timedelta(days=1)
    if start is None and end is None and "daylight" in t:
        start, end = sunrise, sunset
    return start, end

def fmt(dt):
    return dt.strftime("%H:%M") if dt else "-"

# =========================
# SAFETY FORMS
# =========================
def safety_forms(vehicle, first_day, water_ice, prime, drive_hr, staff_type):
    flha_when = "Daily (Prime Contractor)" if prime else "Daily"
    submit = [("FLHA / Tailgate", flha_when, "SafetyAdmin")]
    if first_day:
        submit.append(("Project Orientation / Kickoff Meeting", "First day", "SafetyAdmin"))
        submit.append(("Project ERP + First Aid Assessment", "First day", "SafetyAdmin"))
    if vehicle == "AiM-owned":
        submit.append(("Vehicle inspection", "Weekly", "Fleetio"))
    elif vehicle == "Personal":
        submit.append(("Vehicle inspection", "Monthly", "SafetyAdmin"))
    elif vehicle == "Rental":
        submit.append(("Vehicle inspection", "Daily", "Fleetio"))
    if water_ice == "Water":
        submit.append(("Working on Water", "Before water work", "SafetyAdmin"))
    elif water_ice == "Ice":
        submit.append(("Working on Ice + Ice Rod", "Before ice work", "SafetyAdmin"))
    if drive_hr > 3:
        submit.append(("Journey Mgmt Plan", "Drive over 3 hr", "SafetyAdmin"))
    hazard_when = "Monthly (field staff)" if staff_type == "Field" else "Yearly (remote)"
    submit.append(("Hazard ID", hazard_when, "SafetyAdmin"))
    as_needed = "Near Miss, Incident"
    return submit, as_needed

# =========================
# WILDLIFE SWEEP REFERENCE (AEP 2020 protocol, paraphrased)
# =========================
SWEEP_INFO = [
    ("What it is", "A walkthrough of the proposed disturbance site plus a surrounding buffer to find important wildlife features that must be avoided. Required before land or vegetation disturbance on applicable dispositions."),
    ("Features to find", "Occupied raptor nests, heron rookeries, occupied dens, hibernacula, and natural mineral licks. Also osprey and bald eagle nests outside the Grassland and Parkland regions at any time of year."),
    ("Coverage", "The disturbance footprint plus a 100 m buffer."),
    ("Timing", "Within 10 days before activity starts, as close to day one as possible. Earlier is allowed with justification (e.g. bear dens before deep snow)."),
    ("Conditions", "Daylight, and weather that does not obscure detection."),
    ("Personnel", "Someone with the education, knowledge, or experience to locate and identify wildlife features. No wildlife research permit needed."),
    ("If a feature is found", "Photograph and georeference it without flushing the occupant. Avoid it by re-siting or re-timing, or submit a non-routine application with justification and mitigation. If the disposition is already issued and the feature sits within a setback, contact the Regulator before entry."),
    ("If nothing is found", "Keep the sweep record for the life of the disposition. Activity may proceed subject to other requirements."),
    ("Records to keep", "Timing and its justification, personnel, environmental conditions, a GPS track of the walkthrough, and photos plus coordinates of any features. Held by the disposition holder for the disposition duration."),
    ("Occupied nest", "In current use: a bird present, territorial display, fresh feces, and/or feathers. Raptor nests stay active through the next year, with active status dropped June 1 of the second year of inactivity."),
    ("Occupied den", "In current use: an animal present, territorial display, fresh feces, digging or excavation, and/or tracks. Occupancy varies by season (breeding vs hibernation den)."),
    ("Liability", "Rests with the Disposition Holder, Licensee, or Permit Holder. An inadequate sweep that leads to disturbance can bring enforcement under the Wildlife Act or Public Lands Act."),
    ("Exemptions", "Dispositions in an EPEA-approved area with an authorized WMMP whose sweep protocol meets or exceeds this one."),
    ("Does not replace", "A full wildlife survey where one is required, disposition approval conditions, or federal MBCA/SARA requirements (contact ECCC for those)."),
]

# =========================
# CLUBROOT SAMPLING REFERENCE (AiM SOP AB_C_E002, condensed)
# =========================
CLUBROOT_INFO = [
    ("What it is", "Soil sampling to detect clubroot (Plasmodiophora brassicae), a soil-borne disease of canola and other crucifers. Spores travel on soil stuck to equipment, tires, and boots, so results set the cleaning requirements during construction."),
    ("Where to sample", "The construction footprint and the primary agricultural access point of each cultivated field. On pipeline projects, land is split into ownership-based tracts (usually quarter sections)."),
    ("Footprint sampling", "Walk the footprint (incl. ROW and temp workspace) in a zigzag. Take ~100 g topsoil at even spacing from both edges and the center, prioritizing low or wet spots. 5 samples per tract combined into one composite. A quarter section is ~800 m, so about every 150 m."),
    ("Ag access sampling", "5 samples in a W pattern at the primary agricultural access of each tract. Run alongside footprint sampling, or do footprint first then access points if they're far off (800+ m)."),
    ("Sample handling", "Label and seal bags, store in coolers, deliver to the lab as soon as possible (confirm the lab with the PM)."),
    ("Equipment cleaning", "Required at every new tract or change in land ownership. Assume every field may be contaminated. Brush and pick off soil first, then spray boots, shovel, and gear with 2.0% bleach solution, brush, and mist again. Log the Clubroot Cleaning Form in SafetyAdmin with geotagged, timestamped photos. Boot covers are an option but tear easily (carry two sets)."),
    ("Cleaning kit", "2.0% bleach solution (or equivalent), spray bottle(s), brush(es), pick(s), boot covers (optional)."),
    ("Pre-planning", "Build a clubroot tracker in Excel (legal location, tract ID, access). Use Google Earth plus a KML of the footprint and tracts (from GIS). Access only off public roads; no crossing private land without landowner permission. Note In-and-Out vs Walk-through tracts and leap-frog vehicles. Load KMZ/KML to GPS or Avenza."),
    ("Weather", "Do not sample in adverse weather."),
    ("Forms", "FLHA Tailgate, Vehicle Inspection, Journey Mgmt Plan, POKA (kickoff), ERP + First Aid, Prime Contractor Tailgate if applicable, plus the project Clubroot Cleaning Form."),
    ("After / back home", "Complete OkAlone/SPOT/InReach check-outs. Upload cleaning forms, GPS tracks, waypoints, and photos to the SharePoint project folder, named FirstInitialLastName_Clubroot_Date. Send forms plus zipped data to the PM. When lab results arrive, update the tracker and assign a risk level per spores/gram, which sets future cleaning requirements."),
    ("Key hazards", "Uneven terrain, weather, landowners and dogs, barbed wire, bleach, fatigue, working alone, wildlife, insect bites, farm and construction equipment."),
]

# =========================
# EXPENSES REFERENCE (Vantage Point)
# =========================
EXPENSES_INFO = [
    ("Meals", "Meals", "$20/meal. Up to 4 hrs = 1 meal, up to 8 hrs = 2 meals, up to 12 hrs = 3 meals"),
    ("Truck mileage (actual)", "Mileage - Trucks", "Enter the day's km"),
    ("Fuel", "Mileage - flat rate", "Attach the fuel receipt to get reimbursed"),
    ("Data access fee", "Data access fee", "$25"),
]

# =========================
# OCR HELPERS (free, local Tesseract)
# =========================
_MON = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
DATE_RE = re.compile(
    r"(20\d{2}[-/.\s]\d{1,2}[-/.\s]\d{1,2})"
    r"|(\d{1,2}[-/.\s]\d{1,2}[-/.\s]20\d{2})"
    r"|(" + _MON + r"\s+\d{1,2},?\s+20\d{2})"
    r"|(\d{1,2}\s+" + _MON + r"\s+20\d{2})",
    re.IGNORECASE,
)

def _tesseract_ok():
    if not OCR_LIBS:
        return False
    try:
        pytesseract.get_tesseract_version()
        return True
    except Exception:
        return False

def _open_image(data):
    return Image.open(io.BytesIO(data))

def _to_jpeg_bytes(data):
    img = _open_image(data)
    if img.mode != "RGB":
        img = img.convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()

@st.cache_data(show_spinner=False)
def _jpeg_cached(data):
    try:
        return _to_jpeg_bytes(data)
    except Exception:
        return data

def _exif_date(data):
    try:
        img = _open_image(data)
        exif = img.getexif()
        raw = exif.get(306)
        if not raw:
            ifd = exif.get_ifd(0x8769)
            raw = ifd.get(36867)
        if raw:
            return datetime.strptime(str(raw)[:10], "%Y:%m:%d").strftime("%Y-%m-%d")
    except Exception:
        pass
    return ""

def _dms(vals, ref):
    if not vals:
        return None
    d, m, s = [float(x) for x in vals]
    v = d + m / 60 + s / 3600
    return -v if ref in ("S", "W") else v

def _exif_gps(data):
    try:
        exif = _open_image(data).getexif()
        gps = exif.get_ifd(0x8825)
        if not gps:
            return None
        lat = _dms(gps.get(2), gps.get(1))
        lon = _dms(gps.get(4), gps.get(3))
        if lat is None or lon is None:
            return None
        return lat, lon
    except Exception:
        return None

def _dist_m(a, b):
    R = 6371000
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    dlat, dlon = lat2 - lat1, lon2 - lon1
    x = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * R * math.asin(math.sqrt(x))

TIME_RE = re.compile(r"\d{1,2}:\d{1,2}(?::\d{1,2})?(?:\s*[-+]\d{1,2}:?\d{2})?")

def _parse_date(text):
    m = DATE_RE.search(text)
    if not m:
        return ""
    try:
        return dateparser.parse(m.group(0), dayfirst=False).strftime("%Y-%m-%d")
    except Exception:
        return ""

def _label_from_text(text):
    t = re.sub(r"\s+", " ", text)
    t = DATE_RE.sub("", t)
    t = TIME_RE.sub("", t)
    t = re.sub(r"[^A-Za-z0-9 _-]", "", t)
    t = re.sub(r"\s+", "_", t).strip("_").lower()
    return t[:40] or "photo"

def _prep(im, thr=205):
    g = im.convert("L")
    if g.width < 1200:
        g = g.resize((g.width * 2, g.height * 2))
    return g.point(lambda p: 0 if p > thr else 255)

@st.cache_data(show_spinner=False)
def ocr_photo(data: bytes, mode: str = "banner", band: float = 0.08):
    img = _open_image(data)
    if img.mode != "RGB":
        img = img.convert("RGB")
    w, h = img.size
    if mode == "banner":
        top = int(h * (1 - band))
        label_img = img.crop((0, top, int(w * 0.66), h))
        label = _label_from_text(
            pytesseract.image_to_string(_prep(label_img, 205), config="--psm 6")
        )
        date = _exif_date(data)
        if not date:
            date_img = img.crop((int(w * 0.66), top, w, h))
            date_txt = pytesseract.image_to_string(
                _prep(date_img, 185),
                config="--psm 6 -c tessedit_char_whitelist=0123456789-:",
            )
            date = _parse_date(date_txt)
    else:
        text = pytesseract.image_to_string(img)
        label = _label_from_text(text)
        date = _exif_date(data) or _parse_date(text)
    return label, date

def _safe(name):
    name = re.sub(r"[^A-Za-z0-9_-]+", "_", str(name).strip()).strip("_").lower()
    return name or "photo"

def _is_word(w):
    if _SPELL is None or len(w) < 3:
        return False
    return len(_SPELL.known([w])) == 1

def _merge_tokens(tokens):
    out = []
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if i + 1 < len(tokens):
            joined = t + tokens[i + 1]
            if _is_word(joined) and (not _is_word(t) or not _is_word(tokens[i + 1])):
                out.append(joined)
                i += 2
                continue
        out.append(t)
        i += 1
    return out

def clean_labels(labels):
    merged = ["_".join(_merge_tokens([t for t in l.split("_") if t])) for l in labels]
    toks = []
    for l in merged:
        toks += [t for t in l.split("_") if t]
    counts = Counter(toks)
    n = len(labels)
    thresh = max(2, round(n * 0.2))
    common = [t for t, c in counts.items() if c >= thresh and len(t) >= 2 and not t.isdigit()]
    cset = set(common)
    out = []
    for l in merged:
        parts = []
        for t in l.split("_"):
            if not t:
                continue
            if t in cset or len(t) < 2 or t.isdigit():
                parts.append(t)
                continue
            m = get_close_matches(t, common, n=1, cutoff=0.8)
            parts.append(m[0] if m else t)
        out.append("_".join(parts) or "photo")
    return out

# =========================
# WEATHER (free, Open-Meteo, no key)
# =========================
WMO = {
    0: "Clear", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Fog",
    51: "Drizzle", 53: "Drizzle", 55: "Drizzle", 56: "Freezing drizzle", 57: "Freezing drizzle",
    61: "Rain", 63: "Rain", 65: "Heavy rain", 66: "Freezing rain", 67: "Freezing rain",
    71: "Snow", 73: "Snow", 75: "Heavy snow", 77: "Snow grains",
    80: "Rain showers", 81: "Rain showers", 82: "Heavy showers",
    85: "Snow showers", 86: "Snow showers",
    95: "Thunderstorm", 96: "Thunderstorm", 99: "Thunderstorm",
}
RAIN_CODES = set(range(51, 68)) | set(range(80, 83)) | {95, 96, 99}

@st.cache_data(show_spinner=False, ttl=3600)
def fetch_weather(lat, lon, start, end):
    params = {
        "latitude": lat,
        "longitude": lon,
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,wind_speed_10m_max",
        "timezone": "America/Edmonton",
        "start_date": start,
        "end_date": end,
    }
    url = "https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=20) as resp:
        return json.loads(resp.read().decode())

def parse_restrictions(text):
    t = (text or "").lower()
    wind = None
    m = re.search(r"(\d{1,3})\s*km", t)
    if m:
        wind = int(m.group(1))
    temp_min = None
    m = re.search(r"(?:≥|>=|at least|above)\s*(\d{1,2})\s*°?\s*c", t)
    if not m:
        m = re.search(r"(\d{1,2})\s*°?\s*c", t)
    if m:
        temp_min = int(m.group(1))
    no_rain = ("no rain" in t) or ("avoid" in t and "rain" in t)
    return wind, temp_min, no_rain

# =========================
# PLAN BUILDER + WORD EXPORT
# =========================
try:
    from docx import Document
    DOCX_OK = True
except Exception:
    DOCX_OK = False

def _sub(text): return {"type": "sub", "text": text}
def _bul(items): return {"type": "bul", "items": [i for i in items if i]}
def _par(text): return {"type": "par", "text": text}
def _tab(cols, rows): return {"type": "tab", "cols": cols, "rows": rows}

MEAL_RATE = 20


def meals_for_hours(hours):
    """$20/meal. Up to 4 hrs = 1 meal, up to 8 hrs = 2, up to 12 hrs (or more) = 3."""
    if not hours or hours <= 0:
        return 0
    return 1 if hours <= 4 else 2 if hours <= 8 else 3


def meals_text(hours, days):
    n = meals_for_hours(hours)
    if not n or days <= 0:
        return ""
    total = n * days
    return (f"{hours:g} hr days = {n} meal{'s' if n > 1 else ''}/day x {days} day{'s' if days > 1 else ''} "
            f"= {total} meal{'s' if total > 1 else ''} = ${total * MEAL_RATE:,}")


def build_plan(work, survey, loc_name, lat, lon, start, end,
               vehicle, staff_type, water_ice, drive_hr, first_day, prime, day_hours=None):
    before, during, after = [], [], []
    sr = ss = None
    is_survey = (work == "Protocol survey")
    restr = field_value("Weather Restrictions", survey) if is_survey else ""
    method = field_value("Method", survey) if is_survey else ""
    crew = field_value("Required Survey Personnel", survey) if is_survey else ""
    window = field_value("Survey Window", survey) if is_survey else ""
    tod = field_value("Time of Day", survey) if is_survey else ""

    submit, _ = safety_forms(vehicle, first_day, water_ice, prime, drive_hr, staff_type)
    before_forms, during_forms = [], []
    for name, when, where in submit:
        if when == "First day" or name.startswith("Journey") or name.startswith("Hazard"):
            before_forms.append((name, when, where))
        else:
            during_forms.append((name, when, where))

    before.append(_sub("Weather"))
    if ASTRAL_OK:
        try:
            sr, ss = sun_times(lat, lon, start)
            before.append(_par(f"{start:%b %d}: sunrise {fmt(sr)}, sunset {fmt(ss)} ({loc_name})."))
        except Exception:
            sr = ss = None
    try:
        wx = fetch_weather(lat, lon, start.isoformat(), end.isoformat())
        wind_limit, temp_min, no_rain = parse_restrictions(restr)
        d = wx["daily"]
        rows = []
        for i, day in enumerate(d["time"]):
            code = d["weather_code"][i]; hi = d["temperature_2m_max"][i]; lo = d["temperature_2m_min"][i]
            wind = d["wind_speed_10m_max"][i]; rain = d["precipitation_sum"][i]
            flags = []
            if wind_limit and wind and wind > wind_limit: flags.append("wind")
            if temp_min and hi is not None and hi < temp_min: flags.append("cold")
            if no_rain and (code in RAIN_CODES or (rain and rain >= 1)): flags.append("rain")
            rows.append([day, WMO.get(code, "?"),
                         round(hi) if hi is not None else "-",
                         round(lo) if lo is not None else "-",
                         round(wind) if wind is not None else "-",
                         round(rain, 1) if rain is not None else "-",
                         ", ".join(flags) if flags else "OK"])
        before.append(_tab(["Date", "Cond", "Hi", "Lo", "Wind", "Rain", "Flag"], rows))
        lim = []
        if wind_limit: lim.append(f"wind <= {wind_limit} km/h")
        if temp_min: lim.append(f"temp >= {temp_min} C")
        if no_rain: lim.append("avoid rain")
        if lim: before.append(_par("Survey limits: " + ", ".join(lim) + "."))
    except Exception:
        before.append(_par("Forecast unavailable (needs internet; reaches about 16 days out)."))

    if is_survey and tod:
        before.append(_sub("Survey window"))
        before.append(_bul([f"Window: {window}" if window else "", f"Time of day: {tod}"]))

    before.append(_sub("Before you go"))
    prep = [f"{n} ({wn}, {wr})" for n, wn, wr in before_forms]
    prep += ["Confirm access, permits, and landowner contact.",
             "Set up check-in/out (OkAlone / SPOT / InReach)."]
    if work == "Clubroot sampling":
        prep.append("Pack cleaning kit: 2.0% bleach, spray bottle, brushes, picks, boot covers.")
        prep.append("Build the tract tracker and load KMZ/KML to GPS or Avenza.")
    if is_survey:
        prep.append("Review species ID and method in the Reference tab.")
    before.append(_bul(prep))

    during.append(_sub("The work"))
    if is_survey:
        wl = [f"Survey: {survey}", f"Method: {method or '-'}", f"Crew: {crew or '-'}"]
        if ASTRAL_OK and tod and sr and ss:
            s0, e0 = compute_window(tod, sr, ss, start)
            if s0 and e0:
                wl.append(f"Timing (start day): {fmt(s0)}-{fmt(e0)}")
        during.append(_bul(wl))
    elif work == "Wildlife sweep":
        during.append(_bul([
            "Walk the footprint plus a 100 m buffer, in daylight.",
            "Watch for occupied nests, dens, hibernacula, and mineral licks.",
            "Photograph and GPS any feature without flushing it.",
        ]))
    else:
        during.append(_bul([
            "Clean at every new tract or ownership change (2.0% bleach).",
            "Footprint: zigzag, ~100 g, 5 per tract, edges + center, low/wet spots.",
            "Ag access: 5 in a W pattern. Label, seal, cooler.",
        ]))
    during.append(_sub("Daily forms"))
    during.append(_bul([f"{n} ({wn}, {wr})" for n, wn, wr in during_forms]))
    if is_survey and restr:
        during.append(_sub("Watch-outs"))
        during.append(_par(restr))

    after.append(_sub("Records"))
    recs = ["Complete OkAlone / SPOT / InReach check-out.",
            "Upload GPS tracks, waypoints, photos, and forms to the SharePoint project folder.",
            "Name files FirstInitialLastName_Activity_Date."]
    if work == "Clubroot sampling":
        recs.append("Deliver samples to the lab, update the tracker, assign risk from lab results.")
    after.append(_bul(recs))
    if is_survey or work == "Wildlife sweep":
        after.append(_sub("FWMIS"))
        after.append(_bul(["Compile every species observed into the FWMIS loadform.",
                           f"Check tool: {FWMIS_CHECK}", f"Guide: {FWMIS_GUIDE}"]))
    after.append(_sub("Photos"))
    after.append(_par("Use the Photos tab to OCR-label and sort field photos by date."))
    after.append(_sub("Expenses"))
    after.append(_tab(["Expense", "Vantage Point", "Amount / notes"], [list(r) for r in EXPENSES_INFO]))
    mt = meals_text(day_hours, (end - start).days + 1)
    if mt:
        after.append(_par("Meals this trip: " + mt + "."))

    return [("Before", before), ("During", during), ("After", after)]

def render_blocks(blocks):
    for b in blocks:
        if b["type"] == "sub":
            st.markdown(f"**{b['text']}**")
        elif b["type"] == "bul":
            for it in b["items"]:
                st.markdown(f"- {it}")
        elif b["type"] == "par":
            st.write(b["text"])
        elif b["type"] == "tab":
            st.table(pd.DataFrame(b["rows"], columns=b["cols"]))

def build_docx(title, header_lines, sections):
    doc = Document()
    doc.add_heading(title, level=0)
    for l in header_lines:
        if l:
            doc.add_paragraph(l)
    for name, blocks in sections:
        doc.add_heading(name, level=1)
        for b in blocks:
            if b["type"] == "sub":
                doc.add_heading(b["text"], level=2)
            elif b["type"] == "par":
                doc.add_paragraph(b["text"])
            elif b["type"] == "bul":
                for it in b["items"]:
                    doc.add_paragraph(it, style="List Bullet")
            elif b["type"] == "tab":
                t = doc.add_table(rows=1, cols=len(b["cols"]))
                try:
                    t.style = "Light Grid Accent 1"
                except Exception:
                    pass
                for j, c in enumerate(b["cols"]):
                    t.rows[0].cells[j].text = str(c)
                for r in b["rows"]:
                    cells = t.add_row().cells
                    for j, v in enumerate(r):
                        cells[j].text = str(v)
    bio = io.BytesIO()
    doc.save(bio)
    return bio.getvalue()

# =========================
# GIS BUFFER / FOOTPRINT EXPORT
# =========================
def _read_gis_upload(uploaded):
    data = uploaded.getvalue()
    name = uploaded.name.lower()
    with tempfile.TemporaryDirectory() as tmp:
        if name.endswith(".zip"):
            p = os.path.join(tmp, "input.zip")
            with open(p, "wb") as fh:
                fh.write(data)
            gdf = gpd.read_file("zip://" + p)
        else:
            ext = os.path.splitext(name)[1] or ".geojson"
            p = os.path.join(tmp, "input" + ext)
            with open(p, "wb") as fh:
                fh.write(data)
            gdf = gpd.read_file(p)
    if gdf.empty:
        raise ValueError("The uploaded GIS file contains no features.")
    if gdf.crs is None:
        raise ValueError("The uploaded file has no CRS. Define its coordinate system before buffering.")
    return gdf

def _best_utm_crs(gdf):
    try:
        crs = gdf.estimate_utm_crs()
        if crs is not None:
            return crs
    except Exception:
        pass
    return "EPSG:3400"

def buffer_gdf(gdf, distance_m):
    if distance_m < 0:
        raise ValueError("Buffer distance must be 0 m or greater.")
    source_crs = gdf.crs
    work_crs = _best_utm_crs(gdf)
    projected = gdf.to_crs(work_crs)
    geom = (
        projected.geometry.union_all()
        if hasattr(projected.geometry, "union_all")
        else projected.geometry.unary_union
    )
    out = gpd.GeoDataFrame(
        {"buffer_m": [float(distance_m)]},
        geometry=[geom.buffer(float(distance_m))],
        crs=work_crs,
    )
    return out.to_crs(source_crs)

def gdf_to_shapefile_zip(gdf, base_name="buffer"):
    safe_base = re.sub(r"[^A-Za-z0-9_-]+", "_", base_name).strip("_") or "buffer"
    with tempfile.TemporaryDirectory() as tmp:
        shp_path = os.path.join(tmp, safe_base + ".shp")
        gdf.to_file(shp_path, driver="ESRI Shapefile")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for p in Path(tmp).glob(safe_base + ".*"):
                z.write(p, arcname=p.name)
        return buf.getvalue()

def buffer_with_original(gdf, distance_m, dissolve=True, ring=False):
    """Original features plus their buffer. Returns (dict of layer_name -> gdf, combined_ok)."""
    if distance_m <= 0:
        raise ValueError("Buffer distance must be greater than 0 m.")
    source_crs = gdf.crs
    work_crs = _best_utm_crs(gdf)
    proj = gdf.to_crs(work_crs)
    d = float(distance_m)
    if dissolve:
        base = proj.geometry.union_all() if hasattr(proj.geometry, "union_all") else proj.geometry.unary_union
        geom = base.buffer(d)
        if ring:
            geom = geom.difference(base.buffer(0) if base.geom_type.endswith("Polygon") else base)
        buf = gpd.GeoDataFrame({"layer": [f"buffer_{d:g}m"], "buffer_m": [d]}, geometry=[geom], crs=work_crs)
    else:
        geoms = proj.geometry.buffer(d)
        if ring:
            geoms = [g.difference(o) if o.geom_type.endswith("Polygon") else g
                     for g, o in zip(geoms, proj.geometry)]
        buf = proj.drop(columns="geometry").copy()
        buf["layer"] = f"buffer_{d:g}m"
        buf["buffer_m"] = d
        buf = gpd.GeoDataFrame(buf, geometry=list(geoms), crs=work_crs)
    buf = buf.to_crs(source_crs)

    orig = gdf.copy()
    orig["layer"] = "original"
    all_poly = all(g is not None and g.geom_type.endswith("Polygon") for g in orig.geometry)
    if all_poly:
        combined = pd.concat([orig, buf], ignore_index=True)
        combined = gpd.GeoDataFrame(combined, geometry="geometry", crs=source_crs)
        return {"combined": combined}, True
    return {"original": orig, "buffer": buf}, False


def gdfs_to_shapefile_zip(layers):
    """{base_name: gdf} -> one zip holding each layer as its own shapefile."""
    buf = io.BytesIO()
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for base_name, gdf in layers.items():
            safe = re.sub(r"[^A-Za-z0-9_-]+", "_", base_name).strip("_") or "layer"
            gdf.to_file(os.path.join(tmp, safe + ".shp"), driver="ESRI Shapefile")
            for p in Path(tmp).glob(safe + ".*"):
                z.write(p, arcname=p.name)
    return buf.getvalue()

# =========================
# GIS FORMAT CONVERTER
# =========================
def _gpx_to_gdf(data):
    from shapely.geometry import Point, LineString
    g = gpxpy.parse(data.decode("utf-8", "ignore"))
    geoms, names = [], []
    for w in g.waypoints:
        geoms.append(Point(w.longitude, w.latitude)); names.append(w.name or "")
    for t in g.tracks:
        for s in t.segments:
            c = [(p.longitude, p.latitude) for p in s.points]
            if len(c) >= 2:
                geoms.append(LineString(c)); names.append(t.name or "")
    for r in g.routes:
        c = [(p.longitude, p.latitude) for p in r.points]
        if len(c) >= 2:
            geoms.append(LineString(c)); names.append(r.name or "")
    if not geoms:
        raise ValueError("No points or tracks found in the GPX.")
    return gpd.GeoDataFrame({"name": names}, geometry=geoms, crs=4326)

def _read_any_gis(uploaded):
    name = uploaded.name.lower()
    data = uploaded.getvalue()
    if name.endswith(".gpx"):
        return _gpx_to_gdf(data)
    with tempfile.TemporaryDirectory() as tmp:
        if name.endswith(".zip"):
            p = os.path.join(tmp, "in.zip")
            with open(p, "wb") as fh:
                fh.write(data)
            gdf = gpd.read_file("zip://" + p)
        elif name.endswith(".kmz"):
            zp = os.path.join(tmp, "in.kmz")
            with open(zp, "wb") as fh:
                fh.write(data)
            with zipfile.ZipFile(zp) as z:
                kmls = [n for n in z.namelist() if n.lower().endswith(".kml")]
                if not kmls:
                    raise ValueError("No .kml inside the KMZ.")
                z.extract(kmls[0], tmp)
                gdf = gpd.read_file(os.path.join(tmp, kmls[0]))
        else:
            ext = os.path.splitext(name)[1] or ".geojson"
            p = os.path.join(tmp, "in" + ext)
            with open(p, "wb") as fh:
                fh.write(data)
            gdf = gpd.read_file(p)
    if gdf.crs is None:
        gdf = gdf.set_crs(4326, allow_override=True)
    return gdf

def _gdf_to_geojson_bytes(gdf):
    return gdf.to_crs(4326).to_json().encode("utf-8")

def _gdf_to_kml_bytes(gdf):
    with tempfile.TemporaryDirectory() as tmp:
        p = os.path.join(tmp, "out.kml")
        gdf.to_crs(4326).to_file(p, driver="KML")
        with open(p, "rb") as fh:
            return fh.read()

def _gdf_to_kmz_bytes(gdf):
    kml = _gdf_to_kml_bytes(gdf)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("doc.kml", kml)
    return buf.getvalue()

def _gdf_to_gpx_bytes(gdf):
    import gpxpy.gpx
    gdf = gdf.to_crs(4326)
    g = gpxpy.gpx.GPX()
    names = gdf["name"] if "name" in gdf.columns else [""] * len(gdf)
    for geom, nm in zip(gdf.geometry, names):
        if geom is None:
            continue
        gt = geom.geom_type

        def add_line(coords):
            trk = gpxpy.gpx.GPXTrack(name=str(nm) if nm else None)
            seg = gpxpy.gpx.GPXTrackSegment()
            for x, y in coords:
                seg.points.append(gpxpy.gpx.GPXTrackPoint(latitude=y, longitude=x))
            trk.segments.append(seg)
            g.tracks.append(trk)

        if gt == "Point":
            g.waypoints.append(gpxpy.gpx.GPXWaypoint(latitude=geom.y, longitude=geom.x, name=str(nm) if nm else None))
        elif gt == "MultiPoint":
            for pt in geom.geoms:
                g.waypoints.append(gpxpy.gpx.GPXWaypoint(latitude=pt.y, longitude=pt.x, name=str(nm) if nm else None))
        elif gt == "LineString":
            add_line(list(geom.coords))
        elif gt == "MultiLineString":
            for ln in geom.geoms:
                add_line(list(ln.coords))
        elif gt == "Polygon":
            add_line(list(geom.exterior.coords))
        elif gt == "MultiPolygon":
            for poly in geom.geoms:
                add_line(list(poly.exterior.coords))
    return g.to_xml().encode("utf-8")

# =========================
# LOCATION PICKER (place search, shapefile, map)
# =========================
def gpx_points(data_bytes):
    g = gpxpy.parse(data_bytes.decode("utf-8", "ignore"))
    pts = [(p.latitude, p.longitude) for t in g.tracks for s in t.segments for p in s.points]
    for r in g.routes:
        pts += [(p.latitude, p.longitude) for p in r.points]
    wpts = [(w.latitude, w.longitude, w.name or "") for w in g.waypoints]
    return pts, wpts

def _load_font(size):
    for p in ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "DejaVuSans-Bold.ttf", "Arial.ttf"]:
        try:
            return ImageFont.truetype(p, size)
        except Exception:
            continue
    return ImageFont.load_default()

def _outline(draw, xy, text, font):
    x, y = xy
    for dx in (-2, -1, 0, 1, 2):
        for dy in (-2, -1, 0, 1, 2):
            if dx or dy:
                draw.text((x + dx, y + dy), text, font=font, fill="black")
    draw.text((x, y), text, font=font, fill="white")

def caption_photo(data, caption, coords="", when=""):
    img = _open_image(data).convert("RGB")
    W, H = img.size
    draw = ImageDraw.Draw(img)
    fs = max(20, W // 40)
    font = _load_font(fs)
    pad = fs
    if caption:
        _outline(draw, (pad, H - pad - fs), caption, font)
    right = [l for l in [coords, when] if l]
    y = H - pad - fs * len(right) - (len(right) - 1) * 4 if right else 0
    for line in right:
        w = draw.textlength(line, font=font)
        _outline(draw, (W - pad - w, y), line, font)
        y += fs + 4
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90)
    return buf.getvalue()

def _photon_raw(q):
    params = {"q": q, "limit": 10, "lang": "en", "lat": 54.5, "lon": -114.5}
    url = "https://photon.komoot.io/api/?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "aim-field-assistant"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode()).get("features") or []

def _geo_openmeteo(q):
    url = "https://geocoding-api.open-meteo.com/v1/search?" + urllib.parse.urlencode(
        {"name": q, "count": 10, "language": "en", "format": "json"}
    )
    with urllib.request.urlopen(url, timeout=10) as r:
        data = json.loads(r.read().decode())
    res = data.get("results") or []
    if not res:
        raise ValueError("no result")
    ab = [x for x in res if x.get("country_code") == "CA" and x.get("admin1") == "Alberta"]
    ca = [x for x in res if x.get("country_code") == "CA"]
    pick = (ab or ca or res)[0]
    return pick["latitude"], pick["longitude"]

@st.cache_data(show_spinner=False, ttl=86400)
def geocode_place(q):
    ql = q.strip()
    has_region = bool(re.search(r"alberta|canada|\b(ab|bc|sk|mb|on)\b", ql, re.I))
    tries = ([ql + ", Alberta, Canada", ql + ", Canada"] if not has_region else []) + [ql]
    for t in tries:
        try:
            feats = _photon_raw(t)
        except Exception:
            feats = []
        if not feats:
            continue
        feats.sort(
            key=lambda f: (f.get("properties", {}).get("state") == "Alberta") * 2
            + (f.get("properties", {}).get("countrycode") == "CA"),
            reverse=True,
        )
        top = feats[0]
        if not has_region and top.get("properties", {}).get("countrycode") != "CA":
            continue
        lon, lat = top["geometry"]["coordinates"][:2]
        return lat, lon
    return _geo_openmeteo(ql)

def shapefile_centroid(uploaded):
    data = uploaded.getvalue()
    name = uploaded.name.lower()
    with tempfile.TemporaryDirectory() as tmp:
        if name.endswith(".zip"):
            p = os.path.join(tmp, "in.zip")
            with open(p, "wb") as fh:
                fh.write(data)
            gdf = gpd.read_file("zip://" + p)
        else:
            ext = os.path.splitext(name)[1] or ".geojson"
            p = os.path.join(tmp, "in" + ext)
            with open(p, "wb") as fh:
                fh.write(data)
            gdf = gpd.read_file(p)
    if gdf.crs is None:
        gdf = gdf.set_crs(4326, allow_override=True)
    gdf = gdf.to_crs(4326)
    geom = gdf.geometry.union_all() if hasattr(gdf.geometry, "union_all") else gdf.geometry.unary_union
    c = geom.centroid
    return float(c.y), float(c.x)

def location_picker(key="loc"):
    ss = st.session_state
    pk_lat, pk_lon, tk = f"{key}_platlat", f"{key}_platlon", f"{key}_track"
    ss.setdefault(pk_lat, 51.05)
    ss.setdefault(pk_lon, -114.07)
    ss.setdefault(tk, [])

    up_types = (["gpx"] if GPX_OK else []) + (["zip", "geojson", "json", "kml"] if GEO_OK else [])
    if up_types:
        shp = st.file_uploader(
            "Drop a GPX, shapefile (.zip), GeoJSON, or KML to set the location",
            type=up_types,
            key=f"{key}_shp",
        )
        if shp is not None:
            try:
                if shp.name.lower().endswith(".gpx"):
                    pts, wpts = gpx_points(shp.getvalue())
                    ss[tk] = pts
                    ss["gpx_waypoints"] = wpts
                    allp = pts + [(a, b) for a, b, _ in wpts]
                    if allp:
                        ss[pk_lat] = sum(p[0] for p in allp) / len(allp)
                        ss[pk_lon] = sum(p[1] for p in allp) / len(allp)
                        st.caption(f"{len(pts)} track points, {len(wpts)} waypoints loaded.")
                else:
                    la, lo = shapefile_centroid(shp)
                    ss[tk] = []
                    ss["gpx_waypoints"] = []
                    ss[pk_lat], ss[pk_lon] = la, lo
                    st.caption(f"Centroid from file: {la:.5f}, {lo:.5f}")
            except Exception as e:
                st.warning(f"Couldn't read that file: {e}")
    else:
        st.caption("Install geopandas or gpxpy to drop GIS files here.")

    q = st.text_input("Or search a place", key=f"{key}_q", placeholder="e.g. Grande Prairie, AB")
    if st.button("Find place", key=f"{key}_find") and q.strip():
        try:
            la, lo = geocode_place(q.strip())
            ss[pk_lat], ss[pk_lon] = la, lo
            ss[tk] = []
            ss["gpx_waypoints"] = []
        except Exception as e:
            st.warning(f"Not found: {e}")

    lat = st.number_input("Latitude", value=float(ss[pk_lat]), format="%.5f")
    lon = st.number_input("Longitude", value=float(ss[pk_lon]), format="%.5f")
    ss[pk_lat], ss[pk_lon] = lat, lon

    map_df = pd.DataFrame(
        [{"lat": a, "lon": b} for a, b in ss[tk]] + [{"lat": lat, "lon": lon}]
    )
    try:
        st.map(map_df, zoom=10)
    except Exception:
        st.map(map_df)
    return lat, lon

# =========================
# SETBACKS
# =========================
_SB_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}

def _sb_md(tok):
    p = tok.strip().split()
    return _SB_MONTHS[p[0][:3].lower()], int(p[1])

def _sb_parse_period(period):
    p = str(period).strip().lower()
    if "year" in p:
        return None
    a, b = str(period).split("-")
    return _sb_md(a), _sb_md(b)

def _sb_in_range(d, smd, emd):
    cur = (d.month, d.day)
    if smd <= emd:
        return smd <= cur <= emd
    return cur >= smd or cur <= emd

def sb_period_applies(period, win_start, win_end):
    try:
        rng = _sb_parse_period(period)
    except Exception:
        return False
    if rng is None:
        return True
    smd, emd = rng
    days = min((win_end - win_start).days, 366)
    for i in range(days + 1):
        if _sb_in_range(win_start + timedelta(days=i), smd, emd):
            return True
    return False

def sb_species_match(sel, cand):
    stop = {"and", "sites", "site", "nesting", "nest", "active", "the", "of", "or",
            "surrounding", "habitat", "breeding", "overwintering", "suitable", "den", "dens"}
    a = {w for w in re.findall(r"[a-z]+", str(sel).lower()) if w not in stop}
    b = {w for w in re.findall(r"[a-z]+", str(cand).lower()) if w not in stop}
    inter = a & b
    return len(inter) >= 1 and any(len(w) >= 4 for w in inter)

@st.cache_data(show_spinner=False)
def _load_nr_layer():
    if not GEO_OK:
        return None
    for fn in ["natural_regions.zip", "natural_regions.geojson", "natural_regions.json"]:
        if os.path.isfile(fn):
            try:
                g = gpd.read_file("zip://" + fn if fn.endswith(".zip") else fn)
                return g.to_crs(4326)
            except Exception:
                return None
    return None

def region_from_point(lat, lon):
    g = _load_nr_layer()
    if g is None:
        return None
    try:
        from shapely.geometry import Point as _P
        pt = _P(lon, lat)
        hit = g[g.contains(pt)]
        if hit.empty:
            return None
        col = next((c for c in ["NRNAME", "NSRNAME", "Region", "NATURAL_RE"] if c in g.columns), None)
        if not col:
            return None
        nr = str(hit.iloc[0][col]).lower()
        if "grass" in nr or "park" in nr:
            return "Prairie and Parkland"
        return "Boreal and Foothills"
    except Exception:
        return None

DISTURBANCE_DEFS = [
    ("Low", "Infrequent, no surface disturbance, short (hours). E.g. surveying, winter-only access roads, pipeline riser operation, powerline operation."),
    ("Medium", "Frequent, small habitat modification, long (days). E.g. seismic drilling, recreation trails."),
    ("High", "Frequent, permanent modification, long-term (years). E.g. pipeline/wellsite/road construction, rail, Class I/II access roads, airfields, housing, facilities, powerline construction, gravel pits."),
]

# =========================
# UI
# =========================
tab_plan, tab_ref, tab_gis, tab_map, tab_setbacks, tab_fwmis, tab_review, tab_photos = st.tabs(
    ["Field Plan", "Reference", "GIS Tools", "Map", "Setbacks", "FWMIS", "Review", "Photos"]
)

# ---- FIELD PLAN ----
with tab_plan:
    c1, c2 = st.columns(2)
    with c1:
        work = st.selectbox("Work type", ["Protocol survey", "Wildlife sweep", "Clubroot sampling"])
    survey = None
    if work == "Protocol survey":
        with c2:
            survey = st.selectbox("Survey", survey_types)

    loc_name = st.selectbox("Location", list(LOCATIONS.keys()))
    if LOCATIONS[loc_name] is None:
        lat, lon = location_picker("planloc")
    else:
        lat, lon = LOCATIONS[loc_name]

    d1, d2, d3 = st.columns(3)
    with d1:
        start = st.date_input("Start")
    with d2:
        end = st.date_input("End")
    with d3:
        day_hours = st.number_input("Hours per day", min_value=0.0, max_value=24.0, value=10.0, step=0.5,
                                    help="For meals: $20/meal. Up to 4 hrs = 1 meal, up to 8 hrs = 2 meals, "
                                         "up to 12 hrs = 3 meals.")
    if end >= start:
        _mt = meals_text(day_hours, (end - start).days + 1)
        if _mt:
            st.caption("Meals: " + _mt)

    with st.expander("Safety details"):
        s1, s2 = st.columns(2)
        with s1:
            vehicle = st.selectbox("Vehicle", ["AiM-owned", "Personal", "Rental", "None"])
            staff_type = st.selectbox("Staff type", ["Field", "Remote"])
            water_ice = st.selectbox("Water / ice work", ["None", "Water", "Ice"])
        with s2:
            drive_hr = st.number_input("Drive one-way (hr)", min_value=0.0, value=0.0, step=0.5)
            first_day = st.checkbox("First day of project")
            prime = st.checkbox("AiM is Prime Contractor")

    if end < start:
        st.warning("End date is before start date.")
    else:
        sections = build_plan(work, survey, loc_name, lat, lon, start, end,
                              vehicle, staff_type, water_ice, drive_hr, first_day, prime, day_hours)
        title = f"Field Plan - {survey or work}"
        header = [f"Work: {work}", f"Survey: {survey}" if survey else "",
                  f"Location: {loc_name}", f"Dates: {start:%b %d} to {end:%b %d, %Y}"]

        if DOCX_OK:
            st.download_button(
                "Download Word plan",
                build_docx(title, header, sections),
                file_name=f"field_plan_{start.isoformat()}.docx",
                mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        else:
            st.caption("Add python-docx to requirements.txt to enable the Word download.")

        tb, td, ta = st.tabs(["Before", "During", "After"])
        for tab, (name, blocks) in zip([tb, td, ta], sections):
            with tab:
                render_blocks(blocks)

# ---- REFERENCE ----
with tab_ref:
    ref = st.radio("Reference", ["Survey", "Sweep", "Clubroot", "Search"], horizontal=True)
    if ref == "Survey":
        render_browse(df, "ref_survey", get_photo)
    elif ref == "Sweep":
        if sweep_df is not None:
            render_browse(sweep_df, "ref_sweep")
        else:
            st.table(pd.DataFrame(SWEEP_INFO, columns=["", "Detail"]))
            st.caption("Source: Wildlife Sweep Protocols 2020 (sidebar).")
    elif ref == "Clubroot":
        st.table(pd.DataFrame(CLUBROOT_INFO, columns=["", "Detail"]))
        st.caption("Source: AiM Clubroot Sampling SOP (AB_C_E002).")
    else:
        query = st.text_input("Search all guidelines", placeholder="wind, sunset, egg searches, transect...")
        if query.strip():
            q = query.strip().lower()
            hits = []
            for field in fields:
                for s in survey_types:
                    value = get_value(field, s)
                    if value and q in value.lower():
                        hits.append((s, field, value))
            if hits:
                st.caption(f"{len(hits)} match(es)")
                for s, field, value in hits:
                    st.markdown(f"**{field}  ·  {s}**")
                    st.write(value)
                    st.divider()
            else:
                st.info("No matches.")

# ---- GIS TOOLS ----
with tab_gis:
    st.subheader("Footprint Buffer Tool")
    st.caption(
        "Upload a zipped shapefile footprint, choose the distance, then download a new zipped shapefile."
    )

    if not GEO_OK:
        st.warning("Install geopandas to enable GIS buffering.")
    else:
        footprint_file = st.file_uploader(
            "Drop footprint shapefile (.zip), GeoJSON, or KML",
            type=["zip", "geojson", "json", "kml"],
            key="gis_buffer_upload",
        )

        if footprint_file is not None:
            try:
                footprint_gdf = _read_gis_upload(footprint_file)

                area_text = ""
                try:
                    projected = footprint_gdf.to_crs(_best_utm_crs(footprint_gdf))
                    geom = (
                        projected.geometry.union_all()
                        if hasattr(projected.geometry, "union_all")
                        else projected.geometry.unary_union
                    )
                    area_text = f" | Footprint area: {geom.area / 10000:.2f} ha"
                except Exception:
                    pass

                st.success(
                    f"Loaded {len(footprint_gdf)} feature(s) | CRS: {footprint_gdf.crs}{area_text}"
                )
                if MAP_OK:
                    _len_txt = footprint_length(footprint_gdf)
                    if _len_txt:
                        st.info(_len_txt + " Longest path down the middle, side branches ignored.")

                c1, c2 = st.columns(2)

                with c1:
                    st.markdown("#### Wildlife sweep buffer")
                    sweep_buffer_m = st.number_input(
                        "Buffer distance (m)",
                        min_value=0.0,
                        value=100.0,
                        step=10.0,
                        key="sweep_buffer_m",
                    )
                    sweep_gdf = buffer_gdf(footprint_gdf, sweep_buffer_m)
                    sweep_zip = gdf_to_shapefile_zip(
                        sweep_gdf,
                        f"footprint_buffer_{int(sweep_buffer_m)}m",
                    )
                    st.download_button(
                        f"Download {sweep_buffer_m:g} m buffer",
                        sweep_zip,
                        file_name=f"footprint_buffer_{int(sweep_buffer_m)}m.zip",
                        mime="application/zip",
                        key="download_sweep_buffer",
                    )

                with c2:
                    st.markdown("#### FWMIS search footprint")
                    fwmis_buffer_m = st.number_input(
                        "Expansion distance (m)",
                        min_value=0.0,
                        value=1000.0,
                        step=100.0,
                        key="fwmis_buffer_m",
                    )
                    fwmis_gdf = buffer_gdf(footprint_gdf, fwmis_buffer_m)
                    fwmis_zip = gdf_to_shapefile_zip(
                        fwmis_gdf,
                        f"fwmis_search_{int(fwmis_buffer_m)}m",
                    )
                    st.download_button(
                        f"Download FWMIS +{fwmis_buffer_m:g} m footprint",
                        fwmis_zip,
                        file_name=f"fwmis_search_{int(fwmis_buffer_m)}m.zip",
                        mime="application/zip",
                        key="download_fwmis_buffer",
                    )

                st.info(
                    "Both outputs dissolve the uploaded footprint first, then expand outward by the selected distance."
                )

                st.markdown("#### Add buffer to original")
                st.caption("Keeps your original features and adds the buffer to the same download.")
                b1, b2, b3 = st.columns([1, 1, 1])
                add_buf_m = b1.number_input("Buffer distance (m)", min_value=1.0, value=100.0,
                                            step=10.0, key="add_buf_m")
                add_dissolve = b2.checkbox("Merge into one buffer", value=True, key="add_buf_dissolve",
                                           help="Off = each feature gets its own buffer and keeps its attributes.")
                add_ring = b3.checkbox("Buffer ring only", value=False, key="add_buf_ring",
                                       help="Cuts the original area out of the buffer, so the buffer is just the band around it.")
                layers, combined_ok = buffer_with_original(footprint_gdf, add_buf_m, add_dissolve, add_ring)
                src_base = re.sub(r"[^A-Za-z0-9_-]+", "_", os.path.splitext(footprint_file.name)[0]).strip("_") or "footprint"
                if combined_ok:
                    out_zip = gdfs_to_shapefile_zip({f"{src_base}_with_{int(add_buf_m)}m_buffer": layers["combined"]})
                    st.caption("One shapefile: the 'layer' field marks original vs buffer.")
                else:
                    out_zip = gdfs_to_shapefile_zip({
                        src_base: layers["original"],
                        f"{src_base}_buffer_{int(add_buf_m)}m": layers["buffer"],
                    })
                    st.caption("Points or lines can't share a shapefile with polygons, so the zip holds "
                               "the original and the buffer as two shapefiles.")
                st.download_button(
                    f"Download original + {add_buf_m:g} m buffer",
                    out_zip,
                    file_name=f"{src_base}_with_{int(add_buf_m)}m_buffer.zip",
                    mime="application/zip",
                    key="download_add_buffer",
                )

            except Exception as e:
                st.error(f"Couldn't process footprint: {e}")

    st.divider()
    st.subheader("Convert format")
    st.caption("Drop a shapefile (.zip), KML, KMZ, GeoJSON, or GPX and download it in another format.")
    if not GEO_OK:
        st.warning("Install geopandas to enable conversion.")
    else:
        conv_file = st.file_uploader(
            "File to convert",
            type=["zip", "kml", "kmz", "geojson", "json", "gpx"],
            key="conv_up",
        )
        if conv_file is not None:
            try:
                cgdf = _read_any_gis(conv_file)
                st.success(f"Loaded {len(cgdf)} feature(s). CRS: {cgdf.crs}")
                out_fmt = st.selectbox(
                    "Convert to",
                    ["Shapefile (.zip)", "GeoJSON", "KML", "KMZ", "GPX"],
                    key="conv_fmt",
                )
                base = re.sub(r"[^A-Za-z0-9_-]+", "_", os.path.splitext(conv_file.name)[0]).strip("_") or "converted"
                if out_fmt.startswith("Shapefile"):
                    data = gdf_to_shapefile_zip(cgdf, base); fn = base + ".zip"; mime = "application/zip"
                elif out_fmt == "GeoJSON":
                    data = _gdf_to_geojson_bytes(cgdf); fn = base + ".geojson"; mime = "application/geo+json"
                elif out_fmt == "KML":
                    data = _gdf_to_kml_bytes(cgdf); fn = base + ".kml"; mime = "application/vnd.google-earth.kml+xml"
                elif out_fmt == "KMZ":
                    data = _gdf_to_kmz_bytes(cgdf); fn = base + ".kmz"; mime = "application/vnd.google-earth.kmz"
                else:
                    data = _gdf_to_gpx_bytes(cgdf); fn = base + ".gpx"; mime = "application/gpx+xml"
                st.download_button(f"Download {out_fmt}", data, file_name=fn, mime=mime, key="conv_dl")
            except Exception as e:
                st.error(f"Couldn't convert: {e}")

    st.divider()
    st.subheader("Merge files")
    st.caption("Drop two or more GIS files (shapefile .zip or loose .shp/.dbf/.shx/.prj, KML, KMZ, GPX, "
               "GeoJSON, GeoPackage) and download them as one file. A 'source' field shows which file each "
               "feature came from.")
    if not GEO_OK:
        st.warning("Install geopandas to enable merging.")
    else:
        merge_files = st.file_uploader("Files to merge", accept_multiple_files=True, key="merge_up")
        if merge_files:
            parts, problems = [], []
            if MAP_OK:
                import maptools as _mt
                groups, lonely = _mt._group_uploads(merge_files)
                if lonely:
                    problems.append("Shapefile parts without a .shp: " + ", ".join(lonely))
                for nm, data, side in groups:
                    try:
                        for lab, g, _cl, _area in _mt._read_any(nm, data, side):
                            parts.append((lab, g))
                    except Exception as e:
                        problems.append(f"{nm}: {e}")
            else:
                for f in merge_files:
                    try:
                        parts.append((f.name, _read_any_gis(f)))
                    except Exception as e:
                        problems.append(f"{f.name}: {e}")
            for p in problems:
                st.warning(p)
            if parts:
                summary = pd.DataFrame([{"File": lab, "Features": len(g),
                                         "Type": ", ".join(sorted(set(g.geom_type.dropna())))} for lab, g in parts])
                st.dataframe(summary, hide_index=True, use_container_width=True)
                try:
                    frames = []
                    for lab, g in parts:
                        g = g.set_crs(4326) if g.crs is None else g.to_crs(4326)
                        g = g[g.geometry.notna() & ~g.geometry.is_empty].copy()
                        g.insert(0, "source", lab)
                        frames.append(g)
                    merged = gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), geometry="geometry", crs=4326)
                    m1, m2 = st.columns([2, 1])
                    merge_fmt = m1.selectbox("Download as", ["Shapefile (.zip)", "KMZ", "KML", "GeoJSON", "GPX"],
                                             key="merge_fmt")
                    merge_dis = m2.checkbox("Dissolve into one shape", value=False, key="merge_dissolve",
                                            help="Joins all shapes of the same type (all polygons, all lines, "
                                                 "all points) into one feature each. Attributes are dropped.")
                    fam = merged.geom_type.str.replace("Multi", "", regex=False)
                    if merge_dis:
                        rows = []
                        for t in ("Polygon", "LineString", "Point"):
                            sub = merged[fam == t]
                            if len(sub):
                                geom = (sub.geometry.union_all() if hasattr(sub.geometry, "union_all")
                                        else sub.geometry.unary_union)
                                rows.append({"source": "merged", "name": f"merged {t.lower()}s", "geometry": geom})
                        merged = gpd.GeoDataFrame(rows, geometry="geometry", crs=4326)
                        fam = merged.geom_type.str.replace("Multi", "", regex=False)
                    st.success(f"Merged {len(parts)} layer(s) into {len(merged)} feature(s).")
                    if merge_fmt.startswith("Shapefile"):
                        kinds = [t for t in ("Polygon", "LineString", "Point") if (fam == t).any()]
                        label = {"Polygon": "polygons", "LineString": "lines", "Point": "points"}
                        if len(kinds) == 1:
                            mdata = gdf_to_shapefile_zip(merged, "merged")
                        else:
                            mdata = gdfs_to_shapefile_zip({f"merged_{label[k]}": merged[fam == k] for k in kinds})
                            st.caption("A shapefile holds only one shape type, so the zip has one shapefile each for "
                                       + ", ".join(label[k] for k in kinds) + ".")
                        mfn, mmime = "merged.zip", "application/zip"
                    elif merge_fmt == "KMZ":
                        mdata, mfn, mmime = _gdf_to_kmz_bytes(merged), "merged.kmz", "application/vnd.google-earth.kmz"
                    elif merge_fmt == "KML":
                        mdata, mfn, mmime = (_gdf_to_kml_bytes(merged), "merged.kml",
                                             "application/vnd.google-earth.kml+xml")
                    elif merge_fmt == "GeoJSON":
                        mdata, mfn, mmime = _gdf_to_geojson_bytes(merged), "merged.geojson", "application/geo+json"
                    else:
                        mdata, mfn, mmime = _gdf_to_gpx_bytes(merged), "merged.gpx", "application/gpx+xml"
                    st.download_button(f"Download merged {merge_fmt}", mdata, file_name=mfn, mime=mmime,
                                       key="merge_dl", type="primary")
                except Exception as e:
                    st.error(f"Couldn't merge: {e}")

# ---- MAP ----
with tab_map:
    if MAP_OK:
        try:
            render_map()
        except Exception as e:
            st.error(f"Map error: {e}")
    else:
        st.subheader("Map")
        st.info("To enable this tab, add maptools.py to the app folder and add folium and "
                "streamlit-folium to requirements.txt.")

# ---- SETBACKS ----
with tab_setbacks:
    st.subheader("Wildlife setbacks")
    if SB_AB is None:
        st.info("Add Setbacks.xlsx (sheets: AB_Regional, Federal, Zones) to the app folder.")
    else:
        region = st.radio(
            "Natural region",
            ["Prairie and Parkland", "Boreal and Foothills"],
            horizontal=True,
        )
        with st.expander("Auto-detect region from a point"):
            st.caption("Needs natural_regions.zip (AB Natural Regions layer) in the app folder.")
            ac1, ac2 = st.columns(2)
            with ac1:
                alat = st.number_input("Latitude", value=51.05, format="%.5f", key="sb_lat")
            with ac2:
                alon = st.number_input("Longitude", value=-114.07, format="%.5f", key="sb_lon")
            if st.button("Detect region"):
                r = region_from_point(alat, alon)
                if r:
                    st.success(f"Point is in: {r}")
                else:
                    st.warning("Couldn't detect (layer missing or point outside Alberta). Pick manually.")

        ab_reg = SB_AB[SB_AB["Region"] == region]
        species = st.selectbox("Species", sorted(ab_reg["Species"].unique()))
        feats = sorted(ab_reg[ab_reg["Species"] == species]["Feature"].unique())
        feature = st.selectbox("Feature", feats)

        dc1, dc2 = st.columns(2)
        with dc1:
            cstart = st.date_input("Construction start", key="sb_start")
        with dc2:
            cend = st.date_input("Construction end", key="sb_end")
        if cend < cstart:
            cend = cstart

        st.markdown(f"**Alberta regional ({region})**")
        rows = ab_reg[(ab_reg["Species"] == species) & (ab_reg["Feature"] == feature)]
        disp, applied = [], None
        for _, r in rows.iterrows():
            ap = sb_period_applies(r["Period"], cstart, cend)
            if ap and applied is None:
                applied = r
            disp.append({"Period": r["Period"], "Low": r["Low"], "Med": r["Med"],
                         "High": r["High"], "Applies": "yes" if ap else ""})
        st.table(pd.DataFrame(disp))
        if applied is not None:
            st.success(f"For your dates: Low {applied['Low']} | Med {applied['Med']} | High {applied['High']} m")

        st.markdown("**Federal (Environment Canada)**")
        fed_rows = SB_FED[SB_FED["Species"].apply(lambda s: sb_species_match(species, s))]
        if fed_rows.empty:
            st.caption("No federal setback listed for this species.")
        else:
            fdisp = []
            for _, r in fed_rows.iterrows():
                ap = sb_period_applies(r["Period"], cstart, cend)
                fdisp.append({"Species": r["Species"], "Period": r["Period"], "Low": r["Low"],
                              "Med": r["Med"], "High": r["High"], "Applies": "yes" if ap else ""})
            st.table(pd.DataFrame(fdisp))

        st.markdown("**Mapped species zones / conditions**")
        z_rows = SB_ZONES[SB_ZONES["Species"].apply(lambda s: sb_species_match(species, s))]
        if z_rows.empty:
            st.caption("No mapped-zone conditions listed for this species.")
        else:
            for _, r in z_rows.iterrows():
                st.markdown(f"*{r['Species']} (Condition {r['Condition']})*")
                st.write(r["Conditions"])

        with st.expander("Disturbance level definitions"):
            for lvl, txt in DISTURBANCE_DEFS:
                st.markdown(f"**{lvl}:** {txt}")

        st.caption("Verify all values against the source tables before field use.")

# ---- FWMIS ----
with tab_fwmis:
    if FWMIS_OK:
        render_fwmis()
    else:
        st.subheader("FWMIS Loadform Builder")
        st.info("To enable this tab, add fwmis.py and fwmis_loadform_app.py to the app folder, "
                "and add lxml to requirements.txt.")

# ---- REVIEW ----
with tab_review:
    if REVIEW_OK:
        try:
            render_review()
        except Exception as e:
            st.error(f"Review tab error: {e}")
    else:
        st.subheader("Final Review Checklist")
        st.info("To enable this tab, add review.py to the app folder.")

# ---- PHOTOS ----
with tab_photos:
    st.subheader("Photos")

    if OCR_LIBS:
        with st.expander("Caption a photo (type text onto the bottom-left)"):
            cf = st.file_uploader("Photo", type=["jpg", "jpeg", "png", "heic", "heif"], key="cap_up")
            cap = st.text_input("Bottom-left caption", key="cap_text")
            cco = st.text_input("Bottom-right line 1 (e.g. 50.934N 113.963W)", key="cap_coord")
            cwh = st.text_input("Bottom-right line 2 (e.g. date)", key="cap_when")
            if cf is not None and st.button("Add caption", key="cap_btn"):
                out = caption_photo(cf.getvalue(), cap.strip(), cco.strip(), cwh.strip())
                st.image(out)
                st.download_button(
                    "Download captioned photo", out,
                    file_name="captioned.jpg", mime="image/jpeg", key="cap_dl",
                )
    st.divider()

    st.caption("Reads the label in each photo, pre-fills a name and date, you fix any misses, then download a zip sorted by date. Free, runs on your machine.")

    if not OCR_LIBS:
        st.info("Add pillow, pillow-heif, and pytesseract to requirements.txt to enable this.")
    elif not _tesseract_ok():
        st.warning(
            "Tesseract isn't installed. On Streamlit Cloud add a packages.txt containing 'tesseract-ocr'. "
            "On Windows install the UB Mannheim build, then restart the app."
        )
    else:
        mode_label = st.radio(
            "Text location",
            ["Bottom banner (Context Camera)", "Whole photo"],
            horizontal=True,
        )
        mode = "banner" if mode_label.startswith("Bottom") else "whole"
        band = 0.08

        up = st.file_uploader(
            "Upload photos or zip files",
            type=["jpg", "jpeg", "png", "heic", "heif", "zip"],
            accept_multiple_files=True,
            key="photo_up",
        )
        if up:
            IMG_EXT = (".jpg", ".jpeg", ".png", ".heic", ".heif")
            items = []
            for f in up:
                if f.name.lower().endswith(".zip"):
                    src = f.name[:-4]
                    try:
                        with zipfile.ZipFile(io.BytesIO(f.getvalue())) as z:
                            for info in z.infolist():
                                nm = info.filename
                                base = nm.split("/")[-1]
                                if info.is_dir() or "__MACOSX" in nm or base.startswith("."):
                                    continue
                                if nm.lower().endswith(IMG_EXT):
                                    items.append((base, z.read(info), src))
                    except Exception as e:
                        st.error(f"{f.name}: {e}")
                else:
                    items.append((f.name, f.getvalue(), None))

            if not items:
                st.info("No images found in the upload.")
            else:
                with st.spinner(f"Reading {len(items)} photos..."):
                    with ThreadPoolExecutor(max_workers=4) as ex:
                        results = list(ex.map(lambda it: ocr_photo(it[1], mode, band), items))
                rows = [
                    {"File": items[i][0], "Label": results[i][0], "Date": results[i][1]}
                    for i in range(len(items))
                ]

                if st.checkbox("Auto-fix odd labels using the rest of the batch", value=True) and len(rows) > 1:
                    fixed = clean_labels([r["Label"] for r in rows])
                    for r, fl in zip(rows, fixed):
                        r["Label"] = fl

                wps = st.session_state.get("gpx_waypoints", [])
                if wps and st.checkbox("Name photos from nearest GPX waypoint (uses photo GPS)", value=False):
                    for pos, (nm, data, _s) in enumerate(items):
                        gps = _exif_gps(data)
                        if not gps:
                            continue
                        best, bestd = None, 1e12
                        for wlat, wlon, wname in wps:
                            dd = _dist_m(gps, (wlat, wlon))
                            if dd < bestd:
                                bestd, best = dd, wname
                        if best and bestd <= 100:
                            rows[pos]["Label"] = f"{_safe(best)}_{rows[pos]['Label']}"

                st.caption("Check the label and date, edit anything the OCR got wrong.")
                edited = st.data_editor(
                    pd.DataFrame(rows),
                    use_container_width=True,
                    num_rows="fixed",
                    key="photo_editor",
                    column_config={
                        "File": st.column_config.TextColumn(disabled=True),
                        "Label": st.column_config.TextColumn(),
                        "Date": st.column_config.TextColumn(help="YYYY-MM-DD. Blank goes to a 'nodate' folder."),
                    },
                )

                zip_sources = {s for _, _, s in items if s}
                multi = len(zip_sources) >= 2
                used = set()
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
                    for pos, (_, r) in enumerate(edited.iterrows()):
                        src = items[pos][2]
                        date = str(r["Date"]).strip() or "nodate"
                        label = _safe(r["Label"])
                        if multi and src:
                            srcf = re.sub(r'[\\/:*?"<>|]+', "_", src).strip() or "zip"
                            folder = f"{srcf}/{date}"
                        else:
                            folder = date
                        base = f"{folder}/{label}"
                        name = base + ".jpg"
                        k = 2
                        while name in used:
                            name = f"{base}_{k}.jpg"
                            k += 1
                        used.add(name)
                        z.writestr(name, _jpeg_cached(items[pos][1]))
                st.download_button(
                    "Download zip", buf.getvalue(),
                    file_name="photos_by_date.zip", mime="application/zip",
                )
