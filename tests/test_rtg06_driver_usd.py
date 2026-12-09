"""Exercise the RTG06 CAD driver's real USD axes without launching Kit."""

import builtins
import math
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / 'omniverse/scripts'))

from role_viewport import private_stage
from rtg06_driver_runtime import (
    CAMERA, ROOT, VIEWS, RTG06Driver, active_rtg06_driver, execute_rtg06_driver, survey_rtg06_status,
)
from rtg_driver_runtime import execute_rtg_driver
from rtg_live_control import GANTRY_PATH, HOIST_PATH, ROPE_SYSTEM_PATH, TROLLEY_PATH
from rtg_transfer_motion import PRIMARY_ROOT
from waigaoqiao_rtg06_motion import BOX as SURVEY_BOX, ROPES as SURVEY_ROPES, SPREADER as SURVEY_SPREADER


class PrivateView:
    def __init__(self, stage):
        self.stage = private_stage(stage)
        self.camera_path = ''
        self.streaming = True
        self.closed = False

    def tick(self):
        pass

    def ready(self):
        return self.streaming and not self.closed

    def close(self):
        self.closed = True


class RTG06DriverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = Usd.Stage.Open(str(PROJECT / 'omniverse/scenes/smart_port.usda'))

    def setUp(self):
        self.stage = Usd.Stage.Open(self.base.GetRootLayer(), Sdf.Layer.CreateAnonymous())
        self.session = {'expires': time.time() + 300}
        self.now = 0.
        self.view = PrivateView(self.stage)
        self.addCleanup(self.finish)

    def open_driver(self):
        self.driver = RTG06Driver(self.stage, 'itk06', self.session, lambda: self.now, self.view)
        return self.driver

    def finish(self):
        driver = active_rtg06_driver()
        if driver:
            driver.close()

    def step(self, **payload):
        self.now += .1
        self.driver.command('itk06', payload)
        self.driver.tick(.1)
        return self.driver.state()

    def camera_matrix(self):
        return UsdGeom.XformCache().GetLocalToWorldTransform(self.view.stage.GetPrimAtPath(CAMERA))

    def test_native_cad_assembly_scale_and_reference_pose(self):
        cache = UsdGeom.XformCache()
        controllers = (GANTRY_PATH, TROLLEY_PATH, HOIST_PATH,
                       HOIST_PATH + '/ANIM_CTRL_SPREADER_TELESCOPE_FRONT',
                       HOIST_PATH + '/ANIM_CTRL_SPREADER_TELESCOPE_REAR')
        transforms = []
        for control in controllers:
            part = self.stage.GetPrimAtPath(control.replace(PRIMARY_ROOT, ROOT) + '/CadModel')
            self.assertTrue(part)
            matrix = cache.GetLocalToWorldTransform(part)
            transforms.append(matrix)
            for axis in (Gf.Vec3d.XAxis(), Gf.Vec3d.YAxis(), Gf.Vec3d.ZAxis()):
                self.assertAlmostEqual(matrix.TransformDir(axis).GetLength(), .001, places=10)
        # Moving control groups must reconstruct the single SolidWorks
        # assembly at rest, including the CAD spacing of both telescope ends.
        for matrix in transforms[1:]:
            self.assertTrue(Gf.IsClose(matrix, transforms[0], 1e-9))

    def test_cad_tire_and_rim_keep_their_rtg05_finishes_through_instancing(self):
        gantry = GANTRY_PATH.replace(PRIMARY_ROOT, ROOT) + '/CadModel'
        bogie = next(p for p in self.stage.GetPrimAtPath(gantry).GetChildren()
                     if p.GetDisplayName() == '大车行走01-1')
        mesh = UsdGeom.Mesh(bogie.GetChild('Mesh'))
        api = UsdShade.MaterialBindingAPI(mesh)
        reference = Usd.Stage.Open(str(PROJECT / 'omniverse/assets/rtg/RTG_Model.usdc'))
        roles, faces = set(), []
        for subset in api.GetMaterialBindSubsets():
            mat = UsdShade.MaterialBindingAPI(subset).ComputeBoundMaterial()[0]
            role = mat.GetPrim().GetAttribute('smartPort:rtg05Material').Get()
            roles.add(role)
            expected = UsdShade.Material(reference.GetPrimAtPath('/World/_materials/' + role)).ComputeSurfaceSource()[0]
            actual = mat.ComputeSurfaceSource()[0]
            for key in ('diffuseColor', 'roughness', 'metallic'):
                self.assertEqual(actual.GetInput(key).Get(), expected.GetInput(key).Get())
            texture = UsdShade.Shader(actual.GetInput('normal').GetConnectedSource()[0])
            self.assertTrue(Path(texture.GetInput('file').Get().resolvedPath).is_file())
            faces.extend(subset.GetIndicesAttr().Get())
        self.assertTrue({'RTG_matte_black_tires', 'RTG_wheel_rim_yellow', 'RTG_deep_cobalt_blue_steel'} <= roles)
        self.assertEqual(sorted(faces), list(range(len(mesh.GetFaceVertexCountsAttr().Get()))))
        uvs = UsdGeom.PrimvarsAPI(mesh).GetPrimvar('rtgFinishUV')
        self.assertEqual(uvs.GetInterpolation(), UsdGeom.Tokens.faceVarying)
        self.assertEqual(len(uvs.Get()), len(mesh.GetFaceVertexIndicesAttr().Get()))

    def test_closed_cad_slides_reach_both_crossheads_at_full_stroke(self):
        motion = self.open_driver().motion
        hoist = self.stage.GetPrimAtPath(motion.hoist_path)
        members = [p for p in Usd.PrimRange(hoist) if p.GetAttribute('smartPort:slideRole').Get()]
        self.assertEqual(len(members), 8)
        def origins():
            cache = UsdGeom.XformCache()
            return [cache.GetLocalToWorldTransform(p).ExtractTranslation() for p in members]
        rest = origins()
        self.assertEqual(motion.current_size_ft, 20)
        for size in (40, 20):
            motion.target_size_ft = size
            for _ in range(10):
                motion.tick_spreader(.511)
                fraction = abs(motion.current_size_ft - 20) / 20
                for prim, point, initial in zip(members, origins(), rest):
                    sign = prim.GetAttribute('smartPort:slideSourceSide').Get()
                    self.assertTrue(Gf.IsClose(point-initial, Gf.Vec3d(0, sign*3.066*fraction, 0), 1e-7))
            self.assertAlmostEqual(motion.current_size_ft, size)
            self.assertTrue(motion.spreader_ready)

    def test_trolley_roof_and_walkways_keep_their_matte_finishes(self):
        trolley = self.stage.GetPrimAtPath(TROLLEY_PATH.replace(PRIMARY_ROOT, ROOT) + '/CadModel')
        frame = next(part for part in trolley.GetChildren() if part.GetDisplayName() == '小车架-1')
        finishes = {}
        for subset in UsdShade.MaterialBindingAPI(frame.GetChild('Mesh_13')).GetMaterialBindSubsets():
            mat = UsdShade.MaterialBindingAPI(subset).ComputeBoundMaterial()[0]
            finishes[mat.GetPrim().GetAttribute('smartPort:rtg05Material').Get()] = mat.ComputeSurfaceSource()[0]
        roof = finishes['RTG_light_gray_upper_panels']
        walkway = finishes['RTG_galvanized_steel']
        for sheet in (roof, walkway):
            self.assertGreaterEqual(sheet.GetInput('roughness').Get(), .7)
            self.assertLess(max(sheet.GetInput('diffuseColor').Get()), .30)
        self.assertGreater(walkway.GetInput('metallic').Get(), roof.GetInput('metallic').Get())
        self.assertGreater(min(roof.GetInput('diffuseColor').Get()), min(walkway.GetInput('diffuseColor').Get()))

    def test_three_axes_and_ropes_move_only_rtg06_then_restore(self):
        session = self.stage.GetSessionLayer()
        with Usd.EditContext(self.stage, session):
            self.stage.OverridePrim('/World/ExistingSessionEdit').SetDocumentation('keep')
        original_session = session.ExportToString()
        primary = self.stage.GetPrimAtPath(HOIST_PATH)
        rtg06_path = HOIST_PATH.replace(PRIMARY_ROOT, ROOT)
        primary_before = UsdGeom.XformCache().GetLocalToWorldTransform(primary)
        cad = self.stage.GetPrimAtPath(rtg06_path + '/CadModel')
        cad_before = UsdGeom.XformCache().GetLocalToWorldTransform(cad)
        rope = UsdGeom.BasisCurves.Get(self.stage, ROPE_SYSTEM_PATH.replace(PRIMARY_ROOT, ROOT))
        original_ropes = list(rope.GetPointsAttr().Get())
        driver = self.open_driver()
        initial = driver.state()

        state = self.step(gantry=1, trolley=1, hoist=1)

        self.assertAlmostEqual(state['gantry_m'] - initial['gantry_m'], .1, places=5)
        self.assertAlmostEqual(state['trolley_m'] - initial['trolley_m'], .12, places=5)
        self.assertAlmostEqual(state['hoist_m'] - initial['hoist_m'], .08, places=5)
        self.assertEqual(state['vehicle_id'], 'RTG_06')
        self.assertTrue(state['simulation_only'])
        self.assertEqual(UsdGeom.XformCache().GetLocalToWorldTransform(primary), primary_before)
        self.assertNotEqual(UsdGeom.XformCache().GetLocalToWorldTransform(cad), cad_before)
        animated_ropes = list(rope.GetPointsAttr().Get())
        for index in range(0, len(animated_ropes), 2):
            self.assertEqual(animated_ropes[index], original_ropes[index])
            self.assertAlmostEqual(animated_ropes[index + 1][2] - original_ropes[index + 1][2], .08, places=5)

        driver.close()

        self.assertEqual(session.ExportToString(), original_session)
        self.assertEqual(UsdGeom.XformCache().GetLocalToWorldTransform(cad), cad_before)
        self.assertEqual(list(rope.GetPointsAttr().Get()), original_ropes)
        self.assertTrue(self.view.closed)

    def test_camera_is_private_and_follows_cad_trolley_independent_of_hoist(self):
        self.open_driver()
        matrix = self.camera_matrix()
        eye = matrix.ExtractTranslation()
        self.assertEqual(matrix.TransformDir(Gf.Vec3d(0., 0., -1.)), Gf.Vec3d(0., 0., -1.))
        self.assertFalse(self.stage.GetPrimAtPath(CAMERA))
        trolley = self.stage.GetPrimAtPath(TROLLEY_PATH.replace(PRIMARY_ROOT, ROOT) + '/CadModel')
        bound = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default', 'render']).ComputeWorldBound(trolley)
        self.assertAlmostEqual(eye[2], bound.ComputeAlignedRange().GetMin()[2] - .2)
        self.step(hoist=1)
        self.assertEqual(self.camera_matrix(), matrix)
        self.step(trolley=1, gantry=-1)
        shift = self.camera_matrix().ExtractTranslation() - eye
        self.assertAlmostEqual(shift[0], .12, places=5)
        self.assertAlmostEqual(shift[1], -.1, places=5)
        self.assertAlmostEqual(shift[2], 0., places=5)

        for view in VIEWS:
            for fov in (10, 90):
                state = self.step(view=view, fov=fov)
                self.assertEqual(state['view'], view)
                self.assertEqual(state['fov'], fov)
                focal = self.driver.camera.GetFocalLengthAttr().Get()
                self.assertAlmostEqual(math.degrees(2 * math.atan(36 / (2 * focal))), fov, places=4)

    def test_brake_input_watchdog_signal_and_lease_timeout(self):
        driver = self.open_driver()
        first = self.step(gantry=1, seq=3)
        self.step(gantry=-1, brake=True, seq=4)
        self.step(gantry=1, seq=3)
        self.assertEqual(driver.state()['gantry_m'], first['gantry_m'])
        self.assertEqual(driver.state()['input_seq'], 4)

        moved = self.step(gantry=1)
        self.now += .36
        driver.tick(.1)
        self.assertEqual(driver.state()['gantry_m'], moved['gantry_m'])
        self.view.streaming = False
        self.step(gantry=1)
        self.assertEqual(driver.state()['gantry_m'], moved['gantry_m'])

        self.now += 10.1
        driver.tick(.1)
        self.assertTrue(driver.closed)
        self.assertIsNone(active_rtg06_driver(self.stage))

    def test_input_validation_and_hoist_limit(self):
        driver = self.open_driver()
        for payload in ({'seq': -1}, {'fov': 9}, {'fov': 91}, {'gantry': True}, {'hoist': math.nan},
                        {'trolley': 10 ** 400}, {'view': 'admin'}, {'brake': 0}, {'lock': True}):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                driver.command('itk06', payload)
        for _ in range(28):
            state = self.step(hoist=1.)
        self.assertAlmostEqual(state['hoist_m'], driver.limits[2][1], places=5)
        self.assertIn('起升', state['notice'])

    def test_dispatch_guard_only_conflicts_with_the_same_rtg_or_live_iecs(self):
        def order(yard, status='active'):
            return {'status': status, 'target': {'yard': yard, 'equipment': f'RTG_{yard:02d}'}}

        runtime = SimpleNamespace(stage=self.stage, closed=False, external=None, port_rtgs={},
                                  engine=SimpleNamespace(orders={'a': order(5), 'b': order(6, 'completed')}))
        with patch.object(builtins, '_iecs_runtime', runtime, create=True):
            self.open_driver().close()
            runtime.engine.orders['b'] = order(6)
            with self.assertRaisesRegex(ValueError, 'IECS 调度正在使用 RTG06'):
                self.open_driver()
            runtime.engine.orders['b'] = order(6, 'completed')
            runtime.port_rtgs[6] = object()
            with self.assertRaisesRegex(ValueError, 'IECS 调度正在使用 RTG06'):
                self.open_driver()
            runtime.port_rtgs.clear()
            runtime.external = object()
            with self.assertRaisesRegex(ValueError, '真实 IECS 已接入'):
                self.open_driver()

    def test_api_lease_owner_and_release(self):
        def request(action, owner='itk06', payload=None):
            return execute_rtg06_driver(None, self.stage, action, owner, self.session, payload or {})

        with patch('role_viewport.DriverViewport', return_value=self.view):
            self.assertEqual(request('state'), {'status': 'idle'})
            self.assertEqual(request('acquire')['vehicle_id'], 'RTG_06')
            for action in ('acquire', 'state', 'input', 'release'):
                with self.subTest(action=action), self.assertRaisesRegex(ValueError, '另一驾驶页面'):
                    request(action, 'second-page')
            self.assertEqual(request('input', payload={'seq': 2, 'gantry': .5})['input_seq'], 2)
            self.assertEqual(request('release'), {'status': 'released'})
            self.assertEqual(request('state'), {'status': 'idle'})
            self.assertTrue(self.view.closed)


