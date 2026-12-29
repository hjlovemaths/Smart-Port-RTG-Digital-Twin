"""Physical checks against the Waisi slabs, crane clearances and long end boxes."""
import math
from unittest.mock import patch
from pxr import Sdf, Usd, UsdGeom, Gf
from kit_port_mqtt_vessels import ROOT
from port_mqtt_layer import Layer, device_path
from port_mqtt_vessels import vessel_session


def verify():
    source = Sdf.Layer.FindOrOpen((ROOT/'omniverse/scenes/waisi.usda').as_posix())
    stage = Usd.Stage.Open(source,vessel_session())
    layer = Layer(stage,smooth=True)
    from port_mqtt_bridges import AXIS, QUAY_YAW, SPANS
    from port_mqtt_quay import CENTERS
    from port_mqtt_clearance import _building_hit, _MAX_POSES
    env = layer.clearance
    a,b = AXIS

    def world(u,v):
        return u*a-v*b,u*b+v*a

    def truck(x,y,yaw,stamp):
        return dict(kind='vehicle',model='ITK',name='SAMPLE',x=x,y=y,yaw=yaw,good=True,
                    timestamp=stamp,poseStamp=stamp,info=dict(vehicleSpeed=5.,positionReceived=stamp))

    assert len(env.surface.slabs)==14
    size=env.SIZE['ITK']
    assert env.surface.supports(*world(0,745),QUAY_YAW,*size)
    assert not env.surface.supports(*world(0,600),QUAY_YAW,*size)
    assert not env.surface.supports(*world(0,771.8),QUAY_YAW,*size)
    assert not env.surface.supports(*world(0,770.),QUAY_YAW+90,*size)
    # All real bridge lanes must continue across the land / deck seams.
    for name,_,lo,hi in SPANS:
        for x,y,u,v,length,*_ in env.roads.bridges.lines[name]:
            yaw=math.degrees(math.atan2(v,u))
            for i in range(0,int(length)+1,3):
                px,py=x+i*u,y+i*v
                across=py*a-px*b
                if lo<=across<=hi:
                    assert env.surface.supports(px,py,yaw,*env.SIZE['OTK']), (name,px,py)
    # Hard outliers: don't place a warning mesh or a camera target on water.
    bad=truck(*world(0,600),QUAY_YAW,1000)
    layer.apply([bad],1.)
    assert bad['pinReason']=='water' and bad['offSurface']
    root=stage.GetPrimAtPath(device_path(bad))
    assert UsdGeom.Imageable(root).ComputeVisibility()=='invisible'
    # H362's outer bridge approach is close enough to regain a supported lane.
    fix=truck(301.74,254.7,59.74,2000)
    assert not env.surface.supports(fix['x'],fix['y'],fix['yaw'],*size)
    layer.apply([fix],2.)
    assert fix['obstacleGuard']['reason']=='water' and not fix.get('pin'),fix
    assert not env.overlaps(fix['x'],fix['y'],fix['yaw'],*size)
    assert UsdGeom.Imageable(root).ComputeVisibility()=='inherited'

    # Only the wheels and low steel are occupied, not the gantry opening.
    qc=dict(model='QC',site='quay',x=world(30,754.175)[0],y=world(30,754.175)[1],yaw=QUAY_YAW)
    env.equipment([qc])
    for y in (740.,768.4):
        assert env.reason(*world(30,y),QUAY_YAW,*size)=='qc'
    for y in CENTERS:
        assert not env.overlaps(*world(30,y),QUAY_YAW,*size)
    rtg=dict(model='RTG',site='Yard_3C',x=88.37837,y=-108.5708,yaw=327.91191)
    env.equipment([rtg])
    t=math.radians(rtg['yaw'])
    c,s=math.cos(t),math.sin(t)
    def axle(y):
        return rtg['x']-s*y,rtg['y']+c*y,rtg['yaw']
    wheel = axle(-12.075)
    lane = axle(-8.759)
    with patch.object(env.yard, 'overlaps', wraps=env.yard.overlaps) as check:
        assert env.reason(*wheel,*size)=='rtg'
        assert env.overlaps(*wheel,*size)
        assert not env.overlaps(*lane,*size)
        assert env.reason(*lane,*size) is None
        assert check.call_count == 2
        # The clear lane becomes obstructed with a wider body or a turn.
        assert env.overlaps(*lane,size[0],5.)
        assert env.overlaps(lane[0],lane[1],lane[2]+90,*size)
        env.reason(*lane,size[0]+.1,size[1])
        env.reason(lane[0]+1e-6,lane[1],lane[2],*size)
        assert check.call_count == 6
    env.equipment([])
    assert env.reason(*wheel,*size)!='rtg'
    env.equipment([rtg])
    assert env.reason(*wheel,*size)=='rtg'
    env.equipment([])
    for i in range(_MAX_POSES+1):
        env.reason(lane[0]+i*.001,lane[1],lane[2],*size)
    assert len(env._reasons) <= _MAX_POSES

    building=next(iter(next(iter(env.buildings.values()))))
    x,y=zip(*building.ring)
    assert _building_hit([building],sum(x)/len(x),sum(y)/len(y),1.,0.,7.6,1.3)
    # Real 2G terminal 45s extend about 0.58 m outside a 20 ft cell.
    layer.stacks.sync('2G',[dict(bay=2,row=6,level=2,containerSize=45,isoCd='L5G1')])
    block=layer.stacks.yards['2G']
    box,=block.overhangs
    pt=block.matrix.Transform(Gf.Vec3d(block.lanes[6],min(block.bays.values())-3.03-size[1]/2-.2,0))
    outside=pt[0],pt[1],block.yaw+90
    assert not env.yard.overlaps(*outside,*size)
    env.equipment([])
    assert env.reason(*outside,*size)=='overhang'
    layer.stacks.sync('2G',[])
    env.equipment([])
    assert env.reason(*outside,*size)!='overhang'

    # A reported crane beyond the surveyed pier remains queryable, but must
    # not render over water, including when it used to have a valid pose.
    def register_qc(u,v):
        x,y=world(u,v)
        return layer.survey.register(dict(kind='qc',model='QC',name='H110',
            x=x,y=y,yaw=QUAY_YAW,good=False,info={'qcLocationNormal':False}))

    valid=register_qc(20,752)
    offshore=register_qc(829.5,749.65)
    rear=register_qc(540,703)
    assert valid['site']=='quay'
    assert offshore['offSurface'] and abs(offshore['railOverrun']-132.5)<.1
    assert rear['pin'] and not rear['offSurface'] and rear['issue']=='quay_side'
    for pose,visibility in [(valid,'inherited'),(offshore,'invisible'),(valid,'inherited')]:
        layer.apply([pose])
        root=stage.GetPrimAtPath(device_path(pose))
        assert UsdGeom.Imageable(root).ComputeVisibility()==visibility
    layer.close()
    assert not source.dirty
    print('All five bridges, water recovery, RTG/QC moving feet, buildings and 45 ft overhang passed')

if __name__=='__main__':
    verify()
