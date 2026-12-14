"""Export the Waisi RTG_220 CAD meshes for the Sim2Real browser viewer.

Run with an OpenUSD-capable Python. The export reads the working model reference
from waisi.usda and applies the same 20-foot spreader fit as the Waisi runtime.
"""

from array import array
import gzip
from hashlib import sha256
import json
from pathlib import Path
from struct import pack
import sys

from pxr import Sdf, Usd, UsdGeom

from waigaoqiao_rtg220_lock_fit import fit_lock_heads, separate_lock_shanks


OMNIVERSE = Path(__file__).resolve().parents[1]
WAISI = OMNIVERSE / 'scenes' / 'waisi.usda'
SHORT_SPREADER = WAISI.with_name('rtg220_spreader_20ft.usdc')
DESTINATION = OMNIVERSE / 'web' / 'smartport-sim2real-rtg220.bin'
OPERATING = '/World/SurveyYardRTGs/RTG_4C/Operating'
SIGNATURE = b'RTG220V1'
# Mean sRGB colors of the CAD material albedo textures.
ALBEDO = {
    'RTG_deep_cobalt_blue_steel': (38, 129, 229),
    'RTG_equipment_room_off_white': (163, 165, 159),
    'RTG_light_gray_upper_panels': (117, 128, 133),
    'RTG_photo_blue_slightly_worn': (36, 133, 229),
    'RTG_safety_yellow_rails': (229, 196, 36),
    'RTG_satin_black_machine_housings': (38, 38, 36),
    'RTG_wheel_rim_yellow': (250, 221, 80),
    'rtg_spreader_safety_yellow': (237, 199, 41),
    'rtg_spreader_twistlock_red': (229, 89, 66),
}


def color_for(material):
    name = material.GetName()
    if name in ALBEDO:
        return ALBEDO[name]
    color = material.GetChild('Principled_BSDF').GetAttribute('inputs:diffuseColor').Get()
    if color is None:
        raise ValueError(f'CAD material has no browser color {name}')
    # USD diffuse colors are linear, whereas the texture averages above are sRGB.
    return tuple(round(255 * (12.92 * c if c < .0031308 else 1.055 * c ** (1 / 2.4) - .055)) for c in color)


def coordinate(point, origin):
    """Rotate Waisi across/heading/up into Sim2Real gantry/trolley/up."""
    return point[1] - origin[1], origin[0] - point[0], point[2] - origin[2]


def mean(points):
    return tuple(sum(axis) / len(points) for axis in zip(*points))


def rope_ends(mesh):
    points = mesh.GetPointsAttr().Get()
    neighbors = [set() for _ in points]
    offset = 0
    indices = mesh.GetFaceVertexIndicesAttr().Get()
    for count in mesh.GetFaceVertexCountsAttr().Get():
        face = list(indices[offset:offset + count])
        for previous, current in zip(face[-1:] + face[:-1], face):
            neighbors[previous].add(current)
            neighbors[current].add(previous)
        offset += count

    remaining = set(range(len(points)))
    cables = []
    while remaining:
        queue = [min(remaining)]
        vertices = []
        while queue:
            vertex = queue.pop()
            if vertex in remaining:
                remaining.remove(vertex)
                vertices.append(points[vertex])
                queue.extend(neighbors[vertex])
        if len(vertices) != 12:
            raise ValueError('Unexpected CAD rope topology')
        vertices.sort(key=lambda point: point[2])
        cables.append((mean(vertices[6:]), mean(vertices[:6])))
    if len(cables) != 8:
        raise ValueError('Unexpected number of CAD hoist strands')
    return cables


