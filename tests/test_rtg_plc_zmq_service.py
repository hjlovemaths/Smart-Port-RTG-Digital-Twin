"""Real TCP/ZMQ sockets, paired with the actual Kit adapter update method."""
import builtins
import json
import math
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace

import pytest

zmq = pytest.importorskip("zmq")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services"))
sys.path.insert(0, str(ROOT / "omniverse/scripts"))
from rtg_plc_zmq_service import PlcZmqService
from rtg_plc_scene_driver import PlcSceneDriver, OWNER_FLAG
from test_rtg_plc_protocol import Controller, message


@pytest.fixture
def rig(monkeypatch, request):
    surveyed = getattr(request, 'param', None) == 'waigaoqiao'
    if surveyed:
        usd = pytest.importorskip('pxr.Usd')
        stage = usd.Stage.Open(str(ROOT / 'outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda'))
        from smartport.agent_panel.scene_runtime import SceneRuntime

        guard_runtime = SceneRuntime(ROOT)
        guard_runtime.plc_driver_owner = True
        guard_runtime.survey_control_owner = 'plc'
    else:
        stage = object()
        guard_runtime = SimpleNamespace(_guard_manual=lambda *a: None, close=lambda: None)
    context = zmq.Context()
    service = PlcZmqService({"bind_host": "127.0.0.1", "command_port": 0,
                             "state_port": 0, "scene_port": 0,
                             "motion": {"watchdog_s": .6 if surveyed else .2},
                             "scene_stale_s": .8 if surveyed else .25}, context)
    errors = []
    def run():
        try: service.run()
        except Exception as exc: errors.append(exc)
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    assert service.ready.wait(3)
    assert service.error is None
    publisher, subscriber = context.socket(zmq.PUB), context.socket(zmq.SUB)
    subscriber.setsockopt(zmq.SUBSCRIBE, b"")
    for endpoint in (publisher, subscriber): endpoint.setsockopt(zmq.LINGER, 0)
    publisher.connect(f"tcp://127.0.0.1:{service.command_port}")
    subscriber.connect(f"tcp://127.0.0.1:{service.state_port}")
    monkeypatch.setattr(builtins, OWNER_FLAG, False, raising=False)
    driver = PlcSceneDriver(service.scene_port)
    driver.guard_runtime = guard_runtime
    if not surveyed:
        monkeypatch.setitem(sys.modules, 'rtg_live_control', SimpleNamespace(
            GANTRY_SOFT_LIMITS=(0, 500), TROLLEY_SOFT_LIMITS=(0, 18.06), HOIST_SOFT_LIMITS=(.5, 18)))
        driver.stage = stage
        driver.controller = Controller()
    rig = SimpleNamespace(service=service, publisher=publisher, subscriber=subscriber, driver=driver)
    rig.stage = stage
    rig.last_update = time.monotonic()
    try:
        time.sleep(.15)  # permit subscription propagation, bounded to test setup
        yield rig
    finally:
        driver.close()
        service.stop_event.set()
        thread.join(3)
        publisher.close()
        subscriber.close()
        context.term()
    assert not errors
    assert not thread.is_alive()


def until(rig, predicate, timeout=3, update=True):
    deadline = time.monotonic() + timeout
    seen = []
    while time.monotonic() < deadline:
        if update:
            now = time.monotonic()
            rig.driver.update(rig.stage, now - rig.last_update)
            rig.last_update = now
        while rig.subscriber.poll(0):
            packet = rig.subscriber.recv_json()
            seen.append(packet)
            if predicate(packet): return packet
        time.sleep(.005)
    raise AssertionError(f"No matching response; last packets: {seen[-3:]}")


def connect(rig):
    rig.driver.link.thread.start()
    until(rig, lambda p: p["msg_type"] == 1)


def send(rig, cmd, value, multipart=False):
    payload = message(cmd, value)
    payload["time"] = str(time.time_ns())
    raw = json.dumps(payload).encode()
    rig.publisher.send_multipart([b"RTG_220", raw] if multipart else [raw])
    return until(rig, lambda p: isinstance(p["content"], dict)
                 and p["content"].get("command_time") == payload["time"])


