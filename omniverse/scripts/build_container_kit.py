"""Generate the standalone container library. No yard scene is opened or changed."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep

import numpy as np
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, UsdUtils, Vt

from container_kit.body import build
from container_kit.geometry import linear
from port_container_markings import demo_number
from waigaoqiao_survey_spreader import corner_centers

KIT = Path(__file__).resolve().parents[1] / 'assets/resource/container/SmartPort_Kit'
TYPES = {
    'dry': '普通干货箱', 'reefer': '冷藏箱', 'dangerous': '危险品箱',
    'tank': '罐式箱', 'open_top': '开顶箱', 'flat_rack': '框架箱',
}
T = Sdf.ValueTypeNames


def new_stage(name, path):
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageMetersPerUnit(stage, 1.)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    root = UsdGeom.Xform.Define(stage, path).GetPrim()
    stage.SetDefaultPrim(root)
    root.SetDisplayName(name)
    return stage, root


def finish(stage, color):
    material = UsdShade.Material.Define(stage, '/Container/Looks/Paint_' + color)
    surface = UsdShade.Shader.Define(stage, material.GetPath().AppendChild('Preview'))
    surface.CreateIdAttr('UsdPreviewSurface')
    rgb = linear(color)
    steel = max(rgb)-min(rgb) < .12 and .08 < min(rgb) < .65
    surface.CreateInput('diffuseColor', T.Color3f).Set(Gf.Vec3f(*rgb.tolist()))
    surface.CreateInput('metallic', T.Float).Set(.55 if steel else .04)
    surface.CreateInput('roughness', T.Float).Set(.36 if steel else .57)
    material.CreateSurfaceOutput().ConnectToSource(surface.ConnectableAPI(), 'surface')
    return material


def write_asset(m, item, output):
    stage, root = new_stage(item['name'], '/Container')
    root.SetAssetInfoByKey('name', item['id'])
    attrs = [('containerSizeFt', T.Int, m.feet), ('containerNo', T.String, item['number']),
             ('category', T.Token, item['type']),
             ('openingCenters', T.Point3dArray, corner_centers(m.feet,m.height))]
    for name, typ, value in attrs:
        root.CreateAttribute('smartPort:'+name, typ).Set(value)
    UsdGeom.Scope.Define(stage, '/Container/Looks')
    mats = {c: finish(stage,c) for c in sorted({c for group,c in m.parts})}
    for (group,color), (points,counts,indices) in sorted(m.parts.items()):
        parent = UsdGeom.Xform.Define(stage, '/Container/'+group)
        mesh = UsdGeom.Mesh.Define(stage, parent.GetPath().AppendChild('M_'+color))
        verts = Vt.Vec3fArray.FromNumpy(np.asarray(points,dtype=np.float32))
        mesh.CreatePointsAttr(verts)
        mesh.CreateFaceVertexCountsAttr(Vt.IntArray.FromNumpy(np.asarray(counts,dtype=np.int32)))
        mesh.CreateFaceVertexIndicesAttr(Vt.IntArray.FromNumpy(np.asarray(indices,dtype=np.int32)))
        mesh.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
        mesh.CreateDoubleSidedAttr(True)
        mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(verts))
        mesh.CreateDisplayColorAttr([Gf.Vec3f(*linear(color).tolist())])
        if group=='TankShell':
            # Use the gradient of the spun ellipsoidal caps and cylindrical jacket.
            normals = np.array(points)
            normals[:,2] -= 1.285
            normals[:,1] -= np.clip(normals[:,1], -2.36, 2.36)
            normals[:,1] *= (1.077/.408)**2
            normals /= np.linalg.norm(normals,axis=1)[:,None]
            mesh.CreateNormalsAttr(Vt.Vec3fArray.FromNumpy(normals.astype(np.float32)))
            mesh.SetNormalsInterpolation(UsdGeom.Tokens.vertex)
        UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(mats[color])
    stage.GetRootLayer().Export(str(output/item['file']))


def write_collection(entries, output):
    stage, root = new_stage('Smart Port · 集装箱素材', '/Collection')
    # Author relative references directly on the layer so no external file is
    # resolved against the *process* directory while writing an in-memory stage.
    for item in entries:
        obj = UsdGeom.Xform.Define(stage, root.GetPath().AppendChild(item['id']))
        obj.AddTranslateOp().Set(Gf.Vec3d(*item['position']))
        obj.GetPrim().SetDisplayName(item['name'])
    layer = Sdf.Layer.CreateAnonymous('Collection.usda')
    layer.TransferContent(stage.GetRootLayer())
    for item in entries:
        spec = layer.GetPrimAtPath('/Collection/'+item['id'])
        spec.referenceList.prependedItems = [Sdf.Reference('./'+item['file'])]
    layer.Export(str(output/'Collection.usda'))
    if not UsdUtils.CreateNewUsdzPackage(Sdf.AssetPath(str(output/'Collection.usda')),
                                         str(output/'SmartPort_Containers.usdz')):
        raise RuntimeError('Could not package container references')


def generate(output):
    entries = []
    for feet in (20,40):
        for i, (kind, title) in enumerate(TYPES.items()):
            if feet==40 and kind=='tank':
                continue
            number = demo_number(870000 + i*100 + feet)
            asset = f'{kind}_{feet}ft'
            m = build(kind,feet,number)
            item = dict(id=asset, name=f'{title} · {feet} ft', type=kind, size=feet,
                        number=number, file=asset+'.usdc', preview='previews/'+asset+'.png',
                        dimensions=[m.width,m.length,m.height],
                        position=[(i-2.5)*4, -5.4 if feet==20 else 5.4, 0.])
            write_asset(m,item,output)
            entries.append(item)
            print('Built',asset,number)
    write_collection(entries,output)
    (output/'catalog.json').write_text(json.dumps(entries,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')


def bake():
    # Export to a fresh directory first. A Windows viewer or file indexer may
    # still have a previous crate open when USD tries to replace it.
    KIT.mkdir(exist_ok=True,parents=True)
    with TemporaryDirectory(dir=KIT) as temp:
        generate(Path(temp))
        for file in Path(temp).iterdir():
            for attempt in range(6):
                try:
                    file.replace(KIT/file.name)
                    break
                except PermissionError:
                    if attempt==5:
                        raise
                    sleep(.2 * (attempt+1))


if __name__=='__main__':
    bake()
