"""World-space, camera-facing elapsed seconds for the Waisi AIVs."""

from functools import lru_cache
from math import cos, sin

import numpy as np
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt

from waigaoqiao_pavement_font import text_width


# Closed contours in a 60 x 100 grid. The counters are separate closed
# loops. There is no face spanning the interior of any stroke or counter.
def _octagon(x, y, w, h, b):
    return [(x+b, y), (x+w-b, y), (x+w, y+b), (x+w, y+h-b),
            (x+w-b, y+h), (x+b, y+h), (x, y+h-b), (x, y+b)]


_TOP = _octagon(17, 58, 26, 25, 5)
_BOTTOM = _octagon(17, 17, 26, 25, 5)
_GLYPHS = {
    '0': [_octagon(0, 0, 60, 100, 13), _octagon(17, 17, 26, 66, 5)],
    '1': [[(7, 0), (53, 0), (53, 16), (39, 16), (39, 100), (23, 100),
           (5, 82), (5, 65), (13, 65), (22, 74), (22, 16), (7, 16)]],
    '2': [[(0, 0), (60, 0), (60, 17), (17, 17), (17, 36), (22, 41),
           (48, 41), (60, 53), (60, 88), (48, 100), (12, 100), (0, 88),
           (0, 71), (17, 71), (17, 78), (22, 83), (38, 83), (43, 78),
           (43, 63), (38, 58), (12, 58), (0, 46)]],
    '3': [[(12, 0), (48, 0), (60, 12), (60, 41), (51, 50), (60, 59),
           (60, 88), (48, 100), (12, 100), (0, 88), (0, 72), (17, 72),
           (17, 78), (22, 83), (38, 83), (43, 78), (43, 63), (38, 58),
           (20, 58), (20, 42), (38, 42), (43, 37), (43, 22), (38, 17),
           (22, 17), (17, 22), (17, 28), (0, 28), (0, 12)]],
    '4': [[(33, 0), (50, 0), (50, 22), (60, 22), (60, 39), (50, 39),
           (50, 100), (32, 100), (0, 42), (0, 22), (33, 22)],
          [(15, 39), (34, 39), (34, 62), (24, 62), (15, 48)]],
    '5': [[(12, 0), (48, 0), (60, 12), (60, 47), (48, 59), (17, 59),
           (17, 83), (60, 83), (60, 100), (0, 100), (0, 42), (38, 42),
           (43, 37), (43, 22), (38, 17), (22, 17), (17, 22), (17, 29),
           (0, 29), (0, 12)]],
    '6': [[(12, 0), (48, 0), (60, 12), (60, 47), (49, 58), (17, 58),
           (17, 78), (22, 83), (38, 83), (43, 78), (43, 71), (60, 71),
           (60, 88), (48, 100), (12, 100), (0, 88), (0, 12)], _BOTTOM],
    '7': [[(10, 0), (28, 0), (60, 80), (60, 100), (0, 100), (0, 70),
           (17, 70), (17, 83), (41, 83), (10, 7)]],
    '8': [[(12, 0), (48, 0), (60, 12), (60, 41), (51, 50), (60, 59),
           (60, 88), (48, 100), (12, 100), (0, 88), (0, 59), (9, 50),
           (0, 41), (0, 12)], _BOTTOM, _TOP],
}
_GLYPHS['9'] = [[(60-x, 100-y) for x, y in ring] for ring in _GLYPHS['6']]


@lru_cache(maxsize=10)
def _glyph(digit):
    """Miter each closed light tube once. Shared corners keep the joins sealed."""
    result = []
    for ring in _GLYPHS[digit]:
        xy = (np.asarray(ring, dtype=np.float32) - (30., 50.)) / 100.
        edges = np.roll(xy, -1, axis=0) - xy
        normal = np.column_stack((-edges[:, 1], edges[:, 0])) / np.linalg.norm(edges, axis=1, keepdims=True)
        join = normal + np.roll(normal, 1, axis=0)
        join /= np.sum(join * normal, axis=1, keepdims=True)
        result.append((xy, join))
    return result


@lru_cache(maxsize=256)
def _digits(text):
    """Six-sided light tube plus a narrow translucent band behind the tube."""
    rings = [(xy + ((idx - .5 * (len(text)-1)) * .76, 0.), join)
             for idx, digit in enumerate(text) for xy, join in _glyph(digit)]
    centre, joint = (np.concatenate(items) for items in zip(*rings))
    # Radius of the contour, then its depth towards the camera. The stepped
    # cross section gives the luminous face a blue bevel and a deep sidewall.
    profile = np.array([(-.020, .020), (.020, .020), (.035, .009), (.035, -.017),
                        (-.035, -.017), (-.035, .009), (-.053, -.022), (.053, -.022)])
    vertices = np.empty((len(profile), len(centre), 3), dtype=np.float32)
    vertices[:, :, :2] = centre + profile[:, None, :1] * joint
    vertices[:, :, 2] = profile[:, None, 1]
    return vertices, tuple(len(xy) for xy, _ in rings)


