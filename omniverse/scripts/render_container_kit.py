"""Run in Blender's background mode after build_container_kit.py.

Renders local previews from the actual USD meshes, then packages editable,
asset-marked collections. Pass -- --reuse to reuse existing PNGs.
"""
from itertools import product
import json
import math
from pathlib import Path
import sys

import bpy
from mathutils import Vector
import numpy as np
from pxr import Usd, UsdGeom

KIT = Path(__file__).resolve().parents[1] / 'assets/resource/container/SmartPort_Kit'
ITEMS = json.loads((KIT/'catalog.json').read_text(encoding='utf-8'))
WIDTH, HEIGHT = 1120,760
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = 'CYCLES'
scene.cycles.samples = 16
scene.cycles.max_bounces = 4
scene.cycles.use_denoising = True
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = 'PNG'
scene.render.image_settings.color_mode = 'RGB'
scene.world = bpy.data.worlds.new('Daylight')
scene.world.color = (.69,.77,.89)
scene.view_settings.view_transform = 'AgX'
scene.view_settings.look = 'AgX - Medium High Contrast'
scene.unit_settings.system = 'METRIC'


def material(name, rgb, metal=.04, rough=.57):
    if name in bpy.data.materials:
        return bpy.data.materials[name]
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = (*rgb,1.)
    if mat.node_tree is None:
        mat.use_nodes = True
    node = mat.node_tree.nodes.get('Principled BSDF')
    node.inputs['Base Color'].default_value = (*rgb,1)
    node.inputs['Metallic'].default_value = metal
    node.inputs['Roughness'].default_value = rough
    return mat


def asset(item):
    stage = Usd.Stage.Open(str(KIT/item['file']))
    coll = bpy.data.collections.new(item['name'])
    coll.asset_mark()
    coll.use_fake_user = True
    coll.asset_data.description = item['name']+'  /  '+item['number']
    for key in ('Smart Port','Container',item['type'],str(item['size'])+'ft'):
        coll.asset_data.tags.new(key)
    coll['containerNo'] = item['number']
    coll['containerSizeFt'] = item['size']
    coll['category'] = item['type']
    coll['openingCenters'] = np.asarray(stage.GetDefaultPrim().GetAttribute(
        'smartPort:openingCenters').Get()).ravel().tolist()
    for prim in stage.Traverse():
        if not prim.IsA(UsdGeom.Mesh):
            continue
        mesh = UsdGeom.Mesh(prim)
        group = prim.GetParent().GetName()
        data = bpy.data.meshes.new(item['id']+'.'+group)
        points = np.asarray(mesh.GetPointsAttr().Get())
        indices = np.asarray(mesh.GetFaceVertexIndicesAttr().Get())
        counts = np.asarray(mesh.GetFaceVertexCountsAttr().Get())
        faces = [f.tolist() for f in np.split(indices,np.cumsum(counts)[:-1])]
        data.from_pydata(points.tolist(), [], faces)
        if group == 'TankShell':
            data.shade_smooth()
        color = prim.GetName()[2:]
        rgb = tuple(mesh.GetDisplayColorAttr().Get()[0])
        shader = stage.GetPrimAtPath('/Container/Looks/Paint_'+color+'/Preview')
        data.materials.append(material('SP.'+color,rgb,
                                      shader.GetAttribute('inputs:metallic').Get(),
                                      shader.GetAttribute('inputs:roughness').Get()))
        obj = bpy.data.objects.new(group+' · '+color,data)
        if group in {'ColdChain','ContainerNumber','DoorPrint','WarningBands','HazardPlacards'}:
            obj.visible_shadow = False
        coll.objects.link(obj)
    return coll


def instance(coll, location=(0,0,0)):
    obj = bpy.data.objects.new(coll.name,None)
    obj.instance_type = 'COLLECTION'
    obj.instance_collection = coll
    obj.empty_display_size = .33
    obj.location = location
    scene.collection.objects.link(obj)
    return obj


def camera(position, target, span):
    cam.location = Vector(position)
    cam.rotation_euler = (Vector(target)-cam.location).to_track_quat('-Z','Y').to_euler()
    cam.data.ortho_scale = span
    bpy.context.view_layer.update()


def render(path, w, h):
    scene.render.resolution_x,scene.render.resolution_y = w,h
    scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)


def single(item, coll):
    output = KIT/item['preview']
    if not ('--reuse' in sys.argv and output.exists()):
        obj = instance(coll)
        # Face the refrigerated case's service end toward the same key light.
        if item['type']=='reefer':
            obj.rotation_euler.z = math.pi
        angle = {'open_top':12.6, 'flat_rack':7.8}.get(item['type'],5.25)
        target = Vector((0,0,item['dimensions'][2]*.5))
        view = Vector((8,-6.15,angle))
        camera(target+view,target,8.)
        local = cam.matrix_world.inverted()
        corners = [local @ (target+Vector(np.array(item['dimensions'])*signs*.5))
                   for signs in product((-1,1),repeat=3)]
        dx,dy,_ = np.ptp(np.array(corners),axis=0)
        cam.data.ortho_scale = 1.115*max(dx,dy*WIDTH/HEIGHT)
        render(output,WIDTH,HEIGHT)
        bpy.data.objects.remove(obj,do_unlink=True)
    with bpy.context.temp_override(id=coll):
        bpy.ops.ed.lib_id_load_custom_preview(filepath=str(output))


