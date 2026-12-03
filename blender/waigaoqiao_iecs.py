"""Read Waigaoqiao IECS vector layers and project WGS84 to local metres."""

from __future__ import annotations

from collections.abc import Iterator
from itertools import zip_longest
import json
import math
from pathlib import Path
import struct


Point = tuple[float, float]
Feature = tuple[dict[str, str], list[list[Point]]]
SUPPORTED_SHAPE_TYPES = {3, 5}  # PolyLine and Polygon
WGS84_SEMIMAJOR_AXIS = 6378137.0
WGS84_FLATTENING = 1.0 / 298.257223563
WGS84_ECCENTRICITY_SQUARED = WGS84_FLATTENING * (2.0 - WGS84_FLATTENING)


def _decode_dbf(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("gb18030")


def _dbf_records(path: Path) -> Iterator[dict[str, str] | None]:
    data = path.read_bytes()
    if len(data) < 33:
        raise ValueError(f"Truncated DBF header in {path}")
    records, header_size, record_size = struct.unpack_from("<IHH", data, 4)
    if (
        header_size < 33
        or (header_size - 33) % 32
        or data[header_size - 1 : header_size] != b"\r"
        or header_size + records * record_size > len(data)
    ):
        raise ValueError(f"Invalid DBF header or record count in {path}")

    fields = []
    offset = 1
    for index in range(32, header_size - 1, 32):
        name = _decode_dbf(data[index : index + 11].split(b"\0", 1)[0])
        width = data[index + 16]
        fields.append((name, offset, width))
        offset += width
    if offset != record_size:
        raise ValueError(f"DBF fields do not match the record size in {path}")

    for index in range(records):
        start = header_size + index * record_size
        flag = data[start : start + 1]
        if flag == b"*":
            yield None
            continue
        if flag != b" ":
            raise ValueError(f"Invalid DBF record flag in {path}, row {index + 1}")
        yield {
            name: _decode_dbf(data[start + offset : start + offset + width].strip(b" \0"))
            for name, offset, width in fields
        }


def _shp_records(path: Path) -> Iterator[list[list[Point]]]:
    data = memoryview(path.read_bytes())
    if len(data) < 100:
        raise ValueError(f"Truncated shapefile header in {path}")
    file_code = struct.unpack_from(">i", data)[0]
    declared_size = struct.unpack_from(">i", data, 24)[0] * 2
    version, shape_type = struct.unpack_from("<2i", data, 28)
    if file_code != 9994 or version != 1000 or declared_size != len(data):
        raise ValueError(f"Invalid shapefile header or file length in {path}")
    if shape_type not in SUPPORTED_SHAPE_TYPES:
        raise ValueError(f"Unsupported shapefile type {shape_type} in {path}")

    offset = 100
    while offset < len(data):
        if len(data) - offset < 8:
            raise ValueError(f"Truncated shapefile record header in {path}")
        number, words = struct.unpack_from(">2i", data, offset)
        start = offset + 8
        offset = start + 2 * words
        if words < 2 or offset > len(data):
            raise ValueError(f"Invalid shapefile record size in {path}, row {number}")
        payload = data[start:offset]
        record_type = struct.unpack_from("<i", payload)[0]
        if record_type == 0 and len(payload) == 4:
            yield []
            continue
        if record_type != shape_type or len(payload) < 44:
            raise ValueError(f"Invalid shapefile record type in {path}, row {number}")

        part_count, point_count = struct.unpack_from("<2i", payload, 36)
        points_offset = 44 + 4 * part_count
        if part_count < 1 or point_count < part_count or points_offset + 16 * point_count != len(payload):
            raise ValueError(f"Invalid shapefile part or point count in {path}, row {number}")
        starts = [*struct.unpack_from(f"<{part_count}i", payload, 44), point_count]
        part_ranges = list(zip(starts[:-1], starts[1:]))
        if starts[0] != 0 or any(first >= last for first, last in part_ranges):
            raise ValueError(f"Invalid shapefile part offsets in {path}, row {number}")
        points = list(struct.iter_unpack("<2d", payload[points_offset:]))
        yield [points[first:last] for first, last in part_ranges]


def shapefile_features(path: str | Path) -> Iterator[Feature]:
    """Yield DBF attributes and source-order lon/lat lines or rings from a shapefile."""
    path = Path(path)
    shapes = _shp_records(path)
    records = _dbf_records(path.with_suffix(".dbf"))
    missing = object()
    for parts, properties in zip_longest(shapes, records, fillvalue=missing):
        if parts is missing or properties is missing:
            raise ValueError(f"SHP and DBF record counts do not match in {path}")
        if properties is not None:
            yield properties, parts


def geojson_features(path: str | Path) -> Iterator[Feature]:
    """Yield attributes and source-order lon/lat lines or rings from a GeoJSON collection."""
    path = Path(path)
    raw = path.read_bytes()
    try:
        content = json.loads(raw.decode("utf-8-sig"))
    except UnicodeDecodeError:
        content = json.loads(raw.decode("gb18030"))
    if content.get("type") != "FeatureCollection":
        raise ValueError(f"Expected a GeoJSON FeatureCollection in {path}")

    for feature in content["features"]:
        properties = {
            key: str(value) if value is not None else ""
            for key, value in (feature["properties"] or {}).items()
        }
        geometry = feature["geometry"]
        if geometry is None:
            yield properties, []
            continue
        geometry_type = geometry["type"]
        coordinates = geometry["coordinates"]
        if geometry_type == "LineString":
            parts = [coordinates]
        elif geometry_type in {"MultiLineString", "Polygon"}:
            parts = coordinates
        elif geometry_type == "MultiPolygon":
            parts = [ring for polygon in coordinates for ring in polygon]
        else:
            raise ValueError(f"Unsupported GeoJSON geometry {geometry_type} in {path}")
        yield properties, [[(float(point[0]), float(point[1])) for point in part] for part in parts]


def _ecef(longitude: float, latitude: float) -> tuple[float, float, float]:
    cosine_latitude = math.cos(latitude)
    sine_latitude = math.sin(latitude)
    normal = WGS84_SEMIMAJOR_AXIS / math.sqrt(1.0 - WGS84_ECCENTRICITY_SQUARED * sine_latitude**2)
    return (
        normal * cosine_latitude * math.cos(longitude),
        normal * cosine_latitude * math.sin(longitude),
        normal * (1.0 - WGS84_ECCENTRICITY_SQUARED) * sine_latitude,
    )


class LocalENU:
    """Convert WGS84 lon/lat in degrees to east/north metres at a WGS84 origin."""

    def __init__(self, lon: float, lat: float):
        longitude, latitude = math.radians(lon), math.radians(lat)
        self._origin = _ecef(longitude, latitude)
        sin_lon, cos_lon = math.sin(longitude), math.cos(longitude)
        sin_lat, cos_lat = math.sin(latitude), math.cos(latitude)
        self._east = (-sin_lon, cos_lon, 0.0)
        self._north = (-sin_lat * cos_lon, -sin_lat * sin_lon, cos_lat)

    def __call__(self, point: Point) -> Point:
        geocentric = _ecef(math.radians(point[0]), math.radians(point[1]))
        x, y, z = (coord - origin for coord, origin in zip(geocentric, self._origin))
        ex, ey, _ = self._east
        nx, ny, nz = self._north
        return x * ex + y * ey, x * nx + y * ny + z * nz
