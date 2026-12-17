"""Apply fixed-gantry PhysX trajectories to the native RTG220 USD rig."""

import argparse
import json
from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom, Vt

from build_sim2real_rtg220 import mean, rope_ends
from sim2real_physx_process import isaac_root, solve


SCENES = Path(__file__).resolve().parents[1] / 'scenes'
SCENE = SCENES / 'sim2real_rtg220.usda'
BASE = SCENES / 'sim2real_rtg220_yard_base.usda'
MOTION = SCENE.with_name('sim2real_rtg220_motion.usdc')
ROOT = '/World/Sim2Real'
RIG = ROOT + '/RTG220'
PLAYBACK_FPS = 30


def get_layout(stage):
    metadata = stage.GetPrimAtPath(ROOT)
    attribute = metadata.GetAttribute('sim2real:layout') if metadata else None
    if not attribute or not attribute.HasAuthoredValue():
        raise ValueError('请先打开 RTG220 抓放箱场景。')
    layout = json.loads(attribute.Get())
    if layout.get('fixedGantry') is not True or layout['pickup']['x'] != layout['dropoff']['x']:
        raise ValueError('抓箱点和车板必须处在大车同一停车位置。')
    return layout


def rig_point(sample):
    # Waisi models put trolley travel on local X and the truck lane heading on Y.
    return Gf.Vec3d(sample['y'], sample['x'], sample['z'])


def make_motion_layer(stage, trajectory):
    """Build a replacement take from the unanimated stage without editing source assets."""
    layout = get_layout(stage)
    frames = trajectory['frames']
    if (trajectory['engine'] != 'PhysX' or len(frames) < 2 or not frames[-1]['complete']
            or any(frame['anchor']['x'] != layout['pickup']['x'] or frame['velocity']['gantry'] != 0 for frame in frames)):
        raise ValueError('轨迹必须是一轮完整且大车位置固定的 PhysX 仿真。')

    base = Usd.Stage.Open(str(BASE))
    if base is None or get_layout(base) != layout:
        raise ValueError('轨迹必须使用当前 RTG220 场景的原始箱位和车道。')
    motion = Sdf.Layer.CreateAnonymous('sim2real_rtg220_motion.usdc')
    base.GetSessionLayer().subLayerPaths.append(motion.identifier)
    base.SetEditTarget(motion)

    root = base.GetPrimAtPath(ROOT)
    rig = base.GetPrimAtPath(RIG)
    trolley = UsdGeom.Xformable(rig.GetChild('Trolley'))
    spreader = UsdGeom.Xformable(rig.GetChild('Spreader'))
    ropes = UsdGeom.Mesh(rig.GetChild('Ropes'))
    load = UsdGeom.Xformable(root.GetChild('Load'))
    if not all((trolley, spreader, ropes, load)):
        raise ValueError('RTG220 场景缺少小车、吊具、绳索或吊运箱。')

    datum = spreader.GetPrim().GetAttribute('smartPort:contactDatum').Get()
    points = ropes.GetPointsAttr().Get()
    strands = rope_ends(ropes)
    upper = mean([top for top, _ in strands])
    lower = mean([bottom for _, bottom in strands])
    split = (upper[2] + lower[2]) / 2
    ends = [point[2] > split for point in points]
    # The load pivot is established by the yard stage at the source container's lower centre.
    transforms = UsdGeom.XformCache()
    rig_to_world = transforms.GetLocalToWorldTransform(rig)
    world_to_load = transforms.GetLocalToWorldTransform(load.GetPrim()).GetInverse()
    height = layout['container']['height']
    pickup = rig_point(layout['pickup']) + Gf.Vec3d(0, 0, height / 2)

    trolley_translate = trolley.AddTranslateOp(opSuffix='sim2real')
    spreader_translate = spreader.AddTranslateOp(opSuffix='sim2real')
    load_translate = load.AddTranslateOp(opSuffix='sim2real')
    phase = root.CreateAttribute('sim2real:phase', Sdf.ValueTypeNames.Token)
    offset = root.CreateAttribute('sim2real:swayOffset', Sdf.ValueTypeNames.Double)
    angle = root.CreateAttribute('sim2real:swayAngle', Sdf.ValueTypeNames.Double)
    rope_length = root.CreateAttribute('sim2real:ropeLength', Sdf.ValueTypeNames.Double)
    landing = {key: root.CreateAttribute('sim2real:landing:' + key, Sdf.ValueTypeNames.Double)
               for key in frames[0].get('landing', {})}
    rope_points = ropes.CreatePointsAttr()
    rope_extent = ropes.CreateExtentAttr()
    ropes.GetNormalsAttr().Block()

    with Sdf.ChangeBlock():
        for index, sample in enumerate(frames):
            frame = sample['time'] * PLAYBACK_FPS
            anchor = rig_point(sample['anchor'])
            rope_end = rig_point(sample['ropeEnd'])
            slide = anchor - Gf.Vec3d(datum[0], datum[1], upper[2])
            lift = rope_end - Gf.Vec3d(datum[0], datum[1], lower[2])
            travelled = rig_point(sample['container']) - pickup
            load_delta = world_to_load.TransformDir(rig_to_world.TransformDir(travelled))
            upper_delta, lower_delta = Gf.Vec3f(slide), Gf.Vec3f(lift)
            updated = Vt.Vec3fArray([
                point + (upper_delta if top else lower_delta) for point, top in zip(points, ends)
            ])
            values = (
                (trolley_translate, slide), (spreader_translate, lift), (load_translate, load_delta),
                (rope_points, updated), (rope_extent, UsdGeom.PointBased.ComputeExtent(updated)),
                (phase, sample['phase']), (offset, sample['sway']['offset']),
                (angle, sample['sway']['angleDeg']), (rope_length, sample['ropeLength']),
                *((attr, sample['landing'][key]) for key, attr in landing.items()),
            )
            for attr, value in values:
                if index == 0:
                    attr.Set(value)
                attr.Set(value, frame)
        motion.startTimeCode = 0
        motion.endTimeCode = frames[-1]['time'] * PLAYBACK_FPS
        motion.timeCodesPerSecond = PLAYBACK_FPS
        motion.framesPerSecond = PLAYBACK_FPS
    return motion