def save_library(collections):
    for item,coll in zip(ITEMS,collections):
        instance(coll,item['position'])
    camera((18,-26,24),(0,1.6,1),35.)
    # The neutral studio is available for renders, unobtrusive when editing.
    for obj in (cam,ground,sun):
        obj.hide_set(True)
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type=='VIEW_3D':
                view = area.spaces.active
                view.shading.color_type = 'MATERIAL'
                view.shading.light = 'STUDIO'
                view.shading.show_cavity = True
                view.overlay.show_overlays = False
                view.region_3d.view_rotation = cam.rotation_euler.to_quaternion()
                view.region_3d.view_distance = 33.
                view.region_3d.view_location = (0,1.6,1.)
                view.region_3d.view_perspective = 'ORTHO'
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(KIT/'SmartPort_Containers.blend'),compress=True)


def overview(collections):
    """A second camera setup for a full-size, same-scale 20 ft comparison."""
    for obj in list(scene.objects):
        if obj.instance_type=='COLLECTION':
            obj.hide_render = True
    # Camera-facing labels are rendered only on the contact sheet. Keep the
    # saved asset library independent from presentation fonts and lighting.
    font_dir = Path('C:/Windows/Fonts')
    chinese = font_dir/'msyhbd.ttc'
    english = font_dir/'seguisb.ttf'
    cn = bpy.data.fonts.load(str(chinese)) if chinese.exists() else None
    en = bpy.data.fonts.load(str(english)) if english.exists() else bpy.data.fonts[0]
    navy,teal = (.009,.028,.055),(.004,.165,.173)
    camera((32,-24,23.295),(0,0,1.295),22.45)
    ground.data.materials.clear()
    ground.data.materials.append(material('Paper',(.94,.99,1.04),0.,.93))

    def label(text, x, y, height, font, rgb=navy, align='CENTER'):
        curve = bpy.data.curves.new('Legend',type='FONT')
        curve.body = text
        curve.font = font
        curve.align_x = align
        curve.align_y = 'CENTER'
        curve.space_character = 1.08
        obj = bpy.data.objects.new('Legend',curve)
        scene.collection.objects.link(obj)
        bpy.context.view_layer.update()
        curve.size = height/obj.dimensions.y
        obj.matrix_world = cam.matrix_world.copy()
        obj.location = cam.matrix_world @ Vector((x,y,-3.))
        obj.visible_shadow = obj.visible_diffuse = obj.visible_glossy = False
        mat = material('Lettering.'+str(rgb),(0.,0.,0.))
        tree = mat.node_tree
        ink = tree.nodes.new('ShaderNodeEmission')
        ink.inputs[0].default_value = (*rgb,1.)
        tree.links.new(ink.outputs[0],tree.nodes.get('Material Output').inputs[0])
        curve.materials.append(mat)

    label('集装箱素材库' if cn else 'CONTAINER LIBRARY',-10.32,6.62,.478,cn or en,align='LEFT')
    label('SMART PORT     /     20 FT',10.32,6.61,.265,en,teal,'RIGHT')
    names = ['DRY','REEFER','DANGEROUS GOODS','TANK','OPEN TOP','FLAT RACK']
    for i,(coll,name) in enumerate(zip(collections,names)):
        x,y = (i%3-1)*7.18, 3.055 - 6.625*(i//3)
        offset = y * math.hypot(10,5.5)/5.5
        obj = instance(coll,(.6*x-.8*offset,.8*x+.6*offset,0))
        if ITEMS[i]['type']=='reefer':
            obj.rotation_euler.z = math.pi
        if cn:
            label(ITEMS[i]['name'].split(' · ')[0],x,y-2.96,.29,cn)
        label(name,x,y-3.37,.139 if cn else .24,en,teal)
    scene.cycles.samples = 24
    render(KIT/'Overview.png',1920,1280)


def verify_library():
    bpy.ops.wm.open_mainfile(filepath=str(KIT/'SmartPort_Containers.blend'), load_ui=False)
    ready = [coll for coll in bpy.data.collections if coll.asset_data]
    assert len(ready)==len(ITEMS)
    assert {coll['containerNo'] for coll in ready} == {item['number'] for item in ITEMS}
    assert all(coll.objects and coll.preview and coll.preview.image_size[0] for coll in ready)
    assert not bpy.data.libraries
    assert not any(image.filepath and not image.packed_file for image in bpy.data.images)
    assert {o.instance_collection for o in bpy.context.scene.objects
            if o.instance_type=='COLLECTION'} == set(ready)
    print('Verified',len(ready),'Blender assets, instances and thumbnails')


(KIT/'previews').mkdir(exist_ok=True)
bpy.ops.object.light_add(type='SUN',location=(4,-4,9))
sun = bpy.context.object
sun.rotation_euler = Vector((-2.7,4.35,-7.7)).to_track_quat('-Z','Y').to_euler()
sun.data.energy = 3.75
sun.data.angle = .38
sun.data.color = (1.,.94,.85)
bpy.ops.object.camera_add()
cam = bpy.context.object
scene.camera = cam
cam.data.type = 'ORTHO'
bpy.ops.mesh.primitive_plane_add(size=200,location=(0,0,-.003))
ground = bpy.context.object
ground.name = 'Studio'
ground.data.materials.append(material('Backdrop',(.63,.67,.714),0,.88))
collections = []
for item in ITEMS:
    print('Rendering',item['id'],flush=True)
    coll = asset(item)
    single(item,coll)
    collections.append(coll)
save_library(collections)
overview(collections)
verify_library()
