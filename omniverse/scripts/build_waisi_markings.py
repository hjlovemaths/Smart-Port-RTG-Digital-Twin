"""Bake Waisi and the RTG220 crop after the stock, parking and pavement layers."""
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from pxr import Gf, Sdf, Usd, UsdGeom

import port_container_markings as marks


SCENES = marks.ATLAS.parent
SITE = '/World/Sim2Real'
YARDS = '/World/PortPopulation/Yards'
TIME = Usd.TimeCode.Default()


def door_print(font, ink, size):
    """Illustrative paint, including a sample capacity table for the model class."""
    tile = Image.new('RGBA', (512, 576))
    draw = ImageDraw.Draw(tile)
    white, navy = '#ebece4', '#202d39'

    def text(x, y, value, px, color=ink):
        draw.text((x, y), value, font=font.font_variant(size=px), anchor='mm', fill=color)

    # Service badge, inspection plate and a triangular electrical warning.
    draw.rounded_rectangle((119, 85, 207, 169), radius=3, fill=white)
    draw.polygon([(132,111),(162,91),(194,111),(184,111),(162,100),(142,111)], fill=navy)
    text(163, 125, 'SP', 29, navy)
    text(163, 149, 'SMART PORT', 11, navy)
    text(163, 160, 'CONTAINER', 8, navy)
    draw.polygon([(164,261),(190,310),(138,310)], fill=navy)
    draw.polygon([(164,269),(183,306),(145,306)], fill='#ffce34')
    draw.polygon([(164,279),(157,294),(163,293),(162,301),(171,288),(165,290),(169,279)], fill=navy)
    draw.rectangle((41,298,79,356), fill='#a6a8a2', outline=navy, width=2)
    text(60, 308, 'CSC', 10, navy)
    for y in range(319, 351, 5):
        draw.line((46, y, 74, y), fill=navy)

    text(435, 149, size, 25)
    tare = {'22G1': 2260, '42G1': 3700, '45G1': 3900}[size]
    for y, label, kg in ((244, 'MAX. GROSS', 32500), (288, 'TARE', tare), (332, 'NET', 32500-tare)):
        text(348, y, label, 11)
        text(449, y, f'{kg:,}  KGS', 13)
        text(449, y+14, f'{round(kg*2.20462):,}  LBS', 11)
    text(348, 372, 'CU. CAP.', 11)
    text(449, 372, {'22G1': '33.2', '42G1': '67.7', '45G1': '76.4'}[size] + '  M³', 13)
    return tile


