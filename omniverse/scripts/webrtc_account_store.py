"""SQLite storage for WebRTC accounts and migration from the local JSON store."""

import json
import re
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from webrtc_account_catalog import ACCOUNT_PROFILES


USERNAME = re.compile(r'[A-Za-z0-9_.-]{1,64}')
SALT = re.compile(r'[0-9a-f]{32}')
PASSWORD_HASH = re.compile(r'[0-9a-f]{64}')
RECORD_FIELDS = {'role', 'device_id', 'enabled', 'salt', 'hash'}
CREATE_ACCOUNTS = '''
    CREATE TABLE webrtc_accounts (
        username TEXT PRIMARY KEY NOT NULL,
        role TEXT NOT NULL,
        device_id TEXT,
        enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
        salt TEXT NOT NULL CHECK (length(salt) = 32 AND salt NOT GLOB '*[^0-9a-f]*'),
        hash TEXT NOT NULL CHECK (length(hash) = 64 AND hash NOT GLOB '*[^0-9a-f]*')
    )
'''
INSERT_ACCOUNT = '''
    INSERT INTO webrtc_accounts (username, role, device_id, enabled, salt, hash)
    VALUES (:username, :role, :device_id, :enabled, :salt, :hash)
'''
UPDATE_ACCOUNT = '''
    UPDATE webrtc_accounts SET role = :role, device_id = :device_id, enabled = :enabled,
        salt = :salt, hash = :hash WHERE username = :username
'''
ADMIN_REQUIRED = '至少保留一个已启用的管理员账号'


def _valid_username(username):
    return isinstance(username, str) and USERNAME.fullmatch(username) is not None


def _unique_json_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('账号 JSON 存在重复字段')
        result[key] = value
    return result


def _credentials(data):
    if not isinstance(data, dict) or data.keys() != {'salt', 'hash'}:
        raise ValueError('账号密码记录无效')
    salt, digest = data['salt'], data['hash']
    if (not isinstance(salt, str) or not SALT.fullmatch(salt)
            or not isinstance(digest, str) or not PASSWORD_HASH.fullmatch(digest)):
        raise ValueError('账号密码记录无效')
    return dict(salt=salt, hash=digest)


def _validate_record(record):
    if not isinstance(record, dict) or record.keys() - RECORD_FIELDS:
        raise ValueError('账号记录无效')
    role = record.get('role')
    if not isinstance(role, str) or role not in ACCOUNT_PROFILES:
        raise ValueError('无效账号角色')
    assigned_device = ACCOUNT_PROFILES[role]['device_id']
    device_id = record.get('device_id', assigned_device)
    if device_id != assigned_device:
        raise ValueError('设备与账号角色不匹配')
    enabled = record.get('enabled', True)
    if type(enabled) is not bool:
        raise ValueError('账号启用状态无效')
    credentials = _credentials({key: record.get(key) for key in ('salt', 'hash')})
    return dict(role=role, device_id=device_id, enabled=enabled, **credentials)


def _validated_records(records):
    if not isinstance(records, dict) or not all(_valid_username(name) for name in records):
        raise ValueError('账号列表或账号名无效')
    validated = {name: _validate_record(record) for name, record in records.items()}
    if not any(record['role'] == 'admin' and record['enabled'] for record in validated.values()):
        raise ValueError(ADMIN_REQUIRED)
    return validated


def _record(row):
    if row is None:
        return None
    values = dict(row)
    if type(values['enabled']) is not int or values['enabled'] not in (0, 1):
        raise ValueError('账号启用状态无效')
    values['enabled'] = bool(values['enabled'])
    return _validate_record(values)