def _indices(rings, bands):
    """Index the circumference of each separate contour without bridging holes."""
    n = sum(rings)
    i = np.arange(n, dtype=np.int32)
    j = i + 1
    j[np.cumsum(rings) - 1] -= rings
    strips = np.column_stack((i, j, j+n, i+n))
    return Vt.IntArray.FromNumpy(np.concatenate([strips + k*n for k in range(bands)]).ravel())


def _mesh(stage, root, name, diffuse, emission, opacity=1.):
    mesh = UsdGeom.Mesh.Define(stage, root.AppendChild(name))
    UsdGeom.PrimvarsAPI(mesh).CreatePrimvar('doNotCastShadows', Sdf.ValueTypeNames.Bool).Set(True)
    mesh.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
    mesh.CreateDoubleSidedAttr(True)
    material = UsdShade.Material.Define(stage, mesh.GetPath().AppendChild('Paint'))
    shader = UsdShade.Shader.Define(stage, material.GetPath().AppendChild('Surface'))
    shader.CreateIdAttr('UsdPreviewSurface')
    shader.CreateInput('diffuseColor', Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*diffuse))
    shader.CreateInput('emissiveColor', Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*emission))
    shader.CreateInput('roughness', Sdf.ValueTypeNames.Float).Set(1.)
    if opacity < 1.:
        shader.CreateInput('opacity', Sdf.ValueTypeNames.Float).Set(opacity)
    shader.CreateOutput('surface', Sdf.ValueTypeNames.Token)
    material.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), 'surface')
    UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(material)
    return (mesh.CreatePointsAttr(), mesh.CreateExtentAttr(),
            mesh.CreateFaceVertexCountsAttr(), mesh.CreateFaceVertexIndicesAttr())


