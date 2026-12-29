"""Synthetic IECS boundaries only. No production network or credentials."""
import json
import math

import pytest

from services import port_fences as fences
from services.port_reports import fence_epoch


START = 1767196800  # 2026-01-01 00:00 Shanghai
COORDS = '121.64 31.33, 121.641 31.33, 121.641 31.331, 121.64 31.331, 121.64 31.33'
RING = [[0,0],[100,0],[100,100],[0,100]]


def xy(value):
    lon,lat = map(float,value.split(','))
    if not (121.60<lon<121.69 and 31.30<lat<31.37):
        raise ValueError
    return (lon-121.64)*100000,(lat-31.33)*100000


def record(wkt,**updates):
    return dict(dict(EfenceNo='PRIVATE',wkt=wkt,startTime='2026/01/01 00:00:00',
                     endTime=str((START+3600)*1000),extra='PRIVATE'),**updates)


@pytest.mark.parametrize('wkt',[
    f'POLYGON (({COORDS}))', f'SRID=4326; polygon(({COORDS}))',
    f'LineString ({COORDS})', COORDS,
    '121.64,31.33 121.641,31.33 121.641,31.331 121.64,31.331',
    '121.64, 31.33; 121.641,31.33; 121.641,31.331; 121.64,31.331; 121.64,31.33',
    '121.64,31.33,121.641,31.33,121.641,31.331,121.64,31.331',
    'POLYGON Z ((121.64 31.33 0,121.641 31.33 0,121.641 31.331 0,121.64 31.331 0,121.64 31.33 0))',
])
def test_only_projected_vertices_and_time_window_are_published(wkt):
    result = fences.normalize(record(wkt),xy,START)
    assert result==dict(state='ok',updated=START,total=1,rejected=0,
                        items=[dict(start=START,end=START+3600,rings=[RING])])
    assert 'PRIVATE' not in json.dumps(result,allow_nan=False)


def test_nested_rings_timezones_and_inactive_records():
    hole = '121.6401 31.3301,121.6401 31.3302,121.6402 31.3301,121.6401 31.3301'
    multi = f'MULTIPOLYGON ((({COORDS}),({hole})),((121.642 31.33,121.643 31.33,121.643 31.331,121.642 31.33)))'
    past = {'WKT':multi,'start-time':'2025-12-31T15:45Z','end-time':START-1}
    future = record(COORDS,startTime=START+120)
    result = fences.normalize({'records':[past,future]},xy,START)
    assert fences.normalize(json.dumps([past,future]),xy,START)==result
    assert result['total']==2 and result['rejected']==0
    assert result['items'][0]['start']==START-900
    assert result['items'][0]['rings']==[RING,[[10,10],[10,20],[20,10]],[[200,0],[300,0],[300,100]]]
    assert result['items'][1]['start']==START+120
    assert fence_epoch(float(START*1000))==fence_epoch('2026-01-01T00:00:00+08:00')==START
    assert fence_epoch(None) is None


def test_malformed_records_are_never_joined_or_partially_repaired():
    invalid = [None,{},record(COORDS,endTime=START-1),record(COORDS,startTime='bad')]
    invalid.extend(record(wkt) for wkt in (
        None,'', 'POINT(121.64 31.33)', 'POLYGON(())',f'SRID=3857;POLYGON(({COORDS}))',
        f'POLYGON(({COORDS}),())', 'LINESTRING (121.64 31.33,121.641 31.33,121.641 31.331)',
        COORDS+', not a point', '121.64,31.33 121.641,31.33 121.642,31.33',
        '121.64,31.33 121.641,31.33 121.641,31.34 121.64,31.33 121.642,31.33',
        '121.64,31.33 121.643,31.331 121.641,31.331 121.642,31.33',  # self-crossing
        '121.64,31.33 121.641,31.33 121.643,31.331 121.642,NaN',
        '121.64,31.33 121.641,31.33 121.643,31.331 31.33,121.64', 'x'*32769,
    ))
    result = fences.normalize({'rows':invalid+[record(COORDS)]},xy,START)
    assert result['total']==len(invalid)+1 and result['rejected']==len(invalid)
    assert result['items'][0]['rings']==[RING]
    assert not fences.normalize([record(COORDS)],lambda _: (math.inf,0),START)['items']


def test_snapshot_caps_reject_whole_extra_records(monkeypatch):
    monkeypatch.setattr(fences,'MAX_POINTS',7)
    result = fences.normalize([record(COORDS)]*130,xy,START)
    assert result['total']==130 and result['rejected']==129 and len(result['items'])==1
    monkeypatch.setattr(fences,'MAX_RING',3)
    assert not fences.normalize([record(COORDS)],xy,START)['items']


def test_valid_empty_responses_clear_boundaries_and_invalid_envelopes_fail():
    for data in (None,{},'','[]','{"list":[]}',[]):
        assert fences.normalize(data,xy,START)==dict(updated=START,state='ok',total=0,rejected=0,items=[])
    for data in ('bad',{'records':'oops'},'{"rows":'):
        with pytest.raises(ValueError):
            fences.normalize(data,xy,START)


def test_fence_poll_reuses_private_token_cache_retains_age_and_clears_on_empty(monkeypatch):
    latest,seen,caches = {},[],[]

    class Stop:
        def is_set(self):
            return len(seen)>=3

        def wait(self,seconds):
            assert seconds==30
            seen.append(latest['fences'])

    def query(method,*auth,_token_cache):
        assert method=='getEFence' and auth==('test','test')
        caches.append(_token_cache)
        if not seen:
            assert latest['fences']['state']=='pending'
            return [record(COORDS)]
        if len(seen)==1:
            raise RuntimeError('PRIVATE')
        return []

    monkeypatch.setattr(fences.iecs,'query_iecs',query)
    monkeypatch.setattr(fences.time,'time',lambda:START+len(seen)*30)
    fences.poll_fences(('test','test'),xy,latest,Stop())
    assert all(c is caches[0] for c in caches)
    assert seen[0]['state']=='ok' and seen[0]['updated']==START
    assert seen[1]==dict(seen[0],state='error')
    assert seen[2]==dict(updated=START+60,state='ok',total=0,rejected=0,items=[])
    assert 'PRIVATE' not in json.dumps(seen)
