"""Generate the lightweight traffic apron along the long 4C-side shoreline."""

from __future__ import annotations

import math
from pathlib import Path
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from yard_coordinate_mapping import (
    BAY_GAP_M,
    BAY_LENGTH_M,
    INTER_YARD_ROAD_WIDTH_X_M,
    RTG_TIRE_TRACK_OFFSETS_X_M,
    RTG_VISUAL_YARD_WIDTH_X_M,
    YARD_COLUMN_CENTERS_X,
    YARD_BLOCKS,
    YARD_LAYOUT_START_Y_M,
)
from waiting_bay_layout import (
    BAY_MARKING_WIDTH_M, BAY_MARKING_Z_M, BAY_ROW_FIRST_CENTERS_Y,
    BAY_WIDTH_M, BAY_X_RANGE, BAYS_PER_ROW, bay_center_y,
)


ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "omniverse" / "scenes" / "quay_yard_traffic_layout.usda"

PREFIX = "SMART_PORT_QUAY_YARD_TRAFFIC_"
LAND_EDGE_X = 108.75
APRON_EDGE_X = 150.0
YARD_INLAND_EDGE_X = -101.75
LAYOUT_START_Y = -10.25
LAYOUT_END_Y = 500.0
# Each quay lane lands in the clear approach space immediately before bay 001.
# The first uses the 1C forecourt; the others use the 7.4 m inter-block roads.
BLOCK_APPROACH_LANE_CENTERS_Y = (-5.375, 126.05, 256.30, 386.55)
TERMINAL_CROSS_ROAD_CENTER_Y = 496.30
ALL_CROSS_ROAD_CENTERS_Y = (
    *BLOCK_APPROACH_LANE_CENTERS_Y,
    TERMINAL_CROSS_ROAD_CENTER_Y,
)
COASTAL_GREEN_BELT_X_RANGE = (-101.75, -85.875)
COASTAL_YARD_ROAD_X_RANGE = (
    COASTAL_GREEN_BELT_X_RANGE[1],
    YARD_COLUMN_CENTERS_X[0] - RTG_VISUAL_YARD_WIDTH_X_M * 0.5,
)
# The right-edge green belt occupies the former narrow lane beside the outer road.
RIGHT_EDGE_GREEN_BELT_X_RANGE = (105.25, 110.5)
# Keep the inter-yard roads centered between the evenly spaced yard columns.
# These are road surfaces only: no yellow centerline or extra yard boundary is
# authored in the gaps.
INTER_YARD_ROAD_X_RANGES = tuple(
    (
        (left_x + right_x) * 0.5 - INTER_YARD_ROAD_WIDTH_X_M * 0.5,
        (left_x + right_x) * 0.5 + INTER_YARD_ROAD_WIDTH_X_M * 0.5,
    )
    for left_x, right_x in zip(YARD_COLUMN_CENTERS_X, YARD_COLUMN_CENTERS_X[1:])
)
YARD_ROAD_X_RANGES = (
    COASTAL_YARD_ROAD_X_RANGE,
    *INTER_YARD_ROAD_X_RANGES,
)
TERMINAL_INTERSECTION_X_RANGES = (
    *YARD_ROAD_X_RANGES,
    (110.5, 125.5),
)
GREEN_BELT_CAUSEWAY_CLEARANCE_M = 5.5
ROAD_INTERSECTION_CLEARANCE_M = 3.82
CAUSEWAY_LANDING_HALF_WIDTH_M = 4.5
CAUSEWAY_EDGE_LINE_OFFSET_M = 4.18
CAUSEWAY_EDGE_LINE_WIDTH_M = 0.16
YARD_CROSS_ROAD_HALF_WIDTH_M = 3.7
CROSS_ROAD_EDGE_LINE_WIDTH_M = 0.18
CROSS_ROAD_EDGE_LINE_Z_M = 0.145
CROSS_ROAD_CENTERLINE_OFFSET_M = 0.18
CROSS_ROAD_CENTERLINE_WIDTH_M = 0.14
CROSS_ROAD_CENTERLINE_Z_M = 0.16
INTERSECTION_STREET_LIGHT_ASSET = (
    "../assets/resource/streetLight/Intersection_Street_Light.usdc"
)
CONTAINER_VISUAL_HEIGHT_M = 0.904353
STREET_LIGHT_CONTAINER_LAYERS = 7
INTERSECTION_STREET_LIGHT_BASE_Z_M = 0.112
STREET_LIGHT_ASSET_HEAD_LOCAL_Z_M = 11.35871
INTERSECTION_STREET_LIGHT_HEIGHT_M = (
    CONTAINER_VISUAL_HEIGHT_M * STREET_LIGHT_CONTAINER_LAYERS
)
INTERSECTION_STREET_LIGHT_SCALE_Z = (
    INTERSECTION_STREET_LIGHT_HEIGHT_M - INTERSECTION_STREET_LIGHT_BASE_Z_M
) / STREET_LIGHT_ASSET_HEAD_LOCAL_Z_M
INTERSECTION_STREET_LIGHT_SCALE = (
    1.65,
    1.65,
    INTERSECTION_STREET_LIGHT_SCALE_Z,
)
INTERSECTION_STREET_LIGHT_HEAD_COUNT = 3
PARKING_LIGHT_BASE_Z_M = INTERSECTION_STREET_LIGHT_BASE_Z_M
# Put one row of lamps at the midpoint of the *visible* clear gap between the
# yellow tire guides. The RTG wheel axes are asymmetric around the yard origin,
# so the nominal road-strip centers are offset from the actual yard openings.
_FIRST_YARD_LEFT_TIRE_X = (
    YARD_COLUMN_CENTERS_X[0] + min(RTG_TIRE_TRACK_OFFSETS_X_M)
)
YARD_LIGHT_X_OFFSETS_M = (
    (COASTAL_GREEN_BELT_X_RANGE[1] + _FIRST_YARD_LEFT_TIRE_X) * 0.5,
    *tuple(
        (
            left_x + max(RTG_TIRE_TRACK_OFFSETS_X_M)
            + right_x + min(RTG_TIRE_TRACK_OFFSETS_X_M)
        )
        * 0.5
        for left_x, right_x in zip(
            YARD_COLUMN_CENTERS_X, YARD_COLUMN_CENTERS_X[1:]
        )
    ),
)
# At each side, the four lamps in 1C-3C are placed at both ends plus two
# evenly spaced middle positions; 4C gets only its two end lamps.
YARD_LIGHT_COUNTS = {"1C": 4, "2C": 4, "3C": 4, "4C": 2}
# Bay-block endpoints coincide with the horizontal cross-road edges.  Move the
# endpoint lamps one metre into the adjacent yard block so no pole sits on the
# horizontal road itself.
YARD_LIGHT_MARGIN_M = YARD_CROSS_ROAD_HALF_WIDTH_M + 1.0
NIGHT_STREET_LIGHT_ROOT_NAME = f"{PREFIX}INTERSECTION_NIGHT_LIGHTS"
NIGHT_STREET_LIGHT_COLOR = (1.0, 1.0, 1.0)
NIGHT_STREET_LIGHT_COLOR_TEMPERATURE_K = 4000.0
NIGHT_STREET_LIGHT_INTENSITY = 70000.0
NIGHT_STREET_LIGHT_EXPOSURE = 2.2
NIGHT_STREET_LIGHT_RADIUS_M = 0.24
NIGHT_STREET_LIGHT_CONE_ANGLE_DEG = 76.0
NIGHT_STREET_LIGHT_CONE_SOFTNESS = 0.68
NIGHT_STREET_LIGHT_Z_M = INTERSECTION_STREET_LIGHT_HEIGHT_M + 0.02
NIGHT_STREET_LIGHT_ROAD_AIM_DISTANCE_M = 4.2
# The coastal row has a bay only on its right.  Every inter-yard row has bays
# on both sides, so neighboring poles alternate the spare third beam between
# the left and right bay while always keeping one beam on each central code.
# Values match the bay-number and block-code strips generated by
# build_yard_expansion_prep.py.
# Three heads aim at fixed locations inside the adjacent RTG corridors.  They
# are converted to offsets from each road-side pole below, so shrinking the
# inter-yard gap keeps the lamps aligned with the same yard-relative targets.
YARD_LIGHT_TARGET_WITHIN_YARD_X_M = (-3.15, 1.25, 5.65)
# Measured from Intersection_Street_Light.usdc before the per-instance XY scale.
STREET_LIGHT_HEAD_GLOW_Z_M = INTERSECTION_STREET_LIGHT_HEIGHT_M + 0.015
STREET_LIGHT_HEAD_GLOW_SIZE_M = (0.19, 0.30)
STREET_LIGHT_HEAD_LOCAL_SPECS = (
    ((-0.00040, -0.91993), 0.0),
    ((0.79688, 0.45962), 120.0),
    ((-0.79649, 0.46031), 240.0),
)