def pack_mesh(mesh, points, origin, positions, indices, batches, part, materials):
    unique = {}
    lookup = []
    for point in points:
        value = tuple(round(component * 1000) for component in coordinate(point, origin))
        if value not in unique:
            unique[value] = len(positions) // 3
            positions.extend(value)
        lookup.append(unique[value])

    assigned = {}
    faces_by_material = {}
    for child in mesh.GetPrim().GetAllChildren():
        subset = UsdGeom.Subset(child)
        if not subset:
            continue
        targets = subset.GetPrim().GetRelationship('material:binding').GetTargets()
        if not targets:
            raise ValueError(f'Unbound CAD material subset {subset.GetPath()}')
        material = materials.GetChild(targets[0].name)
        color = color_for(material)
        faces_by_material.setdefault(color, [])
        for face in subset.GetIndicesAttr().Get():
            assigned[face] = color

    source = mesh.GetFaceVertexIndicesAttr().Get()
    offset = 0
    for face, count in enumerate(mesh.GetFaceVertexCountsAttr().Get()):
        corners = [lookup[source[i]] for i in range(offset, offset + count)]
        triangles = faces_by_material[assigned[face]]
        # The CAD export contains triangles and convex quads.
        for second, third in zip(corners[1:-1], corners[2:]):
            triangle = (corners[0], second, third)
            if len(set(triangle)) == 3:
                triangles.extend(triangle)
        offset += count
    for color, triangles in faces_by_material.items():
        if triangles:
            batches.append({'part': part, 'color': color, 'start': len(indices), 'count': len(triangles)})
            indices.extend(triangles)


def export():
    layer = Sdf.Layer.FindOrOpen(str(WAISI))
    mounted = layer.GetPrimAtPath(OPERATING)
    reference, = mounted.referenceList.GetAddedOrExplicitItems()
    stage = Usd.Stage.Open(Sdf.ComputeAssetPathRelativeToLayer(layer, reference.assetPath))
    rig = stage.GetPrimAtPath(reference.primPath)
    spreader = rig.GetChild('Spreader')
    datum = spreader.GetAttribute('smartPort:contactDatum').Get()
    cables = rope_ends(UsdGeom.Mesh(rig.GetChild('Ropes')))
    upper_origin = (datum[0], datum[1], mean([top for top, _ in cables])[2])
    lower_origin = (datum[0], datum[1], mean([bottom for _, bottom in cables])[2])

    body = UsdGeom.Mesh(spreader.GetChild('Body'))
    short = Usd.Stage.Open(str(SHORT_SPREADER))
    endpoint = short.GetDefaultPrim()
    long_points = body.GetPointsAttr().Get()
    short_points = endpoint.GetAttribute('smartPort:shortPoints').Get()
    digest = endpoint.GetAttribute('smartPort:longPointsSHA256').Get()
    if sha256(memoryview(long_points)).hexdigest() != digest or len(short_points) != len(long_points):
        raise ValueError('The Waisi CAD operating mesh and 20-foot endpoint differ')
    short_points = fit_lock_heads(body, short_points, 20, datum)
    separate_lock_shanks(body, long_points, datum)

    positions = array('h')
    indices = array('I')
    batches = []
    materials = rig.GetChild('Materials')
    for name, part, origin in [('Structure', 'gantry', (0., 0., 0.)),
                               ('Tires', 'gantry', (0., 0., 0.)), ('Trolley', 'trolley', upper_origin)]:
        mesh = UsdGeom.Mesh(rig.GetChild(name))
        pack_mesh(mesh, mesh.GetPointsAttr().Get(), origin, positions, indices, batches, part, materials)
    pack_mesh(body, short_points, lower_origin, positions, indices, batches, 'spreader', materials)

    metadata = {
        'source': 'waisi/RTG_220',
        'positionCount': len(positions),
        'indexCount': len(indices),
        'batches': batches,
        'ropes': [[coordinate(top, upper_origin), coordinate(bottom, lower_origin)] for top, bottom in cables],
        'ropeContactHeight': lower_origin[2] - datum[2],
        'anchorHeight': upper_origin[2],
    }
    info = json.dumps(metadata, separators=(',', ':')).encode('utf-8')
    if sys.byteorder != 'little':
        positions.byteswap()
        indices.byteswap()
    vertices = positions.tobytes()
    packed = b''.join((SIGNATURE, pack('<I', len(info)), info, bytes(-len(info) % 4),
                       vertices, bytes(-len(vertices) % 4), indices.tobytes()))
    DESTINATION.write_bytes(gzip.compress(packed, mtime=0))
    print(f'{DESTINATION.name}  {len(positions) // 3:,} vertices  {len(indices) // 3:,} triangles  '
          f'{DESTINATION.stat().st_size:,} bytes')


if __name__ == '__main__':
    export()