@pytest.mark.parametrize('rig', ['waigaoqiao'], indirect=True)
def test_waigaoqiao_zmq_moves_three_cad_axes_and_keeps_root_clean(rig):
    from pxr import UsdGeom
    from waigaoqiao_rtg06_motion import ROOT as CRANE, SPREADER, TROLLEY

    root = rig.stage.GetRootLayer()
    original = root.ExportToString()

    def translation(path):
        prim = rig.stage.GetPrimAtPath(path)
        return UsdGeom.XformCache().GetLocalToWorldTransform(prim).ExtractTranslation()

    initial_translations = [translation(path) for path in (CRANE, TROLLEY, SPREADER)]
    connect(rig)
    initial = rig.driver.controller.get_positions()
    assert send(rig, 'ctr_sw_set', 1)['content']['accepted']
    assert send(rig, 'vel', [0, .8])['content']['accepted']
    until(rig, lambda p: p['msg_type'] == 1 and p['content']['lifting_pos'] > initial[2] + .04)
    assert send(rig, 'move', [.4, .4, 10, 20, .4, .4])['content']['accepted']
    packet = until(rig, lambda p: p['msg_type'] == 1 and
                   p['content']['smallcar_pos'] > initial[1] + .02 and
                   p['content']['bigcar_elec_distance'] < initial[0] - .02)
    assert packet['digital_twin']['device_id'] == 'RTG_06'
    assert packet['digital_twin']['pose_frame'] == 'waigaoqiao-1c46-m'
    assert (packet['content']['current_field_num'], packet['content']['current_bay_num']) == ('1C', 46)
    assert send(rig, 'ctr_sw_set', 0)['content']['accepted']
    def stopped(packet):
        return packet['msg_type'] == 1 and packet['digital_twin']['stop_reason'] == 'control_off'

    until(rig, stopped)
    assert not rig.driver.engine.armed
    assert all((translation(path) - before).GetLength() > .02
               for path, before in zip((CRANE, TROLLEY, SPREADER), initial_translations))
    assert root.ExportToString() == original


