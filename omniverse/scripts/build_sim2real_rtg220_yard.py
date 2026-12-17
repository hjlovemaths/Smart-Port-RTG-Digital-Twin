"""Build the native 4C grab cycle site from the surveyed Waisi USD assets."""

from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
from os.path import relpath

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt

from build_sim2real_rtg220 import mean, rope_ends
from waigaoqiao_rtg220_live import YardGuide
from waigaoqiao_rtg220_lock_fit import fit_lock_heads, separate_lock_shanks


SCENES = Path(__file__).resolve().parents[1] / 'scenes'
WAISI = SCENES / 'waisi.usda'
DESTINATION = SCENES / 'sim2real_rtg220_yard_base.usda'
PARKED_RTG = '/World/SurveyYardRTGs/RTG_4C'
STOCK = '/World/PortPopulation/Yards/Yard_4C'
TRUCK = '/World/ParkedYardTrucks/Group1_Bay01'
TRUCK_RECORD = '/World/PortMapData/Equipment/Truck_01'
SITE = '/World/Sim2Real'
LOAD_ID = 1532
HALF_WIDTH = 17.5
HALF_LENGTH = 24.


def path_to(layer):
    return Path(relpath(layer.realPath, DESTINATION.parent)).as_posix()


def reference(prim, source):
    # Use the defining layer. Waisi may add an override for an existing
    # material without carrying the shader graph in that stronger layer.
    spec = next(spec for spec in source.GetPrimStack() if spec.specifier != Sdf.SpecifierOver)
    prim.GetReferences().AddReference(path_to(spec.layer), source.GetPath())


def horizontal_clip(vertices, axis, limit, sign):
    if not vertices:
        return []
    result = []
    previous, previous_uv = vertices[-1]
    previous_inside = sign * (previous[axis] - limit) >= 0.
    for point, uv in vertices:
        inside = sign * (point[axis] - limit) >= 0.
        if previous_inside != inside:
            fraction = (limit - previous[axis]) / (point[axis] - previous[axis])
            result.append((Gf.Lerp(fraction, previous, point), Gf.Lerp(fraction, previous_uv, uv)))
        if inside:
            result.append((point, uv))
        previous, previous_uv, previous_inside = point, uv, inside
    return result


def material_source(prim):
    return UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()[0].GetPrim()


def crop_mesh(stage, source, relative):
    geometry = UsdGeom.Mesh(source)
    points = [relative.Transform(Gf.Vec3d(p)) for p in geometry.GetPointsAttr().Get()]
    face_counts = geometry.GetFaceVertexCountsAttr().Get()
    face_indices = geometry.GetFaceVertexIndicesAttr().Get()
    texcoords = UsdGeom.PrimvarsAPI(source).GetPrimvar('st')
    uvs = texcoords.ComputeFlattened() if texcoords and texcoords.HasValue() else None
    if uvs and texcoords.GetInterpolation() != UsdGeom.Tokens.faceVarying:
        raise ValueError(f'Expected face-varying pavement texture coordinates on {source.GetPath()}')

    default_material = material_source(source)
    face_materials = {}
    for child in source.GetChildren():
        if (subset := UsdGeom.Subset(child)) and subset.GetFamilyNameAttr().Get() == 'materialBind':
            face_materials.update(dict.fromkeys(subset.GetIndicesAttr().Get(), material_source(child)))

    faces = defaultdict(list)
    cursor = 0
    for face, count in enumerate(face_counts):
        indices = face_indices[cursor:cursor + count]
        coords = uvs[cursor:cursor + count] if uvs else [Gf.Vec2f(0.)] * count
        cursor += count
        polygon = [(points[index], uv) for index, uv in zip(indices, coords)]
        for axis, limit, sign in ((0, -HALF_WIDTH, 1), (0, HALF_WIDTH, -1),
                                  (1, -HALF_LENGTH, 1), (1, HALF_LENGTH, -1)):
            polygon = horizontal_clip(polygon, axis, limit, sign)
        if len(polygon) >= 3:
            faces[face_materials.get(face, default_material)].append(polygon)

    for original_material, polygons in faces.items():
        parent = f'{SITE}/Yard/{source.GetName()}'
        name = str(original_material.GetName()) if original_material else 'Surface'
        mesh = UsdGeom.Mesh.Define(stage, f'{parent}/{name}')
        vertices = Vt.Vec3fArray([Gf.Vec3f(p) for polygon in polygons for p, _ in polygon])
        mesh.CreatePointsAttr(vertices)
        mesh.CreateFaceVertexIndicesAttr(list(range(len(vertices))))
        mesh.CreateFaceVertexCountsAttr([len(polygon) for polygon in polygons])
        mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(vertices))
        mesh.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
        mesh.CreateDoubleSidedAttr(geometry.GetDoubleSidedAttr().Get())
        if uvs:
            coords = [uv for polygon in polygons for _, uv in polygon]
            UsdGeom.PrimvarsAPI(mesh).CreatePrimvar('st', Sdf.ValueTypeNames.TexCoord2fArray,
                                                   UsdGeom.Tokens.faceVarying).Set(coords)
        if original_material:
            material_path = f'{SITE}/Looks/{name}'
            material = UsdShade.Material.Get(stage, material_path)
            if not material:
                material = UsdShade.Material.Define(stage, material_path)
                reference(material.GetPrim(), original_material)
                if name == 'WGQ_Cast_Concrete':
                    original_shader, _, _ = UsdShade.Material(original_material).ComputeSurfaceSource()
                    shader, _, _ = material.ComputeSurfaceSource()
                    roughness = shader.GetInput('roughness')
                    roughness.DisconnectSource()
                    roughness.Set(original_shader.GetInput('roughness').Get())
            UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(material)


