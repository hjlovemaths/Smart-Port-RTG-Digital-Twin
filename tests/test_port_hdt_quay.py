"""Monitor QC roster, workflow and shift tests without a live gateway."""
from pathlib import Path
import sys
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'omniverse/scripts'))
from port_hdt_quay import quay_directory
import port_hdt


def test_quay_summary_uses_current_associations_and_verified_types():
    roster={'qc/H101':'1','qc/H108':'2','qc/H110':'3'}
    rows={'qc/H101':dict(model='QC',name='H101',railStation=127.82,offset=-.4,info=dict(qcCommstatus=0)),
          'qc/H108':dict(model='QC',name='H108',info=dict(qcCommstatus=1,colorMsg='无心跳')),
          'ship/B':dict(model='SHIP',name='B',info=dict(tasksUpdated=1000,vslCnname='测试船',quayOps={'H101':'DSCH'}))}
    summary=quay_directory(rows,roster,{},'subscribed',1002)
    assert len(summary)==3 and summary['qc/H101']['station']==127.82
    assert summary['qc/H101']['online'] and not summary['qc/H108']['online']
    assert summary['qc/H101']['ship']=='测试船' and summary['qc/H101']['task']=='卸船'
    assert summary['qc/H101']['equipment']=='传升' and summary['qc/H108']['equipment']=='传统'
    assert not summary['qc/H110']['available']
    task={'qc/H101':dict(model='QC',state='active',updated=1000,items=[dict(type='装船',ship='A')])}
    assert quay_directory(rows,roster,task,'subscribed',1100)['qc/H101']['task']=='装船'
    expired=quay_directory(rows,roster,task,'waiting',401000)['qc/H101']
    assert expired['online'] is None and not expired['ship'] and expired['task']=='其它'


def test_quay_move_dates_and_filtered_fields(monkeypatch):
    kind,args=port_hdt.query_args(dict(hdt='qcMoves',machine='h102',date='2026-12-28',shift='night'))
    assert args['oisGcraneno']=='H102'
    row=dict(oisGcraneno='H102',oisOpinstridId='1022',oisOpstatus='3',oisVlocation='091284',oisTruckNo='H315',
             oisGentm='2026-12-28T23:59:25',oisCompletionTime='2026-12-29T00:02:00',driver='PRIVATE')
    data=[row,dict(row,oisOpinstridId='1023',oisVlocation='999999',oisGentm=None),
          dict(row,oisOpinstridId='1024',oisCompletionTime='2026-12-29T08:00:00')]
    monkeypatch.setattr(port_hdt,'fetch_page',lambda *_:(data,3))
    result=port_hdt.read_report(kind,args)
    a,b=result['rows']
    assert (a['seconds'],a['truck'],a['slot'])==(155,'H315','091284')
    assert 'slot' not in b and 'seconds' not in b and 'PRIVATE' not in repr(result)
    row['oisGcraneno']='H105'
    with pytest.raises(ValueError):
        port_hdt.read_report(kind,args)