def rect(x_min: float, y_min: float, x_max: float, y_max: float, z: float):
    return (
        (x_min, y_min, z),
        (x_max, y_min, z),
        (x_max, y_max, z),
        (x_min, y_max, z),
    )


def stripe(x_min: float, x_max: float, center_y: float, rise: float, width: float, z: float):
    half = width * 0.5
    return (
        (x_min, center_y - rise - half, z),
        (x_max, center_y + rise - half, z),
        (x_max, center_y + rise + half, z),
        (x_min, center_y - rise + half, z),
    )


def box_quads(
    center_x: float,
    center_y: float,
    x_size: float,
    y_size: float,
    z_min: float,
    z_max: float,
) -> list[tuple]:
    x_min = center_x - x_size * 0.5
    x_max = center_x + x_size * 0.5
    y_min = center_y - y_size * 0.5
    y_max = center_y + y_size * 0.5
    return [
        ((x_min, y_min, z_min), (x_max, y_min, z_min), (x_max, y_max, z_min), (x_min, y_max, z_min)),
        ((x_min, y_min, z_max), (x_min, y_max, z_max), (x_max, y_max, z_max), (x_max, y_min, z_max)),
        ((x_min, y_min, z_min), (x_min, y_min, z_max), (x_max, y_min, z_max), (x_max, y_min, z_min)),
        ((x_max, y_min, z_min), (x_max, y_min, z_max), (x_max, y_max, z_max), (x_max, y_max, z_min)),
        ((x_max, y_max, z_min), (x_max, y_max, z_max), (x_min, y_max, z_max), (x_min, y_max, z_min)),
        ((x_min, y_max, z_min), (x_min, y_max, z_max), (x_min, y_min, z_max), (x_min, y_min, z_min)),
    ]


