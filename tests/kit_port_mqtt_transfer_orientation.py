"""Offline H220 handoffs. Compare the signed long axis of the actual USD box."""
from pxr import Gf, Sdf, Usd, UsdGeom

from kit_port_mqtt_rtg_motion import ROOT, Layer, device_path
from port_mqtt_truck_slots import SEATS
from port_mqtt_vessels import vessel_session


def verify():
    source = Sdf.Layer.FindOrOpen((ROOT/'omniverse/scenes/waisi.usda').as_posix())
    stage = Usd.Stage.Open(source, vessel_session())
    layer = Layer(stage, smooth=True)
    now = 100.

    def check(block, model, *, reported_only=False):
        nonlocal now
        site = 'Yard_'+block
        _, origin, axis, _ = next(g for g in layer.survey.guides['RTG'] if g[0] == site)
        x, y, yaw, bays = layer.work_lanes.axes[block]
        crane_yaw = yaw + (180. if layer.survey.yards[site][0] > 0 else 0.)
        yard = layer.stacks.yards[block]
        direction = yard.matrix.TransformDir(Gf.Vec3d.YAxis()).GetNormalized()
        internal = model == 'ITK'
        stock = [dict(bay=10, row=1, level=1, containerSize='40', id='SAMPLE')] if internal and not reported_only else []
        assert layer.stacks.sync(block, stock) == len(stock)
        # A session starting mid-trip has no previous crane observation.
        # The reported box is drawn along the cab axis until it is taken.
        expected = -direction if reported_only else direction

        def frame(operation, bay, lock, *, stack=False, travel=0.):
            nonlocal now
            now += .25
            stamp = round(now*1000)
            # The vehicle follows the signed yard lane, opposite the stack axis.
            station = bays[bay]+SEATS[model][0]-travel
            truck = dict(kind='vehicle', model=model, name='TEST', good=True, in_yard=True,
                         x=x+axis[0]*station, y=y+axis[1]*station, yaw=(yaw+180.)%360.,
                         timestamp=stamp, number='3' if block=='3C' else '1',
                         info=dict(positionReceived=stamp, taskType=operation, taskId=operation,
                                   vehicleSpeed=4. if travel else 0.))
            if reported_only:
                truck['info']['withContainer'] = '1'
            hoist = 1050 if travel else 245 if stack else 392 if internal else 372
            plc = dict(received=stamp, values=dict(ADDR_MTROLLEYPOS=1802 if stack else 52,
                       ADDR_MHOISTPOS=hoist, ADDR_MH_SPR_LOCK_SEA=lock, ADDR_MH_SPR_SIZE_SEA=2,
                       ADDR_MH_SPR_LANDED_SEA=2 if travel else 1))
            crane = dict(kind='rtg', model='RTG', name='H220', good=True, site=site,
                         slot=block+str(bay), reportedBay=bay, alignedBay=bay, yaw=crane_yaw%360.,
                         x=origin[0]+axis[0]*bays[bay], y=origin[1]+axis[1]*bays[bay],
                         timestamp=stamp, plc=plc, info=dict(positionReceived=stamp, mgRunning='0'))
            layer.animate(now)
            layer.apply([truck,crane],now)
            motion = crane['motion']
            assert motion['state']=='live' and not layer.failed_rigs and not truck.get('pin')
            deck = stage.GetPrimAtPath(device_path(truck)+'/DeckLoad/CAD')
            assert not (deck and layer.stacks.held)
            if motion['load']:
                box = layer.drives['rtg','H220'].load
                mesh = layer.stacks.held[box][0].GetAttr().GetPrim().GetChild('CAD')
            elif deck:
                box = layer.trucks.loads['TEST'].box
                mesh = deck
            else:
                return motion
            if stock:
                assert box.id == 'SAMPLE'
            # Symmetric lock holes alone would also pass after a 180 degree flip.
            world = UsdGeom.XformCache().GetLocalToWorldTransform(mesh)
            actual = world.TransformDir(Gf.Vec3d.YAxis()).GetNormalized()
            assert Gf.Dot(actual,expected) > .99999, (operation, lock, actual, expected)
            return motion

        if stock:
            assert frame('61',10,2,stack=True)['load']=='yard'
            frame('61',10,2)
            assert frame('61',10,1)['yard_release']['truck']=='TEST'
            for distance in range(1,26):
                frame('62',10,1,stack=True,travel=distance)
                assert 'TEST' in layer.trucks.loads
        operation = '62' if internal else '16'
        frame(operation,2,1)
        assert 'TEST' in layer.trucks.loads
        assert frame(operation,2,2)['load'] and 'TEST' not in layer.trucks.loads
        frame(operation,2,2,stack=True)
        release = frame(operation,2,1,stack=True)['yard_release']
        assert release['destination']==dict(block=block,bay=2,row=1,level=1)
        if reported_only:
            def stack_axis(slot=211):
                time = Usd.TimeCode.Default()
                index = list(yard.inst.GetIdsAttr().Get()).index(slot)
                local = yard.inst.ComputeInstanceTransformsAtTime(time,time)[index]
                return (local*yard.matrix).TransformDir(Gf.Vec3d.YAxis()).GetNormalized()

            assert Gf.Dot(stack_axis(),expected) > .99999
            item = dict(bay=2,row=1,level=1,containerSize='40',id='FIRST')
            for _ in range(2):
                layer.stacks.sync(block,[item,dict(item,row=2,id='NEIGHBOR')])
                assert Gf.Dot(stack_axis(),expected) > .99999
                assert Gf.Dot(stack_axis(221),direction) > .99999
            layer.stacks.sync(block,[dict(item,id='REPLACEMENT')])
            assert Gf.Dot(stack_axis(),direction) > .99999
            assert not yard.inst.GetOrientationsAttr().HasAuthoredValue()
        elif internal:
            assert 1011 in yard.hidden and yard.boxes[211].id=='SAMPLE'
        else:
            assert frame('02',2,2,stack=True)['load']
            frame('02',2,2)
            assert frame('02',2,1)['yard_release']['truck']=='TEST'
        assert not layer.stacks.held
        layer.apply([],now+.1)
        now += 17.
        layer.apply([],now)

    check('3C','OTK')
    check('3C','ITK')
    check('3D','OTK')
    check('3D','ITK')  # Mirrored RTG, same direction of traffic.
    check('3C','ITK',reported_only=True)
    check('3D','ITK',reported_only=True)
    layer.close()
    assert not source.dirty
    print('H220: 3C/3D OTK in/out, ITK transfers and mid-trip pickup retained the box direction')


if __name__ == '__main__':
    verify()