@pytest.mark.parametrize('rig', ['waigaoqiao'], indirect=True)
def test_waigaoqiao_zmq_trims_cad_spreader_and_switches_20_40_foot_heads(rig):
    from pxr import Gf, UsdGeom
    from waigaoqiao_rtg06_motion import BOX, ROPES, SPREADER, survey_axes

    root = rig.stage.GetRootLayer()
    original = root.ExportToString()

    def accepted(cmd, value):
        reply = send(rig, cmd, value)
        assert reply['content'].get('accepted'), reply

    def state(predicate):
        return until(rig, lambda p: p['msg_type'] == 1 and predicate(p), timeout=6)

    def trim(packet):
        return packet['digital_twin']['spreader_trim']

    def heads():
        cache = UsdGeom.XformCache()
        return tuple(cache.GetLocalToWorldTransform(rig.stage.GetPrimAtPath(
            f'{SPREADER}/LockHead_{n}')).ExtractTranslation() for n in range(1, 5))

    def heading_change(before, after):
        a, b = before[-1] - before[0], after[-1] - after[0]
        return math.degrees(math.atan2(Gf.Cross(a, b)[2], Gf.Dot(a, b)))

    rope = UsdGeom.Mesh.Get(rig.stage, ROPES).GetPointsAttr()
    _, (along, _, _) = survey_axes(rig.stage)

    def pitch():
        points = [Gf.Dot(center, along) for center in heads()]
        return max(points) - min(points)

    connect(rig)
    accepted('ctr_sw_set', 1)
    initial_hoist = rig.driver.controller.get_positions()[2]
    accepted('vel', [0, 1])
    state(lambda p: p['content']['lifting_pos'] >= initial_hoist + .36)
    accepted('vel', [0, 0])
    state(lambda p: p['content']['lifting_vel'] == 0)
    accepted('sim_physics', 1)
    neutral = heads()
    neutral_ropes = rope.Get()
    spreader_pitch_40 = pitch()
    assert spreader_pitch_40 == pytest.approx(11.985, abs=.03)

    accepted('tool_action', 11)
    state(lambda p: p['content']['tool_l_rotate'] == 1 and trim(p)['yaw_deg'] > .12)
    left = heads()
    assert heading_change(neutral, left) > .09
    assert (left[-1] - left[0]).GetLength() == pytest.approx((neutral[-1] - neutral[0]).GetLength(), abs=1e-5)
    threshold = (max(p[2] for p in neutral_ropes) + min(p[2] for p in neutral_ropes)) / 2
    rope_motion = [(after - before).GetLength() for before, after in zip(neutral_ropes, rope.Get())]
    assert max(d for p, d in zip(neutral_ropes, rope_motion) if p[2] >= threshold) < 1e-6
    assert max(d for p, d in zip(neutral_ropes, rope_motion) if p[2] < threshold) > .001

    accepted('tool_action', 21)
    state(lambda p: p['content']['tool_r_rotate'] == 1 and trim(p)['yaw_deg'] < -.12)
    assert heading_change(neutral, heads()) < -.09
    accepted('tool_action', 20)
    accepted('tool_move', 21)
    state(lambda p: trim(p)['shift_m'] < -.01)
    shifted = heads()
    assert ((sum(shifted, Gf.Vec3d(0.)) - sum(neutral, Gf.Vec3d(0.))) / 4).GetLength() > .008

    accepted('tool_move', 20)
    accepted('tool_reset', 11)
    accepted('tool_reset', 21)
    state(lambda p: all(trim(p)[key] == 0 for key in (
        'yaw_deg', 'shift_m', 'yaw_velocity_deg_s', 'shift_velocity_mps')))
    assert all((after - before).GetLength() < 1e-5 for before, after in zip(neutral, heads()))

    accepted('tool_size', 1)
    state(lambda p: (p['content']['tool_20f'], p['content']['tool_40f']) == (1, 0))
    assert pitch() == pytest.approx(5.853, abs=.03)
    assert rope.Get() == neutral_ropes
    accepted('tool_sw_set', 1)
    rejected_lock = send(rig, 'lock', 1)
    assert not rejected_lock['content']['accepted']

    controller = rig.driver.controller
    motion = controller.motion
    assert motion.sample_id == '1C46-04-20FT'
    short_box = rig.stage.GetPrimAtPath('/World/Box_1C46_Row04_20ft')
    long_box = rig.stage.GetPrimAtPath(BOX)
    assert short_box

    def world(prim):
        return UsdGeom.XformCache().GetLocalToWorldTransform(prim)

    # Place the spreader precisely over the test box through the same USD
    # controller, then verify locking and carrying over the real ZMQ link.
    gantry, trolley, hoist_offset = motion.handoff_position(motion.box_floor)
    pickup_height = motion.origin[2] + hoist_offset
    controller.set_pose((gantry, trolley, controller.get_positions()[2]))
    controller.set_pose((gantry, trolley, pickup_height))
    accepted('manual_mc', 1)
    before_lift, original_long_box = world(short_box), world(long_box)
    accepted('lock', 1)
    state(lambda p: p['digital_twin']['physics']['carried_container'] == '1C46-04-20FT')
    assert not send(rig, 'tool_size', 2)['content']['accepted']
    accepted('vel', [0, 1])
    state(lambda p: p['content']['lifting_pos'] >= pickup_height + .33)
    accepted('vel', [0, 0])
    state(lambda p: p['content']['lifting_vel'] == 0)
    lifted = world(short_box)
    assert lifted.ExtractTranslation()[2] - before_lift.ExtractTranslation()[2] >= .32
    assert world(long_box) == original_long_box

    accepted('tool_action', 11)
    state(lambda p: trim(p)['yaw_deg'] > .12)
    assert Gf.Cross(lifted.TransformDir(Gf.Vec3d.XAxis()),
                    world(short_box).TransformDir(Gf.Vec3d.XAxis()))[2] > .001
    accepted('tool_reset', 11)
    state(lambda p: trim(p)['yaw_deg'] == trim(p)['yaw_velocity_deg_s'] == 0)
    accepted('vel', [0, -1])
    state(lambda p: p['digital_twin']['physics']['landed'] and
          abs(p['content']['lifting_pos'] - pickup_height) < 1e-7)
    accepted('vel', [0, 0])
    state(lambda p: p['content']['lifting_vel'] == 0)
    accepted('lock', 0)
    released = state(lambda p: p['content']['unlock_state'] == 1)
    release = released['digital_twin']['physics']['last_release']
    assert release == dict(container=str(short_box.GetPath()), supports=['ground'])
    assert (world(short_box).ExtractTranslation() - before_lift.ExtractTranslation()).GetLength() < 1e-7

    accepted('vel', [0, 1])
    state(lambda p: p['content']['lifting_pos'] >= pickup_height + .34)
    accepted('vel', [0, 0])
    state(lambda p: p['content']['lifting_vel'] == 0)
    accepted('tool_size', 2)
    state(lambda p: (p['content']['tool_20f'], p['content']['tool_40f']) == (0, 1))
    assert pitch() == pytest.approx(spreader_pitch_40, abs=1e-5)
    assert not send(rig, 'tool_size', 3)['content']['accepted']
    accepted('sim_physics', 0)
    accepted('ctr_sw_set', 0)
    state(lambda p: p['digital_twin']['stop_reason'] == 'control_off')
    assert root.ExportToString() == original


