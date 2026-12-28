"""Offline Waisi camera collision checks. Run with Kit Python and USD libs."""
import math
from pathlib import Path
import sys

from pxr import Sdf, Usd, UsdGeom

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / d) for d in ('omniverse/scripts', 'services', 'blender')]

from port_mqtt_bridges import AXIS, QUAY_YAW, SPANS
from port_mqtt_layer import Layer
from port_mqtt_vessels import vessel_session
from port_mqtt_waisi import mask_demo_fleet
from port_walk import WalkSurface


def terrain(walk):
    assert not walk.clear(2000., 2000.)
    assert walk.landing(2000., 2000.) is None
    assert walk.landing(math.nan, 10.) is None
    assert not walk.clear(10., 20.)  # The overview points at a stack.
    x, y, z = walk.landing(10., 20.)
    assert walk.clear(x, y) and math.dist((x, y), (10., 20.)) < 2.
    assert math.isclose(z, .045, abs_tol=.001) and z == walk.floor(x,y)
    assert walk.flight_floor(10., 20.) > 5.
    assert not walk.clear(123., -700.) and walk.flight_floor(123., -700.) > 7.
    cars = walk.layer.stage.GetPrimAtPath('/World/WaigaoqiaoReferenceFacilities/WesternService/VehicleStorage/Cars')
    car = cars.GetChildren()[0]
    cx,cy,_ = UsdGeom.XformCache().GetLocalToWorldTransform(car).ExtractTranslation()
    assert not walk.clear(cx,cy) and walk.flight_floor(cx,cy) >= 1.5
    assert walk.move(x, y, math.inf, 0.) == (x, y, z, True)
    assert walk.move(x, y, 0., 0.) == (x, y, z, False)

    # Test perpendicular and longitudinal sweeps on all five actual spans.
    a, b = AXIS
    for name, u, _, _ in SPANS:
        x, y = a*u-b*600, b*u+a*600
        assert walk.clear(x,y), name
        px, py, h, stopped = walk.move(x, y, -2*b, 2*a)
        assert not stopped and math.isclose(math.hypot(px-x, py-y), 2.) and h == z, name
        for sign in (-1, 1):
            px, py, h, stopped = walk.move(x, y, sign*a*24, sign*b*24)
            assert stopped and 5. < math.hypot(px-x, py-y) < 14., name
            assert walk.clear(px,py) and h == z, name


def stock(walk, layer):
    # Auxiliary yards are static instancers outside the live inventory.
    for path in ('WaisiSouth/VisualCargo', 'WaisiWest/Block_HA/VisualStacks'):
        inst = UsdGeom.PointInstancer.Get(layer.stage, '/World/'+path)
        transform = UsdGeom.XformCache().GetLocalToWorldTransform(inst.GetPrim())
        x, y, z = transform.Transform(inst.GetPositionsAttr().Get()[0])
        assert not walk.clear(x,y) and walk.flight_floor(x,y) >= z+2.59, path

    # Add and remove a two-tier stack at runtime. Lanes stay open to flight.
    stacks = layer.stacks
    rows = [dict(bay=14, row=6, level=level) for level in (1,2)]
    assert stacks.sync('4C', rows) == 2
    top = max(stacks.yards['4C'].boxes.values(), key=lambda box: box.top)
    assert not walk.clear(top.x, top.y)
    assert walk.flight_floor(top.x, top.y) == top.top
    assert stacks.sync('4C', []) == 0
    assert walk.flight_floor(top.x, top.y) == walk.floor(top.x, top.y)


def traffic(walk, layer):
    a, b = AXIS
    u = SPANS[1][1]
    x, y = a*u-b*600, b*u+a*600
    sweep = x+6*b, y-6*a, -12*b, 12*a
    assert not walk.move(*sweep)[3]
    key = 'vehicle', 'test'
    row = dict(kind=key[0], name=key[1], model='ITK', x=x, y=y, yaw=QUAY_YAW)
    layer.objects[key] = (None, None, None, None, row)
    try:
        assert not walk.clear(x,y)
        assert walk.flight_floor(x,y) == walk.floor(x,y)
        px, py, _, blocked = walk.move(*sweep)
        assert blocked and -b*(px-x)+a*(py-y) < -1.3 and walk.clear(px,py)
        assert walk.clear(*walk.landing(x,y)[:2])
        layer.hidden[key] = 0.
        assert walk.clear(x,y)
        del layer.hidden[key]
        row['pin'] = True
        assert walk.clear(x,y)
    finally:
        layer.hidden.pop(key, None)
        layer.objects.pop(key)

    # Reserve only the crane's feet and low moving cargo.
    crane = dict(model='RTG', site='4C', x=x, y=y+12.17, yaw=0.)
    layer.clearance.equipment([crane])
    assert not walk.clear(x,y)
    crane['y'] = y
    layer.clearance.equipment([crane])
    assert walk.clear(x,y)
    layer.clearance.equipment([])
    box = layer.stacks.fallback()
    layer.stacks.poses[box] = x, y, 0., .05
    assert not walk.clear(x,y)
    layer.stacks.poses[box] = x, y, 0., 3.4
    assert walk.clear(x,y)
    del layer.stacks.poses[box]
    layer.stacks.restore(box)


def main():
    session = vessel_session()
    mask = mask_demo_fleet(session)
    root = Sdf.Layer.FindOrOpen(str(ROOT / 'omniverse/scenes/waisi.usda'))
    stage = Usd.Stage.Open(root, session)
    layer = Layer(stage, smooth=True, high_rate=True, fleet_mask=mask)
    try:
        walk = WalkSurface(layer)
        terrain(walk)
        stock(walk, layer)
        traffic(walk, layer)
    finally:
        layer.close()
    assert not root.dirty
    print('PASS Waisi walk, bridges, traffic, buildings and stack heights')


if __name__ == '__main__':
    main()
