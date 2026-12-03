"""Exercise central account management using isolated, in-process HTTP sessions."""

import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import time

import httpx
import pytest
from starlette.responses import PlainTextResponse

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "omniverse" / "scripts"))
from webrtc_auth import Accounts, COOKIE, ViewerAuth


BASE_URL = "http://test:8011"
ADMIN_PASSWORD = "AdminFixturePass!"
VIEWER_PASSWORD = "ViewerFixturePass!"
DRIVER_PASSWORD = "DriverFixturePass!"


async def protected_app(scope, receive, send):
    await PlainTextResponse("protected")(scope, receive, send)


@pytest.fixture
def server(tmp_path):
    accounts = Accounts(tmp_path / "accounts.sqlite3")
    accounts.initialize("admin", ADMIN_PASSWORD, "viewer", VIEWER_PASSWORD)
    return ViewerAuth(protected_app, accounts)


def client(server):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=server),
        base_url=BASE_URL,
        headers={"origin": BASE_URL},
    )


async def login(browser, username, password, landing):
    response = await browser.post("/auth/login", data={"username": username, "password": password})
    assert response.status_code == 303
    assert response.headers["location"] == landing


async def save_account(browser, action, username, role, *, device=None, password=None, enabled=True):
    fields = {"action": action, "username": username, "role": role}
    if device is not None:
        fields["device_id"] = device
    if password is not None:
        fields["password"] = password
    if enabled:
        fields["enabled"] = "1"
    return await browser.post("/auth/accounts", data=fields)


def assert_saved(response, username):
    assert response.status_code == 303, response.text
    assert response.headers["location"] == f"/auth/accounts?saved=1&username={username}"


@pytest.mark.asyncio
async def test_admin_creates_multiple_operators_without_broadening_device_access(server):
    async with client(server) as admin, client(server) as viewer, client(server) as operator:
        unsigned = await admin.get("/auth/accounts")
        assert unsigned.status_code == 303
        assert unsigned.headers["location"] == "/login"
        await login(viewer, "viewer", VIEWER_PASSWORD, "/?spectator=1")
        assert (await viewer.get("/auth/accounts")).status_code == 403
        refused = await save_account(viewer, "create", "operator", "rtg06_driver", password=DRIVER_PASSWORD)
        assert refused.status_code == 403

        await login(admin, "admin", ADMIN_PASSWORD, "/")
        assert_saved(await save_account(admin, "create", "ITK06", "rtg06_driver",
                                        device="RTG_06", password=DRIVER_PASSWORD), "ITK06")
        assert_saved(await save_account(admin, "create", "relief06", "rtg06_driver",
                                        password=DRIVER_PASSWORD), "relief06")
        assert_saved(await save_account(admin, "create", "RTG01", "rtg_driver",
                                        password=DRIVER_PASSWORD), "RTG01")

        page = await admin.get("/auth/accounts")
        assert page.status_code == 200
        assert all(username in page.text for username in ("ITK06", "relief06", "RTG01"))
        assert DRIVER_PASSWORD not in page.text
        await login(operator, "ITK06", DRIVER_PASSWORD, "/rtg06-driver")
        assert (await operator.get("/auth/me")).json()["device_id"] == "RTG_06"
        assert (await operator.get("/api/rtg06-driver/state")).status_code == 200
        for endpoint in ("/api/rtg-driver/state", "/api/truck-driver/state", "/api/iecs/state", "/auth/accounts"):
            assert (await operator.get(endpoint)).status_code == 403
        await login(operator, "relief06", DRIVER_PASSWORD, "/rtg06-driver")
        await login(operator, "RTG01", DRIVER_PASSWORD, "/rtg-driver")
        assert (await operator.get("/api/rtg-driver/state")).status_code == 200
        assert (await operator.get("/api/rtg06-driver/state")).status_code == 403


