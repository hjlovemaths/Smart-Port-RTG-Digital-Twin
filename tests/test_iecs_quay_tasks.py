import json
import ssl
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

from services import iecs_quay_tasks as api


def response(data, status=200):
    reply = Mock(status=status)
    reply.read.return_value = json.dumps(data).encode()
    return reply


class QuayTaskTests(unittest.TestCase):
    @patch.object(api, 'TianjiConnection')
    def test_gateway_failure_distinguishes_auth_business_http_and_payload(self, factory):
        conn = factory.return_value
        token = response({'access_token': 'PRIVATE-TOKEN'})
        for replies, expected in (
            ([response({'message':'PRIVATE'}, 400)], 'OAuth 授权失败（HTTP 400）'),
            ([response({'message':'PRIVATE'}, 401)], 'OAuth 授权失败（HTTP 401）'),
            ([response({'message':'PRIVATE'})], 'OAuth 未签发有效令牌'),
            ([token, response({'message':'PRIVATE'}, 401)], '业务接口请求失败（HTTP 401）'),
            ([token, response({'resultCode':'PRIVATE'})], '业务查询失败'),
            ([token, response({'resultCode':200})], '返回格式异常'),
        ):
            with self.subTest(result=expected):
                conn.reset_mock()
                conn.getresponse.side_effect = replies
                with self.assertRaises(RuntimeError) as caught:
                    api.query_iecs('getVESSEL', 'PRIVATE-ID', 'PRIVATE-SECRET')
                reason = api.query_failure(caught.exception)
                self.assertIn(expected, reason)
                self.assertNotIn('PRIVATE', reason)
                self.assertEqual(conn.request.call_count, len(replies))

    @patch.object(api, 'TianjiConnection')
    def test_safe_failure_never_echoes_exception_or_sends_empty_credentials(self, factory):
        for auth in (('', 'x'), ('x', ''), ('x', '  ')):
            with self.assertRaises(ValueError) as caught:
                api.query_iecs('getVESSEL', *auth)
            self.assertEqual(api.query_failure(caught.exception), '缺少 IECS OAuth 客户端凭据')
        factory.assert_not_called()
        for exc, expected in ((TimeoutError('PRIVATE'), '超时'),
                              (ssl.SSLCertVerificationError('PRIVATE'), '证书'),
                              (ssl.SSLError('PRIVATE'), 'TLS'),
                              (ConnectionRefusedError('PRIVATE'), '网络'),
                              (ValueError('PRIVATE'), '格式'),
                              (RuntimeError('OAuth HTTP 401 PRIVATE'), '查询失败')):
            reason = api.query_failure(exc)
            self.assertIn(expected, reason)
            self.assertNotIn('PRIVATE', reason)
            self.assertNotIn('401', reason)

    @patch.object(api, 'TianjiConnection')
    def test_read_only_roster_pages_have_fixed_paths_and_discard_other_fields(self, factory):
        conn = factory.return_value
        for kind,path,field in [('vehicle','Trucks','trkTrkno'),('qc','Cranes','gcnGcraneno'),
                                ('rtg','Machines','ymcMchno')]:
            conn.reset_mock()
            conn.getresponse.side_effect = [
                response(dict(resultCode=200, resultData=dict(total='2',rows=[{
                    field:n,'private':'hidden','trkType':'AIV','ymcMachineType':0,'gcnCraneType':2}])))
                for n in ('A','B')]
            result = api.device_roster(kind)
            self.assertEqual(set(result),{'A','B'})
            if kind=='qc':
                self.assertEqual(result['A'],'2')
            self.assertNotIn('hidden',repr(result))
            self.assertEqual(conn.request.call_count,2)
            for page,call in enumerate(conn.request.call_args_list,1):
                self.assertEqual(call.args[:2],('POST',f'/monitor/iecsYard{path}/selectIecsYard{path}Page'))
                self.assertEqual(json.loads(call.args[2]),dict(page=page,rows=500))
                self.assertNotIn('Authorization',call.args[3])
        with self.assertRaises(ValueError):
            api.device_roster('unknown')

    @patch.object(api, 'TianjiConnection')
    def test_roster_repeated_page_stops_and_http_failure_is_not_retried(self, factory):
        conn = factory.return_value
        conn.getresponse.return_value=response(dict(resultCode=200,resultData=dict(total=7,rows=[{'trkTrkno':'A'}])))
        with self.assertRaises(RuntimeError):
            api.device_roster('vehicle')
        self.assertEqual(conn.request.call_count,2)
        conn.getresponse.return_value=response({},302)
        with self.assertRaises(RuntimeError):
            api.device_roster('rtg')
        self.assertEqual(conn.request.call_count,3)

    @patch('socket.create_connection')
    def test_documented_ip_and_certificate_checks(self, create):
        sock = create.return_value.__enter__.return_value
        conn = api.TianjiConnection()
        self.assertEqual(conn.host, '10.140.20.163')
        self.assertTrue(conn.tls.check_hostname)
        self.assertEqual(conn.tls.verify_mode, ssl.CERT_REQUIRED)
        with patch.object(conn.tls, 'wrap_socket') as wrap:
            conn.request('GET', '/')
            wrap.assert_called_once_with(sock, server_hostname='tianji')
            self.assertIn(b'Host: 10.140.20.163:31710\r\n', wrap.return_value.sendall.call_args.args[0])
        self.assertEqual([c.args[0] for c in create.call_args_list],
                         [('10.140.20.163', 31710)])
        conn.close()

    @patch('socket.create_connection')
    def test_certificate_rejection_does_not_retry_by_ip(self, create):
        conn = api.TianjiConnection()
        with patch.object(conn.tls, 'wrap_socket', side_effect=ssl.SSLCertVerificationError):
            with self.assertRaises(ssl.SSLCertVerificationError):
                conn.connect()
        create.assert_called_once_with(('10.140.20.163', 31710), 8)

    @patch.object(api, 'TianjiConnection')
    def test_only_auth_and_scoped_get(self, factory):
        conn = factory.return_value
        rows = [dict(machNo='H101', taskStatus='1')]
        conn.getresponse.side_effect = [response(dict(access_token='test-token')),
                                        response(dict(resultCode='200', resultData=rows))]
        self.assertEqual(api.get_quay_crane_tasks('H101', 'id', 's&1'), rows)
        auth, query = conn.request.call_args_list
        self.assertEqual(auth.args[:2], ('POST', '/oauth/oauth/token'))
        self.assertEqual(parse_qs(auth.args[2]), dict(grant_type=['client_credentials'],
                                                       client_id=['id'], client_secret=['s&1']))
        self.assertEqual(query.args, ('GET', '/iecs/iecsOperateInstrCranes/getQuayCraneTask?machNo=H101'))
        self.assertEqual(query.kwargs['headers']['Authorization'], 'Bearer test-token')
        conn.close.assert_called_once()

    @patch.object(api, 'TianjiConnection')
    def test_invalid_number_redirect_and_cross_device_response_fail_closed(self, factory):
        with self.assertRaises(ValueError):
            api.get_quay_crane_tasks('H101&machNo=H102', 'id', 's')
        factory.assert_not_called()
        conn = factory.return_value
        conn.getresponse.return_value = response({}, 302)
        with self.assertRaisesRegex(RuntimeError, '302'):
            api.get_quay_crane_tasks('H101', 'id', 's')
        self.assertEqual(conn.request.call_count, 1)
        conn.getresponse.side_effect = [response(dict(access_token='test-token')),
                                        response(dict(resultCode=200, resultData=[dict(machNo='H102')]))]
        with self.assertRaisesRegex(RuntimeError, '编号'):
            api.get_quay_crane_tasks('H101', 'id', 's')

    @patch.object(api, 'TianjiConnection')
    def test_yard_and_read_only_boundary(self, factory):
        for name in ('updateLockLogoAllDigital', '../getCNTR', 'getCNTR?Block=3C'):
            with self.assertRaises(ValueError):
                api.query_iecs(name, 'id', 's')
        with self.assertRaises(ValueError):
            api.get_yard_containers('3C&Block=A', 'id', 's')
        factory.assert_not_called()
        conn = factory.return_value
        rows = [dict(block='3C', bay='01', row=2, level=i, containerNo='private') for i in (1, 3)]
        conn.getresponse.side_effect = [response(dict(access_token='test-token')),
                                        response(dict(resultCode=200, resultData=rows))]
        result = api.get_yard_containers('3C', 'id', 's')
        self.assertEqual(conn.request.call_args.args, ('GET', '/iecs/iecsYardContainers/getCNTR?Block=3C'))
        self.assertEqual(api.yard_summary(result), dict(count=2, bays={'01': {'2': ['1', '3']}}))
        with patch.object(api, 'query_iecs', return_value=rows):
            with self.assertRaises(RuntimeError):
                api.get_yard_containers('4C', 'id', 's')

    @patch.object(api, 'get_yard_containers', side_effect=TimeoutError)
    def test_timeout_removes_old_occupancy(self, query):
        from services.port_mqtt_readonly import poll_yard
        stop = Mock()
        stop.is_set.side_effect = [False, True]
        latest = {'yard': {'count': 1}}
        poll_yard('3C', ('id', 's'), latest, stop)
        self.assertEqual(latest['yard'], dict(block='3C', failed=True, error=api.query_failure(TimeoutError())))
        stop.wait.assert_called_once_with(60)
