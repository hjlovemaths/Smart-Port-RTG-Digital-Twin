"""Offline camera/lease regression using Waisi USD, without Kit streaming or MQTT."""
from concurrent.futures import Future
import math
from pathlib import Path
import sys
from types import SimpleNamespace

from pxr import Gf, Sdf, Usd, UsdGeom

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'omniverse/scripts'), str(ROOT/'omniverse/extensions/smartport.agent_panel')]
from port_mqtt_layer import Layer
from port_mqtt_view import CAMERA as FOLLOW, MonitorView, OVERVIEW
from port_mqtt_vessels import vessel_session
from port_mqtt_waisi import mask_demo_fleet
from port_roam import CAMERA, EYE_HEIGHT, PortRoam, _validate
from port_roam_route import Flight, Pose, Tour, map_destination, turn
from smartport.agent_panel.viewport_navigation import ViewportNavigation


def invalid(function, *args, **kwargs):
    try:
        function(*args, **kwargs)
    except ValueError:
        return
    raise AssertionError((function, args, kwargs))


def verify():
    start = Pose(Gf.Vec3d(0.,0.,18.),0.,-6.,20.,30.)
    def turning(yaw):
        return Pose(Gf.Vec3d(160.,0.,18.),yaw,-6.,20.,30.)
    approach = Flight(start,turning(179.))
    a,_ = approach.step(.5*approach.duration)
    b,_ = approach.step(.01,turning(-179.))
    assert a.pitch < -45. and abs(turn(a.yaw,b.yaw)) < 3.
    for payload in ([], {}, {'op':[]}, dict(op='enter',mode='other'), dict(op='goto',x=.2),
                    dict(op='goto',x=1.1,y=.5), dict(op='goto',x=0,y=0,yard_id='4C'),
                    dict(op='input',forward=True), dict(op='input',up=math.nan),
                    dict(op='input',speed=5), dict(op='input',boost=1),
                    dict(op='state',lease={}), dict(op='stop',device='T01')):
        invalid(_validate, dict(payload,action='roam') if isinstance(payload,dict) else payload)
    session = vessel_session()
    mask = mask_demo_fleet(session)
    root = Sdf.Layer.FindOrOpen((ROOT/'omniverse/scenes/waisi.usda').as_posix())
    stage = Usd.Stage.Open(root,session)
    layer = Layer(stage,smooth=True,fleet_mask=mask,high_rate=True)
    viewport = SimpleNamespace(camera_path=OVERVIEW,resolution=(1920,1080))
    view = MonitorView(stage,viewport,layer.clearance)
    roam = PortRoam(view,layer)
    admin = {}
    now = 10.

    def command(op, user=admin, age=0., **fields):
        data = dict(action='roam',op=op,**fields)
        if op not in ('enter','goto'):
            data.setdefault('lease',roam.lease)
        _validate(data)
        result = Future()
        roam.commands.put((result,data,user,now-age))
        roam.tick(now)
        return result.result(timeout=0)

    def frames(n, hz=30):
        nonlocal now
        for i in range(n):
            now += 1/hz
            roam.tick(now)
            if i%hz == hz-1 and roam.mode:
                assert command('state')['active']

    try:
        # First keyboard input preserves the active yard's off-centre gate,
        # including an upward view, or an overview above the flight ceiling.
        with Usd.EditContext(stage, session):
            apron = UsdGeom.Camera.Define(stage, '/World/TestApronCamera')
            apron.CreateHorizontalApertureAttr(18.)
            apron.CreateVerticalApertureAttr(10.125)
            apron.CreateHorizontalApertureOffsetAttr(.5)
            apron.CreateVerticalApertureOffsetAttr(-2.)
            apron.CreateFocalLengthAttr(12.5)
            apron.AddTransformOp().Set(Gf.Matrix4d().SetLookAt(
                Gf.Vec3d(0.,0.,3.4),Gf.Vec3d(0.,65.,6.7),Gf.Vec3d.ZAxis()).GetInverse())
        viewport.camera_path = apron.GetPath()
        command('enter',mode='fly')
        assert roam.camera.GetHorizontalApertureOffsetAttr().Get()==1.
        assert roam.camera.GetVerticalApertureOffsetAttr().Get()==-4.
        command('exit')
        assert Pose.read(stage,CAMERA).pitch > 0
        high = Gf.Vec3d(roam.bounds[0]-1500.,0.,2530.)
        assert roam._fly(high,Gf.Vec3d(1.,0.,-1.)) == high+Gf.Vec3d(1.,0.,-1.)
        assert roam._fly(high,Gf.Vec3d(-1.,0.,1.)) == high
        viewport.camera_path = OVERVIEW
        origin = Pose.read(stage,OVERVIEW)
        initial = command('enter',mode='fly')
        assert viewport.camera_path == CAMERA
        assert initial['active'] and initial['map_camera'] and initial['lease']
        frames(15)
        pose = Pose.read(stage,CAMERA)
        assert (pose.eye-origin.eye).GetLength() < 1e-6
        assert (pose.forward()-origin.forward()).GetLength() < 1e-6
        assert abs(pose.focal-origin.focal) < .001
        assert command('input',forward=1,age=.6)['active']
        frames(2)
        assert not roam.speed and (roam.pose.eye-pose.eye).GetLength() < 1e-6
        invalid(command,'input',forward=1,age=1.6)
        assert not command('input',user={},right=-1)['active']
        command('input',forward=1,yaw=35,pitch=10,boost=True)
        frames(10)
        assert 0. < roam.speed <= 500.
        assert (roam.pose.eye-origin.eye).GetLength() > 50.
        assert abs(turn(roam.pose.yaw,origin.yaw+35)) < .2
        frames(6)
        stopped = roam.pose.eye
        frames(18)
        assert roam.pose.eye == stopped and not roam.speed
        command('input',up=1)
        frames(5)
        assert roam.pose.eye[2] > stopped[2]
        command('stop')
        stopped = roam.pose
        frames(5)
        assert roam.pose == stopped
        command('goto',yard_id='4C')
        assert not command('exit',lease=initial['lease'])['active']
        frames(270)
        assert not roam.flight and roam.mode=='fly'
        assert math.dist(roam.pose.center()[:2],(418.86,-313.73)) < 170.
        for site in [dict(yard_id='southeast-parking'),dict(x=.18,y=.87)]:
            wanted,_ = map_destination(stage,roam.bounds,site)
            command('goto',**site)
            frames(260)
            assert (roam.pose.eye-wanted.eye).GetLength() < 1e-5
            assert (roam.pose.center()-wanted.center()).GetLength() < 1e-5
        invalid(command,'goto',yard_id='no-such-yard')
        assert command('state')['active']
        command('goto',x=.5,y=.5)
        frames(10)
        command('input',right=1)
        assert roam.flight is None and roam.mode == 'fly'
        command('home')
        assert not roam.mode and viewport.camera_path == OVERVIEW
        walk = command('enter',mode='walk')
        assert walk['mode'] == 'walk' and roam.surface.clear(*roam.pose.eye[:2])
        assert abs(roam.pose.eye[2]-EYE_HEIGHT-roam.surface.ground)<1e-6
        start = roam.pose.eye
        assert roam._fly(start,Gf.Vec3d(.01,0.,-.1))[2] == start[2] and not roam.blocked
        command('input',forward=1,up=1)
        frames(10)
        assert 0 < (roam.pose.eye-start).GetLength() < .6 and roam.pose.eye[2] == start[2]
        command('stop')
        command('exit')
        nav = ViewportNavigation()
        nav._attach(stage,viewport)
        assert nav.distance < 20. and abs(nav.distance-roam.pose.distance) < 1e-5
        viewport.camera_path = OVERVIEW
        # Synthetic inputs exercise the real equipment framing and live selection.
        rows = [
            dict(kind='rtg',model='RTG',name='R1',x=418.86,y=-313.73,yaw=327.,
                 motion=dict(state='live',deck_vehicle='T1')),
            dict(kind='vehicle',model='ITK',name='T1',x=411.,y=-320.,yaw=327.,info={'vehicleSpeed':'-'}),
            dict(kind='vehicle',model='OTK',name='T2',x=400.,y=-320.,yaw=327.,info={'vehicleSpeed':7.}),
            dict(kind='qc',model='QC',name='Q1',x=-132.5,y=925.75,yaw=331.6,motion=dict(state='live')),
            dict(kind='ship',model='SHIP',name='S1',x=-90.,y=990.,yaw=331.6,length=162.)
        ]
        view.update(rows,'subscribed')
        obstacle = SimpleNamespace(flight_floor=lambda x,y: 14. if -13 < x < -10 else 0.)
        sight = Tour(view,origin,obstacle)
        center = Gf.Vec3d(0.,0.,2.)
        angle = sight._frame(Gf.Vec3d(-26.,0.,18.), center, 30.)
        assert angle.eye[2]>30. and (angle.center()-center).GetLength() < 1.e-6
        tour = Tour(view,origin)
        for key in ('','rtg/R1','vehicle/T1','','qc/Q1','ship/S1',''):
            assert tour.advance() and tour.key == key, (key,tour.label)
        old = command('enter',mode='tour')['lease']
        frames(125)
        assert roam.focus == 'rtg/R1'
        rows[0]['motion']['state'] = 'stale'
        frames(2)
        assert roam.focus == 'vehicle/T1'
        rows[1]['info']['trackingState'] = 'held'
        frames(2)
        assert not roam.focus and roam.tour.label == '引桥'
        view.update([], 'waiting')
        frames(400)
        assert not roam.focus
        command('input',yaw=-5)
        assert roam.mode == 'fly' and not roam.flight
        view.update(rows,'subscribed')
        assert view.select('vehicle/T2')
        view.tick()
        frames(1)
        assert not roam.mode and viewport.camera_path == FOLLOW
        assert not command('home',lease=old)['active'] and viewport.camera_path == FOLLOW
        command('enter',mode='fly')
        assert not view.focus
        now += 5.1
        roam.tick(now)
        assert not roam.mode
        command('enter',mode='fly')
        admin['expires'] = 0.
        frames(1)
        assert not roam.mode
        invalid(command,'enter',mode='fly')
    finally:
        roam.close()
        view.close()
        layer.close()
    assert not stage.GetPrimAtPath(CAMERA) and not root.dirty
    print('PASS: Waisi camera, navigation, fly, map, walk, tour, input timeout, leases and handoff')


if __name__ == '__main__':
    verify()
