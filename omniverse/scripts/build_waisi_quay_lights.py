"""Fit LED arms to the unclassified survey masts along the Waisi apron."""
import json
from math import degrees

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade

from build_waigaoqiao_ground import MAP_ROOT, QUAY_ANGLE, quay_coordinates
from build_waisi_quay_detail import BASE, ROOT as QUAY, SCENES, Parts, create_looks, make_instances
from waigaoqiao_iecs import shapefile_features
from waigaoqiao_reference_landside import DetailBatch
from waigaoqiao_road_light import GALVANIZED, GASKET, HOUSING, JOINT, OPTICS, road_light_arm
from waigaoqiao_site_lighting import fixture_parts

OUTPUT = SCENES / "waisi_quay_lights.usdc"
# Keep the instancer within the visual-only quay branch. The driver otherwise
# treats its full 1 km bounding box as a single physical obstruction.
ROOT = QUAY + "/QuayLights"
POLES = "/World/IECS_poles"
FINISHES = {
    "Galvanized": (GALVANIZED[1:], .46, .54),
    "Joint": (JOINT[1:], .55, .44),
    "Housing": (HOUSING[1:], .43, .36),
    "Gasket": (GASKET[1:], .73, .02),
    "Optics": (OPTICS[1:], .25, .0),
}


def mast_tops(site):
    """Read the surviving faces only. The other lamp masts already have heads."""
    mesh = UsdGeom.Mesh.Get(site, POLES)
    ids = json.loads(mesh.GetPrim().GetAttribute("userProperties:source_ids_json").Get())
    usage = {row["id"]: row["usage"] for row, _ in shapefile_features(MAP_ROOT / "obj_poles.shp")}
    indices = UsdGeom.PrimvarsAPI(mesh).GetPrimvar("source_feature_index").Get()
    points = mesh.GetPointsAttr().Get()
    matrix = mesh.ComputeLocalToWorldTransform(Usd.TimeCode.Default())
    for feature, corners in fixture_parts(mesh, indices).items():
        source = ids[feature]
        if usage[source] != "0":
            continue
        xs, ys, zs = zip(*(matrix.Transform(Gf.Vec3d(points[i])) for i in corners))
        east, north = (min(xs)+max(xs))/2, (min(ys)+max(ys))/2
        x, y = quay_coordinates((east, north))
        # The 15 m poles are interleaved with the single-arm lights in one
        # row at y=717 m. Leave short roadside posts and inland poles alone.
        if 716 < y < 718 and 14 < max(zs)-min(zs) < 16:
            yield int(source), (x, y, max(zs))


def fixture():
    batch = DetailBatch()
    road_light_arm(batch, .88, 1.8)
    parts = Parts()
    for name, (color, _, _) in FINISHES.items():
        parts.batches[name] = batch.geometry["#" + color]
    # A reducer overlaps the pole top and covers the foot of the curved arm.
    parts.turned("Joint", (0, 0, 0), [(-.16, .195), (.02, .195), (.12, .089), (.16, .089)])
    return parts


def build(output=OUTPUT):
    site = Usd.Stage.OpenMasked(str(BASE), Usd.StagePopulationMask([POLES]))
    ids, positions = zip(*sorted(mast_tops(site)))
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1)
    root = UsdGeom.Xform.Define(stage, ROOT)
    root.SetResetXformStack(True)
    root.AddRotateZOp(UsdGeom.XformOp.PrecisionDouble).Set(degrees(QUAY_ANGLE))
    create_looks(stage, ROOT, FINISHES)
    shader = UsdShade.Shader.Get(stage, ROOT + "/Looks/Optics/PreviewSurface")
    shader.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(.42, .40, .36))
    path = ROOT + "/Heads"
    parts = fixture()
    # Local +X of the shared arm points towards the road (+Y in quay metres).
    for points, _ in parts.batches.values():
        points[:] = [(-y, x, z) for x, y, z in points]
    make_instances(stage, path, parts, positions, ROOT, FINISHES)
    UsdGeom.PointInstancer.Get(stage, path).CreateIdsAttr(ids)
    if not stage.GetRootLayer().Export(str(output)):
        raise OSError(output)
    print(f"Fitted {len(ids)} quay luminaires to existing survey masts in {output}")


if __name__ == "__main__":
    build()
