"""Solar position at the Waigaoqiao survey origin (+X east, +Y north)."""
from calendar import isleap
from datetime import datetime, timedelta, timezone
import math


# Same WGS84 origin as build_waigaoqiao_ground.py, without importing Kit.
LONGITUDE, LATITUDE = 121.6457, 31.3348
PORT_ZONE = timezone(timedelta(hours=8))


def port_now():
    return datetime.now(PORT_ZONE).replace(second=0, microsecond=0)


def sun_angles(day, hour):
    """Return geometric elevation and USD Z rotation, in degrees.

    NOAA fractional-year approximation, with east-positive longitude.
    https://gml.noaa.gov/grad/solcalc/solareqns.PDF
    """
    days = 366 if isleap(day.year) else 365
    gamma = math.tau * (day.timetuple().tm_yday - 1 + (hour - 12) / 24) / days
    c, s = math.cos(gamma), math.sin(gamma)
    c2, s2 = math.cos(2 * gamma), math.sin(2 * gamma)
    minutes = 229.18 * (.000075 + .001868*c - .032077*s - .014615*c2 - .040849*s2)
    declination = (.006918 - .399912*c + .070257*s - .006758*c2 + .000907*s2
                   - .002697*math.cos(3 * gamma) + .00148*math.sin(3 * gamma))
    offset = minutes + 4 * LONGITUDE - PORT_ZONE.utcoffset(None).total_seconds() / 60
    angle = math.radians(15 * (hour - 12) + offset / 4)
    lat = math.radians(LATITUDE)
    horizontal = math.cos(declination) * math.cos(angle)
    up = math.sin(lat) * math.sin(declination) + math.cos(lat) * horizontal
    east = -math.cos(declination) * math.sin(angle)
    south = math.sin(lat) * horizontal - math.cos(lat) * math.sin(declination)
    # DistantLight emits along -Z. After rotateX(90 - elevation), its
    # source lies toward -Y (south) before the final rotation around Z.
    return math.degrees(math.asin(up)), math.degrees(math.atan2(east, south))