class FloatingSeconds:
    """Three reusable meshes per fleet. No timer prim is attached to an AIV asset."""

    def __init__(self, stage, layer, root_path):
        self.stage, self.layer = stage, layer
        self.root = Sdf.Path(root_path)
        self.meshes = None
        self.last = None
        self._sample = None
        self.rings = ()
        self._front_mounts = {}

    def _create(self):
        group = UsdGeom.Xform.Define(self.stage, self.root)
        group.SetResetXformStack(True)
        self.visibility = group.CreateVisibilityAttr(UsdGeom.Tokens.invisible)
        self.meshes = (
            _mesh(self.stage, self.root, 'Digits', (.45, .88, 1.), (1.2, 3.4, 4.5)),
            _mesh(self.stage, self.root, 'Outline', (.004, .12, .52), (0., .27, 1.3)),
            _mesh(self.stage, self.root, 'Halo', (.004, .09, .45), (.01, .20, .88), .36),
        )

    def hide(self):
        self._sample = None
        if self.last is not None:
            with Usd.EditContext(self.stage, self.layer):
                self.visibility.Set(UsdGeom.Tokens.invisible)
            self.last = None

    def pick(self, world_position):
        """Identify a Kit ray hit on a shared glyph mesh."""
        if self.last is None or world_position is None:
            return None
        point = Gf.Vec3d(*map(float, world_position))
        right, up, labels = self.last
        normal = Gf.Cross(right, up)
        # Kit has already hit a stroke. Resolve the combined mesh back to
        # its vehicle using the visible, non-overlapping billboard extents.
        for anchor, size, text, vehicle in labels:
            delta = point - anchor
            if (abs(Gf.Dot(delta, normal)) < .08
                    and abs(Gf.Dot(delta, right)) <= .5 * text_width(text, size) + .15 * size
                    and abs(Gf.Dot(delta, up)) <= .65 * size):
                return vehicle
        return None

    def _anchors(self, inspector, preview=None):
        scene = inspector.scene
        for key in (preview[0],) if preview else inspector.active:
            if key not in scene.trucks.vehicles:
                continue
            if preview:
                seconds = preview[1]
            else:
                timer = inspector.tracks[key]
                if not timer.reason or timer.wait_s < 1.:
                    continue
                seconds = timer.wait_s
            truck = scene.trucks.vehicles[key]
            # Use the same physical front shelf as the dispatch beacon. Never
            # swap ends on reversing or when the camera passes the vehicle.
            if key not in self._front_mounts:
                prim = truck.get('prim')
                attr = prim.GetAttribute('vehicle:beaconMountLocal') if prim else None
                self._front_mounts[key] = attr.Get() if attr else None
            mount = self._front_mounts[key]
            if mount is not None:
                x, y, _ = truck['pose'].Transform(mount)
            else:
                # Unmarked AIV models use the same 904 CAD-unit nose offset.
                x, y, _ = truck['floor']
                x += 6.1924 * cos(truck['heading'])
                y += 6.1924 * sin(truck['heading'])
            z = truck['floor'][2] + (2.591 if key in scene.loads else 0.)
            yield str(int(seconds)), Gf.Vec3d(x, y, z), key

    def tick(self, inspector, viewport, *, preview=None):
        if not viewport or inspector.scene is None:
            return self.hide()
        anchors = list(self._anchors(inspector, preview))
        if not anchors:
            return self.hide()
        camera = UsdGeom.Camera.Get(self.stage, viewport.camera_path)
        if not camera:
            return self.hide()
        # Use the current authored pose, including navigation changes pending
        # the next render, rather than a matrix from a previous video frame.
        view = camera.GetCamera(getattr(viewport, 'time', Usd.TimeCode.Default()))
        frame = view.transform
        width, height = getattr(viewport, 'resolution', (1920, 1080))
        window = view.frustum.GetWindow().GetSize()[0]
        if width <= 0 or height <= 0 or window <= 0:
            return self.hide()
        sample = (frame, width, height, window, view.projection, view.clippingRange.max, anchors)
        if sample == self._sample:
            return
        right, up, back = (frame.TransformDir(axis).GetNormalized() for axis in
                           (Gf.Vec3d.XAxis(), Gf.Vec3d.YAxis(), Gf.Vec3d.ZAxis()))
        eye = frame.ExtractTranslation()
        candidates = []
        for text, roof, vehicle in anchors:
            depth = Gf.Dot(eye - roof, back)
            if depth < 1. or depth >= view.clippingRange.max:
                continue
            pixels = width / window
            if view.projection == Gf.Camera.Perspective:
                pixels /= depth
            # Keep the number narrower than a parking bay at overview scale.
            size = min(1.85, 3.45 / text_width(text, 1.), max(.55, 42. / pixels))
            if size * pixels < 12.:
                continue
            anchor = roof + Gf.Vec3d(0., 0., .90 + .60 * size)
            delta = anchor - eye
            if view.projection == Gf.Camera.Perspective:
                depth = -Gf.Dot(delta, back)
                if depth < 1.:
                    continue
                pixels = width / window / depth
            x, y = Gf.Dot(delta, right) * pixels, Gf.Dot(delta, up) * pixels
            if abs(x) > width/2 + 40 or abs(y) > height/2 + 20:
                continue
            candidates.append((depth, anchor, size, text, x, y, pixels, vehicle))

        occupied, labels = [], []
        for _, anchor, size, text, x, y, pixels, vehicle in sorted(candidates, key=lambda c: c[0]):
            w, h = (text_width(text, size) * pixels + 4.)/2, (size * pixels + 4.)/2
            if any(abs(x-u) < w+a and abs(y-v) < h+b for u, v, a, b in occupied):
                continue
            occupied.append((x, y, w, h))
            labels.append((anchor, size, text, vehicle))
        if not labels:
            self.hide()
            self._sample = sample
            return
        key = (right, up, labels)
        self._sample = sample
        if self.last == key:
            return
        basis = np.asarray([right, up, back], dtype=np.float32)
        transformed, rings = [], []
        for anchor, size, text, _ in labels:
            vertices, sizes = _digits(text)
            transformed.append(vertices @ (size * basis) + np.asarray(anchor, dtype=np.float32))
            rings.extend(sizes)
        world = np.concatenate(transformed, axis=1)
        groups = (world[:2], world[[1, 2, 3, 4, 5, 0]], world[6:])
        with Usd.EditContext(self.stage, self.layer):
            if self.meshes is None:
                self._create()
            with Sdf.ChangeBlock():
                for mesh, vertices in zip(self.meshes, groups):
                    points, extent, face_counts, face_indices = mesh
                    data = Vt.Vec3fArray.FromNumpy(vertices.reshape(-1, 3))
                    points.Set(data)
                    extent.Set(UsdGeom.PointBased.ComputeExtent(data))
                    if rings != self.rings:
                        indices = _indices(rings, len(vertices)-1)
                        face_counts.Set(Vt.IntArray(len(indices) // 4, 4))
                        face_indices.Set(indices)
                if self.last is None:
                    self.visibility.Set(UsdGeom.Tokens.inherited)
        self.last, self.rings = key, rings
