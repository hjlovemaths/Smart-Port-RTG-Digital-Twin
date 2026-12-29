"""Synthetic port calls. Do not require a broker, real identities, or a running Kit."""
import json
import sys
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from services import port_vessel_data as vessel
from services.port_mqtt_readonly import State
from services.port_vessel_data import ACTIVE, PICTURE, STRUCTURE, TASKS, VESSEL, VesselFeed, compose, slot

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))
from port_vessel_catalog import VesselCatalog, ship_card


def test_ship_cards_distinguish_reported_and_estimated_moorings():
    ship=dict(SHIP,vbtAstpst=410,vbtAdptdt='2026-01-01',vbtAinoutfg='O')
    info=compose(ship,None,None,[dict(LOAD,vslVtpcode='BAR'),
                                 dict(LOAD,vslVtpcode='FCS',scdVoyage='wrong')])['info']
    card=ship_card(dict(info=info,mooringRank=1))
    assert card['line']=='支线' and card['state']=='靠泊' and card['berth']==2 and card['estimatedBerth']
    assert card['tier']=='内档' and card['estimatedTier']
    card=ship_card(dict(info=dict(info,actuaInOutFlag='O',berthNo=3,berthStatus='DEPARTED')))
    assert card['tier']=='外档' and card['berth']==3 and card['state']=='离泊'
    assert not card['estimatedBerth'] and not card['estimatedTier']
    assert not ship_card({'info':{}})['line']


SHIP = dict(vslEnname='ST FJ', vesselEnName='Star Fj', vslCnname='测试船', scheduleId='33',
            scdIvoyage='IN', scdEvoyage='OUT', vslDeckmaxrows='11')
BOX = dict(vpcLocation='010082', vpcSize='20', onDeckFlag='Y', voyIefg='I', cntrNo='PRIVATE')
LOAD = dict(machNo='H100', soaTaskType='LOAD', vslEnname='STAR  FJ', scdVoyage='OUT',
            oisToloc='020182', oisOpstatus='L', taskStatus='1', containerNo='PRIVATE2')


def test_positions_and_plan_are_separate():
    assert slot('1010204','20','N') == dict(bay=101,row=2,tier=4,size=20)
    for pos in ('999999','000182','010281','010280','010282X','abc','014182'):
        assert slot(pos,'20') is None
    assert slot('010082','20','N') is None
    pic = [BOX, BOX, dict(BOX, vpcLocation='999999'), dict(BOX, voyIefg='E')]
    result = compose(SHIP, None, pic, [LOAD, dict(LOAD, oisToloc='020282',oisOpstatus='C')])
    info = result['info']
    assert (info['unknownSlots'],info['duplicateSlots'],info['pictureCount']) == (2,1,2)
    assert [s['row'] for s in result['plannedSlots']] == [1]
    assert [s['row'] for s in result['slots']] == [0,2]
    assert not result['slots'][0].get('loaded') and result['slots'][1]['loaded']
    assert not result['plannedSlots'][0].get('loaded')
    assert info['finished'] == 1 and info['working'] == 1
    assert 'PRIVATE' not in json.dumps(result)
    assert result['layoutVersion'] == compose(SHIP,None,list(reversed(pic)),[
        LOAD, dict(LOAD,oisToloc='020282',oisOpstatus='C')])['layoutVersion']


def test_bay_details_exclude_identities_land_targets_and_unverified_times():
    discharge = dict(LOAD,soaTaskType='DSCH',containerNo='PRIVATE',scdVoyage='IN',
                     oisOpstatus='C',oisToloc='280182',oisGentm='2026-12-28T23:59:25',
                     oisCompletionTime='2026-12-29 00:02:00')
    info = compose(SHIP,None,[BOX],[discharge,LOAD,dict(LOAD,scdVoyage='OTHER',oisToloc='090182')])
    assert info['bayMoves']==[[1,0,82,'DSCH',True,155],[2,1,82,'LOAD',False,None]]
    assert 'PRIVATE' not in json.dumps(info)
    assert not compose(SHIP,None,[BOX,BOX],[discharge])['bayMoves']
    assert not compose(SHIP,None,[BOX],[discharge],picture_fresh=False)['bayMoves']
    assert compose(SHIP,None,None,[dict(LOAD,oisOpstatus='C')])['bayMoves']==[[2,1,82,'LOAD',True,None]]


