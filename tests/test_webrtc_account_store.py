"""Check SQLite account migration, guards and concurrent updates in temporary stores."""

import json
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))

from webrtc_account_catalog import ACCOUNT_PROFILES
from webrtc_account_store import AccountStore


CREDENTIALS = {'salt': '4a' * 16, 'hash': '3b' * 32}
REPLACEMENT = {'salt': '5b' * 16, 'hash': '2c' * 32}


def record(role, **values):
    return {'role': role, **CREDENTIALS, **values}


def store_for(tmp_path):
    return AccountStore(tmp_path / 'accounts.sqlite3', tmp_path / 'accounts.json')


def test_sqlite_migrates_all_known_profiles_and_preserves_the_legacy_file(tmp_path):
    store = store_for(tmp_path)
    assert store.read() is None
    assert not store.path.exists()
    original = json.dumps({role: record(role) for role in ACCOUNT_PROFILES}, indent=2).encode()
    store.legacy_path.write_bytes(original)

    assert store.configured()
    migrated = store.read()
    assert set(migrated) == set(ACCOUNT_PROFILES)
    for role, account in migrated.items():
        assert account == dict(record(role), device_id=ACCOUNT_PROFILES[role]['device_id'], enabled=True)
    assert store.legacy_path.read_bytes() == original

    store.save('rtg06_driver', role='rtg06_driver', device_id='RTG_06', enabled=False,
               credentials=REPLACEMENT, protected_username='admin')
    reopened = store_for(tmp_path)
    assert reopened.get('rtg06_driver') == dict(role='rtg06_driver', device_id='RTG_06', enabled=False,
                                               **REPLACEMENT)
    assert reopened.legacy_path.read_bytes() == original
    assert reopened.get('admin') == migrated['admin']
    with sqlite3.connect(reopened.path) as db:
        columns = {field[1] for field in db.execute('PRAGMA table_info(webrtc_accounts)')}
        assert columns == {'username', 'role', 'device_id', 'enabled', 'salt', 'hash'}


@pytest.mark.parametrize('bad_record', [
    record('unmapped'), record('rtg06_driver', device_id='RTG_PRIMARY'), record('viewer', enabled=1),
    record('viewer', hash='not-a-hash'), record('viewer', salt='ff'), record('viewer', password='invalid'),
])
def test_invalid_legacy_record_refuses_the_entire_migration(tmp_path, bad_record):
    store = store_for(tmp_path)
    source = json.dumps({'admin': record('admin'), 'invalid': bad_record}).encode()
    store.legacy_path.write_bytes(source)
    with pytest.raises(ValueError, match='旧账号文件无法迁移'):
        store.configured()
    assert not store.path.exists()
    assert store.legacy_path.read_bytes() == source


def test_duplicate_json_keys_fail_closed(tmp_path):
    store = store_for(tmp_path)
    admin = json.dumps(record('admin'))
    store.legacy_path.write_text(f'{{"admin": {admin}, "admin": {admin}}}', encoding='utf-8')
    with pytest.raises(ValueError, match='旧账号文件无法迁移'):
        store.read()
    assert not store.path.exists()


def test_update_retains_credentials_and_rejects_invalid_roles_self_disable_and_duplicates(tmp_path):
    store = store_for(tmp_path)
    with pytest.raises(ValueError, match='至少保留一个'):
        store.initialize({'viewer': record('viewer')})
    store.initialize({'admin': record('admin'), 'staff': record('viewer'), 'backup': record('admin')})
    with pytest.raises(ValueError, match='账号已初始化'):
        store.initialize({'other': record('admin')})
    with pytest.raises(ValueError, match='设备与账号角色不匹配'):
        store.save('staff', role='rtg06_driver', device_id='RTG_PRIMARY', enabled=True)
    with pytest.raises(ValueError, match='当前登录的管理员'):
        store.save('admin', role='admin', device_id=None, enabled=False, protected_username='admin')
    with pytest.raises(ValueError, match='当前登录的管理员'):
        store.save('admin', role='viewer', device_id=None, enabled=True, protected_username='admin')
    with pytest.raises(ValueError, match='失去管理员权限'):
        store.save('backup', role='viewer', device_id=None, enabled=True, protected_username='staff')
    updated = store.save('staff', role='rtg06_driver', device_id='RTG_06', enabled=True,
                         protected_username='admin')
    assert updated == dict(record('rtg06_driver'), device_id='RTG_06', enabled=True)
    with pytest.raises(ValueError, match='该角色已有账号'):
        store.save('other', role='rtg06_driver', device_id='RTG_06', enabled=True,
                   credentials=CREDENTIALS, create=True, exclusive_role=True)
    with pytest.raises(ValueError, match='不能覆盖其他权限账号'):
        store.save('staff', role='rtg_driver', device_id='RTG_PRIMARY', enabled=True,
                   credentials=CREDENTIALS, exclusive_role=True)


def test_concurrent_disables_cannot_remove_the_last_enabled_admin(tmp_path):
    store = store_for(tmp_path)
    store.initialize({'admin1': record('admin'), 'admin2': record('admin')})
    ready = Barrier(2)

    def disable(username):
        thread_store = store_for(tmp_path)
        ready.wait(timeout=5.)
        try:
            thread_store.save(username, role='admin', device_id=None, enabled=False)
        except ValueError as error:
            assert '至少保留一个' in str(error)
            return False
        return True

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(disable, ['admin1', 'admin2'])) == [False, True]
    assert sum(account['enabled'] for account in store.read().values()) == 1


def test_legacy_password_reset_allows_multiple_existing_accounts_in_the_same_role(tmp_path):
    store = store_for(tmp_path)
    store.initialize({'admin': record('admin')})
    for username in ('driver1', 'driver2'):
        store.save(username, role='rtg06_driver', device_id='RTG_06', enabled=True,
                   credentials=CREDENTIALS, create=True)

    store.save('driver1', role='rtg06_driver', device_id='RTG_06', enabled=True,
               credentials=REPLACEMENT, exclusive_role=True)

    assert store.get('driver1')['hash'] == REPLACEMENT['hash']
    assert store.get('driver2')['hash'] == CREDENTIALS['hash']
    with pytest.raises(ValueError, match='不能覆盖其他权限账号'):
        store.save('driver1', role='rtg_driver', device_id='RTG_PRIMARY', enabled=True,
                   credentials=REPLACEMENT, exclusive_role=True)


def test_legacy_pending_sts_activation_is_idempotent_and_never_overwrites(tmp_path):
    store = store_for(tmp_path)
    store.initialize({'admin': record('admin'), 'existing': record('viewer')})
    pending = tmp_path / 'pending-sts-account.json'

    incompatible = json.dumps({'username': 'existing', 'record': record('sts_driver')})
    pending.write_text(incompatible, encoding='utf-8')
    with pytest.raises(ValueError, match='未覆盖已有账号'):
        store.activate_pending_sts_account()
    assert pending.read_text(encoding='utf-8') == incompatible
    assert store.get('existing')['role'] == 'viewer'

    sts_source = json.dumps({'username': 'sts', 'record': record('sts_driver')})
    for _ in range(2):
        pending.write_text(sts_source, encoding='utf-8')
        store.activate_pending_sts_account()
        assert not pending.exists()
        assert store.get('sts') == dict(record('sts_driver'), device_id='STS_01', enabled=True)
