"""Offline Waisi USD checks. Run with Kit Python, no live broker or renderer."""
import math
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
from pxr import Gf, Tf, Usd, UsdGeom, UsdShade

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'omniverse/scripts'))
from port_mqtt_stacks import BAY_OUTLINES, HEIGHT, LOADS, LONG, OUTLINE, SHORT, WIDTH, YARD_OUTLINES, YardStacks
from port_mqtt_view import BAY_CAMERA, HOME_CAMERA, OVERVIEW, YARD_CAMERA, MonitorView
from port_mqtt_hud import bay_labels, covered_outline
from port_yard_models import NUMBERS
from port_container_markings import glyphs
from waisi_wear import configure_wear


def row(bay, lane, level, size=40, iso='G1'):
    return dict(bay=f'{bay:02}', row=str(lane), level=str(level), containerSize=str(size),
                isoCd=iso, id=f'{bay}_{lane}_{level}')


def check_lift_appearance(stage):
    configure_wear(stage)
    original = stage.GetSessionLayer().ExportToString()
    stacks = YardStacks(stage)
    time = Usd.TimeCode.Default()

    def instance(inst):
        index, = inst.GetProtoIndicesAttr().Get()
        mesh = stage.GetPrimAtPath(inst.GetPrototypesRel().GetTargets()[index])
        local, = inst.ComputeInstanceTransformsAtTime(time, time)
        return mesh, local * UsdGeom.XformCache().GetLocalToWorldTransform(inst.GetPrim())

    for block, turn, size, iso in [('2C', 0., 40, '45G1'), ('2B', 180., 20, '22G1'),
                                   ('19', 180., 45, 'L5G1')]:
        yard = stacks.yards[block]
        data = [dict(row(17 if size == 20 else 18, 6, 1, size, iso), number='CSQU3054383')]
        stacks.sync(block, data)
        source, before = instance(yard.inst)
        box, = yard.boxes.values()
        stock = np.array(stage.GetPrimAtPath(NUMBERS+'Yard_'+block).GetAttribute('points').Get())
        location = block + str(box.slot).zfill(4)
        stacks.highlight(location)
        assert len(stage.GetPrimAtPath(OUTLINE).GetAttribute('points').Get()) == 24
        hit = stacks.hit_slot(str(yard.inst.GetPath()), (box.x, box.y, box.top))
        assert hit['block'] == block and hit['row'] == 6 and hit['level'] == 1
        assert stacks.take(box)
        stacks.highlight(location)
        assert not stage.GetPrimAtPath(OUTLINE)
        stacks.carry(box, box.x, box.y, box.yaw + turn, box.bottom)
        load = stacks.held[box][0].GetAttr().GetPrim()
        assert load.IsA(UsdGeom.PointInstancer)
        body, after = instance(UsdGeom.PointInstancer(load))
        assert Gf.IsClose(before, after, 1e-4)
        local = np.array(body.GetChild('StockNumber').GetAttribute('points').Get())
        world = local @ np.array(after)[:3, :3] + np.array(after)[3, :3]
        np.testing.assert_allclose(world, stock, atol=.0002, rtol=0)
        roof = local.reshape(4, 11, 4, 3)[-1] * np.array(load.GetAttribute('scales').Get())[0]
        stretch = 45 / 40 if size == 45 else 1.
        assert np.allclose(roof[:, :, 1].mean() + box.length/2, .088 * stretch)
        assert np.allclose(roof[:, :, 2], box.height - .001)
        assert np.isclose(np.ptp(roof[:, :, 1]), .096)
        for attr in ('points', 'faceVertexIndices', 'primvars:displayColor', 'primvars:st'):
            assert source.GetAttribute(attr).Get() == body.GetAttribute(attr).Get()
        for name in ('PaintedRoof', 'AgedSides'):
            for mesh in (source, body):
                subset = mesh.GetChild(name)
                mat = UsdShade.MaterialBindingAPI(subset).ComputeBoundMaterial()[0]
                assert mat and mat.GetPath().GetParentPath() == subset.GetPath()
        stacks.sync(block, data)
        assert list(yard.inst.GetInvisibleIdsAttr().Get()) == [box.slot]
        stacks.carry(box, box.x, box.y, box.yaw + turn, box.bottom+5.)
        same, lifted = instance(UsdGeom.PointInstancer(load))
        assert same == body
        assert Gf.IsClose(lifted, before * Gf.Matrix4d(1).SetTranslate(Gf.Vec3d(0, 0, 5)), 1e-4)
        stacks.restore(box)
        assert not load and not yard.inst.GetInvisibleIdsAttr().Get()
    stacks.close()
    assert stage.GetSessionLayer().ExportToString() == original
    print('Verified stock and lifted 20/40HC/45 boxes share geometry, orientation, paint and weathering')


