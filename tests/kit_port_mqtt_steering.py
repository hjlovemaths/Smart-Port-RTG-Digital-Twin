"""Offline 30 FPS articulation and load checks on the Waisi production stage."""
import math
from pathlib import Path
import sys

from pxr import Gf, Sdf, Usd, UsdGeom

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'omniverse/scripts'))
sys.path.insert(0,str(ROOT/'services'))
from port_mqtt_bridges import AXIS
from port_mqtt_layer import GROUND, Layer, device_path, monitor_key
from port_mqtt_steering import FRONT, HITCH, JOINT_LIMIT
from port_mqtt_truck_cargo import Dock
from port_mqtt_truck_slots import SEATS
from port_mqtt_vessels import vessel_session


def sample(model,name,i,now):
    # A surveyed clear patch of quay. Approach, 16 m left arc, then exit.
    a,b = AXIS
    u = -7.+i/6.
    angle = max(0.,min(math.pi/2,u/16.))
    x = 460.+16.*math.sin(angle)+min(u,0.)
    y = 713.+16.*(1.-math.cos(angle))+max(0.,u-8.*math.pi)
    stamp = round(now*1000)
    return dict(kind='vehicle',name=name,model=model,good=True,
                x=x*a-y*b,y=x*b+y*a,yaw=math.degrees(angle+math.atan2(b,a))%360.,
                timestamp=stamp,poseStamp=stamp,
                info=dict(positionReceived=stamp,positionSource='real_data',
                          vehicleSpeed=5.,withContainer='1'))


def heading(matrix):
    unit = matrix.TransformDir(Gf.Vec3d.XAxis())
    return math.degrees(math.atan2(unit[1],unit[0]))


def delta(a,b):
    return (b-a+180.)%360.-180.


def drive(layer,model,name,start):
    stage = layer.stage
    key = 'vehicle',name
    path = device_path(sample(model,name,0,start))
    if model=='OTK':
        # External trucks require an observed handoff, even on a loaded report.
        layer.apply([sample(model,name,0,start-.2)],start-.2)
        center,floor = SEATS[model]
        dock = Dock(name,center,floor+GROUND['vehicle'],0.,0.,'H220')
        box = layer.stacks.fallback(12.192)
        assert layer.trucks.place(dock,box,round((start-.1)*1000),dock.floor+box.height)

    joints = []
    for i in range(385):
        now = start+i/30.
        layer.animate(now)
        if i<=348 and i%6==0:
            row = sample(model,name,i,now)
            layer.apply([row],now)
            assert not row.get('pin') and not row.get('obstacleGuard')
            assert row['deck_load']['size']==40 and key in layer.steering
        cache = UsdGeom.XformCache()
        def world(suffix):
            return cache.GetLocalToWorldTransform(stage.GetPrimAtPath(path+suffix))

        deck,cab = world(''),world('/Tractor')
        wheels = [world('/Tractor/'+side+'Wheel') for side in ('Left','Right')]
        signs = ('Number','Status','FleetNumber') if model=='ITK' else ('Number','Status')
        labels = [world('/'+part)*cab.GetInverse() for part in signs]
        cargo = world('/DeckLoad/CAD')*deck.GetInverse()
        if not i:
            for prefix in ('','/Tractor','/Tractor/LeftWheel','/Tractor/RightWheel'):
                part = stage.GetPrimAtPath(path+prefix+'/CAD')
                assert part.IsInstance() and monitor_key(stage,str(part.GetPath()))=='vehicle/'+name
                assert any(p.IsA(UsdGeom.Mesh) for p in Usd.PrimRange(part,Usd.TraverseInstanceProxies()))
            pins = [stage.GetPrimAtPath(path+'/Tractor/'+side+'Wheel')
                    .GetAttribute('xformOp:translate:pivot').Get() for side in ('Left','Right')]
            assert pins[0][1]>0.>pins[1][1] and all(abs(p[0]-FRONT[model])<.001 for p in pins)
            original_labels,original_cargo = labels,cargo
            center,floor = SEATS[model]
            assert Gf.IsClose(cargo.ExtractTranslation(),Gf.Vec3d(center,0.,floor),.001)
        # Read the geometry's world transforms, including all the in-between
        # frames, rather than checking only each motion controller's targets.
        pivot = Gf.Vec3d(HITCH[model],0.,0.)
        assert Gf.IsClose(deck.Transform(pivot),cab.Transform(pivot),1.e-5)
        for matrix,pin in zip(wheels,pins):
            assert Gf.IsClose(matrix.Transform(pin),cab.Transform(pin),1.e-5)
        for actual,expected in zip(labels,original_labels):
            assert Gf.IsClose(actual,expected,1.e-5)
        assert Gf.IsClose(cargo,original_cargo,1.e-5)
        assert Gf.IsClose(deck.ExtractTranslation(),Gf.Vec3d(row['x'],row['y'],GROUND['vehicle']),1.e-5)
        joint = delta(heading(deck),heading(cab))
        left,right = (delta(heading(cab),heading(w)) for w in wheels)
        assert -.001<=joint<=JOINT_LIMIT[model]+.001
        assert max(abs(left),abs(right))<=32.001
        if model=='ITK':
            # The cab follows the tangent through 360 degrees. Both body axes
            # should complete the left turn without overshooting and swinging back.
            assert abs(delta(row['yaw'],heading(cab)))<.0001
            if i:
                assert -.001 <= delta(last_cab,heading(cab)) < .9
                assert -.001 <= delta(last_deck,heading(deck)) < .9
            last_cab,last_deck = heading(cab),heading(deck)
        if 115<=i<=160:
            assert 0.<right<left
            assert delta(heading(deck),row['yaw'])>0.
            if model=='OTK':
                assert delta(row['yaw'],heading(cab))>0.
        joints.append((joint,left,right))

    assert max(abs(v) for v in joints[0])<.001
    assert max(t[0] for t in joints)>.8*JOINT_LIMIT[model]
    assert max(abs(v) for v in joints[-1])<.15, joints[-1]
    assert abs(delta(math.degrees(math.atan2(AXIS[1],AXIS[0])),heading(deck))-90.)<.15
    layer.apply([],now+.2)
    layer.apply([],now+16.)
    assert key not in layer.steering and not stage.GetPrimAtPath(path)
    print(model,'loaded left turn and exit:',len(joints),'frames, peak joint/left/right',
          tuple(round(max(col),3) for col in zip(*joints)))


def verify():
    source = Sdf.Layer.FindOrOpen((ROOT/'omniverse/scenes/waisi.usda').as_posix())
    stage = Usd.Stage.Open(source,vessel_session())
    layer = Layer(stage,smooth=True)
    try:
        drive(layer,'ITK','H321',1.)
        drive(layer,'OTK','OTK1',32.)
    finally:
        layer.close()
    assert not source.dirty


if __name__=='__main__':
    verify()