def add_stock(stage, source, stock, relative):
    ids = stock.GetIdsAttr().Get()
    hidden = set(stock.GetInvisibleIdsAttr().Get() or ())
    indices = stock.GetProtoIndicesAttr().Get()
    prototypes = stock.GetPrototypesRel().GetTargets()
    sites = [relative.Transform(Gf.Vec3d(p)) for p in stock.GetPositionsAttr().Get()]
    rotation = Gf.Quath(relative.ExtractRotationQuat())
    visible = [i for i, p in enumerate(sites) if ids[i] not in hidden and ids[i] != LOAD_ID
               and abs(p[0]) < HALF_WIDTH - 2. and abs(p[1]) < HALF_LENGTH - 6.2]
    if not visible:
        raise ValueError('The exported 4C stock selection is empty')

    instancer = UsdGeom.PointInstancer.Define(stage, f'{SITE}/Yard/StackedContainers')
    used = sorted({indices[i] for i in visible})
    targets = []
    for i in used:
        path = f'{instancer.GetPath()}/{prototypes[i].name}'
        original = source.GetPrimAtPath(f'/World/PortPopulation/Models/{prototypes[i].name}')
        reference(UsdGeom.Mesh.Define(stage, path).GetPrim(), original)
        targets.append(Sdf.Path(path))
    instancer.CreatePrototypesRel().SetTargets(targets)
    instancer.CreatePositionsAttr([Gf.Vec3f(sites[i]) for i in visible])
    instancer.CreateOrientationsAttr([rotation] * len(visible))
    instancer.CreateProtoIndicesAttr([used.index(indices[i]) for i in visible])
    instancer.CreateIdsAttr([ids[i] for i in visible])

    index = list(ids).index(LOAD_ID)
    original = source.GetPrimAtPath(f'/World/PortPopulation/Models/{prototypes[indices[index]].name}')
    load = UsdGeom.Xform.Define(stage, f'{SITE}/Load')
    load.AddTranslateOp().Set(sites[index])
    load.AddRotateZOp().Set(float(relative.ExtractRotation().GetAngle()))
    reference(UsdGeom.Mesh.Define(stage, f'{SITE}/Load/Model').GetPrim(), original)
    load.GetPrim().CreateAttribute('sim2real:sourceContainerId', Sdf.ValueTypeNames.Int, custom=True).Set(LOAD_ID)
    return sites[index]


