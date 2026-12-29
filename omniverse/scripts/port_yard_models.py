"""Session-only Waisi yard prototypes and batched, box-aligned number decals."""
from functools import lru_cache
from pathlib import Path

import numpy as np
from pxr import Usd, UsdGeom, Vt
from port_container_markings import DIGITS, HEIGHT, LIGHT_PAINT, glyphs, stencils, write_numbers
import sim2real_airs_camera as airs
from waigaoqiao_pavement_font import CHARACTER_ADVANCE, GRID_HEIGHT

ASSETS = Path(__file__).resolve().parents[1]/'assets/resource/container/SmartPort_Kit'
NUMBERS = '/World/ProductionYardNumbers/'
TYPES = {'FR':'flat_rack','FL':'flat_rack','RF':'reefer','RH':'reefer','TK':'tank',
         'OT':'open_top','DG':'dangerous'}
ISO = {'P':'flat_rack','R':'reefer','T':'tank','U':'open_top'}


def model_for(row, length):
    kind = str(row.get('containerType') or '').strip().upper()
    iso = str(row.get('isoCd') or '').strip().upper()
    model = TYPES.get(kind[-2:]) or TYPES.get(iso[-2:]) or ISO.get(iso[2:3]) or ISO.get(iso[:1])
    if not model:
        return ''
    return model+('_20ft' if length < 9 or model=='tank' else '_40ft')


def prepare_models(yard):
    inst = yard.inst
    stage = inst.GetPrim().GetStage()
    rel = inst.GetPrototypesRel()
    missing = {b.model for b in yard.boxes.values() if b.model} - yard.models.keys()
    for name in sorted(missing):
        asset = ASSETS/(name+'.usdc')
        if not asset.is_file():
            continue
        path = inst.GetPath().AppendChild(name)
        body = UsdGeom.Xform.Define(stage, path)
        body.GetPrim().GetReferences().AddReference(asset.as_posix())
        # Never expose the catalog sample's serial on a production model.
        original = body.GetPrim().GetChild('ContainerNumber')
        if original:
            original.SetActive(False)
        rel.AddTarget(path, Usd.ListPositionBackOfAppendList)
    if missing:
        targets = rel.GetTargets()
        yard.models = {p.name:i for i,p in enumerate(targets) if p.name in missing or p.name in yard.models}
        yard.distant = next((i for i,p in enumerate(targets) if p.name.endswith('_Distant')), len(yard.names))


def model_length(box):
    return 6.058 if box.proto < 6 or box.model == 'tank_20ft' else 12.192


def _airs_line(size, height):
    # Use the eleven number cells of the AIRS number + ISO line. Keep the
    # production atlas and leave the ISO area empty when printing just the ID.
    pitch = size * CHARACTER_ADVANCE / GRID_HEIGHT
    cells = np.arange(DIGITS) - (DIGITS - 1) / 2 + airs.NUMBER_OFFSET
    u = (cells[:, None] + [-.5, .5, .5, -.5]).ravel() * pitch
    v = np.tile([-.5, -.5, .5, .5], DIGITS) * height
    return np.column_stack((u, v))


@lru_cache(maxsize=64)
def _layout(model, length, height, base_length):
    """Physical metres, door at -Y. Keep the print pitch fixed on stretched bodies."""
    kind = model.rpartition('_')[0]
    stretch = length / base_length
    end = length / 2
    # The kit has dedicated plates for racks and tanks. The other doors
    # split the owner and serial around the right leaf's locking bar.
    door = stencils(20 if base_length < 9 else 40)[:4*DIGITS].copy()
    if kind == 'flat_rack':
        door += (-.67, .002 - .059, 2.487 - 1.997)
    elif kind == 'tank':
        door += (.565 - .67, .143 - .059, 1.955 - 1.997)
    door *= (1., stretch, height / HEIGHT)

    side = _airs_line(airs.SIDE_PRINT_SIZE, airs.SIDE_PRINT_SIZE)
    z = airs.RACK_HEIGHT if kind == 'flat_rack' else airs.SIDE_HEIGHT
    sides = [side @ [(0, sign, 0), (0, 0, 1)] +
             (sign * airs.SIDE_INK_X, -end + airs.SIDE_FROM_DOOR, z) for sign in (-1, 1)]
    offset, _ = airs.roof_mount(kind, stretch)
    if kind == 'tank':
        # Production may stretch the only available 20 ft tank frame.
        offset *= stretch
    roof = _airs_line(airs.ROOF_PRINT_SIZE, airs.ROOF_PRINT_HEIGHT) @ [(1, 0, 0), (0, 1, 0)]
    roof += (0, -end + offset, height + (airs.ROOF_Z - airs.DECK - HEIGHT))
    return np.vstack((door, *sides, roof))


def _print(stage, path, boxes, names, *, moving=False):
    xyz = np.stack([_layout(b.model, b.length, b.height, model_length(b)) for b in boxes])
    if moving:
        # The load parent supplies both pose and scale on the crane and truck.
        box, = boxes
        xyz /= (1., box.length / model_length(box), box.height / HEIGHT)
    else:
        angle = np.radians([b.yaw for b in boxes])
        along = np.column_stack((np.cos(angle), np.sin(angle), np.zeros(len(boxes))))
        up = np.broadcast_to([0., 0., 1.], along.shape)
        xyz = xyz @ np.stack((np.cross(along, up), along, up), axis=1)
        xyz += np.array([(b.x, b.y, b.bottom) for b in boxes])[:, None, :]
    faces = xyz.shape[1] // (4 * DIGITS)
    codes = [glyphs(b.number, b.model.startswith(('reefer','tank')) if b.model
                    else names[b.proto].endswith(LIGHT_PAINT))*faces for b in boxes]
    return write_numbers(stage, path, xyz, codes)


def print_load(stage, path, yard, box):
    if box.number:
        _print(stage, path+'/StockNumber', [box], yard.names, moving=True)


class StockNumbers:
    """One mesh per block. Hide decals with their instances, including after a lift."""
    def __init__(self, yard):
        self.attr = None
        self.path = NUMBERS+'Yard_'+yard.block
        self.hidden = frozenset()

    def publish(self, yard):
        stage = yard.inst.GetPrim().GetStage()
        boxes = [b for b in yard.boxes.values() if b.number]
        if not boxes:
            if self.attr:
                stage.RemovePrim(self.path)
                self.attr = None
            return
        self.slots = {b.slot:i for i,b in enumerate(boxes)}
        mesh = _print(stage, self.path, boxes, yard.names)
        self.attr = mesh.GetPrim().GetAttribute('primvars:st:indices')
        self.indices = np.asarray(self.attr.Get()).reshape(len(boxes),-1)
        self.hidden = frozenset()

    def hide(self, hidden):
        if not self.attr or self.hidden==hidden:
            return
        indices = self.indices.copy()
        for slot in hidden:
            if slot in self.slots:
                indices[self.slots[slot]].reshape(-1, 4)[:] = np.arange(4)
        self.attr.Set(Vt.IntArray.FromNumpy(indices.ravel()))
        self.hidden = frozenset(hidden)
