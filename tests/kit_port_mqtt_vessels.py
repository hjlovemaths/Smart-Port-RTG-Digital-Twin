"""Offline Waisi ship layout, picking and reversibility tests for Kit Python."""
import math
from pathlib import Path
import sys

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'omniverse/scripts'))
from port_mqtt_layer import device_path, monitor_key
from port_mqtt_vessels import ASSETS, C, S, FRONT, REAR, WATER, BOX_HEIGHT, VesselFleet, _layout, vessel_session


def initial_scene():
    from port_mqtt_layer import Layer
    from port_mqtt_view import MonitorView, view_frame
    root = Sdf.Layer.FindOrOpen((ROOT / 'omniverse/scenes/waisi.usda').as_posix())
    session = vessel_session()
    stage = Usd.Stage.Open(root, session)
    assert stage.GetSessionLayer() == session
    marks = stage.GetPrimAtPath('/World/ContainerMarkings')
    assert not marks.GetChild('Yard_34').IsActive()
    assert marks.GetChild('Yard_34_Corners').IsActive()
    assert marks.GetChild('Lot_00').IsActive()
    assert not any(p.HasAttribute('marking:serialBase') for p in marks.GetChildren())
    assert stage.GetPrimAtPath('/World/PortPopulation/Models/Vessel')
    assert not stage.GetPrimAtPath('/World/PortPopulation/Berths/Vessel_01/Model/Bay22/R03_T86')
    assert not stage.GetPrimAtPath('/World/STSOperationCargo/Vessel_01')
    layer = Layer(stage, cad=True)
    row = ship('S01')
    row['slots'] = [slot(3, 0, 82)]
    row['info']['vslCnname'] = '测试一号'
    layer.apply([row])
    path = device_path(row)
    assert stage.GetPrimAtPath(path + '/Vessel/Body/CAD').IsInstance()
    assert row['info']['deckRendered'] == 1
    from port_vessel_catalog import ship_bays
    geometry = ship_bays('ship/S01',row)['geometry']
    assert -row['length']/2 < geometry['centers'][3] < geometry['bridge'] < row['length']/2
    assert 2.44 <= geometry['spacing'] <= 2.53
    assert view_frame(row)[1][2] == row['info']['deckZ'] + 3
    viewport = type('Viewport', (), {'camera_path':'/World/Port_Overview'})()
    view = MonitorView(stage, viewport)
    view.update([row], 'subscribed')
    assert view.status()['devices'][0][15] == '测试一号'
    key = monitor_key(stage, path + '/Vessel/Containers')
    assert view.select(key) and view.detail(key)['info']['deckRendered'] == 1
    view.tick()
    assert view.focus == 'ship/S01'
    assert view.status()['ships'][key]['english'] == 'EXAMPLE ZERO'
    assert not view.select('overview', ship_top=True)
    # Use the USD camera projection to check both the selected hull and a neighbour.
    neighbour = ship('S02', along=205., length=132., direction='R')
    layer.apply([row,neighbour])
    view.update([row,neighbour], 'subscribed')
    for target in (key,'ship/S02'):
        assert view.select(target, ship_top=True)
        view.tick()
        # The previous frame's world_to_ndc is still published on the first tick.
        immediate = view.detail(target)['shipBounds']
        sx,sy = view.status()['ships'][target]['frame']
        left,top,right,bottom=immediate[target]
        assert abs(right-left-sx)<1e-5 and abs(bottom-top-sy*16/9)<1e-5
        camera = UsdGeom.Camera.Get(stage, viewport.camera_path).GetCamera(Usd.TimeCode.Default())
        assert Gf.IsClose(camera.transform.TransformDir(Gf.Vec3d.ZAxis()),Gf.Vec3d.ZAxis(),1e-6)
        assert Gf.IsClose(camera.transform.TransformDir(Gf.Vec3d.XAxis()),Gf.Vec3d(C,S,0),1e-6)
        viewport.world_to_ndc = camera.frustum.ComputeViewMatrix() * camera.frustum.ComputeProjectionMatrix()
        view.tick()
        hits = view.detail(target)['shipBounds']
        left,top,right,bottom = hits[target]
        assert left < .5 < right and top < .5 < bottom
        assert abs((right-left)-1/3.2)<1.e-5 and hits[key][2] < hits['ship/S02'][0]
    assert view.select(key)
    view.tick()
    assert 'shipBounds' not in view.detail(key)
    view.close()
    layer.close()
    assert not root.dirty


