"""Offline tests of the production monitor's bounded background snapshot reader."""
import json
from pathlib import Path
import sys
from threading import Event
import time

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'omniverse/scripts'))
from port_mqtt_snapshot import SnapshotReader


def publish(folder, updated):
    data = dict(updated=updated, devices=[dict(timestamp=int(updated*1000))])
    tmp = folder/'state.tmp'
    tmp.write_text(json.dumps(data), encoding='utf8')
    tmp.replace(folder/'state.json')
    return data


def test_only_latest_snapshot_survives_a_slow_kit_frame(tmp_path):
    reader = SnapshotReader(tmp_path)
    for i in range(40):
        latest = publish(tmp_path, 100+i*.2)
        reader._read()
    snap, fresh, duration = reader.poll(1., 108., True)
    assert snap == latest and fresh and duration >= 0
    # An unchanged file must not produce a second delivery.
    reader._read()
    assert reader.poll(1.2, 108.2, True) is None
    assert reader.poll(1.5, 108.5, True) == (snap, True, 0.)


def test_replay_stops_decoding_and_resumes_from_newest_snapshot(tmp_path,monkeypatch):
    reader=SnapshotReader(tmp_path)
    publish(tmp_path,101.)
    reader._read()
    reader.pause()
    with monkeypatch.context() as patch:
        patch.setattr(Path,'read_bytes',lambda _:pytest.fail('read device data during replay'))
        publish(tmp_path,120.)
        reader._read()
    assert not reader._pending and reader.poll(2.,120.,True) is None
    latest=publish(tmp_path,121.)
    reader.resume()
    reader._read()
    assert reader.poll(3.,121.,False)[:2]==(latest,True)


def test_expiry_uses_observation_time_even_after_a_delay(tmp_path):
    reader = SnapshotReader(tmp_path)
    first = publish(tmp_path, 100.)
    reader._read()
    assert reader.poll(1., 107.95, False)[:2] == (first, True)
    assert reader.poll(1.05, 108., True) == (first, False, 0.)
    assert reader.poll(1.1, 108.05, False) is None
    stale = publish(tmp_path, 101.)
    reader._read()
    assert reader.poll(2., 111., False)[:2] == (stale, False)


def test_replacement_during_read_does_not_publish_twice(tmp_path, monkeypatch):
    reader = SnapshotReader(tmp_path)
    publish(tmp_path, 100.)
    read = Path.read_bytes
    def replace_then_read(path):
        publish(tmp_path, 1000.5)
        return read(path)
    with monkeypatch.context() as patch:
        patch.setattr(Path, 'read_bytes', replace_then_read)
        reader._read()
    assert not reader._pending
    reader._read()
    assert reader.poll(1., 1001., False)[0]['updated'] == 1000.5
    reader._read()
    assert reader.poll(1.1, 1001.1, True) is None


def test_slow_disk_does_not_stall_poll_or_shutdown(tmp_path, monkeypatch):
    publish(tmp_path, 100.)
    reader = SnapshotReader(tmp_path)
    started, release = Event(), Event()
    read = Path.read_bytes
    def stalled(path):
        started.set()
        assert release.wait(3)
        return read(path)
    monkeypatch.setattr(Path, 'read_bytes', stalled)
    reader.start()
    try:
        assert started.wait(1.)
        assert reader.poll(1., 100., False) == ({}, False, 0.)
        assert reader.poll(1.1, 100.1, False) is None
        reader.close()
        assert reader.stopped and reader._worker.is_alive()
    finally:
        release.set()
        reader.close()
        reader._worker.join(2.)
    assert not reader._worker.is_alive() and not reader._pending


def test_worker_recovers_and_prioritizes_stop(tmp_path):
    reader = SnapshotReader(tmp_path)
    path = tmp_path/'state.json'
    reader.start()
    try:
        for bad in ('{', '[]', '{"devices": [], "updated": "later"}',
                    '{"devices": [null], "updated": 1}', '{"devices": [], "updated": NaN}'):
            path.write_text(bad, encoding='utf8')
            time.sleep(.075)
            assert not reader._pending
        latest = publish(tmp_path, 300.)
        deadline = time.monotonic()+2.
        while not reader._pending and time.monotonic() < deadline:
            time.sleep(.01)
        assert reader._pending[0][0] == latest
        (tmp_path/'stop').touch()
        reader._worker.join(2.)
        assert reader.stopped and not reader._worker.is_alive()
        assert reader.poll(3., 300., False) is None
    finally:
        reader.close()
        reader._worker.join(2.)


def test_worker_failure_is_not_silently_ignored(tmp_path, monkeypatch):
    reader = SnapshotReader(tmp_path)
    def fail():
        raise RuntimeError('reader failed')
    monkeypatch.setattr(reader, '_read', fail)
    reader.start()
    reader._worker.join(2.)
    with pytest.raises(RuntimeError, match='reader failed'):
        reader.poll(1., 300., False)
    reader.close()
