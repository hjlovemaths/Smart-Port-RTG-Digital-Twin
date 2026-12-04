from pathlib import Path

import pytest

Usd = pytest.importorskip("pxr.Usd")
UsdGeom = pytest.importorskip("pxr.UsdGeom")


@pytest.fixture(scope="module")
def site():
    path = Path(__file__).resolve().parents[1] / "omniverse/scenes/smart_port_waigaoqiao.usda"
    return Usd.Stage.Open(str(path))


def test_default_map_opens_on_markings_without_demo_cargo(site):
    assert not site.GetCompositionErrors()
    for name in ("PortDemoYards", "ParkedTruckNumbers", "LiveContainers"):
        assert not site.GetPrimAtPath("/World/" + name).IsActive()
    assert not site.GetPrimAtPath("/World/WaigaoqiaoStacks")
    camera_path = site.GetRootLayer().customLayerData["cameraSettings"]["boundCamera"]
    assert camera_path.endswith("/Yard1CBayNumbers")
    assert UsdGeom.Camera.Get(site, camera_path)


def test_site_pavement_can_be_viewed_in_daylight(site):
    import sys
    from unittest.mock import patch

    scripts = Path(__file__).resolve().parents[1] / "omniverse/scripts"
    with patch.object(sys, "path", [str(scripts), *sys.path]):
        from smart_port_environment import apply_environment_mode
        assert apply_environment_mode(site, "day") == "day"


def test_visible_numbers_match_each_fitted_bay(site):
    ground = site.GetPrimAtPath("/World/WaigaoqiaoGround")
    assert UsdGeom.Imageable(ground.GetChild("SurveyedBays")).ComputeVisibility() == "invisible"
    yards = ground.GetChild("FittedBays").GetChildren()
    assert len(yards) == 125
    count = 0
    for yard in yards:
        grid = yard.GetChild("OddBays")
        numbers = list(grid.GetAttribute("iecs:bayNumbers").Get())
        assert UsdGeom.Imageable(grid).ComputeVisibility() == "invisible"
        for name in ("Pad", "CornerMarkings", "BayNumberBand", "BayNumbers", "YardCode"):
            assert UsdGeom.Mesh(yard.GetChild(name)).ComputeVisibility() == "inherited"
        markings = yard.GetChild("BayNumbers")
        assert list(markings.GetAttribute("iecs:labelTexts").Get()) == [f"{n:02d}" for n in numbers]
        centers = markings.GetAttribute("iecs:labelCenters").Get()
        panels = UsdGeom.Mesh(yard.GetChild("BayNumberPanels"))
        assert len(centers) == len(panels.GetFaceVertexCountsAttr().Get()) == len(numbers)
        dividers = UsdGeom.Mesh(yard.GetChild("BayNumberDividers"))
        assert len(dividers.GetFaceVertexCountsAttr().Get()) == len(numbers) - 1
        along = yard.GetAttribute("iecs:yardAxisEastNorth").Get()
        band = UsdGeom.Mesh(yard.GetChild("BayNumberBand"))
        band_edges = [-along[1] * p[0] + along[0] * p[1] for p in band.GetPointsAttr().Get()]
        band_width = max(band_edges) - min(band_edges)
        lane_bounds = yard.GetAttribute("iecs:truckLaneBoundsM").Get()
        lane_width = (lane_bounds[1] - lane_bounds[0] if lane_bounds else
                      yard.GetAttribute("iecs:numberingReferenceLaneWidthM").Get())
        assert band_width == pytest.approx(lane_width / 4, abs=.001), yard.GetName()
        assert max(markings.GetAttribute("iecs:labelHeightsM").Get()) <= band_width * .52
        panel_points = panels.GetPointsAttr().Get()
        panel_indices = panels.GetFaceVertexIndicesAttr().Get()
        for i in range(0, len(panel_indices), 4):
            coordinates = [panel_points[j] for j in panel_indices[i:i + 4]]
            span = [along[0] * p[0] + along[1] * p[1] for p in coordinates]
            assert max(span) - min(span) < 2.475 / 2, yard.GetName()
        survey = ground.GetChild("SurveyedBays").GetChild(yard.GetName()).GetChild("Single")
        original = UsdGeom.Mesh(survey)
        ids = list(survey.GetAttribute("iecs:sourceIds").Get())
        original_points = original.GetPointsAttr().Get()
        original_indices = original.GetFaceVertexIndicesAttr().Get()
        source_stations = {}
        start = 0
        for vertex_count, source_id in zip(original.GetFaceVertexCountsAttr().Get(), ids):
            corners = [original_points[k] for k in original_indices[start:start + vertex_count]]
            source_stations[source_id] = sum(p[0] * along[0] + p[1] * along[1] for p in corners) / vertex_count
            start += vertex_count
        index_offset = yard.GetAttribute("iecs:numberingStationOffsetM").Get()
        grid_mesh = UsdGeom.Mesh(grid)
        actual = grid_mesh.GetPointsAttr().Get()
        indices = grid_mesh.GetFaceVertexIndicesAttr().Get()
        for j, (position, source_id) in enumerate(zip(centers, grid.GetAttribute("iecs:sourceIds").Get())):
            station = source_stations[source_id]
            vertices = [actual[k] for k in indices[4*j:4*j+4]]
            ends = [p[0]*along[0] + p[1]*along[1] for p in vertices]
            assert sum(ends)/4 == pytest.approx(station, abs=.002)
            assert position[0]*along[0] + position[1]*along[1] == pytest.approx(station + index_offset, abs=.002)
            for k in panel_indices[4*j:4*j+4]:
                a = panel_points[k]
                assert min(ends) <= a[0]*along[0] + a[1]*along[1] <= max(ends)
        assert list(yard.GetChild("YardCode").GetAttribute("iecs:labelTexts").Get()) == [
            yard.GetName().removeprefix("Yard_")
        ]
        count += len(numbers)
    assert count == 4308


