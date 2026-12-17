"""Verify campaign boundaries independently of simulation wall time."""
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'services'))
from iecs_aiv_campaign import AivCampaign


def wave(campaign, i):
    jobs = campaign.next_manifest()
    campaign.started(str(i))
    return dict(run_id=str(i), orders=[dict(j, status='completed') for j in jobs],
                completed=50, failed=0, peak_concurrent=24, status='completed')


def test_twenty_waves_never_double_count_completed_run(tmp_path):
    run = AivCampaign()
    run.directory = tmp_path
    for i in range(20):
        report = wave(run, i)
        assert run.snapshot(report)['completed'] == 50*(i+1)
        with pytest.raises(ValueError):
            run.next_manifest()
        run.finish_wave(report, returned=True)
        assert run.snapshot(report)['completed'] == 50*(i+1)
        with pytest.raises(ValueError):
            run.finish_wave(report, returned=True)
    run.save()
    data = json.loads((tmp_path / 'summary.json').read_text(encoding='utf8'))
    assert data['status'] == 'completed' and data['completed'] == data['total'] == 1000
    assert len(data['by_vehicle']) == 50 and set(data['by_vehicle'].values()) == {20}
    assert data['by_flow'] == dict(unload=160, load=160, transfer=680)
    with pytest.raises(ValueError):
        run.next_manifest()


@pytest.mark.parametrize('case', ['missing', 'wrong_box', 'not_home', 'stop'])
def test_stop_on_incomplete_wave_or_operator_request(case):
    run = AivCampaign()
    report = wave(run, 0)
    if case == 'missing':
        report['orders'].pop()
    elif case == 'wrong_box':
        report['orders'][0]['container'] = 'OTHER'
    run.stop_requested = case == 'stop'
    run.finish_wave(report, returned=case != 'not_home')
    assert run.status == ('stopped' if case == 'stop' else 'failed')
    with pytest.raises(ValueError):
        run.next_manifest()
