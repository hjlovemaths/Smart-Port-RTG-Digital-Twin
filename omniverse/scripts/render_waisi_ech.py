"""Render the production empty-container handler in Blender 5.1 background mode.

blender -b --factory-startup --python-exit-code 1 -P omniverse/scripts/render_waisi_ech.py
Append "-- --view front --resolution 640x800 --samples 6 --no-blend" for a draft.
The studio, cameras and editable vehicle are saved separately from the USD source.
"""
import argparse
import sys
from pathlib import Path

import bpy
from mathutils import Vector
import numpy as np


ROOT = Path(__file__).resolve().parents[2]
ASSET = ROOT / 'omniverse/assets/waisi_ech.usdc'
OUTPUT = ROOT / 'outputs/waisi_ech'
VIEWS = {'front': (.62, -1., .36), 'rear': (-.84, 1., .46)}


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--view', choices=(*VIEWS, 'both'), default='both')
    parser.add_argument('--samples', type=int, default=32)
    parser.add_argument('--resolution', default='1440x1800', metavar='WIDTHxHEIGHT')
    parser.add_argument('--no-blend', action='store_true', help='Only render PNG files')
    args = parser.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else [])
    try:
        args.width, args.height = map(int, args.resolution.lower().split('x'))
    except ValueError:
        parser.error('Use --resolution WIDTHxHEIGHT, e.g. 960x1200')
    if not (1 <= args.samples <= 4096 and 64 <= min(args.width, args.height)
            and max(args.width, args.height) <= 16384):
        parser.error('Use 1–4096 samples and 64–16384 pixels per side')
    return args


def import_handler(scene):
    # Import only the standalone, Z-up metre asset. Never load a live session.
    result = bpy.ops.wm.usd_import(filepath=str(ASSET), import_visible_only=True,
                                   import_materials=True, import_usd_preview=True,
                                   support_scene_instancing=False)
    if 'FINISHED' not in result:
        raise RuntimeError(f'Failed to import {ASSET}')
    bpy.context.view_layer.update()
    meshes = [o for o in scene.objects if o.type == 'MESH' and len(o.data.vertices)]
    if not meshes:
        raise RuntimeError('The USD contains no visible vehicle meshes')
    vehicle = bpy.data.collections.new('ECH | Empty container handler')
    scene.collection.children.link(vehicle)
    for obj in list(scene.objects):
        # Keep the imported object hierarchy and native material slots editable.
        for coll in list(obj.users_collection):
            coll.objects.unlink(obj)
        vehicle.objects.link(obj)
    clouds = []
    for obj in meshes:
        points = np.empty(len(obj.data.vertices)*3, dtype=np.float32)
        obj.data.vertices.foreach_get('co', points)
        matrix = np.asarray(obj.matrix_world)
        clouds.append(points.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3])
    cloud = np.concatenate(clouds)
    print('ECH meshes:', len(meshes), 'vertices:', len(cloud),
          'dimensions (m):', np.ptp(cloud, axis=0).round(3), flush=True)
    if not np.isfinite(cloud).all() or np.ptp(cloud, axis=0).min() < .1:
        raise RuntimeError('Invalid vehicle bounds')
    return cloud