def test_truck_lane_number_strip_and_stack_corners_fit_between_tire_guides(site):
    yards = site.GetPrimAtPath("/World/WaigaoqiaoGround/FittedBays")
    for yard in yards.GetChildren():
        tracks = yard.GetAttribute("iecs:wheelTrackCenters").Get()
        if not tracks:
            assert not yard.GetChild("RTGTireMarkings")
            continue
        assert list(yard.GetAttribute("iecs:baysWithinMarkedTravel").Get()) == list(
            yard.GetChild("OddBays").GetAttribute("iecs:bayNumbers").Get())
        along = yard.GetAttribute("iecs:yardAxisEastNorth").Get()

        def offset(p):
            return -along[1] * p[0] + along[0] * p[1]

        low, high = sorted(offset(p) for p in tracks)
        expected_gauge = 23.47 if yard.GetName() == "Yard_15" else 18.35
        assert high - low == pytest.approx(expected_gauge, abs=.001)
        assert tracks[0][2] == pytest.approx(tracks[1][2], abs=.001)
        paint = UsdGeom.Mesh(yard.GetChild("RTGTireMarkings"))
        counts = paint.GetFaceVertexCountsAttr().Get()
        assert list(counts) == [4] * 8
        points = paint.GetPointsAttr().Get()
        indices = paint.GetFaceVertexIndicesAttr().Get()
        strokes = sorted(tuple(sorted(offset(points[i]) for i in indices[j:j+4]))
                         for j in range(0, len(indices), 4))
        tire_half = paint.GetPrim().GetAttribute("iecs:wheelWidthM").Get() / 2
        for axle, group in ((low, strokes[:4]), (high, strokes[4:])):
            assert group[0][-1] < group[1][0] < group[1][-1] < axle - tire_half
            assert axle + tire_half < group[2][0] < group[2][-1] < group[3][0]

        lane = UsdGeom.Mesh(yard.GetChild("TruckWorkingLane"))
        lane_min, lane_max = min(map(offset, lane.GetPointsAttr().Get())), max(map(offset, lane.GetPointsAttr().Get()))
        assert strokes[3][-1] < lane_min < lane_max < strokes[4][0]
        band = UsdGeom.Mesh(yard.GetChild("BayNumberBand"))
        band_offsets = [offset(p) for p in band.GetPointsAttr().Get()]
        band_min, band_max = min(band_offsets), max(band_offsets)
        corners = [offset(p) for p in UsdGeom.Mesh(yard.GetChild("CornerMarkings")).GetPointsAttr().Get()]
        if lane_min < band_min:
            assert lane_max < band_min < band_max < min(corners)
        else:
            assert max(corners) < band_min < band_max < lane_min
        for node in ("BayNumberPanels", "BayNumbers"):
            markings = UsdGeom.Mesh(yard.GetChild(node))
            assert all(band_min - .001 <= offset(p) <= band_max + .001 for p in markings.GetPointsAttr().Get())
        assert strokes[3][-1] < min(corners) < max(corners) < strokes[4][0]

    # These two yards use the two opposite work lanes inside one surveyed carriageway.
    a, b = (yards.GetChild("Yard_" + number) for number in ("28", "29"))
    assert a.GetAttribute("iecs:mappedRoadId").Get() == b.GetAttribute("iecs:mappedRoadId").Get()
    assert a.GetAttribute("iecs:mappedLaneId").Get() != b.GetAttribute("iecs:mappedLaneId").Get()
    assert a.GetChild("BayNumbers").GetAttribute("iecs:laneSide").Get() == -1
    assert b.GetChild("BayNumbers").GetAttribute("iecs:laneSide").Get() == 1