def ship(name, along=20., across=771., length=171.99, width=27.6, direction='L'):
    return dict(name=name, kind='ship', model='SHIP', good=True, length=length, yaw=0.,
                x=C * along - S * across, y=S * along + C * across,
                info=dict(shipLength=length, shipWidth=width, vbtAbthdirect=direction,
                          vslDeckmaxrows='11', vslDeckmaxtiers='6', vesselEnName='EXAMPLE ZERO'))


def slot(bay, row, tier):
    return dict(bay=bay, row=row, tier=tier, size=20 if bay % 2 else 40)


def deck_handling(stage, fleet, main, other):
    path = device_path(main)
    cargo = path+'/Vessel/Containers'
    inst = lambda: UsdGeom.PointInstancer.Get(stage, cargo)
    matrix = UsdGeom.XformCache().GetLocalToWorldTransform(inst().GetPrim())
    x,y,z = matrix.Transform(Gf.Vec3d(inst().GetPositionsAttr().Get()[0]))
    hit = fleet.surface(x,y,40,ship='A',slot='220182')
    assert hit['size'] == 40 and hit['slot'] == 220182
    assert abs(hit['top']-z-2.591) < 1e-5 and math.dist((x,y),(hit['x'],hit['y'])) < 1e-5
    assert not fleet.surface(x,y,40,ship='B') and not fleet.surface(x,y,40,slot=220184)
    assert not fleet.surface(0,0,40)
    opposite = UsdGeom.PointInstancer.Get(stage, device_path(other)+'/Vessel/Containers')
    ox,oy,_ = UsdGeom.XformCache().GetLocalToWorldTransform(opposite.GetPrim()).Transform(
        Gf.Vec3d(opposite.GetPositionsAttr().Get()[0]))
    assert fleet.surface(ox,oy,20,slot='010182')['ship'] == 'B'

    # Duplicate lock, stale snapshot and tracking loss must not duplicate a box.
    assert fleet.take(hit) and not fleet.take(hit)
    assert list(inst().GetInvisibleIdsAttr().Get()) == [220182]
    assert fleet.surface(x,y,40)['slot'] is None and not fleet.take(fleet.surface(x,y,40))
    assert not fleet.place(x,y,40,'oxide_red',z)
    no_catalogue = dict(main, slots=None, layoutVersion=None, plannedSlots=[])
    fleet.sync(path,no_catalogue)
    assert no_catalogue['info']['deckRendered'] == 0
    main['layoutVersion'] = 'stale'
    fleet.sync(path, main)
    assert list(inst().GetInvisibleIdsAttr().Get()) == [220182]
    assert main['info']['deckRendered'] == 3
    assert fleet.put(hit) and not fleet.put(hit)
    assert not inst().GetInvisibleIdsAttr().Get()
    assert main['info']['deckRendered'] == 4

    # The far corner of the lower 40-footer is not free to lift while the
    # opposite end is still covered by a shorter box.
    main.update(layoutVersion='overlap', slots=[slot(22,1,82),slot(21,1,84)], plannedSlots=[])
    fleet.sync(path, main)
    short = fleet.surface(x,y,40)
    assert short['slot'] == 210184
    far = matrix.Transform(Gf.Vec3d(-27.6/11, inst().GetPositionsAttr().Get()[0][1]+3.16, 0.))
    underneath = fleet.surface(far[0],far[1],20)
    assert underneath['slot'] == 220182 and not fleet.take(underneath)
    assert fleet.take(short)
    assert fleet.surface(x,y,40)['slot'] == 220182
    main.update(layoutVersion='unloaded', slots=[slot(22,1,82)])
    fleet.sync(path, main)
    assert not fleet.put(short)
    assert not inst().GetInvisibleIdsAttr().Get()

    # An outline at the next tier needs both ends supported. A subsequently
    # confirmed LOAD replaces the temporary landing, even after a refresh.
    main.update(layoutVersion='unsupported', slots=[slot(21,1,82)], plannedSlots=[slot(22,1,84)])
    fleet.sync(path, main)
    assert not fleet.place(x,y,40,'sand_yellow',hit['top'],ship='A',slot='220184')
    main.update(layoutVersion='supported', slots=[slot(21,1,82),slot(23,1,82)])
    fleet.sync(path, main)
    assert not fleet.place(x,y,40,'sand_yellow',hit['top']+3)
    assert not fleet.place(x,y,40,'sand_yellow',hit['top'],ship='B')
    assert fleet.place(x,y,40,'sand_yellow',hit['top'],ship='A',slot=220184)
    assert not fleet.place(x,y,40,'sand_yellow',hit['top'])
    assert fleet.surface(x,y,40)['color'] == 'sand_yellow'
    assert not stage.GetPrimAtPath(path+'/Vessel/PlannedLoads')
    assert main['info']['deckEstimated'] == 1
    main['layoutVersion'] = 'another-stale'
    fleet.sync(path, main)
    assert fleet.surface(x,y,40)['slot'] == 220184
    main.update(layoutVersion='support-changed', slots=[slot(21,1,82)])
    fleet.sync(path, main)
    assert not fleet.surface(x,y,40,slot=220184) and main['info']['deckEstimated'] == 0
    main.update(layoutVersion='supported-again', slots=[slot(21,1,82),slot(23,1,82)])
    fleet.sync(path, main)
    assert fleet.place(x,y,40,'sand_yellow',hit['top'])
    main.update(layoutVersion='confirmed', slots=main['slots']+[slot(22,1,84)], plannedSlots=[])
    fleet.sync(path, main)
    assert list(inst().GetIdsAttr().Get()).count(220184) == 1
    assert main['info']['deckEstimated'] == 0
    # A new port call with the same vessel and slot cannot inherit a mask.
    old = fleet.surface(x,y,40)
    assert fleet.take(old)
    main['info']['scheduleId'] = 'next-call'
    fleet.sync(path, main)
    assert not fleet.put(old) and not fleet.take(old)
    assert fleet.surface(x,y,40)['slot'] == 220184

    # Test a first-tier long box on an initially empty planned deck.
    main.update(layoutVersion='long', slots=[], plannedSlots=[dict(slot(22,1,82),size=45)])
    fleet.sync(path,main)
    assert fleet.surface(x,y,45)['slot'] is None
    assert not fleet.place(x,y,40,'oxide_red',z)
    assert fleet.place(x,y,45,'oxide_red',z)
    assert fleet.surface(x,y,45)['size'] == 45 and inst().GetScalesAttr().Get()[0][1] == 1.125
    main['info']['scheduleId'] = 'departure'