def bake(trajectory_file=None):
    base = Usd.Stage.Open(str(BASE))
    if base is None:
        raise RuntimeError(f'Unable to open {BASE}')
    trajectory = (json.loads(trajectory_file.read_text(encoding='utf-8')) if trajectory_file
                  else solve(isaac_root(), {'layout': get_layout(base), 'parameters': {}}))
    motion = make_motion_layer(base, trajectory)
    if not motion.Export(str(MOTION)):
        raise RuntimeError(f'Unable to write {MOTION}')
    stage = Sdf.Layer.FindOrOpen(str(SCENE)) if SCENE.exists() else Sdf.Layer.CreateNew(str(SCENE))
    # Rebaking the aligned landing must preserve the independent markings layer.
    overlays = [name for name in stage.subLayerPaths if name not in (MOTION.name, BASE.name)]
    stage.subLayerPaths = [*overlays, MOTION.name, BASE.name]
    stage.defaultPrim = 'World'
    stage.startTimeCode = 0
    stage.endTimeCode = motion.endTimeCode
    stage.timeCodesPerSecond = PLAYBACK_FPS
    stage.framesPerSecond = PLAYBACK_FPS
    stage.customLayerData = {
        'cameraSettings': {'boundCamera': ROOT + '/Cameras/Overview'},
        'smartPort': {'workbench': 'sim2real_rtg220', 'description': 'Waisi 4C bay 015 / RTG220 fixed-gantry grab cycle'},
    }
    composed = Usd.Stage.Open(stage)
    UsdGeom.SetStageUpAxis(composed, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(composed, 1)
    stage.Save()
    print(f'{SCENE}  {motion.endTimeCode / PLAYBACK_FPS:.2f} s  {len(trajectory["frames"])} samples')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--trajectory', type=Path, help='Optional PhysX trajectory already solved for this yard layout')
    bake(parser.parse_args().trajectory)
