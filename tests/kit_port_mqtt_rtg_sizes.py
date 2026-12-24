"""Offline size and corner alignment checks on both production RTG gauges."""
from pxr import Gf, Usd, UsdGeom, UsdShade

from kit_port_mqtt_rtg_motion import ROOT, Survey, check_tool, head_poses, mount


def openings(stage, feet):
    """Measure the positive corner's actual top slot in the stock mesh."""
    template = 20 if feet == 20 else 40
    mesh = UsdGeom.Mesh.Get(stage, f'/World/PortPopulation/Models/C{template}_weathered_blue')
    _, end, roof = mesh.GetExtentAttr().Get()[1]
    slot = Gf.Range3d()
    for p in mesh.GetPointsAttr().Get():
        if abs(p[2] - roof) < .0001 and 1.06 < p[0] < 1.2 and end-.176 < p[1] < end-.01:
            slot.UnionWith(Gf.Vec3d(p))
    assert Gf.IsClose(slot.GetSize(), Gf.Vec3d(.0635, .124, 0), 1e-5)
    x, y, _ = slot.GetMidpoint()
    if feet == 45:
        y *= 13.716 / 12.192
    assert abs(2*y - {20: 5.853, 40: 11.985, 45: 13.483125}[feet]) < 1e-5
    return [Gf.Vec3d(sx*x, sy*y, 0) for sx in (-1, 1) for sy in (-1, 1)]


def verify():
    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    survey = Survey(stage)
    corners = {feet: openings(stage, feet) for feet in (20, 40, 45)}
    for site in ('Yard_2C', 'Yard_1C', 'Yard_4C'):
        rig = mount(stage, survey, site+'A', site)
        other = mount(stage, survey, site+'B', site)
        sample = dict(site=site, trolley_m=3.84, hoist_m=6.)
        assert rig.update(sample) and rig.size_ft == 40
        # Keep a parked reference so USD does not retire the 40 ft prototype
        # when both moving cranes switch to the same shorter or longer setting.
        gantry, body40 = check_tool(mount(stage, survey, site+'Parked', site))
        rope = rig.mesh.GetPointsAttr().Get()
        def active_mesh():
            return UsdGeom.Mesh(rig.body.GetChild('Spreader').GetChild('Body'))
        original = active_mesh().GetPointsAttr().Get()
        prototypes = {k:v.GetPrim().GetPrototype() for k,v in rig.variants.items()}
        for feet in (20, 45, 40, 20):
            motion = dict(sample, size_ft=feet)
            assert rig.update(motion) and rig.size_ft == feet
            fixed, body = check_tool(rig)
            assert fixed == gantry and (body == body40) == (feet == 40)
            assert rig.mesh.GetPointsAttr().Get() == rope
            assert prototypes == {k:v.GetPrim().GetPrototype() for k,v in rig.variants.items()}
            assert rig.heads.GetName() == 'Open'+str(feet)
            mesh = active_mesh()
            lo,hi = mesh.GetExtentAttr().Get()
            assert abs(hi[1]-lo[1]-{20:6.185,40:12.317,45:13.815}[feet]) < .002
            points = mesh.GetPointsAttr().Get()
            assert mesh.GetExtentAttr().Get() == UsdGeom.PointBased.ComputeExtent(points)
            assert all(a == b for a, b in zip(original, points) if a[2] > 15.5)
            for subset in mesh.GetPrim().GetFilteredChildren(Usd.TraverseInstanceProxies()):
                if subset.IsA(UsdGeom.Subset):
                    assert UsdShade.MaterialBindingAPI(subset).ComputeBoundMaterial()[0]
            xf = UsdGeom.XformCache().GetLocalToWorldTransform(mesh.GetPrim())
            expected = [xf.Transform(rig.datum + corner) for corner in corners[feet]]
            opened = head_poses(stage, rig)
            for point in expected:
                assert any(Gf.IsClose(point, pivot, 1e-5) for pivot, _ in opened)
            assert other.update(motion) and check_tool(other) == (gantry, body)
            assert rig.update(dict(motion, locked=True)) and check_tool(rig) == (gantry, body)
            assert rig.heads.GetName() == 'Closed'+str(feet)
            for (p, axis), (q, rotated) in zip(opened, head_poses(stage, rig)):
                assert Gf.IsClose(p, q, 1e-5) and abs(Gf.Dot(axis, rotated)) < 1e-5
            assert head_poses(stage, other) == opened
        assert not rig.update(None) and check_tool(rig) == (gantry, body)
        assert rig.update(sample) and rig.size_ft == 40 and other.size_ft == 20
    survey.close()
    assert not stage.GetRootLayer().dirty
    print('Verified shared RTG 20/40/45 ft geometry, ropes and four lock pivots on both gauges')


if __name__ == '__main__':
    verify()