def atlas():
    font = ImageFont.truetype(next(str(p) for p in map(Path, (
        'C:/Windows/Fonts/arialbd.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'
    )) if p.is_file()), 112)
    sheet = Image.new('RGBA', (marks.COLUMNS * 96, 8 * 144))
    for row, color in enumerate(('#fffdf2', '#131e25')):
        for k, c in enumerate(marks.GLYPHS + '0123456789'):
            tile = Image.new('RGBA', (96, 144), color + '00')
            if c != ' ':
                mask = Image.new('L', (160, 160))
                ImageDraw.Draw(mask).text((80, 80), c, font=font, fill=255, anchor='mm')
                mask = mask.crop(mask.getbbox())
                framed = k >= len(marks.GLYPHS)
                w, h = (53, 89) if framed else (31 if c in 'I.' else 67, 105)
                if c in '-_.':
                    h = 15
                tile.paste(color, ((96-w)//2, (144-h)//2, (96+w)//2, (144+h)//2),
                           mask.resize((w, h), Image.Resampling.LANCZOS))
                if framed:
                    ImageDraw.Draw(tile).rectangle((7, 9, 88, 134), outline=color, width=5)
            sheet.paste(tile, (k % marks.COLUMNS * 96, (row * 2 + k // marks.COLUMNS) * 144))
        for i, size in enumerate(('22G1', '42G1', '45G1')):
            sheet.paste(door_print(font, color, size), ((3*row+i)*512, 576))
    sheet.save(marks.ATLAS)


def layer():
    stage = Usd.Stage.CreateInMemory()
    stage.OverridePrim('/World')
    UsdGeom.Scope.Define(stage, marks.ROOT)
    marks.material(stage)
    return stage


def field(stage, path, entries):
    points, codes, slots, dark = [], [], [], []
    for slot, serial, pose, model in entries:
        feet = int(model[1:3])
        matrix = np.asarray(pose)
        points.append(marks.stencils(feet) @ matrix[:3, :3] + matrix[3, :3])
        dark.append(model.endswith(marks.LIGHT_PAINT))
        codes.append(marks.artwork(marks.demo_number(serial), dark[-1], feet))
        slots.append(slot)
    prim = marks.write_numbers(stage, path, points, codes).GetPrim()
    prim.CreateAttribute('marking:slots', Sdf.ValueTypeNames.IntArray).Set(slots)
    prim.CreateAttribute('marking:dark', Sdf.ValueTypeNames.BoolArray).Set(dark)
    return prim


def inventory(inst):
    ids = inst.GetIdsAttr().Get()
    targets = inst.GetPrototypesRel().GetTargets()
    poses = inst.ComputeInstanceTransformsAtTime(TIME, TIME, applyMask=UsdGeom.PointInstancer.IgnoreMask)
    hidden = set(inst.GetInvisibleIdsAttr().Get() or ())
    for i, (pose, index) in enumerate(zip(poses, inst.GetProtoIndicesAttr().Get())):
        key = ids[i] if ids else i
        if key not in hidden:
            yield key, pose, targets[index].name


def slot_frames(record):
    # A 40 ft box spans two odd bays. Mark their outer corners once, keeping
    # the common centre seam available for two independent 20 ft placements.
    along = np.array(record.GetAttribute('iecs:yardAxisEastNorth').Get())
    across = np.array([along[1], -along[0]])
    rows = np.array(record.GetAttribute('iecs:stackRowCenters').Get())
    for n, center in zip(record.GetAttribute('iecs:bayNumbers').Get(),
                         record.GetAttribute('iecs:bayCentersENU').Get()):
        if n % 2:
            for row in rows:
                frame = np.eye(4)
                frame[0, :2], frame[1, :2] = across, along
                frame[3, :2] = row[:2] + along * ((np.array(center) - row[:2]) @ along)
                frame[3, 2] = row[2] + .008
                yield frame, 3.12


def corners(stage, path, frames):
    # Ls have a narrow charcoal keyline on concrete. Each leg stays outside
    # the footprint so the paint is visible even with a box on the slab.
    blocks = []
    for pose, end in frames:
        for sx in (-1, 1):
            for sy in (-1, 1):
                sign = np.array([sx, sy, 1])
                turn = 1 if sx == sy else -1
                for width, dz in ((.105, 0), (.065, .002)):
                    x, y, r = 1.268, end, width / 2
                    for a, b, c, d in ((x - .43, y-r, x+r, y+r), (x-r, y-.46, x+r, y-r)):
                        quad = np.array([(a,b,dz), (c,b,dz), (c,d,dz), (a,d,dz)])[::turn] * sign
                        blocks.append(quad @ pose[:3, :3] + pose[3, :3])
    if blocks:
        mesh = marks.quads(stage, path, blocks)
        ink = [( .027, .032, .030)] * 2 + [(.97, .68, .025)] * 2
        mesh.CreateDisplayColorPrimvar(UsdGeom.Tokens.uniform).Set(ink * (len(blocks)//4))


def bake():
    atlas()
    source = Usd.Stage.Open(str(SCENES / 'waisi.usda'))
    # Rebuild from the original, weathered stock even on a repeated invocation.
    source.MuteLayer(str(SCENES / 'waisi_markings.usdc'))
    stage = layer()
    from waisi_container_doors import rebuild
    from waisi_roof_paint import coat_roof
    painted_sizes = set()
    source.GetSessionLayer().subLayerPaths.insert(0, stage.GetRootLayer().identifier)
    with Usd.EditContext(source, stage.GetRootLayer()):
        for model in source.GetPrimAtPath('/World/PortPopulation/Models').GetAllChildren():
            if model.GetName().startswith(('C20_', 'C40_')):
                feet = int(model.GetName()[1:3])
                mesh = UsdGeom.Mesh(model)
                rebuild(mesh, feet)
                coat_roof(mesh, feet, None if feet in painted_sizes else SCENES / 'waisi_environment')
                painted_sizes.add(feet)
    source.GetSessionLayer().subLayerPaths.clear()
    cache = UsdGeom.XformCache()
    yards = sorted(source.GetPrimAtPath(YARDS).GetChildren(), key=lambda p: p.GetName())
    for i, yard in enumerate(yards, 1):
        path = marks.ROOT + '/' + yard.GetName()
        base = i * 10000
        if yard.GetName() == 'Yard_4C':
            crop_base = base
        prim = field(stage, path, ((key, base + key, pose, model)
                                   for key, pose, model in inventory(UsdGeom.PointInstancer(yard))))
        prim.CreateAttribute('marking:serialBase', Sdf.ValueTypeNames.Int).Set(base)
        UsdGeom.Xformable(prim).AddTransformOp().Set(cache.GetLocalToWorldTransform(yard))
        record = source.GetPrimAtPath('/World/PortMapData/' + yard.GetName())
        corners(stage, path + '_Corners', slot_frames(record))

    # The auxiliary lots have no IECS slot records. Their ground tiers supply
    # the exact local footprint, including the rotated rows on the south apron.
    extra = [source.GetPrimAtPath('/World/WaisiSouth/VisualCargo')]
    west = source.GetPrimAtPath('/World/WaisiWest')
    if west:
        extra.extend(p.GetChild('VisualStacks') for p in west.GetChildren())
    base = 850000
    for i, obj in enumerate(filter(bool, extra)):
        path = marks.ROOT + f'/Lot_{i:02}'
        items = list(inventory(UsdGeom.PointInstancer(obj)))
        world = np.asarray(cache.GetLocalToWorldTransform(obj))
        field(stage, path, ((key, base + key, np.asarray(pose) @ world, model) for key, pose, model in items))
        corners(stage, path + '_Corners', ((np.asarray(pose) @ world, 3.12 if model.startswith('C20') else 6.18)
                                           for _, pose, model in items if pose[3][2] < .1))
        base += len(items)

    for i, ship in enumerate(source.GetPrimAtPath('/World/PortPopulation/Berths').GetChildren()):
        entries = []
        for box in Usd.PrimRange(ship.GetChild('Model')):
            if not box.HasAttribute('ship:location') or UsdGeom.Imageable(box).ComputeVisibility() == 'invisible':
                continue
            pose = cache.ComputeRelativeTransform(box, ship)[0]
            floor = Gf.Matrix4d().SetTranslate(Gf.Vec3d(0, 0, -marks.HEIGHT / 2)) * pose
            model = box.GetMetadata('references').GetAppliedItems()[0].primPath.name
            entries.append((int(box.GetAttribute('ship:location').Get()), 900000+i*10000+len(entries), floor, model))
        stage.OverridePrim(ship.GetPath())
        field(stage, str(ship.GetPath()) + '/ContainerNumbers', entries)

    mount = '/World/Box_1C46_Row03/UpperFittings'
    stage.OverridePrim(mount)
    # The legacy 1C box is a single world-space export. Keep its surveyed
    # lock-hole transforms and use the refreshed ISO shell in that local frame.
    for name in ('/World/Box_1C46_Row03/Row_03_001', mount + '/TopCornerCastings'):
        stage.OverridePrim(name).CreateAttribute('visibility', Sdf.ValueTypeNames.Token).Set('invisible')
    stage.DefinePrim(mount + '/Body', 'Mesh').GetReferences().AddInternalReference(
        '/World/PortPopulation/Models/C40_weathered_blue')
    marks.number_box(stage, mount, marks.demo_number(860000), 40, 'blue')
    for feet in (20, 40):
        practice = f'/World/STSOperationCargo/Vessel_01/ISO_{feet}ft'
        if source.GetPrimAtPath(practice):
            stage.OverridePrim(practice)
            marks.number_box(stage, practice, marks.demo_number(860000 + feet), feet, 'blue')
    stage.GetRootLayer().Export(str(SCENES / 'waisi_markings.usdc'))
    bake_crop(source, crop_base, stage.GetRootLayer())


def bake_crop(source, base, doors):
    from build_sim2real_rtg220_yard import HALF_LENGTH, HALF_WIDTH, LOAD_ID

    crop = Usd.Stage.Open(str(SCENES / 'sim2real_rtg220_yard_base.usda'))
    stage = layer()
    stage.OverridePrim(SITE + '/Load')
    stage.OverridePrim(SITE + '/Yard')
    inst = UsdGeom.PointInstancer.Get(crop, SITE + '/Yard/StackedContainers')
    field(stage, SITE + '/Yard/ContainerNumbers',
          ((key, base + key, pose, model) for key, pose, model in inventory(inst)))
    original = UsdGeom.PointInstancer.Get(source, YARDS + '/Yard_4C')
    model = next(model for k, _, model in inventory(original) if k == LOAD_ID)
    # The crop references the original stock asset directly, bypassing Waisi.
    for path, name in [(target, target.name) for target in inst.GetPrototypesRel().GetTargets()] + [
            (Sdf.Path(SITE + '/Load/Model'), model)]:
        stage.OverridePrim(path)
        if not Sdf.CopySpec(doors, '/World/PortPopulation/Models/' + name, stage.GetRootLayer(), path):
            raise RuntimeError(f'Failed to copy the door geometry to {path}')
    marks.number_box(stage, SITE + '/Load', marks.demo_number(base + LOAD_ID), 20, model)
    inverse = np.asarray(UsdGeom.Xformable(crop.GetPrimAtPath(SITE)).GetLocalTransformation().GetInverse())
    slots = slot_frames(source.GetPrimAtPath('/World/PortMapData/Yard_4C'))
    frames = ((frame @ inverse, end) for frame, end in slots)
    corners(stage, SITE + '/Yard/SlotCorners', ((f, end) for f, end in frames
            if abs(f[3, 0]) < HALF_WIDTH - 1.3 and abs(f[3, 1]) < HALF_LENGTH - end))
    stage.GetRootLayer().Export(str(SCENES / 'sim2real_rtg220_markings.usdc'))


if __name__ == '__main__':
    bake()
