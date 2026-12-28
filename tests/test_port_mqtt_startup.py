"""Offline checks for the CMD prompts, endpoint selection and viewer reuse."""
import json
import os
import shutil
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from services import port_mqtt_readonly as monitor


def test_crashed_renderer_reuses_the_same_read_only_session_just_once(tmp_path, monkeypatch):
    args = SimpleNamespace(ground=False, light=False, fps=None, resume=None)
    (tmp_path/'kit.json').write_text(json.dumps(dict(stage='waisi.usda', focus='rtg/H220',
                                                    lod={'distant_yards':32})))
    secrets = ('SMARTPORT_MQTT_USER', 'SMARTPORT_MQTT_PASSWORD',
               'SMARTPORT_IECS_CLIENT_ID', 'SMARTPORT_IECS_CLIENT_SECRET')
    for name in secrets:
        monkeypatch.setenv(name, 'private')
    with patch.object(monitor.subprocess, 'Popen') as spawn:
        child = monitor.recover_monitor_renderer(args, tmp_path, 75, False)
        assert (tmp_path/'disable-lod').exists()
        assert child is spawn.return_value
        command, = spawn.call_args.args
        env = spawn.call_args.kwargs['env']
        assert '--wait-monitor' in command and command[command.index('--fps')+1] == '60'
        assert env['SMARTPORT_MONITOR_DIR'] == str(tmp_path)
        assert env['SMARTPORT_MONITOR_FOCUS'] == 'rtg/H220'
        assert not set(secrets).intersection(env)
        assert monitor.recover_monitor_renderer(args, tmp_path, 75, True) is None
        for normal in (0, 1, 2, 130):
            assert monitor.recover_monitor_renderer(args, tmp_path, normal, False) is None
        for marker in ('stop', 'quit-kit'):
            (tmp_path/marker).touch()
            assert monitor.recover_monitor_renderer(args, tmp_path, 75, False) is None
            (tmp_path/marker).unlink()
        os.utime(tmp_path/'kit.json', (1, 1))
        assert monitor.recover_monitor_renderer(args, tmp_path, 75, False) is None
        spawn.assert_called_once()


@pytest.mark.skipif(os.name != 'nt', reason='Windows CMD launcher')
@pytest.mark.parametrize('args,block', [([], 'auto'), (['3C'], '3C'), (['--workers'], 'auto'),
                                        (['3C', '--workers'], '3C')])
def test_production_cmd_always_enables_workers(tmp_path, args, block):
    launcher = shutil.copy(monitor.ROOT/'start_waisi_production.cmd', tmp_path)
    (tmp_path/'services').mkdir()
    (tmp_path/'services'/'port_mqtt_readonly.py').write_text(
        'import json, sys\nprint(json.dumps(sys.argv[1:]))\n', encoding='utf8')
    result = subprocess.run([launcher, *args], cwd=tmp_path, capture_output=True, text=True,
                            stdin=subprocess.DEVNULL, check=True, timeout=15)
    assert json.loads(result.stdout) == ['--full', '--choose-mqtt', '--open-viewer',
                                         '--block', block, '--workers']


@pytest.mark.parametrize('answers,expected', [
    (['', '31001'], 'tcp://10.140.20.201:31001'),
    (['1', '38084'], 'tcp://10.140.20.201:38084'),
    (['2', ''], 'tcp://10.140.20.201:1883'),
    (['2', '65535'], 'tcp://10.140.20.201:65535'),
    (['3', ''], 'ws://10.140.20.163:38084/mqtt'),
    (['3', '1'], 'ws://10.140.20.163:1/mqtt'),
    (['x', '4', '1', '', '0', '-1', '1.5', '65536', '12abc', ' 31001 '],
     'tcp://10.140.20.201:31001'),
])
def test_interactive_endpoint(answers, expected):
    with patch('builtins.input', side_effect=answers) as read:
        env, port = monitor.select_mqtt(None, None, True)
    assert read.call_count == len(answers)
    state = monitor.State()
    with patch('paho.mqtt.client.Client') as factory:
        client = monitor.client_for(state, 'user', 'secret', port, env)
        client.connect_async.assert_called_once_with(env.host, port, keepalive=30)
        assert state.broker == expected
        if expected.startswith('ws:'):
            assert factory.call_args.kwargs['transport'] == 'websockets'
            client.ws_set_options.assert_called_once_with(path='/mqtt')
            assert state.subscriptions is None
        else:
            assert factory.call_args.kwargs['transport'] == 'tcp'
            assert state.subscriptions is not None
            assert state.filters == tuple(monitor.DISCOVERY_TOPICS)


def test_explicit_port_skips_menu_and_preserves_old_routes():
    with patch('builtins.input', side_effect=AssertionError):
        for port, name in [(8983, 'production'), (1883, 'backup'), (38084, 'legacy'),
                           (38985, 'legacy'), (31001, 'production')]:
            assert monitor.select_mqtt(None, port, True) == (monitor.MQTT_ENVIRONMENTS[name], port)
        assert monitor.select_mqtt('production', 38985, True)[0].transport == 'tcp'
        assert monitor.select_mqtt('legacy', 1883, True)[0].transport == 'websockets'


@pytest.mark.parametrize('active_port', [31001, 8983])
def test_production_cmd_prompts_before_reusing_matching_viewer(monkeypatch, capsys, active_port):
    monkeypatch.delenv('SMARTPORT_MQTT_USER', raising=False)
    monkeypatch.delenv('SMARTPORT_MQTT_PASSWORD', raising=False)
    monkeypatch.setattr('sys.argv', ['monitor', '--full', '--choose-mqtt', '--open-viewer', '--block', 'auto'])
    prompts = []
    answers = iter(['user', 'mock-password', '1', '31001'])

    def answer(prompt):
        prompts.append(prompt)
        return next(answers)

    monkeypatch.setattr('builtins.input', answer)
    monkeypatch.setattr(monitor.getpass, 'getpass', answer)
    heartbeat = Mock()
    heartbeat.read_text.return_value = json.dumps(dict(
        updated=monitor.time.time(), stage='waisi.usda', link='subscribed', block='auto',
        broker=f'tcp://10.140.20.201:{active_port}'))
    with patch.object(monitor, 'CACHE') as cache, patch.object(monitor.socket, 'socket') as sock, \
            patch.object(monitor.webbrowser, 'open') as viewer, patch.object(monitor, 'client_for') as connect:
        cache.glob.return_value = [heartbeat]
        sock.return_value.__enter__.return_value.connect_ex.return_value = 0
        if active_port == 31001:
            assert monitor.main() == 0
            viewer.assert_called_once_with('http://localhost:8011/login')
        else:
            with pytest.raises(SystemExit, match='2'):
                monitor.main()
            viewer.assert_not_called()
        connect.assert_not_called()
    assert len(prompts) == 4
    assert all(word in prompt for word, prompt in zip(('账号', '密码', '环境', '端口'), prompts))
    out, err = capsys.readouterr()
    assert 'mock-password' not in out + err
    assert 'tcp://10.140.20.201:31001' in out
