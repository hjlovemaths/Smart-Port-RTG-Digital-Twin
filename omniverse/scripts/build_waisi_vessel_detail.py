"""Batched fittings for the four existing 248 m Waisi hulls. No cargo or pick-point changes."""
from math import cos, sin, tau

from pxr import Usd, UsdGeom

from build_waisi_quay_detail import Parts, SCENES, create_looks
from waigaoqiao_pavement_font import lettering

OUTPUT = SCENES / "waisi_vessel_detail.usdc"
PROTOTYPE = "/WaisiShipAssets/Fittings"
BERTH = "/World/PortPopulation/Berths/Vessel_"
LOOKS = {
    "Enamel": ("EBE9DA", .48, .12),
    "Alloy": ("778A90", .38, .55),
    "Glass": ("113344", .18, .45),
    "Safety": ("F46524", .44, .08),
    "BootTop": ("A63F36", .68, .03),
    "Teal": ("1E999F", .47, .13),
}


def hull_paint(parts, side):
    # Match the station profile of ContinuousTopsides between y=28 and 205.
    # Keep the paint outside the sloping steel on both faces.
    def stripe(finish, y, z, width, height):
        mid = 6.0575
        x = (19.894 + (z + .15)*.3045/(mid+.15) if z < mid
             else 20.1985 + (z-mid)*.1015/(9.4-mid))
        parts.box(finish, (side*(x+.024), y, z), (.026, width, height))

    stripe("BootTop", 116.5, .26, 177., .49)
    stripe("Enamel", 116.5, 8.71, 177., .17)
    for y in (32., 116., 201.):
        for tick in range(20):
            w = .68 if tick % 4 == 0 else .31
            stripe("Enamel", y + side*w/2, .68 + tick*.25, w, .085)
    # Raised sheer strake and repeated recessed mooring ports.
    for y in (33., 39., 66., 90., 138., 162., 188., 197.):
        parts.turned("Alloy", (side*20.27, y, 7.62), [(-.095,.43),(.095,.43)], axis=0)
        parts.turned("Glass", (side*20.37, y, 7.62), [(-.015,.315),(.015,.315)], axis=0)
    # Two narrow diagonal bands under the bridge, following the shell slope.
    for i, finish in enumerate(("Teal","Enamel")):
        parts.loft(finish, [[(side*x, 158.+i*2.6+dy+y, z)
                             for x,y in ((a,-.91),(a+.04,-.91),(a+.04,.91),(a,.91))]
                            for a,z,dy in ((19.96,.6,0.),(20.23,6.05,4.),(20.30,8.48,5.8))])
    # Hatch identification is aligned with the actual paired odd bays.
    for first in range(1,60,4):
        y = 20.65 + (first-1)*3.15 + (19.7 if first >= 45 else 0)
        if not 29 < y < 204:
            continue
        points, faces = parts.batches["Enamel"]
        for quad in lettering(f"{first+1:02}", .79):
            offset = len(points)
            for dy, dz in quad:
                points.append((side*(20.277 + dz*.03037), y + side*dy, 7.49+dz))
            faces.append(tuple(range(offset, offset+4)))


def lifeboat(parts, side):
    # Oriented cross-sections from stern to stem form an enclosed rescue boat.
    x = side*15.
    sections = []
    for y, width, bottom, roof in ((-3.58,.08,-.24,.24),(-2.7,.98,-.78,.62),
                                   (-1.9,1.24,-.96,.98),(1.96,1.24,-.96,.98),
                                   (3.12,1.,-.78,.59),(3.42,.80,-.45,.42)):
        profile = [(-.46,bottom),(-1.,-.09),(-.93,.31),(-.52,roof),
                   (.52,roof),(.93,.31),(1.,-.09),(.46,bottom)]
        sections.append([(x+width*u,162.8+y,13.1+v) for u,v in profile])
    parts.loft("Safety", sections)
    for s in (-1,1):
        parts.box("Glass", (x+s*1.24,162.8,13.07), (.10,4.10,.14))
        for y in (161.48,162.36,163.24,164.12):
            parts.box("Glass", (x+s*1.02,y,13.65), (.12,.62,.28))
    for y in (160.5,165.1):
        parts.box("Alloy", (side*13.45,y,12.46), (.28,.31,5.95))
        parts.box("Alloy", (side*14.24,y,15.38), (1.86,.31,.26))
        parts.box("Enamel", (x,y,14.43), (.095,.095,1.72))
        parts.box("Alloy", (side*14.72,y,12.02), (3.04,.24,.23))


def bridge(parts):
    for side in (-1,1):
        hull_paint(parts, side)
        lifeboat(parts, side)
        # Continuous glazing is split into panes by narrow exterior mullions.
        for k in range(-9,10):
            parts.box("Enamel", (k*1.48,162.8+side*5.50,22.), (.115,.09,1.32))
        for k in range(-3,4):
            parts.box("Enamel", (side*14.62,162.8+k*1.46,22.), (.10,.12,1.31))
        for k in range(-4,5):
            parts.box("Enamel", (side*16.48,162.8+k*1.32,21.29), (.075,.075,1.02))
        for h in (21.28,21.8):
            parts.box("Enamel", (side*16.48,162.8,h), (.075,10.65,.075))
        # Twin radomes on raised pedestals and fore/aft antennae.
        x = side*10.8
        parts.turned("Alloy", (x,160.,23.1), [(0.,.46),(.65,.32),(.77,.70)])
        profile = [(.73,.71),(1.39,.76)]
        for k in range(1,7):
            angle = k*tau/26
            profile.append((1.39+.76*sin(angle),.76*cos(angle)))
        parts.turned("Enamel", (x,160.,23.1), profile, 24)
        for y in (158.8,166.7):
            parts.turned("Alloy", (side*13.46,y,23.1), [(0.,.14),(.45,.12),(3.4,.047)], 8)
        for y in (165.8,167.2):
            parts.turned("Glass", (-8+side*.75,y,26.25), [(0.,.46),(.96,.45),(1.,.49)], 12)
    for x in (-4.,4.):
        for k in range(3):
            parts.box("Alloy", (x,158.5+k*1.18,23.54), (2.5,.94,.83), .09)
            for j in range(5):
                parts.box("Glass", (x,158.02+k*1.18,23.32+j*.115), (2.16,.034,.052))


def build(output=OUTPUT):
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageMetersPerUnit(stage, 1.)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    stage.CreateClassPrim("/WaisiShipAssets")
    UsdGeom.Xform.Define(stage, PROTOTYPE)
    create_looks(stage, PROTOTYPE, LOOKS)
    parts = Parts()
    bridge(parts)
    parts.emit(stage, PROTOTYPE+"/Geometry", PROTOTYPE, LOOKS, instance_colors=True)
    for name in parts.batches:
        UsdGeom.Mesh.Get(stage, PROTOTYPE+"/Geometry/"+name).CreateDoubleSidedAttr(True)
    for n in range(1,5):
        path = BERTH + f"{n:02}"
        for letter in "LR":
            stage.OverridePrim(path+"/Bridge/Lifeboat"+letter).SetActive(False)
        ref = stage.OverridePrim(path+"/MarineDetails")
        ref.GetReferences().AddInternalReference(PROTOTYPE)
        ref.SetInstanceable(True)
    if not stage.GetRootLayer().Export(str(output)):
        raise OSError(output)


if __name__ == "__main__":
    build()
