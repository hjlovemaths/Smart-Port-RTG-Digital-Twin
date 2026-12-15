"""Small metre-based mesh builder for portable container assets."""
from collections import defaultdict
from functools import lru_cache
from itertools import product
from math import cos, sin, tau

import numpy as np
from pxr import Usd, UsdGeom

from waigaoqiao_survey_spreader import CONTAINER_LENGTH, add_top_corner_castings


@lru_cache(maxsize=None)
def linear(color):
    value = np.array(list(bytes.fromhex(color.lstrip('#')))) / 255
    return np.where(value <= .04045, value / 12.92, ((value + .055) / 1.055) ** 2.4)


def hex_color(value):
    rgb = np.clip(value, 0., 1.)
    srgb = np.where(rgb <= .0031308, 12.92 * rgb, 1.055 * rgb**(1/2.4) - .055)
    return bytes(np.rint(srgb * 255).astype(np.uint8)).hex().upper()


def frame(direction):
    w = np.array(direction, dtype=float)
    w /= np.linalg.norm(w)
    u = np.cross(w, (0., 0., 1.) if abs(w[2]) < .99 else (0., 1., 0.))
    u /= np.linalg.norm(u)
    return np.array((u, np.cross(w, u), w))


@lru_cache(maxsize=32)
def circle(n):
    return np.array([(cos(tau*i/n), sin(tau*i/n), 0.) for i in range(n)])


def sides(n):
    return [(i, (i+1) % n, n + (i+1) % n, n+i) for i in range(n)]


def block(size, bevel):
    # Eight corners, chamfered by clipping the twelve longitudinal edges.
    half = np.asarray(size, dtype=float) / 2
    b = min(float(bevel), .9*half.min())
    if b <= 0:
        xyz = [(x,y,z) for z in (-1,1) for x,y in ((-1,-1),(1,-1),(1,1),(-1,1))]
        return np.array(xyz)*half, [(3,2,1,0),(4,5,6,7),*sides(4)]
    xyz, faces, index = [], [], {}
    for signs in product((-1,1), repeat=3):
        for axis in range(3):
            index[signs, axis] = len(xyz)
            xyz.append(np.array(signs) * (half - b + np.eye(3)[axis] * b))
    xyz = np.asarray(xyz)

    def face(keys, normal):
        ids = [index[k] for k in keys]
        a, c, d = xyz[ids[:3]]
        if np.dot(np.cross(c-a, d-a), normal) < 0:
            ids.reverse()
        faces.append(ids)

    for signs in product((-1,1), repeat=3):
        face([(signs, k) for k in range(3)], signs)
    for k in range(3):
        i, j = (k+1)%3, (k+2)%3
        for s in (-1,1):
            keys = []
            for a, c in ((-1,-1),(1,-1),(1,1),(-1,1)):
                v = [0]*3
                v[k], v[i], v[j] = s, a, c
                keys.append((tuple(v), k))
            face(keys, np.eye(3)[k]*s)
        for a, c in product((-1,1), repeat=2):
            v = [0]*3
            v[i], v[j] = a, c
            lo, hi = list(v), list(v)
            lo[k], hi[k] = -1, 1
            face([(tuple(lo),i),(tuple(lo),j),(tuple(hi),j),(tuple(hi),i)], v)
    return xyz, faces


class Model:
    width = 2.438
    height = 2.591

    def __init__(self, feet):
        self.feet = feet
        self.length = CONTAINER_LENGTH[feet]
        self.end = self.length / 2
        self.parts = defaultdict(lambda: ([], [], []))

    def mesh(self, group, color, points, faces):
        xyz, counts, indices = self.parts[group, color.lstrip('#').upper()]
        offset = len(xyz)
        xyz.extend(points)
        for face in faces:
            counts.append(len(face))
            indices.extend(offset + k for k in face)

    def box(self, group, color, center, size, bevel=0):
        pts, polygons = block(size, bevel)
        self.mesh(group, color, pts + center, polygons)

    def beam(self, group, color, a, b, width, depth=None):
        direction = np.subtract(b, a)
        points, polygons = block((width, depth or width, np.linalg.norm(direction)), 0)
        self.mesh(group, color, points @ frame(direction) + np.add(a,b)*.5, polygons)

    def rod(self, group, color, a, b, radius, segments=16):
        n = segments
        ring = circle(n) @ frame(np.subtract(b, a)) * radius
        self.mesh(group, color, np.vstack((ring+a, ring+b)),
                  [*sides(n), range(n-1,-1,-1), range(n,2*n)])

    def ring(self, group, color, center, axis, radius, tube, segments=36):
        n, k = segments, 8
        pts = [(x*(radius+tube*u), y*(radius+tube*u), v*tube)
               for x,y,_ in circle(n) for u,v,_ in circle(k)]
        quads = [tuple((i*k+j) % (n*k) for j in face) for i in range(n) for face in sides(k)]
        self.mesh(group, color, np.array(pts) @ frame(axis) + center, quads)

    def colored(self, group, points, counts, indices, colors):
        """Split the source's uniform per-face colours into reusable materials."""
        groups = defaultdict(list)
        start = 0
        for n, color in zip(counts, colors, strict=True):
            groups[tuple(color)].append(indices[start:start+n])
            start += n
        for color, faces in groups.items():
            ids = sorted({i for face in faces for i in face})
            remap = {j:i for i,j in enumerate(ids)}
            self.mesh(group, hex_color(np.asarray(color)), [points[i] for i in ids],
                      [[remap[j] for j in face] for face in faces])

    def fittings(self):
        # Reuse the surveyed lifting aperture locations, including the inner walls.
        stage = Usd.Stage.CreateInMemory()
        root = add_top_corner_castings(stage, '/Fittings', self.feet, self.height)
        for p in root.GetChildren():
            mesh = UsdGeom.Mesh(p)
            xyz = np.asarray(mesh.GetPointsAttr().Get())
            counts = mesh.GetFaceVertexCountsAttr().Get()
            faces = mesh.GetFaceVertexIndicesAttr().Get()
            colors = mesh.GetDisplayColorAttr().Get()
            self.colored('UpperFittings', xyz, counts, faces, colors)
            # Invert both X and Z to keep winding on the four lower castings.
            self.colored('LowerFittings', xyz * (-1,1,-1) + (0,0,self.height), counts, faces, colors)
