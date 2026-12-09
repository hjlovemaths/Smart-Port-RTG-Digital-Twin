"""Check administrator routes, scene-safe identity, and scoped machine authentication."""

from pathlib import Path
import sys

import httpx
import pytest
from starlette.applications import Starlette
from starlette.responses import JSONResponse

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse' / 'scripts'))
from webrtc_auth import Accounts, ViewerAuth
from webrtc_device_store import DeviceStore
from webrtc_shadow_api import install_shadow_routes


ORIGIN = 'http://test:8011'
DEVICES = '/api/admin/devices'
SYNC = '/api/admin/shadows/digital-twin/sync'
PASSWORD = 'FixturePass123!'


async def downstream(scope, receive, send):
    response = JSONResponse({'machine': bool(scope.get('smartport_shadow_machine')),
                             'role': scope.get('smartport_session', {}).get('role')})
    await response(scope, receive, send)


@pytest.fixture
def app(tmp_path):
    accounts = Accounts(tmp_path / 'accounts.sqlite3')
    accounts.initialize('admin', PASSWORD, 'viewer', PASSWORD)
    return ViewerAuth(downstream, accounts)


def client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN)


async def login(browser, username):
    response = await browser.post('/auth/login', data={'username': username, 'password': PASSWORD},
                                  headers={'origin': ORIGIN})
    assert response.status_code == 303
    browser.headers['origin'] = ORIGIN


@pytest.mark.asyncio
async def test_admin_reads_separate_shadows_and_only_twin_accepts_machine_updates(tmp_path, monkeypatch):
    web = Starlette()
    install_shadow_routes(web, tmp_path)
    accounts = Accounts(tmp_path / '.cache/webrtc-auth/accounts.sqlite3')
    accounts.initialize('admin', PASSWORD, 'viewer', PASSWORD)
    app = ViewerAuth(web, accounts)
    monkeypatch.setenv('SMARTPORT_TWIN_SHADOW_TOKEN', 'test-shadow-token')
    token = {'Authorization': 'Bearer test-shadow-token'}
    payload = {'source': 'tos', 'event_id': 'fixture-42',
               'devices': [{'id': 'STS_08', 'position_m': [10, 20, 0]}],
               'containers': [{'id': 'TEST0000001', 'yard': '1C', 'bay': 46, 'row': 2, 'tier': 1, 'size_ft': 40}]}
    async with client(app) as browser:
        assert (await browser.get('/api/admin/shadows/digital-twin', headers=token)).status_code == 401
        assert (await browser.post(SYNC, json=payload, headers=token)).json() == {'revision': 1, 'duplicate': False}
        assert (await browser.post(SYNC, json=payload, headers=token)).json()['duplicate'] is True
        await login(browser, 'viewer')
        assert (await browser.get('/api/admin/shadows/simulation')).status_code == 403
        await login(browser, 'admin')
        assert '港区影子系统' in (await browser.get('/shadows')).text
        assert (await browser.get('/api/admin/shadows/simulation?yard=1C')).json()['container_count'] == 0
        twin = (await browser.get('/api/admin/shadows/digital-twin?yard=1C')).json()
        assert twin['devices'][0]['position_m'] == [10, 20, 0]
        assert twin['containers'][0]['id'] == 'TEST0000001'


