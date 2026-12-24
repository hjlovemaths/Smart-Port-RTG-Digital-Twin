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


@pytest.mark.parametrize("role", ["sim2real", "product"])
def test_pending_account_is_activated_on_install_and_reload(server, monkeypatch, role):
    from starlette.applications import Starlette
    import webrtc_auth

    class LocalAccounts(Accounts):
        def __init__(self, **options):
            super().__init__(server.accounts.path, **options)

    monkeypatch.setattr(webrtc_auth, "Accounts", LocalAccounts)
    application = Starlette()
    pending = server.accounts.path.with_name(f"pending-{role}-account.json")
    record = {
        "role": role, "device_id": None, "enabled": True,
        **webrtc_auth.new_credentials(DRIVER_PASSWORD),
    }
    for _ in range(2):
        pending.write_text(json.dumps({"username": role, "record": record}), encoding="utf-8")
        webrtc_auth.install_auth(application)
        assert not pending.exists()
        accounts = application.middleware_stack.accounts
        assert accounts.store.get(role) == record
        assert accounts.session(accounts.login(role, DRIVER_PASSWORD, "test"))["role"] == role


@pytest.mark.asyncio
async def test_product_account_is_limited_to_showroom_and_viewport(server):
    view, stream = "/api/product/view", "/api/product/stream"
    assets = ("/static/smartport-product.js", "/static/smartport-product.css")
    async with client(server) as admin, client(server) as viewer, client(server) as product:
        assert (await product.get("/product")).headers["location"] == "/login"
        assert (await product.get(stream)).status_code == 401
        assert (await product.post(view)).status_code == 401
        await login(viewer, "viewer", VIEWER_PASSWORD, "/?spectator=1")
        assert (await viewer.get("/product")).headers["location"] == "/?spectator=1"
        for path in (*assets, stream):
            assert (await viewer.get(path)).status_code == 403
        assert (await viewer.post(view)).status_code == 403

        await login(admin, "admin", ADMIN_PASSWORD, "/")
        assert '<option value="product">产品展示</option>' in (await admin.get("/auth/accounts")).text
        assert_saved(await save_account(admin, "create", "product", "product", password=DRIVER_PASSWORD), "product")
        await login(product, "product", DRIVER_PASSWORD, "/product")
        assert (await product.get("/auth/me")).json()["role"] == "product"
        for path in ("/", "/rtg-driver", "/sim2real"):
            assert (await product.get(path)).headers["location"] == "/product"
        for browser in (admin, product):
            for path in ("/product", *assets):
                assert (await browser.get(path)).status_code == 200
                assert (await browser.head(path)).status_code == 200
                assert (await browser.post(path)).status_code == 405
            assert (await browser.get(stream)).status_code == 200
            assert (await browser.post(view, json={})).status_code == 200
            assert (await browser.post(stream)).status_code == 405
            assert (await browser.get(view)).status_code == 405
            assert (await browser.post(view, headers={"origin": "http://other"})).status_code == 403
        for path in ("/auth/accounts", "/api/stream-config", "/api/rtg-driver/state", "/api/sim2real/stream",
                     "/api/iecs/state", "/api/product/unknown", "/static/smartport-agent.js"):
            assert (await product.get(path)).status_code == 403
        assert (await product.post("/api/smartport-agent/navigate", json={})).status_code == 403
        assert_saved(await save_account(admin, "update", "product", "product", enabled=False), "product")
        assert (await product.get(stream)).status_code == 401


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
async def test_sim2real_account_uses_only_its_workbench_and_assets(server, monkeypatch):
    import sim2real_physx_web

    native_endpoint = "/api/sim2real/physx"
    scan_endpoint = "/api/sim2real/ship-scan"
    frame_endpoint = "/api/sim2real/ship-frame"
    yard_scan = "/api/sim2real/yard-scan"
    yard_stream = "/api/sim2real/yard-stream"
    airs = "/api/sim2real/airs"
    airs_stream = "/api/sim2real/airs-stream"
    aiss = "/api/sim2real/aiss"
    aiss_stream = "/api/sim2real/aiss-stream"
    gmss = "/api/sim2real/gmss"
    gmss_stream = "/api/sim2real/gmss-stream"
    cpgs = "/api/sim2real/cpgs"
    cpgs_stream = "/api/sim2real/cpgs-stream"
    monkeypatch.setattr(sim2real_physx_web, "available", lambda _: True)
    solved = {"engine": "PhysX", "frames": [{"time": 0}, {"time": 1, "complete": True}]}
    monkeypatch.setattr(sim2real_physx_web, "solve", lambda _, settings: solved)
    async with client(server) as admin, client(server) as viewer, client(server) as sim2real:
        destination = "/sim2real"
        assets = (
            "/static/smartport-sim2real.css", "/static/smartport-sim2real.js",
            "/static/smartport-sim2real-physics.js", "/static/smartport-sim2real-view.js",
            "/static/smartport-sim2real-rtg220.bin",
            "/static/smartport-ship-scan.css", "/static/smartport-ship-scan-view.js",
            "/static/smartport-ship-scan.js",
            "/static/smartport-ship-usd.js", "/static/smartport-ship-usd.bin",
            "/static/smartport-yard-scan.css", "/static/smartport-yard-detection.js", "/static/smartport-yard-scan.js",
            "/static/smartport-airs.css", "/static/smartport-airs.js",
            "/static/smartport-aiss.css", "/static/smartport-aiss.js",
            "/static/smartport-camera-tour.js", "/static/smartport-gmss.css", "/static/smartport-gmss.js",
            "/static/smartport-cpgs.css", "/static/smartport-cpgs.js",
        )
        assert (await sim2real.get(destination)).headers["location"] == "/login"
        assert (await sim2real.get(native_endpoint)).status_code == 401
        assert (await sim2real.get("/api/sim2real/stream")).status_code == 401
        assert (await sim2real.post(scan_endpoint)).status_code == 401
        assert (await sim2real.post(frame_endpoint)).status_code == 401
        assert (await sim2real.post(yard_scan)).status_code == 401
        assert (await sim2real.get(yard_stream)).status_code == 401
        assert (await sim2real.post(airs)).status_code == 401
        assert (await sim2real.get(airs_stream)).status_code == 401
        assert (await sim2real.post(aiss)).status_code == 401
        assert (await sim2real.get(aiss_stream)).status_code == 401
        assert (await sim2real.post(gmss)).status_code == 401
        assert (await sim2real.get(gmss_stream)).status_code == 401
        assert (await sim2real.post(cpgs)).status_code == 401
        assert (await sim2real.get(cpgs_stream)).status_code == 401
        await login(viewer, "viewer", VIEWER_PASSWORD, "/?spectator=1")
        assert (await viewer.get(destination)).headers["location"] == "/?spectator=1"
        for asset in assets:
            assert (await viewer.get(asset)).status_code == 403
        assert (await viewer.post(native_endpoint, json={})).status_code == 403
        assert (await viewer.post(scan_endpoint)).status_code == 403
        assert (await viewer.post(frame_endpoint)).status_code == 403
        assert (await viewer.post(yard_scan)).status_code == 403
        assert (await viewer.get(yard_stream)).status_code == 403
        assert (await viewer.post(airs)).status_code == 403
        assert (await viewer.get(airs_stream)).status_code == 403
        assert (await viewer.post(aiss)).status_code == 403
        assert (await viewer.get(aiss_stream)).status_code == 403
        assert (await viewer.post(gmss)).status_code == 403
        assert (await viewer.get(gmss_stream)).status_code == 403
        assert (await viewer.post(cpgs)).status_code == 403
        assert (await viewer.get(cpgs_stream)).status_code == 403
        assert (await viewer.get("/api/sim2real/frame")).status_code == 403
        assert (await viewer.post("/api/sim2real/command", json={"action": "open"})).status_code == 403

        await login(admin, "admin", ADMIN_PASSWORD, "/")
        assert '<option value="sim2real">Sim2Real 仿真员</option>' in (await admin.get("/auth/accounts")).text
        assert_saved(await save_account(admin, "create", "sim2real", "sim2real",
                                        password=DRIVER_PASSWORD), "sim2real")
        assert DRIVER_PASSWORD.encode() not in server.accounts.path.read_bytes()
        assert (await admin.get(destination)).status_code == 200
        assert (await admin.post(scan_endpoint)).status_code == 200
        assert (await admin.post(frame_endpoint)).status_code == 200
        assert (await admin.post(yard_scan)).status_code == 200
        assert (await admin.get(yard_stream)).status_code == 200
        assert (await admin.post(airs)).status_code == 200
        assert (await admin.get(airs_stream)).status_code == 200
        assert (await admin.post(aiss)).status_code == 200
        assert (await admin.get(aiss_stream)).status_code == 200
        assert (await admin.post(gmss)).status_code == 200
        assert (await admin.get(gmss_stream)).status_code == 200
        assert (await admin.post(cpgs)).status_code == 200
        assert (await admin.get(cpgs_stream)).status_code == 200

        await login(sim2real, "sim2real", DRIVER_PASSWORD, destination)
        assert (await sim2real.get("/auth/me")).json()["role"] == "sim2real"
        assert (await sim2real.get(destination)).status_code == 200
        assert (await sim2real.get("/api/sim2real/state")).status_code == 200
        assert (await sim2real.get("/api/sim2real/command")).status_code == 405
        assert (await sim2real.get(scan_endpoint)).status_code == 405
        assert (await sim2real.post(scan_endpoint)).status_code == 200
        assert (await sim2real.post(scan_endpoint, headers={"origin": "http://other"})).status_code == 403
        assert (await sim2real.get(frame_endpoint)).status_code == 405
        assert (await sim2real.post(frame_endpoint)).status_code == 200
        assert (await sim2real.post(frame_endpoint, headers={"origin": "http://other"})).status_code == 403
        assert (await sim2real.post(yard_scan)).status_code == 200
        assert (await sim2real.get(yard_stream)).status_code == 200
        assert (await sim2real.get(yard_scan)).status_code == 405
        assert (await sim2real.post(yard_stream)).status_code == 405
        assert (await sim2real.post(yard_scan, headers={"origin": "http://other"})).status_code == 403
        assert (await sim2real.post(airs)).status_code == 200
        assert (await sim2real.get(airs_stream)).status_code == 200
        assert (await sim2real.get(airs)).status_code == 405
        assert (await sim2real.post(airs_stream)).status_code == 405
        assert (await sim2real.post(airs, headers={"origin": "http://other"})).status_code == 403
        assert (await sim2real.post(aiss)).status_code == 200
        assert (await sim2real.get(aiss_stream)).status_code == 200
        assert (await sim2real.post(gmss)).status_code == 200
        assert (await sim2real.get(gmss_stream)).status_code == 200
        assert (await sim2real.get(gmss)).status_code == 405
        assert (await sim2real.post(gmss_stream)).status_code == 405
        assert (await sim2real.post(gmss, headers={"origin": "http://other"})).status_code == 403
        assert (await sim2real.get(aiss)).status_code == 405
        assert (await sim2real.post(aiss_stream)).status_code == 405
        assert (await sim2real.post(aiss, headers={"origin": "http://other"})).status_code == 403
        assert (await sim2real.post(cpgs)).status_code == 200
        assert (await sim2real.get(cpgs_stream)).status_code == 200
        assert (await sim2real.get(cpgs)).status_code == 405
        assert (await sim2real.post(cpgs_stream)).status_code == 405
        assert (await sim2real.post(cpgs, headers={"origin": "http://other"})).status_code == 403
        assert (await sim2real.get("/")).headers["location"] == destination
        assert (await sim2real.get("/sim?spectator=1")).headers["location"] == destination
        for asset in assets:
            assert (await sim2real.get(asset)).status_code == 200
        assert (await sim2real.post(destination)).status_code == 405
        assert (await sim2real.get(native_endpoint)).json() == {"available": True}
        assert (await sim2real.post(native_endpoint, json={})).status_code == 400
        settings = {name: bounds[0] for name, bounds in sim2real_physx_web.DEFAULTS.items()}
        assert (await sim2real.post(native_endpoint, json={**settings, "massKg": True})).status_code == 400
        assert (await sim2real.post(native_endpoint, content=b" " * 4097)).status_code == 413
        assert (await sim2real.post(native_endpoint, json=settings)).json() == solved
        for unrelated in ("/api/stream-config", "/api/sim/state", "/api/iecs/state", "/api/rtg-driver/state",
                          "/api/smartport-agent/state", "/auth/accounts", "/static/smartport-sim.js"):
            assert (await sim2real.get(unrelated)).status_code == 403
        assert (await sim2real.post("/api/smartport-agent/navigate", json={})).status_code == 403

        assert_saved(await save_account(admin, "update", "sim2real", "sim2real", enabled=False), "sim2real")
        assert (await sim2real.get(destination)).headers["location"] == "/login"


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
