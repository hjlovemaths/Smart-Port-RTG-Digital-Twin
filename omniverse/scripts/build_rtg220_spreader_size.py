"""Bake the RTG220 20 ft CAD endpoint against the existing operating mesh."""

from hashlib import sha256
from pathlib import Path

import numpy as np
from pxr import Gf, Sdf, Usd, UsdGeom, Vt

from build_waigaoqiao_yard_rtgs import KIT_STAGE, OPERATING_LAYER, OPERATING_MODEL
from waigaoqiao_cad_display import OPTICAL_SENSOR, PARKED_SPREADER_FLOOR_M
from waigaoqiao_rtg06_motion import SPREADER
from waigaoqiao_spreader_size import SurveySpreaderSize


OUTPUT = KIT_STAGE.parents[2] / 'omniverse/scenes/rtg220_spreader_20ft.usdc'


def bake_short_spreader(site_path=KIT_STAGE, output=OUTPUT):
    site = Usd.Stage.Open(str(site_path))
    spreader = site.GetPrimAtPath(SPREADER)
    yard = site.GetPrimAtPath('/World/PortMapData/Yard_1C')
    tracks = yard.GetAttribute('iecs:wheelTrackCenters').Get()
    origin = (tracks[0] + tracks[1]) / 2
    across = (tracks[1] - tracks[0]).GetNormalized()
    along = Gf.Cross(Gf.Vec3d.ZAxis(), across)
    basis = np.asarray([tuple(across), tuple(along), (0., 0., 1.)]).T
    bbox = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default', 'render'])
    bottom = bbox.ComputeWorldBound(spreader).ComputeAlignedRange().GetMin()[2]
    hoist_shift = PARKED_SPREADER_FLOOR_M - (bottom - origin[2])

    def points_for(mesh, world):
        matrix = np.asarray(world.GetLocalToWorldTransform(mesh.GetPrim()))
        points = np.asarray(mesh.GetPointsAttr().Get()) @ (matrix[:3, :3] @ basis)
        points += (matrix[3, :3] - np.asarray(origin)) @ basis
        points[:, 2] += hoist_shift
        return points

    world = UsdGeom.XformCache()
    meshes, original = [], []
    for prim in Usd.PrimRange(spreader, Usd.TraverseInstanceProxies()):
        mesh = UsdGeom.Mesh(prim)
        if not mesh or mesh.ComputeVisibility() == 'invisible' or OPTICAL_SENSOR.fullmatch(prim.GetName()):
            continue
        points = points_for(mesh, world)
        if np.ptp(points, axis=0).max() >= .09:
            meshes.append(mesh)
            original.append(points)

    operating = Usd.Stage.Open(str(Path(site_path).with_name(OPERATING_LAYER)))
    body = UsdGeom.Mesh.Get(operating, OPERATING_MODEL.AppendPath('Spreader/Body'))
    long_points = np.asarray(body.GetPointsAttr().Get())
    expected = np.concatenate(original).astype(np.float32)
    if expected.shape != long_points.shape or not np.allclose(expected, long_points, atol=2e-5, rtol=0):
        raise ValueError('当前 CAD 来源和现有 40 尺工作吊具的顶点不匹配')
    axis = world.GetLocalToWorldTransform(spreader).GetInverse().TransformDir(along)
    SurveySpreaderSize(site, spreader, site.GetSessionLayer(), axis, separate_lock_heads=False).set_size(20)
    world = UsdGeom.XformCache()
    short_points = Vt.Vec3fArray.FromNumpy(np.concatenate([points_for(mesh, world) for mesh in meshes]).astype(np.float32))
    result = Usd.Stage.CreateInMemory()
    prim = result.DefinePrim('/RTG220Spreader20ft', 'Scope')
    result.SetDefaultPrim(prim)
    prim.CreateAttribute('smartPort:longPointsSHA256', Sdf.ValueTypeNames.String, custom=True).Set(
        sha256(long_points.tobytes()).hexdigest()
    )
    prim.CreateAttribute('smartPort:shortPoints', Sdf.ValueTypeNames.Point3fArray, custom=True).Set(short_points)
    if not result.GetRootLayer().Export(str(output)):
        raise OSError(output)


if __name__ == '__main__':
    bake_short_spreader()
