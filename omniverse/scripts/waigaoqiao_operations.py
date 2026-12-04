"""Recognize survey-backed RTG work lanes and fit project tire envelopes."""

from dataclasses import dataclass
from math import ceil, floor, hypot
from statistics import median

WHEEL_GAUGE_M = 18.35
WHEEL_WIDTH_M = 0.3833
PAINT_WIDTH_M = 0.12
PAINT_GAP_M = 0.07
TIRE_EDGE_CLEARANCE_M = 0.08
WHEEL_ROAD_CLEARANCE_M = 0.12
FIXED_GEAR_CLEARANCE_HEIGHT_M = 4.5
FIXED_GEAR_ENVELOPE_M = 1.5933
STACK_CLEARANCE_M = 0.19
STACK_ROW_COUNT = 6
STACK_ROW_PITCH_M = 1.506287
STACK_CONTAINER_WIDTH_M = 1.369287
STACK_ROWS_ENVELOPE_WIDTH_M = STACK_CONTAINER_WIDTH_M + (STACK_ROW_COUNT - 1) * STACK_ROW_PITCH_M
STACK_CORNER_ACROSS_M = 0.42
STACK_CORNER_INSET_M = 0.105
STACK_CORNER_CLEAR_WIDTH_M = 9.10
NUMBER_BAND_WIDTH_FRACTION = 0.25
NUMBER_BAND_DIVIDER_CLEARANCE_M = 0.255
MAX_LANE_CURVATURE_M = 0.72
LANE_END_MARGIN_M = 3.0
# The ordinary project tires reach 3.63 m from their gantry center.
GANTRY_WHEELGROUP_HALF_LENGTH_M = 3.829117185
GANTRY_STOP_MARGIN_M = 0.12
CAD_YARD = "15"
CAD_WHEEL_GAUGE_M = 23.470
CAD_WHEEL_WIDTH_M = 0.520
CAD_ROAD_INWARD_M = 1.215
CAD_BOX_INWARD_M = 0.640
CAD_ROAD_OUTWARD_M = 1.6965
CAD_BOX_OUTWARD_M = 1.3965
CAD_WHEELGROUP_HALF_LENGTH_M = 5.750
CAD_BODY_HALF_LENGTH_M = 6.124
OPS_GUIDE_PAINT = "CFAC48"
OPS_ASPHALT = "5B6468"
OPS_STACK_PAVING = "8B9188"


@dataclass(frozen=True)
class RunningGear:
    gauge: float
    wheel_width: float
    half_length: float
    road_inward: float
    box_inward: float
    road_outward: float = 0.0
    box_outward: float = 0.0
    body_half_length: float = 0.0
    lane_end_reserve: float = LANE_END_MARGIN_M

    @property
    def inner_stripe(self):
        return self.wheel_width / 2 + TIRE_EDGE_CLEARANCE_M + PAINT_WIDTH_M / 2

    @property
    def outer_stripe(self):
        return self.inner_stripe + PAINT_WIDTH_M + PAINT_GAP_M

    @property
    def paint_envelope(self):
        return self.outer_stripe + PAINT_WIDTH_M / 2

    @property
    def end_clearance(self):
        return max(self.half_length, self.body_half_length) + GANTRY_STOP_MARGIN_M


STANDARD_GEAR = RunningGear(WHEEL_GAUGE_M, WHEEL_WIDTH_M, GANTRY_WHEELGROUP_HALF_LENGTH_M,
                            FIXED_GEAR_ENVELOPE_M, FIXED_GEAR_ENVELOPE_M)
CAD_GEAR = RunningGear(CAD_WHEEL_GAUGE_M, CAD_WHEEL_WIDTH_M, CAD_WHEELGROUP_HALF_LENGTH_M,
                       CAD_ROAD_INWARD_M, CAD_BOX_INWARD_M, CAD_ROAD_OUTWARD_M, CAD_BOX_OUTWARD_M,
                       CAD_BODY_HALF_LENGTH_M, GANTRY_STOP_MARGIN_M)
WHEEL_TO_LANE_EDGE_M = max(FIXED_GEAR_ENVELOPE_M, STANDARD_GEAR.paint_envelope) + WHEEL_ROAD_CLEARANCE_M