def test_native_cad_rtg_uses_its_original_wheels_and_rigid_site_placement(site):
    crane = site.GetPrimAtPath("/World/PortAndRTG/RTG_06")
    yard = site.GetPrimAtPath("/World/WaigaoqiaoGround/FittedBays/Yard_15")
    assert crane.GetAttribute("smartPort:siteArea").Get() == "15"
    assert crane.GetAttribute("smartPort:wheelGaugeM").Get() == pytest.approx(23.47, abs=.001)
    assert crane.GetAttribute("smartPort:wheelTreadWidthM").Get() == pytest.approx(.498606, abs=.00001)
    assert yard.GetChild("RTGTireMarkings").GetAttribute("iecs:wheelWidthM").Get() >= .52
    assert crane.GetAttribute("smartPort:fixedGearLaneClearanceM").Get() >= .12
    assert len(crane.GetAttribute("smartPort:wheelContacts").Get()) == 8
    geometry = crane.GetChild("ANIM_CTRL_RTG_GANTRY_TRAVEL").GetChild("CadModel")
    for part in Usd.PrimRange(geometry):
        assert not part.HasAttribute("xformOp:transform:waigaoqiaoSpan")


def test_wheel_sweeps_stay_clear_of_neighboring_yards_corner_marks(site):
    yards = site.GetPrimAtPath("/World/WaigaoqiaoGround/FittedBays").GetChildren()
    marks = []
    for yard in yards:
        mesh = UsdGeom.Mesh(yard.GetChild("CornerMarkings"))
        points = mesh.GetPointsAttr().Get()
        indices = mesh.GetFaceVertexIndicesAttr().Get()
        start = 0
        for count in mesh.GetFaceVertexCountsAttr().Get():
            face = [tuple(points[i][:2]) for i in indices[start:start + count]]
            xs, ys = zip(*face)
            marks.append((min(xs), max(xs), min(ys), max(ys), yard.GetName(), face))
            start += count

    for yard in yards:
        centers = yard.GetAttribute("iecs:wheelTrackCenters").Get()
        if not centers:
            continue
        dx, dy = yard.GetAttribute("iecs:yardAxisEastNorth").Get()
        first, last = yard.GetAttribute("iecs:workStationRangeM").Get()
        half_tire = yard.GetChild("RTGTireMarkings").GetAttribute("iecs:wheelWidthM").Get() / 2
        for cx, cy, _ in centers:
            corners = [(cx + dx * s - dy * t, cy + dy * s + dx * t)
                       for s in (first, last) for t in (-half_tire, half_tire)]
            xs, ys = zip(*corners)
            x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
            for left, right, bottom, top, owner, face in marks:
                if right < x0 or left > x1 or top < y0 or bottom > y1:
                    continue
                along = [(x - cx) * dx + (y - cy) * dy for x, y in face]
                across = [-(x - cx) * dy + (y - cy) * dx for x, y in face]
                assert (max(along) < first or min(along) > last or
                        max(across) < -half_tire or min(across) > half_tire), (yard.GetName(), owner)