def oriented_rect(
    center_x: float,
    center_y: float,
    x_size: float,
    y_size: float,
    angle_deg: float,
    z: float,
) -> tuple:
    angle = math.radians(angle_deg)
    cos_a = math.cos(angle)
    sin_a = math.sin(angle)
    points = []
    for local_x, local_y in (
        (-x_size * 0.5, -y_size * 0.5),
        (x_size * 0.5, -y_size * 0.5),
        (x_size * 0.5, y_size * 0.5),
        (-x_size * 0.5, y_size * 0.5),
    ):
        points.append(
            (
                center_x + local_x * cos_a - local_y * sin_a,
                center_y + local_x * sin_a + local_y * cos_a,
                z,
            )
        )
    return tuple(points)


def fmt(value: float) -> str:
    value = round(value, 4)
    if value == int(value):
        return str(int(value))
    return f"{value:.4f}".rstrip("0").rstrip(".")


def segments_without(
    start: float, end: float, exclusions: tuple[tuple[float, float], ...]
) -> list[tuple[float, float]]:
    segments = []
    cursor = start
    for excluded_start, excluded_end in sorted(exclusions):
        clipped_start = max(start, excluded_start)
        clipped_end = min(end, excluded_end)
        if clipped_end <= cursor:
            continue
        if clipped_start > cursor:
            segments.append((cursor, clipped_start))
        cursor = max(cursor, clipped_end)
    if cursor < end:
        segments.append((cursor, end))
    return segments


def mesh_usda(
    name: str,
    color: tuple[float, float, float],
    quads: list[tuple],
    material_path: str | None = None,
) -> str:
    points = [point for quad in quads for point in quad]
    face_counts = ", ".join("4" for _ in quads)
    indices = ", ".join(str(index) for index in range(len(points)))
    point_lines = ",\n".join(
        f"                ({fmt(x)}, {fmt(y)}, {fmt(z)})" for x, y, z in points
    )
    point_array = "[]" if not points else f"[\n{point_lines}\n            ]"
    schema = (
        ' (\n            prepend apiSchemas = ["MaterialBindingAPI"]\n        )'
        if material_path
        else ""
    )
    binding = f"            rel material:binding = <{material_path}>\n" if material_path else ""
    return f'''        def Mesh "{name}"{schema}
        {{
            bool doubleSided = 1
            uniform token subdivisionScheme = "none"
            int[] faceVertexCounts = [{face_counts}]
            int[] faceVertexIndices = [{indices}]
            color3f[] primvars:displayColor = [({fmt(color[0])}, {fmt(color[1])}, {fmt(color[2])})]
            uniform token primvars:displayColor:interpolation = "constant"
{binding}            point3f[] points = {point_array}
        }}'''


def waiting_bay_quads() -> list[tuple]:
    quads = []
    x_min, x_max = BAY_X_RANGE
    line = BAY_MARKING_WIDTH_M
    z = BAY_MARKING_Z_M
    for row in range(len(BAY_ROW_FIRST_CENTERS_Y)):
        for index in range(BAYS_PER_ROW):
            center = bay_center_y(row, index)
            y_min, y_max = center - BAY_WIDTH_M / 2, center + BAY_WIDTH_M / 2
            quads.extend(
                (
                    rect(x_min, y_min, x_max, y_min + line, z),
                    rect(x_min, y_max - line, x_max, y_max, z),
                    rect(x_min, y_min + line, x_min + line, y_max - line, z),
                    rect(x_max - line, y_min + line, x_max, y_max - line, z),
                )
            )
    return quads


