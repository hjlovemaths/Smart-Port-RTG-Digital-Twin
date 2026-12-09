"""A reusable, metre-scale lowering-ring floodlight mast for the yard."""

from collections import defaultdict
from math import cos, hypot, isfinite, pi, radians, sin


class _Parts:
    """Keep repeated bolts, optics and ring members batched by finish."""

    def __init__(self):
        self.geometry = defaultdict(lambda: ([], []))

    def solid(self, part, bottom, top):
        vertices, faces = self.geometry[part]
        start, n = len(vertices), len(bottom)
        vertices.extend(bottom)
        vertices.extend(top)
        faces.append(tuple(start + i for i in reversed(range(n))))
        faces.append(tuple(start + n + i for i in range(n)))
        faces.extend(
            (start + i, start + (i + 1) % n, start + n + (i + 1) % n, start + n + i) for i in range(n)
        )

    def tube(self, part, x, y, z0, z1, r0, r1, sides=12):
        circle = [(cos(i * 2 * pi / sides), sin(i * 2 * pi / sides)) for i in range(sides)]
        self.solid(
            part,
            [(x + r0 * a, y + r0 * b, z0) for a, b in circle],
            [(x + r1 * a, y + r1 * b, z1) for a, b in circle],
        )

    def bar(self, part, a, b, width, depth):
        dx, dy, dz = (s - r for r, s in zip(a, b))
        xy, length = hypot(dx, dy), hypot(dx, dy, dz)
        # The first transverse vector is horizontal, including for vertical posts.
        u = (-dy / xy, dx / xy, 0) if xy else (1, 0, 0)
        ux, uy, _ = u
        v = (-dz * uy / length, dz * ux / length, (dx * uy - dy * ux) / length)
        cross = [
            tuple(w * width * ui / 2 + h * depth * vi / 2 for ui, vi in zip(u, v))
            for w, h in ((-1, -1), (1, -1), (1, 1), (-1, 1))
        ]
        self.solid(
            part,
            [tuple(k + d for k, d in zip(a, corner)) for corner in cross],
            [tuple(k + d for k, d in zip(b, corner)) for corner in cross],
        )


def _luminaire(parts, radial_angle, radius, z):
    """Bracketed rectangular LED floodlight, with its optic facing down and out."""
    co, si = cos(radial_angle), sin(radial_angle)
    pitch = radians(32)

    def local(x, y, h):
        r = radius + y * cos(pitch) - h * sin(pitch)
        return (r * co + x * si, r * si - x * co, z + y * sin(pitch) + h * cos(pitch))

    def plate(part, x, y, w, d, z0, z1, bevel=0.0):
        hw, hd = w / 2, d / 2
        corners = (
            [
                (-hw + bevel, -hd),
                (hw - bevel, -hd),
                (hw, -hd + bevel),
                (hw, hd - bevel),
                (hw - bevel, hd),
                (-hw + bevel, hd),
                (-hw, hd - bevel),
                (-hw, -hd + bevel),
            ]
            if bevel
            else [(-hw, -hd), (hw, -hd), (hw, hd), (-hw, hd)]
        )
        parts.solid(
            part,
            [local(x + a, y + b, z0) for a, b in corners],
            [local(x + a, y + b, z1) for a, b in corners],
        )

    plate("LampBody", 0, 0, 0.84, 0.56, -0.075, 0.075, 0.045)
    plate("Gasket", 0, 0, 0.795, 0.515, -0.095, -0.074, 0.035)
    plate("Reflector", 0, 0, 0.748, 0.467, -0.102, -0.094, 0.025)
    for x in (-0.26, -0.09, 0.09, 0.26):
        for y in (-0.105, 0.105):
            plate("LEDOptics", x, y, 0.132, 0.143, -0.108, -0.101, 0.016)
    plate("Glass", 0, 0, 0.752, 0.472, -0.123, -0.116, 0.025)
    for x in (-0.28, -0.185, -0.09, 0, 0.09, 0.185, 0.28):
        plate("CoolingFins", x, 0, 0.026, 0.43, 0.074, 0.133)
    for x in (-0.456, 0.456):
        parts.bar("Yokes", local(x, 0, 0.015), local(x, 0, 0.32), 0.045, 0.05)
        plate("Yokes", x, 0, 0.086, 0.094, -0.006, 0.04, 0.018)
    parts.bar("Yokes", local(-0.48, 0, 0.32), local(0.48, 0, 0.32), 0.06, 0.06)
    parts.bar(
        "HeadSteel", local(0, 0, 0.32), ((radius - 0.54) * co, (radius - 0.54) * si, z + 0.35), 0.09, 0.09
    )