def check_early_removal(stage):
    stacks = YardStacks(stage)
    rows = [row(18, 6, level) for level in (1, 2)]
    yard = stacks.yards['2C']
    stacks.sync('2C', rows)
    lower, upper = yard.boxes.values()
    assert not stacks.take_recent(upper)
    stacks.sync('2C', rows[:1])
    assert stacks.take_recent(upper) and not stacks.take_recent(upper)
    stacks.carry(upper, upper.x, upper.y, upper.yaw, 10.)
    assert stacks.nearest(upper.x, upper.y, upper.yaw).id == lower.id
    stacks.sync('2C', rows)
    assert list(yard.inst.GetInvisibleIdsAttr().Get()) == [upper.slot]
    stacks.restore(upper)
    assert not yard.inst.GetInvisibleIdsAttr().Get()
    lower, upper = yard.boxes.values()
    stacks.sync('2C', [])
    assert not stacks.take_recent(lower)
    stacks.sync('2C', [])
    assert not stacks.take_recent(upper)
    stacks.sync('2C', rows)
    upper = yard.boxes[1862]
    stacks.sync('2C', [rows[0], dict(rows[1], row='5')])
    assert not stacks.take_recent(upper)
    stacks.close()
    print('Verified early stock removal, single claim, refresh, expiry and relocated IDs')