def lane_marking_quads() -> tuple[list[tuple], list[tuple]]:
    # The rebuilt yard owns the two yellow RTG tire tracks and the dense white
    # bay separators.  Do not add the older longitudinal white road-edge lines
    # here: they sit outside the yellow tracks and visually widen each yard.
    # The cross-roads are bidirectional.  Paint a paired yellow centre divider
    # through each quay-to-yard road so the two travel directions read clearly
    # in the overhead view without adding markings to the longitudinal gaps.
    white_quads = []
    yellow_centerline_quads = []
    for center_y in BLOCK_APPROACH_LANE_CENTERS_Y:
        for line_y in (
            center_y - CROSS_ROAD_CENTERLINE_OFFSET_M,
            center_y + CROSS_ROAD_CENTERLINE_OFFSET_M,
        ):
            yellow_centerline_quads.append(
                rect(
                    YARD_INLAND_EDGE_X,
                    line_y - CROSS_ROAD_CENTERLINE_WIDTH_M * 0.5,
                    110.5,
                    line_y + CROSS_ROAD_CENTERLINE_WIDTH_M * 0.5,
                    CROSS_ROAD_CENTERLINE_Z_M,
                )
            )
    return white_quads, yellow_centerline_quads


def cross_road_edge_quads() -> list[tuple]:
    """Draw cross-road edges only through the yard-side painted corridors.

    The inter-yard gaps and the outside approach roads are longitudinal
    traffic roads.  Keep the edge only inside each yellow yard corridor so it
    does not form an extra white bar outside the painted yard.  The lower
    edges at the ends of 1C, 2C, and 3C are omitted: they duplicate the last
    bay marking at the cross-road and create a misaligned extra stripe.
    """

    last_bay_edges_y = {
        round(YARD_LAYOUT_START_Y_M + block.end_m, 6)
        for block in YARD_BLOCKS[:3]
    }
    quads = []
    for center_y in BLOCK_APPROACH_LANE_CENTERS_Y:
        for edge_y in (
            center_y - YARD_CROSS_ROAD_HALF_WIDTH_M,
            center_y + YARD_CROSS_ROAD_HALF_WIDTH_M,
        ):
            if round(edge_y, 6) in last_bay_edges_y:
                continue
            for column_center_x in YARD_COLUMN_CENTERS_X:
                # Match the actual yellow tire guides, not a corridor centered
                # on the RTG origin: the wheel axes are asymmetric around that
                # origin, so centering by visual width leaves one end short.
                x_min = column_center_x + min(RTG_TIRE_TRACK_OFFSETS_X_M)
                x_max = column_center_x + max(RTG_TIRE_TRACK_OFFSETS_X_M)
                quads.append(
                    rect(
                        x_min,
                        edge_y - CROSS_ROAD_EDGE_LINE_WIDTH_M * 0.5,
                        x_max,
                        edge_y + CROSS_ROAD_EDGE_LINE_WIDTH_M * 0.5,
                        CROSS_ROAD_EDGE_LINE_Z_M,
                    )
                )
    return quads


def safety_hatch_quads() -> list[tuple]:
    quads = []
    for y_min, y_max in ((290.0, 346.0),):
        quads.extend(
            (
                rect(128.0, y_min, 128.22, y_max, 0.158),
                rect(147.78, y_min, 148.0, y_max, 0.158),
                rect(128.0, y_min, 148.0, y_min + 0.22, 0.158),
                rect(128.0, y_max - 0.22, 148.0, y_max, 0.158),
            )
        )
        center_y = y_min + 5.0
        while center_y <= y_max - 5.0:
            quads.append(stripe(128.3, 147.7, center_y, 3.2, 0.2, 0.158))
            center_y += 7.0
    return quads


def segmented_green_belt_quads(x_range: tuple[float, float]) -> list[tuple]:
    x_min, x_max = x_range
    quads = []
    segment_start = LAYOUT_START_Y
    for center_y in ALL_CROSS_ROAD_CENTERS_Y:
        if center_y == TERMINAL_CROSS_ROAD_CENTER_Y:
            clear_start = center_y - YARD_CROSS_ROAD_HALF_WIDTH_M
            clear_end = LAYOUT_END_Y
        else:
            clear_start = max(
                LAYOUT_START_Y, center_y - GREEN_BELT_CAUSEWAY_CLEARANCE_M
            )
            clear_end = min(
                LAYOUT_END_Y, center_y + GREEN_BELT_CAUSEWAY_CLEARANCE_M
            )
        if clear_start > segment_start:
            quads.append(rect(x_min, segment_start, x_max, clear_start, 0.111))
        segment_start = max(segment_start, clear_end)
    if segment_start < LAYOUT_END_Y:
        quads.append(rect(x_min, segment_start, x_max, LAYOUT_END_Y, 0.111))
    return quads


def tree_quads(x_positions: tuple[float, ...]) -> tuple[list[tuple], list[tuple]]:
    trunk_quads = []
    crown_quads = []
    y = LAYOUT_START_Y + 7.0
    while y < LAYOUT_END_Y - 5.0:
        if all(
            abs(y - center_y) > GREEN_BELT_CAUSEWAY_CLEARANCE_M + 1.0
            for center_y in ALL_CROSS_ROAD_CENTERS_Y
        ):
            for x in x_positions:
                trunk_quads.extend(box_quads(x, y, 0.36, 0.36, 0.112, 2.25))
                crown_quads.extend(box_quads(x, y, 1.9, 1.9, 1.75, 4.15))
        y += 13.0
    return trunk_quads, crown_quads