def test_zmq_spreader_rotation_sideshift_and_return_publish_real_motion(rig):
    connect(rig)
    send(rig, "ctr_sw_set", 1)
    reply = send(rig, "tool_action", 11)
    assert reply["msg_type"] == 2 and reply["content"]["effect"] == "digital_scene"
    until(rig, lambda p: p["msg_type"] == 1 and p["digital_twin"]["spreader_trim"]["yaw_deg"] > .02)
    send(rig, "tool_move", 21)
    packet = until(rig, lambda p: p["msg_type"] == 1 and
                   p["digital_twin"]["spreader_trim"]["shift_m"] < -.002)
    assert packet["content"]["tool_l_rotate"] == 1
    send(rig, "tool_action", 10)
    send(rig, "tool_move", 20)
    send(rig, "tool_reset", 11)
    send(rig, "tool_reset", 21)
    until(rig, lambda p: p["msg_type"] == 1 and
          p["digital_twin"]["spreader_trim"]["yaw_deg"] == 0 and
          p["digital_twin"]["spreader_trim"]["shift_m"] == 0)


def test_no_scene_never_publishes_fabricated_parameters_and_rejects_commands(rig):
    packet = until(rig, lambda p: p["msg_type"] == 3, update=False)
    assert packet["digital_twin"]["scene_connected"] is False
    assert packet["digital_twin"]["scene_state"] == 'no_kit_link'
    packet = send(rig, "vel", [.5, 0])
    assert packet["msg_type"] == 3
    assert not packet["content"]["accepted"]
    assert rig.driver.controller.positions == [100, 5, 10]


def test_real_command_movement_readback_watchdog_and_multipart_stop(rig):
    connect(rig)
    assert send(rig, "ctr_sw_set", 1)["content"]["accepted"]
    assert getattr(builtins, OWNER_FLAG)
    assert send(rig, "vel", [.5, .1])["content"]["accepted"]
    packet = until(rig, lambda p: p["msg_type"] == 1 and p["content"]["little_car_pos"] > 5)
    # PUB samples are asynchronous; compare with actual controller reads,
    # rather than the newer pose at the instant this subscriber consumes it.
    pose = (packet["content"]["bigcar_elec_distance"], packet["content"]["smallcar_pos"],
            packet["content"]["lifting_pos"])
    assert packet["content"]["bigcar_elec_distance"] == packet["content"]["bigcar_engine_distance"]
    assert pose in rig.driver.controller.reads
    assert packet["content"]["little_car_vel"] > 0
    packet = until(rig, lambda p: p["msg_type"] == 1 and
                   p["digital_twin"]["stop_reason"] == "command_timeout")
    assert packet["content"]["little_car_vel"] == 0
    before = list(rig.driver.controller.positions)
    assert send(rig, "ctr_sw_set", 0, multipart=True)["content"]["accepted"]
    assert not getattr(builtins, OWNER_FLAG)
    assert rig.driver.controller.positions == before


def test_bad_command_produces_error_without_killing_parameter_stream(rig):
    connect(rig)
    send(rig, "ctr_sw_set", 1)
    packet = send(rig, "beam_tilt_action", 1)
    assert packet["msg_type"] == 3 and "unsupported" in packet["content"]["exp_desc"]
    assert until(rig, lambda p: p["msg_type"] == 1)["content"]["big_car_pos"] == 100
    rig.publisher.send(b"not JSON")
    until(rig, lambda p: p["msg_type"] == 3)
    assert send(rig, "ctr_sw_set", 0)["content"]["accepted"]