def add_surroundings(stage):
    sky = stage.GetPrimAtPath('/World/YardLighting/DayHarborSky')
    sky.GetAttribute('inputs:color').Set(Gf.Vec3f(.24, .48, .80))
    sky.GetAttribute('inputs:intensity').Set(800.)
    # Extend the cropped site beyond the working area for both camera angles.
    path = f'{SITE}/Background'
    UsdGeom.Xform.Define(stage, path)
    apron = UsdGeom.Cube.Define(stage, path + '/Apron')
    apron.CreateSizeAttr(1.)
    apron.AddTranslateOp().Set(Gf.Vec3d(0, 0, -.29))
    apron.AddScaleOp().Set(Gf.Vec3f(500, 500, .2))
    apron.CreateDisplayColorAttr([Gf.Vec3f(.095, .125, .155)])
    # Mirror every second section so even the surveyed lane's small skew
    # meets the next section exactly. Only repeat static geometry.
    for column in range(-1, 2):
        for section in range(-4, 5):
            if column == section == 0:
                continue
            tile = UsdGeom.Xform.Define(stage, path + f'/Yard_{column+1}_{section+4}')
            tile.AddTranslateOp().Set(Gf.Vec3d(column * 2 * HALF_WIDTH, section * 2 * HALF_LENGTH, 0))
            if section % 2:
                tile.AddScaleOp().Set(Gf.Vec3f(1, -1, 1))
            yard = stage.DefinePrim(tile.GetPath().AppendChild('Pavement'))
            yard.GetReferences().AddInternalReference(f'{SITE}/Yard')
            yard.SetInstanceable(True)


def place_itt(stage, source, deck, road_z):
    """Use the IECS parking prototype and the same local body frame as T010."""
    from waigaoqiao_pavement_font import lettering
    import sim2real_truck_locks

    root = f'{SITE}/Truck'
    truck = UsdGeom.Xform.Define(stage, root)
    truck.GetPrim().CreateAttribute('vehicle:number', Sdf.ValueTypeNames.String, custom=True).Set('WQ-ITT-10')
    parked = source.GetPrimAtPath('/World/SoutheastParking/TruckFleet/T010/Body')
    frame = UsdGeom.Xformable(parked).GetLocalTransformation()
    body = UsdGeom.Xform.Define(stage, root + '/Body')
    body.GetPrim().GetReferences().AddReference('./waisi_parking_detail.usdc', '/World/WaisiParking/TruckModel')
    body.AddTransformOp().Set(frame)
    # Park with the front pair of 20 ft crossbars under the fixed-bay hoist.
    # Local -Y faces the cab; the 180 degree turn reverses it in the yard.
    front_seat_center = sim2real_truck_locks.FRONT_SLOT
    # Fit only the vertical axis from the tyres to the raised lock pads.
    pads = UsdGeom.Mesh.Get(stage, root + '/Body/Components/Iron')
    height = frame.Transform(Gf.Vec3d(pads.GetExtentAttr().Get()[1]))[2]
    truck.AddTranslateOp().Set(Gf.Vec3d(deck[0], deck[1] + front_seat_center, road_z))
    truck.AddRotateZOp().Set(180.)
    truck.AddScaleOp().Set(Gf.Vec3f(1., 1., (deck[2] - road_z) / height))
    sim2real_truck_locks.build(stage)

    # Static local display only, without registering an active vehicle on IECS.
    bar = UsdGeom.Cube.Define(stage, root + '/DispatchBeacon')
    bar.CreateSizeAttr(1.)
    bar.AddTranslateOp().Set(Gf.Vec3d(0, -5.12, 2.425))
    bar.AddScaleOp().Set(Gf.Vec3f(1.12, .30, .21))
    light = UsdShade.Material.Define(stage, root + '/Cyan')
    shader = UsdShade.Shader.Define(stage, root + '/Cyan/Surface')
    shader.CreateIdAttr('UsdPreviewSurface')
    shader.CreateInput('diffuseColor', Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(.02, .8, .65))
    shader.CreateInput('emissiveColor', Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(.025, 2.0, 1.55))
    shader.CreateOutput('surface', Sdf.ValueTypeNames.Token)
    light.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), 'surface')
    UsdShade.MaterialBindingAPI.Apply(bar.GetPrim()).Bind(light)

    # The glyph tops point to the nose in the truck's local -Y direction.
    faces = []
    for text, center in (('WQ', -.55), ('ITT', 0.), ('10', .55)):
        for quad in lettering(text, .215):
            faces.append([Gf.Vec3f(-center - x, -6.23 - y, 2.214) for x, y in quad])
    for x in (-.315, .315):
        faces.append([Gf.Vec3f(x + dx, -6.23 + dy, 2.214)
                      for dx, dy in ((-.04, -.012), (.04, -.012), (.04, .012), (-.04, .012))])
    label = UsdGeom.Mesh.Define(stage, root + '/VehicleNumber')
    label.CreatePointsAttr([point for face in faces for point in face])
    label.CreateFaceVertexCountsAttr([4] * len(faces))
    label.CreateFaceVertexIndicesAttr(list(range(4 * len(faces))))
    label.CreateSubdivisionSchemeAttr('none')
    label.CreateDoubleSidedAttr(True)
    label.CreateDisplayColorAttr([Gf.Vec3f(.015, .025, .032)])