def test_ship_traits_use_explicit_flags_and_do_not_expose_raw_box_fields():
    from port_vessel_catalog import ship_bays
    result = compose(SHIP, None, [dict(BOX,vpcType='20GP',efFg='E',dangerFlag='N'),
        dict(BOX,vpcLocation='030082',isoCd='22R1',dangerFlag='Y'),dict(BOX,vpcLocation='050082')],[])
    result['slots'][0]['traits']['cntrNo']='PRIVATE'
    plan = ship_bays('ship/ST FJ',result)
    assert 'PRIVATE' not in json.dumps(plan)
    normal,cold,unknown = plan['slots']
    assert normal[5]['gp'] and normal[5]['empty'] and not normal[5]['danger']
    assert cold[5]['cold'] and cold[5]['danger'] and 'empty' not in cold[5]
    assert len(unknown)==5
    assert compose(SHIP,None,[BOX],[])['layoutVersion']!=compose(SHIP,None,[dict(BOX,vpcType='20GP')],[])['layoutVersion']


def test_no_invented_inventory():
    assert 'pictureCount' not in compose(SHIP,None,None,[LOAD])['info']
    assert compose(SHIP,None,[],[])['slots'] == []
    assert compose(SHIP,None,[],[dict(LOAD,taskStatus='2')])['info']['finished'] == 0
    assert compose(SHIP,None,None,[dict(LOAD,oisOpstatus='C')])['info']['pictureCount'] == 1
    assert compose(SHIP,None,[BOX],[dict(LOAD,soaTaskType='DSCH')])['info']['removed'] == 0


def test_vessel_list_failure_survives_other_queries_until_ordinary_refresh(tmp_path, capsys):
    source, calls = {}, []
    stop = Mock()
    stop.wait.side_effect = lambda seconds: len(calls) == 3

    def request(method, *auth, **params):
        calls.append((method, source.get('vesselStatus')))
        if len(calls) == 1:
            raise TimeoutError('PRIVATE')
        return []

    with patch.object(vessel, 'query_iecs', side_effect=request), patch.object(vessel, 'time') as clock:
        clock.monotonic.side_effect = [1., 1., 6., 6., 121., 121.]
        clock.time.return_value = 1.
        vessel.poll_vessels(('id', 'secret'), tmp_path, source, stop)
    failed = {'error': 'IECS 查询超时'}
    assert calls == [(VESSEL, None), (ACTIVE, failed), (VESSEL, failed)]
    assert source['vesselStatus'] == {}
    assert json.loads((tmp_path/'vessels.json').read_bytes()) == {}
    assert 'PRIVATE' not in capsys.readouterr().out


def test_picture_error_distinguishes_unknown_empty_and_stale_per_schedule():
    feed = VesselFeed()
    key = PICTURE, 'ST FJ'
    feed.accept((VESSEL,''), [SHIP], 1000)

    def info():
        return feed.export(2000)['ST FJ']['info']

    assert 'pictureError' not in info() and 'pictureCount' not in info()
    feed.reject(key, RuntimeError('PRIVATE'))
    assert info()['pictureError'] == 'IECS 查询失败'
    assert info()['pictureSource'] == '船图查询失败' and info()['stale']
    assert 'pictureCount' not in info() and 'pictureTotal' not in info()
    feed.accept(key, [], 1100)
    assert 'pictureError' not in info() and info()['pictureCount'] == 0
    assert info()['pictureSource'] == '船图返回空列表' and not info()['stale']
    feed.accept(key, [BOX], 1200)
    feed.reject(key, TimeoutError('PRIVATE'))
    assert info()['pictureUpdated'] == 1200 and info()['pictureCount'] == 1
    assert info()['stale'] and info()['pictureError'] == 'IECS 查询超时'
    assert 'PRIVATE' not in json.dumps(info())
    feed.accept((VESSEL,''), [dict(SHIP, scheduleId='34')], 1300)
    assert 'pictureError' not in info() and 'pictureCount' not in info()


def test_malformed_vessel_list_cannot_be_treated_as_an_empty_port():
    feed = VesselFeed()
    feed.accept((VESSEL,''), [SHIP], 1000)
    with pytest.raises(ValueError):
        feed.accept((VESSEL,''), [dict(SHIP, vslEnname=' ')], 1100)
    assert feed.export(1200)['ST FJ']['info']['updated'] == 1000
    feed.accept((VESSEL,''), [], 1300)
    assert feed.export(1400) == {}


