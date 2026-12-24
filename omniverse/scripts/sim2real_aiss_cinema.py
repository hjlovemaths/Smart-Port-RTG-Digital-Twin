"""Temporary establishing shots in the same metre frame as AISS optics."""

from pxr import Gf, Usd, UsdGeom, UsdLux

from rtg_product_catalog import DEVICES
from rtg_product_model import MOUNTS
from sim2real_airs_camera import DOOR_ENDS, LANE, ROOF_Z
from sim2real_aiss_lane import _block
from sim2real_aiss_lcps import mounting
from sim2real_aiss_vision import HALF, YARD_X
from sim2real_cinema import Shot, beam_medium, product_optics
from sim2real_cinema_rig import place_hoist
from sim2real_stage_motion import RIG, ROOT, SCENES


_LOCATIONS = {d['id']: d['location'] for d in DEVICES if d['kind'] == 'camera'}


def _suspend(stage, path, head, top):
    """Suspend the ship clearance exercise's moving head under the STS trolley."""
    x, y, z = head
    wires = UsdGeom.BasisCurves.Define(stage, path + '/Hoist')
    wires.CreateTypeAttr(UsdGeom.Tokens.linear)
    wires.CreateCurveVertexCountsAttr([2] * 4)
    wires.CreateWidthsAttr([.038])
    wires.SetWidthsInterpolation(UsdGeom.Tokens.constant)
    wires.CreateDisplayColorAttr([Gf.Vec3f(.05, .06, .08)])
    wires.CreatePointsAttr([Gf.Vec3f(x + side * dx, y + end * dy, height)
                            for side in (-1, 1) for end in (-1, 1)
                            for dx, dy, height in ((.43, 1.62, z + .48), (.9, 2., top))])


def _ship(stage, path, eye, head):
    # Reuse the STS-08 CAD assembly. The isolated LCPS vessel is already
    # rotated into +X seaward, with the main deck at Z=0 and centre at X=110.
    apron = stage.GetPrimAtPath(ROOT + '/Background/Apron')
    if apron:
        UsdGeom.Imageable(apron).MakeInvisible()
    _block(stage, path + '/Quay', (27., 0., -6.), (120., 480., 4.2), (.21, .23, .26))
    crane = UsdGeom.Xform.Define(stage, path + '/STS_08')
    root = crane.GetPrim()
    root.GetReferences().AddReference((SCENES / 'waisi.usda').as_posix(), '/World/ImportedCranes/STS_08')
    scale = root.GetAttribute('sts:displayScale').Get() / 1000.
    matrix = Gf.Matrix4d(-scale, 0, 0, 0, 0, 0, scale, 0, 0, scale, 0, 0,
                         110. - 40.975, head[1], -3.936, 1)
    placement = crane.MakeMatrixXform()
    placement.Set(matrix)
    trolley = [stage.GetPrimAtPath(p) for p in root.GetRelationship('sts:trolleyParts').GetTargets()]
    camera = next(child for part in trolley if '104' in part.GetDisplayName()
                  for child in part.GetChildren() if child.GetDisplayName().startswith('DS-2CD'))
    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default', 'render'])
    center = bounds.ComputeRelativeBound(camera, stage.GetPrimAtPath(ROOT)).ComputeAlignedRange().GetMidpoint()
    dx, dy, dz = eye - center
    placement.Set(matrix.SetTranslateOnly(matrix.ExtractTranslation() + Gf.Vec3d(0., dy, dz)))
    # Slide the trolley along its own CAD axis. Keep the legs on the quay
    # and show the exercise's head beneath the CAD's original 104 camera.
    for part in trolley:
        if part.GetName() == 'HongKongSpreader':
            UsdGeom.Imageable(part).MakeInvisible()
            continue
        body = UsdGeom.Xformable(part)
        local = body.GetLocalTransformation()
        local.SetTranslateOnly(local.ExtractTranslation() - Gf.Vec3d(dx / scale, 0., 0.))
        body.MakeMatrixXform().Set(local)

    _suspend(stage, path, head, 36.)


