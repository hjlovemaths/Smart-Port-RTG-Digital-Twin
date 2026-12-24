"""Offline checks for the production read-only yard polling worker."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from services import iecs_quay_tasks as iecs
from services import port_mqtt_readonly as monitor


def crane(slot, *, lock=1, status=None, received=100_000, model='RTG'):
    item = dict(slot=slot, model=model, good=False, info={})
    if status is not None:
        item['info']['sosWorkStatus'] = status
    if lock is not None:
        item['plc'] = dict(received=received, values={'ADDR_MH_SPR_LOCK_SEA': lock})
    return item


def box():
    return dict(block='3C', bay='007', row=1, level=3, containerSize='40', isoCd='42G1',
                containerNo='TEST1234567', containerOwnerCode='private', iycCweight=12345)


def reply(status=200, **payload):
    res = Mock(status=status)
    res.read.return_value = json.dumps(payload).encode()
    return res


class YardPollingTests(unittest.TestCase):
    def test_distinct_working_areas_with_valid_slots(self):
        snapshot = dict(updated=100, devices=[
            crane('3C45'), crane('3C/026', lock=2), crane('2478'), crane('15-02', lock=None, status='1'),
            crane('N810', lock=None, status=2), crane('4C00'), crane('X5/3', model='ECH'),
            crane('2L02', received=96_000), crane('BAD'), crane('45/1234'), crane('../99'),
        ])
        self.assertEqual(monitor.active_yards(snapshot, 100.), {'3C':4, '24':3, '15':2})
        self.assertEqual(monitor.active_yards(snapshot, 108.), {})

    def test_rate_limits_and_fairness_under_load(self):
        poll = monitor.YardSchedule()
        yards = {f'{n:02}':3 for n in range(1, 32)}
        yards['3C'] = 4
        self.assertEqual(poll.due(yards, 0), '3C')
        poll.finished('3C', 0)
        self.assertIsNone(poll.due(yards, 4.99))
        self.assertIsNone(poll.due({'3C':4}, 119.99))
        self.assertEqual(poll.due({'3C':4}, 120.), '3C')
        visited = {'3C'}
        for t in range(5, 160, 5):
            selected = poll.due(yards, t)
            self.assertNotIn(selected, visited)
            visited.add(selected)
            poll.finished(selected, t)
        self.assertEqual(visited, set(yards))
        self.assertEqual(poll.due(yards, 160), '3C')

    def test_layout_privacy_and_stable_session_identifier(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            original = box()
            monitor.write_yard(folder, '3C', 100, [original], b'first')
            path = folder/'yard_3C.json'
            data = json.loads(path.read_bytes())
            self.assertEqual(data['updated'], 100)
            self.assertNotIn(original['containerNo'], path.read_text())
            self.assertNotIn('private', path.read_text())
            fields = data['rows'][0]
            tag = fields.pop('id')
            self.assertTrue(tag)
            self.assertEqual(fields, dict(bay='007', row='1', level='3', containerSize='40', isoCd='42G1'))
            monitor.write_yard(folder, '3C', 110, [dict(original, level=4)], b'first')
            self.assertEqual(json.loads(path.read_bytes())['rows'][0]['id'], tag)
            monitor.write_yard(folder, '3C', 120, [original], b'second')
            self.assertNotEqual(json.loads(path.read_bytes())['rows'][0]['id'], tag)
            self.assertFalse(path.with_suffix('.tmp').exists())
            with self.assertRaises(ValueError):
                monitor.write_yard(folder, '../escape', 123, [], b'test')

    @patch.object(monitor.time, 'time', return_value=100.)
    @patch.object(monitor.time, 'monotonic', side_effect=[0, 0, 1, 5, 5, 120, 120])
    @patch.object(iecs, 'get_yard_containers', side_effect=[[box()], [], TimeoutError])
    def test_automatic_queries_preserve_failed_layout(self, query, _, __):
        source = dict(snapshot=dict(updated=100., devices=[crane('3C08', lock=2), crane('4C12')]))
        latest = {}
        stop = Mock()
        stop.is_set.side_effect = [False]*4+[True]
        with tempfile.TemporaryDirectory() as tmp:
            monitor.poll_yard('auto', ('test', 'test'), latest, stop, Path(tmp), source)
            self.assertEqual([c.args[0] for c in query.call_args_list], ['3C', '4C', '3C'])
            self.assertEqual(latest['yardMode'], 'auto')
            self.assertEqual(latest['yards']['3C'],
                             dict(block='3C', updated=100000, count=1, stale=True, failed=True,
                                  error=iecs.query_failure(TimeoutError())))
            self.assertEqual(latest['yards']['4C']['count'], 0)
            self.assertEqual(latest['yard']['block'], '4C')
            self.assertEqual(len(json.loads((Path(tmp)/'yard_3C.json').read_bytes())['rows']), 1)

    @patch.object(iecs, 'TianjiConnection')
    def test_token_cache_reuses_valid_token_and_clears_after_rejection(self, factory):
        conn = factory.return_value
        cache = {}
        conn.getresponse.side_effect = [reply(access_token='fake', expires_in=3600),
                                        reply(resultCode=200, resultData=[box()]),
                                        reply(resultCode=200, resultData=[]), reply(401)]
        iecs.get_yard_containers('3C', 'test', 'test', _token_cache=cache)
        iecs.get_yard_containers('4C', 'test', 'test', _token_cache=cache)
        with self.assertRaisesRegex(RuntimeError, '401'):
            iecs.get_yard_containers('4C', 'test', 'test', _token_cache=cache)
        self.assertFalse(cache)
        self.assertEqual([c.args[0] for c in conn.request.call_args_list], ['POST', 'GET', 'GET', 'GET'])

    @patch.object(iecs.time, 'monotonic', side_effect=[0, 90])
    @patch.object(iecs, 'TianjiConnection')
    def test_renew_before_expiration(self, factory, _):
        conn = factory.return_value
        cache = {}
        conn.getresponse.side_effect = [reply(access_token='old', expires_in='120'),
                                        reply(resultCode=200, resultData=[]),
                                        reply(access_token='new', expires_in=120),
                                        reply(resultCode=200, resultData=[])]
        for block in ['3C', '4C']:
            iecs.get_yard_containers(block, 'test', 'test', _token_cache=cache)
        self.assertEqual(conn.request.call_args.kwargs['headers']['Authorization'], 'Bearer new')
