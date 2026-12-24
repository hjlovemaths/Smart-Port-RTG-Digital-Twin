"""Waisi truck footprints and drivable lanes, entirely offline."""
import math
from pathlib import Path
import random

from blender.waigaoqiao_iecs import LocalENU, shapefile_features
from services.iecs_collision import overlap, rectangle
from services.port_yard_clearance import YardClearance


ROOT = Path(__file__).resolve().parents[1]
PROJECT = LocalENU(121.6457, 31.3348)


def test_h321_at_2b_and_adjacent_work_lane():
    yard = YardClearance.load(ROOT, PROJECT)
    assert len(yard._all)==81
    x,y = PROJECT((121.6464309,31.3342664))
    # 10:07:15, heading 302.11 clockwise from north. The raw centre is
    # between rows 5 and 6. The projection onto lane 1 is 5.42 m away.
    assert yard.overlaps(x,y,147.89,*yard.SIZE['ITK'])
    for size in yard.SIZE.values():
        for angle in (147.91,327.91):
            assert not yard.overlaps(72.44,-54.57,angle,*size)
    # These yards have GIS polygons but no Waisi model stack rows.
    assert not yard.overlaps(-279.868,-344.868,147.89,*yard.SIZE['ITK'])  # 2Q
    assert not yard.overlaps(112.081,-345.838,147.89,*yard.SIZE['ITK'])  # 3J


def test_physical_yard_lane_centres_are_drivable():
    yard = YardClearance.load(ROOT, PROJECT)
    checks = 0
    for props,parts in shapefile_features(ROOT/'doc/map/iecs/lane_vector.shp'):
        if props.get('lv_fc')!='3' or props.get('dummy')!='2':
            continue
        for part in parts:
            points = [PROJECT(p) for p in part]
            for (x,y),(end_x,end_y) in zip(points,points[1:]):
                dx,dy = end_x-x,end_y-y
                if math.hypot(dx,dy)<18.:
                    continue
                yaw = math.degrees(math.atan2(dy,dx))
                for fraction in (.1,.25,.5,.75,.9):
                    for size in yard.SIZE.values():
                        assert not yard.overlaps(x+fraction*dx,y+fraction*dy,yaw,*size),props['lvid']
                    checks += 1
    assert checks>=700


def test_trailer_and_turning_corners_across_grid_boundary():
    # The vehicle centre and its cab can both be outside the stack area.
    yard = YardClearance([(26.,0.,1.,0.,3.,7.)])
    assert yard.overlaps(36.,0.,0.,*yard.SIZE['ITK'])
    assert not yard.overlaps(36.,0.,90.,*yard.SIZE['ITK'])
    assert yard.overlaps(34.,10.,45.,*yard.SIZE['OTK'])
    assert not yard.overlaps(34.,10.,-45.,*yard.SIZE['OTK'])
    # A caller can pass an oversize footprint beyond the normal indexed radius.
    assert yard.overlaps(70.,0.,0.,90.,2.)


def test_fast_projection_matches_polygon_overlap():
    rng = random.Random(321)
    axis = math.radians(-32.09)
    yard = YardClearance([(-40.,20.,math.cos(axis),math.sin(axis),45.,8.)])
    stack = rectangle((-40.,20.),90.-32.09,90.,16.)
    for _ in range(1000):
        x,y,yaw = rng.uniform(-95.,15.),rng.uniform(-28.,68.),rng.uniform(-180.,180.)
        size = rng.choice(tuple(yard.SIZE.values()))
        assert yard.overlaps(x,y,yaw,*size) == overlap(stack,rectangle((x,y),90.+yaw,*size))


def test_missing_survey_does_not_block_the_viewer(tmp_path):
    yard = YardClearance.load(tmp_path,PROJECT)
    assert not yard.overlaps(69.56,-59.16,147.89,*yard.SIZE['ITK'])