@pytest.mark.asyncio
async def test_admin_adds_edits_and_deletes_devices(app):
    async with client(app) as browser:
        assert (await browser.get(DEVICES)).status_code == 401
        assert (await browser.get('/auth/devices')).status_code == 303
        await login(browser, 'viewer')
        assert (await browser.get('/auth/devices')).status_code == 403
        assert (await browser.get(DEVICES)).status_code == 403
        assert (await browser.get('/shadows')).status_code == 403
        assert (await browser.post(SYNC)).status_code == 403
        await login(browser, 'admin')

        vehicle = {'category': 'vehicle', 'number': 'AIV07', 'name': '07号AIV', 'vehicle_type': 'aiv',
                   'license_plate': '沪 A00000', 'vin': 'TESTVIN7', 'edge_address': '192.0.2.7'}
        created = await browser.post(DEVICES, json=vehicle)
        assert created.status_code == 201
        assert all(created.json()[key] == value for key, value in vehicle.items() if key != 'edge_address')
        assert created.json()['edge_address'] == '192.0.2.7:48745'
        assert created.json()['scene_id'] is None
        assert (await browser.post(DEVICES, json=vehicle | {'number': 'aiv07'})).status_code == 409
        device_url = created.headers['location']
        assert (await browser.put(device_url, json={'scene_id': 'STS_01'})).status_code == 400
        assert (await browser.put(device_url, json={'edge_address': 'https://192.0.2.7/'})).status_code == 400
        assert (await browser.put(device_url, json={'name': '新名称'}, headers={'origin': 'http://other.local'})).status_code == 403
        renamed = await browser.put(device_url, json={'name': '<试验 AIV>', 'edge_address': '2001:db8::7'})
        assert renamed.json()['id'] == created.json()['id']
        assert renamed.json()['edge_address'] == '[2001:db8::7]:48745'
        assert (await browser.get(device_url)).json()['license_plate'] == vehicle['license_plate']
        page = await browser.get('/auth/devices')
        assert '&lt;试验 AIV&gt;' in page.text
        assert '<试验 AIV>' not in page.text
        assert (await browser.delete(device_url)).status_code == 204
        assert (await browser.get(device_url)).status_code == 404

        sts = {'action': 'create', 'category': 'sts', 'number': 'STS17', 'name': '17号桥吊',
               'edge_address': '192.0.2.9', 'plc_address': '198.51.100.9:502', 'host_address': '198.51.100.10'}
        response = await browser.post('/auth/devices', data=sts)
        assert response.status_code == 303
        page = await browser.get(response.headers['location'])
        assert '198.51.100.9:502' in page.text and '192.0.2.9:48743' in page.text
        rtg = await browser.post(DEVICES, json={'category': 'rtg', 'number': 'RTG52', 'name': '新场桥',
                                               'edge_address': '[2001:db8::8]:5040', 'host_address': '198.51.100.8'})
        assert rtg.status_code == 201 and rtg.json()['edge_address'] == '[2001:db8::8]:5040'


def test_scene_lookup_survives_rename_and_deletion(tmp_path):
    store = DeviceStore(tmp_path / 'devices.sqlite3')
    seed = {'category': 'sts', 'scene_id': 'STS_01', 'number': 'STS01', 'name': 'STS01 桥吊'}
    store.ensure_scene_devices([seed])
    original = store.find_by_scene_id('STS_01')
    store.update(original['id'], {'number': 'STS08', 'name': '生产桥吊八号'})
    restarted = DeviceStore(store.path)
    restarted.ensure_scene_devices([seed])
    assert restarted.display_name('STS_01') == '生产桥吊八号'
    assert restarted.find_by_scene_id('STS_01')['id'] == original['id']
    restarted.delete(original['id'])
    restarted.ensure_scene_devices([seed])
    assert restarted.display_name('STS_01', '原模型编号') == '原模型编号'
    assert not restarted.list_devices()


@pytest.mark.asyncio
async def test_machine_token_is_limited_to_one_write_endpoint(app, monkeypatch):
    monkeypatch.setenv('SMARTPORT_TWIN_SHADOW_TOKEN', 'fixture-scoped-token')
    bearer = {'authorization': 'Bearer fixture-scoped-token'}
    async with client(app) as browser:
        accepted = await browser.post(SYNC, headers=bearer)
        assert accepted.status_code == 200
        assert accepted.json() == {'machine': True, 'role': None}
        assert (await browser.post(SYNC, headers={'authorization': 'Bearer wrong'})).status_code == 403
        assert (await browser.get(SYNC, headers=bearer)).status_code == 401
        assert (await browser.get('/api/admin/shadows/digital-twin', headers=bearer)).status_code == 401
        assert (await browser.get(DEVICES, headers=bearer)).status_code == 401
        monkeypatch.delenv('SMARTPORT_TWIN_SHADOW_TOKEN')
        assert (await browser.post(SYNC, headers=bearer)).status_code == 403
        await login(browser, 'admin')
        assert (await browser.post(SYNC)).json() == {'machine': False, 'role': 'admin'}