def test_white_truck_lane_edge_matches_double_yellow_gap(site):
    yards = site.GetPrimAtPath("/World/WaigaoqiaoGround/FittedBays").GetChildren()
    count = 0
    for yard in yards:
        guides = yard.GetChild("RTGTireMarkings")
        if not guides:
            continue
        dx, dy = yard.GetAttribute("iecs:yardAxisEastNorth").Get()

        def bounds(points, x, y):
            projections = [p[0] * x + p[1] * y for p in points]
            return min(projections), max(projections)

        white = UsdGeom.Mesh(yard.GetChild("RTGTruckLaneEdge"))
        assert white and white.ComputeVisibility() == UsdGeom.Tokens.inherited
        white_points = white.GetPointsAttr().Get()
        paint = UsdGeom.Mesh(guides)
        points = paint.GetPointsAttr().Get()
        indices = paint.GetFaceVertexIndicesAttr().Get()
        yellow = sorted(bounds([points[i] for i in indices[j:j+4]], -dy, dx)
                        for j in range(0, len(indices), 4))
        assert bounds(white_points, dx, dy) == pytest.approx(bounds(points, dx, dy), abs=.001)
        low, high = bounds(white_points, -dy, dx)
        assert high - low == pytest.approx(.15, abs=.001)
        lane = yard.GetAttribute("iecs:truckLaneCenter").Get()
        lane_offset = -dy * lane[0] + dx * lane[1]
        if high < lane_offset:
            pair_gap = yellow[3][0] - yellow[2][1]
            white_gap = low - yellow[3][1]
        else:
            assert low > lane_offset
            pair_gap = yellow[5][0] - yellow[4][1]
            white_gap = yellow[4][0] - high
        assert pair_gap == pytest.approx(.07, abs=.001)
        assert white_gap == pytest.approx(pair_gap, abs=.001), yard.GetName()
        count += 1
    assert count == 88


def test_six_project_containers_fit_inside_the_innermost_white_corner_tips(site):
    inventory_path = Path(site.GetRootLayer().realPath).with_name("waigaoqiao_stacks.usdc")
    models = Usd.Stage.Open(str(inventory_path))
    widths = []
    for feet in (20, 40):
        model = UsdGeom.Mesh.Get(models, f"/World/WaigaoqiaoStacks/Yard_1C/C{feet}_weathered_blue")
        low, high = model.GetExtentAttr().Get()
        widths.append(high[0] - low[0])
    half_width = max(widths) / 2
    yards = site.GetPrimAtPath("/World/WaigaoqiaoGround/FittedBays").GetChildren()
    checked = 0
    for yard in yards:
        if not yard.GetChild("StackingArea"):
            continue
        dx, dy = yard.GetAttribute("iecs:yardAxisEastNorth").Get()
        def across(point):
            return -dy * point[0] + dx * point[1]

        rows = sorted(map(across, yard.GetAttribute("iecs:stackRowCenters").Get()))
        assert len(rows) == 6
        for left, right in zip(rows, rows[1:]):
            assert right - left == pytest.approx(1.506287, abs=.001)
        middle = (rows[0] + rows[-1]) / 2
        tips = list(map(across, UsdGeom.Mesh(yard.GetChild("CornerMarkings")).GetPointsAttr().Get()))
        assert max(t for t in tips if t < middle) < rows[0] - half_width
        assert min(t for t in tips if t > middle) > rows[-1] + half_width
        checked += 1
    assert checked == 88
