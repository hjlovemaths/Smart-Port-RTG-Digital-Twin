"""Frame-level regression checks for the 76-device protocol workbench."""
from pathlib import Path
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / name) for name in ('services', 'omniverse/scripts', 'blender',
                                             'omniverse/extensions/smartport.agent_panel')]


def test_trucks_share_one_usd_notice_and_commit_before_a_crane_contact_check():
    Usd = pytest.importorskip('pxr.Usd')
    from pxr import Gf, Tf, UsdGeom
    from waigaoqiao_iecs_edge_jobs import EdgeJobScene
    from waigaoqiao_iecs_vehicles import SurveyFleet

    stage = Usd.Stage.Open(str(ROOT / 'omniverse/scenes/waisi.usda'))
    scene = EdgeJobScene(stage)
    notices = []
    listener = Tf.Notice.Register(Usd.Notice.ObjectsChanged,
                                  lambda event, sender: notices.append(list(event.GetChangedInfoOnlyPaths())), stage)
    try:
        scene.trucks = SurveyFleet(stage, scene.layer, hide_original=False)
        scene.trucks.begin_batch()
        rows = []
        for i in range(1, 31):
            key = f'AIV{i:02}'
            scene.trucks.spawn(key, (0., 5. * i, 1.), 0., instance_body=True)
            rows.append(dict(id=key, role='AIV', online=True, status='running', operation='approach',
                             runId='batch', commandId=key, progress=.5))
        scene.trucks.publish_batch()
        scene.truck_pose = lambda row, fraction: (Gf.Vec3d(100. * fraction, 5. * int(row['id'][-2:]), 1.), 0.)
        notices.clear()
        assert scene.apply_jobs({'devices': rows}) == 30
        assert len(notices) == 1 and len(notices[0]) == 30
        assert scene.apply_jobs({'devices': rows}) == 0
        assert len(notices) == 1

        def deck_x(key):
            pose = UsdGeom.XformCache().GetLocalToWorldTransform(scene.trucks.vehicles[key]['prim'])
            return pose.Transform(scene.trucks.deck_local)[0]

        contact = []
        scene.yard_handoffs.commands['pick'] = True

        def check_contact(row):
            contact.append((deck_x('AIV01'), deck_x('AIV02')))
            return 0

        scene.yard_handoffs.advance = check_contact
        crane = dict(id='RTG01', role='RTG', online=True, status='running',
                     operation='pick', commandId='pick', progress=0.)
        mixed = [dict(rows[0], progress=1.), crane, dict(rows[1], progress=1.)]
        assert scene.apply_jobs({'devices': mixed}) == 2
        assert len(contact) == 1 and contact[0] == pytest.approx((100., 50.))
        assert deck_x('AIV02') == pytest.approx(100.)
    finally:
        listener.Revoke()
        scene.close()


def test_admission_shares_current_envelopes_and_sees_moved_blockers_next_frame(monkeypatch):
    pytest.importorskip('pxr.Usd')
    from waigaoqiao_iecs_batch import RouteLeg
    import waigaoqiao_iecs_edge_traffic as traffic

    poses, commands = {}, {}
    for i in range(30):
        route = RouteLeg([(x, i * 6., 0., 0.) for x in range(0, 101, 2)])
        key = f'AIV{i+1:02}'
        poses[key] = route.samples[0]
        commands[key] = traffic.RoadCommand(('AIV', key), route, .5, route.travel_time)
    poses['first'] = poses['second'] = (100., 0., 0., 1.57)
    controller = traffic.EdgeRoadTraffic(reserve_legs=True)
    envelope = traffic.truck_envelope
    sampled = []

    def observe(pose):
        sampled.append(pose)
        return envelope(pose)

    monkeypatch.setattr(traffic, 'truck_envelope', observe)
    progress = controller.step(commands, poses, .05)
    assert 'first' in progress['AIV01'].waiting and not progress['AIV01'].admitted
    assert sampled.count(poses['first']) == 2
    poses['first'] = (180., 0., 0., 0.)
    assert 'second' in controller.step(commands, poses, .05)['AIV01'].waiting
    poses['second'] = (210., 0., 0., 0.)
    assert controller.step(commands, poses, .05)['AIV01'].admitted


def test_quay_lock_transforms_only_change_while_the_spreader_turns():
    Usd = pytest.importorskip('pxr.Usd')
    from types import SimpleNamespace
    from pxr import Gf, UsdGeom
    from waigaoqiao_iecs_edge_quay_jobs import EdgeQuayJobs

    stage = Usd.Stage.CreateInMemory()
    cargo = UsdGeom.Xform.Define(stage, '/Cargo')
    op = cargo.AddTransformOp()
    axes, angles = [], []
    spreader = SimpleNamespace(apply=lambda angle, feet: angles.append(angle),
                               roof_points=lambda: (Gf.Vec3d(*axes[-1]),))
    crane = SimpleNamespace(set_axes=lambda *pose: axes.append(pose), spreader=spreader)
    jobs = EdgeQuayJobs(SimpleNamespace(stage=stage, cranes={'STS01': (crane, None)}))
    jobs.cargo_layer = stage.GetRootLayer()
    jobs.plans['pick'] = dict(stops=[i / 10. for i in range(11)], poses=[(0., 0., float(i)) for i in range(11)],
                              source=Gf.Vec3d(0.), target=Gf.Vec3d(0.), stock=None, loading=False, yaw=0.)
    # Use the fully locked span and the beginning of release, staying between
    # the two contact checks exercised by the full surveyed handoff tests.
    jobs.active['pick'] = .4, cargo, op
    for progress in (.45, .5, .7, .8, .85):
        assert jobs.apply(dict(id='STS01', commandId='pick', requested_progress=progress)) == (progress, 1)
        assert op.Get().ExtractTranslation()[2] == pytest.approx(progress * 10. - 2.591)
    assert angles == pytest.approx([90., 45.])