def intersection_street_light_placements() -> list[tuple[str, float, float, float]]:
    """Return no lamps: horizontal cross-roads must remain lamp-free."""

    return []


def yard_parking_light_placements() -> list[tuple[str, float, float, float]]:
    """Place the requested lamps on one long side of every yard strip."""

    placements = []
    for block in YARD_BLOCKS:
        count = YARD_LIGHT_COUNTS[block.name]
        y_min = YARD_LAYOUT_START_Y_M + block.start_m + YARD_LIGHT_MARGIN_M
        y_max = YARD_LAYOUT_START_Y_M + block.end_m - YARD_LIGHT_MARGIN_M
        step = (y_max - y_min) / (count - 1) if count > 1 else 0.0
        for side_index, x in enumerate(YARD_LIGHT_X_OFFSETS_M, start=1):
            # Every selected strip is the same white-line side of its road;
            # keep the lamp heads facing the yard consistently.
            rotate_z = 0.0
            for index in range(count):
                y = y_min + step * index
                placements.append(
                    (f"Yard_{block.name}_Side_{side_index}_Light_{index + 1:02d}", x, y, rotate_z)
                )
    return placements


def all_street_light_placements() -> list[tuple[str, float, float, float]]:
    # Keep this helper as the single source of truth for both the asset
    # instances and the night-light meshes.  Only inter-yard gap lamps remain.
    return yard_parking_light_placements()


def street_light_instances_usda() -> str:
    placements = all_street_light_placements()
    intersection_placements = intersection_street_light_placements()
    yard_placements = yard_parking_light_placements()
    merged_crossroad_count = len(intersection_placements) + len(yard_placements) - len(placements)
    instances = []
    for name, x, y, rotate_z in placements:
        instances.append(
            f'''            def Xform "{name}" (
                instanceable = true
                prepend references = @{INTERSECTION_STREET_LIGHT_ASSET}@
            )
            {{
                double3 xformOp:translate = ({fmt(x)}, {fmt(y)}, {fmt(PARKING_LIGHT_BASE_Z_M)})
                float3 xformOp:rotateXYZ = (0, 0, {fmt(rotate_z)})
                float3 xformOp:scale = ({fmt(INTERSECTION_STREET_LIGHT_SCALE[0])}, {fmt(INTERSECTION_STREET_LIGHT_SCALE[1])}, {fmt(INTERSECTION_STREET_LIGHT_SCALE[2])})
                uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:rotateXYZ", "xformOp:scale"]
            }}'''
        )
    instance_text = "\n\n".join(instances)
    return f'''        def Xform "{PREFIX}INTERSECTION_STREET_LIGHTS"
        {{
            custom int intersectionCount = {len(intersection_street_light_placements())}
            custom int streetLightCount = {len(placements)}
            custom int headsPerStreetLight = {INTERSECTION_STREET_LIGHT_HEAD_COUNT}
            custom int yardParkingLightCount = {len(placements) - len(intersection_placements)}
            custom int requestedYardParkingLightCount = {len(yard_placements)}
            custom int mergedCrossroadCount = {merged_crossroad_count}
            custom string requestedSideLightCounts = "One lamp row centered in every inter-yard gap; 1C-3C:4 positions per block and 4C:2 positions; endpoint lamps are offset away from horizontal cross-roads"
            custom double streetLightHeightMeters = {fmt(INTERSECTION_STREET_LIGHT_HEIGHT_M)}
            custom string streetLightRule = "One three-head streetLight asset at the ground centre of each inter-yard gap; no streetLight asset is placed on a horizontal cross-road"
{instance_text}
        }}'''


def night_street_light_glow_quads() -> list[tuple]:
    """Build one small emissive plate over every physical three-head lamp."""

    quads = []
    scale_x, scale_y, _ = INTERSECTION_STREET_LIGHT_SCALE
    glow_x, glow_y = STREET_LIGHT_HEAD_GLOW_SIZE_M
    for _name, pole_x, pole_y, pole_angle_deg in all_street_light_placements():
        pole_angle = math.radians(pole_angle_deg)
        cos_a = math.cos(pole_angle)
        sin_a = math.sin(pole_angle)
        for (local_x, local_y), head_angle_deg in STREET_LIGHT_HEAD_LOCAL_SPECS:
            scaled_x = local_x * scale_x
            scaled_y = local_y * scale_y
            center_x = pole_x + scaled_x * cos_a - scaled_y * sin_a
            center_y = pole_y + scaled_x * sin_a + scaled_y * cos_a
            quads.append(
                oriented_rect(
                    center_x,
                    center_y,
                    glow_x,
                    glow_y,
                    pole_angle_deg + head_angle_deg,
                    STREET_LIGHT_HEAD_GLOW_Z_M,
                )
            )
    return quads


