"""Keep the callbacks for one manual Apifox unload demo on localhost."""

import argparse
import json
import os

from iecs_edge_orders import CallbackHandler, OrderDispatcher, loopback_port, request
from iecs_edge_order_plan import WIRE, default_manifest


class ManualCallbackHandler(CallbackHandler):
    def do_GET(self):
        if self.path not in ('/apifox/next', '/apifox/packet'):
            return super().do_GET()
        if not self.authorized():
            return self.reply(403, {'success': False})
        dispatcher = self.server.owner
        with dispatcher.cv:
            job = dispatcher.orders[0]
            answer = dict(status=job['status'], phase=job['phase'], error=job['error'] or dispatcher.error,
                          steps=[dict(operation=s['operation'], status=s['status'],
                                      callbacks=list(s.get('callbacks', ()))) for s in job['steps']
                                 if s['operation'] != 'stage'])
            for packet, step, notices in dispatcher.commands.values():
                device = step['device']
                ack = WIRE[device[:3]][2]
                pending = dispatcher.pending_packet
                if (pending and pending['taskList'][0]['taskId'] == step['command_id']
                        and step['status'] == 'sent' and ack not in notices and not dispatcher.halt.is_set()):
                    answer.update(device=device, operation=step['operation'],
                                  url=f'http://127.0.0.1:{dispatcher.ports[device]}/process',
                                  body=pending)
                    break
        if self.path == '/apifox/packet':
            if 'body' in answer:
                return self.reply(200, answer['body'])
            return self.reply(409, dict(message='当前没有待发送报文，请查询 /apifox/next。',
                                        phase=answer['phase'], error=answer['error']))
        self.reply(200, answer)


class ManualUnloadDispatcher(OrderDispatcher):
    """Apifox sends the task packets. IECS continues to confirm callbacks."""

    callback_handler = ManualCallbackHandler
    pending_packet = None

    def _send(self, device, packet):
        if packet['pid'] == WIRE[device[:3]][1]:
            with self.cv:
                self.pending_packet = packet
            return
        super()._send(device, packet)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--gateway', default='http://127.0.0.1:48672')
    parser.add_argument('--callback-port', type=int, default=48673)
    args = parser.parse_args()
    gateway = loopback_port(args.gateway)
    token = os.getenv('SMARTPORT_IECS_TOKEN', '')
    devices = request(gateway, '/state', token=token)
    if not devices.get('scene_routes'):
        parser.error('请先在 8011 开启 76 台五类作业接入。')
    if (devices.get('job_batch') or {}).get('status') in ('starting', 'ready', 'running'):
        parser.error('已有批次正在运行。')
    demo = dict(default_manifest()[0], id='APIFOX-UNLOAD-01')
    dispatcher = ManualUnloadDispatcher(
        devices, [demo], gateway_port=gateway, callback_port=args.callback_port,
        token=token, workers=1, timeout=600.)
    try:
        dispatcher.start()
        print(f'在 Apifox 查询 http://127.0.0.1:{dispatcher.callback_port}/apifox/next',
              flush=True)
        while not dispatcher.wait(1.):
            pass
    except KeyboardInterrupt:
        print('正在关闭演示批次。', flush=True)
    finally:
        dispatcher.close()
    final = dispatcher.snapshot()
    print(json.dumps(final['orders'][0], ensure_ascii=False, indent=2))
    return int(final['status'] != 'completed')


if __name__ == '__main__':
    raise SystemExit(main())