@pytest.mark.asyncio
async def test_role_and_enabled_changes_revoke_active_sessions_without_a_password_reset(server):
    async with client(server) as admin, client(server) as operator:
        await login(admin, "admin", ADMIN_PASSWORD, "/")
        assert_saved(await save_account(admin, "create", "ITK06", "rtg06_driver",
                                        password=DRIVER_PASSWORD), "ITK06")
        await login(operator, "ITK06", DRIVER_PASSWORD, "/rtg06-driver")
        lease = server.accounts.session(operator.cookies[COOKIE])

        assert_saved(await save_account(admin, "update", "ITK06", "viewer"), "ITK06")
        assert (await operator.get("/api/rtg06-driver/state")).status_code == 401
        assert lease.get("driver_released") or lease["expires"] <= time.time()
        await login(operator, "ITK06", DRIVER_PASSWORD, "/?spectator=1")
        assert (await operator.get("/auth/me")).json()["device_id"] is None
        assert (await operator.get("/api/rtg06-driver/state")).status_code == 403

        assert_saved(await save_account(admin, "update", "ITK06", "viewer", enabled=False), "ITK06")
        assert (await operator.get("/api/stream-config")).status_code == 401
        rejected = await operator.post("/auth/login", data={"username": "ITK06", "password": DRIVER_PASSWORD})
        assert rejected.status_code == 400
        assert_saved(await save_account(admin, "update", "ITK06", "rtg06_driver"), "ITK06")
        await login(operator, "ITK06", DRIVER_PASSWORD, "/rtg06-driver")


@pytest.mark.asyncio
async def test_invalid_device_pair_and_self_demotion_leave_accounts_unchanged(server):
    async with client(server) as admin, client(server) as operator:
        await login(admin, "admin", ADMIN_PASSWORD, "/")
        assert_saved(await save_account(admin, "create", "ITK06", "rtg06_driver",
                                        password=DRIVER_PASSWORD), "ITK06")
        await login(operator, "ITK06", DRIVER_PASSWORD, "/rtg06-driver")

        invalid = await save_account(admin, "update", "ITK06", "rtg06_driver", device="STS_01")
        assert invalid.status_code == 400
        assert (await operator.get("/auth/me")).json()["device_id"] == "RTG_06"
        assert (await operator.get("/api/rtg06-driver/state")).status_code == 200
        assert (await operator.get("/api/sts-driver/state")).status_code == 403

        assert_saved(await save_account(admin, "create", "relief_admin", "admin",
                                        password=ADMIN_PASSWORD), "relief_admin")
        assert (await save_account(admin, "update", "admin", "viewer")).status_code == 400
        assert (await save_account(admin, "update", "admin", "admin", enabled=False)).status_code == 400
        assert (await admin.get("/auth/accounts")).status_code == 200


@pytest.mark.asyncio
async def test_legacy_json_accounts_migrate_to_sqlite_and_keep_login_permissions(tmp_path):
    legacy_specs = (
        ("admin", ADMIN_PASSWORD, "admin"),
        ("viewer", VIEWER_PASSWORD, "viewer"),
        ("ITK06", DRIVER_PASSWORD, "rtg06_driver"),
    )
    legacy_records = {}
    for username, password, role in legacy_specs:
        salt = hashlib.sha256(username.encode()).digest()[:16]
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 310_000).hex()
        legacy_records[username] = {"role": role, "salt": salt.hex(), "hash": digest}
    legacy = tmp_path / "accounts.json"
    legacy.write_text(json.dumps(legacy_records), encoding="utf-8")
    database = tmp_path / "accounts.sqlite3"
    migrated_server = ViewerAuth(protected_app, Accounts(database))

    async with client(migrated_server) as admin, client(migrated_server) as viewer, client(migrated_server) as driver:
        await login(admin, "admin", ADMIN_PASSWORD, "/")
        await login(viewer, "viewer", VIEWER_PASSWORD, "/?spectator=1")
        await login(driver, "ITK06", DRIVER_PASSWORD, "/rtg06-driver")
        assert (await admin.get("/auth/accounts")).status_code == 200
        assert (await viewer.get("/auth/accounts")).status_code == 403
        assert (await driver.get("/auth/me")).json()["device_id"] == "RTG_06"
        assert (await driver.get("/api/rtg06-driver/state")).status_code == 200
        assert (await driver.get("/api/rtg-driver/state")).status_code == 403
        assert_saved(await save_account(admin, "update", "ITK06", "rtg06_driver", enabled=False), "ITK06")

    assert database.is_file()
    with sqlite3.connect(database) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    records = Accounts(database).read()
    assert {name: record["role"] for name, record in records.items()} == {
        "admin": "admin", "viewer": "viewer", "ITK06": "rtg06_driver",
    }
    assert not records["ITK06"]["enabled"]