def nearest_bay_area_center_y(block_name: str, pole_y: float) -> float:
    """Map a yard-side pole to the nearest painted odd-bay area-code row."""

    block = next(block for block in YARD_BLOCKS if block.name == block_name)
    first_center_y = (
        YARD_LAYOUT_START_Y_M + block.start_m + BAY_LENGTH_M * 0.5
    )
    slot_pitch = BAY_LENGTH_M + BAY_GAP_M
    slot_count = (block.bay_count + 1) // 2
    slot_index = round((pole_y - first_center_y) / slot_pitch)
    slot_index = max(0, min(slot_count - 1, slot_index))
    return first_center_y + slot_index * slot_pitch


def yard_light_target_x_offsets(pole_name: str) -> tuple[float, float, float]:
    """Cover both adjacent yard faces with each three-head inter-yard pole."""

    name_parts = pole_name.split("_")
    side_index = int(name_parts[3])
    light_index = int(name_parts[5])
    pole_x = YARD_LIGHT_X_OFFSETS_M[side_index - 1]
    if side_index == 1:
        right_center_x = YARD_COLUMN_CENTERS_X[0]
        right_offsets = tuple(
            right_center_x + offset - pole_x
            for offset in YARD_LIGHT_TARGET_WITHIN_YARD_X_M
        )
        return right_offsets

    left_center_x = YARD_COLUMN_CENTERS_X[side_index - 2]
    right_center_x = YARD_COLUMN_CENTERS_X[side_index - 1]
    left_offsets = tuple(
        left_center_x + offset - pole_x
        for offset in YARD_LIGHT_TARGET_WITHIN_YARD_X_M
    )
    right_offsets = tuple(
        right_center_x + offset - pole_x
        for offset in YARD_LIGHT_TARGET_WITHIN_YARD_X_M
    )
    if light_index % 2 == 1:
        return (
            left_offsets[2],
            right_offsets[1],
            left_offsets[0],
        )
    return (
        right_offsets[0],
        right_offsets[2],
        left_offsets[1],
    )


def street_light_head_downlight_specs() -> list[
    tuple[str, float, float, float, float, float, float]
]:
    """Return origins, ground targets, tilt, and azimuth for every head."""

    specs = []
    scale_x, scale_y, _ = INTERSECTION_STREET_LIGHT_SCALE
    for pole_name, pole_x, pole_y, pole_angle_deg in all_street_light_placements():
        pole_angle = math.radians(pole_angle_deg)
        cos_a = math.cos(pole_angle)
        sin_a = math.sin(pole_angle)
        for head_index, ((local_x, local_y), _head_angle_deg) in enumerate(
            STREET_LIGHT_HEAD_LOCAL_SPECS,
            start=1,
        ):
            scaled_x = local_x * scale_x
            scaled_y = local_y * scale_y
            offset_x = scaled_x * cos_a - scaled_y * sin_a
            offset_y = scaled_x * sin_a + scaled_y * cos_a
            length = math.hypot(offset_x, offset_y)
            direction_x = offset_x / length
            direction_y = offset_y / length
            origin_x = pole_x + offset_x + direction_x * 0.12
            origin_y = pole_y + offset_y + direction_y * 0.12
            if pole_name.startswith("Yard_"):
                block_name = pole_name.split("_", 2)[1]
                target_offsets = yard_light_target_x_offsets(pole_name)
                target_x = pole_x + target_offsets[head_index - 1]
                target_y = nearest_bay_area_center_y(block_name, pole_y)
            else:
                target_x = origin_x + direction_x * NIGHT_STREET_LIGHT_ROAD_AIM_DISTANCE_M
                target_y = origin_y + direction_y * NIGHT_STREET_LIGHT_ROAD_AIM_DISTANCE_M

            target_dx = target_x - origin_x
            target_dy = target_y - origin_y
            ground_distance = math.hypot(target_dx, target_dy)
            tilt_x = math.degrees(math.atan2(ground_distance, NIGHT_STREET_LIGHT_Z_M))
            azimuth = math.degrees(math.atan2(target_dy, target_dx))
            specs.append(
                (
                    f"{pole_name}_Head_{head_index:02d}",
                    origin_x,
                    origin_y,
                    target_x,
                    target_y,
                    tilt_x,
                    azimuth,
                )
            )
    return specs