def test_rcms_bigcarvel_direction_feedback_stop_and_control_guard_over_real_zmq(rig):
    connect(rig)
    denied = send(rig, "bigcarvel", [2, 2, 2])
    assert not denied["content"]["accepted"] and "control is off" in denied["content"]["exp_desc"]
    send(rig, "ctr_sw_set", 1)
    assert send(rig, "bigcarvel", [2, 2, 2])["content"]["accepted"]
    packet = until(rig, lambda p: p["msg_type"] == 1 and p["content"]["bigcar_elec_distance"] < 100)
    assert packet["content"]["bigcar1_vel_fb"] == pytest.approx(2, abs=.01)
    assert packet["content"]["bigcar_left_state"] == 1
    assert send(rig, "bigcarstop", None)["content"]["accepted"]
    until(rig, lambda p: p["msg_type"] == 1 and p["content"]["bigcar1_vel_fb"] == 0)
    stopped = tuple(rig.driver.controller.positions)
    assert send(rig, "heartbeat", 1)["content"]["accepted"]
    assert tuple(rig.driver.controller.positions) == stopped


def test_latest_combined_move_and_estop_reconnect_require_explicit_reset(rig):
    connect(rig)
    send(rig, "ctr_sw_set", 1)
    reply = send(rig, "move", [.5, .25, 10.0, 20.0, .4, .4])
    assert reply["content"]["accepted"]
    packet = until(rig, lambda p: p["msg_type"] == 1 and p["content"]["smallcar_pos"] > 5)
    assert packet["content"]["bigcar_elec_distance"] < 100
    assert packet["content"]["lifting_pos"] > 10
    assert send(rig, "estop", None)["content"]["accepted"]
    old_epoch = rig.driver.link.epoch
    rig.driver.link.reset_event.set()
    packet = until(rig, lambda p: p["msg_type"] == 1 and rig.driver.link.epoch > old_epoch)
    assert packet["content"]["estop_state"] == 0
    denied = send(rig, "ctr_sw_set", 1)
    assert denied["content"]["accepted"] is False
    assert "emergency stop" in denied["content"]["exp_desc"]
    assert send(rig, "reset_one_key", None)["content"]["accepted"]
    assert not rig.driver.engine.armed
    assert send(rig, "ctr_sw_set", 1)["content"]["accepted"]


def test_stalled_scene_rejects_commands_instead_of_replaying_them(rig):
    connect(rig)
    until(rig, lambda p: p["msg_type"] == 3 and not p.get("digital_twin", {}).get("scene_connected", True),
          update=False)
    payload = message("ctr_sw_set", 1)
    rig.publisher.send_json(payload)
    packet = until(rig, lambda p: p["msg_type"] == 3 and p["content"].get("cmd") == "ctr_sw_set", update=False)
    assert not packet["content"]["accepted"]
    for _ in range(20):
        rig.driver.update(rig.driver.stage, .01)
        time.sleep(.005)
    assert not rig.driver.engine.armed


def test_expired_scene_command_and_new_connection_cannot_resume_motion(rig):
    connect(rig)
    rig.driver.link.incoming.put((rig.driver.link.epoch, {"type": "command", "id": 999,
        "expires_ms": 0, "message": message("ctr_sw_set", 1)}))
    packet = until(rig, lambda p: p["msg_type"] == 3 and p["content"].get("request_id") == 999)
    assert "expired" in packet["content"]["exp_desc"]
    send(rig, "ctr_sw_set", 1)
    send(rig, "vel", [1, 0])
    rig.driver.link.reset_event.set()
    old_epoch = rig.driver.link.epoch
    until(rig, lambda p: p["msg_type"] == 1 and rig.driver.link.epoch > old_epoch)
    assert not rig.driver.engine.armed
    assert not getattr(builtins, OWNER_FLAG)


@pytest.mark.parametrize("config", [{"command_port": 5515, "state_port": 5515},
    {"command_port": True}, {"publish_hz": float("nan")}, {"scene_stale_s": 0},
    {"motion": {"watchdog_s": 0}}])
def test_invalid_service_configuration_fails_before_binding(config):
    with pytest.raises(ValueError): PlcZmqService(config)
