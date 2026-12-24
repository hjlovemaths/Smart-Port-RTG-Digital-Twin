"""Verify read-only yard scans against the composed scene and live session layers."""

import json
import math
from pathlib import Path
import sys

import pytest

pytest.importorskip('pxr')
from pxr import Gf, Sdf, Usd, UsdGeom

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'omniverse/scripts'))

from port_container_markings import demo_number, stock_path, update_stock
from sim2real_yard_data import JOB_BOXES, SENSOR_MOUNT, catalog, scan
from waigaoqiao_live_bay import SurveyLiveBays
from waigaoqiao_runtime import surveyed_bay


@pytest.fixture(scope='module')
def scene():
    return Usd.Stage.Open(str(ROOT / 'omniverse/scenes/waisi.usda'))


def test_sim2real_yard_keeps_the_full_port_scan_data(scene):
    yard = Usd.Stage.Open(str(ROOT / 'omniverse/scenes/sim2real_yard.usda'))
    assert yard.GetPrimAtPath('/World/Port_Overview')
    assert not yard.GetPrimAtPath('/World/ImportedCranes').IsActive()
    assert scene.GetPrimAtPath('/World/ImportedCranes').IsActive()
    devices = catalog(scene)
    assert catalog(yard) == devices
    for device in devices:
        assert scan(yard, device['id']) == scan(scene, device['id'])


@pytest.fixture
def stage(scene):
    session = scene.GetSessionLayer()
    with Usd.EditContext(scene, session):
        try:
            yield scene
        finally:
            session.Clear()


def test_visible_rtgs_with_survey_data_are_selectable_without_writing(stage):
    before = stage.GetSessionLayer().ExportToString()
    devices = catalog(stage)
    assert devices[0]['id'] == 'RTG_220'
    names = {item['id'] for item in devices}
    assert len(names) == len(devices) > 1
    assert names.isdisjoint({'RTG_06', 'RTG_2C', 'RTG_3C', 'RTG_4C', 'RTG_3J'})
    for device in devices:
        sample = scan(stage, device['id'])
        json.dumps(sample, allow_nan=False)
        assert all(sample[k] == v for k, v in device.items())
        assert math.hypot(*sample['axis']) == pytest.approx(1.)
        assert sample['trolley'][2] > sample['position'][2] + 17.
        numbers = [b['bay'] for b in sample['bays']]
        assert sample['bay'] in numbers and numbers == sorted(numbers)
        for bay in sample['bays']:
            assert bay['bay'] % 2
            assert [r['row'] for r in bay['rows']] == list(range(1, 7))
            for row in bay['rows']:
                if row['tier']:
                    assert row['container'].startswith('SPTU')
                    assert row['feet'] in (20, 40)
                    assert row['height'] == pytest.approx(row['tier'] * 2.591, abs=.003)
                else:
                    assert not row['container'] and not row['feet'] and not row['height']
    assert before == stage.GetSessionLayer().ExportToString()
    with pytest.raises(ValueError, match='所选 RTG'):
        scan(stage, '/World/SurveyYardRTGs/RTG_4C')
    with pytest.raises(ValueError, match='堆场场景'):
        catalog(Usd.Stage.CreateInMemory())
    rig = stage.GetPrimAtPath('/World/SurveyYardRTGs/RTG_4C')
    UsdGeom.Imageable(rig).MakeInvisible()
    assert 'RTG_220' not in {d['id'] for d in catalog(stage)}
    with pytest.raises(ValueError, match='所选 RTG'):
        scan(stage, 'RTG_220')


def test_wide_boxes_have_one_center_and_two_footprints_at_yard_boundary(stage):
    rig = stage.GetPrimAtPath('/World/SurveyYardRTGs/RTG_4C')
    along = Gf.Vec3d(*scan(stage, 'RTG_220')['axis'], 0.)
    translate = rig.GetAttribute('xformOp:translate')
    for number, expected in ((1, [1, 3]), (41, [39, 41]), (19, [17, 19, 21])):
        center = surveyed_bay(stage, f'4C/{number}')[2]
        origin = translate.Get()
        translate.Set(origin + along * Gf.Dot(Gf.Vec3d(*center, 0.) - origin, along))
        sample = scan(stage, 'RTG_220')
        assert sample['bay'] == number
        assert [b['bay'] for b in sample['bays']] == expected
    for first, second in zip(sample['bays'][1]['rows'], sample['bays'][2]['rows']):
        assert first['feet'] == second['feet'] == 40
        assert first['container'] == second['container']
        assert first['center'] == second['center']
        assert 6 < math.dist(first['position'], second['position']) < 7


