"""Replay passenger-car sweeps against the public parking geometry in the site generators."""

import json
import math
import sys
import argparse
from pathlib import Path

import numpy as np
from shapely import union_all
from shapely.geometry import Polygon, Point, LineString

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "blender"))
sys.path.insert(0, str(ROOT / "omniverse/scripts"))
from plan_waigaoqiao_landscape import scene_layout
from waigaoqiao_reference_landside import Quad, make_parking, parking_layout

cli = argparse.ArgumentParser(description=__doc__)
cli.add_argument(
    "--diagram",
    type=Path,
    help="Save the measured geometry and checked paths as a PNG.",
)
args = cli.parse_args()
panels = []

layout = json.loads(
    (ROOT / "doc/map/waigaoqiao_reference_footprints.json").read_text("utf8")
)["footprints"]
plan = json.loads((ROOT / "tmp/waigaoqiao_landscape_meshes.json").read_text("utf8"))
_, roads, _, _, _ = scene_layout()
aprons = []
for name, _, verts, faces in plan["surfaces"]:
    if name == "Parking driveway transitions":
        aprons.extend(Polygon([verts[i][:2] for i in f]) for f in faces if len(f) == 3)
assert aprons


class LotGeometry:
    def __init__(self):
        self.obstacles = []

    def prism(self, *args):
        pass  # Lot surface and overhead canopy.

    def mesh(self, name, points, faces, color):
        for start in range(0, len(points), 8):
            corners = points[start : start + 8]
            if min(v[2] for v in corners) < 1.8 and max(v[2] for v in corners) > 0.20:
                self.obstacles.append(Polygon([v[:2] for v in corners[:4]]))


def unit(v):
    return v / np.linalg.norm(v)


for name in ("露天停车场", "汽车停车场（带顶棚）"):
    ring = layout[name]
    frame = Quad(ring, long_edge=True)
    geom = LotGeometry()
    make_parking(geom, "lot", ring, covered="顶棚" in name)
    fixed = union_all(geom.obstacles)
    parcel = Polygon(ring)
    pavement = union_all(
        [parcel, roads.intersection(parcel.buffer(28)), *aprons]
    ).buffer(0.015)
    ends = [Point(frame.at(0.5, v)) for v in (0, 1)]
    entry_v = min(range(2), key=lambda i: ends[i].distance(roads))
    mouth = np.array(ends[entry_v].coords[0])
    inward = unit(np.array(frame.at(0.5, 1 - entry_v)) - mouth)
    clearances = []
    traces = []
    lines = []
    for v in parking_layout(frame)[1]:
        corner = np.array(frame.at(0.5, v))
        for end_u in (0, 1):
            end = np.array(frame.at(end_u, v))
            lateral = unit(end - corner)
            radius = 5.5
            start = corner - radius * inward
            finish = corner + radius * lateral
            path = [mouth - inward * (ends[entry_v].distance(roads) + 2), start]
            for theta in np.linspace(0, math.pi / 2, 80)[1:]:
                path.append(
                    start
                    + inward * radius * math.sin(theta)
                    + lateral * radius * (1 - math.cos(theta))
                )
            path.append(end - 3.5 * lateral)
            sweep = []
            for a, b in zip(path, path[1:]):
                direction = unit(b - a)
                normal = np.array([-direction[1], direction[0]])
                for t in np.linspace(
                    0, 1, max(2, math.ceil(np.linalg.norm(b - a) / 0.15) + 1)
                ):
                    center = a + (b - a) * t
                    sweep.append(
                        Polygon(
                            [
                                center + direction * i + normal * j
                                for i, j in (
                                    (2.35, 0.95),
                                    (-2.35, 0.95),
                                    (-2.35, -0.95),
                                    (2.35, -0.95),
                                )
                            ]
                        )
                    )
            trace = union_all(sweep)
            assert pavement.covers(trace), (
                name,
                v,
                end_u,
                "outside pavement",
                trace.difference(pavement).area,
            )
            assert trace.disjoint(fixed), (name, v, end_u, "hit obstacle")
            clearances.append(round(trace.distance(fixed), 2))
            traces.append(trace)
            lines.append(LineString(path))
    print(name, "clearance to parked cars / columns per swept path (m):", clearances)
    panels.append((name, parcel, fixed, union_all(traces), lines, min(clearances)))

if args.diagram:
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (1220, 740), "#f5f4ee")
    draw = ImageDraw.Draw(image)
    font = lambda size: ImageFont.truetype("msyh.ttc", size)
    draw.text((40, 22), "停车场通行复核", font=font(36), fill="#183736")
    draw.text(
        (42, 82),
        "车身 4.70 × 1.90 米    ·    转弯轨迹名义半径 5.50 米    ·    按模型平面几何取样",
        font=font(19),
        fill="#445555",
    )
    for idx, (name, lot, fixed, swept, lines, clearance) in enumerate(panels):
        x = 38 + idx * 585
        draw.text((x, 135), name, font=font(25), fill="#183736")
        xmin, ymin, xmax, ymax = lot.union(swept).buffer(5).bounds
        scale = min(545 / (xmax - xmin), 395 / (ymax - ymin))

        def pixel(p):
            return (
                x + 274 + (p[0] - (xmin + xmax) / 2) * scale,
                390 - (p[1] - (ymin + ymax) / 2) * scale,
            )

        def fill(region, color):
            parts = region.geoms if region.geom_type == "MultiPolygon" else (region,)
            for part in parts:
                if part.geom_type == "Polygon":
                    draw.polygon([pixel(p) for p in part.exterior.coords], fill=color)

        from shapely.geometry import box

        view = box(xmin, ymin, xmax, ymax)
        fill(roads.intersection(view), "#b0b8b7")
        fill(union_all(aprons).intersection(view), "#d9dcd6")
        fill(lot, "#d9dcd6")
        fill(swept, "#81cbbb")
        fill(fixed, "#495960")
        for line in lines:
            draw.line([pixel(p) for p in line.coords], fill="#087365", width=2)
        draw.text(
            (x, 607),
            f"{len(lines)} 条路线   ·   距车位内车辆及立柱最小 {clearance:.2f} 米",
            font=font(18),
            fill="#183736",
        )
    draw.text(
        (42, 681),
        "浅绿为车身扫过范围，深绿为中心轨迹。检查范围从接入道路至停车排，未模拟倒车入位。",
        font=font(19),
        fill="#445555",
    )
    image.save(args.diagram)