def studio(scene, floor):
    collection = bpy.data.collections.new('Studio | Cameras and lighting')
    scene.collection.children.link(collection)

    def add(name, data):
        obj = bpy.data.objects.new(name, data)
        collection.objects.link(obj)
        return obj

    # The real receiving plane extends beyond the most distant camera ray.
    # A small emissive component softens the transition into the skylight.
    mesh = bpy.data.meshes.new('Continuous floor')
    mesh.from_pydata([(-600,-600,0),(600,-600,0),(600,600,0),(-600,600,0)], [], [(0,1,2,3)])
    ground = add('Ground | Blue grey', mesh)
    ground.location.z = floor-.002
    material = bpy.data.materials.new('Studio | Cool matte gradient')
    material.use_nodes = True
    nodes, links = material.node_tree.nodes, material.node_tree.links
    coords = nodes.new('ShaderNodeTexCoord')
    split = nodes.new('ShaderNodeSeparateXYZ')
    ramp = nodes.new('ShaderNodeValToRGB')
    coords.location, split.location, ramp.location = (-890,240), (-690,240), (-500,240)
    ramp.color_ramp.interpolation = 'EASE'
    low, high = ramp.color_ramp.elements
    low.color = (.38,.46,.55,1.)
    high.color = (.49,.61,.76,1.)
    ramp.color_ramp.elements.new(.45).color = (.66,.75,.84,1.)
    surface = nodes.get('Principled BSDF')
    surface.inputs['Roughness'].default_value = .79
    surface.inputs['Emission Strength'].default_value = .14
    links.new(coords.outputs['Window'], split.inputs[0])
    links.new(split.outputs['Y'], ramp.inputs['Fac'])
    for name in ('Base Color','Emission Color'):
        links.new(ramp.outputs['Color'], surface.inputs[name])
    mesh.materials.append(material)

    scene.world = bpy.data.worlds.new('Studio | Skylight')
    scene.world.color = (.44,.51,.62)
    # Opposing softboxes work as key and rim in either view. Vertical strips
    # put long highlights on the glass, mast rollers and hydraulic cylinders.
    for label, location, size, power, color in (
        ('Key', (8.6,-3.6,13.2), (7.6,6.5), 2350, (1.,.91,.79)),
        ('Rim', (-8.2,4.7,12.7), (5.4,5.8), 2050, (.79,.90,1.)),
        ('Left strip', (-3.,-8.8,5.8), (2.4,8.6), 690, (.86,.93,1.)),
        ('Right strip', (3.,8.6,6.8), (2.8,9.), 840, (1.,.95,.88)),
        ('Overhead', (-.5,0.,15.4), (8.,4.), 1050, (.94,.98,1.)),
    ):
        light = bpy.data.lights.new(label, 'AREA')
        light.shape = 'RECTANGLE'
        light.size, light.size_y = size
        light.energy, light.color = power, color
        lamp = add(label, light)
        lamp.location = location
        lamp.rotation_euler = (Vector((0.,0.,3.65))-lamp.location).to_track_quat('-Z','Y').to_euler()
    return add


def camera(add, name, direction, points, aspect):
    lens = bpy.data.cameras.new('ECH | '+name)
    lens.sensor_fit = 'VERTICAL'
    lens.sensor_height, lens.lens = 36., 78.
    cam = add('Camera | '+name, lens)
    cam.rotation_euler = (-Vector(direction)).to_track_quat('-Z','Y').to_euler()
    axes = np.asarray(cam.rotation_euler.to_matrix())
    local = points @ axes
    # Solve the perspective bounds for all actual vertices. Including depth
    # avoids clipping the near side of the long spreader or the rear wheels.
    half = .875 * lens.sensor_height/(2*lens.lens) * np.array([aspect,1.])
    limit = local[:,2:3]*half
    low = (local[:,:2]-limit).min(axis=0)
    high = (local[:,:2]+limit).max(axis=0)
    center = (high+low)*.5
    distance = ((high-low)/(2*half)).max()
    cam.location = axes @ np.array([*center,distance])
    return cam


def main():
    args = arguments()
    if not ASSET.is_file():
        raise FileNotFoundError(ASSET)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = 'METRIC'
    scene.unit_settings.scale_length = 1.
    points = import_handler(scene)
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU'
    scene.cycles.samples = args.samples
    scene.cycles.max_bounces = 5
    scene.cycles.use_denoising = True
    scene.render.resolution_percentage = 100
    scene.render.resolution_x, scene.render.resolution_y = args.width, args.height
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGB'
    scene.view_settings.view_transform = 'AgX'
    scene.view_settings.look = 'AgX - Medium High Contrast'
    add = studio(scene, float(points[:,2].min()))
    cameras = {name:camera(add, name, direction, points, args.width/args.height)
               for name,direction in VIEWS.items()}
    scene.camera = cameras['front']
    bpy.ops.object.select_all(action='DESELECT')
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == 'VIEW_3D':
                view = area.spaces.active
                view.region_3d.view_perspective = 'CAMERA'
                view.overlay.show_overlays = False
                view.shading.color_type = 'MATERIAL'
    if not args.no_blend:
        scene.render.filepath = '//ech_front.png'
        bpy.context.preferences.filepaths.save_version = 0
        bpy.ops.wm.save_as_mainfile(filepath=str(OUTPUT/'waisi_ech.blend'), compress=True)
    for name, cam in cameras.items():
        if args.view not in ('both',name):
            continue
        scene.camera = cam
        scene.render.filepath = str(OUTPUT/f'ech_{name}.png')
        bpy.ops.render.render(write_still=True)


if __name__ == '__main__':
    main()
