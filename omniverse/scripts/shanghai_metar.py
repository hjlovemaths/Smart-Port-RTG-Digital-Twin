"""Read Shanghai surface observations from NOAA's Aviation Weather Center."""
from dataclasses import dataclass
import json
import math
import re
import time
from urllib.request import Request, urlopen


MAX_AGE = 5400
_URL = "https://aviationweather.gov/api/data/metar?ids=ZSPD,ZSSS&format=json"
_MAX_BYTES = 64 * 1024
_COVER = {"CAVOK": 0., "CLR": 0., "SKC": 0., "NCD": 0., "NSC": 0.,
          "FEW": .1875, "SCT": .4375, "BKN": .75, "OVC": 1., "OVX": 1., "VV": 1.}
_PRECIP = re.compile(r"([-+]?)(TS|SH|FZ)?((?:RA|DZ|SN|SG|PL|GR|GS|UP)+)")
_OTHER = {"FG": "雾", "FZFG": "冻雾", "MIFG": "浅雾", "BCFG": "局部雾", "PRFG": "局部雾",
          "BR": "轻雾", "HZ": "霾", "FU": "烟", "TS": "雷暴", "DU": "浮尘", "SA": "扬沙"}


@dataclass(frozen=True)
class Observation:
    station: str
    observed_at: int
    label: str
    rain: str | None
    cloud: float
    visibility_m: float
    wind_mps: float
    snow: str | None = None


def _weather(groups, cloud):
    label = "晴" if cloud == 0 else "少云" if cloud < .3 else "多云" if cloud < 1 else "阴"
    for group in groups:
        label = _OTHER.get(group, label)
    precipitation = [match.groups() for group in groups if (match := _PRECIP.fullmatch(group))]
    # Snow takes precedence for mixed events, including separate RA and SN groups.
    # Grades describe visual intensity, not a measured daily accumulation.
    grades = {"-": "light", "": "medium", "+": "heavy"}
    for sign, descriptor, types in precipitation:
        if "SN" not in types and "SG" not in types:
            continue
        shower = descriptor in ("TS", "SH")
        grade = "torrential" if shower and sign == "+" else grades[sign]
        if any("RA" in code or "DZ" in code for _, _, code in precipitation):
            return "雨夹雪", None, grade
        if shower:
            label = "雷阵雪" if descriptor == "TS" else "阵雪"
            return ("强" + label if sign == "+" else label), None, grade
        if types == "SG":
            return "米雪", None, "light"
        return {"-": "小雪", "": "中雪", "+": "大雪"}[sign], None, grade
    for sign, descriptor, types in precipitation:
        if "RA" not in types and "DZ" not in types:
            label = {"GR": "冰雹", "GS": "小冰雹", "PL": "冰粒"}.get(types[:2], "降水")
            continue
        if descriptor in ("TS", "SH") and sign == "+":
            return ("强雷阵雨" if descriptor == "TS" else "强阵雨"), "torrential", None
        grade = grades[sign]
        if descriptor == "FZ":
            return "冻雨", grade, None
        if descriptor == "TS":
            return "雷阵雨", "light" if sign == "-" else "heavy", None
        if descriptor == "SH":
            return "阵雨", grade, None
        if "RA" not in types:
            return "毛毛雨", "medium" if sign == "+" else "light", None
        return {"-": "小雨", "": "中雨", "+": "大雨"}[sign], grade, None
    return label, None, None


def _number(value):
    if isinstance(value, bool):
        raise ValueError("Invalid METAR number")
    value = float(value)
    if not math.isfinite(value) or value < 0:
        raise ValueError("Invalid METAR number")
    return value


def _report(record, now):
    stamp = _number(record["obsTime"])
    if not stamp.is_integer() or not -300 <= now - stamp <= MAX_AGE:
        raise ValueError("Observation outside the current time window")
    # Do not interpret a trend forecast, remarks or nearby storms as local rain.
    current = re.split(r"\b(?:BECMG|TEMPO|NOSIG|RMK)\b", record.get("rawOb") or "", maxsplit=1)[0].split()
    groups = (record.get("wxString") or "").split() or current
    codes = [record.get("cover"), *(group[:3] for group in current)]
    codes.extend(layer.get("cover") for layer in record.get("clouds") or [] if isinstance(layer, dict))
    cavok = "CAVOK" in current or "CAVOK" in codes or record.get("visib") == "CAVOK"
    cloud = max((_COVER[c] for c in codes if c in _COVER), default=0. if cavok else None)
    if cloud is None:
        raise ValueError("Missing cloud coverage")
    # AWC JSON reports statute miles and knots even for a metric raw report.
    visibility = 10000. if cavok else _number(str(record["visib"]).removesuffix("+")) * 1609.344
    if not math.isfinite(visibility):
        raise ValueError("Invalid visibility")
    wind = min(20., _number(record["wspd"]) * 1852 / 3600)
    label, rain, snow = _weather(groups, cloud)
    return Observation(record["icaoId"], int(stamp), label, rain, cloud, visibility, wind, snow)


def decode(records, now):
    """Prefer the newest valid Pudong report, falling back to Hongqiao."""
    if not isinstance(records, list):
        raise ValueError("Expected a METAR array")
    latest = {}
    for record in records:
        if not isinstance(record, dict) or record.get("icaoId") not in ("ZSPD", "ZSSS"):
            continue
        try:
            obs = _report(record, now)
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
            continue
        if obs.station not in latest or obs.observed_at > latest[obs.station].observed_at:
            latest[obs.station] = obs
    if not latest:
        raise ValueError("No current Shanghai METAR available")
    return latest.get("ZSPD") or latest["ZSSS"]


def fetch():
    """Blocking I/O for the weather worker. Never call from the Kit update loop."""
    request = Request(_URL, headers={"User-Agent": "SmartPort-RTG-DigitalTwin/1.0",
                                    "Accept": "application/json"})
    with urlopen(request, timeout=6) as response:
        data = response.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES:
        raise ValueError("Oversized METAR response")
    return decode(json.loads(data), time.time())