class SurveyRTG06DriverTests(unittest.TestCase):
    def test_measured_yard_travel_carries_to_a_distant_free_bay_and_avoids_stock(self):
        from waigaoqiao_rtg06_motion import ALIGN_Z, rig_status

        stage = Usd.Stage.Open(str(PROJECT / 'outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda'))
        driver = RTG06Driver(stage, 'operator', {'expires': time.time() + 300}, view=PrivateView(stage))
        self.addCleanup(driver.close)
        motion = driver.motion
        self.assertEqual(rig_status(stage)['limits_m']['gantry'], (-2.5, 2.5))
        left, right = driver.state()['limits_m']['gantry']
        self.assertAlmostEqual(left, -144.285, places=3)
        self.assertAlmostEqual(right, 144.285, places=3)
        travel = motion.yard_travel
        stock = next((x, y, top) for x, y, top, _, _ in travel.obstacles
                     if 25. < x < 80. and abs(y) < 3.)

        def lock(value):
            driver.command('operator', {'lock': value})
            for _ in range(5):
                driver.tick(.1)
            self.assertEqual(driver.state()['locked'], value)

        pick = motion.handoff_position(motion.box_floor)
        motion.move(pick)
        lock(True)
        motion.move((*pick[:2], .6))
        self.assertIn('堆箱', motion.move((*stock[:2], .6)))
        self.assertEqual(motion.position[:2], pick[:2])
        ceiling = motion.limits[2][1]
        motion.move((*pick[:2], ceiling))
        far = max(travel.slots.values(), key=lambda floor: abs(motion.handoff_position(floor)[0]))
        destination = motion.handoff_position(far)
        self.assertGreater(abs(destination[0]), 100.)
        motion.move((*destination[:2], ceiling))
        self.assertEqual(motion.position[:2], destination[:2])
        with self.assertRaises(ValueError):
            motion.set_lock(False)
        motion.move(destination)
        lock(False)
        floor = UsdGeom.XformCache().GetLocalToWorldTransform(stage.GetPrimAtPath(SURVEY_BOX)).ExtractTranslation()
        self.assertLess((floor - far).GetLength(), ALIGN_Z)

        motion.move((*destination[:2], ceiling))
        motion.move((*stock[:2], ceiling))
        self.assertIn('堆箱', motion.move((*stock[:2], motion.limits[2][0])))
        self.assertGreaterEqual(motion.position[2] - travel.spreader_size[2], stock[2])
        motion.move((*stock[:2], ceiling))
        for bound in (left, right):
            motion.move((bound, 0., ceiling))
            self.assertEqual(motion.position[0], bound)
        with self.assertRaisesRegex(ValueError, '允许行程'):
            motion.move((right + .01, 0., ceiling))

    def test_manual_descent_from_reported_offset_centers_before_inserting(self):
        stage = Usd.Stage.Open(str(PROJECT / 'outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda'))
        driver = RTG06Driver(stage, 'operator', {'expires': time.time()+300}, view=PrivateView(stage))
        self.addCleanup(driver.close)
        motion = driver.motion
        pickup = motion.handoff_position(motion.box_floor)
        roof = pickup[2] + .09

        def input_tick(**axes):
            driver.command('operator', axes)
            driver.tick(.05)

        # Outside the guide radius the operator must correct the horizontal offset.
        motion.move((-.20, .25, roof))
        input_tick(hoist=-1)
        self.assertIn('W 20 厘米', driver.state()['notice'])
        self.assertIn('A 25 厘米', driver.state()['notice'])
        self.assertAlmostEqual(motion.position[2], roof)

        motion.move((-.02, -.11, roof))
        input_tick(hoist=-1)
        self.assertIn('保持 E', driver.state()['notice'])
        partial = motion.position
        self.assertLess(partial[1], -.09)
        self.assertAlmostEqual(partial[2], roof)
        input_tick()
        self.assertEqual(motion.position, partial)
        for _ in range(24):
            input_tick(hoist=-1)
            if motion.position[2] < roof-1e-6:
                self.assertLess(math.hypot(*motion.position[:2]), .0015)
        self.assertAlmostEqual(motion.position[2], pickup[2])
        self.assertIn('已插入', driver.state()['notice'])
        input_tick(lock=True)
        for _ in range(10):
            input_tick()
        self.assertTrue(driver.state()['locked'])

    def test_four_heads_enter_openings_before_flipping_and_clear_before_travel(self):
        stage = Usd.Stage.Open(str(PROJECT / 'outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda'))
        driver = RTG06Driver(stage, 'operator', {'expires': time.time()+300}, view=PrivateView(stage))
        self.addCleanup(driver.close)
        motion = driver.motion
        fittings = stage.GetPrimAtPath(SURVEY_BOX+'/UpperFittings/TopCornerCastings')
        openings = fittings.GetAttribute('smartPort:openingCenters').Get()
        pick = motion.handoff_position(motion.box_base)
        motion.move((.04, 0, pick[2]))
        with self.assertRaises(ValueError):
            motion.set_lock(True)
        motion.move((.02, 0, motion.position[2]))
        motion.move((.02, 0, pick[2]))
        seated = motion.position
        def corners():
            cache = UsdGeom.XformCache()
            box_inverse = cache.GetLocalToWorldTransform(fittings).GetInverse()
            for n, opening in enumerate(openings):
                mesh = UsdGeom.Mesh.Get(stage, SURVEY_SPREADER+f'/LockHead_{n+1}')
                xf = cache.GetLocalToWorldTransform(mesh.GetPrim()) * box_inverse
                yield [xf.Transform(Gf.Vec3d(p))-opening for p in mesh.GetPointsAttr().Get()]
        for points in corners():
            self.assertAlmostEqual(min(p[2] for p in points), -.09, places=5)
            for x,y,z in points:
                self.assertLess(math.hypot(x, max(0., abs(y)-.03025)), .03175-.0015)
        motion.set_lock(True)
        first_head = next(corners())
        tip_index = min(range(len(first_head)), key=lambda i: first_head[i][2])
        motion.advance_lock(.225)
        self.assertFalse(motion.locked)
        self.assertEqual(motion.state()['lock_transition'], 'closing')
        motion.move((.02, 0, pick[2]+.2))
        self.assertEqual(motion.position, seated)
        motion.advance_lock(.225)
        for points in corners():
            self.assertGreater(max(abs(p[0]) for p in points), .03175)
            self.assertLess(max(p[2] for p in points), -.012)
        self.assertGreater(next(corners())[tip_index][2], first_head[tip_index][2])
        self.assertTrue(motion.locked)
        motion.set_lock(False)
        motion.advance_lock(.45)
        for points in corners():
            self.assertAlmostEqual(min(p[2] for p in points), -.09, places=5)
        motion.move((.02, 0, pick[2]))
        self.assertEqual(motion.position, seated)

    def test_both_browser_roles_share_kit_ownership_and_keep_their_stream_ports(self):
        stage = Usd.Stage.Open(str(PROJECT / 'outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda'))
        session = {'expires': time.time() + 300}
        view = PrivateView(stage)
        with patch('role_viewport.DriverViewport', return_value=view) as viewport:
            try:
                state = execute_rtg_driver(None, stage, 'acquire', 'rtg-page', session, {})
                self.assertTrue(state['cargo_control'])
                self.assertEqual(viewport.call_args.args[-2:], (49060, 48008))
                with self.assertRaises(ValueError):
                    execute_rtg06_driver(None, stage, 'acquire', 'rtg06-page', session, {})
                self.assertEqual(execute_rtg_driver(None, stage, 'release', 'rtg-page', session, {}),
                                 {'status': 'released'})
            finally:
                driver = active_rtg06_driver(stage)
                if driver:
                    driver.close()
        self.assertTrue(view.closed)

    def test_kit_browser_driver_transfers_box_and_restores_only_its_session_edits(self):
        stage = Usd.Stage.Open(str(PROJECT / 'outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda'))
        session = stage.GetSessionLayer()
        with Usd.EditContext(stage, session):
            stage.OverridePrim('/World/ExistingSessionEdit').SetDocumentation('keep')
        before_session = session.ExportToString()
        view = PrivateView(stage)
        box = stage.GetPrimAtPath(SURVEY_BOX)
        spreader = stage.GetPrimAtPath(SURVEY_SPREADER)
        rope = UsdGeom.Mesh.Get(stage, SURVEY_ROPES)
        before_rope = rope.GetPointsAttr().Get()
        before_box = UsdGeom.XformCache().GetLocalToWorldTransform(box).ExtractTranslation()
        before = survey_rtg06_status(stage)
        self.assertFalse(before['driving'])

        driver = RTG06Driver(stage, 'itk06', {'expires': time.time() + 300}, view=view)
        self.addCleanup(driver.close)
        self.assertTrue(survey_rtg06_status(stage)['driving'])
        self.assertTrue(driver.state()['cargo_control'])
        self.assertNotEqual(view.stage.GetPrimAtPath(CAMERA), stage.GetPrimAtPath(CAMERA))
        with self.assertRaises(ValueError):
            driver.command('itk06', {'lock': True})
        for _ in range(6):
            driver.command('itk06', {'hoist': -1.})
            driver.tick(.1)
        self.assertEqual(driver.command('itk06', {'lock': True})['lock_transition'], 'closing')
        for _ in range(5):
            driver.tick(.1)
        self.assertTrue(driver.state()['locked'])
        for _ in range(10):
            driver.command('itk06', {'hoist': 1.})
            driver.tick(.1)
        with self.assertRaises(ValueError):
            driver.command('itk06', {'lock': False})
        self.assertTrue(box.GetAttribute('waigaoqiao:departedSlot').Get())
        cache = UsdGeom.XformCache()
        box_delta = cache.GetLocalToWorldTransform(box).ExtractTranslation() - before_box
        self.assertTrue(Gf.IsClose(box_delta, Gf.Vec3d(0, 0, .8), 1e-7))
        self.assertAlmostEqual(cache.GetLocalToWorldTransform(spreader).ExtractTranslation()[2],
                               before['limits_m']['hoist'][0] + .8, places=5)
        self.assertNotEqual(rope.GetPointsAttr().Get(), before_rope)

        # Move to the adjacent surveyed row and land before release.
        motion = driver.motion
        gantry, trolley, hoist = motion.handoff_position(motion.yard_supports[1])
        self.assertEqual(motion.move((gantry, trolley, motion.position[2])), '')
        motion.move((gantry, trolley, hoist))
        self.assertEqual(driver.command('itk06', {'lock': False})['lock_transition'], 'opening')
        for _ in range(5):
            driver.tick(.1)
        self.assertFalse(driver.state()['locked'])
        driver.close()
        self.assertEqual(session.ExportToString(), before_session)
        self.assertEqual(rope.GetPointsAttr().Get(), before_rope)
        self.assertEqual(UsdGeom.XformCache().GetLocalToWorldTransform(box).ExtractTranslation(), before_box)