def test_h103_inbound_picture_does_not_preoccupy_a_supported_loading_plan():
    picture = [dict(BOX, vpcLocation=f'1010{tier}', vpcSize='40', cntrNo=f'IN-{tier}')
               for tier in (82,84,86,88)]
    plan = dict(LOAD, machNo='H103', containerSize='40', oisToloc='101088', oisOpstatus='P',
                taskStatus='0', containerNo='PRIVATE-OUT')
    def layout(*jobs, history=()):
        result = compose(SHIP, None, picture, jobs, history)
        assert 'PRIVATE' not in json.dumps(result)
        return result
    pending = layout(plan)
    assert [p['tier'] for p in pending['slots']] == [82,84,86]
    assert pending['plannedSlots'] == [dict(bay=10,row=10,tier=88,size=40,crane='H103')]
    info = pending['info']
    assert not info['liftHints'] and info['inboundConflicts'] == 1 and info['removed'] == 0
    assert (info['pictureTotal'],info['pictureCount']) == (4,3)
    done = layout(plan, history=[dict(plan,oisOpstatus='C')])
    assert not done['plannedSlots'] and len(done['slots']) == 4
    assert done['layoutVersion'] != pending['layoutVersion']
    for changes in (dict(oisToloc='101086'),dict(oisOpstatus='D'),dict(oisOpstatus='H'),
                    dict(containerNo='IN-88'),dict(scdVoyage='OTHER')):
        assert len(layout(dict(plan,**changes))['slots']) == 4
    discharge = dict(plan,soaTaskType='DSCH',scdVoyage='IN',containerNo='IN-88')
    assert len(layout(plan,discharge)['slots']) == 4
    # A single 20 ft plan cannot clear a whole 40 ft box.
    fore = dict(plan,oisToloc='091088',containerSize='20')
    aft = dict(plan,oisToloc='111088',containerSize='20')
    assert len(layout(fore)['slots']) == 4
    assert len(layout(fore,aft)['slots']) == 3


def test_lift_hints_are_anonymous_active_moves_not_inventory():
    jobs = [dict(LOAD, containerSize='20*2', oisWkFlow='2', oisOpinstrid='PRIVATE-ID'),
            dict(LOAD, machNo='H101', containerSize='20', oisWkFlow=2, oisToloc='1010082'),
            dict(LOAD, machNo='H102', containerSize=45, oisToloc='unassigned'),
            dict(LOAD, machNo='H103', containerSize='40', taskStatus=1),
            dict(LOAD, machNo='H104', oisToloc='999999')]
    result = compose(SHIP, None, [BOX], jobs)
    assert result['info']['liftHints'] == {
        'H100':dict(type='LOAD', size=20, count=2, slot='020182'),
        'H101':dict(type='LOAD', size=20, count=2, slot='1010082'),
        'H102':dict(type='LOAD', size=45, count=1),
        'H103':dict(type='LOAD', size=40, count=1, slot='020182'),
        'H104':dict(type='LOAD', count=1)}
    assert result['info']['working'] == len(jobs)
    assert result['slots'] == [slot('010082',20)]
    assert 'PRIVATE' not in json.dumps(result)
    idle = compose(SHIP, None, [BOX], [dict(t, taskStatus=0) for t in jobs])
    assert idle['info']['liftHints'] == {}
    assert idle['layoutVersion'] == result['layoutVersion']


def test_discharge_requires_a_unique_box_and_ship_source():
    task = dict(LOAD, soaTaskType='DSCH', scdVoyage='IN', oisOpstatus='T',
                containerNo='private', oisToloc='030582')
    def hint(picture, **changes):
        return compose(SHIP,None,picture,[dict(task,**changes)])['info']['liftHints']['H100']
    assert hint([BOX]) == dict(type='DSCH', count=1, size=20, slot='010082')
    assert hint([dict(BOX,vpcLocation='1010284')])['slot'] == '1010284'
    assert hint([BOX],containerSize='20*2') == dict(type='DSCH', count=2, size=20)
    for picture in (None, [], [dict(BOX,cntrNo='different')], [dict(BOX,voyIefg='E')],
                    [dict(BOX,onDeckFlag='N')], [BOX,dict(BOX,vpcLocation='030082')],
                    [BOX,dict(BOX,cntrNo='different',vpcLocation='0010082')]):
        assert hint(picture) == dict(type='DSCH',count=1)
    assert hint([BOX],containerSize='40') == dict(type='DSCH',count=1,size=40)
    assert 'H100' not in compose(SHIP,None,[BOX],[task],[dict(task,oisOpstatus='C')])['info']['liftHints']