def test_hidden_stock_and_live_map_with_changed_labels_and_high_cubes(stage):
    def read():
        return scan(stage, 'RTG_220')['bays'][0]['rows']

    field = stage.GetPrimAtPath(stock_path('4C'))
    serial = field.GetAttribute('marking:serialBase').Get()
    assert read()[3]['container'] == demo_number(serial + 1532)
    update_stock(stage, field.GetPath(), {1532: 'TEST1234567'})
    assert read()[3]['container'] == 'TEST1234567'
    stock = UsdGeom.PointInstancer.Get(stage, '/World/PortPopulation/Yards/Yard_4C')
    stock.InvisId(1532, Usd.TimeCode.Default())
    assert read()[3]['container'] == demo_number(serial + 1531)

    live = SurveyLiveBays(stage, stage.GetSessionLayer())
    live.update('4C', 15, 20, ((2.591, 2.896), (), (2.591,), (), (), ()))
    live.identify(('4C', 15, 1, 2), 'JOB-123')
    live.identify(('4C', 15, 3, 1), 'TCNU1086961')
    rows = read()
    assert [r['tier'] for r in rows] == [2, 0, 1, 0, 0, 0]
    assert rows[0]['container'] == 'JOB-123' and rows[2]['container'] == 'TCNU1086961'
    assert rows[0]['height'] == pytest.approx(2.591 + 2.896)
    live.omit(('4C', 15, 1, 2))
    assert read()[0]['tier'] == 1


def test_live_220_can_change_yards_and_pauses_on_a_crossing(stage):
    from waigaoqiao_rtg220_live import PLC_GANTRY_ZERO_M, RTG220LiveMotion

    control = RTG220LiveMotion(stage, fit_spreader=False)
    try:
        for area in ('2C', '3C'):
            guide = control.guides[area]
            center = surveyed_bay(stage, area + '/047')[2]
            station = Gf.Dot(Gf.Vec3d(*center, 0.) - guide.origin, guide.along)
            pose = dict(currentField=area, currentBay=47, bigcarElecDistance=station + PLC_GANTRY_ZERO_M[area],
                        trolleyMeter=6., hoistMeter=8.)
            control.apply(pose)
            sample = scan(stage, 'RTG_220')
            assert sample['area'] == catalog(stage)[0]['area'] == area
            assert sample['bay'] == 47
            control.apply(dict(pose, trolleyMeter=12.))
            moved = scan(stage, 'RTG_220')
            assert math.dist(sample['trolley'], moved['trolley']) > 5.
            assert moved['position'] == sample['position']
        control.apply(dict(pose, bigcarElecDistance=309.84))
        control.apply(dict(pose, currentField='CR', bigcarElecDistance=12.))
        assert catalog(stage)[0]['area'] == 'CR'
        with pytest.raises(ValueError, match='过街'):
            scan(stage, 'RTG_220')
    finally:
        control.close()


def test_instanced_edge_gantry_and_trolley_move_independently(stage):
    from waigaoqiao_iecs_edge_rtgs import EdgeYardInstances
    from waigaoqiao_iecs_yard import survey_yard_sites

    layer = Sdf.Layer.CreateAnonymous('yard_scan_test.usda')
    stage.GetSessionLayer().subLayerPaths.insert(0, layer.identifier)
    yard = EdgeYardInstances(stage, layer, '/World/WaigaoqiaoEdgeFleet')
    sites = [s for s in survey_yard_sites(stage) if s.rig][:2]
    for site in sites:
        yard.mount(site.equipment, site)
    yard.ready()
    site = sites[-1]
    initial = scan(stage, site.equipment)
    yard.move_metres(site.equipment, 9., 2., .5, 0.)
    yard.flush()
    moved = scan(stage, site.equipment)
    world = UsdGeom.XformCache().GetLocalToWorldTransform(stage.GetPrimAtPath(site.rig))
    anchor = Gf.Vec3d(0., site.station + 9., 0.)
    assert moved['position'] == pytest.approx(list(world.Transform(anchor)))
    expected = world.Transform(anchor + SENSOR_MOUNT + Gf.Vec3d(2., 0., 0.))
    assert moved['trolley'] == pytest.approx(list(expected), abs=.0001)
    assert initial['bay'] != moved['bay']


def test_edge_container_counts_only_when_visible_and_landed(stage):
    def read():
        return scan(stage, 'RTG_220')['bays'][1]['rows'][0]

    floor = Gf.Vec3d(*read()['position'])
    job = UsdGeom.Xform.Define(stage, JOB_BOXES + '/Box01')
    job.GetPrim().SetDisplayName('JOB-42')
    move = job.AddTranslateOp()
    move.Set(floor + Gf.Vec3d(0., 0., 5.))
    assert not read()['tier']
    move.Set(floor)
    row = read()
    assert row['container'] == 'JOB-42' and row['tier'] == 1 and row['feet'] == 20
    job.MakeInvisible()
    assert not read()['tier']