def check_bay_view(stage):
    original = stage.GetSessionLayer().ExportToString()
    viewport = SimpleNamespace(camera_path=OVERVIEW, resolution=(1920,1080))
    view = MonitorView(stage, viewport)
    view.stacks = stacks = YardStacks(stage)
    assert not view.label_kinds and view.layer_limit == 9
    view.show_overview()
    assert viewport.camera_path == HOME_CAMERA
    camera = UsdGeom.Camera.Get(stage, HOME_CAMERA).GetCamera(0)
    matrix = camera.frustum.ComputeViewMatrix()*camera.frustum.ComputeProjectionMatrix()
    for yard in stacks.yards.values():
        ring = [matrix.Transform(p) for p in yard.perimeter()]
        assert abs(ring[0][1]-ring[1][1]) < .001
        for x,y,z in ring:
            assert .10 < .5+.5*x < .9 and .12 < .5-.5*y < .88 and abs(z) < 1
    viewport.camera_path = YARD_CAMERA
    assert view.select('overview')
    view.tick()
    assert viewport.camera_path == HOME_CAMERA
    viewport.camera_path = OVERVIEW
    # The source asset numbers the demonstration stock in reverse. Verify
    # that clicking the topmost box now selects the measured physical lane.
    demo = stacks.yards['1B']
    high = max(demo.bay_boxes(88),key=lambda b:b.top)
    lane = high.slot//10%10
    assert math.dist(demo.at(88,lane)[:2],(high.x,high.y))<.01
    assert stacks.hit_slot(str(demo.inst.GetPath()),(high.x,high.y,high.top))['row']==lane
    view.layer_limit = 1
    kinds = [('FR','flat_rack_40ft'),('TK','tank_20ft'),('OT','open_top_40ft'),
             ('RF','reefer_40ft'),('DG','dangerous_40ft'),('GP','')]
    stock = [dict(row(18,i,1,20 if kind=='TK' else 40),containerType=kind,number=f'TEST000000{i}')
             for i,(kind,_) in enumerate(kinds,1)]
    stock[0]['ownerCode']='ABC'
    stacks.sync('25',stock)
    yard = stacks.yards['25']
    assert yard.boxes[1811].owner_code=='ABC' and 'ABC' not in repr(yard.boxes[1811])
    targets = yard.inst.GetPrototypesRel().GetTargets()
    for index,(_,model) in zip(yard.inst.GetProtoIndicesAttr().Get(),kinds):
        if model:
            assert targets[index].name == model
            assert not stage.GetPrimAtPath(targets[index]).GetChild('ContainerNumber').IsActive()
        else:
            assert index < 12
    numbers = stage.GetPrimAtPath(NUMBERS+'Yard_25')
    ink = numbers.GetAttribute('primvars:st:indices')
    points = np.array(numbers.GetAttribute('points').Get()).reshape(len(kinds), 4, 11, 4, 3)
    for faces, box, offset in zip(points, yard.boxes.values(), (.089, .499, .127, .088, .088, .088)):
        # Transform the batch back to door-relative coordinates independently
        # of the display camera. The AIRS number occupies the first 11 of 16 cells.
        yaw = math.radians(box.yaw)
        c, s = math.cos(yaw), math.sin(yaw)
        door, left, right, roof = (faces - [box.x, box.y, box.bottom]) @ [[s,c,0],[-c,s,0],[0,0,1]]
        pitch = .16 * 5.75 / 7.76
        for sign, side in ((-1, left), (1, right)):
            assert np.allclose(side[:,:,0], sign*1.23, atol=.0002)
            assert np.allclose(side[:,:,1].mean(axis=1) + box.length/2,
                               1.30 + sign*(np.arange(11)-7.5)*pitch, atol=.0002)
            assert abs(side[:,:,2].mean() - (.226 if box.model.startswith('flat_rack') else 2.22)) < .0002
        assert abs(roof[:,:,1].mean() + box.length/2 - offset) < .0002
        assert np.allclose(roof[:,:,0].mean(axis=1), (np.arange(11)-7.5)*.125*5.75/7.76, atol=.0002)
        if not box.model:
            assert door[:,:,0].min() > .22 and door[:,:,0].max() < 1.1
            assert door[:4,:,0].max() < .57 and door[4:,:,0].min() > .655
            assert abs(door[:,:,2].mean() - 1.997) < .0002
    assert [v//4 for v in list(ink.Get())[:44:4]] == glyphs('TEST0000001',False)
    selected = yard.boxes[1811]
    assert stacks.stock_number('251811') == 'TEST0000001'
    assert stacks.take(selected)
    assert not stacks.stock_number('251811')
    stacks.carry(selected,selected.x,selected.y,selected.yaw,8.)
    cargo = stacks.held[selected][0].GetAttr().GetPrim().GetChild('CAD')
    assert cargo.GetChild('StockNumber')
    stride = points.shape[1] * 11 * 4
    assert max(list(ink.Get())[:stride]) < 4
    assert max(list(ink.Get())[stride:2*stride]) > 4
    stacks.restore(selected)
    assert max(list(ink.Get())[:stride]) > 4
    stacks.sync('25',[])
    assert not stage.GetPrimAtPath(NUMBERS+'Yard_25')
    assert not stacks.bay_section('340411')['measured']
    rows = [row(b, 2, 1) for b in (6, 10, 14, 22, 26, 30)]
    rows.extend(row(18, r, z, 45, 'L5G1') for r in range(1,7) for z in range(1, 4))
    for block, rect in [('34',(0.,.09,.53,.79)), ('29',(.4,.09,.53,.79))]:
        stacks.sync(block, rows)
        yard = stacks.yards[block]
        view.highlight = (None, block+'1842', 1e12, rect)
        view.update_bay_view()
        assert viewport.camera_path == BAY_CAMERA
        assert yard.cutaway == {6,10,14,22,26,30} and not yard.hidden
        assert set(yard.inst.GetInvisibleIdsAttr().Get()) == {621,1021,1421,2221,2621,3021}
        assert len(stage.GetPrimAtPath(BAY_OUTLINES+'/Context').GetAttribute('points').Get()) == 6*6*16
        assert not stage.GetPrimAtPath(BAY_OUTLINES+'/Bounds')
        assert yard.wire_slot(621) and yard.wire_slot(3021)
        assert stacks.outlined is yard.boxes[1842]
        section = view.status()['baySection']
        assert section['measured'] and section['lanes'] == {str(r):[1,2,3] for r in range(1,7)}
        # Both lane orientations. Include 45 ft high-cube corners, not just centres.
        cam = UsdGeom.Camera.Get(stage,BAY_CAMERA).GetCamera(0)
        matrix = cam.frustum.ComputeViewMatrix()*cam.frustum.ComputeProjectionMatrix()
        assert len(covered_outline(stacks,*viewport.resolution,matrix))==8
        for corner in stage.GetPrimAtPath(BAY_OUTLINES+'/Context').GetAttribute('points').Get():
            x,y,z = matrix.Transform(Gf.Vec3d(corner))
            assert rect[0] < .5+.5*x < rect[0]+rect[2] and abs(z)<1
            assert rect[1] < .5-.5*y < rect[1]+rect[3]
        centers = []
        for lane in (1,6):
            center = yard.at(18,lane)
            projected = Gf.Vec4d(*center,1)*matrix
            centers.append(projected[0]/projected[3])
            for dx in (-1.22,1.22):
                for dy in (-6.86,6.86):
                    for dz in (0.,2.896*3):
                        corner = center+yard.matrix.TransformDir(Gf.Vec3d(dx,dy,dz))
                        x,y,z,w = Gf.Vec4d(*corner,1)*matrix
                        assert rect[0] < .5+.5*x/w < rect[0]+rect[2]
                        assert rect[1] < .5-.5*y/w < rect[1]+rect[3] and abs(z)<w
        assert centers[0] < centers[1]
        badges = bay_labels(yard, block+'1842', *viewport.resolution, matrix)
        assert [selected for _,_,selected in badges] == [False,False,False,True,False,False]
        view.highlight = (None, block+'1842', 1e12, rect, True)
        view.update_bay_view()
        assert yard.focus_slot == 1842 and all(yard.in_view(b.slot) for b in yard.bay_boxes(18))
        assert len(view.bay_section(block+'1842')['lanes'])==6
        cam = UsdGeom.Camera.Get(stage,BAY_CAMERA).GetCamera(0)
        matrix = cam.frustum.ComputeViewMatrix()*cam.frustum.ComputeProjectionMatrix()
        box = yard.boxes[1842]
        for dx in (-1.22,1.22):
            for dy in (-6.86,6.86):
                for z in (box.bottom,box.top):
                    point = Gf.Vec3d(box.x,box.y,z)+yard.matrix.TransformDir(Gf.Vec3d(dx,dy,0))
                    x,y,z = matrix.Transform(point)
                    assert rect[0] < .5+.5*x < rect[0]+rect[2] and abs(z)<1
                    assert rect[1] < .5-.5*y < rect[1]+rect[3]
        view.highlight = (None, block+'1842', 1e12, rect)
        view.update_bay_view()
        assert yard.focus_slot == 1842 and yard.in_view(1843)
        for slot, visible in [(1421,False),(1843,True)]:
            box = yard.boxes[slot]
            assert bool(stacks.hit_slot(str(yard.inst.GetPath()), (box.x,box.y,box.top))) == visible
            assert stacks.roof(box.x,box.y,box.yaw)[1] is box
        view.highlight = (None, block+'1843', 1e12, rect)
        view.update_bay_view()
        assert stacks.outlined is box
        assert not covered_outline(stacks,*viewport.resolution,matrix)
        assert stacks.take(box)
        view.update_bay_view()
        assert not stacks.outlined and view.status()['baySection']['lanes']['4']==[1,2]
        stacks.restore(box)
        view.update_bay_view()
        assert stacks.outlined is box
        view.highlight = (None, block+'1843', 0., rect)
        view.update_bay_view()
        assert viewport.camera_path == OVERVIEW and not stacks.outlined
        assert not yard.cutaway and not yard.hidden
        assert set(yard.inst.GetInvisibleIdsAttr().Get()) == {s for s in yard.boxes if s%10>1}
    view.highlight = (None,'291843',1e12,rect)
    view.update_bay_view()
    viewport.camera_path = '/World/SmartPortWebCamera'
    view.update_bay_view()
    assert yard.cutaway=={6,10,14,22,26,30} and stacks.outlined is yard.boxes[1843]
    assert viewport.camera_path == '/World/SmartPortWebCamera'
    view.highlight = None
    view.update_bay_view()
    assert not yard.cutaway and not stacks.outlined and viewport.camera_path == '/World/SmartPortWebCamera'
    rect = (.01,.08,.92,.48)
    view.yard_frame = None, rect
    view.update_bay_view()
    cam = UsdGeom.Camera.Get(stage,YARD_CAMERA).GetCamera(0)
    matrix = cam.frustum.ComputeViewMatrix()*cam.frustum.ComputeProjectionMatrix()
    for yard in stacks.yards.values():
        ring = [matrix.Transform(p) for p in yard.perimeter()]
        assert abs(ring[0][1]-ring[1][1])<.001
        for x,y,z in ring:
            assert rect[0] < .5+.5*x < rect[0]+rect[2] and abs(z)<1
            assert rect[1] < .5-.5*y < rect[1]+rect[3]
    for block in ('25', '34', '30', '29'):
        view.yard_frame = block, rect
        view.yard_lights = (None, frozenset({'25','34'}), block, 1e12)
        view.update_bay_view()
        assert viewport.camera_path == YARD_CAMERA
        assert stage.GetPrimAtPath(YARD_OUTLINES+'/Areas')
        assert len(stage.GetPrimAtPath(YARD_OUTLINES+'/Focus').GetAttribute('points').Get()) == 8
        cam = UsdGeom.Camera.Get(stage,YARD_CAMERA).GetCamera(0)
        matrix = cam.frustum.ComputeViewMatrix()*cam.frustum.ComputeProjectionMatrix()
        corners = stacks.yards[block].perimeter()
        projected = [matrix.Transform(p) for p in corners]
        assert abs(projected[0][1]-projected[1][1]) < .0001
        for point in corners:
            for z in (0.,18.):
                x,y,_ = matrix.Transform(point+Gf.Vec3d(0.,0.,z))
                assert rect[0] < .5+.5*x < rect[0]+rect[2]
                assert rect[1] < .5-.5*y < rect[1]+rect[3]
        # Opposing blocks put row 1 on different sides of the overhead view.
        yard = stacks.yards[block]
        hidden = yard.inst.GetInvisibleIdsAttr().Get()
        heights = []
        path = YARD_OUTLINES+'/Lane'
        lights = view.yard_lights
        for lane in range(1,7):
            view.yard_lights = lights+(lane,)
            view.update_bay_view()
            assert not stage.GetPrimAtPath(path)
            heights.append(matrix.Transform(yard.at(min(yard.bays),lane))[1])
            assert stage.GetPrimAtPath(YARD_OUTLINES+'/Focus')
            assert stage.GetPrimAtPath(YARD_OUTLINES+'/Areas')
            assert viewport.camera_path==YARD_CAMERA and yard.inst.GetInvisibleIdsAttr().Get()==hidden
        if block=='29':
            assert heights[0]<heights[-1]
        elif block=='30':
            assert heights[0]>heights[-1]
        view.yard_lights = lights+(0,)
        view.update_bay_view()
        assert not stage.GetPrimAtPath(path) and stage.GetPrimAtPath(YARD_OUTLINES+'/Focus')
    view.highlight = (None,'291843',1e12,rect)
    view.update_bay_view()
    assert viewport.camera_path == BAY_CAMERA and not stage.GetPrimAtPath(YARD_OUTLINES)
    view.highlight = None
    view.yard_lights = (None, frozenset({'25'}), '', 0.)
    view.update_bay_view()
    assert viewport.camera_path == YARD_CAMERA and not stage.GetPrimAtPath(YARD_OUTLINES)
    # Sparse 20 ft bay between mixed neighbouring stacks, including an empty row.
    view.layer_limit = 9
    yard = stacks.yards['30']
    rows = [row(b,3,1,20) for b in (1,3,5,9,11,13)]
    rows += [row(7,2,1,20),row(7,5,1,20),row(7,5,2,20,'25G1')]
    assert stacks.sync('30',rows) == 9
    # Scene picks and arrow switches frame the actual selected box, not
    # just its bay. Follow changes in row and height in the same bay.
    pose=None
    for code in (721,751,752):
        view.highlight = (None,'30'+str(code).zfill(4),1e12,rect,False)
        view.update_bay_view()
        assert viewport.camera_path==BAY_CAMERA
        cam=UsdGeom.Camera.Get(stage,BAY_CAMERA).GetCamera(0)
        assert pose!=cam.transform
        pose=cam.transform
        box=yard.boxes[code]
        matrix=cam.frustum.ComputeViewMatrix()*cam.frustum.ComputeProjectionMatrix()
        x,y,_=matrix.Transform(Gf.Vec3d(box.x,box.y,(box.top+box.bottom)/2))
        assert abs(.5+.5*x-rect[0]-.5*rect[2])<.001
        assert abs(.5-.5*y-rect[1]-.5*rect[3])<.001
        assert yard.cutaway=={1,3,5,9,11,13} and all(yard.in_view(s) for s in (721,751,752))
        assert stacks.outlined is yard.boxes[code]
        assert not stage.GetPrimAtPath(BAY_OUTLINES+'/Bounds')
        context = UsdGeom.Mesh.Get(stage,BAY_OUTLINES+'/Context')
        assert context.GetPrim().GetAttribute('primvars:doNotCastShadows').Get()
        assert len(context.GetPointsAttr().Get())==6*6*16
        selected = UsdGeom.BasisCurves.Get(stage,OUTLINE).GetDisplayColorAttr().Get()[0]
        assert selected[0]>selected[2] and context.GetDisplayColorAttr().Get()[0][2]>1.
    view.highlight=None
    view.update_bay_view()
    assert not stacks.outlined and not stage.GetPrimAtPath(BAY_OUTLINES) and not yard.cutaway
    view.yard_lights = (None, frozenset({'30'}), '30', 1e12, 5)
    view.highlight = (None,'3007',1e12,rect,True)
    view.update_bay_view()
    assert not stacks.outlined and stage.GetPrimAtPath(YARD_OUTLINES+'/Focus')
    assert not stage.GetPrimAtPath(YARD_OUTLINES+'/Lane')
    assert view.status()['baySection']['lanes'] == {'2':[1],'5':[1,2]}
    assert not bay_labels(yard,'3007',*viewport.resolution,matrix)
    def points(name):
        return stage.GetPrimAtPath(BAY_OUTLINES+'/'+name).GetAttribute('points').Get()
    # Row 5 stays solid. The other row of bay 7 joins the four neighbours.
    assert yard.cutaway=={3,5,9,11} and len(points('Context'))==5*16
    assert set(yard.inst.GetInvisibleIdsAttr().Get())=={331,531,721,931,1131}
    assert yard.in_view(751) and yard.in_view(752) and not yard.in_view(721)
    assert stacks.hit_slot(BAY_OUTLINES+'/Context',points('Context')[0])['bay'] in yard.cutaway
    assert len(points('Bounds'))==24
    corners = [yard.inverse.Transform(Gf.Vec3d(p)) for p in points('Bounds')]
    for i,span in enumerate((abs(yard.lanes[5]-yard.lanes[2])+WIDTH,SHORT,HEIGHT+2.896)):
        assert abs(max(p[i] for p in corners)-min(p[i] for p in corners)-span)<.001
    cam = UsdGeom.Camera.Get(stage,BAY_CAMERA).GetCamera(0)
    matrix = cam.frustum.ComputeViewMatrix()*cam.frustum.ComputeProjectionMatrix()
    assert abs(matrix.Transform(yard.at(5,1))[1]-matrix.Transform(yard.at(9,1))[1])<.0001
    for point in points('Bounds'):
        x,y,z = matrix.Transform(Gf.Vec3d(point))
        assert rect[0] < .5+.5*x < rect[0]+rect[2] and abs(z)<1
        assert rect[1] < .5-.5*y < rect[1]+rect[3]
    box = yard.boxes[752]
    assert stacks.take(box)
    view.update_bay_view()
    assert not stage.GetPrimAtPath(YARD_OUTLINES+'/Lane')
    assert yard.in_view(751) and not yard.in_view(752)
    assert abs(max(p[2] for p in points('Bounds'))-min(p[2] for p in points('Bounds'))-HEIGHT)<.001
    stacks.restore(box)
    view.highlight = (None,'300751',1e12,rect,True)
    view.update_bay_view()
    assert not stage.GetPrimAtPath(BAY_OUTLINES+'/Bounds')
    assert len(points('Context'))==7*16 and stacks.outlined is yard.boxes[751]
    assert yard.in_view(751) and yard.in_view(752) and yard.wire_slot(131)
    assert stacks.roof(box.x,box.y,box.yaw)[1] is box
    cam = UsdGeom.Camera.Get(stage,BAY_CAMERA).GetCamera(0)
    matrix = cam.frustum.ComputeViewMatrix()*cam.frustum.ComputeProjectionMatrix()
    for pt in (yard.at(7,5),yard.at(5,3),yard.at(9,3)):
        assert abs(matrix.Transform(pt)[2])<1
    assert stacks.take(box)
    view.update_bay_view()
    assert len(points('Context'))==7*16
    view.highlight = None
    view.update_bay_view()
    assert viewport.camera_path == YARD_CAMERA and not stage.GetPrimAtPath(BAY_OUTLINES)
    assert set(yard.inst.GetInvisibleIdsAttr().Get())=={752}
    stacks.restore(box)
    view.yard_lights=None
    # Short and long boxes with gaps in the numbering. Lifting the only
    # box in a neighbouring bay makes the next occupied stack visible as wire.
    mixed = [row(b,3,1,20 if b%2 else 40) for b in (1,4,9,12,17,22,25,29)]
    assert stacks.sync('30',mixed)==8
    view.highlight=(None,'301231',1e12,rect,False)
    view.update_bay_view()
    assert yard.cutaway=={1,4,9,17,22,25} and len(points('Context'))==6*6*16
    assert yard.in_view(2931)
    neighbour=yard.boxes[931]
    assert stacks.take(neighbour)
    view.update_bay_view()
    assert yard.cutaway=={1,4,17,22,25,29}
    stacks.restore(neighbour)
    view.highlight=(None,'300131',1e12,rect,False)
    view.update_bay_view()
    assert yard.cutaway=={4,9,12,17,22,25} and stacks.outlined is yard.boxes[131]
    view.highlight=None
    view.update_bay_view()
    check_steady_selection(stage,view,rect)
    check_lane_frames(stage,view,rect)
    view.close()
    stacks.close()
    assert stage.GetSessionLayer().ExportToString() == original
    print('Verified bay section, reversible cutaway, hidden levels, lift, camera fit and manual takeover')


def check_steady_selection(stage,view,rect):
    # Video case: 12 block, 07 bay, row 3 tier 3, with mixed 20/40 ft neighbours.
    stacks = view.stacks
    yard = stacks.yards['12']
    stock = [row(b,r,h,20 if b%2 else 40) for b in (2,5,7,10,14)
             for r in range(1,7) for h in range(1,4)]
    assert stacks.sync('12',stock)==90
    view.layer_limit=9
    view.yard_lights=(None,frozenset({'12'}),'12',1e12,0)
    view.highlight=(None,'120733',1e12,rect,True)
    view.update_bay_view()
    context=BAY_OUTLINES+'/Context'
    mesh=UsdGeom.Mesh.Get(stage,context)
    points=mesh.GetPointsAttr()
    assert yard.cutaway=={2,5,10,14} and stacks.outlined is yard.boxes[733]
    assert UsdGeom.Mesh.ValidateTopology(mesh.GetFaceVertexIndicesAttr().Get(),
                                         mesh.GetFaceVertexCountsAttr().Get(),len(points.Get()))[0]
    # Exactly one hollow rim per stack. Its four strips meet without overlap.
    assert len(points.Get())==4*6*16
    hits=[stacks.hit_slot(context,p) for p in points.Get()[::16]]
    assert {(p['bay'],p['row'],p['level']) for p in hits}=={
        (b,r,3) for b in yard.cutaway for r in range(1,7)}

    stacks.animate_yard_marks(BAY_CAMERA,1e10,steady=True)
    changes=[]
    def changed(notice,sender):
        for path in (*notice.GetResyncedPaths(),*notice.GetChangedInfoOnlyPaths()):
            if str(path).startswith((BAY_CAMERA,BAY_OUTLINES,OUTLINE,YARD_OUTLINES)):
                changes.append(str(path))
    listener=Tf.Notice.Register(Usd.Notice.ObjectsChanged,changed,stage)
    try:
        for frame in range(170):
            if frame==85:
                stacks.sync('12',stock[::-1])
            view.update_bay_view()
            stacks.animate_yard_marks(BAY_CAMERA,1e10+(frame+1)/30,steady=True)
        assert not changes,changes
        assert stacks.outlined is yard.boxes[733]
    finally:
        listener.Revoke()
    # A lift changes the actual pick height without removing the mesh.
    top=yard.boxes[213]
    assert stacks.take(top)
    view.update_bay_view()
    assert points and stacks.hit_slot(context,points.Get()[0])['level']==2
    stacks.restore(top)
    view.update_bay_view()
    assert stacks.hit_slot(context,points.Get()[0])['level']==3
    view.layer_limit=1
    view.update_bay_view()
    assert all(stacks.hit_slot(context,p)['level']==1 for p in points.Get()[::16])
    view.layer_limit=9
    # Same slot, same revision. Camera angle alone must switch the display.
    view.update_bay_view()
    view.highlight=(None,'120733',1e12,rect,False)
    view.update_bay_view()
    assert not yard.overhead
    # Three boxes have 12 side faces and four shared horizontal planes.
    assert len(points.Get())==4*6*(3*4+4)*16
    view.highlight=(None,'120733',1e12,None)
    view.update_bay_view()
    assert not yard.overhead
    view.highlight=(None,'120733',1e12,rect,True)
    view.update_bay_view()
    view.highlight=(None,'120733',1e12,None)
    view.update_bay_view()
    assert yard.overhead and len(points.Get())==4*6*16
    view.highlight=view.yard_lights=None
    view.update_bay_view()
    assert not yard.cutaway and not stage.GetPrimAtPath(BAY_OUTLINES)
    print('Verified 120733 across 170 updates, refresh, lift, layer limits and view changes')


def check_lane_frames(stage,view,rect):
    """35/02 with a row-1 card open and row 2 selected, then an interior bay."""
    stacks=view.stacks
    yard=stacks.yards['35']
    untouched=stacks.yards['34'].inst.GetInvisibleIdsAttr().Get()
    bays=(2,5,7,10,14,17,22)
    stock=[dict(row(b,r,h,20 if b%2 else 45 if b==22 else 40,'45G1'),number=f'TEST{b:02}{r}{h}000')
           for b in bays for r in (1,2,6) for h in (1,2)]
    assert stacks.sync('35',stock)==len(stock)
    path=BAY_OUTLINES+'/Context'
    def set_lane(n):
        view.yard_lights=(None,frozenset({'34','35'}),'35',1e12,n)
        view.update_bay_view()
    def check_frames(scope,lane,overhead):
        assert not stage.GetPrimAtPath(YARD_OUTLINES+'/Lane')
        frames={s for s in yard.boxes if s//100 in scope and s//10%10!=lane and s not in yard.hidden}
        hidden=frames|yard.hidden
        assert set(yard.inst.GetInvisibleIdsAttr().Get())==hidden
        assert yard.numbers.hidden==hidden
        assert {s for s in yard.boxes if yard.in_view(s)}==set(yard.boxes)-hidden
        assert {s for s in yard.boxes if yard.wire_slot(s)}==frames
        assert stacks.yards['34'].inst.GetInvisibleIdsAttr().Get()==untouched
        mesh=UsdGeom.Mesh.Get(stage,path)
        points=mesh.GetPointsAttr().Get()
        assert UsdGeom.Mesh.ValidateTopology(mesh.GetFaceVertexIndicesAttr().Get(),
                                             mesh.GetFaceVertexCountsAttr().Get(),len(points))[0]
        color=mesh.GetDisplayColorAttr().Get()[0]
        assert color[0]==color[1]==color[2] and color[0]>2.
        assert UsdShade.Shader.Get(stage,path+'/Light/Surface').GetInput('emissiveColor').Get()==color
        assert mesh.GetPrim().GetAttribute('primvars:doNotCastShadows').Get()
        # Each two-tier stack has eight side rims and three horizontal rims.
        if overhead:
            top={s for s in frames if s+1 not in frames}
            assert len(points)==16*len(top)
            hits=[stacks.hit_slot(path,p) for p in points[::16]]
            assert {h['bay']*100+h['row']*10+h['level'] for h in hits}==top
        else:
            assert len(points)==16*(4*len(frames)+len(frames)+sum(s-1 not in frames for s in frames))
    view.layer_limit=9
    view.highlight=(None,'350211',1e12,rect,True)
    set_lane(0)
    camera=UsdGeom.Camera.Get(stage,BAY_CAMERA)
    pose=camera.GetCamera(0).transform
    assert yard.cutaway==set(bays)-{2}
    set_lane(2)
    check_frames(set(bays),2,True)
    assert stacks.outlined is None
    assert camera.GetCamera(0).transform==pose
    assert stacks.stock_number('350211')=='TEST0211000'
    assert view.bay_section('3502')['lanes']=={'1':[1,2],'2':[1,2],'6':[1,2]}
    target=yard.boxes[212]
    assert stacks.roof(target.x,target.y,target.yaw,target.length)[1] is target
    assert stacks.take(target)
    view.update_bay_view()
    check_frames(set(bays),2,True)
    stacks.restore(target)
    set_lane(1)
    check_frames(set(bays),1,True)
    assert stacks.outlined is yard.boxes[211]
    # The selected row can itself be empty. Only occupied slots have rims.
    set_lane(4)
    check_frames(set(bays),4,True)
    view.highlight=(None,'351021',1e12,rect,False)
    set_lane(2)
    check_frames(set(bays),2,False)
    pose=camera.GetCamera(0).transform
    set_lane(6)
    check_frames(set(bays),6,False)
    assert camera.GetCamera(0).transform==pose
    # Switching to a manually controlled camera must not cancel the row
    # filter, jump back to the bay camera, or lose the actual stock on refresh.
    view.viewport.camera_path=YARD_CAMERA
    view.update_bay_view()
    assert view.viewport.camera_path==YARD_CAMERA
    check_frames(set(bays),6,True)
    assert stacks.sync('35',stock[::-1])==len(stock)
    set_lane(2)
    check_frames(set(bays),2,True)
    view.highlight=(None,'3522',1e12,rect,True)
    view.update_bay_view()
    check_frames({7,10,14,17,22},2,True)
    assert yard.boxes[2212].length==13.716
    # An expired row lease reverts to the regular bay cutaway.
    view.yard_lights=(None,frozenset({'35'}),'35',0.,2)
    view.update_bay_view()
    assert not yard.focus_lane and yard.in_view(2212) and not yard.in_view(1722)
    view.highlight=(None,'351021',1e12,rect,False)
    set_lane(2)
    set_lane(0)
    assert not stage.GetPrimAtPath(YARD_OUTLINES+'/Lane')
    assert yard.in_view(1011) and yard.in_view(1021)
    assert set(yard.inst.GetInvisibleIdsAttr().Get())=={s for s in yard.boxes if s//100!=10}
    normal=UsdGeom.Mesh.Get(stage,path).GetDisplayColorAttr().Get()[0]
    assert normal[0]<normal[2]
    view.highlight=None
    view.yard_lights=None
    view.update_bay_view()
    assert not yard.focus_lane and not yard.inst.GetInvisibleIdsAttr().Get()
    assert not stage.GetPrimAtPath(path) and not yard.numbers.hidden
    print('Verified white row cutaway for whole bays and single boxes, selected solids, picks, lifts and restoration')


def check():
    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    original = stage.GetSessionLayer().ExportToString()
    plates = '/World/ContainerMarkings/Yard_24'
    assert stage.GetPrimAtPath(plates).IsActive()
    stacks = YardStacks(stage)
    assert not stage.GetPrimAtPath(plates).IsActive()
    assert stage.GetPrimAtPath(plates + '_Corners').IsActive()
    yard = stacks.yards['24']
    inst = yard.inst
    other = stacks.yards['3C'].inst
    untouched = other.GetPositionsAttr().Get()
    parked = inst.GetPositionsAttr().Get()
    demo = next(iter(yard.boxes.values()))
    assert stacks.roof(demo.x, demo.y, demo.yaw)[0] > 0
    assert not stacks.nearest(demo.x, demo.y, demo.yaw).real
    assert stacks.sync('XX', []) is None
    assert stacks.sync('24', [row(999, 0, 1)]) is None
    assert inst.GetPositionsAttr().Get() == parked

    rows = [row(2, 1, 1), row(2, 1, 2, iso='45G1'), row(6, 1, 1), row(9, 6, 1, 20)]
    assert stacks.sync('24', rows) == len(rows)
    assert other.GetPositionsAttr().Get() == untouched
    assert list(inst.GetIdsAttr().Get()) == [211, 212, 611, 961]
    x, y, floor = yard.at(2, 1)
    yaw = yard.yaw
    top, box = stacks.roof(x, y, yaw)
    assert box.slot == 212 and box.length == LONG and box.real
    assert math.isclose(top, floor+HEIGHT+2.896)
    assert stacks.nearest(x, y, yaw+180) is box
    assert stacks.nearest(x, y, yaw, SHORT) is None
    assert not stacks.take(yard.boxes[211])
    assert stacks.nearest(*yard.at(9, 6)[:2], yaw).length == SHORT
    assert stacks.roof(*yard.at(4, 1)[:2], yaw)[0] == top
    assert stacks.roof(*yard.at(2, 2)[:2], yaw) == (0., None)
    assert stacks.take(box) and not stacks.take(box)
    assert list(inst.GetInvisibleIdsAttr().Get()) == [212]
    assert math.isclose(stacks.roof(x, y, yaw)[0], floor+HEIGHT)
    stacks.carry(box, x, y, yaw, 11.)
    stacks.carry(box, x+2, y-1, yaw, 12.)
    load = stage.GetPrimAtPath(LOADS+'/Load_1')
    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default', 'render'])
    lifted = bounds.ComputeWorldBound(load).ComputeAlignedRange()
    assert abs(lifted.GetMin()[2]-12.) < 1e-4
    assert abs(lifted.GetMax()[2]-12.-2.896) < 1e-4
    assert abs(lifted.GetMidpoint()[0]-x-2) < .001
    stacks.sync('24', rows)
    assert list(inst.GetInvisibleIdsAttr().Get()) == [212]
    tx, ty, _ = yard.at(6, 1)
    assert stacks.place(box, tx, ty, yaw, floor+HEIGHT)
    assert not load
    assert stacks.nearest(tx, ty, yaw).id == box.id
    assert math.isclose(stacks.roof(x, y, yaw)[0], floor+HEIGHT)

    # Stale inventory must not duplicate an in-flight box without an ID.
    stacks.sync('24', [dict(r, id='') for r in rows])
    box = stacks.nearest(x, y, yaw)
    assert stacks.take(box)
    stacks.sync('24', rows)
    assert list(inst.GetInvisibleIdsAttr().Get()) == [212]
    stacks.restore(box)
    assert not inst.GetInvisibleIdsAttr().Get()
    assert math.isclose(stacks.roof(x, y, yaw)[0], top)
    # The measured row 6 trolley stop is closest to the truck lane.
    for block in ('1C', '2B', '3C', '24'):
        assert stacks.sync(block, [row(2, 1, 1), row(6, 6, 1)]) == 2
        live = stacks.yards[block]
        lane = stage.GetPrimAtPath('/World/PortMapData/Yard_'+block).GetAttribute('iecs:truckLaneCenter').Get()
        local = live.inverse.Transform(lane)
        assert abs(live.lanes[6]-local[0]) < abs(live.lanes[1]-local[0])
        assert stacks.nearest(*live.at(6, 6)[:2], live.yaw).slot == 661
    assert stacks.sync('24', []) == 0
    assert not stage.GetPrimAtPath(plates).IsActive()
    assert not inst.GetPositionsAttr().Get()
    assert stacks.roof(x, y, yaw) == (0., None)
    fallback = stacks.fallback(SHORT)
    stacks.carry(fallback, 0., 0., 0., 4.)
    assert not stacks.place(fallback, 9000., 9000., yaw, 4.)
    assert not stage.GetPrimAtPath(LOADS).GetChildren()
    stacks.close()
    assert stage.GetPrimAtPath(plates).IsActive()
    assert inst.GetPositionsAttr().Get() == parked
    assert stage.GetSessionLayer().ExportToString() == original
    assert not stage.GetRootLayer().dirty
    print('Verified real/demo yard indices, spreader clearance, lift, refresh, release and session cleanup')
    check_early_removal(stage)
    check_bay_view(stage)
    check_lift_appearance(stage)
    assert not stage.GetRootLayer().dirty


if __name__ == '__main__':
    check()