def test_no_hints_for_ambiguous_finished_or_unrelated_jobs():
    for changes in (dict(machNo=''), dict(vslEnname='other'), dict(scdVoyage='IN'),
                    dict(taskStatus=2), dict(oisWkFlow='3'), dict(oisOpstatus='C'),
                    dict(oisOpstatus='D'), dict(oisOpstatus='RC'), dict(oisOpstatus='H'),
                    dict(soaTaskType='DSCH', scdVoyage='IN', oisOpstatus='L')):
        assert compose(SHIP,None,None,[dict(LOAD,**changes)])['info']['liftHints'] == {}
    assert compose(SHIP,None,None,[LOAD,dict(LOAD,containerNo='X')])['info']['liftHints']=={}


def test_latest_crane_snapshot_wins_even_when_idle_and_hints_expire():
    feed = VesselFeed()
    feed.accept((VESSEL,''),[SHIP],1000)
    feed.accept((ACTIVE,''),[LOAD,dict(LOAD,scdVoyage='another call')],1000)
    def hints(at):
        return feed.export(at)['ST FJ']['info']['liftHints']
    assert not hints(1000)
    feed.accept((TASKS,'H100'),[LOAD],2000)
    assert hints(2000)['H100']['type']=='LOAD'
    feed.accept((ACTIVE,''),[],3000)
    assert hints(3000)=={}
    feed.accept((ACTIVE,''),[LOAD],4000)
    feed.accept((TASKS,'H100'),[],5000)
    assert hints(5000)=={}
    feed.accept((ACTIVE,''),[LOAD],6000)
    assert hints(95000) and not hints(96000)
    assert feed.export(96000)['ST FJ']['info']['working']==1
    feed.failed.add((ACTIVE,''))
    assert hints(6100)=={}


def test_stale_ship_picture_cannot_supply_lift_source():
    feed = VesselFeed()
    feed.accept((VESSEL,''),[SHIP],1000)
    feed.accept((PICTURE,'ST FJ'),[BOX],1000)
    task = dict(LOAD,soaTaskType='DSCH',scdVoyage='IN',containerNo='private',oisOpstatus='T')
    feed.accept((ACTIVE,''),[task,dict(LOAD,oisOpstatus='C')],600000)
    def hint(at):
        return feed.export(at)['ST FJ']['info']['liftHints']['H100']
    assert hint(600001)['slot']=='010082'
    assert hint(601001)==dict(type='DSCH',count=1)
    feed.failed.add((PICTURE,'ST FJ'))
    assert hint(600002)==dict(type='DSCH',count=1)


def test_quay_tasks_by_direction_voyage_and_vessel():
    feed = VesselFeed()
    feed.accept((VESSEL,''),[SHIP],100)
    feed.accept((PICTURE,'ST FJ'),[BOX],110)
    unload = dict(LOAD,soaTaskType='DSCH',scdVoyage='IN',containerNo='private',oisOpstatus='C')
    feed.accept((ACTIVE,''),[LOAD,dict(LOAD,scdVoyage='IN',containerNo='other'),
                             dict(LOAD,vslEnname='other',containerNo='different')],111)
    feed.accept((TASKS,'H100'),[LOAD,unload,dict(LOAD,machNo='H200',containerNo='else')],115)
    info = feed.export(120)['ST FJ']['info']
    assert info['cranes']==['H100'] and info['taskCount']==2 and info['removed']==1
    assert info['pictureCount']==0 and info['plannedSlots']==1
    feed.accept((TASKS,'H100'),[],150)
    feed.accept((ACTIVE,''),[],151)
    assert feed.export(160)['ST FJ']['slots']==[]
    feed.accept((VESSEL,''),[dict(SHIP,scheduleId='44')],180)
    assert 'pictureTotal' not in feed.export(181)['ST FJ']['info']
    feed.accept((PICTURE,'ST FJ'),[BOX],185)
    assert feed.export(190)['ST FJ']['info']['pictureCount']==1


def test_low_rate_calls_and_structure_identity():
    feed = VesselFeed()
    assert feed.due({},1)==((VESSEL,''),{})
    feed.accept((VESSEL,''),[SHIP],100)
    feed.attempts.update({(VESSEL,''):1,(ACTIVE,''):1})
    assert feed.due({},2)==((PICTURE,'ST FJ'),{'vslCnName':'ST FJ'})
    feed.attempts[PICTURE,'ST FJ']=2
    assert feed.due({},3)==((STRUCTURE,'ST FJ'),{'vslEnname':'ST FJ'})
    feed.attempts[STRUCTURE,'ST FJ']=3
    assert feed.due({},4) is None
    assert feed.due({},61)==((ACTIVE,''),{})
    structure = dict(SHIP,scheduleId='22', vesselBayDTOS=[dict(bayNo='01', extra='PRIVATE')])
    feed.accept((STRUCTURE,'ST FJ'),[structure],115)
    assert not feed.export(120)['ST FJ']['structure']
    feed.accept((STRUCTURE,'ST FJ'),[dict(structure,scheduleId='33')],125)
    assert 'PRIVATE' not in json.dumps(feed.export(130))
    feed.failed.add((PICTURE,'ST FJ'))
    assert feed.export(131)['ST FJ']['info']['stale']