@dataclass(frozen=True)
class WorkCalibration:
    lane_id: str
    road_id: str
    divider_ids: tuple[str, str]
    outside_divider_id: str
    lane_center: float
    lane_bounds: tuple[float, float]
    stations: tuple[float, float]
    reachable_gantry_stations: tuple[float, float]
    wheel_centers: tuple[float, float]
    stack_bounds: tuple[float, float]
    numbering_bounds: tuple[float, float]
    stack_row_centers: tuple[float, ...]
    gear: RunningGear


def contains(point, polygon):
    x, y = point
    inside = False
    for (a, b), (c, d) in zip(polygon, polygon[1:] + polygon[:1]):
        if (b > y) != (d > y) and x < a + (c - a) * (y - b) / (d - b):
            inside = not inside
    return inside


class MajorRoads:
    """Index through roads and intersections that cannot carry yard guides."""

    def __init__(self, roads, include_work=False):
        self.tiles = {}
        for props, parts in roads:
            if not include_work and props["rfc"] == "3":
                continue
            outer, *holes = parts
            xs, ys = zip(*outer)
            for x in range(floor(min(xs) / 32), floor(max(xs) / 32) + 1):
                for y in range(floor(min(ys) / 32), floor(max(ys) / 32) + 1):
                    self.tiles.setdefault((x, y), []).append((outer, holes))

    def contains(self, point):
        x, y = point
        for outer, holes in self.tiles.get((floor(x / 32), floor(y / 32)), ()):
            if contains(point, outer) and not any(contains(point, ring) for ring in holes):
                return True
        return False


def annotation_lane_width(lane_ids, lanes, dividers, lane_projections, to_local, stations):
    """Return a linked parallel lane's measured width for off-operation label sizing."""
    if len(lane_ids) != 1 or not lane_projections:
        return None
    lane_id, = lane_ids
    if lane_id not in lanes:
        return None
    props, parts = lanes[lane_id]
    references = props["lldid"], props["rldid"]
    if props["dummy"] != "2" or any(key not in dividers for key in references):
        return None
    points = [to_local(point) for part in parts for point in part]
    if len(points) < 2:
        return None
    longitudinal, lateral = zip(*points)
    path_change = hypot(points[-1][0] - points[0][0], points[-1][1] - points[0][1])
    along_change = abs(longitudinal[-1] - longitudinal[0])
    if not path_change or along_change / path_change < 0.985 or max(lateral) - min(lateral) > MAX_LANE_CURVATURE_M:
        return None
    offset = median(to_local(point)[1] for point in lane_projections)
    if abs(offset) > 20 or not min(longitudinal) <= stations[0] < stations[-1] <= max(longitudinal):
        return None
    low, high = sorted(median(to_local(p)[1] for part in dividers[key] for p in part) for key in references)
    width = high - low
    return width if 2.7 <= width <= 4.25 and low < offset < high else None