def night_street_lights_usda() -> str:
    """Author emissive lenses and one real downlight per physical lamp head."""

    quads = night_street_light_glow_quads()
    points = [point for quad in quads for point in quad]
    face_counts = ", ".join("4" for _ in quads)
    indices = ", ".join(str(index) for index in range(len(points)))
    point_lines = ",\n".join(
        f"                    ({fmt(x)}, {fmt(y)}, {fmt(z)})"
        for x, y, z in points
    )
    root_path = f"/World/{PREFIX}LAYOUT/{NIGHT_STREET_LIGHT_ROOT_NAME}"
    lights = []
    for (
        name,
        origin_x,
        origin_y,
        target_x,
        target_y,
        tilt_x,
        azimuth,
    ) in street_light_head_downlight_specs():
        lights.append(
            f'''            def DiskLight "{name}_Downlight" (
                prepend apiSchemas = ["ShapingAPI", "ShadowAPI"]
            )
            {{
                bool inputs:enableColorTemperature = true
                float inputs:colorTemperature = {fmt(NIGHT_STREET_LIGHT_COLOR_TEMPERATURE_K)}
                color3f inputs:color = ({fmt(NIGHT_STREET_LIGHT_COLOR[0])}, {fmt(NIGHT_STREET_LIGHT_COLOR[1])}, {fmt(NIGHT_STREET_LIGHT_COLOR[2])})
                float inputs:intensity = {fmt(NIGHT_STREET_LIGHT_INTENSITY)}
                float inputs:exposure = {fmt(NIGHT_STREET_LIGHT_EXPOSURE)}
                bool inputs:normalize = true
                float inputs:radius = {fmt(NIGHT_STREET_LIGHT_RADIUS_M)}
                float inputs:shaping:cone:angle = {fmt(NIGHT_STREET_LIGHT_CONE_ANGLE_DEG)}
                float inputs:shaping:cone:softness = {fmt(NIGHT_STREET_LIGHT_CONE_SOFTNESS)}
                float inputs:shaping:focus = 0.1
                bool inputs:shadow:enable = false
                custom double2 smartPort:targetGroundXY = ({fmt(target_x)}, {fmt(target_y)})
                double3 xformOp:translate = ({fmt(origin_x)}, {fmt(origin_y)}, {fmt(NIGHT_STREET_LIGHT_Z_M)})
                float3 xformOp:rotateXYZ = ({fmt(tilt_x)}, 0, {fmt(azimuth - 90.0)})
                uniform token[] xformOpOrder = ["xformOp:translate", "xformOp:rotateXYZ"]
            }}'''
        )
    light_text = "\n\n".join(lights)
    return f'''        def Xform "{NIGHT_STREET_LIGHT_ROOT_NAME}"
        {{
            token visibility = "invisible"
            custom int effectiveLightCount = {len(lights)}
            custom int emissiveLampHeadCount = {len(quads)}
            custom int downlightsPerPole = 3
            custom string uniformLightParametersRule = "All inter-yard three-head DiskLights share one intensity, exposure, color temperature, radius, cone angle, softness, and shadow setting; only aim transforms differ"
            custom string performanceRule = "One real shadow-free DiskLight per physical head; every inter-yard gap lamp maps to its adjacent bay-area code"
            custom string yardBayAreaAimRule = "Coastal gap poles map all heads to the right bay; inter-yard gap poles always cover both adjacent bay codes and alternate the spare beam between their left and right bay-number strips"
            def Scope "Looks"
            {{
                def Material "LampGlow"
                {{
                    token outputs:surface.connect = <{root_path}/Looks/LampGlow/PreviewSurface.outputs:surface>

                    def Shader "PreviewSurface"
                    {{
                        uniform token info:id = "UsdPreviewSurface"
                        color3f inputs:diffuseColor = (1, 0.72, 0.32)
                        color3f inputs:emissiveColor = (30, 18, 7)
                        float inputs:metallic = 0
                        float inputs:roughness = 0.22
                        token outputs:surface
                    }}
                }}

            }}

            def Mesh "LampHeadGlow" (
                prepend apiSchemas = ["MaterialBindingAPI"]
            )
            {{
                bool doubleSided = 1
                uniform token subdivisionScheme = "none"
                int[] faceVertexCounts = [{face_counts}]
                int[] faceVertexIndices = [{indices}]
                rel material:binding = <{root_path}/Looks/LampGlow>
                point3f[] points = [
{point_lines}
                ]
            }}

{light_text}
        }}'''