def test_ship_mqtt_enrichment_and_catalog_expiry(tmp_path):
    state = State()
    row = dict(vslCd='ST FJ', vslEnname='Star Fj', vbtScdId=33, startCoordinate='121.6457,31.3348',
               endCoordinate='121.6470,31.3348', unused='PRIVATE')
    state.ingest('monitor_realMsg/ship/1',json.dumps(dict(ts=1000,business_data=[row])),1)
    live, = state.snapshot(2)['devices']
    assert live['timestamp']==1000 and live['info']['vesselEnName']=='Star Fj'
    assert 'PRIVATE' not in json.dumps(live)
    feed = VesselFeed()
    feed.accept((VESSEL,''),[SHIP],1000)
    feed.accept((PICTURE,'ST FJ'),[BOX],1100)
    catalog = VesselCatalog(tmp_path)
    catalog.path.write_text(json.dumps(feed.export(1200)))
    first = live.copy()
    catalog.update([first],2)
    assert len(first['slots'])==1 and not first['info']['stale']
    assert 'pictureTotal' not in live['info']
    wrong = dict(live,info=dict(live['info'],vbtScdId=99))
    catalog.update([wrong],2)
    assert 'slots' not in wrong and '船期' in wrong['info']['status']
    catalog.update([live],305)
    assert live['info']['stale'] and state.snapshot(11)['devices']==[]


def test_missing_ship_inventory_reports_failed_or_unmatched_list_until_recovery(tmp_path):
    catalog = VesselCatalog(tmp_path)
    raw = dict(kind='ship', name='ST FJ', info=dict(vbtScdId=33))
    row = raw.copy()
    catalog.update([row], 2, vessel_status={'error':'IECS 查询超时'})
    assert catalog.summary([row])['ST FJ']['vesselError'] == 'IECS 查询超时'
    assert '查询失败' in row['info']['pictureSource'] and 'pictureCount' not in row['info']
    catalog.update([row], 3, vessel_status={})
    assert '未匹配' in row['info']['pictureSource'] and 'vesselError' not in row['info']
    feed = VesselFeed()
    feed.accept((VESSEL,''), [SHIP], 3100)
    feed.accept((PICTURE,'ST FJ'), [BOX], 3200)
    catalog.path.write_text(json.dumps(feed.export(3300)))
    row = raw.copy()
    catalog.update([row], 4, vessel_status={})
    assert len(row['slots']) == 1 and 'vesselError' not in row['info']


def test_berth_gap_keeps_raw_position_only_with_same_fresh_call(tmp_path):
    raw = dict(kind='ship', model='SHIP', name='ST FJ', timestamp=1000, x=8., y=870.,
               info=dict(vbtScdId=33, vbtAstpst=282., vbtAedpst=438., hasShift=False))
    catalog = VesselCatalog(tmp_path)
    record = compose(dict(SHIP,vbtAstpst='282',vbtAedpst=438), None,[BOX],[])
    record['info']['updated'] = 1000
    catalog.records = {'ST FJ':record}
    def gap(t, **kwargs):
        rows = []
        catalog.update(rows,t,**kwargs)
        return rows
    live = raw.copy()
    catalog.update([live],2.)
    live['x'] += 30.
    for t in (12.,25.,45.99):
        held, = gap(t)
        assert held['x'] == 8. and held['timestamp'] == 1000 and not held['good']
        assert held['info']['berthHeld'] and len(held['slots']) == 1
    assert not gap(46.)
    for change in (dict(scheduleId=34),dict(vbtAstpst=290),dict(updated=-400000)):
        catalog.update([raw.copy()],2.)
        saved = record['info'].copy()
        record['info'].update(change)
        assert not gap(13.)
        record['info'] = saved
    catalog.update([raw.copy()],2.)
    assert not gap(13.,allow_hold=False) and not gap(14.)
    catalog.update([raw.copy()],2.)
    catalog.update([dict(raw,info=dict(raw['info'],vbtScdId=99))],5.)
    assert not gap(12.)