def add_truck(stage, source, guide):
    original = source.GetPrimAtPath(TRUCK)
    scale = original.GetAttribute('xformOp:scale').Get()
    data = source.GetPrimAtPath(TRUCK_RECORD)
    road = data.GetAttribute('smartPort:siteAnchor').Get()[2]
    base_offset = original.GetAttribute('xformOp:translate').Get()[2] - road
    road_z = guide.truck_road_z - guide.origin[2]
    deck = data.GetAttribute('vehicle:deckCenterLocal').Get()
    target = Gf.Vec3d(guide.truck_x, 0., road_z + base_offset + scale[2] * deck[2])
    place_itt(stage, source, target, road_z)
    return target


def fit_twenty_foot_spreader(rig):
    spreader = rig.GetChild('Spreader')
    datum = spreader.GetAttribute('smartPort:contactDatum').Get()
    mesh = UsdGeom.Mesh(spreader.GetChild('Body'))
    original = mesh.GetPointsAttr().Get()
    calibration = Usd.Stage.Open(str(SCENES / 'rtg220_spreader_20ft.usdc'))
    endpoint = calibration.GetDefaultPrim()
    if sha256(memoryview(original)).hexdigest() != endpoint.GetAttribute('smartPort:longPointsSHA256').Get():
        raise ValueError('Waisi RTG220 spreader geometry does not match the 20-foot calibration')
    fitted = fit_lock_heads(mesh, endpoint.GetAttribute('smartPort:shortPoints').Get(), 20, datum)
    separate_lock_shanks(mesh, original, datum)
    mesh.CreatePointsAttr(fitted)
    mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(fitted))
    spreader.CreateAttribute('smartPort:spreaderSizeFt', Sdf.ValueTypeNames.Int, custom=True).Set(20)
    return datum


def camera(stage, name, eye, target, focal_length):
    view = UsdGeom.Camera.Define(stage, f'{SITE}/Cameras/{name}')
    transform = Gf.Matrix4d().SetLookAt(Gf.Vec3d(*eye), Gf.Vec3d(*target), Gf.Vec3d.ZAxis()).GetInverse()
    view.AddTransformOp().Set(transform)
    view.CreateFocalLengthAttr(focal_length)
    view.CreateHorizontalApertureAttr(36.)
    view.CreateVerticalApertureAttr(22.5)
    view.CreateClippingRangeAttr(Gf.Vec2f(.1, 300.))