def build_layer() -> str:
    apron_quads = [rect(LAND_EDGE_X, LAYOUT_START_Y, APRON_EDGE_X, LAYOUT_END_Y, 0.085)]
    road_quads = [rect(110.5, LAYOUT_START_Y, 125.5, LAYOUT_END_Y - 5.0, 0.108)]
    road_quads.extend(
        rect(x_min, LAYOUT_START_Y, x_max, LAYOUT_END_Y, 0.109)
        for x_min, x_max in YARD_ROAD_X_RANGES
    )
    for center_y in BLOCK_APPROACH_LANE_CENTERS_Y:
        road_quads.append(
            rect(
                YARD_INLAND_EDGE_X,
                center_y - YARD_CROSS_ROAD_HALF_WIDTH_M,
                110.5,
                center_y + YARD_CROSS_ROAD_HALF_WIDTH_M,
                0.108,
            )
        )
        road_quads.append(
            rect(
                YARD_INLAND_EDGE_X,
                center_y - CAUSEWAY_LANDING_HALF_WIDTH_M,
                COASTAL_YARD_ROAD_X_RANGE[0],
                center_y + CAUSEWAY_LANDING_HALF_WIDTH_M,
                0.110,
            )
        )
    road_quads.append(
        rect(
            YARD_INLAND_EDGE_X,
            TERMINAL_CROSS_ROAD_CENTER_Y - YARD_CROSS_ROAD_HALF_WIDTH_M,
            APRON_EDGE_X,
            LAYOUT_END_Y,
            0.110,
        )
    )

    coastal_tree_trunks, coastal_tree_crowns = tree_quads((-97.5, -90.125))
    right_edge_tree_trunks, right_edge_tree_crowns = tree_quads((107.875,))
    white_lane_quads, yellow_centerline_quads = lane_marking_quads()
    cross_road_edge_line_quads = cross_road_edge_quads()

    road_material_path = f"/World/{PREFIX}LAYOUT/Looks/RoadSurface"
    meshes = (
        mesh_usda(f"{PREFIX}SHORE_APRON", (0.035, 0.08, 0.15), apron_quads),
        mesh_usda(f"{PREFIX}ROAD_SURFACE", (0.018, 0.035, 0.06), road_quads, material_path=road_material_path),
        mesh_usda(f"{PREFIX}WHITE_LANE_MARKINGS", (0.88, 0.90, 0.87), white_lane_quads),
        mesh_usda(f"{PREFIX}YELLOW_LANE_CENTERLINES", (0.96, 0.76, 0.04), yellow_centerline_quads),
        mesh_usda(f"{PREFIX}WHITE_CROSS_ROAD_EDGE_LINES", (0.88, 0.90, 0.87), cross_road_edge_line_quads),
        mesh_usda(f"{PREFIX}YELLOW_WAITING_BAYS", (0.96, 0.76, 0.04), waiting_bay_quads()),
        mesh_usda(f"{PREFIX}SAFETY_HATCH_MARKINGS", (0.96, 0.76, 0.04), safety_hatch_quads()),
        mesh_usda(f"{PREFIX}COASTAL_GREEN_BELT", (0.08, 0.24, 0.10), segmented_green_belt_quads(COASTAL_GREEN_BELT_X_RANGE)),
        mesh_usda(f"{PREFIX}COASTAL_TREE_TRUNKS", (0.22, 0.12, 0.055), coastal_tree_trunks),
        mesh_usda(f"{PREFIX}COASTAL_TREE_CROWNS", (0.06, 0.34, 0.11), coastal_tree_crowns),
        mesh_usda(f"{PREFIX}RIGHT_EDGE_GREEN_BELT", (0.09, 0.27, 0.11), segmented_green_belt_quads(RIGHT_EDGE_GREEN_BELT_X_RANGE)),
        mesh_usda(f"{PREFIX}RIGHT_EDGE_TREE_TRUNKS", (0.22, 0.12, 0.055), right_edge_tree_trunks),
        mesh_usda(f"{PREFIX}RIGHT_EDGE_TREE_CROWNS", (0.07, 0.38, 0.12), right_edge_tree_crowns),
    )
    mesh_text = "\n\n".join(meshes)
    road_material_text = f'''        def Scope "Looks"
        {{
            def Material "RoadSurface"
            {{
                token outputs:surface.connect = <{road_material_path}/PreviewSurface.outputs:surface>

                def Shader "PreviewSurface"
                {{
                    uniform token info:id = "UsdPreviewSurface"
                    color3f inputs:diffuseColor = (0.018, 0.035, 0.06)
                    color3f inputs:specularColor = (0, 0, 0)
                    float inputs:metallic = 0
                    float inputs:roughness = 1
                    float inputs:opacity = 1
                    token outputs:surface
                }}
            }}
        }}'''
    street_light_text = street_light_instances_usda()
    night_street_light_text = night_street_lights_usda()
    return f'''#usda 1.0
(
    defaultPrim = "World"
    metersPerUnit = 1
    upAxis = "Z"
)

def Xform "World"
{{
    def Xform "{PREFIX}LAYOUT"
    {{
        custom string trafficCoordinateRange = "X=-101.75..150.00; Y=-10.25..500.00; longShoreline=positiveX"
        custom string trafficLayoutRule = "Four straight quay-to-yard lanes use the clear approach space before bay 001 of 1C, 2C, 3C, and 4C; connected by the long-shore road and a full-width terminal cross-road; the former coastal yard is split evenly into a waterside green tree belt and a yard-side road; the far-right former narrow lane is a green tree belt beside the outer continuous road; seven inter-yard gaps are traffic lanes; two groups of {BAYS_PER_ROW} waiting bays"
        custom string trafficPrimitiveRule = "Thirteen traffic meshes plus 112 unique instanceable three-head street lights and one merged night lamp-glow mesh; horizontal cross-roads remain lamp-free; no labels, collision, or runtime vehicles"
{road_material_text}
{mesh_text}

{street_light_text}

{night_street_light_text}
    }}
}}
'''


def main() -> None:
    OUTPUT.write_text(build_layer(), encoding="utf-8", newline="\n")
    print(f"Wrote {OUTPUT}")


if __name__ == "__main__":
    main()
