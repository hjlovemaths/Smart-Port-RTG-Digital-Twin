"""The optional disk cache is content-addressed and fails closed."""
import sqlite3
import sys
from array import array
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'omniverse/scripts'))

from waigaoqiao_iecs_route_cache import RouteCache, fingerprint


def test_fingerprint_changes_for_geometry_network_vehicle_and_algorithm(tmp_path):
    dep = tmp_path / 'route.py'
    dep.write_text('algorithm v1')
    points = array('f', (0., 0., 0., 2., 3., 0.))
    lane = SimpleNamespace(start='a', end='b', points=((0., 0.), (2., 3.)), length=3.6, turn='1', road='r')
    sources = ([points], [('fixture', array('d', (1., 0., 0., 1.)))], [('truck', (1., 2., 3., 4.))])
    make = lambda opts=(2., True): fingerprint(sources, {'1': lane}, [dep], opts)
    initial = make()
    assert initial and initial == make()
    points[3] += 1
    assert make() != initial
    points[3] -= 1
    lane.points = ((0., 0.), (2., 4.))
    assert make() != initial
    lane.points = ((0., 0.), (2., 3.))
    assert make((1., True)) != initial
    dep.write_text('algorithm v2')
    assert make() != initial


def test_samples_roundtrip_and_reject_corruption_and_changed_inputs(tmp_path):
    path = tmp_path / 'routes.sqlite3'
    start, end = (0., 0., 0., 0.), (10., 2., 0., .1)
    samples = (start, (5., 1., 0., .05), end)
    descriptor = (start, end, ('parking-track-1',), ('lane-2',), False)
    writer = RouteCache('scene-one', path)
    writer.put(descriptor, samples)
    writer.flush()
    reader = RouteCache('scene-one', path)
    assert reader.get(descriptor, start, end) == samples
    assert reader.get((start, end, ('parking-track-2',), ('lane-2',), False), start, end) is None
    assert reader.get(descriptor, start, (11., 2., 0., .1)) is None
    assert RouteCache('scene-two', path).get(descriptor, start, end) is None
    with sqlite3.connect(path) as db:
        db.execute("UPDATE routes SET payload = x'010203'")
    assert RouteCache('scene-one', path).get(descriptor, start, end) is None
    path.write_bytes(b'not a sqlite database')
    broken = RouteCache('scene-one', path)
    assert broken.get(descriptor, start, end) is None
    broken.put(descriptor, samples)
    broken.flush()  # A broken or unwritable cache must never block route planning.
