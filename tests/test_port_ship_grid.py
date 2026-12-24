"""Ship structure and QC station evidence without USD, MQTT or a live berth."""
from pathlib import Path
import sys
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))
from port_mqtt_ship_grid import PITCH, StationFit, anchors, structural_grid


def example():
    return dict(length=158.36, structure=[
        dict(bayNo=i, vesselRowDTOs=[dict(vesselHNum=5 if i<33 else 0)])
        for i in range(1,36,2)],
        info=dict(scheduleId='1',tasksUpdated=100000,shipWidthUsed=22.5,
                  cranes=['H103','H104','H105'],liftHints={}),
        plannedSlots=[dict(crane=crane,bay=bay,size=40) for crane,bay in
                      [('H103',6),('H104',14),('H105',26),('H105',30)]])


def fixture(paired=()):
    row = example()
    base,bridge,a,b = structural_grid(row,paired)
    fit = StationFit(base,bridge,row['length'],(a,b))
    deck = SimpleNamespace(row=row,call='1',centers=base.copy(),local=lambda x,y:(x,y))
    return fit,deck


def test_grid_requires_a_clear_contiguous_break():
    row = example()
    centers,y,a,b = structural_grid(row,())
    assert (a,b)==(31,33) and 32 not in centers and centers[a]<y<centers[b]
    assert abs(centers[27]-centers[25]-PITCH)<.001
    assert structural_grid(row,{32}) is None
    assert structural_grid(dict(row,length=105.),()) is None
    assert structural_grid(dict(row,structure=row['structure'][1:]),()) is None
    row['structure'][-1]['vesselRowDTOs'][0]['vesselHNum'] = 3
    assert structural_grid(row,()) is None
    row['structure'][-1]['vesselRowDTOs'][0].clear()
    assert structural_grid(row,()) is None


def test_queue_requires_independent_stable_cranes_and_freezes_after_fitting():
    fit,deck = fixture()
    def sample(t,second=None,v=100.493):
        fixes = {'H105':(6.275,v,t,40)}
        if second is not None:
            fixes['H104'] = (second,57.1,t,40)
        fit.observe(deck,fixes,{},t/1000)
    sample(100000)
    sample(100600)
    sample(101200,55)
    sample(101800,55)
    assert not fit.fitted
    sample(102400,8)
    sample(102400,8)
    assert not fit.fitted
    sample(103000,8)
    assert set(fit.fitted)=={14,26}
    assert .4<100.493-deck.centers[26]<.45
    fitted = deck.centers.copy()
    sample(103600,8,98.5)
    sample(104200,8,98.5)
    assert deck.centers==fitted


def test_mismatched_task_or_nonstandard_long_box_cannot_move_a_pair():
    for paired,size in [({24},40),(set(),45),(set(),40)]:
        fit,deck = fixture(paired)
        info = deck.row['info']
        hint = dict(type='LOAD',slot='260486',size=size)
        info['liftHints']['H105'] = hint
        for stamp in (100000,100600):
            targets = anchors(deck.row,stamp/1000)
            fit.observe(deck,{'H105':(5,fit.base[26]+.5,stamp,40)},targets,stamp/1000)
        assert bool(fit.fitted)==(not paired and size==40)
        assert not anchors(deck.row,191)
        for field in ('stale','hasShift','berthHeld'):
            assert not anchors(dict(deck.row,info=dict(info,**{field:True})),101)
        hint['count'] = 2
        assert not anchors(deck.row,101)