def build_high_mast_light(scene, path, height=34.5, pole_diameter=0.78):
    """Build a prototype at (0, 0, 0), measured from footing sole to mast cap."""
    if not all(isfinite(v) for v in (height, pole_diameter)) or height < 5 or pole_diameter <= 0:
        raise ValueError("A floodlight mast needs a finite height >= 5 m and a positive shaft diameter")
    root = scene.group(path, "堆场升降灯盘高杆灯")
    parts = _Parts()
    r = pole_diameter / 2
    foot = max(0.55, r * 1.18)
    parts.tube("Footing", 0, 0, 0, 0.23, foot, foot, 8)
    parts.tube("Footing", 0, 0, 0.23, 0.28, foot, foot - 0.042, 8)
    parts.tube("BaseFlange", 0, 0, 0.28, 0.355, r * 1.20, r * 1.20, 12)
    for i in range(8):
        theta = 2 * pi * i / 8 + pi / 8
        x, y = r * 1.095 * cos(theta), r * 1.095 * sin(theta)
        parts.tube("BaseFlange", x, y, 0.355, 0.373, 0.045, 0.045, 12)
        parts.tube("Bolts", x, y, 0.373, 0.417, 0.034, 0.034, 6)
    for i, (z0, z1, r0, r1) in enumerate(
        (
            (0.355, height * 0.38, r, r * 0.73),
            (height * 0.38, height * 0.71, r * 0.73, r * 0.52),
            (height * 0.71, height - 0.30, r * 0.52, r * 0.29),
        )
    ):
        parts.tube("Shaft", 0, 0, z0, z1, r0, r1)
        if i:
            parts.tube("Couplings", 0, 0, z0 - 0.065, z0 + 0.065, r0 + 0.014, r0 + 0.014)
    parts.tube("Couplings", 0, 0, height - 0.30, height, r * 0.30, r * 0.22)
    # Sealed service door, rain eyebrow, two external hinges and latch.
    door_y = -r + 0.013
    for label, cy, w, d, h, z, color in (
        ("Frame", door_y, 0.315, 0.096, 0.75, 1.04, "#526169"),
        ("Cover", door_y - 0.060, 0.278, 0.040, 0.69, 1.04, "#849498"),
        ("DripEdge", door_y - 0.048, 0.345, 0.135, 0.030, 1.43, "#A6B3B3"),
        ("Latch", door_y - 0.086, 0.032, 0.036, 0.104, 1.03, "#454F53"),
    ):
        scene.box(
            f"{path}/ServiceDoor/{label}", (0.085 if label == "Latch" else 0, cy, z), (w, d, h), 0, color
        )
    for i, z in enumerate((0.83, 1.26)):
        scene.box(
            f"{path}/ServiceDoor/Hinge{i + 1}",
            (-0.135, door_y - 0.077, z),
            (0.029, 0.034, 0.105),
            0,
            "#546469",
        )

    head_r = max(0.82, min(1.37, height * 0.041))
    ring_z = height - 0.91
    ring_pts = [(head_r * cos(i * pi / 6), head_r * sin(i * pi / 6), ring_z) for i in range(12)]
    for i, p in enumerate(ring_pts):
        parts.bar("HeadSteel", p, ring_pts[(i + 1) % 12], 0.12, 0.13)
        if i % 2 == 0:
            parts.bar("HeadSteel", (0, 0, ring_z), p, 0.10, 0.12)
            parts.bar("Suspension", (0, 0, height - 0.26), p, 0.041, 0.041)
            _luminaire(parts, i * pi / 6, head_r + 0.54, ring_z - 0.35)
    finishes = {
        "Footing": "#A7A59B",
        "BaseFlange": "#768389",
        "Bolts": "#C2CBCB",
        "Shaft": "#A1ADAE",
        "Couplings": "#89999D",
        "HeadSteel": "#809098",
        "Suspension": "#62757D",
        "Yokes": "#737E81",
        "LampBody": "#414D53",
        "CoolingFins": "#58636B",
        "Gasket": "#293237",
        "Reflector": "#B9C3BE",
        "LEDOptics": "#F3EACC",
        "Glass": "#C6E1E1",
    }
    for name, (vertices, faces) in parts.geometry.items():
        scene.mesh(f"{path}/{name}", vertices, faces, finishes[name])
    if root is not None and hasattr(scene, "stage"):
        _bind_local_materials(scene.stage, root)
    return root


def _bind_local_materials(stage, root):
    """Keep bindings within the prototype so referencing just its subtree works."""
    from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade

    looks = UsdGeom.Scope.Define(stage, root.GetPath().AppendChild("Looks")).GetPath()
    optical = {"Glass": (0.12, 0.0), "Reflector": (0.24, 0.67), "LEDOptics": (0.20, 0.12)}
    finishes = {"Footing": (0.93, 0.0), "Gasket": (0.83, 0.0), "LampBody": (0.52, 0.38), **optical}
    surfaces = [p for p in Usd.PrimRange(root) if p.IsA(UsdGeom.Mesh)]
    for surface in surfaces:
        name = surface.GetName()
        material = UsdShade.Material.Define(stage, looks.AppendChild(name))
        shader = UsdShade.Shader.Define(stage, material.GetPath().AppendChild("Surface"))
        shader.CreateIdAttr("UsdPreviewSurface")
        rgb = UsdGeom.Mesh(surface).GetDisplayColorAttr().Get()[0]
        roughness, metallic = finishes.get(name, (0.43, 0.67))
        shader.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(rgb)
        shader.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(roughness)
        shader.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(metallic)
        if name == "Glass":
            shader.CreateInput("opacity", Sdf.ValueTypeNames.Float).Set(0.32)
            shader.CreateInput("ior", Sdf.ValueTypeNames.Float).Set(1.51)
        elif name == "LEDOptics":
            shader.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).Set(
                Gf.Vec3f(0.16, 0.15, 0.12)
            )
        material.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), "surface")
        UsdShade.MaterialBindingAPI.Apply(surface).Bind(material)