class AccountStore:
    def __init__(self, path: Path, legacy_path: Path | None = None):
        self.path = Path(path)
        self.legacy_path = Path(legacy_path) if legacy_path is not None else None

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=5.)
        db.row_factory = sqlite3.Row
        return db

    @contextmanager
    def _write(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            yield db

    @staticmethod
    def _has_schema(db):
        row = db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'webrtc_accounts'").fetchone()
        return row is not None

    @staticmethod
    def _install(db, records):
        db.execute(CREATE_ACCOUNTS)
        db.executemany(INSERT_ACCOUNT, [dict(username=name, **record) for name, record in records.items()])

    @staticmethod
    def _find(db, username):
        row = db.execute('SELECT role, device_id, enabled, salt, hash FROM webrtc_accounts WHERE username = ?',
                         (username,)).fetchone()
        return _record(row)

    def configured(self) -> bool:
        if self.path.exists():
            with closing(self._connect()) as db:
                if self._has_schema(db):
                    return True
        if self.legacy_path is None or not self.legacy_path.exists():
            return False

        # Validate every row before creating a database. A concurrent writer
        # may finish first, so check again inside the SQLite write transaction.
        try:
            source = self.legacy_path.read_text(encoding='utf-8')
            records = _validated_records(json.loads(source, object_pairs_hook=_unique_json_keys))
        except ValueError as error:
            raise ValueError('旧账号文件无法迁移，请检查账号配置') from error
        with self._write() as db:
            if not self._has_schema(db):
                self._install(db, records)
        return True

    def read(self) -> dict[str, dict] | None:
        if not self.configured():
            return None
        with closing(self._connect()) as db:
            rows = db.execute('SELECT username, role, device_id, enabled, salt, hash FROM webrtc_accounts ORDER BY username')
            records = {}
            for row in rows:
                values = dict(row)
                name = values.pop('username')
                if not _valid_username(name):
                    raise ValueError('账号名无效')
                records[name] = _record(values)
            return records

    def get(self, username) -> dict | None:
        if not _valid_username(username) or not self.configured():
            return None
        with closing(self._connect()) as db:
            return self._find(db, username)

    def initialize(self, records: dict):
        if self.configured():
            raise ValueError('账号已初始化')
        validated = _validated_records(records)
        with self._write() as db:
            if self._has_schema(db):
                raise ValueError('账号已初始化')
            self._install(db, validated)

    def save(self, username, *, role, device_id, enabled, credentials=None,
             create=False, protected_username=None, exclusive_role=False):
        if not _valid_username(username):
            raise ValueError('账号限 1–64 位英文字母、数字、下划线、点或短横线')
        if credentials is not None:
            credentials = _credentials(credentials)
        if not self.configured():
            raise ValueError('请先初始化管理员账号')

        with self._write() as db:
            current = self._find(db, username)
            if create and current is not None:
                raise ValueError('账号名已存在')
            if not create and current is None:
                raise ValueError('账号不存在')
            if credentials is None:
                if current is None:
                    raise ValueError('创建账号需要密码')
                credentials = {key: current[key] for key in ('salt', 'hash')}
            record = _validate_record(dict(role=role, device_id=device_id, enabled=enabled, **credentials))

            if protected_username is not None:
                actor = self._find(db, protected_username)
                if not actor or actor['role'] != 'admin' or not actor['enabled']:
                    raise ValueError('当前账号已失去管理员权限')
                if username == protected_username and (role != 'admin' or not enabled):
                    raise ValueError('不能停用当前登录的管理员账号或降低其权限')
            if exclusive_role:
                if current and current['role'] != role:
                    raise ValueError('不能覆盖其他权限账号')
                if create and db.execute('SELECT 1 FROM webrtc_accounts WHERE role = ?', (role,)).fetchone():
                    raise ValueError('该角色已有账号，请使用已有账号名')

            db.execute(INSERT_ACCOUNT if create else UPDATE_ACCOUNT, dict(username=username, **record))
            if db.execute("SELECT 1 FROM webrtc_accounts WHERE role = 'admin' AND enabled = 1").fetchone() is None:
                raise ValueError(ADMIN_REQUIRED)
        return record

    def activate_pending_sts_account(self):
        self._activate_pending_account('sts', 'sts_driver', 'STS', '已有 STS 司机账号，未覆盖')

    def activate_pending_sim2real_account(self):
        self._activate_pending_account('sim2real', 'sim2real', 'Sim2Real')

    def activate_pending_product_account(self):
        self._activate_pending_account('product', 'product', '产品展示')

    def _activate_pending_account(self, file_role, role, label, other_account_error=None):
        pending = (self.legacy_path or self.path).with_name(f'pending-{file_role}-account.json')
        try:
            source = pending.read_text(encoding='utf-8')
            data = json.loads(source, object_pairs_hook=_unique_json_keys)
            if not isinstance(data, dict) or data.keys() != {'username', 'record'}:
                raise ValueError('待启用账号格式无效')
            username = data['username']
            record = _validate_record(data['record'])
            if not _valid_username(username) or record['role'] != role or not record['enabled']:
                raise ValueError('待启用账号格式无效')
        except FileNotFoundError:
            return
        except ValueError as error:
            raise ValueError(f'待启用的 {label} 账号记录无效') from error

        if not self.configured():
            raise ValueError('请先初始化管理员账号')
        with self._write() as db:
            current = self._find(db, username)
            if current is not None and current != record:
                raise ValueError(f'{label} 账号名已存在，未覆盖已有账号')
            if other_account_error and db.execute('SELECT 1 FROM webrtc_accounts WHERE role = ? AND username != ?',
                                                  (role, username)).fetchone():
                raise ValueError(other_account_error)
            if current is None:
                db.execute(INSERT_ACCOUNT, dict(username=username, **record))

        # If the process previously stopped after committing, the identical
        # record is accepted and the same pending request can be consumed.
        try:
            if pending.read_text(encoding='utf-8') == source:
                pending.unlink(missing_ok=True)
        except FileNotFoundError:
            pass