def check():
    stage = Usd.Stage.Open(str(ROOT / 'omniverse/scenes/waisi.usda'))
    session = stage.GetSessionLayer()
    # The host layer owns the device transforms and their ancestor.
    Sdf.CreatePrimInLayer(session, '/World')
    original = session.ExportToString()
    fleet = VesselFleet(stage)
    main = ship('A')
    other = ship('B', -170., direction='R')
    barges = [ship(f'F{i}', x, 681., length, 12.) for i, (x, length) in
              enumerate([(614., 93.), (709., 83.), (700., 64.), (695., 54.)])]
    rows = [main, other, *barges]
    fleet.align(rows)
    assert math.isclose(main['y'] * C - main['x'] * S, FRONT + 2 + 27.6 / 2)
    assert math.isclose((main['yaw'] - other['yaw']) % 360, 180.)
    assert math.isclose(barges[0]['y'] * C - barges[0]['x'] * S, REAR - 8.)
    assert '估算' in barges[2]['info']['placement']
    for a, b in zip(barges[1:], barges[2:]):
        assert (a['y'] - b['y']) * C - (a['x'] - b['x']) * S > 13.9

    main['structure'] = [
        dict(bayNo=f'{bay:02}', rowNum='11',
             vesselRowDTOs=[dict(rowNo=f'{r:02}', tierNum='11', vesselHNum='5') for r in range(11)])
        for bay in reversed(range(1, 40, 2))]
    main['slots'] = [slot(22, 1, 2), slot(22, 1, 82), slot(21, 0, 84),
                     slot(23, 0, 84), slot(23, 2, 82), slot(23, 1, 82),
                     slot(99, 99, 99), slot(3, 11, 82), slot(5, 1, 94)]
    main['plannedSlots'] = [slot(22, 1, 82), slot(22, 8, 82)]
    main['layoutVersion'] = 'first'
    other['info']['vslDeckmaxrows'] = 10
    other['slots'] = [slot(1, 1, 82), slot(1, 2, 82)]
    assert [round(b[0], 3) for b in _layout(other)[0]] == [-1.265, 1.265]
    for row in rows:
        path = device_path(row)
        with Usd.EditContext(stage, session):
            prim = UsdGeom.Xform.Define(stage, path)
            prim.AddTranslateOp().Set(Gf.Vec3d(row['x'], row['y'], 0))
            prim.AddRotateZOp().Set(row['yaw'])
            prim.GetPrim().CreateAttribute('smartPort:monitorKey', Sdf.ValueTypeNames.String).Set('ship/' + row['name'])
        fleet.sync(path, row)
    assert not stage.GetPrimAtPath('/World/PortPopulation/Berths').IsActive()
    path = device_path(main)
    base = path + '/Vessel'
    cad = base + '/Body/CAD'
    assert stage.GetPrimAtPath(cad).IsInstance()
    assert not stage.GetPrimAtPath(cad + '/Model').IsActive()
    assert not stage.GetPrimAtPath(cad + '/Deck/BayNumbers').IsActive()
    assert stage.GetPrimAtPath(cad + '/MarineDetails/Geometry')
    assert stage.GetPrimAtPath(base + '/Body/Name')
    assert not stage.GetPrimAtPath(device_path(barges[0]) + '/Vessel/Containers')
    hull = stage.GetPrimAtPath(cad + '/Hull/ContinuousTopsides')
    assert hull.IsInstanceProxy()
    shell = UsdGeom.Mesh(hull)
    assert shell.GetNormalsInterpolation() == UsdGeom.Tokens.faceVarying
    assert len(shell.GetNormalsAttr().Get()) == len(shell.GetFaceVertexIndicesAttr().Get())
    assert UsdShade.MaterialBindingAPI(hull).ComputeBoundMaterial()[0]
    assert monitor_key(stage, str(hull.GetPath())) == 'ship/A'
    assert monitor_key(stage, base + '/Containers') == 'ship/A'
    assert main['info']['deckRendered'] == 4 and main['info']['holdCount'] == 1
    assert main['info']['planRendered'] == 1
    assert stage.GetPrimAtPath(base + '/PlannedLoads')
    inst = UsdGeom.PointInstancer.Get(stage, base + '/Containers')
    assert list(inst.GetIdsAttr().Get()) == [220182, 210084, 230084, 230282]
    p = inst.GetPositionsAttr().Get()
    assert p[0][0] < 0 and p[1][0] == p[2][0] == 0 and p[3][0] > 0
    assert abs(p[0][1] - (p[1][1] + p[2][1]) / 2) < 1e-5
    # Both short boxes lack their tier 82. Preserve the IDs but show them
    # on deck, at the same height as the first container in the next row.
    assert abs(p[1][2]-p[0][2])<1.e-5 and abs(p[2][2]-p[0][2])<1.e-5
    assert abs(WATER+p[1][2]-main['info']['deckZ'])<1.e-5
    assert main['info']['deckAdjusted']==2
    # A wide upper box can sit on two independently addressed 20 ft
    # lower boxes. The first/last pairs should clear both ends and bridge.
    full = dict(main, slots=[slot(bay, 0, 82) for bay in range(1, 40, 2)]
                + [slot(bay, 0, 84) for bay in range(2, 40, 4)])
    boxes, _, _ = _layout(full)
    assert len(boxes) == 30
    sy = main['length'] / 248
    for x, y, z, size, code in boxes:
        half = 3.029 if size == 20 else 6.096
        assert y - half > 12 * sy and y + half < 231 * sy
        assert y + half < 153 * sy or y - half > 173 * sy
        if size == 40:
            supports = [b for b in boxes if b[3] == 20 and abs(b[1] - y) < half]
            assert len(supports) == 2 and abs(sum(b[1] for b in supports) - y * 2) < 1e-5
    assert len(inst.GetExtentAttr().Get()) == 2
    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default', 'render'])
    floor = bounds.ComputeWorldBound(inst.GetPrim()).ComputeAlignedRange().GetMin()[2]
    assert abs(floor - main['info']['deckZ']) < .001
    prototype = stage.GetPrimAtPath(cad).GetPrototype()
    first = session.ExportToString()
    fleet.sync(path, main)
    assert first == session.ExportToString()
    deck_handling(stage, fleet, main, other)
    main.update(slots=[], plannedSlots=[], layoutVersion='empty')
    fleet.sync(path, main)
    assert not stage.GetPrimAtPath(base + '/Containers')
    assert not stage.GetPrimAtPath(base + '/PlannedLoads')
    assert stage.GetPrimAtPath(cad).GetPrototype() == prototype
    fleet.close()
    assert not stage.GetPrimAtPath(ASSETS)
    assert stage.GetPrimAtPath('/World/PortPopulation/Berths').IsActive()
    with Usd.EditContext(stage, session):
        stage.RemovePrim('/World/ProductionMonitor')
    assert not stage.GetRootLayer().dirty
    assert session.ExportToString() == original
    print('Waisi vessels: mooring, real/forecast cargo, CAD, picking, restore OK')


if __name__ == '__main__':
    initial_scene()
    check()