def build():
    source = Usd.Stage.Open(str(WAISI))
    original_rig = source.GetPrimAtPath(PARKED_RTG)
    stock = UsdGeom.PointInstancer.Get(source, STOCK)
    source_box = list(stock.GetIdsAttr().Get()).index(LOAD_ID)
    cache = UsdGeom.XformCache()
    stock_world = cache.GetLocalToWorldTransform(stock.GetPrim())
    box_world = stock_world.Transform(Gf.Vec3d(stock.GetPositionsAttr().Get()[source_box]))
    guide = YardGuide.read(source, '4C', original_rig.GetAttribute('smartPort:wheelGaugeM').Get())
    station = Gf.Dot(box_world - guide.origin, guide.along)
    if not guide.station_limits[0] <= station <= guide.station_limits[1]:
        raise ValueError('Selected container is outside the RTG220 gantry travel envelope')
    pose = guide.pose(station)
    inverse = pose.GetInverse()

    if DESTINATION.is_file():
        layer = Sdf.Layer.FindOrOpen(str(DESTINATION))
        layer.Clear()
        stage = Usd.Stage.Open(layer)
    else:
        stage = Usd.Stage.CreateNew(str(DESTINATION))
    stage.SetDefaultPrim(UsdGeom.Xform.Define(stage, '/World').GetPrim())
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1.)
    site = UsdGeom.Xform.Define(stage, SITE)
    site.AddTransformOp(opSuffix='surveyPlacement').Set(pose)

    UsdGeom.Scope.Define(stage, f'{SITE}/Looks')
    UsdGeom.Xform.Define(stage, f'{SITE}/Yard')
    for name in ('Landside', 'CrossRoads', 'InternalServiceRoads', 'PrimaryRoads', 'YardWorkLanes', 'MappedBaySurfaces_Yard_4C',
                 'Yard_4C_RoadsideWheelSurface', 'Yard_4C_StacksideWheelSurface',
                 'Yard_4C_RTGTireMarkings', 'SingleBays_Yard_4C', 'WhiteMarkings', 'YellowMarkings'):
        original = source.GetPrimAtPath(f'/World/{name}')
        crop_mesh(stage, original, cache.GetLocalToWorldTransform(original) * inverse)
    load = add_stock(stage, source, stock, stock_world * inverse)
    deck = add_truck(stage, source, guide)

    rig = UsdGeom.Xform.Define(stage, f'{SITE}/RTG220').GetPrim()
    mounted = original_rig.GetChild('Operating').GetPrimStack()[0]
    item, = mounted.referenceList.GetAddedOrExplicitItems()
    asset_layer = Sdf.Layer.FindOrOpen(Sdf.ComputeAssetPathRelativeToLayer(mounted.layer, item.assetPath))
    rig.GetReferences().AddReference(path_to(asset_layer), item.primPath)
    rtk = UsdGeom.Xform.Define(stage, rig.GetPath().AppendChild('RTK'))
    rtk.GetPrim().GetReferences().AddReference('./rtg220_hit_rtk.usdc')
    contact = fit_twenty_foot_spreader(rig)
    cables = rope_ends(UsdGeom.Mesh(rig.GetChild('Ropes')))
    anchor_z = mean([top for top, _ in cables])[2]
    rope_contact_z = mean([bottom for _, bottom in cables])[2]
    layout = {
        'fixedGantry': True,
        'pickup': {'x': 0., 'y': load[0], 'z': load[2]},
        'dropoff': {'x': 0., 'y': deck[0], 'z': deck[2]},
        'anchorHeight': anchor_z,
        'container': {'length': 6.058, 'width': 2.438, 'height': 2.591},
        'spreader': {'length': 6.15, 'width': 2.55, 'height': rope_contact_z - contact[2]},
    }
    params = site.GetPrim().CreateAttribute('sim2real:layout', Sdf.ValueTypeNames.String, custom=True)
    params.Set(json.dumps(layout, separators=(',', ':')))
    prim = site.GetPrim()
    prim.CreateAttribute('sim2real:sourceBay', Sdf.ValueTypeNames.String, custom=True).Set('4C / 015 / R03')
    prim.CreateAttribute('sim2real:truckLaneId', Sdf.ValueTypeNames.Int64, custom=True).Set(1030000673711278301)
    reference(UsdGeom.Xform.Define(stage, '/World/YardLighting').GetPrim(), source.GetPrimAtPath('/World/KitDaylight'))
    add_surroundings(stage)
    UsdGeom.Xform.Define(stage, f'{SITE}/Cameras')
    camera(stage, 'Overview', (-31., 42., 34.), (-1., 0., 8.5), 35.)
    camera(stage, 'Sway', (-7., 39., 14.), (-3.5, 0., 9.8), 31.)
    stage.GetRootLayer().customLayerData = {'cameraSettings': {'boundCamera': f'{SITE}/Cameras/Overview'}}
    stage.GetRootLayer().Save()
    print(json.dumps(layout, indent=2))


if __name__ == '__main__':
    build()