def fit_operation(lane_ids, lanes, dividers, road_types, lane_projections, footprint,
                  to_local, to_world, cross_section, bay_range, major_roads, gear=STANDARD_GEAR):
    if len(lane_ids) != 1 or not lane_projections:
        return None, "ambiguous-lane-link"
    lane_id, = lane_ids
    if lane_id not in lanes:
        return None, "missing-lane-geometry"
    props, parts = lanes[lane_id]
    road_id = props["rvid"]
    if props["dummy"] != "2" or props["lv_fc"] != "3" or road_types.get(road_id) != "3":
        return None, "not-dedicated-work-road"

    line = [to_local(point) for part in parts for point in part]
    longitudinal, lateral = list(zip(*line))
    first, last = line[0], line[-1]
    run = abs(last[0] - first[0])
    delta = hypot(last[0] - first[0], last[1] - first[1])
    if not delta or run / delta < 0.985 or max(lateral) - min(lateral) > MAX_LANE_CURVATURE_M:
        return None, "not-parallel-to-bays"

    divider_ids = props["lldid"], props["rldid"]
    if any(key not in dividers for key in divider_ids):
        return None, "missing-lane-boundaries"
    (low, low_divider), (high, high_divider) = sorted(
        (median(to_local(p)[1] for part in dividers[key] for p in part), key) for key in divider_ids
    )
    lane_center = median(to_local(point)[1] for point in lane_projections)
    width = high - low
    if not 2.7 <= width <= 4.25 or not low + 1.30 < lane_center < high - 1.30:
        return None, "nonstandard-truck-lane-width"
    if not 6.0 <= abs(lane_center) <= 16.0:
        return None, "lane-not-adjacent-to-yard"

    first, last = bay_range
    min_yard, max_yard = min(x for x, _ in footprint), max(x for x, _ in footprint)
    # CAD06 uses its measured full body envelope and checks the mapped lane
    # up to the source endpoints instead of reserving the generic three metres.
    lane_start = min(longitudinal) + gear.lane_end_reserve
    lane_end = max(longitudinal) - gear.lane_end_reserve
    pad_start = min_yard + 1.0
    pad_end = max_yard - 1.0
    start = max(lane_start, min(pad_start, first - gear.end_clearance))
    stop = min(lane_end, max(pad_end, last + gear.end_clearance))
    if start > first or stop < last:
        return None, "insufficient-continuous-lane"

    side = 1 if lane_center > 0 else -1
    outside_lane_edge = high if side > 0 else low
    outside_divider = high_divider if side > 0 else low_divider
    outside = outside_lane_edge + side * WHEEL_TO_LANE_EDGE_M
    inside = outside - side * gear.gauge
    wheel_centers = tuple(sorted((inside, outside)))
    inside_lane_edge = low if side > 0 else high
    number_lane_edge = inside_lane_edge - side * NUMBER_BAND_DIVIDER_CLEARANCE_M
    number_stack_edge = number_lane_edge - side * width * NUMBER_BAND_WIDTH_FRACTION
    numbering_bounds = tuple(sorted((number_lane_edge, number_stack_edge)))
    # Preserve the six existing project-size rows when the true CAD box-side
    # wheel runs farther out on the adjoining apron.
    stack_edges = (outside - side * (WHEEL_GAUGE_M - STANDARD_GEAR.paint_envelope - STACK_CLEARANCE_M),
                   number_stack_edge - side * STACK_CLEARANCE_M)

    # Stop the guide run before an intersection. The bay markings keep their
    # site stations, while the gantry's travel limits allow for its wheelbase.
    checkpoints = (low, high, outside + side * max(gear.paint_envelope, gear.road_outward),
                   inside - side * max(gear.paint_envelope, gear.box_outward))
    steps = ceil((stop - start) / 1.0)
    clear_run = []
    for i in range(steps + 1):
        t = start + (stop - start) * i / steps
        if any(major_roads.contains(to_world((t, across))) for across in checkpoints):
            if t < first:
                clear_run.clear()
                continue
            if t <= last:
                return None, "crossing-through-road"
            break
        clear_run.append(t)
    if not clear_run or clear_run[0] > first or clear_run[-1] < last:
        return None, "insufficient-continuous-lane"

    used_start, used_end = clear_run[0], clear_run[-1]
    if used_end - used_start < 2 * gear.end_clearance:
        return None, "insufficient-clear-stopping-length"
    reachable_gantry_stations = (used_start + gear.end_clearance, used_end - gear.end_clearance)
    # The short wheel supports beyond the apron carry the gantry to its end
    # bays. They do not increase the measured width of the stacking pavement.
    limits = [cross_section(footprint, station) for station in (max(used_start, pad_start), min(used_end, pad_end))]
    if any(bound is None for bound in limits):
        return None, "no-paved-stacking-strip"
    a, b = sorted(stack_edges)
    stack_bounds = max(a, *(bound[0] + 0.20 for bound in limits)), min(b, *(bound[1] - 0.20 for bound in limits))
    stack_width = stack_bounds[1] - stack_bounds[0]
    if stack_width - 2 * (STACK_CORNER_ACROSS_M + STACK_CORNER_INSET_M) < STACK_CORNER_CLEAR_WIDTH_M:
        return None, "insufficient-stacking-clearance"
    stack_center = sum(stack_bounds) / 2
    half_rows_width = STACK_ROWS_ENVELOPE_WIDTH_M / 2
    road_gap = (outside - stack_center) * side - half_rows_width - gear.road_inward
    box_gap = (stack_center - inside) * side - half_rows_width - gear.box_inward
    if min(road_gap, box_gap) < WHEEL_ROAD_CLEARANCE_M:
        return None, "insufficient-six-row-gear-clearance"
    stack_rows = tuple(stack_center - side * (row - (STACK_ROW_COUNT - 1) / 2) * STACK_ROW_PITCH_M
                       for row in range(STACK_ROW_COUNT))
    return WorkCalibration(lane_id, road_id, divider_ids, outside_divider, lane_center, (low, high), (used_start, used_end),
                           reachable_gantry_stations, wheel_centers, stack_bounds, numbering_bounds,
                           stack_rows, gear), "calibrated-dedicated-lane"
