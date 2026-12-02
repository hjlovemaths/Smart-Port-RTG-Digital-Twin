import importlib.util
from pathlib import Path
import pytest
import sys
sys.path.insert(0,str(Path(__file__).parents[1]/'services'))

spec=importlib.util.spec_from_file_location('iecs_core',Path(__file__).parents[1]/'services/iecs_core.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)


@pytest.mark.parametrize('flow',list(m.FLOWS))
def test_flow_closes_vehicle_and_container_cycle(flow):
    engine=m.IECS();oid=engine.submit(flow)
    for _ in range(20000):
        engine.tick(.25)
        if engine.orders[oid]['status']=='completed':break
    order=engine.orders[oid];assert order['status']=='completed'
    truck=engine.vehicles[order['vehicle']]
    assert truck['load'] is None and truck['order'] is None
    assert not engine.reserved and not engine.equipment and engine.road_owner is None
    box=engine.containers[order['container']]
    assert box['location']==order['target']['id'] or box['location'].startswith('EXIT/')
    assert box['version']==2
    engine.close()


def test_yard_work_lane_never_reverses():
    for block in m.BLOCKS:
        target=m.yard(block,20)
        path=m.route([138,100,.085],target['stop'],target=target)
        assert path[-2][0]==-3.75 and path[-2][1]>path[-1][1]
        path=m.route(target['stop'],[138,100,.085],source=target)
        assert path[1][0]==-3.75 and path[1][1]<path[0][1]


def test_loaded_quay_exit_preserves_southbound_heading():
    source=m.quay();source['stop']=[-238.15,39.1855,.085]
    target=m.yard('3C',20)
    path=m.route(source['stop'],target['stop'],source,target)
    assert path[1][0]==path[0][0] and path[1][1]<path[0][1]
    assert any(abs(p[1]-(-5.375-1.85))<.001 for p in path)


def test_quay_approach_waits_then_uses_an_unblocked_crossing():
    engine=m.IECS()
    order=engine.orders[engine.submit('unload',vehicle_id='ITT-001')]
    order['source']['stop']=[-238.15,22.85,.085]
    engine.quay_clearance=lambda path,cargo:'STS'
    engine.tick(.1)
    truck=engine.vehicles['ITT-001']
    assert truck['position']==truck['home'] and not engine.road_claims
    assert '岸桥通道受阻' in order['wait_reason']

    visited=[]
    def clearance(path,cargo):
        crossing=next(y for x,y,_ in path if x<-220)
        visited.append(round(crossing,2))
        return 'STS' if crossing<200 else None
    engine.quay_clearance=clearance
    engine.tick(.1)
    assert visited==[127.90,258.15]
    assert engine.road_owner==order['id'] and truck['position']!=truck['home']
    engine.close()


def test_pause_reset_and_idempotent_request():
    e=m.IECS();oid=e.submit('unload','same');assert e.submit('unload','same')==oid
    e.control('pause');before=e.snapshot();e.tick(.25);assert e.snapshot()==before
    e.control('resume');e.tick(.25);assert e.orders[oid]['vehicle']
    e.control('reset');assert not e.orders and not e.containers and len(e.vehicles)==20
    assert all(v['position']==v['home'] for v in e.vehicles.values())


def test_snapshot_copies_sampled_routes_and_shared_endpoints():
    engine = m.IECS()
    try:
        order = engine.orders[engine.submit('unload')]
        stop = order['source']['stop']
        order['path'] = [[1., 2., 3.], stop]
        vehicle = next(iter(engine.vehicles.values()))
        vehicle['parking_exit'] = [[7., 8., 9.]]

        snapshot = engine.snapshot()
        copied_order = snapshot['orders'][0]
        assert copied_order['path'][-1] is copied_order['source']['stop']
        copied_order['path'][-1][0] += 1
        snapshot['vehicles'][0]['parking_exit'][0][0] += 1
        assert stop[0] == copied_order['source']['stop'][0] - 1
        assert vehicle['parking_exit'][0][0] == 7.
    finally:
        engine.close()


def test_mixed_queue_finishes_and_stock_has_unique_owners():
    e=m.IECS();ids=[e.submit(flow) for flow in m.FLOWS];e.control('speed',20)
    for _ in range(5000):
        e.tick(.25)
        loaded=[v['load'] for v in e.vehicles.values() if v['load']]
        assert len(loaded)==len(set(loaded))
        if all(e.orders[i]['status']=='completed' for i in ids):break
    assert all(e.orders[i]['status']=='completed' for i in ids)
    assert not e.reserved and e.road_owner is None


def test_invalid_speed_rejected():
    e=m.IECS()
    for speed in (0,float('nan'),21):
        with pytest.raises(ValueError):e.control('speed',speed)


@pytest.mark.parametrize('block',list(m.BLOCKS))
def test_forward_same_lane_yard_transfer_is_direct(block):
    source=m.yard(block,30);target=m.yard(block,10)
    assert m.route(source['stop'],target['stop'],source,target)==[source['stop'],target['stop']]


def test_upstream_and_other_block_transfers_still_use_roads():
    source=m.yard('3C',10);target=m.yard('3C',30)
    path=m.route(source['stop'],target['stop'],source,target)
    assert len(path)>2 and path[1][1]<path[0][1]
    other=m.yard('2C',10)
    assert len(m.route(source['stop'],other['stop'],source,other))>2


def test_different_lane_cannot_take_forward_shortcut():
    source=m.yard('3C',30);target=m.yard('3C',10)
    target['stop'][0]=17.25
    assert len(m.route(source['stop'],target['stop'],source,target))>2


@pytest.mark.parametrize('flow',['gate_in','gate_out'])
def test_external_truck_follows_gate_arrows(flow):
    e=m.IECS();oid=e.submit(flow);o=e.orders[oid]
    directions=set()
    for _ in range(5000):
        truck=e.vehicles.get(o['vehicle'])
        before=truck['position'][:] if truck else None
        e.tick(.25)
        if before is not None and min(before[0],truck['position'][0])>=130:
            dx=truck['position'][0]-before[0]
            if dx>0:
                assert before[1]==pytest.approx(384.7)
                assert truck['position'][1]==pytest.approx(384.7)
                if o['status']!='completed':
                    assert truck['load']==(o['container'] if flow=='gate_out' else None)
                directions.add('exit')
            elif dx<0:
                assert before[1]==pytest.approx(388.4)
                assert truck['position'][1]==pytest.approx(388.4)
                directions.add('entry')
        if o['status']=='completed':break
    assert o['status']=='completed' and directions=={'entry','exit'}
    assert truck['position']==pytest.approx([144.,384.7,.085])
    assert truck['status']=='departed'
    if flow=='gate_out':assert o['target']['stop']==pytest.approx([139.,384.7,.085])
    e.close()


def test_gate_in_load_follows_cab_before_first_movement():
    e=m.IECS();order=e.orders[e.submit('gate_in')]
    cargo=e.containers[order['container']]
    cargo['load_forward_m']=1.275
    e.assign(order)
    truck=e.vehicles[order['vehicle']]
    assert e.admit_gate(order,truck)
    assert cargo['heading']==truck['heading']==-90.
    assert cargo['position'][:2]==pytest.approx([truck['position'][0]-1.275,truck['position'][1]])
    e.close()
