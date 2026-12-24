"""Truck lanes on either side of the median use the same lane numbers."""
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'omniverse/scripts'), str(ROOT/'services')]
from port_mqtt_direction import DividedRoads, RoadFlow
from port_mqtt_lanes import LaneMap, SIZE
from port_mqtt_vehicle_frame import _body


def divided(yellow=('E1','W1'), kind='1', dummy='2'):
    features = []
    for road,sign in (('E',1),('W',-1)):
        for number in ('1','2','3'):
            y = -sign*(2.+(int(number)-1)*3.6)
            line = [(0.,y),(100.,y)][::sign]
            lane = road+number
            features.append((dict(lvid=lane,rvid=road,num=number,lldid=lane,
                                  lv_fc=kind,dummy=dummy), [line]))
    return RoadFlow(DividedRoads(LaneMap(features,lambda point:point),set(yellow)))


def sample(flow, x, y, stamp=1000, *, raw_y=None, yaw=0., shown=0., speed=4.,
           model='ITK', others=(), blocked=(), **flags):
    row = dict(kind='vehicle', model=model, name='truck', x=x,y=y,yaw=shown,
               _roadFix=(x,y if raw_y is None else raw_y,yaw),timestamp=stamp,poseStamp=stamp,
               info=dict(positionSource='monitor_realMsg',vehicleSpeed=speed),number='1',
               source='reported')
    row.update(flags)
    bodies = {i:_body((x,cy,yaw),SIZE['ITK'],{}) for i,cy in enumerate(others)}
    clearance = SimpleNamespace(SIZE=SIZE,overlaps=lambda x,y,*args:y in blocked)
    flow.apply([row],clearance,bodies)
    return row


@pytest.mark.parametrize('model', ['ITK','OTK'])
@pytest.mark.parametrize('kind', ['1','2','5'])
def test_median_error_keeps_progress_and_uses_correct_bank(model,kind):
    flow = divided(kind=kind)
    for i in range(4):
        row = sample(flow,40.+i,2.,1000+i*250,model=model,raw_y=.6)
        assert row['_roadFix']==(40.+i,.6,0.)
        assert (row['x'],row['y'],row['yaw'])==(40.+i,-2.,0.)
        assert row['shift']==2.6 and row['source']=='nearest'
        assert row['laneCorrection']==dict(kind='lane',heading=90.)
        assert bool(row.get('positionReset')) == (i==0)


def test_only_correct_cab_after_corroborated_motion():
    flow = divided()
    for x,stamp in [(50.,1000),(50.5,1200),(50.5,1200),(50.5,1200)]:
        assert sample(flow,x,-2.,stamp,shown=180.)['yaw']==180.
    row = sample(flow,51.,-2.,1400,shown=180.)
    assert row['yaw']==0. and row['y']==-2.
    assert row['laneCorrection']['kind']=='heading'
    assert sample(flow,51.,-2.,1400,shown=180.)['yaw']==0.
    assert sample(flow,50.,-2.,1700,shown=180.)['yaw']==180.
    assert not sample(flow,52.,-2.,5700,shown=180.).get('laneCorrection')


def test_wrong_outer_lane_needs_forward_progress_and_free_target():
    flow = divided()
    assert 'laneCorrection' not in sample(flow,30.,5.6)
    assert 'laneCorrection' not in sample(flow,30.,5.6,1100)
    row = sample(flow,33.,5.6,1800,others=(-2.,))
    assert row['number']=='2' and row['y']==pytest.approx(-5.6)
    assert row['positionReset'] and row['laneCorrection']['kind']=='lane'
    # Duplicate pose, but a neighbour has just arrived in that lane.
    clash = sample(flow,33.,5.6,1800,others=(-2.,-5.6))
    assert clash['pin'] and clash['laneCorrection']['kind']=='blocked'
    row = sample(flow,36.,5.6,2500,blocked=(-2.,-5.6))
    assert row['pin'] and row['pinReason']=='direction'


@pytest.mark.parametrize('flags', [dict(model='AIV'),dict(model='VEHICLE'),dict(yaw=90.),
    dict(pin=True),dict(bridge='span'),dict(quay='work'),dict(yardStraight=True),
    dict(deck_alignment=True),dict(work_lane=True),dict(speed=-1.),dict(speed=None),
    dict(poseStamp=999),dict(info={'trackingState':'held','vehicleSpeed':4.})])
def test_unconfirmed_or_special_movements_are_untouched(flags):
    row = sample(divided(),50.,2.,**flags)
    assert row['y']==2. and 'laneCorrection' not in row


def test_unpaired_roads_junctions_and_yard_work_do_not_force_a_direction():
    for flow in (divided(yellow=()),divided(yellow=('W1',)),divided(dummy='1'),divided(kind='3')):
        assert 'laneCorrection' not in sample(flow,50.,2.)
    assert 'laneCorrection' not in sample(divided(),101.,2.)