def setup(feed, path, camera, scene):
    head = scene.rig.Get() if hasattr(scene, 'rig') else None
    if camera == 'STS-104':
        eye = feed._pose.Get().ExtractTranslation()
        x, y, z = eye
        _ship(feed.stage, path, eye, head)
        return Shot(feed=feed, wide=(182., y + 91., 87.), target=(100., y, 26.),
                    medium=(x + 7., y + 5., z - 4.), subject=(x, y, z - 3.),
                    mount='岸桥小车架海侧平台', fov=57.)

    half = HALF[feed._inputs[2]]
    if head is not None:
        # The pixel reader needs an unobstructed view of the green strips,
        # lock holes and calibration targets. Swap only the cinematic exterior.
        UsdGeom.Imageable(scene.rig.GetAttr().GetPrim()).MakeInvisible()
        if hasattr(scene, 'trolley_eye'):
            center = scene.trolley_eye[0] - mounting(scene.camera)[0] * 1.38
            place_hoist(feed.stage, head, half, trolley_x=center, copy_path=path + '/HoistRig')
        else:
            place_hoist(feed.stage, head, half, yaw=scene.rig_yaw.Get())

    elif camera in ('C1', 'C2'):
        datum = feed.stage.GetPrimAtPath(RIG + '/Spreader').GetAttribute('smartPort:contactDatum').Get()
        place_hoist(feed.stage, (YARD_X, 0., datum[2]), half)

    eye, forward = product_optics(feed.stage, camera, half)
    x, y, z = eye
    side = 1 if MOUNTS[camera].point[0] > 0 else -1
    end = 1 if MOUNTS[camera].point[1] >= 0 else -1
    subject = eye + 3. * forward
    wide = (side * 18., end * 46., 18.)
    fov = 59.
    if camera in ('C18', 'C19', 'C20', 'C21'):
        # Approach from inside the portal, clear of adjacent yard stacks.
        wide = (side * 11., end * 46., 18.)
        medium = (x - side * 3., y + end * 5.5, z + 2.5)
    elif camera == 'C23':
        wide = (-43., 27., 20.)
        medium = (x - 3., y + 6., z - 1.)
        fov = 63.
    elif camera == 'C22':
        wide = (-7., 46., 18.)
        medium = (-7., 6., 9.)
    elif camera in ('C14', 'C15', 'C16', 'C17'):
        # Between the truck and the leg, looking along the vehicle side.
        wide = (-7., end * 48., 14.)
        medium = (x + .5, y + end * 4.5, 3.2)
        subject = eye + 1.27 * forward
    elif camera in DOOR_ENDS:
        subject = eye + forward
        if head is not None and not hasattr(scene, 'trolley_eye'):
            # Stay inside the lane corridor. The 40-foot stacks beside the
            # pickup slot start at X=-6.245 and reach Z=7.628 metres.
            wide = (LANE + side * 2., end * 46., 18.)
            medium = (x + side * .35, y + end * 2.5, z + .85)
        elif head is not None and camera == 'C7':
            # Look along the slot, clear of the third tier across the bay.
            wide = (45., 1., 28.)
            medium = (x + 2., y - .4, z + 1.)
            fov = 69.
        else:
            wide = (x + side * 1.5, end * 46., 28.)
            medium = (x + side * 1.4, y + end * 2., z + 1.7)
    elif camera == 'C3':
        # Stay underneath the two girders and between the hoist strands.
        wide = (-9.5, -26., 5.5)
        medium = (-9.1, -4., 15.)
        fov = 94.
        # The trolley deck shades the lens. Fill only the exterior shot.
        fill = UsdLux.SphereLight.Define(feed.stage, path + '/Inspection')
        fill.CreateRadiusAttr(.1)
        fill.CreateIntensityAttr(12500.)
        fill.AddTranslateOp().Set(Gf.Vec3d(x + .35, y - .4, z - .6))
    elif camera in ('C1', 'C2'):
        # Look through the open span even when the head is offset for LCPS.
        wide = (end * 55., -end * 13., 19.)
        medium = (x + end * 5., y * .8, 18.5)
    elif camera in ('C8', 'C9'):
        medium = beam_medium(camera)
        subject = (LANE, 0., ROOF_Z if feed._inputs[0] == 'twin' else .85)
    else:
        raise ValueError(f'Missing AISS camera path for {camera}')
    return Shot(feed=feed, wide=wide, target=(0., 0., 11.), medium=medium,
                subject=subject, mount=_LOCATIONS[camera], half=half, fov=fov,
                frame_both=camera in ('C8', 'C9'))
